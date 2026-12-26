"""Build offline previews from verified receipts, scoped by account and destination."""

from datetime import datetime
from pathlib import PureWindowsPath
from ..core.archive import database
from ..i18n import label as L
from .message_history import Group, Media, with_link
from .rich_text import formatted
from .message_actions import check_account


def sources():
    with database().read() as db:
        return db.execute(
            "SELECT coalesce(account,0),chat,topic,count(*) FROM upload_file_history "
            "WHERE mid>0 GROUP BY 1,2,3 ORDER BY 4 DESC"
        ).fetchall()


def groups(identity, mode, stop=lambda: False):
    _, chat, topic = identity
    bins = {}
    seen = set()
    with database().read() as db:
        rows = db.execute(
            "SELECT mid,path,sent,attempt FROM upload_file_history "
            "WHERE coalesce(account,0)=? AND chat=? AND topic=? AND mid>0 ORDER BY mid",
            identity,
        )
        for mid, path, sent, attempt in rows:
            if stop():
                raise InterruptedError
            if mid in seen:
                continue
            seen.add(mid)
            file = PureWindowsPath(path)
            stamp = (
                datetime.fromisoformat(sent).astimezone()
                if sent
                else datetime.fromtimestamp(86400)
            )
            video = file.suffix.lower() in {
                ".mp4",
                ".m4v",
                ".mov",
                ".avi",
                ".mkv",
                ".webm",
                ".ts",
                ".m2ts",
            }
            key, label = {
                "folder": (str(file.parent), file.parent.name),
                "kind": (video, L("视频", "Videos") if video else L("图片", "Photos")),
                "day": (stamp.date(), str(stamp.date())),
                "month": (stamp.strftime("%Y-%m"), stamp.strftime("%Y-%m")),
                "album": (attempt, file.stem),
            }[mode]
            bins.setdefault(key, []).append(
                Media(
                    chat,
                    mid,
                    0,
                    int(stamp.timestamp()),
                    topic,
                    "messageVideo" if video else "messagePhoto",
                    formatted(label or file.stem),
                    False,
                    file.name,
                    0,
                    0,
                )
            )
    return sorted(
        (Group(tuple(values)) for values in bins.values()),
        key=lambda g: g.first.id,
        reverse=True,
    )


def resolve(client, plan, selected, stop, report):
    check_account(client, plan["account"])
    from .catalog import entry

    rows = []
    for group, title in selected:
        if stop():
            raise InterruptedError
        m = group.first
        raw = client.request(
            {"@type": "getMessage", "chat_id": m.chat, "message_id": m.id}
        )
        if (
            raw.get("chat_id") != m.chat
            or raw.get("id") != m.id
            or (raw.get("topic_id") or {}).get("forum_topic_id", 0) != m.topic
            or raw.get("content", {}).get("@type")
            not in {"messagePhoto", "messageVideo", "messageDocument"}
        ):
            raise ValueError(L("原消息已变更", "Original message changed"))
        rows.append(entry(with_link(client, group, single=True), title, True))
        report(len(rows))
    return rows


def discover(client, target, stop, report):
    from .transfers import request

    source = target["chat_id"]
    topic = target.get("forum_topic_id")
    query = dict(chat_id=source, offset=0, limit=100)
    if topic:
        query.update({"@type": "getForumTopicHistory", "forum_topic_id": topic})
    else:
        query.update({"@type": "getChatHistory", "only_local": False})
    cursor = 0
    results = []
    for _ in range(10):
        old = cursor
        for raw in request(client, dict(query, from_message_id=cursor), stop, report)[
            "messages"
        ]:
            if cursor and raw["id"] >= cursor:
                continue
            cursor = raw["id"]
            text = raw["content"].get("text") or {}
            if not isinstance(text, dict):
                continue
            links = [
                e["type"].get("url", "")
                for e in text.get("entities", ())
                if e["type"]["@type"] == "textEntityTypeTextUrl"
            ]
            if (
                raw.get("is_outgoing")
                and raw.get("chat_id") == source
                and (raw.get("topic_id") or {}).get("forum_topic_id", 0) == (topic or 0)
                and any(url.startswith(("https://t.me/", "tg://")) for url in links)
                and text.get("text")
            ):
                results.append(dict(id=cursor, text=text))
        if old == cursor:
            break
    return results
