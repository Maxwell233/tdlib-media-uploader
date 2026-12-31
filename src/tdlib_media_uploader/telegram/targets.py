"""Read-only TDLib discovery and validation for channel and forum destinations."""

from ..i18n import tr

from dataclasses import dataclass

from ..core.filesystem import stable_path
from ..core.identity import validate_send_target


class TargetRejected(ValueError):
    """The selected target or a required media permission is unavailable."""


@dataclass(frozen=True)
class TargetCheck:
    chat_title: str
    topic_name: str
    verified: bool


def pending_media_kinds(plans, completed=()):
    completed = set(completed)
    return {item.media_kind for plan in plans for item in plan.pending_items
            if not completed or stable_path(item.path) not in completed}


def check_media_permissions(chat, group, media_kinds, *, channel):
    """Reject explicit denials and report whether all required rights are known."""
    status = group.get("status") or {}
    role = status.get("@type")
    if role == "chatMemberStatusBanned":
        raise TargetRejected(tr("当前 Telegram 账号已被该聊天封禁"))
    if role == "chatMemberStatusCreator":
        return True
    if channel:
        if role == "chatMemberStatusAdministrator":
            can_post = (status.get("rights") or {}).get("can_post_messages")
            if can_post is False:
                raise TargetRejected(tr("当前 Telegram 管理员没有在此频道发帖的权限"))
            return can_post is True
        if role in {"chatMemberStatusMember", "chatMemberStatusRestricted", "chatMemberStatusLeft"}:
            raise TargetRejected(tr("当前 Telegram 账号没有在此频道发帖的权限"))
        return False

    if role == "chatMemberStatusAdministrator":
        return True
    if group.get("is_broadcast_group") is True and role in {
        "chatMemberStatusMember", "chatMemberStatusRestricted", "chatMemberStatusLeft",
    }:
        raise TargetRejected(tr("此超级群只允许管理员发送消息"))
    if (role == "chatMemberStatusLeft" or status.get("is_member") is False
            ) and group.get("join_to_send_messages") is True:
        raise TargetRejected(tr("当前 Telegram 账号需要加入此群组才能发送媒体"))
    if role == "chatMemberStatusRestricted":
        permissions = status.get("permissions") or {}
    elif role in {"chatMemberStatusMember", "chatMemberStatusLeft"}:
        permissions = chat.get("permissions") or {}
    else:
        return False

    verified = True
    for kind, field, label in (
        ("text", "can_send_basic_messages", tr("文字")),
        ("image", "can_send_photos", tr("图片")),
        ("video", "can_send_videos", tr("视频")),
    ):
        if kind in media_kinds:
            allowed = permissions.get(field)
            if allowed is False:
                raise TargetRejected(tr('当前 Telegram 账号不能在此群组发送{0}').format(label))
            verified = verified and allowed is True
    return verified


class TargetDirectory:
    def __init__(self, request):
        self.request = request

    def _chat(self, chat_id):
        from .tdlib_common import TDLibError

        try:
            return self.request({"@type": "getChat", "chat_id": chat_id})
        except TDLibError as exc:
            if exc.code != 400 or chat_id >= -1000000000000:
                raise
            return self.request({
                "@type": "createSupergroupChat", "supergroup_id": -chat_id - 1000000000000, "force": True,
            })

    def _supergroup(self, chat_type):
        return self.request({"@type": "getSupergroup", "supergroup_id": chat_type["supergroup_id"]})

    @staticmethod
    def _username(query):
        text = str(query or "").strip()
        if text.startswith("@"):
            text = text[1:]
        else:
            lower = text.lower()
            for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
                if lower.startswith(prefix):
                    text = text[len(prefix):]
                    break
            else:
                return ""
        text = text.split("?", 1)[0].strip("/")
        if 5 <= len(text) <= 32 and text.isascii() and all(c.isalnum() or c == "_" for c in text):
            return text
        return ""

    @staticmethod
    def _plain_username(query):
        text = str(query or "").strip()
        if " " in text or not text:
            return ""
        return text if 5 <= len(text) <= 32 and text.isascii() and all(c.isalnum() or c == "_" for c in text) else ""

    @staticmethod
    def _link_chat_id(query):
        """Convert a pasted ``t.me/c/<id>/<message>`` link to a supergroup chat id."""

        import re

        text = str(query or "").strip()
        match = re.search(r"(?:https?://)?t\.me/c/(\d{1,12})(?:/|$)", text, re.IGNORECASE)
        if match is None:
            return 0
        supergroup_id = int(match.group(1))
        if not 0 < supergroup_id < 10**12:
            return 0
        return -1000000000000 - supergroup_id

    def _public_chat(self, username):
        from .tdlib_common import TDLibError

        try:
            return self.request({"@type": "searchPublicChat", "username": username})
        except TDLibError as exc:
            if exc.code in {400, 404}:
                return None
            raise

    def _public_chats(self, query):
        """Search Telegram's public directory (username + title), best-effort.

        ``searchChatsOnServer`` only knows chats the account already has in its
        dialog list, so public channels that were never opened cannot be found
        without ``searchPublicChats`` (which excludes chats already in the chat
        list, complementing the local/server search).  Failures here must never
        break the regular search.
        """
        from .tdlib_common import TDLibError

        try:
            response = self.request({"@type": "searchPublicChats", "query": query})
        except TDLibError as exc:
            if exc.code in (420, 429) or exc.retry_after is not None:
                raise
            return {"chat_ids": ()}
        return response if isinstance(response, dict) else {}

    def chats(self, query, *, target_mode):
        from .tdlib_common import TDLibError

        if target_mode not in {"channel", "forum_topic", "supergroup", "chat"}:
            raise ValueError(tr('未知 Telegram 目标类型：{0}').format(target_mode))
        channels_only = target_mode == "channel"
        query = query.strip()
        linked = self._link_chat_id(query)
        if linked:
            query = str(linked)
        numeric = query[1:] if query.startswith("-") else query
        by_id = (query.startswith("-") or target_mode == "chat") and numeric.isascii() and numeric.isdigit()
        if by_id:
            if len(query) > 20 or not -(2**63) <= int(query) < 2**63 or int(query) == 0:
                return []
            ids = [int(query)]
        elif query:
            name = self._username(query) or self._plain_username(query)
            exact = self._public_chat(name) if name else None
            term = name or query
            ids = [exact["id"]] if exact and exact.get("id") else []
            ids.extend(self.request({"@type": "searchChatsOnServer", "query": term, "limit": 100}).get("chat_ids", ()))
            if channels_only or not ids or name:
                ids.extend(self.request({"@type": "searchChats", "query": term, "limit": 100}).get("chat_ids", ()))
                ids.extend(self._public_chats(term).get("chat_ids", ()))
        else:
            ids = []
            for chat_list in ("chatListMain", "chatListArchive"):
                # getChats reads the local list. Prime each list on a fresh login.
                try:
                    self.request({"@type": "loadChats", "chat_list": {"@type": chat_list}, "limit": 30})
                except TDLibError as exc:
                    if exc.code != 404:
                        raise
                response = self.request({"@type": "getChats", "chat_list": {"@type": chat_list}, "limit": 30})
                ids.extend(response.get("chat_ids", ()))
        choices = []
        for chat_id in dict.fromkeys(ids):
            try:
                chat = self._chat(chat_id)
                if by_id and chat.get("id") != chat_id:
                    continue
                chat_type = chat.get("type") or {}
                if target_mode == "chat" and chat_type.get("@type") in {"chatTypePrivate", "chatTypeBasicGroup"}:
                    choices.append((chat_id, str(chat.get("title") or chat_id)))
                    continue
                if chat_type.get("@type") != "chatTypeSupergroup":
                    continue
                channel = chat_type.get("is_channel") is True
                if channel != channels_only:
                    continue
                if channel or target_mode in {"supergroup", "chat"} or self._supergroup(chat_type).get("is_forum") is True:
                    choices.append((chat_id, str(chat.get("title") or chat_id)))
            except TDLibError as exc:
                if exc.code not in {400, 403, 404}:
                    raise
        return choices

    def topics(self, chat_id, query, offset=(0, 0, 0)):
        response = self.request({
            "@type": "getForumTopics", "chat_id": chat_id, "query": query, "limit": 50,
            "offset_date": offset[0], "offset_message_id": offset[1], "offset_forum_topic_id": offset[2],
        })
        topics = []
        for topic in response.get("topics", ()):
            info = topic.get("info") or {}
            topic_id = info.get("forum_topic_id")
            if type(topic_id) is int and topic_id > 0:
                topics.append((topic_id, str(info.get("name") or topic_id), info.get("is_closed") is True))
        next_offset = tuple(response.get(f"next_offset_{name}", 0)
                            for name in ("date", "message_id", "forum_topic_id"))
        return topics, next_offset if topics and any(next_offset) and next_offset != offset else None

    def _own_status(self, chat_id, fallback):
        from .tdlib_common import TDLibError

        user_id = self.request({"@type": "getMe"}).get("id")
        if not user_id:
            return fallback
        try:
            member = self.request({
                "@type": "getChatMember", "chat_id": chat_id,
                "member_id": {"@type": "messageSenderUser", "user_id": user_id},
            })
        except TDLibError as exc:
            # Some chats expose the supergroup status without participant lookup.
            if exc.code not in {400, 403, 404}:
                raise
            return fallback
        return member.get("status") or fallback

    def check(self, target, media_kinds, *, chat=None):
        from .tdlib_common import TDLibError

        target = validate_send_target(dict(target))
        chat_id, topic_id = target["chat_id"], target["forum_topic_id"]
        if chat is None:
            try:
                chat = self._chat(chat_id)
            except TDLibError as exc:
                if exc.code == 403:
                    raise TargetRejected(tr('当前账号无法访问聊天 {0}：{1}').format(chat_id, exc)) from exc
                raise
        chat_type = chat.get("type") or {}
        channel = target["target_mode"] == "channel"
        if chat.get("id") != chat_id or chat_type.get("@type") != "chatTypeSupergroup":
            raise TargetRejected(tr('聊天 {0} 不是可用的超级群组或频道').format(chat_id))
        if channel != (chat_type.get("is_channel") is True):
            raise TargetRejected(tr('聊天 {0} 与所选目标类型不一致').format(chat_id))

        try:
            group = self._supergroup(chat_type)
        except TDLibError as exc:
            if exc.code == 403:
                raise TargetRejected(tr('当前账号无法访问聊天 {0}：{1}').format(chat_id, exc)) from exc
            if exc.code not in {400, 404}:
                raise
            group = {}
        if not channel and group.get("is_forum") is False:
            raise TargetRejected(tr('超级群 {0} 未启用话题').format(chat_id))

        topic_name = ""
        if not channel:
            try:
                topic = self.request({"@type": "getForumTopic", "chat_id": chat_id, "forum_topic_id": topic_id})
            except TDLibError as exc:
                if exc.code in {400, 403, 404}:
                    raise TargetRejected(tr('无法访问群 {0} 的话题 {1}：{2}').format(chat_id, topic_id, exc)) from exc
                raise
            info = topic.get("info") or {}
            if info.get("forum_topic_id") != topic_id:
                raise TargetRejected(tr('无法确认群 {0} 的话题 {1}').format(chat_id, topic_id))
            topic_name = str(info.get("name") or "")
        status = self._own_status(chat_id, group.get("status"))
        verified = check_media_permissions(chat, {**group, "status": status}, media_kinds, channel=channel)
        return TargetCheck(str(chat.get("title") or ""), topic_name, verified)
