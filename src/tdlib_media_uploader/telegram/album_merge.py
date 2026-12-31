# -*- coding: utf-8 -*-
"""Merge previously sent single media messages into genuine Telegram albums.

Qt-free so both tests and GUI worker threads can reuse the same backend.
Telegram albums cannot be created by editing existing messages; this module
re-sends the selected messages with ``sendMessageAlbum`` while reusing their
cloud ``file_id`` through ``inputFileId`` (no download / re-upload).  Source
messages are only deleted after the replacement album has been confirmed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from ..core.logging import write_app_log
from .media_download import media_file_info
from .rate_limit import RequestPacer, call_paced

MIN_ALBUM_SIZE = 2
MAX_ALBUM_SIZE = 10
DEFAULT_ALBUM_SIZE = 10

CAPTION_FIRST = "first"
CAPTION_ALL = "all"
CAPTION_NONE = "none"
CAPTION_LABELS = {
    CAPTION_FIRST: "仅首条",
    CAPTION_ALL: "全部保留",
    CAPTION_NONE: "不带说明",
}
MAX_CAPTION_LENGTH = 1024
MAX_MESSAGE_ENTITIES = 100

ALBUM_CONTENT_TYPES = frozenset({"messagePhoto", "messageVideo"})


class MergeCancelled(RuntimeError):
    """The user stopped the album merge job."""


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text_of_caption(caption: Any) -> str:
    if not isinstance(caption, Mapping):
        return ""
    text = caption.get("text")
    return str(text or "")


def _trim_caption(caption: Any) -> dict[str, Any] | None:
    """Keep a TDLib formattedText within caption and entity limits."""
    if not isinstance(caption, Mapping):
        return None
    text = str(caption.get("text") or "")
    if not text.strip():
        return None
    entities = caption.get("entities")
    if not isinstance(entities, list):
        entities = []
    if len(text) > MAX_CAPTION_LENGTH:
        text = text[:MAX_CAPTION_LENGTH]
        # Dropping entities avoids stale UTF-16 offsets after truncation.
        entities = []
    elif len(entities) > MAX_MESSAGE_ENTITIES:
        entities = entities[:MAX_MESSAGE_ENTITIES]
    return {
        "@type": "formattedText",
        "text": text,
        "entities": entities,
    }


def _media_dimensions(raw: Mapping[str, Any], content_type: str) -> dict[str, Any]:
    content = raw.get("content")
    if not isinstance(content, Mapping):
        return {}
    if content_type == "messagePhoto":
        photo = content.get("photo")
        sizes = [s for s in (photo.get("sizes") or ()) if isinstance(s, Mapping)] if isinstance(photo, Mapping) else []
        if not sizes:
            return {}
        largest = max(sizes, key=lambda s: _int(s.get("width")) * _int(s.get("height")))
        return {
            "width": max(1, _int(largest.get("width"))),
            "height": max(1, _int(largest.get("height"))),
        }
    video = content.get("video")
    if not isinstance(video, Mapping):
        return {}
    return {
        "width": max(1, _int(video.get("width"))),
        "height": max(1, _int(video.get("height"))),
        "duration": max(1, _int(video.get("duration"))),
        "supports_streaming": bool(video.get("supports_streaming", True)),
    }


@dataclass(frozen=True)
class MergeItem:
    message_id: int
    content_type: str
    file_id: int
    width: int = 1
    height: int = 1
    duration: int = 1
    supports_streaming: bool = True
    caption: dict[str, Any] | None = None
    summary: str = ""
    protected: bool = False

    @property
    def label(self) -> str:
        return "照片" if self.content_type == "messagePhoto" else "视频"


@dataclass(frozen=True)
class MergeOptions:
    album_size: int = DEFAULT_ALBUM_SIZE
    interval: float = 0.0
    max_rate_wait: float = 600.0
    caption_policy: str = CAPTION_FIRST
    remove_caption: bool = False
    delete_source: bool = False

    def normalized(self) -> "MergeOptions":
        try:
            size = max(MIN_ALBUM_SIZE, min(MAX_ALBUM_SIZE, int(self.album_size)))
        except (TypeError, ValueError):
            size = DEFAULT_ALBUM_SIZE
        policy = str(self.caption_policy or CAPTION_FIRST)
        if policy not in CAPTION_LABELS:
            policy = CAPTION_FIRST
        return MergeOptions(
            album_size=size,
            interval=max(0.0, min(10.0, float(self.interval or 0.0))),
            max_rate_wait=max(0.0, float(self.max_rate_wait or 0.0)),
            caption_policy=policy,
            remove_caption=bool(self.remove_caption),
            delete_source=bool(self.delete_source),
        )


@dataclass
class MergeResult:
    total: int = 0
    albums: int = 0
    sent_message_ids: list[int] = field(default_factory=list)
    merged_sources: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    delete_failed: list[dict[str, Any]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        parts = [f"已合并发送 {self.albums} 个相册（{len(self.merged_sources)} 条原消息）"]
        if self.deleted:
            parts.append(f"已删除原消息 {len(self.deleted)} 条")
        if self.skipped:
            parts.append(f"跳过 {len(self.skipped)} 条")
        if self.failed:
            parts.append(f"失败 {len(self.failed)} 条")
        if self.delete_failed:
            parts.append(f"删除失败 {len(self.delete_failed)} 条")
        return "，".join(parts)


def build_merge_item(raw: Mapping[str, Any]) -> MergeItem | None:
    """Build a mergeable photo/video item from a raw TDLib message."""
    info = media_file_info(raw)
    if info is None or _int(info.get("file_id")) <= 0:
        return None
    content_type = str(info.get("content_type") or "")
    if content_type not in ALBUM_CONTENT_TYPES:
        return None
    content = raw.get("content") if isinstance(raw.get("content"), Mapping) else {}
    dimensions = _media_dimensions(raw, content_type)
    caption = _trim_caption(content.get("caption"))
    summary = _text_of_caption(caption) or str(info.get("file_name") or "")
    return MergeItem(
        message_id=_int(info.get("message_id")),
        content_type=content_type,
        file_id=_int(info.get("file_id")),
        width=dimensions.get("width", 1),
        height=dimensions.get("height", 1),
        duration=dimensions.get("duration", 1),
        supports_streaming=dimensions.get("supports_streaming", True),
        caption=caption,
        summary=" ".join(summary.split())[:90],
        protected=bool(raw.get("has_protected_content", False)),
    )


def build_album_contents(
    items: list[MergeItem],
    *,
    caption_policy: str = CAPTION_FIRST,
    remove_caption: bool = False,
) -> list[dict[str, Any]]:
    """Construct TDLib inputMessagePhoto / inputMessageVideo contents.

    The main file uses ``inputFileId`` so Telegram reuses the cloud file
    without downloading and re-uploading it.
    """
    policy = caption_policy if caption_policy in CAPTION_LABELS else CAPTION_FIRST
    contents: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if item.content_type == "messagePhoto":
            content: dict[str, Any] = {
                "@type": "inputMessagePhoto",
                "photo": {
                    "@type": "inputPhoto",
                    "photo": {"@type": "inputFileId", "id": int(item.file_id)},
                    "thumbnail": None,
                    "video": None,
                    "added_sticker_file_ids": [],
                    "width": max(1, int(item.width or 1)),
                    "height": max(1, int(item.height or 1)),
                },
                "caption": None,
                "show_caption_above_media": False,
                "self_destruct_type": None,
                "has_spoiler": False,
            }
        else:
            content = {
                "@type": "inputMessageVideo",
                "video": {
                    "@type": "inputVideo",
                    "video": {"@type": "inputFileId", "id": int(item.file_id)},
                    "thumbnail": None,
                    "cover": None,
                    "start_timestamp": 0,
                    "added_sticker_file_ids": [],
                    "duration": max(1, int(item.duration or 1)),
                    "width": max(1, int(item.width or 1)),
                    "height": max(1, int(item.height or 1)),
                    "supports_streaming": bool(item.supports_streaming),
                },
                "caption": None,
                "show_caption_above_media": False,
                "self_destruct_type": None,
                "has_spoiler": False,
            }
        if not remove_caption and item.caption is not None:
            if policy == CAPTION_ALL or (policy == CAPTION_FIRST and index == 0):
                content["caption"] = item.caption
        contents.append(content)
    return contents


def _merge_batches(items: list[MergeItem], limit: int) -> list[list[MergeItem]]:
    """Split into batches of 2..10, absorbing a trailing singleton."""
    if not items:
        return []
    batches: list[list[MergeItem]] = []
    for start in range(0, len(items), limit):
        batch = items[start:start + limit]
        if len(batch) == 1 and batches and len(batches[-1]) < MAX_ALBUM_SIZE:
            batches[-1].extend(batch)
        else:
            batches.append(batch)
    return batches


def _send_request(
    chat_id: int,
    topic_id: int,
    contents: list[dict[str, Any]],
) -> dict[str, Any]:
    topic = (
        {"@type": "messageTopicForum", "forum_topic_id": int(topic_id)}
        if topic_id else None
    )
    if len(contents) == 1:
        return {
            "@type": "sendMessage",
            "chat_id": int(chat_id),
            "topic_id": topic,
            "reply_to": None,
            "options": None,
            "reply_markup": None,
            "input_message_content": contents[0],
        }
    return {
        "@type": "sendMessageAlbum",
        "chat_id": int(chat_id),
        "topic_id": topic,
        "reply_to": None,
        "options": None,
        "input_message_contents": contents,
    }


def _sent_messages_ok(response: Any, expected: int) -> list[int]:
    messages = response.get("messages") if isinstance(response, Mapping) else None
    if not isinstance(messages, list) or len(messages) != expected:
        return []
    sent_ids: list[int] = []
    for message in messages:
        if not isinstance(message, Mapping):
            return []
        message_id = _int(message.get("id"))
        state = message.get("sending_state")
        if message_id <= 0 or (
            isinstance(state, Mapping) and state.get("@type") == "messageSendingStateFailed"
        ):
            return []
        sent_ids.append(message_id)
    return sent_ids


def merge_to_albums(
    request: Callable[[dict], Any],
    raw_messages: Iterable[Mapping[str, Any]],
    *,
    chat_id: int,
    topic_id: int = 0,
    options: MergeOptions | Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> MergeResult:
    """Re-send selected single media as albums; optionally delete source messages."""
    opts = (
        options.normalized() if isinstance(options, MergeOptions)
        else MergeOptions(**dict(options or {})).normalized()
    )
    cancel_exc = lambda _msg: MergeCancelled("已取消合并发送")
    items: list[MergeItem] = []
    result = MergeResult()
    for raw in raw_messages or ():
        if not isinstance(raw, Mapping):
            continue
        result.total += 1
        item = build_merge_item(raw)
        if item is None:
            result.skipped.append({
                "message_id": _int(raw.get("id")),
                "error": "仅支持照片与视频，且需要可用的云端 file_id",
            })
        else:
            items.append(item)
    items.sort(key=lambda item: item.message_id)
    if not items:
        return result

    batches = _merge_batches(items, opts.album_size)
    pacer = RequestPacer(opts.interval)
    write_app_log(
        "INFO",
        f"开始合并相册发送：{len(items)} 条照片/视频，{len(batches)} 个批次，"
        f"删除原消息={'是' if opts.delete_source else '否'}",
        source="merge",
    )

    for batch_index, batch in enumerate(batches, start=1):
        if cancelled is not None and cancelled():
            raise MergeCancelled("已取消合并发送")
        source_ids = [item.message_id for item in batch]
        contents = build_album_contents(
            batch, caption_policy=opts.caption_policy, remove_caption=opts.remove_caption,
        )
        query = _send_request(chat_id, topic_id, contents)
        label = "相册" if len(contents) > 1 else "单条媒体"
        try:
            response = call_paced(
                request, query, pacer=pacer, cancelled=cancelled, progress=progress,
                max_wait=opts.max_rate_wait, cancel_exc=cancel_exc,
            )
        except MergeCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate one failed batch
            protected_note = "；受保护内容可能无法通过 file_id 复用" if any(item.protected for item in batch) else ""
            reason = f"{exc}{protected_note}" if str(exc) else (f"发送失败{protected_note}")
            for item in batch:
                result.failed.append({
                    "message_id": item.message_id,
                    "summary": item.summary or item.label,
                    "error": reason,
                })
            write_app_log(
                "ERROR",
                f"合并发送失败（第 {batch_index}/{len(batches)} 批，"
                f"原消息 {source_ids}）：{reason}",
                source="merge",
            )
            continue

        sent_ids = _sent_messages_ok(response, len(contents))
        if not sent_ids:
            reason = "TDLib 未返回完整的已发送消息，已保留原消息避免丢失"
            for item in batch:
                result.failed.append({
                    "message_id": item.message_id,
                    "summary": item.summary or item.label,
                    "error": reason,
                })
            write_app_log("ERROR", f"合并发送结果异常（原消息 {source_ids}）：{reason}", source="merge")
            continue

        result.albums += 1
        result.sent_message_ids.extend(sent_ids)
        result.merged_sources.extend(source_ids)
        if opts.delete_source:
            delete_query = {
                "@type": "deleteMessages",
                "chat_id": int(chat_id),
                "message_ids": source_ids,
                "revoke": True,
            }
            try:
                call_paced(
                    request, delete_query, pacer=pacer, cancelled=cancelled,
                    progress=progress, max_wait=opts.max_rate_wait, cancel_exc=cancel_exc,
                )
                result.deleted.extend(source_ids)
            except MergeCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - sending already succeeded
                for item in batch:
                    result.delete_failed.append({
                        "message_id": item.message_id,
                        "summary": item.summary or item.label,
                        "error": f"新相册已发送，但删除原消息失败：{exc}",
                    })
                write_app_log(
                    "WARNING",
                    f"新相册已发送但删除原消息失败（原消息 {source_ids}，新消息 {sent_ids}）：{exc}",
                    source="merge",
                )
        if progress is not None:
            progress(
                f"已发送 {result.albums}/{len(batches)} 个{label} "
                f"（{len(result.merged_sources)}/{len(items)} 条原消息）…"
            )
    write_app_log(
        "INFO",
        f"合并相册发送结束：{result.summary}",
        source="merge",
    )
    return result


__all__ = [
    "ALBUM_CONTENT_TYPES", "CAPTION_ALL", "CAPTION_FIRST", "CAPTION_LABELS",
    "CAPTION_NONE", "DEFAULT_ALBUM_SIZE", "MAX_ALBUM_SIZE", "MIN_ALBUM_SIZE",
    "MergeCancelled", "MergeItem", "MergeOptions", "MergeResult",
    "build_album_contents", "build_merge_item", "merge_to_albums",
]
