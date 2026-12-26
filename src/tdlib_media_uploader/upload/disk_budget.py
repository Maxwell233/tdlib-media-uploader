"""Per-volume reservations for concurrent staging and conversion."""

from collections import defaultdict
from pathlib import Path
from shutil import disk_usage
from threading import Lock
from .staging import should_stage

_lock = Lock()
_reserved: dict[int, int] = defaultdict(int)


def estimate(plan, stager, cache):
    amounts: dict = defaultdict(int)
    for item in plan.pending_items:
        size = item.snapshot.size
        if stager and stager.directory and should_stage(item.path, stager.mode):
            amounts[stager.directory] += size
        if item.path.suffix.lower() not in {".jpg", ".jpeg"}:
            amounts[cache] += size + size // 20
        amounts[cache] += 1024**2
    return amounts


class DiskBudget:
    def __init__(self, stager, cache, opts, report):
        self.stager, self.cache = stager, cache
        self.floor = opts.get("min_gb", 5) * 1024**3
        self.percent = opts.get("min_percent", 5)
        self.report = report
        self.reservations = {}

    def reserve(self, key, plan):
        return self.reserve_paths(key, estimate(plan, self.stager, self.cache).items())

    def reserve_paths(self, key, paths):
        volumes = {}
        amounts: dict = defaultdict(int)
        for directory, amount in paths:
            folder = Path(directory)
            while not folder.exists() and folder.parent != folder:
                folder = folder.parent
            dev = folder.stat().st_dev
            volumes[dev] = folder
            amounts[dev] += amount
        with _lock:
            for dev, amount in amounts.items():
                usage = disk_usage(volumes[dev])
                floor = max(self.floor, usage.total * self.percent // 100)
                if usage.free - _reserved[dev] - amount < floor:
                    return False
            for dev, amount in amounts.items():
                _reserved[dev] += amount
            self.reservations[key] = amounts
        return True

    def release(self, key):
        with _lock:
            for dev, amount in self.reservations.pop(key, {}).items():
                _reserved[dev] -= amount
