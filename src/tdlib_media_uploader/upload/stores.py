"""In-memory upload state and journal adapters."""
from collections.abc import Mapping, Sequence
from typing import Any
import json

from ..core.models import BatchStatus, MediaItem
from ..core.identity import canonical_target
from .planner import item_identity
from .delivery import _as_ids


def _stable_target(target: Mapping[str, Any] | None) -> str:
    try:
        value = canonical_target(dict(target or {})) or dict(target or {})
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(target or {})


def _item_key(item: Any) -> tuple[object, ...]:
    if isinstance(item, MediaItem):
        return item_identity(item)
    if isinstance(item, Mapping):
        snapshot = item.get("snapshot")
        if snapshot is not None and hasattr(snapshot, "size"):
            size = snapshot.size
            mtime_ns = snapshot.mtime_ns
        else:
            size = item.get("scan_size", item.get("size"))
            mtime_ns = item.get("scan_mtime_ns", item.get("mtime_ns"))
        return (
            str(item.get("path", "")),
            str(item.get("source_root", "")),
            str(item.get("media_kind", "")),
            size,
            mtime_ns,
        )
    return (str(item),)


class MemoryStateStore:
    """Small reference checkpoint store used when no durable adapter is given."""

    def __init__(self):
        self.completed: dict[tuple[object, ...], tuple[int, ...]] = {}

    def is_completed(self, item: Any) -> bool:
        return _item_key(item) in self.completed

    def mark_album_completed(self, items: Sequence[Any], message_ids=None) -> None:
        ids = _as_ids(message_ids)
        for item in items:
            self.completed[_item_key(item)] = ids


class MemoryJournalStore:
    """Reference journal that exposes the same transition ordering as V1.9."""

    _UNRESOLVED = frozenset({"PREPARED", "SUBMITTED", "CONFIRMED", "UNKNOWN"})

    def __init__(self):
        self.records: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.history: list[tuple[str, str, str]] = []

    def _key(self, kind: str, album_key: str, target=None) -> tuple[str, str, str]:
        return (str(kind).strip().lower(), str(album_key), _stable_target(target))

    def unresolved(self, kind: str, album_key: str, target=None):
        record = self.records.get(self._key(kind, album_key, target))
        if record and str(record.get("status", "")).upper() in self._UNRESOLVED:
            return dict(record)
        return None

    def prepare(self, kind: str, album_key: str, items=None, *, target=None, **diagnostics):
        record = {
            "kind": str(kind).strip().lower(),
            "album_key": str(album_key),
            "status": BatchStatus.PREPARED.value,
            "items": list(items or []),
            "message_ids": [],
            "target": dict(target or {}),
            **diagnostics,
        }
        self.records[self._key(kind, album_key, target)] = record
        self.history.append((str(kind).strip().lower(), str(album_key), record["status"]))
        return dict(record)

    def submitted(self, kind: str, album_key: str, message_ids, *, target=None):
        return self.update(
            kind,
            album_key,
            BatchStatus.SUBMITTED.value,
            message_ids=message_ids,
            target=target,
        )

    def update(self, kind: str, album_key: str, status: str, *, target=None, **kwargs):
        key = self._key(kind, album_key, target)
        record = self.records.setdefault(
            key,
            {
                "kind": str(kind).strip().lower(),
                "album_key": str(album_key),
                "items": [],
                "target": dict(target or {}),
            },
        )
        record["status"] = str(status).strip().upper()
        self.history.append((str(kind).strip().lower(), str(album_key), record["status"]))
        for name, value in kwargs.items():
            if value is not None:
                record[name] = list(value) if name.endswith("_ids") else value
        return dict(record)

    def mark_confirmed(self, kind: str, album_key: str, message_ids=None, *, target=None):
        return self.update(
            kind,
            album_key,
            BatchStatus.CONFIRMED.value,
            message_ids=message_ids,
            target=target,
        )

    def failed(self, kind: str, album_key: str, error: str = "", *, target=None):
        return self.update(kind, album_key, BatchStatus.FAILED.value, error=error, target=target)

    def unknown(self, kind: str, album_key: str, error: str = "", *, target=None):
        return self.update(kind, album_key, BatchStatus.UNKNOWN.value, error=error, target=target)

    def finalize(self, kind: str, album_key: str, *, target=None) -> bool:
        return self.records.pop(self._key(kind, album_key, target), None) is not None
