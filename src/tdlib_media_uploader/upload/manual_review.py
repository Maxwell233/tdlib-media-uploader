# -*- coding: utf-8 -*-
"""Persistent history for manually reviewed uncertain upload journals."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any, Mapping

from ..config import paths
from ..core.persistence import atomic_write_json

HISTORY_LIMIT = 200
_STATE_NAME = "manual_review_history.json"


def state_path() -> Path:
    return paths.DATA_DIR / "state" / _STATE_NAME


def _read_state() -> list[dict[str, Any]]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
    except (OSError, ValueError):
        pass
    return []


def load_history() -> list[dict[str, Any]]:
    """Return manual review entries, oldest first."""
    return _read_state()


def append_history(entry: Mapping[str, Any]) -> None:
    """Append one manual review event; keep the newest HISTORY_LIMIT rows."""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    history = _read_state()
    row = dict(entry)
    row.setdefault("time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    row.setdefault("status", "已处理")
    history.append(row)
    atomic_write_json(path, history[-HISTORY_LIMIT:])


__all__ = ["HISTORY_LIMIT", "state_path", "load_history", "append_history"]
