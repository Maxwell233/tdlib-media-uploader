# -*- coding: utf-8 -*-
"""Durable resume progress for an in-flight message-forwarding job.

A job is identified by its source, destination, send mode and the exact set of
selected message IDs.  After every successfully forwarded batch (an Album is
always one atomic batch), the delivered message IDs are written atomically so
a pause, stop, flood-wait interruption or restart can resume without sending
anything twice.  Changing the destination or selection starts a new job.

Qt-free so both the GUI and tests can use it directly.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..config import paths

DEFAULT_PROGRESS_PATH = paths.STATE_DIR / "forward_progress.json"
_MAX_TASKS = 20


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def progress_key(
    from_chat_id: int,
    from_topic_id: int,
    to_chat_id: int,
    to_topic_id: int,
    message_ids: Iterable[int],
    mode: str = "forward",
) -> str:
    """Stable identity of a forwarding job."""
    ids = sorted({_int(mid) for mid in message_ids if _int(mid) > 0})
    payload = json.dumps(
        {
            "from": [int(from_chat_id), int(from_topic_id)],
            "to": [int(to_chat_id), int(to_topic_id)],
            "mode": str(mode or "forward"),
            "ids": ids,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class ForwardProgress:
    key: str
    from_chat_id: int
    from_topic_id: int
    to_chat_id: int
    to_topic_id: int
    message_ids: list[int] = field(default_factory=list)
    mode: str = "forward"
    forwarded: set[int] = field(default_factory=set)
    updated_at: float = 0.0

    @property
    def remaining(self) -> int:
        return len(set(self.message_ids) - self.forwarded)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "from_chat_id": int(self.from_chat_id),
            "from_topic_id": int(self.from_topic_id),
            "to_chat_id": int(self.to_chat_id),
            "to_topic_id": int(self.to_topic_id),
            "mode": str(self.mode or "forward"),
            "message_ids": [int(mid) for mid in self.message_ids],
            "forwarded": sorted(int(mid) for mid in self.forwarded),
            "updated_at": float(self.updated_at or time.time()),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ForwardProgress | None":
        if not isinstance(value, Mapping):
            return None
        key = str(value.get("key") or "")
        from_chat_id = _int(value.get("from_chat_id"))
        to_chat_id = _int(value.get("to_chat_id"))
        if not key or from_chat_id == 0 or to_chat_id == 0:
            return None
        ids = [_int(mid) for mid in (value.get("message_ids") or [])]
        ids = sorted({mid for mid in ids if mid > 0})
        forwarded = {_int(mid) for mid in (value.get("forwarded") or []) if _int(mid) > 0}
        expected = progress_key(
            from_chat_id, _int(value.get("from_topic_id")),
            to_chat_id, _int(value.get("to_topic_id")),
            ids, str(value.get("mode") or "forward"),
        )
        if key != expected:
            return None
        return cls(
            key=key,
            from_chat_id=from_chat_id,
            from_topic_id=_int(value.get("from_topic_id")),
            to_chat_id=to_chat_id,
            to_topic_id=_int(value.get("to_topic_id")),
            mode=str(value.get("mode") or "forward"),
            message_ids=ids,
            forwarded=forwarded.intersection(ids),
            updated_at=float(value.get("updated_at") or 0.0),
        )


class ForwardProgressStore:
    """Atomic JSON persistence for per-job forwarding progress."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else DEFAULT_PROGRESS_PATH

    def _read_all(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return {}
        if not isinstance(raw, Mapping) or int(raw.get("version") or 0) != 1:
            return {}
        tasks = raw.get("tasks")
        return {str(k): v for k, v in tasks.items() if isinstance(k, str) and isinstance(v, Mapping)} if isinstance(tasks, Mapping) else {}

    def _write_all(self, tasks: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(
            {"version": 1, "tasks": tasks}, ensure_ascii=False, separators=(",", ":"),
        )
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def load(self, key: str) -> ForwardProgress | None:
        return ForwardProgress.from_dict(self._read_all().get(key))

    def save(self, progress: ForwardProgress) -> None:
        tasks = self._read_all()
        progress.updated_at = float(progress.updated_at or time.time())
        tasks[progress.key] = progress.to_dict()
        if len(tasks) > _MAX_TASKS:
            oldest = sorted(tasks, key=lambda item: float(tasks[item].get("updated_at") or 0.0))
            for key in oldest[: len(tasks) - _MAX_TASKS]:
                tasks.pop(key, None)
        self._write_all(tasks)

    def clear(self, key: str) -> None:
        tasks = self._read_all()
        if key not in tasks:
            return
        tasks.pop(key, None)
        if tasks:
            self._write_all(tasks)
        else:
            self.clear_all()

    def clear_all(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            return

    def latest(self) -> ForwardProgress | None:
        tasks = self._read_all()
        if not tasks:
            return None
        candidates = [ForwardProgress.from_dict(value) for value in tasks.values()]
        valid = [item for item in candidates if item is not None and item.remaining > 0]
        if not valid:
            return None
        return max(valid, key=lambda item: item.updated_at)


__all__ = [
    "DEFAULT_PROGRESS_PATH", "ForwardProgress", "ForwardProgressStore", "progress_key",
]
