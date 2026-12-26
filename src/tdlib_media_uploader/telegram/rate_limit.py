# -*- coding: utf-8 -*-
"""Shared Telegram flood-wait detection, waiting and request pacing.

Qt-free so both the directory/title backends and the GUI workers can reuse it.
"""

from __future__ import annotations

import math
import re
import time as _time
from typing import Any, Callable

DEFAULT_MAX_RATE_WAIT = 600.0

_RATE_TEXT = re.compile(
    r"(?:FLOOD_WAIT_|retry\s*after|too\s+many\s+requests|rate\s+limit)",
    re.IGNORECASE,
)
_SECONDS = re.compile(
    r"(?:FLOOD_WAIT_|retry\s*after\s*)(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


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
    return float(match.group(1)) if match else 0.0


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
    """Enforce a minimum interval between consecutive TDLib requests."""

    def __init__(self, interval: float = 0.0):
        self.interval = max(0.0, float(interval))
        self._next_at = 0.0

    def wait(self, *, cancelled: Callable[[], bool] | None = None) -> None:
        if self.interval <= 0:
            return
        now = _time.monotonic()
        deadline = self._next_at
        while deadline > now:
            if cancelled is not None and cancelled():
                return
            _time.sleep(min(0.05, max(0.0, deadline - now)))
            now = _time.monotonic()
        self._next_at = _time.monotonic() + self.interval


def call_paced(
    request: Callable[[dict], Any],
    query: dict,
    *,
    pacer: RequestPacer | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    max_wait: float = DEFAULT_MAX_RATE_WAIT,
    cancel_exc: Callable[[str], BaseException] | None = None,
) -> Any:
    """Call TDLib with pacing, waiting out any flood wait and retrying *query*.

    Unlike a short fixed-retry wrapper, this honors long ``retry after`` values
    (e.g. 198 seconds), reports the countdown and stays cancellable, so a batch
    does not burn through every remaining item against a closed rate window.
    """
    from .tdlib_common import TDLibCancelled, TDLibError

    def _cancel(message: str) -> BaseException:
        return cancel_exc(message) if cancel_exc is not None else RuntimeError(message)

    while True:
        if cancelled is not None and cancelled():
            raise _cancel("已取消")
        if pacer is not None:
            pacer.wait(cancelled=cancelled)
        try:
            return request(query)
        except TDLibCancelled as exc:
            raise _cancel("已取消") from exc
        except TDLibError as exc:
            wait = rate_limit_seconds(exc)
            if wait is None or wait > max_wait:
                raise
            if progress is not None:
                progress(f"Telegram 限流，等待 {math.ceil(wait)} 秒后继续（可随时取消）…")
            if not wait_for_rate_limit(
                wait, cancelled=cancelled, progress=progress, max_wait=max_wait,
            ):
                raise _cancel("已取消") from exc


__all__ = [
    "DEFAULT_MAX_RATE_WAIT", "RequestPacer", "call_paced", "is_rate_limit_error",
    "rate_limit_seconds", "wait_for_rate_limit",
]
