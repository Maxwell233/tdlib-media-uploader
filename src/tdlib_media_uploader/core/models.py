"""Main-Agent-owned V2 data contracts.

These models are deliberately transport- and GUI-neutral.  The V1.9
dictionary-shaped results remain valid until their owning migration phase is
integrated; new modules must translate at their boundary instead of creating a
second incompatible model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Mapping


class BatchStatus(str, Enum):
    """Durable send states shared by the engine, journal and UI."""

    PREPARED = "PREPARED"
    SUBMITTED = "SUBMITTED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


FAILURE_STAGES: tuple[str, ...] = (
    "pre_submit",
    "request_rejected",
    "send_failed",
    "partial_delivery",
    "unknown",
    "persistence",
)


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    """The one-stat source identity captured during discovery."""

    path: str
    size: int
    mtime_ns: int

    def as_tuple(self) -> tuple[int, int]:
        return self.size, self.mtime_ns

    def __iter__(self):
        # Preserve the convenient tuple-unpacking behavior of the legacy
        # filesystem compatibility layer.
        yield self.size
        yield self.mtime_ns


@dataclass(frozen=True, slots=True)
class MediaItem:
    """A discovered media file plus the immutable facts used for identity."""

    path: Path
    source_root: Path
    media_kind: str
    snapshot: FileSnapshot
    capture_time: datetime | None = None
    group_name: str = ""
    month_key: str | None = None
    date_tag: str = ""
    fallback: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


def media_item_record(item: MediaItem) -> dict:
    values = dict(item.metadata) if isinstance(item.metadata, Mapping) else {}
    values.update(
        {
            "path": item.path,
            "source_root": item.source_root,
            "media_kind": item.media_kind,
            "scan_size": item.snapshot.size,
            "scan_mtime_ns": item.snapshot.mtime_ns,
            "capture_time": item.capture_time,
            "group_name": item.group_name,
            "month_key": item.month_key,
            "date_tag": item.date_tag,
            "fallback": item.fallback,
        }
    )
    return values


@dataclass(frozen=True, slots=True)
class AlbumPlan:
    """A complete, stable Album boundary produced before preflight/upload."""

    key: str
    kind: str
    source_root: Path
    group_label: str
    number: int
    items: tuple[MediaItem, ...]
    pending_items: tuple[MediaItem, ...]
    caption: str
    target: Mapping[str, Any] = field(default_factory=dict)
    caption_entities: tuple[Mapping[str, Any], ...] = ()
    filename_rule: tuple[str, bool, int, int] | None = None


@dataclass(frozen=True, slots=True)
class ContentBuildResult:
    """Contents plus per-item outcomes discovered while building an Album.

    Most strategies can return a plain sequence of Telegram contents.  A
    strategy that encounters a transient source-readability problem after
    preflight may instead return this result and defer only the affected
    items, allowing the engine to send the remaining items without changing
    the Album boundary.
    """

    contents: tuple[Mapping[str, Any], ...] = ()
    ready_items: tuple[MediaItem, ...] | None = None
    deferred_items: tuple[MediaItem, ...] = ()
    failed_items: tuple[MediaItem, ...] = ()
    errors: tuple[str, ...] = ()
    size_limited_items: tuple[MediaItem, ...] = ()  # Subset of failed_items.


@dataclass(frozen=True, slots=True)
class UploadBatchResult:
    """The final observed result for one Album send attempt."""

    album_key: str
    status: BatchStatus
    message_ids: tuple[int, ...] = ()
    confirmed_items: tuple[MediaItem, ...] = ()
    error: str | None = None
    deferred_items: tuple[MediaItem, ...] = ()
    failure_stage: str | None = None


@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """A structured progress update consumable by CLI, GUI or tests."""

    kind: str
    phase: str
    completed: int
    total: int
    path: str | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class PreliminaryProgressEvent:
    uploaded_bytes: int
    total_bytes: int
    bytes_per_second: float


@dataclass(frozen=True, slots=True)
class LogEvent:
    """A durable/log-view update independent of Qt widgets."""

    level: str
    message: str
    source: str = "app"


@dataclass(frozen=True, slots=True)
class AlbumAttemptEvent:
    """Current whole-Album attempt and time until the next send."""

    album_number: int
    album_key: str
    attempt: int
    max_attempts: int
    last_error: str | None = None
    retry_in_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class AlbumSettledEvent:
    """One Album result after the engine has processed its send and persistence outcome."""

    batch: UploadBatchResult
    failed_items: tuple[MediaItem, ...] = ()
    deferred_items: tuple[MediaItem, ...] = ()


@dataclass(frozen=True, slots=True)
class AuthEvent:
    """A TDLib authentication state update for the GUI adapter."""

    state: str
    message: str = ""


@dataclass(frozen=True, slots=True)
class ScanResult:
    """A strategy-level scan result with explicit cancellation semantics."""

    items: tuple[MediaItem, ...] = ()
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class UploadRunResult:
    """The aggregate result of one engine-owned upload run."""

    status: str
    batches: tuple[UploadBatchResult, ...] = ()
    error: str | None = None
    deferred_items: tuple[MediaItem, ...] = ()
    failed_items: tuple[MediaItem, ...] = ()
    scanned_items: tuple[MediaItem, ...] = ()
    cancelled: bool = False
    confirmed_before_run: tuple[MediaItem, ...] = ()
    paused: bool = False


Event = ProgressEvent | PreliminaryProgressEvent | LogEvent | AuthEvent | AlbumAttemptEvent | AlbumSettledEvent


__all__ = [
    "AlbumAttemptEvent",
    "AlbumPlan",
    "AlbumSettledEvent",
    "AuthEvent",
    "BatchStatus",
    "ContentBuildResult",
    "Event",
    "FileSnapshot",
    "LogEvent",
    "MediaItem",
    "PreliminaryProgressEvent",
    "ProgressEvent",
    "ScanResult",
    "UploadBatchResult",
    "UploadRunResult",
]
