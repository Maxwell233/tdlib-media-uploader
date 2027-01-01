# -*- coding: utf-8 -*-
"""Persistent history for manually reviewed uncertain upload journals."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..config import paths
from .history_store import mutate_json, read_json

HISTORY_LIMIT = 200
_STATE_NAME = "manual_review_history.json"


def state_path() -> Path:
    return paths.DATA_DIR / "state" / _STATE_NAME


def load_history() -> list[dict[str, Any]]:
    """Return manual review entries, oldest first."""
    raw = read_json(state_path(), list, label="人工核对")
    return [row for row in raw if isinstance(row, dict)] if isinstance(raw, list) else []


def append_history(entry: Mapping[str, Any]) -> None:
    """Append one manual review event; keep the newest HISTORY_LIMIT rows."""
    def _mut(history):
        rows = [r for r in history if isinstance(r, dict)] if isinstance(history, list) else []
        row = dict(entry)
        row.setdefault("time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        resolved = bool(row.get("resolved", True))
        row["resolved"] = resolved
        row["status"] = "已处理" if resolved else "未处理"
        rows.append(row)
        return rows[-HISTORY_LIMIT:], None

    mutate_json(state_path(), list, _mut, label="人工核对")


__all__ = ["HISTORY_LIMIT", "state_path", "load_history", "append_history"]
