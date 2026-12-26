# -*- coding: utf-8 -*-
"""Local history of title write-backs and rollback helpers (Qt-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import time
from typing import Any, Iterable, Mapping
import uuid

from ..config import paths
from ..core.persistence import atomic_write_json
from .titles import TitleGroup, TitleItem

MAX_HISTORY_ENTRIES = 1000


@dataclass(frozen=True)
class TitleHistoryEntry:
    """One successfully written-back caption, enough to roll it back."""

    id: str
    timestamp: float
    chat_id: int
    target: dict[str, Any] = field(default_factory=dict)
    key: str = ""
    message_id: int = 0
    number: int = 0
    old_caption: str = ""
    new_caption: str = ""
    reverted: bool = False

    @property
    def chat_label(self) -> str:
        labels = self.target.get("names") if isinstance(self.target.get("names"), dict) else {}
        return str(labels.get("chat_title") or self.chat_id or "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "timestamp": self.timestamp, "chat_id": self.chat_id,
            "target": dict(self.target), "key": self.key, "message_id": self.message_id,
            "number": self.number, "old_caption": self.old_caption,
            "new_caption": self.new_caption, "reverted": bool(self.reverted),
        }

    @classmethod
    def from_dict(cls, value: Any) -> "TitleHistoryEntry | None":
        if not isinstance(value, Mapping):
            return None
        try:
            return cls(
                id=str(value.get("id") or uuid.uuid4().hex),
                timestamp=float(value.get("timestamp") or 0),
                chat_id=int(value.get("chat_id") or 0),
                target=dict(value.get("target") or {}) if isinstance(value.get("target"), Mapping) else {},
                key=str(value.get("key") or ""),
                message_id=int(value.get("message_id") or 0),
                number=int(value.get("number") or 0),
                old_caption=str(value.get("old_caption") or ""),
                new_caption=str(value.get("new_caption") or ""),
                reverted=bool(value.get("reverted", False)),
            )
        except (TypeError, ValueError):
            return None


class TitleHistoryStore:
    """Append-only JSON store of caption edits kept beside the application data."""

    def __init__(self, path=None):
        self.path = path if path is not None else paths.DATA_DIR / "title_history.json"
        self.error = None

    def load(self) -> list[TitleHistoryEntry]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            self.error = f"无法读取标题历史（{self.path}）：{exc}"
            return []
        entries = payload.get("entries") if isinstance(payload, Mapping) else None
        if not isinstance(entries, list):
            return []
        parsed = [entry for raw in entries if (entry := TitleHistoryEntry.from_dict(raw)) is not None]
        return parsed[-MAX_HISTORY_ENTRIES:]

    def save(self, entries: Iterable[TitleHistoryEntry]) -> bool:
        if self.error:
            return False
        payload = {
            "schema_version": 1,
            "entries": [entry.to_dict() for entry in list(entries)[-MAX_HISTORY_ENTRIES:]],
        }
        try:
            atomic_write_json(self.path, payload)
        except Exception as exc:
            self.error = f"无法保存标题历史（{self.path}）：{exc}"
            return False
        return True

    def record_result(
        self,
        result: Mapping[str, Any] | None,
        *,
        target: Mapping[str, Any] | None = None,
        timestamp: float | None = None,
    ) -> list[TitleHistoryEntry]:
        """Append successfully edited captions from ``apply_title_edits``."""
        edited = [item for item in (result or {}).get("edited") or () if isinstance(item, Mapping)]
        if not edited:
            return []
        now = float(timestamp if timestamp is not None else time.time())
        entries = self.load()
        target_data = dict(target or {})
        for index, record in enumerate(edited):
            entries.append(TitleHistoryEntry(
                id=f"{int(now * 1000)}-{uuid.uuid4().hex[:8]}",
                timestamp=now,
                chat_id=int(result.get("chat_id") or target_data.get("chat_id") or 0),
                target=target_data,
                key=str(record.get("key") or ""),
                message_id=int(record.get("message_id") or 0),
                number=int(record.get("number") or 0),
                old_caption=str(record.get("old_caption") or ""),
                new_caption=str(record.get("caption") or ""),
                reverted=False,
            ))
        self.save(entries)
        return entries[-len(edited):]

    def mark_reverted(self, ids: Iterable[str], *, timestamp: float | None = None) -> bool:
        wanted = {str(item) for item in ids}
        entries = self.load()
        now = float(timestamp if timestamp is not None else time.time())
        changed = False
        for index, entry in enumerate(entries):
            if entry.id in wanted and entry.message_id and not entry.reverted:
                entries[index] = TitleHistoryEntry(
                    **{**entry.to_dict(), "reverted": True, "timestamp": now}
                )
                changed = True
        return self.save(entries) if changed else True


def revert_groups(entries: Iterable[TitleHistoryEntry]) -> list[TitleGroup]:
    """Build ``TitleGroup`` objects that restore each entry's previous caption."""
    groups: list[TitleGroup] = []
    for entry in entries:
        if not entry.message_id or entry.reverted:
            continue
        item = TitleItem(message_id=entry.message_id, content_type="messageDocument")
        groups.append(TitleGroup(
            key=entry.key or f"hist:{entry.message_id}",
            number=entry.number,
            album_id=0,
            leader_id=entry.message_id,
            kind="other",
            items=(item,),
            original_caption=entry.new_caption,
            base_title="",
            caption=entry.old_caption,
        ))
    return groups


__all__ = ["MAX_HISTORY_ENTRIES", "TitleHistoryEntry", "TitleHistoryStore", "revert_groups"]
