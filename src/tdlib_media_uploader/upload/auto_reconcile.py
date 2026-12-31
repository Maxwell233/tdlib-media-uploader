# -*- coding: utf-8 -*-
"""Read-only Telegram verification for uncertain upload journal records.

An ``UNKNOWN`` journal is deliberately conservative: it blocks re-sending the
same Album until delivery is established.  Instead of asking the user to browse
chat history by hand, this module asks TDLib for the message IDs already saved
in the journal and settles the record only when the answer is unambiguous.

Safety invariants:
* Only read-only ``getMessage`` requests are issued; no message is ever sent or
  resent from here.
* Anything other than an explicit "message not found" answer is treated as
  unverifiable and left protected for manual review.
* Partial delivery always stays protected, because only the user can decide
  whether the remaining files of an Album should be re-uploaded.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping

from ..core.upload_journal import CONFIRMED, UNRESOLVED, _record_target

CONFIRMED_DECISION = "confirmed"
NOT_SENT_DECISION = "not_sent"
MANUAL_DECISION = "manual"

_NOT_FOUND_MARKERS = (
    "MESSAGE_NOT_FOUND",
    "MESSAGE_NOT_FOUND_FOR_INVALID_MESSAGE_ID",
    "INVALID_MESSAGE_ID",
    "message not found",
)


@dataclass(frozen=True, slots=True)
class AutoReconcileResult:
    """Structured outcome of verifying one journal record against Telegram."""

    album_key: str
    decision: str
    found_ids: tuple[int, ...] = ()
    missing_ids: tuple[int, ...] = ()
    reason: str = ""
    reconciled: bool = False
    confirmation: Any = None
    record: Mapping | None = None

    @property
    def needs_manual(self) -> bool:
        return self.decision is MANUAL_DECISION or not self.reconciled


def _as_id(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _message_ids(record: Mapping) -> tuple[int, ...]:
    seen: set[int] = set()
    ids: list[int] = []
    for raw in record.get("message_ids") or ():
        number = _as_id(raw)
        if number is not None and number not in seen:
            seen.add(number)
            ids.append(number)
    return tuple(ids)


def _is_not_found(error: BaseException | Mapping) -> bool:
    text = ""
    code = None
    if isinstance(error, Mapping):
        text = str(error.get("message") or error.get("error") or "")
        code = _as_id(error.get("code")) or error.get("code")
    else:
        text = str(error)
        code = getattr(error, "code", None)
    if code is not None and code not in (400, 404, -3):
        return False
    upper = text.upper()
    return any(marker.upper() in upper for marker in _NOT_FOUND_MARKERS)


def _fetch_message(client, chat_id: int, message_id: int):
    return client.request({
        "@type": "getMessage",
        "chat_id": int(chat_id),
        "message_id": int(message_id),
    })


def _valid_message(message: Any, chat_id: int) -> bool:
    if not isinstance(message, Mapping):
        return False
    if str(message.get("@type") or "") != "message":
        return False
    if message.get("chat_id") is not None:
        try:
            if int(message["chat_id"]) != int(chat_id):
                return False
        except (TypeError, ValueError):
            return False
    content = message.get("content")
    if isinstance(content, Mapping) and str(content.get("@type") or "").endswith("Service"):
        return False
    return True


def verify_delivery(client, record: Mapping) -> AutoReconcileResult:
    """Verify a journal record using TDLib read-only ``getMessage`` calls."""

    album_key = str(record.get("album_key") or "")
    target = _record_target(dict(record))
    ids = _message_ids(record)
    if not target or target.get("chat_id") is None:
        return AutoReconcileResult(album_key, MANUAL_DECISION,
                                   reason="上传记录缺少 Telegram 目标，无法只读核实")
    if not ids:
        return AutoReconcileResult(album_key, MANUAL_DECISION,
                                   reason="上传记录缺少消息编号，无法只读核实")
    chat_id = target["chat_id"]
    found: list[int] = []
    missing: list[int] = []
    first_error = ""
    for message_id in ids:
        try:
            message = _fetch_message(client, chat_id, message_id)
        except Exception as exc:
            if _is_not_found(exc):
                missing.append(message_id)
                continue
            return AutoReconcileResult(
                album_key, MANUAL_DECISION,
                found_ids=tuple(found), missing_ids=tuple(missing),
                reason=f"Telegram 查询未能确认（{type(exc).__name__}: {exc}），已保留保护记录",
            )
        if isinstance(message, Mapping) and str(message.get("@type") or "") == "error":
            if _is_not_found(message):
                missing.append(message_id)
                continue
            return AutoReconcileResult(
                album_key, MANUAL_DECISION,
                found_ids=tuple(found), missing_ids=tuple(missing),
                reason=f"Telegram 查询返回错误：{message.get('message') or message.get('code')}",
            )
        if not _valid_message(message, chat_id):
            first_error = first_error or f"消息 {message_id} 不是有效的媒体消息或服务消息"
            return AutoReconcileResult(
                album_key, MANUAL_DECISION,
                found_ids=tuple(found), missing_ids=tuple(missing),
                reason=first_error,
            )
        found.append(message_id)

    expected = len(ids)
    item_count = len(record.get("items") or ())
    succeeded = {_as_id(value) for value in (record.get("succeeded_ids") or ())}
    succeeded.discard(None)
    if len(found) == expected and (not item_count or expected >= item_count) and succeeded <= set(found):
        return AutoReconcileResult(
            album_key, CONFIRMED_DECISION, found_ids=tuple(found), missing_ids=tuple(missing),
            reason=f"Telegram 只读核实：{len(found)}/{expected} 条消息均已送达",
        )
    if not found and len(missing) == expected:
        return AutoReconcileResult(
            album_key, NOT_SENT_DECISION, found_ids=(), missing_ids=tuple(missing),
            reason=f"Telegram 只读核实：{len(missing)} 条消息均不存在，可安全重发",
        )
    return AutoReconcileResult(
        album_key, MANUAL_DECISION, found_ids=tuple(found), missing_ids=tuple(missing),
        reason=f"Telegram 只读核实：仅 {len(found)}/{expected} 条消息存在，需人工确认整组状态",
    )


def auto_reconcile_record(client, record: Mapping, *, service=None) -> AutoReconcileResult:
    """Verify one journal record and settle it when the outcome is unambiguous."""

    album_key = str(record.get("album_key") or "")
    status = str(record.get("status") or "").upper()
    if status not in UNRESOLVED:
        return AutoReconcileResult(album_key, MANUAL_DECISION,
                                   reason=f"状态 {status} 不在待核对范围", record=dict(record))
    if status == CONFIRMED:
        # Local checkpoint repair only; Telegram confirmation is already durable.
        verification = AutoReconcileResult(album_key, CONFIRMED_DECISION,
                                           reason="Telegram 已确认，正在修复本地断点")
    else:
        verification = verify_delivery(client, record)
    verification = replace(verification, record=dict(record))
    if verification.decision is MANUAL_DECISION:
        return verification
    if service is None:
        from .reconciliation import ReconciliationService

        service = ReconciliationService()
    target = _record_target(dict(record))
    kind = str(record.get("kind") or "").strip().lower()
    try:
        confirmation = service.reconcile_inflight(
            album_key,
            sent=verification.decision is CONFIRMED_DECISION,
            kind=kind or None,
            target=target or None,
        )
    except Exception as exc:
        return AutoReconcileResult(
            album_key, MANUAL_DECISION,
            found_ids=verification.found_ids, missing_ids=verification.missing_ids,
            reason=f"{verification.reason}；结案失败：{type(exc).__name__}: {exc}",
            record=dict(record),
        )
    return AutoReconcileResult(
        album_key, verification.decision,
        found_ids=verification.found_ids, missing_ids=verification.missing_ids,
        reason=verification.reason, reconciled=True, confirmation=confirmation,
        record=dict(record),
    )


def auto_reconcile_all(client, records=None, *, service=None) -> list[AutoReconcileResult]:
    """Verify and settle every supplied journal record without aborting on failures."""

    if records is None:
        from ..core.upload_journal import InflightJournal

        records = InflightJournal().list_unresolved(refresh=True)
    results: list[AutoReconcileResult] = []
    for record in records or ():
        if not isinstance(record, Mapping):
            continue
        results.append(auto_reconcile_record(client, record, service=service))
    return results


__all__ = [
    "AutoReconcileResult",
    "CONFIRMED_DECISION",
    "NOT_SENT_DECISION",
    "MANUAL_DECISION",
    "verify_delivery",
    "auto_reconcile_record",
    "auto_reconcile_all",
]
