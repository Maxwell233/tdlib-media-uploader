# -*- coding: utf-8 -*-
"""Shared scan scope for Telegram chat-history based directory and title reads.

Qt-free so the extraction backends can consume it directly.  A scope answers
three questions: how far back to walk history, whether to count single messages
or media groups, and which time window to include.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

ALL_MODE = "all"
TIME_MODE = "time"
COUNT_MODE = "count"
MESSAGE_UNIT = "message"
GROUP_UNIT = "group"

SCAN_MODES: tuple[tuple[str, str], ...] = (
    (ALL_MODE, "全部扫描"),
    (TIME_MODE, "按时间范围"),
    (COUNT_MODE, "按数量"),
)
SCAN_UNITS: tuple[tuple[str, str], ...] = (
    (MESSAGE_UNIT, "按单条消息"),
    (GROUP_UNIT, "按组"),
)

DEFAULT_SCAN_COUNT = 300
MAX_SCAN_COUNT = 20000


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def day_start_ts(ts: int) -> int:
    """Unix timestamp of the local midnight for *ts* (0 -> 0)."""
    ts = _int(ts)
    if ts <= 0:
        return 0
    try:
        when = datetime.fromtimestamp(ts).astimezone()
        return int(datetime(when.year, when.month, when.day, tzinfo=when.tzinfo).timestamp())
    except (OverflowError, OSError, ValueError):
        return 0


def day_end_ts(ts: int) -> int:
    """Unix timestamp of the last second of the local day for *ts*."""
    start = day_start_ts(ts)
    return start + 86399 if start else 0


@dataclass(frozen=True)
class ScanScope:
    """Description of how much chat history to read.

    ``mode`` is one of ``all``, ``time`` or ``count``.  In ``count`` mode,
    ``unit`` chooses between single messages and media groups (albums / TOC
    groups) and ``count`` sets the target quantity.  In ``time`` mode,
    ``start_ts`` and ``end_ts`` are inclusive Unix timestamps; 0 means unbounded.
    """

    mode: str = COUNT_MODE
    unit: str = MESSAGE_UNIT
    count: int = DEFAULT_SCAN_COUNT
    start_ts: int = 0
    end_ts: int = 0

    def normalized(self) -> "ScanScope":
        mode = str(self.mode or COUNT_MODE)
        if mode not in {ALL_MODE, TIME_MODE, COUNT_MODE}:
            mode = COUNT_MODE
        unit = str(self.unit or MESSAGE_UNIT)
        if unit not in {MESSAGE_UNIT, GROUP_UNIT}:
            unit = MESSAGE_UNIT
        start = max(0, _int(self.start_ts))
        end = max(0, _int(self.end_ts))
        if end and start and end < start:
            start, end = end, start
        return ScanScope(
            mode=mode, unit=unit,
            count=max(1, min(MAX_SCAN_COUNT, _int(self.count, DEFAULT_SCAN_COUNT))),
            start_ts=start, end_ts=end,
        )

    def to_dict(self) -> dict[str, Any]:
        normalized = self.normalized()
        return {
            "mode": normalized.mode,
            "unit": normalized.unit,
            "count": normalized.count,
            "start_ts": normalized.start_ts,
            "end_ts": normalized.end_ts,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ScanScope":
        if isinstance(value, ScanScope):
            return value.normalized()
        if not isinstance(value, Mapping):
            return cls()
        return cls(
            mode=value.get("mode", COUNT_MODE),
            unit=value.get("unit", MESSAGE_UNIT),
            count=value.get("count", DEFAULT_SCAN_COUNT),
            start_ts=value.get("start_ts", 0),
            end_ts=value.get("end_ts", 0),
        ).normalized()

    def matches_date(self, date: int | None) -> bool:
        if self.mode != TIME_MODE:
            return True
        ts = _int(date)
        if self.start_ts and ts and ts < self.start_ts:
            return False
        if self.end_ts and ts and ts > self.end_ts:
            return False
        return True

    def describe(self) -> str:
        scope = self.normalized()
        if scope.mode == ALL_MODE:
            return "全部扫描"
        if scope.mode == TIME_MODE:
            fmt = "%Y-%m-%d"
            start = datetime.fromtimestamp(scope.start_ts).strftime(fmt) if scope.start_ts else "最早"
            end = datetime.fromtimestamp(scope.end_ts).strftime(fmt) if scope.end_ts else "最新"
            return f"按时间 {start} ~ {end}"
        unit = "组" if scope.unit == GROUP_UNIT else "条消息"
        return f"最近 {scope.count} {unit}"


__all__ = [
    "ALL_MODE", "COUNT_MODE", "DEFAULT_SCAN_COUNT", "GROUP_UNIT", "MAX_SCAN_COUNT",
    "MESSAGE_UNIT", "SCAN_MODES", "SCAN_UNITS", "TIME_MODE", "ScanScope",
    "day_end_ts", "day_start_ts",
]
