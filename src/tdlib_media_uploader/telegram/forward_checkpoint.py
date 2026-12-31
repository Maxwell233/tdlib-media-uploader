# -*- coding: utf-8 -*-
"""Durable resume checkpoint for large Telegram history scans.

A checkpoint is saved only when a scan is interrupted by a flood wait or user
cancellation, and removed as soon as the same scan completes.  It stores the
exact ``from_message_id`` cursor together with the raw messages collected so
far, so resuming does not re-read earlier pages and does not lose the newer
half of the result.  Switching chat, topic or scan scope invalidates it.

Qt-free so both the GUI and tests can use it directly.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ..config import paths
from .scan_scope import ScanScope

DEFAULT_CHECKPOINT_PATH = paths.STATE_DIR / "forward_scan_checkpoint.json"
_MAX_SAVED_COLLECTED = 200000


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def checkpoint_key(chat_id: int, topic_id: int, scope: ScanScope | Mapping[str, Any]) -> str:
    """Stable identity of a scan: source chat/topic plus normalized scope."""
    normalized = ScanScope.from_dict(scope)
    parts = normalized.to_dict()
    return json.dumps(
        {
            "chat_id": int(chat_id),
            "topic_id": int(topic_id),
            "mode": parts["mode"],
            "unit": parts["unit"],
            "count": parts["count"],
            "start_ts": parts["start_ts"],
            "end_ts": parts["end_ts"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


@dataclass
class ForwardScanCheckpoint:
    chat_id: int
    topic_id: int
    scope: dict[str, Any]
    from_message_id: int
    raw_seen: int = 0
    collected: list[dict[str, Any]] = field(default_factory=list)
    active_album: int | None = None
    group_keys: list[str] = field(default_factory=list)
    updated_at: float = 0.0

    @property
    def key(self) -> str:
        return checkpoint_key(self.chat_id, self.topic_id, self.scope)

    def matches(self, chat_id: int, topic_id: int, scope: ScanScope | Mapping[str, Any]) -> bool:
        return self.key == checkpoint_key(chat_id, topic_id, scope)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "key": self.key,
            "chat_id": int(self.chat_id),
            "topic_id": int(self.topic_id),
            "scope": ScanScope.from_dict(self.scope).to_dict(),
            "from_message_id": int(self.from_message_id),
            "raw_seen": int(self.raw_seen),
            "collected": self.collected,
            "active_album": self.active_album,
            "group_keys": self.group_keys,
            "updated_at": float(self.updated_at or time.time()),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "ForwardScanCheckpoint | None":
        if not isinstance(value, Mapping):
            return None
        chat_id = _int(value.get("chat_id"))
        topic_id = _int(value.get("topic_id"))
        from_id = _int(value.get("from_message_id"))
        if chat_id == 0 or from_id <= 1:
            return None
        scope = ScanScope.from_dict(value.get("scope")).to_dict()
        collected = [row for row in (value.get("collected") or []) if isinstance(row, Mapping)]
        if len(collected) > _MAX_SAVED_COLLECTED:
            return None
        active = value.get("active_album")
        group_keys = [str(key) for key in (value.get("group_keys") or []) if isinstance(key, str)]
        return cls(
            chat_id=chat_id,
            topic_id=topic_id,
            scope=scope,
            from_message_id=from_id,
            raw_seen=max(_int(value.get("raw_seen")), len(collected)),
            collected=collected,
            active_album=_int(active) if active is not None else None,
            group_keys=group_keys,
            updated_at=float(value.get("updated_at") or 0.0),
        )


class ForwardCheckpointStore:
    """Atomic JSON persistence for a single forward-scan checkpoint."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else DEFAULT_CHECKPOINT_PATH

    def load(self, *, chat_id: int | None = None, topic_id: int | None = None,
             scope: ScanScope | Mapping[str, Any] | None = None) -> ForwardScanCheckpoint | None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return None
        checkpoint = ForwardScanCheckpoint.from_dict(raw)
        if checkpoint is None:
            return None
        if chat_id is not None and topic_id is not None and scope is not None:
            if not checkpoint.matches(chat_id, topic_id, scope):
                return None
        return checkpoint

    def save(self, checkpoint: ForwardScanCheckpoint) -> None:
        if checkpoint.from_message_id <= 1 or len(checkpoint.collected) > _MAX_SAVED_COLLECTED:
            self.clear()
            return
        if not checkpoint.updated_at:
            checkpoint.updated_at = time.time()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(checkpoint.to_dict(), ensure_ascii=False, separators=(",", ":"))
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            return


__all__ = [
    "DEFAULT_CHECKPOINT_PATH", "ForwardCheckpointStore", "ForwardScanCheckpoint",
    "checkpoint_key",
]
