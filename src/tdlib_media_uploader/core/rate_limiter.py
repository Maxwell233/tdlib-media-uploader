# -*- coding: utf-8 -*-
"""Average upload-rate pacing for TDLib submissions.

TDLib performs the actual socket transfer from the local file path passed to
``sendMessage`` / ``sendMessageAlbum`` and has no public bandwidth cap.  This
limiter therefore paces *submission* of each album: the gap before the next
submission is sized so that ``bytes / elapsed`` cannot exceed the configured
average rate.  Combined with a single concurrent TDLib upload when limiting is
active, this keeps overall bandwidth close to the configured ceiling; the
instantaneous rate of one already-started large file is still owned by TDLib.
"""

from __future__ import annotations

import time
from typing import Callable

from .concurrency import CancellationRequested, cancelable_sleep


class UploadRateLimiter:
    """Pace album submissions against an average bytes-per-second budget."""

    def __init__(
        self,
        kbps: int = 0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], bool] | None = None,
    ):
        self._clock = clock
        self._sleep = sleep
        self._limit_bps = 0.0
        self._next_slot = 0.0
        self.set_limit(kbps)

    @property
    def kbps(self) -> int:
        """Configured ceiling in KiB/s; 0 means unlimited."""
        return int(round(self._limit_bps / 1024))

    @property
    def bytes_per_second(self) -> float:
        return self._limit_bps

    def set_limit(self, kbps: int) -> None:
        try:
            value = max(0, int(kbps or 0))
        except (TypeError, ValueError):
            value = 0
        self._limit_bps = value * 1024.0
        if value == 0:
            self._next_slot = 0.0
        else:
            self._next_slot = min(self._next_slot, self._clock())

    def wait_for(
        self,
        size: int,
        *,
        cancel_token=None,
        cancel_event=None,
    ) -> float:
        """Wait until *size* bytes may be submitted and reserve the slot.

        Returns the number of seconds spent waiting.  Raises
        ``CancellationRequested`` if cancelled while pacing.
        """
        if self._limit_bps <= 0 or size <= 0:
            return 0.0
        now = self._clock()
        before = now
        wait = max(0.0, self._next_slot - now)
        if wait > 0:
            if self._sleep is not None:
                if not self._sleep(wait):
                    raise CancellationRequested("限速等待已取消")
            elif not cancelable_sleep(
                wait, cancel_event, cancel_token=cancel_token, quantum=0.1
            ):
                raise CancellationRequested("限速等待已取消")
            now = self._clock()
        start = max(now, self._next_slot)
        self._next_slot = start + float(size) / self._limit_bps
        return max(0.0, start - before)

    def reset(self) -> None:
        self._next_slot = 0.0


def estimated_seconds(size: int, kbps: int) -> float:
    """Estimate transfer time for *size* bytes at *kbps* KiB/s."""
    bps = max(0, int(kbps or 0)) * 1024.0
    if bps <= 0 or size <= 0:
        return 0.0
    return float(size) / bps


__all__ = ["UploadRateLimiter", "estimated_seconds"]
