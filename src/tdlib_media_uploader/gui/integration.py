"""Qt-free adapters between the GUI window and the V2 upload lifecycle.

This module connects the three V2 media strategies to the durable V1.9 state,
journal and TDLib helpers. Media pipelines own media-specific
probing and input construction; the V2 engine owns plan traversal, send state
transitions and checkpoints.
"""

from __future__ import annotations

from ..i18n import tr

from collections import deque
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
import importlib
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..core.album import DEFAULT_CAPTION_LIMIT
from ..core.compat import call_supported as _call_supported
from ..core.filesystem import stable_path

from ..contracts import UploadContext
from ..config.snapshot import snapshot_config
from ..core.models import FileSnapshot
from ..core.models import (
    AlbumAttemptEvent,
    AlbumPlan,
    AlbumSettledEvent,
    AuthEvent,
    BatchStatus,
    LogEvent,
    MediaItem,
    PreliminaryProgressEvent,
    ProgressEvent,
    ScanResult,
    UploadRunResult,
)
from ..media import ImageStrategy, MixedStrategy, VideoStrategy
from ..media.artifact_cache import prune_media_artifacts
from ..media.runtime import media_scope, pipeline_value
from ..core.models import media_item_record as _legacy_item
from ..core.source_snapshot import validate_snapshots
from ..telegram.send_result import SendResult
from ..telegram.targets import TargetRejected, pending_media_kinds
from ..upload.retry import AlbumRetryPolicy, QueueSendPolicy
from ..upload.staging import LocalStager
from ..upload.engine import (
    UploadCancelled,
    UploadEngine,
)


def _format_bytes(value: float | int | None) -> str:
    size = float(value or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} TiB"


_MEDIA_PIPELINES = {
    "image": "tdlib_media_uploader.media.image_pipeline",
    "mixed": "tdlib_media_uploader.media.mixed_pipeline",
    "video": "tdlib_media_uploader.media.video_pipeline",
}
_STRATEGIES = {
    "image": ImageStrategy,
    "mixed": MixedStrategy,
    "video": VideoStrategy,
}
_STATE_DIR_NAMES = {
    "image": "IMAGE_STATE_DIR",
    "mixed": "MIXED_STATE_DIR",
    "video": "VIDEO_STATE_DIR",
}
_ROOT_NAMES = {
    "image": "IMAGE_DIR",
    "mixed": "MIXED_DIR",
    "video": "VIDEO_DIR",
}
_DEVICE_MODELS = {
    "image": "TDLib Image Album Uploader",
    "mixed": "TDLib Mixed Album Uploader",
    "video": "TDLib Video Album Uploader",
}


def _normalize_kind(kind: str) -> str:
    value = str(kind).strip().lower()
    if value not in _MEDIA_PIPELINES:
        raise ValueError(tr('未知媒体类型：{0}').format(kind))
    return value


def _load_pipeline(kind: str) -> Any:
    return importlib.import_module(_MEDIA_PIPELINES[_normalize_kind(kind)])


def _state_directory(kind: str, runtime_paths: Any | None) -> Path | None:
    if runtime_paths is None:
        return None
    value = getattr(runtime_paths, _STATE_DIR_NAMES[_normalize_kind(kind)], None)
    return Path(value) if value is not None else None


def _new_state(legacy, target, state_dir, *, create=True):
    state_type = getattr(legacy, "UploadState", None)
    if not callable(state_type):
        raise TypeError(tr("legacy uploader 缺少 UploadState()"))
    return _call_supported(state_type, target=dict(target or {}), state_dir=state_dir, create=create)


class GuiCancelToken:
    """Expose the shared worker event through the V2 cancellation protocol."""

    def __init__(
        self,
        event: threading.Event | None = None,
        stop_after_current_event: threading.Event | None = None,
    ):
        self.event = event or threading.Event()
        self.stop_after_current_event = stop_after_current_event or threading.Event()

    def is_cancelled(self) -> bool:
        return self.event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise UploadCancelled(tr("任务已取消"))

    def stop_after_current(self) -> bool:
        """Return whether a cooperative Album-boundary stop was requested."""

        return self.stop_after_current_event.is_set()


class GuiEventSink:
    """Translate GUI-free V2 events into legacy GUI callback methods."""

    def __init__(
        self,
        ui: Any | None = None,
        *,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        kind: str = "",
    ):
        self.ui = ui
        self.progress_callback = progress_callback
        self.kind = str(kind).strip().lower()

    def _ui_message(self, level: str, message: str) -> None:
        if self.ui is None:
            return
        method_name = {
            "DEBUG": "log",
            "INFO": "info",
            "SUCCESS": "success",
            "WARNING": "warning",
            "ERROR": "error",
        }.get(str(level).upper(), "info")
        method = getattr(self.ui, method_name, None)
        if callable(method):
            method(message)

    def emit(self, event: Any) -> None:
        if isinstance(event, PreliminaryProgressEvent):
            callback = getattr(self.ui, "preliminary_progress", None)
            if callable(callback):
                callback(event)
            return
        if isinstance(event, AlbumAttemptEvent):
            callback = getattr(self.ui, "album_attempt", None)
            if callable(callback):
                callback(event)
            return
        if isinstance(event, AlbumSettledEvent):
            callback = getattr(self.ui, "album_settled", None)
            if callable(callback):
                callback(event)
            return
        if isinstance(event, LogEvent):
            self._ui_message(event.level, str(event.message))
            return
        if isinstance(event, AuthEvent):
            if event.message:
                self._ui_message("INFO", event.message)
            return
        if not isinstance(event, ProgressEvent):
            return

        payload = {
            "phase": event.phase,
            "completed": int(event.completed),
            "total": int(event.total),
            "path": event.path,
            "message": event.message,
        }
        if self.progress_callback is not None:
            self.progress_callback(payload)
        if self.ui is not None and event.phase in {"preflight", "scan"}:
            total = max(0, int(event.total))
            completed = max(0, int(event.completed))
            ratio = min(completed / total, 1.0) if total else 0.0
            progress = getattr(self.ui, "progress", None)
            if callable(progress):
                progress(
                    kind=self.kind.upper(),
                    ratio=ratio,
                    speed=0,
                    eta=None,
                    detail=event.message,
                    album_number=0,
                    album_total=0,
                    done_files=completed,
                    total_files=total,
                    done_bytes=0,
                    total_bytes=0,
                )


@dataclass(frozen=True, slots=True)
class V2ScanBundle:
    """The scan and Album plans used by the preview."""

    kind: str
    source_root: Path
    target: Mapping[str, Any]
    strategy: Any
    legacy: Any
    state: Any
    scan_result: ScanResult
    plans: tuple[AlbumPlan, ...]
    missing: tuple[Path, ...] = ()
    size_skips: tuple[Mapping, ...] = ()
    ignored_root_media: tuple[Path, ...] = ()


def _strategy(kind: str, legacy: Any, config: Any, source_root: Path) -> Any:
    strategy_type = _STRATEGIES[_normalize_kind(kind)]
    return strategy_type(
        legacy_module=legacy,
        config=config,
        source_root=source_root,
    )


def scan_v2(
    kind: str,
    *,
    source_root: Path,
    target: Mapping[str, Any],
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    config: Any | None = None,
    runtime_paths: Any | None = None,
) -> V2ScanBundle:
    """Run one V2 strategy scan and construct complete Album plans."""

    normalized = _normalize_kind(kind)
    if config is None:
        config = importlib.import_module("tdlib_media_uploader.config.loader")
    root = Path(source_root).absolute()
    config = snapshot_config(
        config, normalized, target, immutable=True, overrides={_ROOT_NAMES[normalized]: root}
    )
    with media_scope(config):
        return _scan_v2(normalized, root, target, config, runtime_paths, cancel_event, progress_callback)


def _scan_v2(normalized, root, target, config, runtime_paths, cancel_event, progress_callback):
    legacy = _load_pipeline(normalized)
    state_dir = _state_directory(normalized, runtime_paths)
    strategy = _strategy(normalized, legacy, config, root)
    token = GuiCancelToken(cancel_event)
    sink = GuiEventSink(progress_callback=progress_callback, kind=normalized)
    state = _new_state(legacy, target, state_dir, create=False)
    try:
        scan_result = strategy.scan(root, cancel_token=token, event_sink=sink)
    except Exception:
        if token.is_cancelled():
            scan_result = ScanResult(cancelled=True)
        else:
            raise

    cancelled = scan_result.cancelled or token.is_cancelled()
    plans = () if cancelled else tuple(strategy.build_plans(scan_result, target=dict(target), state=state))
    if token.is_cancelled():
        cancelled = True
        plans = ()
    if cancelled:
        scan_result = replace(scan_result, items=(), cancelled=True)
    return V2ScanBundle(
        normalized, root, dict(target), strategy, legacy, state, scan_result, plans,
        tuple(getattr(strategy, "last_missing", ())),
        tuple(pipeline_value(legacy, "LAST_SCAN_SIZE_SKIPS", ())),
        tuple(pipeline_value(legacy, "LAST_SCAN_IGNORED_ROOT_MEDIA", ())),
    )


class _ConfirmedStateAdapter:
    """Checkpoint adapter that cleans temporary media only after persistence."""

    def __init__(self, state: Any, cleanup: Callable[[Sequence[Any]], None] | None = None):
        self.state = state
        self.cleanup = cleanup
        self.path = getattr(state, "path", "")
        self.database = getattr(state, "database", None)

    def is_completed(self, item: Any) -> bool:
        return bool(self.state.is_completed(_legacy_item(item) if isinstance(item, MediaItem) else item))

    def mark_album_completed(self, items: Sequence[Any], message_ids=None) -> None:
        self.state.mark_album_completed(items, message_ids)
        self._cleanup(items)

    def persist_album(self, connection, items, message_ids=None):
        publish = self.state.persist_album(connection, items, message_ids)

        def after_commit():
            publish()
            self._cleanup(items)

        return after_commit

    def _cleanup(self, items):
        if self.cleanup is not None:
            try:
                self.cleanup(items)
            except Exception:
                # The durable source checkpoint is already safe.  A stale
                # temporary artifact can be pruned on the next run and must
                # not leave a confirmed Telegram Album unreconciled.
                pass


class GuiUploadProgress:
    """TDLib file-update progress renderer for V2 Album sends."""

    def __init__(self, kind: str, all_items: Sequence[Any] = (), completed_paths=(), ui: Any = None):
        self.kind = _normalize_kind(kind)
        self.ui = ui
        self.total_bytes = 0
        self.sizes: dict[str, int] = {}
        self.paths: dict[str, Path] = {}
        for item in all_items or ():
            self._register_item(item)
        self.total_files = len(self.sizes)
        self.total_bytes = sum(self.sizes.values())
        completed = {stable_path(value) for value in (completed_paths or ())}
        self.completed_keys = {key for key in self.sizes if key in completed}
        self.completed_files = len(self.completed_keys)
        self.completed_bytes = sum(self.sizes[key] for key in self.completed_keys)
        self.current_keys: dict[str, str] = {}
        self.current_uploaded: dict[str, int] = {}
        self.file_id_to_key: dict[int, str] = {}
        self.album_sequence: dict[str, int] = {}
        self.album_number = 0
        self.album_total = 0
        self.album_label = ""
        self.album_key = ""
        self.samples = deque()
        self.transfer_bytes = 0
        self.transfer_sizes = {}
        self.observed_bytes = 0
        self.transferred = {}
        self.last_draw = 0.0
        self.lock = threading.RLock()

    @staticmethod
    def _path(value: Any) -> Path | None:
        if isinstance(value, MediaItem):
            return Path(value.path)
        if isinstance(value, Mapping):
            value = value.get("path")
        if value is None:
            return None
        return Path(value)

    @staticmethod
    def _size(value: Any, path: Path) -> int:
        if isinstance(value, MediaItem):
            return int(value.snapshot.size)
        if isinstance(value, Mapping):
            raw = value.get("scan_size", value.get("size"))
            if raw is not None:
                try:
                    return max(0, int(raw))
                except (TypeError, ValueError):
                    pass
        try:
            return max(0, int(path.stat().st_size))
        except OSError:
            return 0

    def _register_item(self, value: Any) -> str | None:
        path = self._path(value)
        if path is None:
            return None
        key = stable_path(path)
        if key not in self.sizes:
            self.sizes[key] = self._size(value, path)
            self.paths[key] = path
            self.total_files = len(self.sizes)
            self.total_bytes += self.sizes[key]
        return key

    def begin_album(self, items: Sequence[Any], plan: AlbumPlan, total_albums: int) -> None:
        with self.lock:
            keys = [self._register_item(item) for item in items]
            self.current_keys = {
                stable_path(path): stable_path(path)
                for path in (self._path(item) for item in items)
                if path is not None
            }
            self.current_uploaded = {
                key: 0 for key in keys if key is not None
            }
            self.file_id_to_key = {}
            self.album_number = self.album_sequence.setdefault(plan.key, len(self.album_sequence) + 1)
            self.album_total = int(total_albums)
            self.album_label = str(plan.group_label or "")
            self.album_key = str(plan.key)
            self.transferred.clear()
            self.last_draw = 0.0
        album = getattr(self.ui, "album", None)
        if callable(album):
            rows = []
            for item in items:
                path = self._path(item)
                if path is None:
                    continue
                media = item.media_kind if isinstance(item, MediaItem) else (
                    item.get("media_kind", self.kind) if isinstance(item, Mapping) else self.kind
                )
                size_text = _format_bytes(self.sizes.get(stable_path(path), 0))
                rows.append(f"{media} · {size_text} · {path.name}")
            album(
                kind=self.kind.upper(),
                title=tr('{0} · 组内 Album {1} · {2}/{3}').format(self.album_label, plan.number, self.album_number, self.album_total),
                subtitle=tr('{0} 个媒体 · Caption={1}').format(len(items), plan.caption or tr('无')),
                rows=rows,
                album_key=self.album_key,
            )
        self.draw(force=True)

    @staticmethod
    def _media_file(message: Any) -> Mapping[str, Any] | None:
        if not isinstance(message, Mapping):
            return None
        content = message.get("content") or {}
        content_type = content.get("@type")
        if content_type == "messageVideo":
            return content.get("video", {}).get("video")
        if content_type == "messagePhoto":
            sizes = content.get("photo", {}).get("sizes", [])
            if sizes:
                return max(
                    sizes,
                    key=lambda value: int(value.get("width", 0)) * int(value.get("height", 0)),
                ).get("photo")
        return None

    def register_messages(self, messages, items):
        with self.lock:
            for message, item in zip(messages or (), items or ()):
                path = self._path(item)
                file_obj = self._media_file(message)
                if path is None or file_obj is None:
                    continue
                key = self._register_item(item)
                if key is None:
                    continue
                file_id = file_obj.get("id")
                if file_id is not None:
                    try:
                        self.file_id_to_key[int(file_id)] = key
                    except (TypeError, ValueError):
                        pass
                self._apply_file(file_obj)

    def _apply_file(self, file_obj: Mapping[str, Any]) -> None:
        local_path = (file_obj.get("local") or {}).get("path", "")
        key = stable_path(local_path) if local_path else None
        if key not in self.current_keys:
            try:
                key = self.file_id_to_key.get(int(file_obj.get("id")))
            except (TypeError, ValueError):
                key = None
        if key is None:
            return
        remote = file_obj.get("remote") or {}
        if remote.get("is_uploading_completed"):
            uploaded = self.sizes.get(key, 0)
        else:
            try:
                uploaded = int(remote.get("uploaded_size", 0) or 0)
            except (TypeError, ValueError):
                uploaded = 0
        actual = file_obj.get("size") or file_obj.get("expected_size") or self.sizes.get(key, 0)
        if remote.get("is_uploading_completed"):
            uploaded = actual
        if actual:
            self.observed_bytes += actual - self.transfer_sizes.get(key, self.sizes[key])
            self.transfer_sizes[key] = actual
        previous = self.transferred.get(key, 0)
        self.transfer_bytes += max(0, uploaded - previous)
        self.transferred[key] = max(previous, uploaded)
        if actual:
            uploaded = round(uploaded * self.sizes.get(key, actual) / actual)
        self.current_uploaded[key] = max(
            self.current_uploaded.get(key, 0),
            min(uploaded, self.sizes.get(key, uploaded)),
        )

    def handle_update(self, update: Mapping[str, Any]) -> None:
        if not isinstance(update, Mapping) or update.get("@type") != "updateFile":
            return
        file_obj = update.get("file")
        if not isinstance(file_obj, Mapping):
            return
        with self.lock:
            self._apply_file(file_obj)
        self.draw()

    def _speed(self, uploaded: int) -> float:
        now = time.monotonic()
        self.samples.append((now, uploaded))
        while len(self.samples) > 2 and now - self.samples[0][0] > 3:
            self.samples.popleft()
        if len(self.samples) < 2:
            return 0.0
        old_time, old_bytes = self.samples[0]
        duration = now - old_time
        return max(0.0, (uploaded - old_bytes) / duration) if duration > 0 else 0.0

    def draw(self, force: bool = False) -> None:
        if self.ui is None:
            return
        with self.lock:
            now = time.monotonic()
            if not force and now - self.last_draw < 0.15:
                return
            self.last_draw = now
            current = sum(self.current_uploaded.values())
            current_total = sum(self.sizes[key] for key in self.current_uploaded)
            album_ratio = current / current_total if current_total else float(bool(self.album_key))
            done_bytes = self.completed_bytes + current
            ratio = min(done_bytes / self.total_bytes, 1.0) if self.total_bytes else 0.0
            speed = self._speed(self.transfer_bytes)
            remaining = self.total_bytes - done_bytes
            for key, uploaded in self.current_uploaded.items():
                if key in self.transfer_sizes:
                    remaining += (self.transfer_sizes[key] - self.transferred.get(key,0)) - (self.sizes[key] - uploaded)
            eta = max(0, remaining) / speed if speed > 0 else None
            done_files = self.completed_files
            total_files = self.total_files
            payload = {
                "kind": self.kind.upper(),
                "ratio": ratio,
                "speed": speed,
                "transfer_bytes": self.transfer_bytes,
                "estimated_transfer_total": self.total_bytes + self.observed_bytes,
                "eta": eta,
                "detail": self.album_label,
                "album_number": self.album_number,
                "album_total": self.album_total,
                "album_key": self.album_key,
                "album_ratio": album_ratio,
                "done_files": done_files,
                "total_files": total_files,
                "done_bytes": done_bytes,
                "total_bytes": self.total_bytes,
            }
        progress = getattr(self.ui, "progress", None)
        if callable(progress):
            progress(**payload)

    def finish_album(self, items: Sequence[Any]) -> None:
        with self.lock:
            keys = [self._register_item(item) for item in items]
            for key in keys:
                if key is None or key in self.completed_keys:
                    continue
                self.completed_keys.add(key)
                self.completed_files += 1
                self.completed_bytes += self.sizes.get(key, 0)
            self.current_keys = {}
            self.current_uploaded = {}
            self.file_id_to_key = {}
        self.draw(force=True)
        finish = getattr(self.ui, "finish", None)
        if callable(finish):
            finish()


class TDLibSender:
    """V2 sender adapter that delegates one already-built Album to TDLib."""

    def __init__(
        self,
        client: Any,
        progress: GuiUploadProgress,
        ui: Any,
        *,
        total_albums: int = 0,
        before_send=None,
    ):
        self.client = client
        self.progress = progress
        self.ui = ui
        self.total_albums = int(total_albums)
        self.before_send = before_send
        self._preliminary = None
        config = getattr(client, "config", None)
        if getattr(config, "TDLIB_ENABLE_PRELIMINARY_UPLOAD", False) is True:
            from ..telegram.preliminary import PreliminaryUploader

            self._preliminary = PreliminaryUploader(
                client, config.TDLIB_MAX_CONCURRENT_FILE_UPLOADS, config.TDLIB_PRELIMINARY_WAIT_SECONDS,
            )

    def wait_until_ready(self, context):
        return self.before_send is None or self.before_send(context.cancel_token)

    def prepare_remote(self, contents, *, context):
        if self._preliminary is None:
            return None
        if not self.wait_until_ready(context):
            from ..core.concurrency import CancellationRequested

            raise CancellationRequested(tr("预上传已取消"))
        return self._preliminary.prepare(contents, context=context)

    def close_preliminary(self):
        if self._preliminary is not None:
            self._preliminary.close()

    def send_contents(
        self,
        contents,
        *,
        target=None,
        plan: AlbumPlan | None = None,
        context=None,
        caption_limit=None,
        timeout=None,
        prepared_media=None,
    ) -> SendResult:
        del caption_limit, timeout
        try:
            if plan is None:
                raise TypeError(tr("TDLibSender 需要 AlbumPlan"))
            items = tuple(plan.pending_items)
            total = context.metadata.get("pending_plan_total", self.total_albums) if context else self.total_albums
            self.progress.begin_album(items, plan, total)
            legacy_items = tuple(_legacy_item(item) for item in items)
        except Exception as error:
            error.submitted = False
            raise
        def on_submitted(message_ids):
            if context is not None and context.journal is not None:
                context.journal.submitted(plan.kind, plan.key, message_ids, target=dict(target or {}))
        def on_delivery(value):
            if context is not None and context.journal is not None:
                context.journal.update(
                    plan.kind, plan.key, BatchStatus.UNKNOWN.value,
                    message_ids=value.get("message_ids"),
                    succeeded_ids=value.get("succeeded", []),
                    failed_ids=value.get("failed", []),
                    pending_ids=value.get("pending", []),
                    item_results=value.get("item_results"), target=dict(target or {}),
                )
        policy = context.metadata.get("album_retry") if context is not None else None
        scheduled = context is not None and context.metadata.get("queue_send_policy") is not None
        request_options = {"retry_rate_limit": False} if scheduled or (policy and policy.enabled) else {}
        try:
            value = _call_supported(
                self.client.send_contents,
                (tuple(contents),),
                progress=self.progress,
                items=legacy_items,
                target=dict(target or {}),
                on_submitted=on_submitted,
                on_delivery=on_delivery,
                prepared_media=prepared_media,
                **request_options,
            )
            if isinstance(value, SendResult):
                result = value
            elif isinstance(value, Mapping):
                status = value.get("status", BatchStatus.CONFIRMED)
                try:
                    status = BatchStatus(str(status).upper())
                except ValueError:
                    status = BatchStatus.UNKNOWN
                result = SendResult(
                    status,
                    tuple(int(value) for value in value.get("succeeded", value.get("succeeded_ids", ())) or ()),
                    tuple(int(value) for value in value.get("failed", value.get("failed_ids", ())) or ()),
                    tuple(int(value) for value in value.get("pending", value.get("pending_ids", ())) or ()),
                    str(value.get("error")) if value.get("error") else None,
                    tuple(value.get("item_results") or ()),
                )
            else:
                result = SendResult(
                    BatchStatus.CONFIRMED,
                    succeeded_ids=tuple(int(value) for value in (value or ())),
                )
            return result
        except BaseException:
            finish = getattr(self.ui, "finish", None)
            if callable(finish):
                try:
                    finish()
                except Exception:
                    pass
            raise


    def confirmed(self, items):
        self.progress.finish_album(items)


def _premium_checker(strategy: Any, client: Any):
    """Add the account's Premium rule to the batched source preflight."""

    def premium_result(item, context):
        metadata = item.metadata if isinstance(item.metadata, Mapping) else {}
        if item.media_kind == "video" and metadata.get("requires_premium"):
            from ..media import video_pipeline
            token = getattr(context, "cancel_token", None)
            event = getattr(token, "event", None)
            if (getattr(client, "is_premium", None) is not True
                    and not video_pipeline.can_remux_video(item.path, cancel_event=event)):
                return {
                    "status": "SIZE_LIMIT",
                    "reason": tr("视频超过约 2 GB，需要 Telegram Premium 才能上传"),
                }

    def check(item: MediaItem, *, context=None):
        if result := premium_result(item, context):
            return result
        checker = getattr(strategy, "preflight_item", None)
        if callable(checker):
            return checker(item, context=context)
        return {"status": "READY"}

    def check_many(items, *, context=None):
        decisions = strategy.preflight_items(items, context=context)
        return tuple(
            (premium_result(item, context) or result) if result.get("status") == "READY" else result
            for item, result in zip(items, decisions, strict=True)
        )

    if callable(getattr(strategy, "preflight_items", None)):
        check.check_many = check_many
        check.validated_file_readiness = True
    return check


def _cleanup_for(legacy: Any) -> Callable[[Sequence[Any]], None] | None:
    cleanup = getattr(legacy, "cleanup_confirmed_staging", None)
    if not callable(cleanup):
        return None
    return lambda items: cleanup(
        [
            item.path
            if isinstance(item, MediaItem)
            else item.get("path")
            if isinstance(item, Mapping)
            else item
            for item in items
        ]
    )


def run_v2_upload(kind: str, **kwargs) -> UploadRunResult:
    """Freeze settings for the full upload, including nested media helpers."""
    config = kwargs.get("config")
    if config is None:
        config = importlib.import_module("tdlib_media_uploader.config.loader")
    frozen = snapshot_config(config, kind, kwargs.get("target"), immutable=True,
        overrides={_ROOT_NAMES[name]: Path(kwargs["source_root"]) for name in _ROOT_NAMES})
    with media_scope(frozen):
        result = _run_v2_upload(kind, **{**kwargs, "config": frozen})
    if result.status in {"COMPLETED", "PARTIAL", "FAILED"} and not result.cancelled:
        try:
            from ..core.upload_journal import InflightJournal

            journal_root = getattr(kwargs.get("runtime_paths"), "UPLOAD_INFLIGHT_DIR", None)
            if not InflightJournal(journal_root).list_unresolved():
                from ..media.common import prune_staging_cache
                prune_media_artifacts(frozen)
                if result.status == "COMPLETED" and getattr(frozen, "STAGING_DIR", None):
                    prune_staging_cache(frozen)
        except (OSError, RuntimeError):
            pass
    return result


def _confirmed_preview(preview, strategy, root, target, state):
    """Use only the captured scan; caption edits are keyed by the same Album."""
    if preview is None:
        return None, None
    scan = preview.get("scan_result")
    if scan is None:
        items = []
        for raw in preview.get("items", ()):
            if isinstance(raw, MediaItem):
                items.append(raw)
                continue
            if not isinstance(raw, Mapping) or raw.get("scan_size") is None or raw.get("scan_mtime_ns") is None:
                raise ValueError(tr("预览缺少文件快照，请重新扫描"))
            path = Path(raw["path"])
            items.append(MediaItem(path, root, raw.get("media_kind", strategy.kind),
                                   FileSnapshot(str(path), int(raw["scan_size"]), int(raw["scan_mtime_ns"]))))
        scan = ScanResult(tuple(items))
    if not isinstance(scan, ScanResult) or scan.cancelled:
        raise ValueError(tr("预览不可用，请重新扫描"))
    if stable_path(preview.get("source_dir", root)) != stable_path(root):
        raise ValueError(tr("来源目录已改变，请重新扫描"))
    from ..core.identity import canonical_target
    if preview.get("target") and canonical_target(dict(preview["target"])) != canonical_target(dict(target)):
        raise ValueError(tr("上传目标已改变，请重新扫描"))
    plans = preview.get("plans")
    if plans is None:
        plans = strategy.build_plans(scan, target=target, state=state)
    captions = {plan["key"]: plan.get("caption", {}).get("text", "")
                for group in preview.get("groups", ())
                for plan in group.get("album_plans", ())}
    captions.update(preview.get("caption_overrides", {}))
    return scan, tuple(replace(plan, caption=captions.get(plan.key, plan.caption)) for plan in plans)


def _verify_queued_sources(preview_result, captured_plans, captured_scan, token, state_adapter):
    """Stop before login if a queued snapshot or its checkpoint is no longer valid."""
    if (preview_result or {}).get("queued"):
        from ..core.source_snapshot import SourceChanged

        try:
            def pending_snapshots():
                for plan in captured_plans:
                    for item in plan.pending_items:
                        if token.is_cancelled() or token.stop_after_current():
                            return
                        if not state_adapter.is_completed(item):
                            yield item.path, item.snapshot.size, item.snapshot.mtime_ns

            validate_snapshots(pending_snapshots())
            if token.is_cancelled() or token.stop_after_current():
                return UploadRunResult("CANCELLED", cancelled=True)
            known = (preview_result or {}).get("known_confirmed")
            if known is None:
                known = {stable_path(item.path) for plan in captured_plans
                         for item in plan.items if item not in plan.pending_items}
            completed_paths = tuple(stable_path(item.path) for item in captured_scan.items
                                    if state_adapter.is_completed(item))
            if not set(known).issubset(completed_paths):
                raise SourceChanged(tr("已确认文件缺少上传断点，请先核对发送记录"))
        except SourceChanged as error:
            return UploadRunResult("FAILED", error=str(error))
    else:
        completed_paths = tuple((preview_result or {}).get("completed_paths", ()) or ())
    return completed_paths


def _run_v2_upload(
    kind: str,
    *,
    ui: Any,
    source_root: Path,
    target: Mapping[str, Any],
    cancel_event: threading.Event | None = None,
    stop_after_current: threading.Event | None = None,
    preview_result: Mapping[str, Any] | None = None,
    config: Any | None = None,
    runtime_paths: Any | None = None,
    client_factory: Callable[..., Any] | None = None,
    session_manager=None,
    engine_factory: Callable[..., Any] | None = None,
    on_ready: Callable[[], UploadRunResult | None] | None = None,
    queue_task_id: str | None = None,
) -> UploadRunResult:
    """Run one GUI upload through ``UploadEngine`` and a legacy TDLib client."""

    normalized = _normalize_kind(kind)
    from ..core.identity import validate_send_target
    target = validate_send_target(dict(target))
    if config is None:
        config = importlib.import_module("tdlib_media_uploader.config.loader")
    legacy = _load_pipeline(normalized)
    state_dir = _state_directory(normalized, runtime_paths)
    root = Path(source_root)
    strategy = _strategy(normalized, legacy, config, root)
    token = GuiCancelToken(cancel_event, stop_after_current)
    sink = GuiEventSink(ui, kind=normalized)

    state = _new_state(legacy, target, state_dir, create=False)
    state_adapter = _ConfirmedStateAdapter(state, _cleanup_for(legacy))
    captured_scan, captured_plans = _confirmed_preview(preview_result, strategy, root, target, state_adapter)
    settings = {}
    if queue_task_id:
        from ..core.archive import options
        from ..upload.availability import wait_for_volume
        settings = options()
        try:
            if settings.get("offline_retries") and not wait_for_volume(
                    root, settings["offline_retries"], lambda: token.is_cancelled() or token.stop_after_current(), ui.warning):
                return UploadRunResult("CANCELLED", cancelled=True)
        except FileNotFoundError as exc:
            return UploadRunResult("FAILED", error=str(exc))
    completed_paths = _verify_queued_sources(preview_result, captured_plans, captured_scan, token, state_adapter)
    if isinstance(completed_paths, UploadRunResult):
        return completed_paths
    raw_items = tuple((preview_result or {}).get("items", ()) or ())
    progress = GuiUploadProgress(normalized, raw_items, completed_paths, ui)

    if client_factory is None:
        from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

        client_factory = TDJsonClient
    session = ExitStack()
    client = None
    callback_added = False
    try:
        if session_manager is not None:
            client = session.enter_context(session_manager.acquire(
                ui, _DEVICE_MODELS[normalized], config=config, factory=client_factory,
            ))
            if not session_manager.wait_until_ready(token):
                return UploadRunResult("CANCELLED", error=tr("等待连接期间已停止"), cancelled=True)
        else:
            client = _call_supported(client_factory, (ui, _DEVICE_MODELS[normalized]), config=config)
            for method_name in ("login", "refresh_account_limits", "set_fast_options"):
                method = getattr(client, method_name, None)
                if callable(method):
                    method()
        if queue_task_id and session_manager is not None and hasattr(client, "request"):
            account = client.request({"@type": "getMe"})["id"]
            if not account or (preview_result.get("account_id") or account) != account:
                return UploadRunResult("FAILED", error=tr("登录账号与任务绑定账号不同，请切换账号后恢复"))
            preview_result["verified_account"] = account
        validate_target = getattr(client, "validate_target", None)
        if callable(validate_target):
            kinds = (pending_media_kinds(captured_plans, completed_paths) if captured_plans is not None
                     else ({normalized} if normalized != "mixed" else set()))
            if kinds or captured_plans is None:
                try:
                    _call_supported(
                        validate_target, target=target, media_kinds=kinds,
                        cancelled=lambda: token.is_cancelled() or token.stop_after_current(),
                    )
                except TargetRejected as error:
                    return UploadRunResult("FAILED", error=str(error))

        account_limit = getattr(client, "caption_length_limit", None)
        if type(account_limit) is not int or account_limit <= 0:
            account_limit = None
        if (preview_result or {}).get("queued") and account_limit is not None:
            already_completed = set(completed_paths)
            for plan in captured_plans:
                if len(plan.caption) > account_limit and any(
                    stable_path(item.path) not in already_completed for item in plan.pending_items
                ):
                    return UploadRunResult(
                        "FAILED",
                        error=(tr('第 {0} 组的入队标题有 {1} 字符，当前 Telegram 账号上限为 {2} 字符。请重新扫描、核对标题预览后入队。').format(plan.number, len(plan.caption), account_limit)),
                    )

        add_callback = getattr(client, "add_update_callback", None)
        if callable(add_callback):
            add_callback(progress.handle_update)
            callback_added = True

        from ..core.upload_journal import InflightJournal  # noqa: PLC0415

        journal_root = getattr(runtime_paths, "UPLOAD_INFLIGHT_DIR", None) if runtime_paths is not None else None
        journal = InflightJournal(Path(journal_root) if journal_root is not None else None)
        if queue_task_id and session_manager is not None and (preview_result or {}).get("verified_account"):
            journal.delivery_context = dict(account_id=preview_result["verified_account"],
                                            task_id=queue_task_id, session_id=getattr(client, "receipt_session", None))
        caption_limit = account_limit or DEFAULT_CAPTION_LIMIT
        sender = TDLibSender(
            client,
            progress,
            ui,
            before_send=session_manager.wait_until_ready if session_manager is not None else None,
            total_albums=int((preview_result or {}).get("album_count", 0) or 0),
        )
        session.callback(sender.close_preliminary)
        stager = LocalStager(config)
        budget = None
        if queue_task_id and getattr(runtime_paths, "CACHE_DIR", None):
            from ..upload.disk_budget import DiskBudget
            budget = DiskBudget(stager, runtime_paths.CACHE_DIR, settings, ui.warning)
        context = UploadContext(
            queue_task_id=queue_task_id,
            scan_result=captured_scan,
            plans=captured_plans,
            source_root=root,
            target=dict(target or {}),
            cancel_token=token,
            event_sink=sink,
            kind=normalized,
            state=state_adapter,
            journal=journal,
            sender=sender,
            stager=stager,
            preflight=_premium_checker(strategy, client),
            metadata={
                "disk_budget": budget,
                "offline_retries": settings.get("offline_retries",0),
                "is_premium": getattr(client, "is_premium", None),
                "album_retry": AlbumRetryPolicy.from_config(config),
                "queue_send_policy": QueueSendPolicy.from_config(config),
                "frozen_caption": bool((preview_result or {}).get("queued")),
                "caption_limit": int(caption_limit),
                "caption_length_limit": int(caption_limit),
                "prefetch_next": bool(getattr(config, "PREFETCH_NEXT_ALBUM", getattr(config, "VIDEO_PREFETCH_NEXT_ALBUM", True))),
                "prefetch_slots": int(getattr(config, "PREFETCH_SLOTS", 3)),
                "prefetch_max_bytes": int(getattr(config, "PREFETCH_MAX_BYTES", 8 * 1024 ** 3)),
                "io_workers_local": int(getattr(config, "IO_WORKERS_LOCAL", 4)),
                "io_workers_network": int(getattr(config, "IO_WORKERS_NETWORK", 2)),
            },
        )
        if engine_factory is None:
            engine_factory = UploadEngine
        engine = _call_supported(
            engine_factory,
            (),
            sender=sender,
            state=state_adapter,
            journal=journal,
            preflight=context.preflight,
            stager=context.stager,
            prefetch_next=context.metadata.get("prefetch_next"),
        )
        if on_ready is not None:
            halted = on_ready()
            if halted is not None:
                return halted
        result = engine.run(
            strategy,
            source_root=root,
            target=dict(target or {}),
            cancel_token=token,
            event_sink=sink,
            context=context,
        )
        if (preview_result or {}).get("queued"):
            completed_at_start = set(completed_paths)
            completed_at_start.update(stable_path(item.path) for item in result.confirmed_before_run)
            result = replace(result, confirmed_before_run=tuple(
                item for item in captured_scan.items if stable_path(item.path) in completed_at_start
            ))
        return result
    finally:
        def cleanup_call(label, callback):
            try:
                callback()
            except Exception as error:
                from ..core.logging import write_exception
                message = tr('{0}未完成：{1}').format(label, error)
                try:
                    write_exception(message, error, source="upload/cleanup")
                    warning = getattr(ui, "warning", None)
                    if callable(warning):
                        warning(message)
                except Exception:
                    pass

        if callback_added:
            remove_callback = getattr(client, "remove_update_callback", None)
            if callable(remove_callback):
                cleanup_call(tr("移除上传进度监听"), lambda: remove_callback(progress.handle_update))
        if session_manager is not None:
            cleanup_call(tr("释放 Telegram 会话"), session.close)
        elif client is not None:
            cleanup_call(tr("清理预上传"), session.close)
            unregister = getattr(ui, "unregister_client", None)
            if callable(unregister):
                unregister(client)
            close = getattr(client, "close", None)
            if callable(close):
                cleanup_call(tr("关闭 Telegram 数据库"), close)


__all__ = [
    "GuiCancelToken",
    "GuiEventSink",
    "GuiUploadProgress",
    "TDLibSender",
    "V2ScanBundle",
    "run_v2_upload",
    "scan_v2",
]
