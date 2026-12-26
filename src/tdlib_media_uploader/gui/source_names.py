# -*- coding: utf-8 -*-
"""Resolve and cache human-readable Telegram chat/topic names for source cards."""

from __future__ import annotations

from typing import Any, Mapping

from ..core.identity import canonical_target
from .preferences import target_label_key


def source_display_name(target: Mapping[str, Any] | None, names: Mapping[str, str] | None) -> str:
    """Format a source using chat/topic names, falling back to IDs only if needed."""
    if not isinstance(target, Mapping) or not target.get("chat_id"):
        return "未选择来源"
    names = names or {}
    is_channel = str(target.get("target_mode", "forum_topic")) == "channel"
    kind = "频道" if is_channel else "群组"
    chat = str(names.get("chat_title") or "").strip()
    chat_text = chat or f"Chat ID {target['chat_id']}"
    head = f"{kind} · {chat_text}"
    if not is_channel:
        topic = str(names.get("topic_name") or "").strip()
        topic_id = target.get("forum_topic_id") or 0
        if topic:
            head += f" / {topic}"
        elif topic_id:
            head += f" / 话题 {topic_id}"
    return head


def source_display_ids(target: Mapping[str, Any] | None) -> str:
    """Compact ID line shown beneath the source name (upload-page style)."""
    if not isinstance(target, Mapping) or not target.get("chat_id"):
        return ""
    ids = f"Chat ID {target['chat_id']}"
    if str(target.get("target_mode", "forum_topic")) != "channel" and target.get("forum_topic_id"):
        ids += f" · Topic ID {target['forum_topic_id']}"
    return ids


def resolve_source_names(
    target: Mapping[str, Any] | None,
    *,
    preferences: Any = None,
    session: Any = None,
    config: Any = None,
    online: bool = True,
) -> dict[str, str]:
    """Return cached names, refreshing them from TDLib when a name is missing.

    Lookup is read-only and fails softly: an offline or inaccessible source
    simply keeps its cached/empty names instead of blocking the UI.
    """
    if not isinstance(target, Mapping) or not target.get("chat_id"):
        return {}
    try:
        canonical = canonical_target(dict(target))
    except ValueError:
        return {}
    cached = dict(preferences.get_target_label(canonical)) if preferences is not None else {}
    is_channel = canonical.get("target_mode") == "channel"
    missing = (not cached.get("chat_title")) or (
        not is_channel and canonical.get("forum_topic_id") and not cached.get("topic_name")
    )
    if not missing or not online or session is None or config is None:
        return cached
    try:
        client = session.target_client(config)
        if client is None:
            return cached
        from ..telegram.targets import TargetDirectory  # noqa: PLC0415

        _chat, verified = TargetDirectory(client.request_target_info).verify_source(canonical)
    except Exception:  # noqa: BLE001 - name lookup must never break the UI
        return cached
    merged = {**cached, **{key: value for key, value in verified.items() if value}}
    if preferences is not None and verified:
        preferences.save_target_label(canonical, **verified)
        if merged.get("chat_title"):
            preferences.remember_target(canonical)
    return merged


__all__ = [
    "resolve_source_names", "source_display_ids", "source_display_name", "target_label_key",
]
