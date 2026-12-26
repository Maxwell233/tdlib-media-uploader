"""Local checkpoint recovery independent of TDLib transport."""

from ..i18n import tr

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import importlib
from pathlib import Path

from ..core.upload_journal import (
    CORRUPT,
    CONFIRMED,
    InflightJournal,
    _record_target,
    normalize_target,
)
from ..core.models import FileSnapshot


class SourceRootRequired(ValueError):
    """An old journal needs an explicitly selected original source root."""


@dataclass(frozen=True, slots=True)
class ReconciledAlbum:
    """Structured outcome and verified identity for one reconciled Album."""

    source_root: Path | None
    target: Mapping
    snapshots: tuple[FileSnapshot, ...] = ()
    kind: str = ""
    album_key: str = ""
    sent: bool = True
    confirmed_snapshots: tuple[FileSnapshot, ...] = ()
    reupload_snapshots: tuple[FileSnapshot, ...] = ()
    syncable: bool = True
    reason: str = ""


def _item_delivery(record: dict) -> list[dict]:
    """Keep source positions authoritative; legacy grouped IDs cannot identify files."""
    items = record.get("items", [])
    rows = [{"index": index, "status": "pending", "message_id": None,
             "old_message_id": None} for index in range(len(items))]
    observed = record.get("item_results") or ()
    if not observed:
        return rows
    if len(observed) != len(items):
        raise ValueError(tr("上传日志的文件与消息数量不一致，已保留保护记录"))
    seen = set()
    confirmed_ids = set()
    old_ids = set()
    for raw in observed:
        if not isinstance(raw, dict):
            raise ValueError(tr("上传日志中的逐项结果无效"))
        index = raw.get("index")
        if type(index) is not int or not 0 <= index < len(rows) or index in seen:
            raise ValueError(tr("上传日志中的文件顺序无效，已保留保护记录"))
        status = raw.get("status")
        if status not in {"succeeded", "failed", "pending"}:
            raise ValueError(tr("上传日志中的文件状态无效"))
        for field, values in (("old_message_id", old_ids), ("message_id", confirmed_ids)):
            value = raw.get(field)
            if value is not None:
                if type(value) is not int or value == 0 or value in values:
                    raise ValueError(tr("上传日志包含无效或重复的消息 ID，已保留保护记录"))
                values.add(value)
        if status == "succeeded" and raw.get("message_id") is None:
            raise ValueError(tr("成功消息缺少最终 ID，已保留保护记录"))
        rows[index] = dict(raw)
        seen.add(index)
    return rows


class ReconciliationService:
    def __init__(self, journal=None):
        self.inflight_journal = journal if journal is not None else InflightJournal()

    @staticmethod
    def _target_identity():
        from ..config import loader as cfg
        return normalize_target({key: getattr(cfg, key.upper(), 0)
            for key in ("target_mode", "chat_id", "forum_topic_id", "channel_chat_id")})

    @staticmethod
    def _journal_items(record: dict) -> list[dict]:
        """Convert both v1 path-only and v2 snapshot records to state items."""

        values = []
        for raw in record.get("items", []) if isinstance(record, dict) else []:
            if isinstance(raw, dict):
                item = dict(raw)
            else:
                item = {"path": raw}
            if not item.get("path"):
                continue
            item["path"] = Path(item["path"])
            # UploadState implementations accept the scanner spelling while
            # journal records use concise snapshot keys.
            if item.get("size") is not None and item.get("mtime_ns") is not None:
                item["scan_size"], item["scan_mtime_ns"] = item["size"], item["mtime_ns"]
            capture_time = item.get("capture_time")
            if isinstance(capture_time, str) and capture_time:
                try:
                    item["capture_time"] = datetime.fromisoformat(capture_time)
                except ValueError:
                    item["capture_time"] = None
            values.append(item)
        return values

    @classmethod
    def _snapshot_items(cls, record: dict) -> list[dict]:
        items = cls._journal_items(record)
        if len(items) != len(record.get("items", [])):
            raise RuntimeError(tr("上传日志包含缺失路径的文件，已保留保护记录"))
        if not items:
            raise RuntimeError(tr("上传日志缺少源文件快照，已保留保护记录"))
        missing = [
            str(item.get("path"))
            for item in items
            if item.get("scan_size") is None or item.get("scan_mtime_ns") is None
        ]
        if missing:
            raise RuntimeError(
                tr("上传日志缺少完整文件快照，已保留保护记录：") + "、".join(missing)
            )
        return items

    @staticmethod
    def _resolve_record_source_root(
        record: dict,
        *,
        source_root=None,
        require_explicit: bool = True,
    ) -> Path | None:
        roots = {
            str(item.get("source_root"))
            for item in record.get("items", ())
            if isinstance(item, dict) and item.get("source_root")
        }
        if record.get("source_root"):
            roots.add(str(record["source_root"]))
        if len(roots) > 1:
            raise ValueError(tr("上传记录包含多个来源目录，已保留保护记录"))
        root = next(iter(roots), None) or source_root
        if root is None:
            if require_explicit:
                raise SourceRootRequired(tr("旧记录缺少来源目录，请选择当时扫描的根目录；不会使用当前配置猜测"))
            return None
        from ..core.filesystem import stable_path

        normalized_root = Path(stable_path(root))
        if any(
            not Path(stable_path(item["path"])).is_relative_to(normalized_root)
            for item in record.get("items", ())
            if isinstance(item, dict) and item.get("path")
        ):
            raise ValueError(tr("来源目录不包含上传记录中的文件，已保留保护记录"))
        return normalized_root

    def _state_for_journal(self, kind: str, record: dict, *, fallback_target=None, source_root=None):
        """Create the matching uploader state without touching source files.

        A target recorded with the send attempt is authoritative.  Legacy
        target-less records use an explicitly supplied fallback, then the
        media-kind-specific configured target, and only lastly the historical
        mutable global target values.
        """

        from ..config import loader as cfg
        target = _record_target(record)
        if not target and fallback_target is not None:
            target = normalize_target(fallback_target)
        if not target:
            target_for = getattr(cfg, "target_for", None)
            if callable(target_for):
                try:
                    target = normalize_target(target_for(kind))
                except Exception:
                    target = {}
        if not target:
            target = self._target_identity()
        if kind == "video":
            module = importlib.import_module("tdlib_media_uploader.media.video_pipeline")
        elif kind == "image":
            module = importlib.import_module("tdlib_media_uploader.media.image_pipeline")
        elif kind == "mixed":
            module = importlib.import_module("tdlib_media_uploader.media.mixed_pipeline")
        else:
            raise ValueError(tr('无法为未知媒体类型恢复上传断点：{0}').format(kind))
        root = self._resolve_record_source_root(record, source_root=source_root, require_explicit=True)
        from ..core.upload_state import UploadState
        return UploadState(kind=kind, source_root=Path(root), target=target,
                           state_dir=module.STATE_DIR, reset=False,
                           database=getattr(self.inflight_journal, "database", None))

    @staticmethod
    def _to_snapshots(items) -> tuple[FileSnapshot, ...]:
        from ..core.filesystem import stable_path

        return tuple(
            FileSnapshot(stable_path(item["path"]), int(item["scan_size"]), int(item["scan_mtime_ns"]))
            for item in items
        )

    def _build_reconciled_album(
        self,
        *,
        kind: str,
        album_key: str,
        sent: bool,
        record: dict,
        confirmed_items=(),
        reupload_items=(),
        verified_source_root: Path | None = None,
        fallback_reason: str = "",
    ) -> ReconciledAlbum:
        recorded_target = _record_target(record)
        target = dict(recorded_target) if recorded_target else {}
        confirmed_snaps = self._to_snapshots(confirmed_items)
        reupload_snaps = self._to_snapshots(reupload_items)
        has_all_snaps = bool(confirmed_snaps or reupload_snaps)
        syncable = bool(
            kind in {"video", "image", "mixed"}
            and album_key
            and recorded_target
            and verified_source_root is not None
            and has_all_snaps
            and not fallback_reason
        )
        reason = fallback_reason
        if not syncable and not reason:
            reason = tr("旧记录缺少目标、来源目录或完整文件快照，已保留对账结果，请重新扫描目录。")
        return ReconciledAlbum(
            source_root=verified_source_root,
            target=target,
            snapshots=confirmed_snaps if not sent else (*confirmed_snaps, *reupload_snaps),
            kind=str(kind or "").strip().lower(),
            album_key=str(album_key or ""),
            sent=bool(sent),
            confirmed_snapshots=confirmed_snaps,
            reupload_snapshots=reupload_snaps,
            syncable=syncable,
            reason=reason,
        )

    def reconcile_inflight(
        self,
        album_key: str,
        *,
        sent: bool,
        kind: str | None = None,
        message_ids=None,
        target=None,
        source_root=None,
    ) -> ReconciledAlbum:
        """Apply an Album-level decision without querying Telegram history."""

        requested_target = normalize_target(target)
        lookup_target = requested_target or self._target_identity()
        selected_kind = kind or self._journal_kind_for(album_key, target=lookup_target)
        _path, record = self.inflight_journal.get_entry(selected_kind, album_key, lookup_target)
        if record is None:
            raise RuntimeError(tr('未找到未确认上传记录：{0} / {1}').format(selected_kind, album_key))
        if record.get("status") == CORRUPT:
            raise RuntimeError(tr("损坏的上传记录，已保留保护"))
        if record.get("status") == CONFIRMED and not sent:
            raise ValueError(tr("Telegram 已确认，不能标记为未发送"))
        confirmed = record.get("status") == CONFIRMED
        rows = _item_delivery(record) if not confirmed and record.get("item_results") else ()
        if not sent:
            successful = [row for row in rows if row["status"] == "succeeded"]
            if not set(record.get("succeeded_ids") or ()).issubset(
                row["message_id"] for row in successful
            ):
                raise ValueError(tr("上传记录中的成功消息无法对应到源文件，已保留保护记录"))
            confirmed_items: list[dict] = []
            reupload_items: list[dict] = []
            verified_root: Path | None = None
            fallback_reason = ""
            settled = False
            if successful:
                snapshots = self._snapshot_items(record)
                state = self._state_for_journal(
                    selected_kind, record, fallback_target=requested_target or None, source_root=source_root,
                )
                successful_indices = {row["index"] for row in successful}
                confirmed_items = [snapshots[row["index"]] for row in successful]
                reupload_items = [
                    snapshots[index] for index in range(len(snapshots)) if index not in successful_indices
                ]
                ids = [row["message_id"] for row in successful]
                complete = getattr(self.inflight_journal, "complete_album", None)
                if callable(complete) and getattr(state, "database", None) is not None:
                    settled = complete(state, confirmed_items, ids, kind=selected_kind, album_key=album_key,
                                       target=lookup_target, reconcile=True, expected=record,
                                       members=[row["index"] for row in successful])
                if not settled:
                    state.mark_album_completed(confirmed_items, ids)
                if getattr(state, "source_root", None) is not None:
                    from ..core.filesystem import stable_path

                    verified_root = Path(stable_path(state.source_root))
            if not settled:
                self.inflight_journal.mark_not_sent(selected_kind, album_key, target=lookup_target)
            if not successful:
                try:
                    snapshots = self._snapshot_items(record)
                    reupload_items = list(snapshots)
                    verified_root = self._resolve_record_source_root(
                        record, source_root=source_root, require_explicit=False,
                    )
                except (RuntimeError, ValueError) as exc:
                    fallback_reason = str(exc)
                    reupload_items = []
                    verified_root = None
            return self._build_reconciled_album(
                kind=selected_kind,
                album_key=album_key,
                sent=False,
                record=record,
                confirmed_items=confirmed_items,
                reupload_items=reupload_items,
                verified_source_root=verified_root,
                fallback_reason=fallback_reason,
            )
        items = self._snapshot_items(record)
        if message_ids is not None:
            ids = list(message_ids)
        elif rows:
            ids = [row["message_id"] if row["status"] == "succeeded" else None for row in rows]
        elif not confirmed and any(record.get(key) for key in ("succeeded_ids", "failed_ids", "pending_ids")):
            # Legacy grouped IDs do not establish which file was delivered.
            ids = []
        else:
            ids = list(record.get("message_ids", []))
        state = self._state_for_journal(
            selected_kind,
            record,
            fallback_target=requested_target or None,
            source_root=source_root,
        )
        verified_root = None
        if getattr(state, "source_root", None) is not None:
            from ..core.filesystem import stable_path

            verified_root = Path(stable_path(state.source_root))
        confirmation = self._build_reconciled_album(
            kind=selected_kind,
            album_key=album_key,
            sent=True,
            record=record,
            confirmed_items=items,
            reupload_items=(),
            verified_source_root=verified_root,
        )
        complete = getattr(self.inflight_journal, "complete_album", None)
        if callable(complete) and complete(state, items, ids, kind=selected_kind, album_key=album_key,
                                          target=lookup_target, reconcile=True):
            return confirmation
        # Preserve the protection record until the standalone checkpoint is durable.
        state.mark_album_completed(items, ids)
        self.inflight_journal.mark_confirmed(
            selected_kind,
            album_key,
            ids,
            target=lookup_target,
        )
        self.inflight_journal.finalize(selected_kind, album_key, target=lookup_target)
        return confirmation

    def recover_confirmed(
        self,
        kind: str,
        album_key: str,
        *,
        target=None,
        state=None,
        record: dict | None = None,
    ) -> bool:
        """Repair a CONFIRMED checkpoint and only then remove its journal.

        The caller may provide the already configured UploadState used by the
        current run.  No source stat or Telegram transport is consulted; the
        journal snapshot is the authoritative identity for this repair.
        """

        requested_target = normalize_target(target)
        current = record
        if current is None:
            _path, current = self.inflight_journal.get_entry(kind, album_key, requested_target)
        if current is None:
            return False
        if current.get("status") == CORRUPT:
            raise RuntimeError(tr('损坏的上传记录：{0}').format(current.get('journal_path')))
        if current.get("status") != CONFIRMED:
            return False
        recorded_target = _record_target(current)
        if not recorded_target or current.get("kind") != kind or current.get("album_key") != album_key:
            raise RuntimeError(tr("已确认记录的目标或分组不明确，请人工核对"))
        if requested_target and requested_target != recorded_target:
            raise RuntimeError(tr("CONFIRMED 上传记录的 Telegram 目标与当前目标不一致"))
        effective_target = recorded_target or requested_target
        items = self._snapshot_items(current)
        ids = list(current.get("message_ids", []))
        checkpoint = state or self._state_for_journal(
            kind,
            current,
            fallback_target=effective_target or None,
        )
        complete = getattr(self.inflight_journal, "complete_album", None)
        if callable(complete) and complete(checkpoint, items, ids, kind=kind, album_key=album_key,
                                          target=effective_target):
            return True
        checkpoint.mark_album_completed(items, ids)
        self.inflight_journal.finalize(kind, album_key, target=effective_target)
        return True

    def _journal_kind_for(self, album_key: str, *, target=None) -> str:
        record = self.inflight_journal.find_album(album_key, target=target)
        if record:
            value = str(record.get("kind", "")).strip().lower()
            if value:
                return value
        return "unknown"
