"""Read-only TDLib discovery and validation for channel and forum destinations."""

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
        raise TargetRejected("当前 Telegram 账号已被该聊天封禁")
    if role == "chatMemberStatusCreator":
        return True
    if channel:
        if role == "chatMemberStatusAdministrator":
            can_post = (status.get("rights") or {}).get("can_post_messages")
            if can_post is False:
                raise TargetRejected("当前 Telegram 管理员没有在此频道发帖的权限")
            return can_post is True
        if role in {"chatMemberStatusMember", "chatMemberStatusRestricted", "chatMemberStatusLeft"}:
            raise TargetRejected("当前 Telegram 账号没有在此频道发帖的权限")
        return False

    if role == "chatMemberStatusAdministrator":
        return True
    if group.get("is_broadcast_group") is True and role in {
        "chatMemberStatusMember", "chatMemberStatusRestricted", "chatMemberStatusLeft",
    }:
        raise TargetRejected("此超级群只允许管理员发送消息")
    if (role == "chatMemberStatusLeft" or status.get("is_member") is False
            ) and group.get("join_to_send_messages") is True:
        raise TargetRejected("当前 Telegram 账号需要加入此群组才能发送媒体")
    if role == "chatMemberStatusRestricted":
        permissions = status.get("permissions") or {}
    elif role in {"chatMemberStatusMember", "chatMemberStatusLeft"}:
        permissions = chat.get("permissions") or {}
    else:
        return False

    verified = True
    for kind, field, label in (
        ("image", "can_send_photos", "图片"),
        ("video", "can_send_videos", "视频"),
    ):
        if kind in media_kinds:
            allowed = permissions.get(field)
            if allowed is False:
                raise TargetRejected(f"当前 Telegram 账号不能在此群组发送{label}")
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
            # A channel/supergroup the account is not subscribed to often has
            # no local chat object yet.  400/404 can be materialized from the
            # known supergroup id; 403 means access is genuinely denied.
            if exc.code not in {400, 404} or chat_id >= -1000000000000:
                raise
            return self.request({
                "@type": "createSupergroupChat", "supergroup_id": -chat_id - 1000000000000, "force": True,
            })

    def ensure_chat(self, chat_id):
        """Return the chat, materializing known supergroup/channel IDs first.

        TDLib's ``getChatHistory`` requires a local chat object; calling this
        before history scans avoids spurious ``400: Chat not found`` errors on
        channels that are valid for the current account but not yet cached.
        """
        return self._chat(int(chat_id))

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
            if exc.code == 429:
                raise
            return {"chat_ids": ()}
        return response if isinstance(response, dict) else {}

    def _fetch_chats(self, ids):
        from .tdlib_common import TDLibError

        chats = []
        for chat_id in dict.fromkeys(ids):
            try:
                chats.append(self._chat(chat_id))
            except TDLibError as exc:
                if exc.code not in {400, 403, 404}:
                    raise
        return chats

    def _choice(self, chat, *, channels_only, allow_plain_group=False, mixed=False):
        from .tdlib_common import TDLibError

        if not isinstance(chat, dict):
            return None
        chat_id = chat.get("id")
        chat_type = chat.get("type") or {}
        if type(chat_id) is not int or chat_type.get("@type") != "chatTypeSupergroup":
            return None
        channel = chat_type.get("is_channel") is True
        title = str(chat.get("title") or chat_id)
        if mixed:
            if channel:
                return chat_id, title, False, True
            try:
                group = self._supergroup(chat_type)
                is_forum = group.get("is_forum") is True
                if is_forum or allow_plain_group:
                    return chat_id, title, is_forum, False
            except TDLibError as exc:
                if exc.code not in {400, 403, 404}:
                    raise
            return None
        if channel != channels_only:
            return None
        try:
            if channel:
                return chat_id, title, False
            group = self._supergroup(chat_type)
            is_forum = group.get("is_forum") is True
            if is_forum or (allow_plain_group and group.get("is_forum") is False):
                return chat_id, title, is_forum
        except TDLibError as exc:
            if exc.code not in {400, 403, 404}:
                raise
        return None

    def _chats(self, query, *, target_mode, allow_plain_group=False):
        from .tdlib_common import TDLibError

        if target_mode not in {"channel", "forum_topic", "all"}:
            raise ValueError(f"未知 Telegram 目标类型：{target_mode}")
        channels_only = target_mode == "channel"
        mixed = target_mode == "all"
        query = query.strip()
        link_chat_id = self._link_chat_id(query)
        if link_chat_id:
            query = str(link_chat_id)
        by_id = query.startswith("-") and query.isascii() and query[1:].isdigit()
        search_limit = 100
        list_limit = 100
        candidates = []
        if by_id:
            if len(query) > 20 or not -(2**63) <= int(query) < 0:
                return []
            candidates = self._fetch_chats([int(query)])
        else:
            username = self._username(query)
            if username:
                chat = self._public_chat(username)
                if chat is not None:
                    candidates = [chat]
                else:
                    response = self.request({
                        "@type": "searchChatsOnServer", "query": username, "limit": search_limit,
                    })
                    ids = list(response.get("chat_ids", ()))
                    ids.extend(self._public_chats(username).get("chat_ids", ()))
                    candidates = self._fetch_chats(ids)
            elif query:
                response = self.request({"@type": "searchChatsOnServer", "query": query, "limit": search_limit})
                ids = list(response.get("chat_ids", ()))
                try:
                    local = self.request({"@type": "searchChats", "query": query, "limit": search_limit})
                    ids.extend(local.get("chat_ids", ()))
                except TDLibError as exc:
                    if exc.code not in {400, 404}:
                        raise
                ids.extend(self._public_chats(query).get("chat_ids", ()))
                plain = self._plain_username(query)
                if plain:
                    # An exact @username match takes precedence over fuzzy results.
                    chat = self._public_chat(plain)
                    if chat is not None:
                        chat_id = chat.get("id")
                        ids = [cid for cid in ids if cid != chat_id]
                        candidates = [chat]
                if not candidates:
                    candidates = self._fetch_chats(ids)
            else:
                ids = []
                for chat_list in ("chatListMain", "chatListArchive"):
                    # getChats reads the local list. Prime each list on a fresh login.
                    try:
                        self.request({"@type": "loadChats", "chat_list": {"@type": chat_list}, "limit": list_limit})
                    except TDLibError as exc:
                        if exc.code != 404:
                            raise
                    response = self.request({"@type": "getChats", "chat_list": {"@type": chat_list}, "limit": list_limit})
                    ids.extend(response.get("chat_ids", ()))
                candidates = self._fetch_chats(ids)
        choices = []
        for chat in candidates:
            if by_id and chat.get("id") != int(query):
                continue
            choice = self._choice(
                chat, channels_only=channels_only,
                allow_plain_group=allow_plain_group or mixed, mixed=mixed,
            )
            if choice is not None:
                choices.append(choice)
        return choices

    def chats(self, query, *, target_mode, allow_plain_group=False):
        """Return ``(chat_id, title)`` choices for a query."""
        return [
            (choice[0], choice[1])
            for choice in self._chats(
                query, target_mode=target_mode, allow_plain_group=allow_plain_group,
            )
        ]

    def chats_with_kind(self, query, *, target_mode, allow_plain_group=False):
        """Return ``(chat_id, title, is_forum)`` choices for the picker."""
        return [
            choice[:3]
            for choice in self._chats(
                query, target_mode=target_mode, allow_plain_group=allow_plain_group,
            )
        ]

    def mixed_chats(self, query, *, allow_plain_group=True):
        """Return ``(chat_id, title, is_forum, is_channel)`` for any destination."""
        return self._chats(query, target_mode="all", allow_plain_group=allow_plain_group)

    def _resolve(self, value, *, target_mode, allow_plain_group=False):
        text = str(value or "").strip()
        if not text:
            return []
        link_chat_id = self._link_chat_id(text)
        if link_chat_id:
            text = str(link_chat_id)
        if text.startswith("-") and text.isascii() and text[1:].isdigit():
            return self._chats(text, target_mode=target_mode, allow_plain_group=allow_plain_group)
        if self._username(text) or self._plain_username(text):
            return self._chats(text, target_mode=target_mode, allow_plain_group=allow_plain_group)
        raise ValueError("请输入负数 Chat ID（如 -1001234567890）、@用户名或 t.me 链接")

    def resolve(self, value, *, target_mode, allow_plain_group=False):
        """Resolve one manually entered negative Chat ID or @username."""
        return [
            (chat_id, title)
            for chat_id, title, _ in self._resolve(
                value, target_mode=target_mode, allow_plain_group=allow_plain_group,
            )
        ]

    def resolve_with_kind(self, value, *, target_mode, allow_plain_group=False):
        """Resolve one manual ID and include whether the group has topics."""
        return [
            choice[:3]
            for choice in self._resolve(
                value, target_mode=target_mode, allow_plain_group=allow_plain_group,
            )
        ]

    def resolve_mixed(self, value, *, allow_plain_group=True):
        """Resolve one manual ID as any channel/group with its kind flags."""
        return self._resolve(value, target_mode="all", allow_plain_group=allow_plain_group)

    def resolve_topic(self, chat_id, topic_id):
        """Resolve an exact ``chat_id:topic_id`` pair to a forum topic choice.

        Returns ``(chat_id, chat_title, topic_id, topic_name)`` so the picker can
        accept a topic directly without first browsing the group's topic list.
        """
        from .tdlib_common import TDLibError

        chat = self._chat(int(chat_id))
        chat_type = chat.get("type") or {}
        if chat.get("id") != int(chat_id) or chat_type.get("@type") != "chatTypeSupergroup":
            raise TargetRejected(f"聊天 {chat_id} 不是可用的超级群组")
        if chat_type.get("is_channel") is True:
            raise TargetRejected(f"聊天 {chat_id} 是频道，不是群组话题来源")
        try:
            group = self._supergroup(chat_type)
        except TDLibError as exc:
            if exc.code not in {400, 403, 404}:
                raise
            group = {}
        if group.get("is_forum") is not True:
            raise TargetRejected(f"群组 {chat_id} 未开启话题")
        try:
            topic = self.request({
                "@type": "getForumTopic", "chat_id": int(chat_id), "forum_topic_id": int(topic_id),
            })
        except TDLibError as exc:
            if exc.code in {400, 403, 404}:
                raise TargetRejected(f"无法访问群 {chat_id} 的话题 {topic_id}：{exc}") from exc
            raise
        info = topic.get("info") or {}
        return (
            int(chat_id), str(chat.get("title") or chat_id),
            int(topic_id), str(info.get("name") or topic_id),
        )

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

    def verify_source(self, target):
        """Verify a read-only history source and return ``(chat, names)``.

        Unlike :meth:`check` this does not require send permissions; it only
        confirms the chat/materialization and (when a topic is specified) the
        topic exist for the currently logged-in account.  A group source with
        ``forum_topic_id == 0`` reads plain chat history without topics.
        """
        from .tdlib_common import TDLibError
        from ..core.identity import validate_source_target

        target = validate_source_target(dict(target))
        chat_id, topic_id = target["chat_id"], target["forum_topic_id"]
        try:
            chat = self.ensure_chat(chat_id)
        except TDLibError as exc:
            raise TargetRejected(f"当前账号无法访问聊天 {chat_id}：{exc}") from exc
        chat_type = chat.get("type") or {}
        channel = target["target_mode"] == "channel"
        if chat.get("id") != chat_id or chat_type.get("@type") != "chatTypeSupergroup":
            raise TargetRejected(f"聊天 {chat_id} 不是可用的频道或超级群")
        if channel != (chat_type.get("is_channel") is True):
            raise TargetRejected(f"聊天 {chat_id} 与所选来源类型不一致")
        topic_name = ""
        if not channel:
            try:
                group = self._supergroup(chat_type)
            except TDLibError as exc:
                if exc.code not in {400, 403, 404}:
                    raise
                group = {}
            if topic_id:
                if group.get("is_forum") is False:
                    raise TargetRejected(f"超级群 {chat_id} 未启用话题")
                try:
                    topic = self.request({
                        "@type": "getForumTopic", "chat_id": chat_id,
                        "forum_topic_id": topic_id,
                    })
                except TDLibError as exc:
                    if exc.code in {400, 403, 404}:
                        raise TargetRejected(f"无法访问群 {chat_id} 的话题 {topic_id}：{exc}") from exc
                    raise
                topic_name = str((topic.get("info") or {}).get("name") or "")
            elif group.get("is_forum") is True:
                raise TargetRejected(f"群组 {chat_id} 已启用话题，请选择具体话题或填写话题 ID")
        return chat, {
            "chat_title": str(chat.get("title") or ""),
            "topic_name": topic_name,
        }

    def check(self, target, media_kinds, *, chat=None):
        from .tdlib_common import TDLibError

        target = validate_send_target(dict(target))
        chat_id, topic_id = target["chat_id"], target["forum_topic_id"]
        if chat is None:
            try:
                chat = self._chat(chat_id)
            except TDLibError as exc:
                if exc.code == 403:
                    raise TargetRejected(f"当前账号无法访问聊天 {chat_id}：{exc}") from exc
                raise
        chat_type = chat.get("type") or {}
        channel = target["target_mode"] == "channel"
        if chat.get("id") != chat_id or chat_type.get("@type") != "chatTypeSupergroup":
            raise TargetRejected(f"聊天 {chat_id} 不是可用的超级群组或频道")
        if channel != (chat_type.get("is_channel") is True):
            raise TargetRejected(f"聊天 {chat_id} 与所选目标类型不一致")

        try:
            group = self._supergroup(chat_type)
        except TDLibError as exc:
            if exc.code == 403:
                raise TargetRejected(f"当前账号无法访问聊天 {chat_id}：{exc}") from exc
            if exc.code not in {400, 404}:
                raise
            group = {}
        if not channel and group.get("is_forum") is False:
            raise TargetRejected(f"超级群 {chat_id} 未启用话题")

        topic_name = ""
        if not channel:
            try:
                topic = self.request({"@type": "getForumTopic", "chat_id": chat_id, "forum_topic_id": topic_id})
            except TDLibError as exc:
                if exc.code in {400, 403, 404}:
                    raise TargetRejected(f"无法访问群 {chat_id} 的话题 {topic_id}：{exc}") from exc
                raise
            info = topic.get("info") or {}
            if info.get("forum_topic_id") != topic_id:
                raise TargetRejected(f"无法确认群 {chat_id} 的话题 {topic_id}")
            topic_name = str(info.get("name") or "")
        status = self._own_status(chat_id, group.get("status"))
        verified = check_media_permissions(chat, {**group, "status": status}, media_kinds, channel=channel)
        return TargetCheck(str(chat.get("title") or ""), topic_name, verified)
