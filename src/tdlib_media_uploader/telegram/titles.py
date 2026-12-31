# -*- coding: utf-8 -*-
"""Online title (caption) editing for already-sent Telegram media messages.

Qt-free.  The module reads a channel / supergroup (or one forum topic) media
history, groups the media into albums (single media messages become one-item
groups), orders the groups from oldest to newest and renders ``Album N``
captions with the same options the uploader offers (group title, file names,
file-name sequence numbers).  Media without an original file name (photos,
voice notes, ...) use a readable placeholder that still occupies its index,
e.g. ``1. 图片`` / ``2. 文件名.jpg``.  Selected groups are written back with
``editMessageCaption`` on the album's leader (first) message.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
from typing import Any, Callable, Iterable, Mapping, Sequence

from ..core.album import DEFAULT_CAPTION_LIMIT
from .rate_limit import (
    DEFAULT_MAX_RATE_WAIT, RequestPacer, call_paced, is_rate_limit_error,
)
from .scan_scope import (
    ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope,
)

DEFAULT_TITLE_HISTORY_LIMIT = 300
MAX_TITLE_HISTORY_LIMIT = 2000
MESSAGE_CAPTION_HARD_LIMIT = 4096
OMISSION_MARKER = "…（文件名已省略）"

MEDIA_TYPE_LABELS: dict[str, str] = {
    "messagePhoto": "图片",
    "messageVideo": "视频",
    "messageAnimation": "动图",
    "messageDocument": "文件",
    "messageAudio": "音频",
    "messageVoiceNote": "语音",
    "messageVideoNote": "圆形视频",
}
MEDIA_PLACEHOLDERS = dict(MEDIA_TYPE_LABELS)
MEDIA_CONTENT_TYPES = frozenset(MEDIA_TYPE_LABELS)
_MEDIA_PAYLOAD_KEYS = {
    "messageVideo": "video",
    "messageAnimation": "animation",
    "messageDocument": "document",
    "messageAudio": "audio",
}

SKIP_REASON_LABELS: dict[str, str] = {
    "unchanged": "标题已是最新",
    "not_editable": "消息不可编辑或编辑时限已过",
    "missing": "消息不存在或已删除",
    "forbidden": "当前账号没有编辑权限",
    "rate_limited": "Telegram 限流",
}


class TitleCancelled(RuntimeError):
    """The user stopped reading or writing titles."""

    def __init__(self, message: str = "已取消", result: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.result = dict(result) if isinstance(result, Mapping) else None


@dataclass(frozen=True)
class TitleOptions:
    """Title format options mirroring the uploader's caption options.

    ``prefix`` and ``start`` let the numbered heading be customised, e.g.
    ``相册 5`` as the first group instead of ``Album 1``.
    """

    include_title: bool = True
    include_filenames: bool = True
    numbered: bool = True
    numbering_enabled: bool = True
    keep_original_caption: bool = False
    prefix: str = "Album"
    start: int = 1

    def normalized(self) -> "TitleOptions":
        prefix = " ".join(str(self.prefix or "").split()).strip()[:24] or "Album"
        try:
            start = int(self.start)
        except (TypeError, ValueError):
            start = 1
        return TitleOptions(
            include_title=bool(self.include_title),
            include_filenames=bool(self.include_filenames),
            numbered=bool(self.numbered),
            numbering_enabled=bool(self.numbering_enabled),
            keep_original_caption=bool(self.keep_original_caption),
            prefix=prefix,
            start=max(1, min(9999, start)),
        )

    def to_dict(self) -> dict[str, Any]:
        normalized = self.normalized()
        return {
            "include_title": normalized.include_title,
            "include_filenames": normalized.include_filenames,
            "numbered": normalized.numbered,
            "numbering_enabled": normalized.numbering_enabled,
            "keep_original_caption": normalized.keep_original_caption,
            "prefix": normalized.prefix,
            "start": normalized.start,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "TitleOptions":
        if isinstance(value, TitleOptions):
            return value.normalized()
        if not isinstance(value, Mapping):
            return cls()
        defaults = cls()
        return cls(
            include_title=bool(value.get("include_title", defaults.include_title)),
            include_filenames=bool(value.get("include_filenames", defaults.include_filenames)),
            numbered=bool(value.get("numbered", defaults.numbered)),
            numbering_enabled=bool(value.get("numbering_enabled", defaults.numbering_enabled)),
            keep_original_caption=bool(value.get("keep_original_caption", defaults.keep_original_caption)),
            prefix=value.get("prefix", defaults.prefix),
            start=value.get("start", defaults.start),
        ).normalized()


@dataclass(frozen=True)
class TitleItem:
    """One media message extracted from chat history."""

    message_id: int
    content_type: str
    file_name: str = ""
    caption: str = ""
    show_caption_above_media: bool = False
    date: int = 0

    @property
    def has_file_name(self) -> bool:
        return bool(self.file_name)

    @property
    def display_name(self) -> str:
        """The original file name, or a placeholder that keeps the index."""
        return self.file_name or MEDIA_PLACEHOLDERS.get(self.content_type, "媒体")

    @property
    def type_label(self) -> str:
        return MEDIA_TYPE_LABELS.get(self.content_type, "媒体")

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id, "content_type": self.content_type,
            "file_name": self.file_name, "display_name": self.display_name,
            "caption": self.caption, "show_caption_above_media": self.show_caption_above_media,
            "date": self.date,
        }


@dataclass(frozen=True)
class TitleGroup:
    """One album (or single media message) that receives one title."""

    key: str
    number: int
    album_id: int
    leader_id: int
    kind: str
    items: tuple[TitleItem, ...] = ()
    original_caption: str = ""
    base_title: str = ""
    caption: str = ""
    date: int = 0

    @property
    def count(self) -> int:
        return len(self.items)

    @property
    def message_ids(self) -> tuple[int, ...]:
        return tuple(item.message_id for item in self.items)

    @property
    def changed(self) -> bool:
        return self.caption != self.original_caption

    def with_caption(self, caption: str) -> "TitleGroup":
        from dataclasses import replace

        return replace(self, caption=str(caption))

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "number": self.number, "album_id": self.album_id,
            "leader_id": self.leader_id, "kind": self.kind,
            "items": [item.to_dict() for item in self.items],
            "original_caption": self.original_caption, "base_title": self.base_title,
            "caption": self.caption, "date": self.date,
        }


@dataclass(frozen=True)
class TitleExtraction:
    """Result shown by the title editor page."""

    target: dict = field(default_factory=dict)
    groups: tuple[TitleGroup, ...] = ()
    scanned: int = 0
    options: TitleOptions = field(default_factory=TitleOptions)
    warnings: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        return len(self.groups)

    @property
    def item_count(self) -> int:
        return sum(group.count for group in self.groups)


# ---------------------------------------------------------------------------
# Title rendering
# ---------------------------------------------------------------------------

def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fit_description(text: str, budget: int, omission: str | None = None) -> str:
    budget = int(budget)
    if budget <= 0 or not text:
        return ""
    if len(text) <= budget:
        return text
    marker = OMISSION_MARKER if omission is None else omission
    if budget >= len(marker):
        return text[: budget - len(marker)].rstrip() + marker
    return text[: max(0, budget - 1)].rstrip() + "…"


def clean_original_caption(value: Any) -> str:
    """Normalise a message's existing caption for insertion into a new title."""
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def title_base_label(options: TitleOptions, number: int) -> str:
    """Render the group heading according to ``include_title`` and ``numbering_enabled``."""
    options = options.normalized()
    if not options.include_title:
        return ""
    return f"{options.prefix} {number}" if options.numbering_enabled else options.prefix


def format_title_caption(
    number: int,
    items: Iterable[TitleItem],
    *,
    include_title: bool = True,
    include_filenames: bool = True,
    numbered: bool = True,
    numbering_enabled: bool = True,
    keep_original_caption: bool = False,
    original_caption: str = "",
    prefix: str = "Album",
    limit: int = DEFAULT_CAPTION_LIMIT,
) -> str:
    """Render ``{prefix} N``, optional original caption and numbered file names.

    When ``keep_original_caption`` is enabled the existing message caption is
    inserted between the new group heading and the file-name list.  The total
    length stays within *limit*, trimming the file list first and then the
    preserved original caption.
    """
    limit = max(8, int(limit or DEFAULT_CAPTION_LIMIT))
    number = max(1, _int(number, 1))
    label = " ".join(str(prefix or "").split()).strip()[:24] or "Album"
    base = f"{label} {number}" if include_title and numbering_enabled else (label if include_title else "")
    original = clean_original_caption(original_caption) if keep_original_caption else ""
    names = [item.display_name for item in items]
    lines = [f"{index}. {name}" if numbered else name for index, name in enumerate(names, 1)]
    description = "\n".join(lines) if include_filenames else ""
    blocks = [part for part in (base, original, description) if part]
    if not blocks:
        return ""
    if len("\n".join(blocks)) <= limit:
        return "\n".join(blocks)
    head = base
    extra_lines = len(blocks) - 1
    budget = limit - len(head) - extra_lines
    if budget <= 0:
        return head[:limit]
    mid = original
    tail = description
    if mid and tail:
        if len(mid) + len(tail) > budget:
            mid = _fit_description(mid, budget // 2, omission="…")
            tail = _fit_description(tail, budget - len(mid))
        else:
            tail = _fit_description(tail, budget - len(mid))
    elif mid:
        mid = _fit_description(mid, budget, omission="…")
        tail = ""
    else:
        tail = _fit_description(tail, budget)
    return "\n".join(part for part in (head, mid, tail) if part)


def group_kind(items: Sequence[TitleItem]) -> str:
    """Classify an album as ``image``, ``video`` or ``mixed`` for display."""
    kinds = set()
    for item in items:
        if item.content_type == "messagePhoto":
            kinds.add("image")
        elif item.content_type in {"messageVideo", "messageAnimation"}:
            kinds.add("video")
        else:
            kinds.add("other")
    if kinds == {"image"}:
        return "image"
    if kinds == {"video"}:
        return "video"
    return "mixed"


# ---------------------------------------------------------------------------
# Parsing TDLib messages
# ---------------------------------------------------------------------------

def _content_file_name(content: Mapping[str, Any], content_type: str) -> str:
    key = _MEDIA_PAYLOAD_KEYS.get(content_type)
    if key is None:
        return ""
    inner = content.get(key)
    if not isinstance(inner, dict):
        return ""
    raw = inner.get("file_name")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    name = raw.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(" " if ch in "\r\n\t" else ch for ch in name)
    return name.strip()


def media_item_from_tdlib(message: Any) -> TitleItem | None:
    """Convert a TDLib ``message`` into a :class:`TitleItem` when it is media."""
    if not isinstance(message, dict):
        return None
    message_id = _int(message.get("id"))
    if message_id <= 0:
        return None
    content = message.get("content")
    if not isinstance(content, dict):
        return None
    content_type = str(content.get("@type") or "")
    if content_type not in MEDIA_CONTENT_TYPES:
        return None
    formatted = content.get("caption")
    caption = formatted.get("text") if isinstance(formatted, dict) else ""
    if not isinstance(caption, str):
        caption = ""
    show_above = (
        bool(content.get("show_caption_above_media"))
        if content_type in {"messagePhoto", "messageVideo"} else False
    )
    return TitleItem(
        message_id=message_id, content_type=content_type,
        file_name=_content_file_name(content, content_type), caption=caption,
        show_caption_above_media=show_above, date=_int(message.get("date")),
    )


def build_title_groups(
    messages: Iterable[Any],
    *,
    options: TitleOptions | None = None,
    limit: int = DEFAULT_CAPTION_LIMIT,
) -> list[TitleGroup]:
    """Group media messages into albums, oldest first, numbered from 1.

    All items of one ``media_album_id`` share a group; a message without an
    album id is its own group.  Group order and item order follow message ids
    (Telegram message ids grow with time).
    """
    options = options.normalized() if isinstance(options, TitleOptions) else TitleOptions()
    parsed: list[tuple[TitleItem, int]] = []
    for raw in messages or ():
        if isinstance(raw, TitleItem):
            parsed.append((raw, 0))
            continue
        if not isinstance(raw, dict):
            continue
        item = media_item_from_tdlib(raw)
        if item is not None:
            parsed.append((item, max(0, _int(raw.get("media_album_id")))))
    parsed.sort(key=lambda entry: entry[0].message_id)

    buckets: dict[str, list[TitleItem]] = {}
    album_ids: dict[str, int] = {}
    for item, album_id in parsed:
        key = f"album:{album_id}" if album_id > 0 else f"msg:{item.message_id}"
        buckets.setdefault(key, []).append(item)
        album_ids[key] = album_id

    groups: list[TitleGroup] = []
    for number, (key, items) in enumerate(
        sorted(buckets.items(), key=lambda entry: entry[1][0].message_id), options.start,
    ):
        leader = items[0]
        base_title = title_base_label(options, number)
        caption = format_title_caption(
            number, items, include_title=options.include_title,
            include_filenames=options.include_filenames, numbered=options.numbered,
            numbering_enabled=options.numbering_enabled,
            keep_original_caption=options.keep_original_caption,
            original_caption=leader.caption,
            prefix=options.prefix, limit=limit,
        )
        groups.append(TitleGroup(
            key=key, number=number, album_id=album_ids.get(key, 0),
            leader_id=leader.message_id, kind=group_kind(items), items=tuple(items),
            original_caption=leader.caption, base_title=base_title, caption=caption,
            date=leader.date,
        ))
    return groups


# ---------------------------------------------------------------------------
# Reading chat / topic history
# ---------------------------------------------------------------------------

def _api_request(
    request: Callable[[dict], Any],
    query: dict,
    *,
    cancelled: Callable[[], bool] | None = None,
    retries: int = 2,
    max_wait: float = 60.0,
) -> Any:
    from .toc import TocCancelled, _request_with_retry
    from .tdlib_common import TDLibCancelled

    try:
        return _request_with_retry(
            request, query, cancelled=cancelled, retries=retries, max_wait=max_wait,
        )
    except (TocCancelled, TDLibCancelled) as exc:
        raise TitleCancelled("已取消") from exc


def fetch_media_messages(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    limit: int = DEFAULT_TITLE_HISTORY_LIMIT,
    scope: ScanScope | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> list[dict]:
    """Page history (newest first) and return media messages matching *scope*.

    Channels/supergroups use ``getChatHistory``; forum topics use
    ``getForumTopicHistory``.  The returned list is ordered oldest first.
    When *scope* is ``None`` the legacy *limit* (recent media messages) applies.
    """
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
    topic_id = max(0, _int(topic_id))
    from_id = 0
    raw_seen = 0
    unlimited = effective.mode in {ALL_MODE, TIME_MODE}
    max_raw = 200000 if unlimited else max(effective.count * 8, 2000)
    collected: list[dict] = []
    seen_ids: set[int] = set()
    group_keys: set[str] = set()
    finishing_album: int | None = None
    reached_group_target = False
    reached_old_limit = False
    batch_size = 100
    pacer = RequestPacer(scan_interval)

    while True:
        if cancelled is not None and cancelled():
            raise TitleCancelled("已取消读取")
        if target_messages is not None and len(collected) >= target_messages:
            break
        if reached_group_target or reached_old_limit:
            break
        if topic_id:
            query = {
                "@type": "getForumTopicHistory", "chat_id": int(chat_id),
                "forum_topic_id": topic_id, "from_message_id": from_id,
                "offset": 0, "limit": batch_size,
            }
        else:
            query = {
                "@type": "getChatHistory", "chat_id": int(chat_id),
                "from_message_id": from_id, "offset": 0, "limit": batch_size,
                "only_local": False,
            }
        response = call_paced(
            request, query, pacer=pacer, cancelled=cancelled, progress=progress,
            max_wait=max_rate_wait, cancel_exc=lambda _msg: TitleCancelled("已取消读取"),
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
            # History pages come newest first; the last id is the cursor for
            # the next (older) page.  TDLib may cap a page below the requested
            # batch size, so only a page without any new id ends the scan.
            from_id = message_id
            advanced = True
            raw_seen += 1
            if effective.mode == TIME_MODE and not effective.matches_date(_int(raw.get("date"))):
                date = _int(raw.get("date"))
                if effective.start_ts and date and date < effective.start_ts:
                    reached_old_limit = True
                    break
                continue
            if finishing_album is not None:
                if _int(raw.get("media_album_id")) == finishing_album:
                    if media_item_from_tdlib(raw) is not None:
                        collected.append(raw)
                    continue
                reached_group_target = True
                break
            if media_item_from_tdlib(raw) is None:
                continue
            collected.append(raw)
            if target_messages is not None and len(collected) >= target_messages:
                break
            if target_groups is not None:
                album_id = max(0, _int(raw.get("media_album_id")))
                key = f"album:{album_id}" if album_id else f"msg:{message_id}"
                group_keys.add(key)
                if len(group_keys) >= target_groups:
                    if album_id:
                        finishing_album = album_id
                    else:
                        reached_group_target = True
                    break
        if progress is not None:
            progress(f"已读取 {len(collected)} 条媒体消息（扫描 {raw_seen} 条）…")
        if not advanced or from_id <= 1 or reached_group_target or reached_old_limit:
            break
        if raw_seen >= max_raw:
            break
    collected.sort(key=lambda raw: _int(raw.get("id")))
    return collected


def extract_title_history(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    target: Mapping[str, Any] | None = None,
    topic_id: int = 0,
    limit: int = DEFAULT_TITLE_HISTORY_LIMIT,
    scope: ScanScope | None = None,
    options: TitleOptions | None = None,
    caption_limit: int = DEFAULT_CAPTION_LIMIT,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> TitleExtraction:
    """Read media history and build ordered title groups for one target."""
    from ..core.identity import canonical_target

    chat_id = _int(chat_id)
    if chat_id >= 0:
        raise ValueError("请选择频道或超级群")
    topic_id = max(0, _int(topic_id))
    resolved_target = canonical_target(dict(target or {
        "target_mode": "forum_topic" if topic_id else "channel",
        "chat_id": chat_id, "forum_topic_id": topic_id,
    }))
    options = options.normalized() if isinstance(options, TitleOptions) else TitleOptions()
    effective = (
        scope.normalized() if isinstance(scope, ScanScope)
        else ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=limit)
    )
    if progress is not None:
        where = f"群组话题 {topic_id}" if topic_id else "频道/超级群"
        progress(f"正在读取{where}（{effective.describe()}）…")
    messages = fetch_media_messages(
        request, chat_id, topic_id=topic_id, limit=limit, scope=effective,
        cancelled=cancelled, progress=progress,
        scan_interval=scan_interval, max_rate_wait=max_rate_wait,
    )
    groups = build_title_groups(messages, options=options, limit=caption_limit)
    warnings: list[str] = []
    if not messages:
        warnings.append("未找到媒体消息：所选频道、超级群或话题里还没有可整理的媒体。")
    if progress is not None:
        progress(f"已提取 {len(groups)} 个媒体组，正在生成 Album 标题…")
    return TitleExtraction(
        target=resolved_target, groups=tuple(groups), scanned=len(messages),
        options=options, warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Writing titles back (editMessageCaption)
# ---------------------------------------------------------------------------

def edit_caption_query(
    chat_id: int, message_id: int, text: str, *, show_caption_above_media: bool = False,
    heading_styles: Any = (), filename_styles: Any = (),
    include_filenames: bool = True, numbered: bool = True,
    middle_text: str = "",
) -> dict:
    """Build a TDLib ``editMessageCaption`` query for a media message."""
    from ..core.caption_style import formatted_caption

    return {
        "@type": "editMessageCaption",
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "reply_markup": None,
        "caption": formatted_caption(
            text, heading_styles, filename_styles,
            include_filenames=include_filenames, numbered=numbered,
            split_mode="first_line", middle_text=middle_text,
        ),
        "show_caption_above_media": bool(show_caption_above_media),
    }


def classify_edit_error(exc: Any) -> str:
    """Map a TDLib edit error to a skip/failure category."""
    text = str(getattr(exc, "message", "") or exc).lower()
    code = _int(getattr(exc, "code", 0))
    if is_rate_limit_error(exc):
        return "rate_limited"
    if "not modified" in text or "not_modified" in text:
        return "unchanged"
    if (
        "can't be edited" in text or "cant_be_edited" in text or "can_be_edited" in text
        or "edit time expired" in text or "message_edit_time_expired" in text
        or "too old" in text
    ):
        return "not_editable"
    if (
        "not found" in text or "message_id_invalid" in text or "message to edit not found" in text
    ):
        return "missing"
    if code == 403 or any(marker in text for marker in (
        "chat_write_forbidden", "not enough rights", "rights_required", "author_required",
        "admin_required", "forbidden", "permission",
    )):
        return "forbidden"
    return "failed"


def apply_title_edits(
    request: Callable[[dict], Any],
    chat_id: int,
    groups: Sequence[TitleGroup],
    *,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    heading_styles: Any = (),
    filename_styles: Any = (),
    include_filenames: bool = True,
    numbered: bool = True,
    keep_original_caption: bool = False,
    edit_interval: float = 0.0,
    max_rate_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> dict[str, Any]:
    """Write each group's caption to its leader message via ``editMessageCaption``.

    Requests are paced and any Telegram flood wait is waited out before
    continuing from the same group, so a rate limit never burns through the
    remaining batch.  Returns ``{"chat_id", "total", "edited", "skipped", "failed"}``;
    entries are plain dictionaries so the result survives worker signal boundaries.
    """
    from .tdlib_common import TDLibCancelled, TDLibError

    chat_id = _int(chat_id)
    if chat_id >= 0:
        raise ValueError("请选择频道或超级群")
    selected = [group for group in groups if isinstance(group, TitleGroup)]
    result: dict[str, Any] = {
        "chat_id": chat_id, "total": len(selected),
        "edited": [], "skipped": [], "failed": [],
    }
    total = len(selected)
    pacer = RequestPacer(edit_interval)

    def _call(query: dict) -> Any:
        return call_paced(
            request, query, pacer=pacer, cancelled=cancelled, progress=progress,
            max_wait=max_rate_wait,
            cancel_exc=lambda _msg: TitleCancelled(
                f"已停止写回（已更新 {len(result['edited'])}/{total} 组）", result
            ),
        )

    for index, group in enumerate(selected, 1):
        if cancelled is not None and cancelled():
            raise TitleCancelled(f"已停止写回（已更新 {len(result['edited'])}/{total} 组）", result)
        caption = str(group.caption or "")
        base_record = {
            "key": group.key, "number": group.number, "message_id": group.leader_id,
            "album_id": group.album_id, "caption": caption,
            "old_caption": group.original_caption,
        }
        if len(caption) > MESSAGE_CAPTION_HARD_LIMIT:
            result["failed"].append({
                **base_record, "reason": "failed",
                "detail": f"标题超过 Telegram 上限（{len(caption)}/{MESSAGE_CAPTION_HARD_LIMIT} 字符）",
            })
            continue
        if caption == group.original_caption:
            result["skipped"].append({**base_record, "reason": "unchanged", "detail": ""})
            continue
        if progress is not None:
            label = group.base_title or f"Album {group.number}"
            progress(f"正在写回第 {index}/{total} 组标题（{label}）…")
        try:
            properties = _call({
                "@type": "getMessageProperties",
                "chat_id": chat_id, "message_id": group.leader_id,
            })
        except TitleCancelled:
            raise
        except TDLibError as exc:
            category = classify_edit_error(exc)
            detail = str(getattr(exc, "message", "") or exc)
            if category == "rate_limited":
                result["failed"].append({**base_record, "reason": "rate_limited", "detail": detail})
                continue
            if category in {"not_editable", "missing", "forbidden"}:
                result["skipped"].append({**base_record, "reason": category, "detail": detail})
                continue
            properties = None
        except (TimeoutError, OSError):
            properties = None
        if isinstance(properties, dict) and properties.get("can_be_edited") is False:
            result["skipped"].append({
                **base_record, "reason": "not_editable", "detail": "Telegram 返回该消息不可编辑",
            })
            continue
        show_above = bool(group.items[0].show_caption_above_media) if group.items else False
        original = clean_original_caption(group.original_caption) if keep_original_caption else ""
        middle_text = original if original and original in caption else ""
        query = edit_caption_query(
            chat_id, group.leader_id, caption, show_caption_above_media=show_above,
            heading_styles=heading_styles, filename_styles=filename_styles,
            include_filenames=include_filenames, numbered=numbered,
            middle_text=middle_text,
        )
        try:
            _call(query)
        except TitleCancelled:
            raise
        except TDLibError as exc:
            category = classify_edit_error(exc)
            detail = str(getattr(exc, "message", "") or exc)
            if category in {"unchanged", "not_editable", "missing", "forbidden"}:
                result["skipped"].append({**base_record, "reason": category, "detail": detail})
            else:
                result["failed"].append({**base_record, "reason": category, "detail": detail})
        except (TimeoutError, TDLibCancelled) as exc:
            if isinstance(exc, TDLibCancelled) and cancelled is not None and cancelled():
                raise TitleCancelled(
                    f"已停止写回（已更新 {len(result['edited'])}/{total} 组）", result
                ) from exc
            result["failed"].append({
                **base_record, "reason": "failed",
                "detail": "写入请求超时，结果未确认，请刷新后核对这组标题是否已更新。",
            })
        except OSError as exc:
            result["failed"].append({**base_record, "reason": "failed", "detail": str(exc)})
        else:
            result["edited"].append({**base_record, "reason": "edited", "detail": ""})
    if progress is not None:
        progress(f"已写回 {len(result['edited'])}/{total} 组标题")
    return result


def summarize_edit_result(result: Mapping[str, Any] | None) -> str:
    """Human readable one-line summary of :func:`apply_title_edits`."""
    if not isinstance(result, Mapping):
        return ""
    edited = len(result.get("edited") or ())
    skipped = list(result.get("skipped") or ())
    failed = list(result.get("failed") or ())
    parts = [f"已更新 {edited} 组标题"]
    if skipped:
        counts = Counter(str(item.get("reason") or "skipped") for item in skipped if isinstance(item, Mapping))
        detail = "、".join(
            f"{SKIP_REASON_LABELS.get(reason, reason)} {count}" for reason, count in counts.items()
        )
        parts.append(f"跳过 {len(skipped)} 组（{detail}）")
    if failed:
        limited = sum(
            1 for item in failed
            if isinstance(item, Mapping) and item.get("reason") == "rate_limited"
        )
        parts.append(
            f"失败 {len(failed)} 组（其中限流 {limited} 组）" if limited else f"失败 {len(failed)} 组"
        )
    return "；".join(parts)


def new_title_groups(groups: Sequence[TitleGroup], options: TitleOptions, *, limit: int = DEFAULT_CAPTION_LIMIT) -> list[TitleGroup]:
    """Re-render auto captions for *groups* after the title options changed."""
    from dataclasses import replace

    options = options.normalized() if isinstance(options, TitleOptions) else TitleOptions()
    result: list[TitleGroup] = []
    for index, group in enumerate(groups):
        number = options.start + index
        caption = format_title_caption(
            number, group.items, include_title=options.include_title,
            include_filenames=options.include_filenames, numbered=options.numbered,
            numbering_enabled=options.numbering_enabled,
            keep_original_caption=options.keep_original_caption,
            original_caption=group.original_caption,
            prefix=options.prefix, limit=limit,
        )
        result.append(replace(
            group, number=number,
            base_title=title_base_label(options, number),
            caption=caption,
        ))
    return result


def groups_to_json(groups: Iterable[TitleGroup]) -> str:
    return json.dumps([group.to_dict() for group in groups], ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "DEFAULT_TITLE_HISTORY_LIMIT", "MAX_TITLE_HISTORY_LIMIT", "MEDIA_CONTENT_TYPES",
    "MEDIA_PLACEHOLDERS", "MEDIA_TYPE_LABELS", "MESSAGE_CAPTION_HARD_LIMIT", "SKIP_REASON_LABELS",
    "ScanScope", "TitleCancelled", "TitleExtraction", "TitleGroup", "TitleItem", "TitleOptions",
    "apply_title_edits", "build_title_groups", "classify_edit_error", "clean_original_caption",
    "edit_caption_query",
    "extract_title_history", "fetch_media_messages", "format_title_caption", "group_kind",
    "groups_to_json", "media_item_from_tdlib", "new_title_groups",
    "summarize_edit_result", "title_base_label",
]
