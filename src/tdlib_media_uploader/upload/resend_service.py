# -*- coding: utf-8 -*-
"""Qt-free settlement core for silent auto-resend of uncertain upload journals.

Separating this from ``MainWindow`` keeps the GUI thread free of slow disk /
network-drive snapshot work and makes every branch (limit, failure refund,
needs-rescan, real resend) directly unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping

from .auto_resend import append_history, record_attempt, refund_attempt, resend_key


def item_paths(record: Mapping[str, Any]) -> list[str]:
    values = record.get("items", []) if isinstance(record, Mapping) else []
    if not isinstance(values, list):
        return []
    paths: list[str] = []
    for raw in values:
        value = raw.get("path") if isinstance(raw, Mapping) else raw
        if value not in (None, ""):
            paths.append(str(value))
    return paths


def filename_of(path: str) -> str:
    return (PureWindowsPath(path).name if "\\" in path else Path(path).name) or path


def summarize_record(record: Mapping) -> str:
    paths = item_paths(record)
    if not paths:
        return "损坏的上传记录" if str(record.get("status", "")).upper() == "CORRUPT" else "旧版记录，缺少源文件信息"
    if len(paths) == 1:
        return filename_of(paths[0])
    return f"{filename_of(paths[0])} 等 {len(paths)} 个文件"


def source_text(paths: list[str]) -> str:
    if not paths:
        return "旧版记录，缺少源文件信息"
    first = paths[0]
    parent = PureWindowsPath(first).parent if "\\" in first else Path(first).parent
    parents = {
        str(PureWindowsPath(path).parent if "\\" in path else Path(path).parent)
        for path in paths
    }
    if len(parents) == 1:
        return str(parent)
    return f"多个目录（首个：{parent}）"


def target_label(record: Mapping) -> str:
    from ..core.upload_journal import _record_target

    target = _record_target(dict(record))
    if not target:
        return "⚠ 旧版记录：目标未知"
    mode = str(target.get("target_mode", "")).lower()
    chat_id = target.get("chat_id", "")
    if mode == "channel":
        return f"频道 · Chat ID {chat_id}"
    return f"群组 · Chat ID {chat_id} · Topic {target.get('forum_topic_id', '')}"


def record_source_root(record: Mapping[str, Any], fallback: str = "") -> str:
    """Resolve the scope root consistently with ``MainWindow.task.source_root``."""
    if str(fallback or "").strip():
        return str(fallback)
    if record.get("source_root"):
        return str(record["source_root"])
    for item in record.get("items", ()) or ():
        if isinstance(item, Mapping) and item.get("source_root"):
            return str(item["source_root"])
    # Legacy records without root info: parent of first item is the last resort.
    paths = item_paths(record)
    if paths:
        first = paths[0]
        return str(PureWindowsPath(first).parent if "\\" in first else Path(first).parent)
    return ""


@dataclass
class AutoResendBatch:
    """Outcome of settling a group of uncertain journals in a worker thread."""

    settled_records: list[dict[str, Any]] = field(default_factory=list)
    # (record, confirmation) pairs to sync into the matching upload page on GUI thread
    confirmations: list[tuple[dict[str, Any], Any]] = field(default_factory=list)
    resent: int = 0
    needs_rescan: int = 0
    blocked: int = 0
    failures: int = 0

    def summary_parts(self) -> list[str]:
        parts: list[str] = []
        if self.resent:
            parts.append(f"已按未发送自动重发 {self.resent} 条")
        if self.needs_rescan:
            parts.append(f"{self.needs_rescan} 条已结案但需重新扫描后重传")
        if self.blocked:
            parts.append(f"{self.blocked} 条达到自动重发上限并保留保护")
        if self.failures:
            parts.append(f"{self.failures} 条结案失败并保留保护（未扣重发次数）")
        return parts or ["没有需要自动重发的未确认记录"]


def settle_auto_resend_records(
    records: list[dict[str, Any]],
    *,
    fallback_source_root: str = "",
    service_factory=None,
) -> AutoResendBatch:
    """Settle uncertain journals as not-sent and prepare their queue recovery.

    Runs entirely without Qt so it can execute inside a worker thread.  Attempt
    budget is only consumed for settlements that actually succeed; failures and
    records needing manual rescan handling never burn a silent retry budget.
    """
    from ..core.upload_journal import CONFIRMED, UNRESOLVED, _record_target
    from ..upload.reconciliation import ReconciliationService

    factory = service_factory or ReconciliationService
    service = factory()
    batch = AutoResendBatch()

    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        status = str(record.get("status", "")).upper()
        if status == CONFIRMED or status not in UNRESOLVED:
            continue
        album_key = str(record.get("album_key") or "")
        kind = str(record.get("kind") or "").strip().lower()
        target = _record_target(dict(record)) or {}
        source_root = record_source_root(record, fallback_source_root)
        key = resend_key(kind, target, source_root)

        allowed, attempt_no = record_attempt(key)
        if not allowed:
            batch.blocked += 1
            append_history({
                "kind": kind or "未知",
                "album": summarize_record(record)[:200],
                "target": target_label(dict(record)),
                "action": "达到上限，保留保护",
                "attempt": attempt_no,
                "detail": "已停止自动重发，请人工核对",
                "outcome": "limit_reached",
                "resolved": False,
            })
            continue

        try:
            confirmation = service.reconcile_inflight(
                album_key,
                sent=False,
                kind=kind or None,
                target=target or None,
                source_root=source_root or None,
            )
        except Exception as exc:  # noqa: BLE001 - one failed record must not stop others
            # Settlement did not happen: give the reserved budget back so a
            # broken old record cannot exhaust the protection budget.
            refund_attempt(key)
            batch.failures += 1
            append_history({
                "kind": kind or "未知",
                "album": summarize_record(record)[:200],
                "target": target_label(dict(record)),
                "action": "结案失败，保留保护",
                "attempt": attempt_no,
                "detail": str(exc)[:200],
                "outcome": "failed",
                "resolved": False,
            })
            continue

        syncable = bool(getattr(confirmation, "syncable", True))
        # Records settled successfully should have their matching NEEDS_REVIEW
        # queue tasks rechecked by the queue controller in one batch.
        batch.settled_records.append(dict(record))
        if not syncable:
            batch.needs_rescan += 1
            reason = str(getattr(confirmation, "reason", "") or "").strip() or (
                "旧记录缺少目标、来源目录或完整文件快照，请重新扫描目录后重传"
            )
            append_history({
                "kind": kind or "未知",
                "album": summarize_record(record)[:200],
                "target": target_label(dict(record)),
                "action": "已结案，需重新扫描后重传",
                "attempt": attempt_no,
                "detail": reason[:200],
                "outcome": "needs_rescan",
                "resolved": False,
            })
            continue

        batch.resent += 1
        batch.confirmations.append((dict(record), confirmation))
        append_history({
            "kind": kind or "未知",
            "album": summarize_record(record)[:200],
            "target": target_label(dict(record)),
            "action": "按未发送自动重发",
            "attempt": attempt_no,
            "detail": "静默结案并恢复队列",
            "outcome": "resent",
            "resolved": True,
        })

    return batch


__all__ = [
    "AutoResendBatch", "item_paths", "source_text", "summarize_record", "target_label",
    "record_source_root", "settle_auto_resend_records",
]
