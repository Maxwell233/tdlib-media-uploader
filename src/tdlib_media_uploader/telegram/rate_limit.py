# -*- coding: utf-8 -*-
"""Shared Telegram flood-wait detection, waiting and request pacing.

Qt-free so both the directory/title backends and the GUI workers can reuse it.
"""

from __future__ import annotations

import math
import re
import threading
import time as _time
from typing import Any, Callable

from .tdlib_common import TDLibCancelled, TDLibError

DEFAULT_MAX_RATE_WAIT = 600.0
DEFAULT_NO_SECONDS_BACKOFF = 5.0

# Only idempotent read queries may be retried after a TDLib request timeout.
# Write queries (forwardMessages, editMessageCaption, sendMessageAlbum, ...) must
# never be replayed automatically: the first attempt may already have succeeded.
_READONLY_RETRY_TYPES = frozenset({
    "getChatHistory", "getForumTopicHistory", "getMessageProperties",
    "getFile", "getMessages", "getMessage", "getRemoteFile",
    "getChat", "getSupergroup", "getBasicGroup", "getForumTopic",
    "getChatMember", "getDiscussionMessage",
})

# Write queries that send media to Telegram: pacing is reported per batch,
# not as a history scan.
_FORWARD_WRITE_TYPES = frozenset({
    "forwardMessages", "sendMessageAlbum", "sendMessage", "sendMediaGroup",
})

# Non-scan, non-forwarding write operations (caption edits, message deletion):
# they must not be described as "自动续扫" in progress messages.
_OTHER_WRITE_TYPES = frozenset({
    "editMessageCaption", "editMessageText", "editMessageMedia",
    "deleteMessages", "setChatTitle", "pinChatMessage", "unpinChatMessage",
})


def _activity(query_type: str) -> str:
    if query_type in _FORWARD_WRITE_TYPES:
        return "forward"
    if query_type in _OTHER_WRITE_TYPES:
        return "write"
    return "scan"

_RATE_TEXT = re.compile(
    r"(?:FLOOD_WAIT_|retry\s*after|too\s+many\s+requests|rate\s+limit)",
    re.IGNORECASE,
)
_SECONDS = re.compile(
    r"(?:FLOOD_WAIT_|retry\s*after\s*)(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


class RateLimitWaitExceeded(TDLibError):
    """Telegram requested a flood wait longer than the configured maximum.

    Kept as a ``TDLibError`` with ``retry_after`` so every existing error
    classifier still treats it as a rate limit (never as user cancellation),
    while its message explains why the batch stopped.
    """

    def __init__(self, wait: float, max_wait: float):
        self.max_wait = float(max_wait)
        text = (
            f"FLOOD_WAIT_{int(math.ceil(wait))}：Telegram 限流要求等待 "
            f"{int(math.ceil(wait))} 秒，超过当前等待上限 {int(math.ceil(max_wait))} 秒，"
            "已停止本批；请稍后重试或调高 [tdlib] rate_limit_max_wait_seconds。"
        )
        super().__init__(429, text, response_received=True)
        self.retry_after = float(wait)


def rate_limit_seconds(exc: Any) -> float | None:
    """Return Telegram's requested wait in seconds, or None if *exc* is not a flood wait."""
    wait = getattr(exc, "retry_after", None)
    if isinstance(wait, (int, float)) and not isinstance(wait, bool):
        if math.isfinite(wait) and wait >= 0:
            return float(wait)
    text = str(getattr(exc, "message", "") or exc)
    if not _RATE_TEXT.search(text):
        return None
    match = _SECONDS.search(text)
    # A flood-wait without an explicit delay still needs a real backoff;
    # returning 0.0 would immediately hammer the same closed rate window.
    return float(match.group(1)) if match else DEFAULT_NO_SECONDS_BACKOFF


def is_rate_limit_error(exc: Any) -> bool:
    """Whether *exc* represents a Telegram rate limit / flood wait."""
    return rate_limit_seconds(exc) is not None


def wait_for_rate_limit(
    seconds: float | None,
    *,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    max_wait: float = DEFAULT_MAX_RATE_WAIT,
) -> bool:
    """Wait out a flood wait with cancellation support.

    Returns True when the wait finished, False when cancelled or when the
    requested delay exceeds *max_wait*.
    """
    if seconds is None or seconds < 0 or seconds > max_wait:
        return False
    deadline = _time.monotonic() + float(seconds)
    displayed: int | None = None
    while True:
        remaining = deadline - _time.monotonic()
        if remaining <= 0:
            return True
        if cancelled is not None and cancelled():
            return False
        if progress is not None:
            left = max(1, math.ceil(remaining))
            if left != displayed:
                progress(f"Telegram 限流，等待 {left} 秒后继续（可随时取消）…")
                displayed = left
        _time.sleep(min(0.2, remaining))


class RequestPacer:
    """Enforce a minimum interval between consecutive TDLib requests (thread-safe)."""

    def __init__(self, interval: float = 0.0):
        self._lock = threading.RLock()
        self._interval = max(0.0, float(interval))
        self._next_at = 0.0

    @property
    def interval(self) -> float:
        with self._lock:
            return self._interval

    @interval.setter
    def interval(self, value: float) -> None:
        with self._lock:
            self._interval = max(0.0, float(value))

    def wait(
        self, *, cancelled: Callable[[], bool] | None = None,
        extra: float = 0.0,
    ) -> None:
        """Wait until the next request slot; *extra* adds a one-off delay.

        ``extra`` is applied only to this call and does not change the pacer's
        persistent interval (so a heavier Album batch does not permanently
        slow down subsequent single-message batches).
        """
        extra = max(0.0, float(extra))
        with self._lock:
            interval = max(0.0, float(self._interval))
            if interval <= 0 and extra <= 0:
                return
            now = _time.monotonic()
            deadline = max(now, self._next_at) + extra
            while deadline > now:
                if cancelled is not None and cancelled():
                    return
                _time.sleep(min(0.05, max(0.0, deadline - now)))
                now = _time.monotonic()
            self._next_at = _time.monotonic() + interval


def call_paced(
    request: Callable[[dict], Any],
    query: dict,
    *,
    pacer: RequestPacer | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    max_wait: float = DEFAULT_MAX_RATE_WAIT,
    cancel_exc: Callable[[str], BaseException] | None = None,
    on_rate_limit: Callable[[float], None] | None = None,
    timeout_retries: int = 2,
    extra_wait: float = 0.0,
) -> Any:
    """Call TDLib with pacing, waiting out any flood wait and retrying *query*.

    Unlike a short fixed-retry wrapper, this honors long ``retry after`` values
    (e.g. 198 seconds), reports the countdown and stays cancellable, so a batch
    does not burn through every remaining item against a closed rate window.
    Idempotent read queries also get a bounded retry on ``TimeoutError``.
    """
    def _cancel(message: str) -> BaseException:
        return cancel_exc(message) if cancel_exc is not None else RuntimeError(message)

    base_interval = pacer.interval if pacer is not None else 0.0
    stable_requests = 0
    timeout_attempts = 0
    max_timeout_retries = max(0, int(timeout_retries))
    query_type = str(query.get("@type") or "")
    activity = _activity(query_type)
    extra_pending = max(0.0, float(extra_wait))
    while True:
        if cancelled is not None and cancelled():
            raise _cancel("已取消")
        if pacer is not None:
            # One-off extra_wait belongs to the logical call, not each retry
            # after a flood wait: apply it once, never compound it per retry.
            if extra_pending > 0:
                pacer.wait(cancelled=cancelled, extra=extra_pending)
                extra_pending = 0.0
            else:
                pacer.wait(cancelled=cancelled)
        try:
            result = request(query)
        except TDLibCancelled as exc:
            raise _cancel("已取消") from exc
        except TimeoutError as exc:
            # Never replay a write request whose submission state is unknown.
            if (
                getattr(exc, "submitted", False)
                or query_type not in _READONLY_RETRY_TYPES
                or timeout_attempts >= max_timeout_retries
            ):
                raise
            timeout_attempts += 1
            if progress is not None:
                progress(f"{query_type} 请求超时，第 {timeout_attempts}/{max_timeout_retries} 次自动重试…")
            _time.sleep(min(2.0, 0.5 * timeout_attempts))
            continue
        except TDLibError as exc:
            wait = rate_limit_seconds(exc)
            if wait is None:
                raise
            if wait > max_wait:
                error = RateLimitWaitExceeded(wait, max_wait)
                if progress is not None:
                    progress(str(error))
                raise error from exc
            stable_requests = 0
            if progress is not None:
                resume = {"forward": "自动继续转发", "write": "自动继续操作"}.get(activity, "自动续扫")
                progress(f"Telegram 限流，等待 {math.ceil(wait)} 秒后{resume}（可随时取消）…")
            if not wait_for_rate_limit(
                wait, cancelled=cancelled, progress=progress, max_wait=max_wait,
            ):
                raise _cancel("已取消") from exc
            if on_rate_limit is not None:
                on_rate_limit(wait)
            # Automatically back off after a flood wait so a long scan or
            # forwarding job does not keep hitting the same risk-control
            # window, then relax gradually after enough successful requests.
            if pacer is not None:
                current = getattr(pacer, "interval", None)
                current_value = float(current) if isinstance(current, (int, float)) else 0.0
                base_value = float(base_interval) if isinstance(base_interval, (int, float)) else 0.0
                backoff = min(5.0, max(base_value, 0.5, float(wait) / 10.0))
                pacer.interval = max(current_value, backoff)
                if progress is not None:
                    if activity == "forward":
                        progress(f"已自动放缓转发节奏至 {pacer.interval:.1f} 秒/批")
                    elif activity == "write":
                        progress(f"已自动放缓请求节奏至 {pacer.interval:.1f} 秒/次")
                    else:
                        progress(f"已自动放缓请求节奏至 {pacer.interval:.1f} 秒/次继续扫描")
        else:
            current = getattr(pacer, "interval", None) if pacer is not None else None
            if isinstance(current, (int, float)) and isinstance(base_interval, (int, float)) and current > base_interval:
                stable_requests += 1
                if stable_requests >= 20:
                    pacer.interval = max(base_interval, current * 0.8)
                    stable_requests = 0
            return result


__all__ = [
    "DEFAULT_MAX_RATE_WAIT", "DEFAULT_NO_SECONDS_BACKOFF", "RateLimitWaitExceeded",
    "RequestPacer", "call_paced", "is_rate_limit_error",
    "rate_limit_seconds", "wait_for_rate_limit",
]
