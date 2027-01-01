# -*- coding: utf-8 -*-
"""Shared, lock-protected JSON persistence for review history and counters.

``atomic_write_json`` prevents torn files, but not lost updates when two threads
each read-modify-write the same JSON.  ``mutate_json`` serialises the whole
read-modify-write transaction per state file within this process.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from threading import RLock
from typing import Any, Callable

from ..core.persistence import atomic_write_json

_LOG = logging.getLogger(__name__)
_LOCKS: dict[str, RLock] = {}
_LOCKS_GUARD = RLock()
SKIP_WRITE = object()


def lock_for(path: Path | str) -> RLock:
    key = str(Path(path).absolute()).casefold()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = RLock()
            _LOCKS[key] = lock
        return lock


def _read(path: Path, default_factory: Callable[[], Any], label: str) -> Any:
    try:
        if not path.exists():
            return default_factory()
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # Never fail silently with an empty counter table: a wiped counter table
        # would reset duplicate protections without any trace.
        _LOG.warning("%s状态读取失败（将使用空默认值，请检查文件是否损坏）：%s (%s)", label, path, exc)
        return default_factory()


def read_json(path: Path | str, default_factory: Callable[[], Any], *, label: str = "历史") -> Any:
    path = Path(path)
    with lock_for(path):
        return _read(path, default_factory, label)


def mutate_json(
    path: Path | str,
    default_factory: Callable[[], Any],
    mutator: Callable[[Any], tuple[Any, Any]],
    *,
    label: str = "历史",
) -> Any:
    """Run ``mutator(data) -> (new_data_or_SKIP_WRITE, result)`` under one lock."""
    path = Path(path)
    with lock_for(path):
        data = _read(path, default_factory, label)
        new_data, result = mutator(data)
        if new_data is not SKIP_WRITE:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, new_data)
        return result


__all__ = ["SKIP_WRITE", "lock_for", "read_json", "mutate_json"]
