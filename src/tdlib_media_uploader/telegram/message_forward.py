# -*- coding: utf-8 -*-
"""Forward or copy Telegram messages with pacing, cancellation and failure isolation.

Qt-free so both tests and GUI worker threads can reuse the same backend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from .media_download import CONTENT_TYPE_LABELS
from .rate_limit import RequestPacer, call_paced, rate_limit_seconds
from .scan_scope import ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope

FORWARD_MODE = "forward"
COPY_MODE = "copy"
MODE_LABELS = {FORWARD_MODE: "原样转发", COPY_MODE: "作为副本发送"}
DEFAULT_BATCH_SIZE = 10
MAX_BATCH_SIZE = 100

# Conservative-by-default pacing presets to avoid Telegram flood waits on
# large forwarding jobs.  Values are (batch_size, interval_seconds).
PACING_PRESETS: dict[str, tuple[int, float]] = {
    "fast": (10, 0.2),
    "balanced": (5, 0.6),
    "conservative": (2, 1.2),
}
PACING_LABELS = {"fast": "快速", "balanced": "均衡", "conservative": "保守"}
DEFAULT_PACING = "balanced"


def pacing_values(pacing: str | None) -> tuple[int, float]:
    """Return the (batch_size, interval) for a named forwarding pace."""
    return PACING_PRESETS.get(str(pacing or ""), PACING_PRESETS[DEFAULT_PACING])

_EXTRA_LABELS = {
    "messageText": "文字",
    "messageService": "服务消息",
    "messageSticker": "贴纸",
    "messagePoll": "投票",
    "messageLocation": "位置",
    "messageVenue": "地点",
    "messageContact": "联系人",
    "messageDice": "骰子",
    "messageGame": "游戏",
    "messageInvoice": "账单",
    "messageCall": "通话",
    "messageUnsupported": "不支持的消息",
}
CONTENT_LABELS = {**_EXTRA_LABELS, **CONTENT_TYPE_LABELS}


class ForwardCancelled(RuntimeError):
    """The user stopped the forward job."""


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text_of(raw: Mapping[str, Any]) -> str:
    for key in ("content", "caption"):
        block = raw.get(key)
        if not isinstance(block, Mapping):
            continue
        for field in ("text", "caption"):
            value = block.get(field)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())
            if isinstance(value, Mapping):
                inner = value.get("text")
                if isinstance(inner, str) and inner.strip():
                    return " ".join(inner.split())
    return ""


@dataclass(frozen=True)
class ForwardItem:
    message_id: int
    content_type: str = ""
    date: int = 0
    text: str = ""
    album_id: int = 0

    @property
    def label(self) -> str:
        return CONTENT_LABELS.get(self.content_type, self.content_type or "消息")

    @property
    def summary(self) -> str:
        text = self.text
        if len(text) > 90:
            text = text[:89] + "…"
        return text or self.label


@dataclass(frozen=True)
class ForwardOptions:
    mode: str = FORWARD_MODE
    remove_caption: bool = False
    batch_size: int = DEFAULT_BATCH_SIZE
    interval: float = 0.0
    max_rate_wait: float = 600.0
    pacing: str = ""

    def normalized(self) -> "ForwardOptions":
        mode = str(self.mode or FORWARD_MODE)
        if mode not in MODE_LABELS:
            mode = FORWARD_MODE
        try:
            batch = max(1, min(MAX_BATCH_SIZE, int(self.batch_size)))
        except (TypeError, ValueError):
            batch = DEFAULT_BATCH_SIZE
        pacing = str(self.pacing or "")
        if pacing not in PACING_LABELS:
            pacing = ""
        return ForwardOptions(
            mode=mode,
            remove_caption=bool(self.remove_caption and mode == COPY_MODE),
            batch_size=batch,
            interval=max(0.0, min(10.0, float(self.interval or 0.0))),
            max_rate_wait=max(0.0, float(self.max_rate_wait or 0.0)),
            pacing=pacing,
        )


@dataclass
class ForwardResult:
    total: int = 0
    forwarded: list[int] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return f"成功转发 {len(self.forwarded)} 条，失败 {len(self.failed)} 条（共 {self.total} 条）"


def forward_items(messages: Iterable[Mapping[str, Any]]) -> list[ForwardItem]:
    """Build selectable forward items from raw TDLib messages, oldest first."""
    items: list[ForwardItem] = []
    seen: set[int] = set()
    for raw in messages:
        if not isinstance(raw, Mapping):
            continue
        message_id = _int(raw.get("id"))
        content_type = str(raw.get("content", {}).get("@type") or "") if isinstance(raw.get("content"), Mapping) else ""
        if message_id <= 0 or message_id in seen or content_type == "messageService":
            continue
        seen.add(message_id)
        items.append(ForwardItem(
            message_id=message_id,
            content_type=content_type,
            date=_int(raw.get("date")),
            text=_text_of(raw),
            album_id=_int(raw.get("media_album_id")),
        ))
    items.sort(key=lambda item: item.message_id)
    return items


def fetch_raw_messages(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    scope: ScanScope | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = 600.0,
) -> tuple[list[dict[str, Any]], int]:
    """Page history (newest first) and return raw messages, oldest first."""
    effective = scope.normalized() if isinstance(scope, ScanScope) else ScanScope(
        mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300,
    )
    target_messages = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == MESSAGE_UNIT else None
    )
    target_groups = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == GROUP_UNIT else None
    )
    unlimited = effective.mode in {ALL_MODE, TIME_MODE}
    max_raw = 200000 if unlimited else max(effective.count * 8, 2000)
    from_id = 0
    raw_seen = 0
    collected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    group_keys: set[str] = set()
    finishing_album: int | None = None
    reached_old_limit = False
    reached_target = False
    pacer = RequestPacer(scan_interval)
    cancel_exc = lambda _msg: ForwardCancelled("已取消读取")

    while True:
        if cancelled is not None and cancelled():
            raise ForwardCancelled("已取消读取")
        if (target_messages is not None and len(collected) >= target_messages) or reached_target or reached_old_limit:
            break
        query = (
            {"@type": "getForumTopicHistory", "chat_id": int(chat_id),
             "forum_topic_id": int(topic_id), "from_message_id": from_id, "offset": 0, "limit": 100}
            if topic_id else
            {"@type": "getChatHistory", "chat_id": int(chat_id),
             "from_message_id": from_id, "offset": 0, "limit": 100, "only_local": False}
        )
        response = call_paced(
            request, query, pacer=pacer, cancelled=cancelled, progress=progress,
            max_wait=max_rate_wait, cancel_exc=cancel_exc,
        )
        messages = response.get("messages") if isinstance(response, Mapping) else None
        if not isinstance(messages, list) or not messages:
            break
        advanced = False
        for raw in messages:
            if not isinstance(raw, Mapping):
                continue
            message_id = _int(raw.get("id"))
            if message_id <= 0 or message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            from_id = message_id
            advanced = True
            raw_seen += 1
            date = _int(raw.get("date"))
            if effective.mode == TIME_MODE and not effective.matches_date(date):
                if effective.start_ts and date and date < effective.start_ts:
                    reached_old_limit = True
                    break
                continue
            content = raw.get("content")
            if not isinstance(content, Mapping) or content.get("@type") == "messageService":
                continue
            album = _int(raw.get("media_album_id"))
            if finishing_album is not None:
                if album == finishing_album:
                    collected.append(raw)
                    continue
                reached_target = True
                break
            collected.append(raw)
            if target_messages is not None and len(collected) >= target_messages:
                break
            if target_groups is not None:
                key = f"album:{album}" if album else f"msg:{message_id}"
                group_keys.add(key)
                if len(group_keys) >= target_groups:
                    if album:
                        finishing_album = album
                    else:
                        reached_target = True
                    break
        if progress is not None:
            progress(f"已读取 {len(collected)} 条可转发消息（扫描 {raw_seen} 条）…")
        if not advanced or from_id <= 1 or reached_target or reached_old_limit or raw_seen >= max_raw:
            break
    collected.sort(key=lambda raw: _int(raw.get("id")))
    return collected, raw_seen


def _forward_request(
    from_chat_id: int,
    to_chat_id: int,
    to_topic_id: int,
    message_ids: list[int],
    options: ForwardOptions,
) -> dict[str, Any]:
    return {
        "@type": "forwardMessages",
        "chat_id": int(to_chat_id),
        "topic_id": (
            {"@type": "messageTopicForum", "forum_topic_id": int(to_topic_id)}
            if to_topic_id else None
        ),
        "from_chat_id": int(from_chat_id),
        "message_ids": [int(mid) for mid in message_ids],
        "options": None,
        "send_copy": options.mode == COPY_MODE,
        "remove_caption": bool(options.remove_caption),
    }


def forward_messages(
    request: Callable[[dict], Any],
    items: Iterable[ForwardItem],
    *,
    from_chat_id: int,
    to_chat_id: int,
    to_topic_id: int = 0,
    options: ForwardOptions | Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
) -> ForwardResult:
    """Forward selected messages in batches; isolate protected/unforwardable items."""
    opts = (
        options.normalized() if isinstance(options, ForwardOptions)
        else ForwardOptions(**dict(options or {})).normalized()
    )
    selected = sorted(
        (item for item in items if item.message_id > 0),
        key=lambda item: item.message_id,
    )
    result = ForwardResult(total=len(selected))
    if not selected:
        return result
    pacer = RequestPacer(opts.interval)
    cancel_exc = lambda _msg: ForwardCancelled("已取消转发")
    done_count = 0
    base_interval = opts.interval
    current_interval = base_interval
    stable_batches = 0

    def _forwarded_ok(returned: Any, index: int) -> bool:
        return (
            isinstance(returned, list)
            and index < len(returned)
            and isinstance(returned[index], Mapping)
            and _int(returned[index].get("id")) > 0
        )

    for start in range(0, len(selected), opts.batch_size):
        batch = selected[start:start + opts.batch_size]
        ids = [item.message_id for item in batch]
        query = _forward_request(from_chat_id, to_chat_id, to_topic_id, ids, opts)
        rate_limited = False

        def _progress(text: str) -> None:
            nonlocal rate_limited
            if "限流" in str(text or ""):
                rate_limited = True
            if progress is not None:
                progress(text)

        pacer.interval = current_interval
        try:
            response = call_paced(
                request, query, pacer=pacer, cancelled=cancelled, progress=_progress,
                max_wait=opts.max_rate_wait, cancel_exc=cancel_exc,
            )
        except ForwardCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate one failed batch
            # A rate-limit error beyond max_wait must not be retried item by
            # item; that would just hammer the same closed rate window.
            if rate_limit_seconds(exc) is None and len(batch) > 1:
                if progress is not None:
                    progress(f"批次转发失败，正在逐条核验（{len(batch)} 条）…")
                for item in batch:
                    single_query = _forward_request(
                        from_chat_id, to_chat_id, to_topic_id, [item.message_id], opts,
                    )
                    try:
                        single = call_paced(
                            request, single_query, pacer=pacer, cancelled=cancelled,
                            progress=_progress, max_wait=opts.max_rate_wait,
                            cancel_exc=cancel_exc,
                        )
                    except ForwardCancelled:
                        raise
                    except Exception as single_exc:  # noqa: BLE001
                        result.failed.append({
                            "message_id": item.message_id,
                            "summary": item.summary,
                            "error": str(single_exc),
                        })
                        continue
                    returned_single = single.get("messages") if isinstance(single, Mapping) else None
                    if _forwarded_ok(returned_single, 0):
                        result.forwarded.append(item.message_id)
                    else:
                        result.failed.append({
                            "message_id": item.message_id,
                            "summary": item.summary,
                            "error": "该消息受保护或不允许转发/复制",
                        })
            else:
                for item in batch:
                    result.failed.append({
                        "message_id": item.message_id, "summary": item.summary, "error": str(exc),
                    })
            done_count += len(batch)
            if progress is not None:
                progress(f"已处理 {done_count}/{len(selected)} 条")
            continue
        if rate_limited:
            current_interval = min(10.0, max(current_interval * 2.0, max(base_interval, 1.0)))
            stable_batches = 0
            if progress is not None:
                progress(f"已自动放缓转发节奏至 {current_interval:.1f} 秒/批")
        else:
            stable_batches += 1
            if current_interval > base_interval and stable_batches >= 3:
                current_interval = max(base_interval, current_interval * 0.7)
                stable_batches = 0
        returned = response.get("messages") if isinstance(response, Mapping) else None
        for index, item in enumerate(batch):
            if _forwarded_ok(returned, index):
                result.forwarded.append(item.message_id)
            else:
                result.failed.append({
                    "message_id": item.message_id,
                    "summary": item.summary,
                    "error": "该消息受保护或不允许转发/复制",
                })
        done_count += len(batch)
        if progress is not None:
            progress(f"已处理 {done_count}/{len(selected)} 条")
    return result


__all__ = [
    "CONTENT_LABELS", "COPY_MODE", "DEFAULT_BATCH_SIZE", "DEFAULT_PACING", "FORWARD_MODE",
    "MODE_LABELS", "PACING_LABELS", "PACING_PRESETS",
    "ForwardCancelled", "ForwardItem", "ForwardOptions", "ForwardResult",
    "fetch_raw_messages", "forward_items", "forward_messages", "pacing_values",
]
