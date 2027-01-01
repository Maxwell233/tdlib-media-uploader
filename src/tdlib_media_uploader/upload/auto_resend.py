# -*- coding: utf-8 -*-
"""Silent auto-resend guard and history for uncertain upload journals."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..config import paths
from ..core.filesystem import stable_path
from ..core.identity import canonical_target
from .history_store import SKIP_WRITE, mutate_json, read_json

# A fixed silent ceiling prevents an infinite "uncertain -> resend -> uncertain"
# loop when Telegram keeps rate-limiting the same Album.
AUTO_RESEND_LIMIT = 2
HISTORY_LIMIT = 200
_STATE_NAME = "auto_resend_state.json"


def state_path() -> Path:
    return paths.DATA_DIR / "state" / _STATE_NAME


def normalize_root(root: Any) -> str:
    text = str(root or "").strip()
    return stable_path(text) if text else ""


def resend_key(kind: str, target: Mapping[str, Any] | None, source_root: str = "") -> str:
    """Build a stable key for one upload scope (type + target + normalized source root)."""
    canonical = canonical_target(dict(target)) if isinstance(target, Mapping) else {}
    chat_id = canonical.get("chat_id", "")
    topic_id = canonical.get("forum_topic_id", "")
    root = normalize_root(source_root).casefold()
    return f"{str(kind or '').strip().lower()}|{chat_id}|{topic_id}|{root}"


def _empty_state() -> dict[str, Any]:
    return {"counts": {}, "history": []}


def _normalise_state(raw: Any) -> dict[str, Any]:
    state = raw if isinstance(raw, dict) else {}
    if not isinstance(state.get("counts"), dict):
        state["counts"] = {}
    if not isinstance(state.get("history"), list):
        state["history"] = []
    return state


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def record_attempt(key: str) -> tuple[bool, int]:
    """Reserve one auto-resend attempt; return (allowed, attempt_number)."""
    def _mut(raw):
        state = _normalise_state(raw)
        attempt = _safe_int(state["counts"].get(key, 0)) + 1
        if attempt > AUTO_RESEND_LIMIT:
            return SKIP_WRITE, (False, attempt - 1)
        state["counts"][key] = attempt
        return state, (True, attempt)

    return mutate_json(state_path(), _empty_state, _mut, label="自动重发")


def refund_attempt(key: str) -> None:
    """Return a reserved attempt when settlement failed before taking effect."""
    def _mut(raw):
        state = _normalise_state(raw)
        current = _safe_int(state["counts"].get(key, 0))
        if current <= 1:
            state["counts"].pop(key, None)
        else:
            state["counts"][key] = current - 1
        return state, None

    mutate_json(state_path(), _empty_state, _mut, label="自动重发")


def reset_key(key: str) -> None:
    def _mut(raw):
        state = _normalise_state(raw)
        if key not in state["counts"]:
            return SKIP_WRITE, None
        state["counts"].pop(key, None)
        return state, None

    mutate_json(state_path(), _empty_state, _mut, label="自动重发")


def reset_all_counts() -> None:
    def _mut(raw):
        state = _normalise_state(raw)
        if not state["counts"]:
            return SKIP_WRITE, None
        state["counts"] = {}
        return state, None

    mutate_json(state_path(), _empty_state, _mut, label="自动重发")


def load_history() -> list[dict[str, Any]]:
    raw = _read_state()
    history = raw["history"]
    return [entry for entry in history if isinstance(entry, dict)]


def _read_state() -> dict[str, Any]:
    raw = read_json(state_path(), _empty_state, label="自动重发")
    return _normalise_state(raw)


def append_history(entry: Mapping[str, Any]) -> None:
    """Append one system auto-resend event; keep the newest HISTORY_LIMIT rows."""
    def _mut(raw):
        state = _normalise_state(raw)
        row = dict(entry)
        row.setdefault("time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if "resolved" in row:
            row["resolved"] = bool(row["resolved"])
            row["status"] = "已处理" if row["resolved"] else "未处理"
        history = [r for r in state["history"] if isinstance(r, dict)] + [row]
        state["history"] = history[-HISTORY_LIMIT:]
        return state, None

    mutate_json(state_path(), _empty_state, _mut, label="自动重发")


__all__ = [
    "AUTO_RESEND_LIMIT", "HISTORY_LIMIT", "state_path", "resend_key", "normalize_root",
    "record_attempt", "refund_attempt", "reset_key", "reset_all_counts",
    "load_history", "append_history",
]
