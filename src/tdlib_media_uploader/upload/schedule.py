"""Persistent per-task scheduling. Absolute start, local recurring window."""

from ..i18n import tr

from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Schedule:
    start: int = 0
    begin: int = 0
    end: int = 0
    priority: int = 0

    def __post_init__(self):
        if (
            any(type(v) is not int for v in asdict(self).values())
            or not 0 <= self.start < 253402214400
            or not 0 <= self.begin < 1440
            or not 0 <= self.end < 1440
            or not -1 <= self.priority <= 1
        ):
            raise ValueError(tr("无效的任务时间或优先级"))

    def ready(self, now):
        minute = now.hour * 60 + now.minute
        if self.start and now.timestamp() < self.start:
            return False
        if self.begin == self.end:
            return True
        if self.begin < self.end:
            return self.begin <= minute < self.end
        return minute >= self.begin or minute < self.end

    def label(self):
        parts = []
        if self.start:
            parts.append(datetime.fromtimestamp(self.start).strftime("%Y-%m-%d %H:%M"))
        if self.begin != self.end:
            parts.append(
                tr("每日 ")
                + "–".join(f"{m // 60:02}:{m % 60:02}" for m in (self.begin, self.end))
            )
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
