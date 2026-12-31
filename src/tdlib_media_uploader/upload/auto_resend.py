# -*- coding: utf-8 -*-
"""Silent auto-resend guard and history for uncertain upload journals."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any, Mapping

from ..config import paths
from ..core.identity import canonical_target
from ..core.persistence import atomic_write_json

# A fixed silent ceiling prevents an infinite "uncertain -> resend -> uncertain"
# loop when Telegram keeps rate-limiting the same Album.
AUTO_RESEND_LIMIT = 2
HISTORY_LIMIT = 200
_STATE_NAME = "auto_resend_state.json"


def state_path() -> Path:
    return paths.DATA_DIR / "state" / _STATE_NAME


def resend_key(kind: str, target: Mapping[str, Any] | None, source_root: str = "") -> str:
    """Build a stable key for one upload scope (type + target + source root)."""
    canonical = canonical_target(dict(target)) if isinstance(target, Mapping) else {}
    chat_id = canonical.get("chat_id", "")
    topic_id = canonical.get("forum_topic_id", "")
    root = str(source_root or "").strip().casefold()
    return f"{str(kind or '').strip().lower()}|{chat_id}|{topic_id}|{root}"


def _read_state() -> dict[str, Any]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"counts": {}, "history": []}


def _write_state(state: Mapping[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, dict(state))


def record_attempt(key: str) -> tuple[bool, int]:
    """Consume one auto-resend attempt; return (allowed, attempt_number)."""
    state = _read_state()
    counts = state.get("counts")
    if not isinstance(counts, dict):
        counts = {}
    attempt = int(counts.get(key, 0) or 0) + 1
    if attempt > AUTO_RESEND_LIMIT:
        return False, attempt - 1
    counts[key] = attempt
    state["counts"] = counts
    _write_state(state)
    return True, attempt


def reset_key(key: str) -> None:
    state = _read_state()
    counts = state.get("counts")
    if isinstance(counts, dict) and key in counts:
        counts.pop(key, None)
        state["counts"] = counts
        _write_state(state)


def reset_all_counts() -> None:
    state = _read_state()
    if state.get("counts"):
        state["counts"] = {}
        _write_state(state)


def load_history() -> list[dict[str, Any]]:
    state = _read_state()
    history = state.get("history")
    if not isinstance(history, list):
        return []
    return [entry for entry in history if isinstance(entry, dict)]


def append_history(entry: Mapping[str, Any]) -> None:
    """Append one system auto-resend event; keep the newest HISTORY_LIMIT rows."""
    state = _read_state()
    history = [row for row in state.get("history", []) if isinstance(row, dict)] if isinstance(
        state.get("history"), list
    ) else []
    row = dict(entry)
    row.setdefault("time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    history.append(row)
    state["history"] = history[-HISTORY_LIMIT:]
    state.setdefault("counts", {})
    _write_state(state)


__all__ = [
    "AUTO_RESEND_LIMIT", "HISTORY_LIMIT", "state_path", "resend_key",
    "record_attempt", "reset_key", "reset_all_counts", "load_history", "append_history",
]
