"""Read-only history and album discovery. Keep metadata, never download media."""

from ..i18n import tr

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import PureWindowsPath

from .rich_text import formatted


@dataclass(frozen=True)
class Media:
    chat: int
    id: int
    album: int
    date: int
    topic: int
    kind: str
    caption: dict
    above: bool
    filename: str
    file_id: int
    edited: int
    duration: int = 0
    unique_id: str = ""

    @classmethod
    def read(cls, message):
        content = message["content"]
        kind = content["@type"]
        video = (content.get("video") or {}) if kind == "messageVideo" else {}
        return cls(message["chat_id"], message["id"], int(message.get("media_album_id") or 0),
                   message["date"], (message.get("topic_id") or {}).get("forum_topic_id", 0),
                   kind, content.get("caption") or formatted(""), content.get("show_caption_above_media", False),
                   video.get("file_name") or "", (video.get("video") or {}).get("id", 0),
                   message.get("edit_date", 0), video.get("duration", 0),
                   ((video.get("video") or {}).get("remote") or {}).get("unique_id", ""))

    @property
    def stem(self):
        return " ".join(PureWindowsPath(self.filename).stem.split())

    @property
    def text(self):
        return self.caption.get("text", "").strip()


@dataclass(frozen=True)
class Group:
    items: tuple[Media, ...]
    link: str = ""
    public: bool = False
    error: str = ""
    topic_name: str = ""

    @property
    def first(self):
        return self.items[0]

    @property
    def date(self):
        return datetime.fromtimestamp(self.first.date).date()

    @property
    def key(self):
        return f"{self.first.chat}:" + (f"a{self.first.album}" if self.first.album else f"m{self.first.id}")

    @property
    def title(self):
        captions = [item for item in self.items if item.text]
        if not captions:
            return ""
        if any(e["type"]["@type"] == "textEntityTypeSpoiler" for e in captions[0].caption.get("entities", ())):
            return tr("含剧透 · 点击查看")
        return captions[0].text.splitlines()[0]

    @property
    def names(self):
        return [item.stem for item in self.items if item.stem]

    @property
    def media_kind(self):
        kinds = {item.kind for item in self.items}
        return "视频" if kinds == {"messageVideo"} else "图片" if kinds == {"messagePhoto"} else "混合"

    def label(self, fallback):
        if self.title:
            return self.title
        if fallback == "filename" and self.names:
            return self.names[0] + (tr(' 等 {0} 项').format(len(self.items)) if len(self.items) > 1 else "")
        if fallback == "date":
            return f"{self.date} · {self.media_kind} {self.first.id}"
        return ""


def reference(media):
    return {"chat_id": media.chat, "message_id": media.id}


def with_link(client, group, *, single=False):
    first = group.first
    try:
        props = client.request({"@type": "getMessageProperties", **reference(first)})
        if not props.get("can_get_link"):
            return replace(group, error=tr("无链接权限"))
        result = client.request({
            "@type": "getMessageLink", **reference(first), "media_timestamp": 0,
            "checklist_task_id": 0, "poll_option_id": "", "for_album": bool(first.album) and not single,
            "in_message_thread": bool(first.topic),
        })
        return replace(group, link=result["link"], public=result.get("is_public", False))
    except RuntimeError as error:
        return replace(group, error=str(error))


class ScanGroups(list):
    """High-water mark for fully scanned, stable messages (including text)."""
    scanned_id = 0



def read_groups(client, source, cancelled, *, since=None, until=None, maximum=0,
                after_id=0, single=False, links=True, progress=lambda count: None, interval=0):
    """Newest first. Carry the last album over page and date/count boundaries."""
    chat = source["chat_id"]
    topic = source.get("forum_topic_id", 0)
    query = {"@type": "getChatHistory", "chat_id": chat, "offset": 0, "limit": 100, "only_local": False}
    if topic:
        query.pop("only_local")
        query.update({"@type": "getForumTopicHistory", "forum_topic_id": topic})
    cursor = 0
    batch = []
    groups = ScanGroups()
    unstable = False
    seen = 0
    topics = {}

    def flush():
        if not batch:
            return False
        group = Group(tuple(reversed(batch)))
        batch.clear()
        if not any(item.kind in {"messagePhoto", "messageVideo"} for item in group.items):
            return False
        if group.first.id <= after_id or (since and group.date < since):
            return True
        if until and group.date > until:
            return False
        if cancelled():
            raise InterruptedError(tr("已取消扫描"))
        if group.first.topic:
            tid = group.first.topic
            if tid not in topics:
                try:
                    info = client.request({"@type": "getForumTopic", "chat_id": chat, "forum_topic_id": tid})
                    topics[tid] = (info.get("info") or {}).get("name") or tr('话题 {0}').format(tid)
                except RuntimeError:
                    topics[tid] = tr('话题 {0}').format(tid)
            group = replace(group, topic_name=topics[tid])
        groups.append(with_link(client, group, single=single) if links else group)
        return 0 < maximum <= len(groups)

    while True:
        if cancelled():
            raise InterruptedError(tr("已取消扫描"))
        if cursor and interval:
            from .transfers import wait
            wait(interval, cancelled, progress)
        page = client.request({**query, "from_message_id": cursor})["messages"]
        previous = cursor
        for message in page:
            mid = message["id"]
            if cursor and mid >= cursor:
                continue
            cursor = mid
            seen += 1
            if message.get("sending_state") or message.get("scheduling_state"):
                unstable = True
                groups.scanned_id = 0
            elif not unstable and message["chat_id"] == chat:
                groups.scanned_id = max(groups.scanned_id, mid)
            album = int(message.get("media_album_id") or 0)
            if batch and (not album or album != batch[0].album) and flush():
                return groups
            if mid <= after_id and not batch:
                return groups
            if message["chat_id"] != chat or message.get("sending_state") or message.get("scheduling_state"):
                continue
            if topic and (message.get("topic_id") or {}).get("forum_topic_id", topic) != topic:
                continue
            if since and not batch and datetime.fromtimestamp(message["date"]).date() < since:
                return groups
            if message["content"]["@type"] not in {"messagePhoto", "messageVideo"} and (not album or single):
                continue
            batch.append(Media.read(message))
            if (single or not album) and flush():
                return groups
        progress(seen)
        if not page or cursor == previous:
            # TDLib can return just the anchor at the beginning of history.
            if page and any(m["id"] != cursor for m in page):
                raise RuntimeError(tr("历史游标未前进，请重新扫描"))
            flush()
            return groups
