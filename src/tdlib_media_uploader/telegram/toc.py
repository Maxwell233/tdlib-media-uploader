# -*- coding: utf-8 -*-
"""Directory (table-of-contents) messages for channels, supergroups and topics.

Qt-free.  This module turns uploaded-media checkpoint records or a Telegram
chat history into titled groups, resolves each group's message link, and
paginates the entries into Telegram-sized ``inputMessageText`` payloads whose
titles carry ``textEntityTypeTextUrl`` hyperlinks.  Entity offsets are
expressed in UTF-16 code units, exactly as TDLib expects.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlparse

from .rate_limit import (
    DEFAULT_MAX_RATE_WAIT, RequestPacer, call_paced,
)
from .scan_scope import (
    ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope,
)


TOC_TITLE_DEFAULT = "📑 目录"
MESSAGE_TEXT_LIMIT = 4096
# Telegram stores only the first 100 text entities of a message and silently
# drops the rest, which would strip the hyperlinks of later directory entries.
MAX_MESSAGE_ENTITIES = 100
TITLE_LIMIT = 72
DEFAULT_HISTORY_LIMIT = 300
MAX_HISTORY_LIMIT = 2000

GROUPING_LABELS: dict[str, str] = {
    "album": "按相册（每次上传的 Album）",
    "day": "按日期（天）",
    "month": "按月",
    "folder": "按来源目录",
    "kind": "按媒体类型",
}
LOCAL_GROUPINGS = ("album", "day", "month", "folder", "kind")
HISTORY_GROUPINGS = ("album", "day", "month")
GROUPINGS = tuple(GROUPING_LABELS.items())
SOURCE_MODES = (("local", "本地上传记录（离线可用）"), ("history", "Telegram 聊天历史"))

# Entry formatting: which optional pieces appear after the linked title.
TIME_MODES: tuple[tuple[str, str], ...] = (
    ("datetime", "日期 + 时间"),
    ("date", "仅日期"),
    ("none", "不显示时间"),
)
TIME_MODE_KEYS = tuple(key for key, _label in TIME_MODES)

# Entry layout: how consecutive entries share lines inside a directory message.
# "flow" is the compact default: entries sit on one paragraph separated by a bar
# and wrap naturally in the Telegram bubble instead of one forced line each.
LAYOUT_MODES: tuple[tuple[str, str], ...] = (
    ("flow", "连续排列（省空间）"),
    ("two", "每行 2 条"),
    ("three", "每行 3 条"),
    ("lines", "每行 1 条（列表）"),
)
LAYOUT_MODE_KEYS = tuple(key for key, _label in LAYOUT_MODES)
_LAYOUT_PER_LINE = {"flow": 0, "two": 2, "three": 3, "lines": 1}
_INLINE_SEPARATOR = " ｜ "

_KIND_NAMES = {"video": "视频", "image": "图片", "mixed": "混合"}
_MEDIA_CONTENT_TYPES = frozenset({
    "messagePhoto", "messageVideo", "messageAnimation", "messageDocument",
    "messageAudio", "messageVoiceNote", "messageVideoNote",
})
_TEXT_CONTENT_TYPES = frozenset({"messageText"})


class TocCancelled(RuntimeError):
    """The user stopped extraction or sending."""


class TocSendUnknown(RuntimeError):
    """A directory message may have been delivered but could not be confirmed."""

    def __init__(self, message: str, sent: Sequence[Mapping[str, Any]] = ()):
        super().__init__(message)
        self.sent = [dict(item) for item in sent]


class TocPartialSend(RuntimeError):
    """Some pages were confirmed, then a later page was definitively rejected."""

    def __init__(self, message: str, sent: Sequence[Mapping[str, Any]] = ()):
        super().__init__(message)
        self.sent = [dict(item) for item in sent]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def utf16_length(text: str) -> int:
    """Length of *text* in UTF-16 code units (TDLib entity offsets)."""
    return len(text.encode("utf-16-le")) // 2


def _fit_text(text: str, max_units: int) -> str:
    """Trim *text* to at most *max_units* UTF-16 units, adding an ellipsis."""
    max_units = int(max_units)
    if max_units <= 0 or not text:
        return ""
    if utf16_length(text) <= max_units:
        return text
    if max_units == 1:
        return "…"
    limit = max_units - 1
    out: list[str] = []
    used = 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > limit:
            break
        out.append(char)
        used += width
    return "".join(out).rstrip() + "…"


def clean_title(text: Any, *, limit: int = TITLE_LIMIT) -> str:
    """Return the first non-empty line of *text* as a compact single-line title."""
    if not isinstance(text, str):
        return ""
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return ""


def _parse_when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    try:
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()  # naive timestamps are local time
        else:
            parsed = parsed.astimezone()
    except (OverflowError, OSError, ValueError):
        return None
    return parsed


def _format_when(when: datetime | None, pattern: str) -> str:
    return when.strftime(pattern) if when is not None else ""


def _valid_url(url: Any) -> bool:
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _path_leaf(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


# ---------------------------------------------------------------------------
# Message links
# ---------------------------------------------------------------------------

def fallback_message_url(chat_id: int, message_id: int, *, topic_id: int = 0) -> str:
    """Offline ``t.me/c`` link format for private supergroups and channels."""
    chat_id, message_id, topic_id = _int(chat_id), _int(message_id), _int(topic_id)
    if message_id <= 0 or chat_id > -1000000000000:
        # Basic groups or chats without a -100… identifier have no t.me/c link.
        return ""
    internal = -chat_id - 1000000000000
    base = f"https://t.me/c/{internal}"
    if topic_id > 0:
        return f"{base}/{topic_id}/{message_id}"
    return f"{base}/{message_id}"


def message_link(
    request: Callable[[dict], Any],
    chat_id: int,
    message_id: int,
    *,
    for_album: bool = False,
    in_thread: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> str:
    """Ask TDLib for the canonical message link (``getMessageLink``).

    Returns an empty string when TDLib answers without a link; TDLib errors
    propagate so callers can decide whether to fall back.
    """
    from .tdlib_common import TDLibError

    base = {
        "@type": "getMessageLink",
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "media_timestamp": 0,
        "for_album": bool(for_album),
        "in_message_thread": bool(in_thread),
    }
    queries = ({**base, "checklist_task_id": 0, "poll_option_id": ""}, base)
    last_error: TDLibError | None = None
    for query in queries:
        if cancelled is not None and cancelled():
            raise TocCancelled("已取消提取")
        try:
            response = request(query)
        except TDLibError as exc:
            last_error = exc
            # Older TDLib builds may not know the newer optional fields.
            if len(query) > len(base) and exc.code == 400:
                continue
            raise
        link = response.get("link") if isinstance(response, dict) else ""
        return link if isinstance(link, str) and _valid_url(link) else ""
    if last_error is not None:
        raise last_error
    return ""


def _request_with_retry(
    request: Callable[[dict], Any],
    query: dict,
    *,
    cancelled: Callable[[], bool] | None = None,
    retries: int = 2,
    max_wait: float = 60.0,
) -> Any:
    """Honor Telegram flood waits (including long ones) and stay cancellable."""
    return call_paced(
        request, query, cancelled=cancelled,
        max_wait=max(float(max_wait), DEFAULT_MAX_RATE_WAIT),
        cancel_exc=lambda _msg: TocCancelled("已取消提取"),
    )


def resolve_group_links(
    groups: Sequence["TocGroup"],
    *,
    request: Callable[[dict], Any] | None,
    chat_id: int,
    topic_id: int = 0,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
    fallback: bool = True,
) -> tuple[list["TocGroup"], int]:
    """Attach a message link to every group; returns (resolved, omitted_count)."""
    from .tdlib_common import TDLibCancelled, TDLibError

    resolved: list[TocGroup] = []
    omitted = 0
    total = len(groups)
    in_thread = bool(_int(topic_id))
    for index, group in enumerate(groups, 1):
        if cancelled is not None and cancelled():
            raise TocCancelled("已取消提取")
        url = ""
        if request is not None:
            try:
                url = message_link(
                    request, chat_id, group.message_id,
                    for_album=group.for_album, in_thread=in_thread, cancelled=cancelled,
                )
            except TDLibCancelled as exc:
                raise TocCancelled("已取消提取") from exc
            except TDLibError:
                url = ""
        if not url and fallback:
            url = fallback_message_url(chat_id, group.message_id, topic_id=_int(topic_id))
        if url:
            resolved.append(replace(group, url=url))
        else:
            omitted += 1
        if progress is not None:
            progress(index, total)
    return resolved, omitted


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TocFormatOptions:
    """Which optional details each directory entry shows after its title, and
    how consecutive entries are laid out.

    Only the subtitle and the separators between entries change; the linked
    title, the message header and Telegram pagination stay intact.  Detail
    defaults reproduce the original full format (``3 个文件 · 2026-10-03 09:12``)
    while the default ``flow`` layout keeps several entries on one line to
    avoid wasting a full line per title.
    """

    include_index: bool = True
    include_count: bool = True
    include_albums: bool = True
    time_mode: str = "datetime"
    layout: str = "flow"

    def normalized(self) -> "TocFormatOptions":
        mode = str(self.time_mode or "datetime").strip().lower()
        if mode not in TIME_MODE_KEYS:
            mode = "datetime"
        layout = str(self.layout or "flow").strip().lower()
        if layout not in LAYOUT_MODE_KEYS:
            layout = "flow"
        return TocFormatOptions(
            include_index=bool(self.include_index),
            include_count=bool(self.include_count),
            include_albums=bool(self.include_albums),
            time_mode=mode,
            layout=layout,
        )

    def to_dict(self) -> dict[str, Any]:
        normalized = self.normalized()
        return {
            "include_index": bool(self.include_index),
            "include_count": bool(self.include_count),
            "include_albums": bool(self.include_albums),
            "time_mode": normalized.time_mode,
            "layout": normalized.layout,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "TocFormatOptions":
        if isinstance(value, TocFormatOptions):
            return value.normalized()
        if not isinstance(value, Mapping):
            return cls()
        defaults = cls()
        return cls(
            include_index=bool(value.get("include_index", defaults.include_index)),
            include_count=bool(value.get("include_count", defaults.include_count)),
            include_albums=bool(value.get("include_albums", defaults.include_albums)),
            time_mode=value.get("time_mode", defaults.time_mode),
            layout=value.get("layout", defaults.layout),
        ).normalized()


@dataclass(frozen=True)
class TocGroup:
    """One directory line: a group title, its leader message and subtitle."""

    key: str
    title: str
    message_id: int
    count: int = 0
    subtitle: str = ""
    date_text: str = ""
    url: str = ""
    kind: str = ""
    size: int = 0
    for_album: bool = False
    source: str = ""
    alternate: str = ""
    # Structured subtitle parts (filled by the extractors) so the entry can be
    # re-rendered without re-reading the chat when formatting options change.
    unit: str = ""
    albums: int = 0
    when_iso: str = ""
    when_has_time: bool = False
    when_prefix: str = ""
    meta_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "title": self.title, "message_id": self.message_id,
            "count": self.count, "subtitle": self.subtitle, "date_text": self.date_text,
            "url": self.url, "kind": self.kind, "size": self.size,
            "for_album": self.for_album, "source": self.source, "alternate": self.alternate,
            "unit": self.unit, "albums": self.albums, "when_iso": self.when_iso,
            "when_has_time": self.when_has_time, "when_prefix": self.when_prefix,
            "meta_ready": self.meta_ready,
        }


def format_entry_subtitle(group: TocGroup, options: TocFormatOptions | None = None) -> str:
    """Render the optional `` · count · albums · time`` suffix of one entry."""
    options = options.normalized() if isinstance(options, TocFormatOptions) else TocFormatOptions()
    if not group.meta_ready:
        return " ".join(str(group.subtitle or "").split())
    parts: list[str] = []
    if options.include_count and group.count > 0:
        parts.append(f"{group.count} {group.unit or '个文件'}")
    if options.include_albums and group.albums > 0:
        parts.append(f"{group.albums} 个相册")
    when = str(group.when_iso or "").strip()
    if when and options.time_mode != "none":
        if options.time_mode == "date" and group.when_has_time:
            when = when.split(" ", 1)[0].strip()
        if when:
            prefix = f" {group.when_prefix}" if group.when_prefix else ""
            parts.append(f"{when}{prefix}")
    return " · ".join(parts)


@dataclass(frozen=True)
class TocExtraction:
    """Extraction result shown by the directory-message page."""

    mode: str
    grouping: str
    target: dict = field(default_factory=dict)
    groups: tuple[TocGroup, ...] = ()
    scanned: int = 0
    omitted: int = 0
    warnings: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        return len(self.groups)


# ---------------------------------------------------------------------------
# Local checkpoint records
# ---------------------------------------------------------------------------

def _open_database(path):
    from ..core.uploader_database import UploaderDatabase

    return UploaderDatabase(Path(path))


def local_targets(database_path) -> list[dict[str, Any]]:
    """Distinct Telegram targets that already have local upload records."""
    from ..core.identity import canonical_target

    path = Path(database_path)
    if not path.is_file():
        return []
    database = _open_database(path)
    with database.read() as connection:
        rows = connection.execute(
            "SELECT s.metadata, COUNT(i.signature) FROM checkpoint_sources s "
            "LEFT JOIN checkpoint_items i ON i.source_key = s.source_key "
            "GROUP BY s.source_key"
        ).fetchall()
    buckets: dict[str, dict[str, Any]] = {}
    for raw, count in rows:
        try:
            source = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(source, dict):
            continue
        target = canonical_target(source.get("target") if isinstance(source.get("target"), dict) else {})
        if not target or _int(target.get("chat_id")) >= 0:
            continue
        key = json.dumps(target, sort_keys=True, separators=(",", ":"))
        entry = buckets.setdefault(key, {"target": target, "records": 0})
        entry["records"] += _int(count)
    return sorted(buckets.values(), key=lambda item: (-item["records"], item["target"]["chat_id"]))


def load_local_records(
    database_path, *, chat_id: int | None = None, topic_id: int | None = None,
) -> list[dict[str, Any]]:
    """Read checkpoint items for one chat (and optionally one forum topic)."""
    path = Path(database_path)
    if not path.is_file():
        return []
    database = _open_database(path)
    with database.read() as connection:
        source_rows = connection.execute(
            "SELECT source_key, metadata FROM checkpoint_sources"
        ).fetchall()
        item_rows = connection.execute(
            "SELECT source_key, metadata FROM checkpoint_items"
        ).fetchall()
    source_map: dict[str, dict] = {}
    for key, raw in source_rows:
        try:
            meta = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(meta, dict):
            source_map[key] = meta
    wanted_chat = _int(chat_id) if chat_id is not None else None
    wanted_topic = _int(topic_id) if topic_id is not None else 0
    records: list[dict[str, Any]] = []
    for source_key, raw in item_rows:
        source = source_map.get(source_key)
        if not source:
            continue
        target = source.get("target") if isinstance(source.get("target"), dict) else {}
        if wanted_chat is not None and _int(target.get("chat_id")) != wanted_chat:
            continue
        if wanted_topic:
            if (target.get("target_mode") != "forum_topic"
                    or _int(target.get("forum_topic_id")) != wanted_topic):
                continue
        try:
            meta = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        message_id = _int(meta.get("message_id"))
        if message_id <= 0:
            continue
        records.append({
            "source_key": str(source_key),
            "kind": str(source.get("kind") or ""),
            "source_root": str(source.get("source_root") or ""),
            "chat_id": _int(target.get("chat_id")),
            "target": target,
            "message_id": message_id,
            "size": max(0, _int(meta.get("size"))),
            "media_kind": str(meta.get("media_kind") or ""),
            "group_name": str(meta.get("group_name") or ""),
            "month_key": str(meta.get("month_key") or ""),
            "sent_at": meta.get("sent_at"),
            "capture_time": meta.get("capture_time"),
            "relative_path": str(meta.get("relative_path") or ""),
        })
    return records


def _record_when(record: Mapping[str, Any]) -> datetime | None:
    return _parse_when(record.get("capture_time")) or _parse_when(record.get("sent_at"))


def _album_bucket_key(record: Mapping[str, Any]) -> str:
    sent_at = str(record.get("sent_at") or "")
    if sent_at:
        return f"{record.get('source_key', '')}|{sent_at}"
    return f"{record.get('source_key', '')}|m{record.get('message_id', 0)}"


def _album_title(record: Mapping[str, Any]) -> str:
    for candidate in (record.get("group_name"), record.get("month_key")):
        value = str(candidate or "").strip()
        if value:
            return value
    folder = _path_leaf(record.get("source_root") or "")
    if folder:
        return folder
    relative = str(record.get("relative_path") or "")
    parent = relative.replace("\\", "/").rsplit("/", 1)[0].strip("/") if "/" in relative.replace("\\", "/") else ""
    if parent:
        return parent.rsplit("/", 1)[-1]
    return "未命名分组"


def _dedupe_titles(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Disambiguate repeated group titles (date, then first file, then message id)."""
    counts = Counter(entry["title"] for entry in entries)
    for entry in entries:
        if counts[entry["title"]] <= 1:
            continue
        if entry.get("date_text"):
            entry["title"] = f"{entry['title']} · {entry['date_text']}"
    counts = Counter(entry["title"] for entry in entries)
    if any(count > 1 for count in counts.values()):
        for entry in entries:
            if counts[entry["title"]] > 1 and entry.get("alternate"):
                entry["title"] = f"{entry['title']} · {entry['alternate']}"
        counts = Counter(entry["title"] for entry in entries)
    for entry in entries:
        if counts[entry["title"]] > 1:
            entry["title"] = f"{entry['title']} · #{entry['message_id']}"
    return entries


def group_local_records(records: Iterable[Mapping[str, Any]], grouping: str = "album") -> list[TocGroup]:
    """Group local checkpoint records by album, day, month, folder or kind."""
    if grouping not in LOCAL_GROUPINGS:
        raise ValueError(f"未知分组方式：{grouping}")
    buckets: dict[Any, list[dict[str, Any]]] = {}
    for raw in records:
        record = dict(raw)
        when = _record_when(record)
        record["_when"] = when
        if grouping == "album":
            key: Any = ("album", _album_bucket_key(record))
        elif grouping == "day":
            key = ("day", _format_when(when, "%Y-%m-%d") or "unknown")
        elif grouping == "month":
            key = ("month", (_format_when(when, "%Y-%m") or str(record.get("month_key") or "").strip() or "unknown"))
        elif grouping == "folder":
            key = ("folder", record.get("source_key") or record.get("source_root") or "")
        else:
            key = ("kind", record.get("kind") or record.get("media_kind") or "unknown")
        buckets.setdefault(key, []).append(record)

    entries: list[tuple[float, int, dict[str, Any]]] = []
    for (dimension, value), rows in buckets.items():
        rows.sort(key=lambda r: r["message_id"])
        dates = [r["_when"] for r in rows if r.get("_when") is not None]
        when = min(dates) if dates else _parse_when(rows[0].get("sent_at"))
        count = len(rows)
        size = sum(r.get("size", 0) for r in rows)
        message_id = min(r["message_id"] for r in rows)
        albums = len({_album_bucket_key(r) for r in rows})
        kind = str(rows[0].get("kind") or rows[0].get("media_kind") or "")
        key_text = f"{dimension}:{value}"
        if dimension == "album":
            title = _album_title(rows[0])
            date_text = _format_when(when, "%Y-%m-%d %H:%M")
            subtitle = f"{count} 个文件" + (f" · {date_text}" if date_text else "")
            leaf = _path_leaf(rows[0].get("relative_path") or "")
            alternate = leaf.rsplit(".", 1)[0].strip() if "." in leaf else leaf.strip()
            entry = {
                "key": key_text, "title": title, "message_id": message_id, "count": count,
                "subtitle": subtitle, "date_text": date_text, "kind": kind, "size": size,
                "for_album": count > 1, "source": _album_title(rows[0]),
                "alternate": _fit_text(alternate, 28),
                "unit": "个文件", "albums": 0, "when_iso": date_text,
                "when_has_time": bool(date_text), "when_prefix": "", "meta_ready": True,
            }
        elif dimension == "day":
            date_text = "" if value == "unknown" else str(value)
            entry = {
                "key": key_text, "title": date_text or "日期未知", "message_id": message_id,
                "count": count, "subtitle": f"{count} 个文件", "date_text": date_text,
                "kind": "", "size": size, "for_album": False, "source": "",
                "unit": "个文件", "albums": 0, "when_iso": "",
                "when_has_time": False, "when_prefix": "", "meta_ready": True,
            }
        elif dimension == "month":
            date_text = "" if value == "unknown" else str(value)
            entry = {
                "key": key_text, "title": date_text or "月份未知", "message_id": message_id,
                "count": count, "subtitle": f"{count} 个文件", "date_text": date_text,
                "kind": "", "size": size, "for_album": False, "source": "",
                "unit": "个文件", "albums": 0, "when_iso": "",
                "when_has_time": False, "when_prefix": "", "meta_ready": True,
            }
        elif dimension == "folder":
            sample = rows[0]
            title = _path_leaf(sample.get("source_root") or "") or "未命名来源"
            date_text = _format_when(when, "%Y-%m-%d")
            subtitle = f"{count} 个文件 · {albums} 个相册" + (f" · {date_text} 起" if date_text else "")
            entry = {
                "key": key_text, "title": title, "message_id": message_id, "count": count,
                "subtitle": subtitle, "date_text": date_text, "kind": kind, "size": size,
                "for_album": False, "source": str(sample.get("source_root") or ""),
                "unit": "个文件", "albums": albums, "when_iso": date_text,
                "when_has_time": False, "when_prefix": "起", "meta_ready": True,
            }
        else:
            title = _KIND_NAMES.get(value, "媒体")
            date_text = _format_when(when, "%Y-%m-%d")
            subtitle = f"{count} 个文件 · {albums} 个相册" + (f" · {date_text} 起" if date_text else "")
            entry = {
                "key": key_text, "title": title, "message_id": message_id, "count": count,
                "subtitle": subtitle, "date_text": date_text, "kind": kind, "size": size,
                "for_album": False, "source": "",
                "unit": "个文件", "albums": albums, "when_iso": date_text,
                "when_has_time": False, "when_prefix": "起", "meta_ready": True,
            }
        sort_value = when.timestamp() if when is not None else float("inf")
        entries.append((sort_value, message_id, entry))

    entries.sort(key=lambda item: (item[0], item[1]))
    ordered = _dedupe_titles([entry for _, _, entry in entries])
    return [TocGroup(**entry) for entry in ordered]


def extract_local_groups(
    database_path,
    *,
    target: Mapping[str, Any],
    grouping: str = "album",
    request: Callable[[dict], Any] | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> TocExtraction:
    """Build TOC groups from local upload records for one Telegram target."""
    from ..core.identity import canonical_target

    if grouping not in LOCAL_GROUPINGS:
        raise ValueError(f"未知分组方式：{grouping}")
    target = canonical_target(dict(target or {}))
    chat_id = _int(target.get("chat_id"))
    if chat_id >= 0:
        raise ValueError("请选择频道或超级群")
    topic_id = _int(target.get("forum_topic_id")) if target.get("target_mode") == "forum_topic" else 0
    if progress is not None:
        progress("正在读取本地上传记录…")
    records = load_local_records(database_path, chat_id=chat_id, topic_id=topic_id)
    groups = group_local_records(records, grouping)
    if progress is not None:
        progress(f"已读取 {len(records)} 条记录、{len(groups)} 个分组，正在生成消息链接…")
    resolved, omitted = resolve_group_links(
        groups, request=request, chat_id=chat_id, topic_id=topic_id, cancelled=cancelled,
        progress=(lambda done, total: progress(f"正在生成消息链接… {done}/{total}"))
        if progress is not None else None, fallback=True,
    )
    warnings: list[str] = []
    if not records:
        warnings.append("该目标在本地上传记录中没有已上传的媒体消息。")
    if omitted:
        warnings.append(f"{omitted} 个分组缺少可用的消息链接，已跳过。")
    return TocExtraction(
        mode="local", grouping=grouping, target=target, groups=tuple(resolved),
        scanned=len(records), omitted=omitted, warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Telegram chat history
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HistoryMessage:
    message_id: int
    date: int
    album_id: int
    title: str
    content_type: str


def history_message_from_tdlib(message: Any) -> HistoryMessage | None:
    """Convert a TDLib ``message`` into the fields a directory needs."""
    if not isinstance(message, dict):
        return None
    message_id = _int(message.get("id"))
    if message_id <= 0:
        return None
    content = message.get("content")
    if not isinstance(content, dict):
        return None
    content_type = str(content.get("@type") or "")
    if content_type in _TEXT_CONTENT_TYPES:
        formatted = content.get("text")
        raw_text = formatted.get("text") if isinstance(formatted, dict) else ""
    elif content_type in _MEDIA_CONTENT_TYPES:
        formatted = content.get("caption")
        raw_text = formatted.get("text") if isinstance(formatted, dict) else ""
    else:
        return None
    return HistoryMessage(
        message_id=message_id, date=_int(message.get("date")),
        album_id=_int(message.get("media_album_id")),
        title=clean_title(raw_text), content_type=content_type,
    )


def _message_topic_id(message: Mapping[str, Any]) -> int:
    topic = message.get("topic_id")
    if isinstance(topic, dict) and topic.get("@type") == "messageTopicForum":
        return _int(topic.get("forum_topic_id"))
    return 0


def _history_group_key(item: HistoryMessage, grouping: str) -> str:
    if grouping == "album":
        return f"a{item.album_id}" if item.album_id else f"m{item.message_id}"
    when = _history_when(item)
    return _format_when(when, "%Y-%m-%d" if grouping == "day" else "%Y-%m") or "unknown"


def fetch_chat_history(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    limit: int = DEFAULT_HISTORY_LIMIT,
    grouping: str = "album",
    scope: ScanScope | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> list[HistoryMessage]:
    """Page ``getChatHistory`` (newest first) until *scope* is satisfied."""
    effective = (
        scope.normalized() if isinstance(scope, ScanScope)
        else ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=limit)
    )
    target_messages = (
        effective.count
        if effective.mode == COUNT_MODE and effective.unit == MESSAGE_UNIT else None
    )
    target_groups = (
        effective.count
        if effective.mode == COUNT_MODE and effective.unit == GROUP_UNIT else None
    )
    topic_id = _int(topic_id) if topic_id else 0
    unlimited = effective.mode in {ALL_MODE, TIME_MODE}
    max_raw = 200000 if unlimited else max(effective.count * 8, 2000)
    collected: list[HistoryMessage] = []
    seen_ids: set[int] = set()
    group_keys: set[str] = set()
    finishing_key: str | None = None
    reached_group_target = False
    reached_old_limit = False
    from_id = 0
    raw_seen = 0
    legacy = target_messages is not None
    pacer = RequestPacer(scan_interval)

    def _report(_text: str) -> None:
        if progress is not None:
            progress(len(collected), target_messages or len(collected))

    while True:
        if cancelled is not None and cancelled():
            raise TocCancelled("已取消提取")
        if target_messages is not None and len(collected) >= target_messages:
            break
        if reached_group_target or reached_old_limit:
            break
        batch_size = 100
        response = call_paced(
            request, {
                "@type": "getChatHistory", "chat_id": int(chat_id), "from_message_id": from_id,
                "offset": 0, "limit": batch_size, "only_local": False,
            },
            pacer=pacer, cancelled=cancelled, progress=_report,
            max_wait=max_rate_wait,
            cancel_exc=lambda _msg: TocCancelled("已取消提取"),
        )
        messages = response.get("messages") if isinstance(response, dict) else None
        if not isinstance(messages, list) or not messages:
            break
        advanced = False
        for raw in messages:
            if not isinstance(raw, dict):
                continue
            message_id = _int(raw.get("id"))
            if message_id <= 0 or message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            from_id = message_id
            advanced = True
            raw_seen += 1
            if topic_id and _message_topic_id(raw) != topic_id:
                continue
            if effective.mode == TIME_MODE and not effective.matches_date(_int(raw.get("date"))):
                date = _int(raw.get("date"))
                if effective.start_ts and date and date < effective.start_ts:
                    reached_old_limit = True
                    break
                continue
            item = history_message_from_tdlib(raw)
            if item is None:
                continue
            key = _history_group_key(item, grouping)
            if finishing_key is not None:
                if key == finishing_key:
                    collected.append(item)
                    continue
                reached_group_target = True
                break
            collected.append(item)
            if target_messages is not None and len(collected) >= target_messages:
                break
            if target_groups is not None:
                group_keys.add(key)
                if len(group_keys) >= target_groups:
                    # Keep the boundary group intact (all photos of one album,
                    # or all messages of the boundary day/month).
                    finishing_key = key
                    break
        if progress is not None:
            progress(len(collected), target_messages or len(collected))
        if (legacy and len(messages) < batch_size) or not advanced or from_id <= 1 or reached_group_target or reached_old_limit:
            break
        if raw_seen >= max_raw:
            break
    return collected


def _history_when(message: HistoryMessage) -> datetime | None:
    if message.date <= 0:
        return None
    try:
        return datetime.fromtimestamp(message.date, tz=timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


def group_history_messages(
    messages: Iterable[HistoryMessage], grouping: str = "album",
) -> list[TocGroup]:
    """Group chat-history messages by media album, day or month."""
    if grouping not in HISTORY_GROUPINGS:
        raise ValueError(f"未知分组方式：{grouping}")
    messages = list(messages)
    if grouping == "album":
        buckets: dict[str, list[HistoryMessage]] = {}
        for message in messages:
            key = f"a{message.album_id}" if message.album_id else f"m{message.message_id}"
            buckets.setdefault(key, []).append(message)
        entries: list[dict[str, Any]] = []
        for key, rows in buckets.items():
            rows.sort(key=lambda m: m.message_id)
            leader = rows[0]
            when = _history_when(leader)
            date_text = _format_when(when, "%Y-%m-%d %H:%M")
            title = next((m.title for m in rows if m.title), "")
            if not title:
                if leader.album_id:
                    title = "媒体相册"
                elif leader.content_type in _MEDIA_CONTENT_TYPES:
                    title = "媒体消息"
                else:
                    title = "消息"
            count = len(rows)
            entries.append({
                "key": f"album:{key}", "title": title, "message_id": leader.message_id,
                "count": count, "subtitle": f"{count} 条消息" + (f" · {date_text}" if date_text else ""),
                "date_text": date_text, "kind": "", "size": 0,
                "for_album": bool(leader.album_id) and count > 1, "source": key,
                "unit": "条消息", "albums": 0, "when_iso": date_text,
                "when_has_time": bool(date_text), "when_prefix": "", "meta_ready": True,
            })
        entries.sort(key=lambda e: e["message_id"])
        ordered = _dedupe_titles(entries)
        return [TocGroup(**entry) for entry in ordered]

    pattern = "%Y-%m-%d" if grouping == "day" else "%Y-%m"
    buckets = {}
    when_by_key: dict[str, datetime | None] = {}
    for message in messages:
        when = _history_when(message)
        key = _format_when(when, pattern) or "unknown"
        buckets.setdefault(key, []).append(message)
        if when is not None:
            current = when_by_key.get(key)
            when_by_key[key] = when if current is None or when < current else current
    entries = []
    for key, rows in buckets.items():
        rows.sort(key=lambda m: m.message_id)
        date_text = "" if key == "unknown" else key
        entries.append({
            "key": f"{grouping}:{key}", "title": date_text or ("日期未知" if grouping == "day" else "月份未知"),
            "message_id": rows[0].message_id, "count": len(rows),
            "subtitle": f"{len(rows)} 条消息", "date_text": date_text,
            "kind": "", "size": 0, "for_album": False, "source": key,
            "unit": "条消息", "albums": 0, "when_iso": "",
            "when_has_time": False, "when_prefix": "", "meta_ready": True,
        })
    entries.sort(key=lambda e: (
        when_by_key.get(e["source"]).timestamp() if when_by_key.get(e["source"]) is not None else float("inf"),
        e["message_id"],
    ))
    return [TocGroup(**entry) for entry in entries]


def extract_history_groups(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    target: Mapping[str, Any] | None = None,
    topic_id: int = 0,
    limit: int = DEFAULT_HISTORY_LIMIT,
    grouping: str = "album",
    scope: ScanScope | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> TocExtraction:
    """Extract a directory from the history of a channel / supergroup."""
    from ..core.identity import canonical_target

    if grouping not in HISTORY_GROUPINGS:
        raise ValueError(f"未知分组方式：{grouping}")
    chat_id = _int(chat_id)
    if chat_id >= 0:
        raise ValueError("请选择频道或超级群")
    topic_id = _int(topic_id) if topic_id else 0
    resolved_target = canonical_target(dict(target or {
        "target_mode": "forum_topic" if topic_id else "channel",
        "chat_id": chat_id, "forum_topic_id": topic_id,
    }))
    effective = (
        scope.normalized() if isinstance(scope, ScanScope)
        else ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=limit)
    )
    if progress is not None:
        progress(f"正在读取聊天记录（{effective.describe()}）…")
    messages = fetch_chat_history(
        request, chat_id, topic_id=topic_id, limit=limit, grouping=grouping,
        scope=effective, cancelled=cancelled,
        progress=(lambda done, total: progress(
            f"已读取 {done}/{total} 条消息…" if total else f"已读取 {done} 条消息…"
        )) if progress is not None else None,
        scan_interval=scan_interval, max_rate_wait=max_rate_wait,
    )
    groups = group_history_messages(messages, grouping)
    if progress is not None:
        progress(f"已提取 {len(messages)} 条消息、{len(groups)} 个分组，正在生成消息链接…")
    resolved, omitted = resolve_group_links(
        groups, request=request, chat_id=chat_id, topic_id=topic_id, cancelled=cancelled,
        progress=(lambda done, total: progress(f"正在生成消息链接… {done}/{total}"))
        if progress is not None else None, fallback=True,
    )
    warnings: list[str] = []
    if not messages:
        warnings.append("未在所选聊天中找到可提取的文本或媒体消息。")
    if omitted:
        warnings.append(f"{omitted} 个分组缺少可用的消息链接，已跳过。")
    return TocExtraction(
        mode="history", grouping=grouping, target=resolved_target, groups=tuple(resolved),
        scanned=len(messages), omitted=omitted, warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Directory message composition (UTF-16 entities, pagination)
# ---------------------------------------------------------------------------

def _text_entity(offset: int, length: int, entity_type: dict) -> dict:
    return {"@type": "textEntity", "offset": int(offset), "length": int(length), "type": entity_type}


def input_message_text(text: str, entities: Sequence[Mapping[str, Any]] = ()) -> dict:
    """Build a TDLib ``inputMessageText`` with link previews disabled."""
    return {
        "@type": "inputMessageText",
        "text": {
            "@type": "formattedText",
            "text": text,
            "entities": [dict(entity) for entity in entities],
        },
        "link_preview_options": {"@type": "linkPreviewOptions", "is_disabled": True},
        "clear_draft": False,
    }


def validate_toc_content(content: Any) -> None:
    """Validate an ``inputMessageText`` payload before it reaches TDLib."""
    if not isinstance(content, dict) or content.get("@type") != "inputMessageText":
        raise ValueError("目录消息内容必须是 inputMessageText")
    formatted = content.get("text")
    if not isinstance(formatted, dict) or formatted.get("@type") != "formattedText":
        raise ValueError("目录消息缺少 formattedText")
    text = formatted.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("目录消息文本不能为空")
    total = utf16_length(text)
    if total > MESSAGE_TEXT_LIMIT:
        raise ValueError(f"目录消息文本超过 {MESSAGE_TEXT_LIMIT} 字符上限（{total}）")
    entities = formatted.get("entities", [])
    if not isinstance(entities, list):
        raise ValueError("目录消息的 entities 必须是列表")
    if len(entities) > MAX_MESSAGE_ENTITIES:
        raise ValueError(
            f"目录消息文本实体超过 Telegram 的 {MAX_MESSAGE_ENTITIES} 个上限（{len(entities)}）"
        )
    for entity in entities:
        if not isinstance(entity, dict) or entity.get("@type") != "textEntity":
            raise ValueError("目录消息包含未知的文本实体")
        offset, length = entity.get("offset"), entity.get("length")
        if (type(offset) is not int or type(length) is not int
                or offset < 0 or length <= 0 or offset + length > total):
            raise ValueError("目录消息的文本实体范围无效")
        entity_type = entity.get("type")
        kind = entity_type.get("@type") if isinstance(entity_type, dict) else ""
        if kind == "textEntityTypeTextUrl":
            if not _valid_url(entity_type.get("url")):
                raise ValueError("目录消息包含无效的超链接")
        elif kind != "textEntityTypeBold":
            raise ValueError(f"目录消息包含不支持的文本样式：{kind}")


@dataclass(frozen=True)
class TocPage:
    """One Telegram message worth of directory entries."""

    text: str
    entities: tuple[dict, ...] = ()
    first_index: int = 0
    entry_count: int = 0

    def input_content(self) -> dict:
        return input_message_text(self.text, self.entities)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text, "entities": [dict(e) for e in self.entities],
            "first_index": self.first_index, "entry_count": self.entry_count,
        }


@dataclass(frozen=True)
class TocDocument:
    """A paginated directory message ready to be sent."""

    title: str
    pages: tuple[TocPage, ...] = ()
    total_entries: int = 0
    source_label: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.pages or self.total_entries <= 0

    @property
    def text(self) -> str:
        return "\n\n".join(page.text for page in self.pages)

    def contents(self) -> list[dict]:
        return [page.input_content() for page in self.pages]

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title, "total_entries": self.total_entries,
            "source_label": self.source_label, "pages": [page.to_dict() for page in self.pages],
        }


def _entry_parts(
    group: TocGroup, options: TocFormatOptions | None = None,
) -> tuple[str, str, str]:
    title = " ".join(str(group.title or "").split()).strip() or "未命名分组"
    subtitle = format_entry_subtitle(group, options)
    url = group.url if _valid_url(group.url) else ""
    return title, subtitle, url


def _layout_pages(
    entries: Sequence[TocGroup], heading: str, meta: str, total_pages: int, max_units: int,
    options: TocFormatOptions | None = None,
) -> list[TocPage]:
    options = options.normalized() if isinstance(options, TocFormatOptions) else TocFormatOptions()
    per_line = _LAYOUT_PER_LINE.get(options.layout, 0)
    pages: list[TocPage] = []
    index = 0
    count = len(entries)
    page_no = 0
    while index < count:
        page_no += 1
        header = heading if total_pages <= 1 else f"{heading}（{page_no}/{total_pages}）"
        # Reserve room for the first entry even with a very small limit.
        header = _fit_text(header, max(8, max_units - 24))
        pieces: list[str] = []
        entities: list[dict] = []
        used = 0

        def add(text: str, entity: tuple[str, str | None] | None = None):
            nonlocal used
            if not text:
                return
            offset = used
            pieces.append(text)
            used += utf16_length(text)
            if entity is not None:
                kind, value = entity
                entity_type = ({"@type": "textEntityTypeBold"} if kind == "bold"
                               else {"@type": "textEntityTypeTextUrl", "url": value})
                entities.append(_text_entity(offset, utf16_length(text), entity_type))

        add(header, ("bold", None))
        meta_added = False
        if page_no == 1 and meta:
            meta_budget = max_units - used - 2 - 28
            if meta_budget >= 6:
                add("\n")
                add(_fit_text(meta, meta_budget))
                meta_added = True
        first_index = index
        on_page = 0
        while index < count:
            title, subtitle, url = _entry_parts(entries[index], options)
            prefix = f"{index + 1}. " if options.include_index else ""
            suffix = f" · {subtitle}" if subtitle else ""
            if on_page == 0:
                # The original list layout kept a blank line before the first entry;
                # compact layouts start right below the meta line to save a line.
                separator = "\n\n" if per_line == 1 else "\n"
            elif per_line == 1 or (per_line and on_page % per_line == 0):
                separator = "\n"
            else:
                separator = _INLINE_SEPARATOR
            remaining = max_units - used - utf16_length(separator)
            full_units = utf16_length(prefix) + utf16_length(title) + utf16_length(suffix)
            # Telegram keeps at most 100 entities per message (the bold heading
            # plus one link per entry here). Start a new page before the cap so
            # later entries never lose their hyperlink.
            if on_page > 0 and len(entities) + (1 if url else 0) > MAX_MESSAGE_ENTITIES:
                break
            if full_units <= remaining:
                add(separator)
                add(prefix)
                add(title, ("url", url) if url else None)
                add(suffix)
                index += 1
                on_page += 1
                continue
            if on_page == 0:
                if meta_added and full_units <= max_units - 28:
                    # The entry fits a fresh page; keep it whole on the next one.
                    break
                # A single entry does not fit an empty page: truncate it.
                avail = remaining - utf16_length(prefix)
                if avail >= 4:
                    shown_title = _fit_text(title, avail)
                    shown_suffix = ""
                    if suffix and utf16_length(shown_title) < avail - 2:
                        shown_suffix = _fit_text(suffix, avail - utf16_length(shown_title))
                    add(separator)
                    add(prefix)
                    add(shown_title, ("url", url) if url else None)
                    add(shown_suffix)
                    index += 1
                    on_page += 1
                break
            break
        if on_page == 0:
            raise ValueError("目录消息长度上限过小，无法容纳目录条目")
        pages.append(TocPage(
            text="".join(pieces), entities=tuple(entities),
            first_index=first_index, entry_count=on_page,
        ))
    return pages


def compose_toc(
    groups: Sequence[TocGroup],
    *,
    title: str = TOC_TITLE_DEFAULT,
    source_label: str = "",
    max_units: int = MESSAGE_TEXT_LIMIT,
    options: TocFormatOptions | None = None,
) -> TocDocument:
    """Compose a directory document, paginating to fit Telegram's text limit."""
    format_options = options.normalized() if isinstance(options, TocFormatOptions) else TocFormatOptions()
    max_units = _int(max_units, MESSAGE_TEXT_LIMIT)
    if not 64 <= max_units <= MESSAGE_TEXT_LIMIT:
        raise ValueError(f"目录消息长度上限必须在 64 到 {MESSAGE_TEXT_LIMIT} 之间")
    heading = clean_title(title, limit=80) or TOC_TITLE_DEFAULT
    entries = [group for group in groups if isinstance(group, TocGroup)]
    clean_source = clean_title(source_label or "", limit=60)
    if not entries:
        return TocDocument(title=heading, pages=(), total_entries=0, source_label=clean_source)
    meta = f"共 {len(entries)} 组" + (f" · {clean_source}" if clean_source else "")
    total_pages = 1
    pages: list[TocPage] = []
    for _ in range(12):
        pages = _layout_pages(entries, heading, meta, total_pages, max_units, format_options)
        if len(pages) == total_pages:
            break
        total_pages = len(pages)
    return TocDocument(
        title=heading, pages=tuple(pages), total_entries=len(entries), source_label=clean_source,
    )


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def send_toc_document(
    client,
    document: TocDocument,
    *,
    target: Mapping[str, Any],
    timeout: int | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Send every page of *document* to a channel, supergroup or forum topic.

    Returns ``{"message_ids", "links", "sent_items", "pages", "target"}``.
    Ambiguous delivery raises :class:`TocSendUnknown` so the caller never
    retries blindly; a definite rejection propagates ``SendRequestRejected``.
    """
    from ..core.identity import canonical_target
    from .tdlib_common import (
        SendRequestRejected, SendResultFailed, SendResultUnknown, TDLibCancelled, TDLibError,
    )

    target = canonical_target(dict(target or {}))
    chat_id = _int(target.get("chat_id"))
    if chat_id >= 0:
        raise ValueError("请选择发送目标")
    if not isinstance(document, TocDocument) or document.is_empty:
        raise ValueError("目录消息为空，无法发送")
    topic_id = _int(target.get("forum_topic_id")) if target.get("target_mode") == "forum_topic" else 0
    request = (lambda query: client.request_target_info(query, cancelled=cancelled))
    sent: list[dict[str, Any]] = []
    total = len(document.pages)
    for index, page in enumerate(document.pages, 1):
        if cancelled is not None and cancelled():
            error = TocCancelled(f"已取消发送（已确认 {len(sent)}/{total} 条）")
            error.sent = [dict(item) for item in sent]
            raise error
        if progress is not None:
            progress(f"正在发送第 {index}/{total} 条目录消息…")
        content = page.input_content()
        validate_toc_content(content)
        try:
            message_id = client.send_text_message(content, target=target, timeout=timeout)
        except SendRequestRejected as exc:
            if sent:
                raise TocPartialSend(
                    f"第 {index}/{total} 条目录消息被 Telegram 拒绝：{exc}"
                    f"（已确认发送 {len(sent)} 条，其余未发送）。请先到目标聊天核对。", sent,
                ) from exc
            raise
        except (TDLibCancelled,) as exc:
            if not sent:
                raise TocCancelled("已取消发送") from exc
            error = TocCancelled(f"已取消发送（已确认 {len(sent)}/{total} 条）")
            error.sent = [dict(item) for item in sent]
            raise error from exc
        except (SendResultUnknown, SendResultFailed, TimeoutError) as exc:
            raise TocSendUnknown(
                f"第 {index}/{total} 条目录消息的发送结果未确认（已确认 {len(sent)} 条）。"
                "请先到目标聊天核对，避免重复发送。", sent,
            ) from exc
        except TDLibError as exc:
            if sent:
                raise TocSendUnknown(
                    f"第 {index}/{total} 条目录消息发送失败：{exc}（已确认 {len(sent)} 条）。"
                    "请先到目标聊天核对后再决定是否重发。", sent,
                ) from exc
            raise
        url = ""
        try:
            # Link generation is an offline lookup; cancellation is checked at
            # the top of the next page so a confirmed page is never dropped.
            url = message_link(request, chat_id, message_id, in_thread=bool(topic_id))
        except TDLibError:
            url = ""
        if not url:
            url = fallback_message_url(chat_id, message_id, topic_id=topic_id)
        sent.append({"page": index, "message_id": message_id, "link": url})
    if progress is not None:
        progress(f"已发送 {len(sent)}/{total} 条目录消息")
    return {
        "message_ids": [item["message_id"] for item in sent],
        "links": [item["link"] for item in sent],
        "sent_items": sent,
        "pages": total,
        "target": target,
    }


def parse_toc_message_ids(
    text: str, *, chat_id: int | None = None, topic_id: int = 0,
) -> list[int]:
    """Parse message IDs or ``t.me`` links for updating an existing directory.

    Accepts bare integers, comma/space separated IDs, and ``https://t.me/c/...``
    or ``https://t.me/<username>/<message_id>`` links.  For private ``t.me/c``
    links the encoded chat id must match *chat_id* when provided.
    """
    import re

    raw = str(text or "").strip()
    if not raw:
        raise ValueError("请填写现有目录消息链接或消息 ID")
    ids: list[int] = []
    seen: set[int] = set()
    link_pattern = re.compile(
        r"https?://t\.me/(?:c/(\d+)|@?([A-Za-z0-9_]+))/(\d+)(?:/(\d+))?",
        re.IGNORECASE,
    )
    found_links = False
    for match in link_pattern.finditer(raw):
        found_links = True
        internal, _username, first, second = match.groups()
        if internal:
            encoded_chat = -1000000000000 - int(internal)
            if chat_id is not None and int(chat_id) != encoded_chat:
                raise ValueError(
                    f"链接所属聊天（{encoded_chat}）与当前发送目标（{chat_id}）不一致，"
                    "请切换到对应的发送目标后再更新。"
                )
        # t.me/c/<id>/<topic>/<msg> has 4 capturing groups; otherwise <msg> is group 3.
        message_id = int(second or first)
        if int(topic_id or 0) > 0 and second and int(first) != int(topic_id):
            raise ValueError("链接中的话题 ID 与当前发送目标的话题不一致。")
        if message_id > 0 and message_id not in seen:
            seen.add(message_id)
            ids.append(message_id)
    remainder = link_pattern.sub(" ", raw)
    # Remove remaining bare t.me URLs so they are not parsed as stray digit tokens.
    remainder = re.sub(r"https?://t\.me/\S+", " ", remainder, flags=re.IGNORECASE)
    for token in re.split(r"[,，\s;；]+", remainder):
        token = token.strip()
        if not token:
            continue
        if not token.isdigit():
            raise ValueError(f"无法识别的目录消息 ID：{token}")
        message_id = int(token)
        if message_id <= 0:
            raise ValueError("目录消息 ID 必须是正整数")
        if message_id not in seen:
            seen.add(message_id)
            ids.append(message_id)
    if not ids:
        raise ValueError("请填写有效的现有目录消息链接或消息 ID")
    if found_links and len(ids) > 1:
        raise ValueError("填写消息链接时请只粘贴一条链接；多条目录消息请改用逗号分隔的消息 ID")
    return ids


def edit_toc_message_query(chat_id: int, message_id: int, content: Mapping[str, Any]) -> dict:
    """Build a TDLib ``editMessageText`` query preserving hyperlink entities."""
    return {
        "@type": "editMessageText",
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "input_message_content": dict(content),
        "reply_markup": None,
    }


def update_toc_document(
    client,
    document: TocDocument,
    *,
    target: Mapping[str, Any],
    message_ids: Sequence[int],
    timeout: int | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Update existing directory messages in place via ``editMessageText``.

    Returns the same shape as :func:`send_toc_document` plus ``"updated": True``.
    """
    from ..core.identity import canonical_target
    from .tdlib_common import TDLibError

    target = canonical_target(dict(target or {}))
    chat_id = _int(target.get("chat_id"))
    if chat_id >= 0:
        raise ValueError("请选择更新目标")
    if not isinstance(document, TocDocument) or document.is_empty:
        raise ValueError("目录消息为空，无法更新")
    ids = [_int(value) for value in message_ids]
    if not ids or any(value <= 0 for value in ids):
        raise ValueError("请提供有效的现有目录消息 ID")
    if len(document.pages) > len(ids):
        raise ValueError(
            f"当前目录需要 {len(document.pages)} 条消息，但只提供了 {len(ids)} 个消息 ID；"
            "请补全消息 ID，或改用“发送新目录”。"
        )
    topic_id = _int(target.get("forum_topic_id")) if target.get("target_mode") == "forum_topic" else 0
    request = (lambda query: client.request_target_info(query, cancelled=cancelled))
    sent: list[dict[str, Any]] = []
    total = len(document.pages)
    for index, page in enumerate(document.pages, 1):
        if cancelled is not None and cancelled():
            from .tdlib_common import TDLibCancelled
            error = TocCancelled(f"已取消更新（已确认 {len(sent)}/{total} 条）")
            error.sent = [dict(item) for item in sent]
            raise error
        if progress is not None:
            progress(f"正在更新第 {index}/{total} 条目录消息…")
        content = page.input_content()
        validate_toc_content(content)
        message_id = ids[index - 1]
        query = edit_toc_message_query(chat_id, message_id, content)
        try:
            response = request(query)
        except TDLibError as exc:
            detail = str(getattr(exc, "message", "") or exc)
            if "not modified" in detail.lower() or "not_modified" in detail.lower():
                pass
            elif "can't be edited" in detail.lower() or "cant_be_edited" in detail.lower() or "edit time expired" in detail.lower():
                raise ValueError(
                    f"消息 {message_id} 已超过可编辑时限或不可编辑，请改用“发送新目录”：{detail}"
                ) from exc
            else:
                raise ValueError(f"更新目录消息 {message_id} 失败：{detail}") from exc
        if isinstance(response, dict) and response.get("@type") != "message":
            # TDLib returns the edited message object; tolerate test doubles.
            pass
        url = ""
        try:
            url = message_link(request, chat_id, message_id, in_thread=bool(topic_id))
        except TDLibError:
            url = ""
        if not url:
            url = fallback_message_url(chat_id, message_id, topic_id=topic_id)
        sent.append({"page": index, "message_id": message_id, "link": url})
    if progress is not None:
        progress(f"已更新 {len(sent)}/{total} 条目录消息")
    return {
        "message_ids": [item["message_id"] for item in sent],
        "links": [item["link"] for item in sent],
        "sent_items": sent,
        "pages": total,
        "target": target,
        "updated": True,
    }


def _looks_like_toc_message(text: str) -> bool:
    """Recognise a previously sent directory message by heading and links."""
    if not text or ("t.me/" not in text and "tg://" not in text):
        return False
    heading = "\n".join(text.splitlines()[:3])
    return "目录" in heading or TOC_TITLE_DEFAULT in heading


def fetch_existing_toc_messages(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    limit: int = 300,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> list[dict[str, Any]]:
    """Collect already sent directory messages from a chat/topic for in-place updates."""
    found: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    topic_id = _int(topic_id) if topic_id else 0
    max_scan = max(100, min(int(limit), 1000))
    from_id = 0
    scanned = 0
    pacer = RequestPacer(scan_interval)
    while scanned < max_scan:
        if cancelled is not None and cancelled():
            raise TocCancelled("已取消获取已有目录")
        response = call_paced(
            request, {
                "@type": "getChatHistory", "chat_id": int(chat_id), "from_message_id": from_id,
                "offset": 0, "limit": 100, "only_local": False,
            },
            pacer=pacer, cancelled=cancelled, progress=progress,
            max_wait=max_rate_wait,
            cancel_exc=lambda _msg: TocCancelled("已取消获取已有目录"),
        )
        messages = response.get("messages") if isinstance(response, dict) else None
        if not isinstance(messages, list) or not messages:
            break
        advanced = False
        for raw in messages:
            if not isinstance(raw, dict):
                continue
            message_id = _int(raw.get("id"))
            if message_id <= 0 or message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            from_id = message_id
            advanced = True
            scanned += 1
            if topic_id and _message_topic_id(raw) != topic_id:
                continue
            content = raw.get("content") if isinstance(raw.get("content"), dict) else {}
            if content.get("@type") != "messageText":
                continue
            text = str((content.get("text") or {}).get("text") or "")
            if not _looks_like_toc_message(text):
                continue
            heading = next((line.strip() for line in text.splitlines() if line.strip()), "")
            found.append({
                "id": message_id,
                "date": _int(raw.get("date")),
                "title": heading[:80],
                "text": text[:240],
            })
        if progress is not None:
            progress(f"已检查 {scanned} 条历史消息，找到 {len(found)} 条目录消息")
        if not advanced or from_id <= 1 or len(messages) < 100:
            break
    return found


__all__ = [
    "DEFAULT_HISTORY_LIMIT", "GROUPINGS", "GROUPING_LABELS", "HISTORY_GROUPINGS",
    "LAYOUT_MODES", "LAYOUT_MODE_KEYS",
    "LOCAL_GROUPINGS", "MAX_MESSAGE_ENTITIES", "MESSAGE_TEXT_LIMIT", "SOURCE_MODES",
    "TIME_MODE_KEYS", "TIME_MODES",
    "ScanScope", "TOC_TITLE_DEFAULT", "TocCancelled", "TocDocument", "TocExtraction",
    "TocFormatOptions", "TocGroup", "TocPage", "TocSendUnknown",
    "clean_title", "compose_toc", "edit_toc_message_query", "extract_history_groups",
    "extract_local_groups", "fetch_existing_toc_messages", "format_entry_subtitle",
    "fallback_message_url", "fetch_chat_history", "group_history_messages",
    "group_local_records", "history_message_from_tdlib", "input_message_text",
    "load_local_records", "local_targets", "message_link", "parse_toc_message_ids",
    "resolve_group_links", "send_toc_document", "update_toc_document",
    "utf16_length", "validate_toc_content",
]
