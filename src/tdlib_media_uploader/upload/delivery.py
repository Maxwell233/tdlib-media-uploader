"""Normalize transport outcomes without changing checkpoint policy."""
import math
from dataclasses import dataclass
from collections.abc import Mapping, Sequence
from typing import Any
from ..core.models import BatchStatus, UploadBatchResult
from ..telegram.send_result import SendRequestRejected, _as_id, is_file_reference_rejection


def _parse_ids(values: Any) -> tuple[tuple[int, ...], bool]:
    if values is None:
        return (), True
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        values = (values,)
    ids = tuple(number for value in values if (number := _as_id(value)) is not None)
    return ids, len(ids) == len(values) and 0 not in ids


def _as_ids(values: Any) -> tuple[int, ...]:
    return _parse_ids(values)[0]


@dataclass(frozen=True, slots=True)
class _ObservedSend:
    status: BatchStatus
    message_ids: tuple[int, ...] = ()
    succeeded_ids: tuple[int, ...] = ()
    failed_ids: tuple[int, ...] = ()
    pending_ids: tuple[int, ...] = ()
    error: str | None = None
    item_results: tuple[Mapping[str, Any], ...] = ()
    preserve_journal: bool = False
    request_rejection: SendRequestRejected | None = None
    journal_attempt_number: int = 0
    source_changed: bool = False

    def flood_wait(self) -> float | None:
        delays = [row["retry_after"] for row in self.item_results
                  if isinstance(row, Mapping)
                  and (row.get("error_code") in (420, 429)
                       or (row.get("error_code") == 400 and (row.get("retry_after") or 0) > 0))
                  and type(row.get("retry_after")) in (int, float)
                  and math.isfinite(row["retry_after"]) and row["retry_after"] >= 0]
        if self.request_rejection is not None and self.request_rejection.rate_limited:
            delays.append(self.request_rejection.retry_after)
        return max(delays, default=None)

    def _terminal_failures(self, expected_count: int):
        if (self.status is not BatchStatus.FAILED or self.succeeded_ids or self.pending_ids or not expected_count
                or len(self.failed_ids) != expected_count or len(self.item_results) != expected_count
                or not all(self.failed_ids) or len(set(self.failed_ids)) != expected_count
                or (self.message_ids and set(self.message_ids) != set(self.failed_ids))):
            return ()
        for index, (row, message_id) in enumerate(zip(self.item_results, self.failed_ids, strict=True)):
            if (not isinstance(row, Mapping) or row.get("index") != index
                    or row.get("status") != "failed" or row.get("requires_action") is not False
                    or (row.get("message_id") or row.get("old_message_id")) != message_id):
                return ()
        return self.item_results

    def _unsubmitted_rejection(self) -> SendRequestRejected | None:
        if (self.status is BatchStatus.FAILED and self.request_rejection is not None
                and not (self.message_ids or self.succeeded_ids or self.failed_ids or self.pending_ids or self.item_results)):
            return self.request_rejection
        return None

    def album_retry_delay(self, expected_count: int, *, complete_album=True, flood_only=False) -> float | None:
        """Require a definite rejection or one terminal transient failure per submitted item."""
        if self.source_changed:
            return None
        rejection = self._unsubmitted_rejection()
        if rejection is not None:
            return rejection.retry_after_seconds if rejection.rate_limited or not flood_only else None
        rows = self._terminal_failures(expected_count)
        allow_other_transient = complete_album and not flood_only
        delays = []
        for row in rows:
            code = row.get("error_code")
            limited_400 = (
                code == 400
                and type(row.get("retry_after")) in (int, float)
                and math.isfinite(row["retry_after"])
                and row["retry_after"] > 0
                and "too many requests" in str(row.get("error") or "").lower()
            )
            if type(code) is not int or not (code in {420, 429} or limited_400 or (allow_other_transient and (
                500 <= code <= 599 or (code == 0 and row.get("can_retry") is True)
            ))):
                return None
            delay = row.get("retry_after")
            if type(delay) not in {int, float} or not math.isfinite(delay) or delay < 0:
                return None
            delays.append(delay)
        return max(delays, default=None)

    def rejected_file_reference(self, expected_count: int) -> bool:
        rejection = self._unsubmitted_rejection()
        if rejection is not None:
            return is_file_reference_rejection(rejection.error_code, str(rejection))
        rows = self._terminal_failures(expected_count)
        return bool(rows) and any(is_file_reference_rejection(row.get("error_code"), str(row.get("error", "")))
                                  for row in rows)


def _normalize_status(value: Any) -> BatchStatus | None:
    if isinstance(value, BatchStatus):
        return value
    if value is None:
        return None
    aliases = {
        "SUCCESS": BatchStatus.CONFIRMED,
        "SUCCEEDED": BatchStatus.CONFIRMED,
        "COMPLETE": BatchStatus.CONFIRMED,
        "COMPLETED": BatchStatus.CONFIRMED,
        "PARTIAL": BatchStatus.UNKNOWN,
        "ERROR": BatchStatus.FAILED,
        "FAIL": BatchStatus.FAILED,
    }
    raw = str(value).strip().upper()
    return aliases.get(raw, BatchStatus._value2member_map_.get(raw))


def _normalize_send_result(value: Any, expected_count: int) -> _ObservedSend:
    succeeded: tuple[int, ...] = ()
    failed: tuple[int, ...] = ()
    pending: tuple[int, ...] = ()
    message_ids: tuple[int, ...] = ()
    error: str | None = None
    status: BatchStatus | None = None
    item_results = ()

    malformed = False

    def read_ids(values):
        nonlocal malformed
        ids, valid = _parse_ids(values)
        # Keep valid IDs for reconciliation, but never let a discarded entry
        # turn a partial result into complete success or definite failure.
        if not valid:
            malformed = True
        return ids

    if isinstance(value, Mapping):
        item_results = tuple(value.get("item_results") or ())
        status = _normalize_status(value.get("status"))
        succeeded = read_ids(value.get("succeeded_ids", value.get("succeeded")))
        failed = read_ids(value.get("failed_ids", value.get("failed")))
        pending = read_ids(value.get("pending_ids", value.get("pending")))
        message_ids = read_ids(value.get("message_ids"))
        error_value = value.get("error", value.get("message"))
        error = str(error_value) if error_value else None
    elif isinstance(value, UploadBatchResult):
        status = _normalize_status(value.status)
        message_ids = read_ids(value.message_ids)
        succeeded = message_ids
        error = value.error
    elif value is not None and not isinstance(value, (str, bytes)):
        item_results = tuple(getattr(value, "item_results", ()) or ())
        status = _normalize_status(getattr(value, "status", None))
        succeeded = read_ids(
            getattr(value, "succeeded_ids", getattr(value, "confirmed_ids", getattr(value, "succeeded", ())))
        )
        failed = read_ids(getattr(value, "failed_ids", getattr(value, "failed", ())))
        pending = read_ids(getattr(value, "pending_ids", getattr(value, "pending", ())))
        message_ids = read_ids(getattr(value, "message_ids", ()))
        error_value = getattr(value, "error", None)
        error = str(error_value) if error_value else None
        if status is None and isinstance(value, Sequence):
            message_ids = read_ids(value)
            succeeded = message_ids
    elif isinstance(value, (str, bytes)):
        error = str(value)

    if not message_ids:
        message_ids = succeeded + failed + pending
    if status is None:
        if len(succeeded) == expected_count and not failed and not pending and expected_count:
            status = BatchStatus.CONFIRMED
        elif failed and not succeeded and not pending:
            status = BatchStatus.FAILED
        else:
            status = BatchStatus.UNKNOWN

    if status is BatchStatus.CONFIRMED and (failed or pending):
        status = BatchStatus.UNKNOWN
        error = error or "确认结果包含失败或待确认消息"
    if status is BatchStatus.CONFIRMED and len(succeeded or message_ids) != expected_count:
        status = BatchStatus.UNKNOWN
        error = error or "发送器确认的消息数量少于 Album 项数"
    if malformed:
        status = BatchStatus.UNKNOWN
        error = error or "发送器确认结果包含无效消息 ID"
    if status is BatchStatus.CONFIRMED and len(set(succeeded or message_ids)) != expected_count:
        status = BatchStatus.UNKNOWN
        error = error or "发送器确认结果包含重复消息 ID"
    if status is BatchStatus.FAILED and (succeeded or pending or (
        failed and (len(failed) != expected_count or len(set(failed)) != expected_count)
    )):
        status = BatchStatus.UNKNOWN
        error = error or "发送结果同时包含成功或待确认消息"
    if status is BatchStatus.CONFIRMED and not succeeded:
        succeeded = message_ids
    return _ObservedSend(status, message_ids, succeeded, failed, pending, error, item_results)
