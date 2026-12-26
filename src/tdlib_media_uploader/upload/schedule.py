"""Persistent per-task scheduling. Absolute start, local recurring window."""

from ..i18n import tr

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class Schedule:
    start: int = 0
    begin: int = 0
    end: int = 0
    priority: int = 0
    days: int = 127
    extra: tuple[tuple[int, int], ...] = ()
    gap: int = 0

    def __post_init__(self):
        if (
            any(type(v) is not int for v in (self.start, self.begin, self.end, self.priority, self.days, self.gap))
            or not 1 <= self.days <= 127 or not 0 <= self.gap <= 86400
            or not isinstance(self.extra, (list, tuple)) or len(self.extra) > 24
            or any(not isinstance(pair, (list, tuple)) or len(pair) != 2 or
                   any(type(v) is not int or not 0 <= v < 1440 for v in pair) for pair in self.extra)
            or not 0 <= self.start < 253402214400
            or not 0 <= self.begin < 1440
            or not 0 <= self.end < 1440
            or not -1 <= self.priority <= 1
        ):
            raise ValueError(tr("无效的任务时间或优先级"))
        object.__setattr__(self, "extra", tuple(tuple(p) for p in self.extra if p[0] != p[1] and self.begin != self.end))

    @property
    def restricted(self):
        return self.days != 127 or self.begin != self.end

    def ready(self, now):
        if self.start and now.timestamp() < self.start:
            return False
        minute = now.hour * 60 + now.minute
        for start, end in ((self.begin, self.end), *self.extra):
            overnight = start > end
            weekday = (now.weekday() - int(overnight and minute < end)) % 7
            if self.days & (1 << weekday) and (
                start == end or start <= minute < end or overnight and (minute >= start or minute < end)
            ):
                return True
        return False

    def next_time(self, now):
        base = max(now, datetime.fromtimestamp(self.start)) if self.start else now
        if self.ready(base):
            return base
        midnight = base.replace(hour=0, minute=0, second=0, microsecond=0)
        return min(when for d in range(9) for a, b in ((self.begin, self.end), *self.extra)
                   if (when := midnight + timedelta(days=d, minutes=a if a != b else 0)) >= base
                   and self.ready(when))

    def forecast(self, seconds: float, now: datetime):
        """Estimate local completion, merging overlapping or contiguous windows."""
        base = self.next_time(now)
        if not self.restricted:
            return base + timedelta(seconds=seconds), 1
        day = base.replace(hour=0, minute=0, second=0, microsecond=0)
        windows = sorted(((self.begin, self.end), *self.extra))
        until = base
        count = 0
        for offset in range(-1, 367):
            midnight = day + timedelta(days=offset)
            if not self.days & (1 << midnight.weekday()):
                continue
            for start, end in windows:
                if start == end:
                    start, end = 0, 1440
                begin = midnight + timedelta(minutes=start)
                close = midnight + timedelta(minutes=end + (1440 if end < start else 0))
                if close <= until:
                    continue
                count += int(not count or begin > until)
                cursor = max(until, begin)
                capacity = (close - cursor).total_seconds()
                if seconds <= capacity:
                    return cursor + timedelta(seconds=seconds), count
                seconds -= capacity
                until = close
        return None

    def label(self):
        parts = []
        if self.start:
            parts.append(datetime.fromtimestamp(self.start).strftime("%Y-%m-%d %H:%M"))
        if self.begin != self.end:
            parts.append(
                tr("每日 ")
                + "–".join(f"{m // 60:02}:{m % 60:02}" for m in (self.begin, self.end))
            )
        parts.extend(f"{a//60:02}:{a%60:02}–{b//60:02}:{b%60:02}" for a, b in self.extra)
        if self.days != 127:
            parts.append("D " + ",".join(str(i+1) for i in range(7) if self.days & 1 << i))
        if self.gap:
            parts.append(f"+{self.gap}s")
        if self.priority:
            parts.append(tr("高优先级") if self.priority > 0 else tr("低优先级"))
        return " · ".join(parts)


def choose(tasks, now=None):
    now = now or datetime.now()
    return max(
        (t for t in tasks if t.schedule.ready(now)),
        default=None,
        key=lambda t: t.schedule.priority,
    )
