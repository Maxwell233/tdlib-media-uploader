"""Retry decisions, confirmation transactions and artifact release."""
from __future__ import annotations

from ..i18n import tr

import math
import time
from collections.abc import Mapping
from dataclasses import replace
from uuid import uuid4

from ..core.concurrency import cancelable_sleep
from ..core.models import (
    AlbumAttemptEvent,
    BatchStatus,
    UploadBatchResult,
)
from ..core.source_snapshot import validate_snapshots
from ..telegram.send_result import SendRequestRejected
from .delivery import _normalize_send_result, _ObservedSend
from .operations import UploadOperations, _item_payload, _JournalProtectionError
from .prefetch import _is_cancel_requested, _stop_after_current_requested
from .prepared_media import SourceChanged
from .retry import target_send_gate
from .stores import _stable_target


class AlbumDelivery(UploadOperations):
    def _attempts(self, prep, context, ordinal, policy, *, first_attempt=1, last_attempt=None, previous=None):
        """Keep one prepared payload and close each failed attempt before retrying."""
        plan = prep.plan
        items = prep.ready_items
        token, sink, journal, target = (
            context.cancel_token, context.event_sink, context.journal, context.target
        )
        schedule = context.metadata.get("queue_send_policy")
        gate = context.metadata.get("target_send_gate", target_send_gate) if schedule is not None else None
        target_key = _stable_target(target)
        max_attempts = policy.max_attempts
        if not policy.enabled and schedule is not None:
            max_attempts += schedule.flood_max_retries

        def stopped():
            return _is_cancel_requested(token) or _stop_after_current_requested(token)

        last_error = previous.error if previous is not None else None
        observed = previous
        journal_attempt = previous.journal_attempt_number if previous is not None else 0
        last_attempt = max_attempts if last_attempt is None else last_attempt
        attempt = first_attempt
        while attempt <= last_attempt:
            if stopped():
                return observed, True
            if gate is not None:
                while (remaining := gate.remaining(target_key, schedule.min_interval)) > 0:
                    self._emit(sink, AlbumAttemptEvent(
                        ordinal, plan.key, attempt, max_attempts, last_error, math.ceil(remaining),
                    ))
                    if not cancelable_sleep(min(1.0, remaining), cancel_token=stopped):
                        return observed, True
            if observed is not None:
                try:
                    validate_snapshots((item.path, item.snapshot.size, item.snapshot.mtime_ns)
                                       for item in items)
                    if prep.prepared_media is not None:
                        prep.prepared_media.validate()
                except SourceChanged as exc:
                    self._log(sink, "WARNING", str(exc))
                    return replace(observed, error=str(exc), source_changed=True), False
                try:
                    if any(self._state_completed(context.state, item) for item in items):
                        return replace(observed, error=tr("文件已有完成断点，已取消整组重试")), False
                    if self._journal_call(journal, "unresolved", plan.kind, plan.key, target=target):
                        return _ObservedSend(BatchStatus.UNKNOWN, error=tr("发送记录仍受保护，已取消整组重试"), preserve_journal=True), False
                except Exception as exc:
                    return _ObservedSend(BatchStatus.UNKNOWN, error=tr('重试前状态核对失败：{0}').format(exc), preserve_journal=True), False

            wait_until_ready = getattr(context.sender, "wait_until_ready", None)
            if callable(wait_until_ready):
                try:
                    if not wait_until_ready(context):
                        return observed, True
                except Exception as error:
                    return _ObservedSend(BatchStatus.FAILED, error=str(error)), stopped()

            # The stable key still protects the same Album; each try gets a
            # separate identifier for diagnostics in its durable journal.
            attempt_id = str(uuid4())
            journal_attempt += 1
            try:
                self._journal_call(
                    journal, "prepare", plan.kind, plan.key, [_item_payload(item) for item in items],
                    target=target, attempt_id=attempt_id, attempt_number=journal_attempt,
                )
            except Exception as exc:
                message = tr('Album {0} 无法写入 PREPARED 日志：{1}').format(ordinal, exc)
                self._log(sink, "ERROR", message)
                return _ObservedSend(BatchStatus.UNKNOWN, error=message, preserve_journal=True), stopped()

            if stopped():
                self._discard_unsent(journal, plan, target)
                return observed, True

            self._emit(sink, AlbumAttemptEvent(ordinal, plan.key, attempt, max_attempts, last_error))
            if attempt > 1:
                self._log(sink, "INFO", tr('Album {0} 开始第 {1}/{2} 次尝试').format(ordinal, attempt, max_attempts))
            try:
                if prep.prepared_media is not None:
                    prep.prepared_media.validate()
                if stopped():
                    self._discard_unsent(journal, plan, target)
                    return observed, True
                if gate is not None:
                    gate.mark_send()
                contents = prep.remote_album.contents if prep.remote_album is not None else prep.contents
                raw = self._send(context.sender, contents, prep.send_plan, context, prep.prepared_media)
                observed = _normalize_send_result(raw, len(items))
            except _JournalProtectionError:
                raise
            except SourceChanged:
                self._discard_unsent(journal, plan, target)
                raise
            except SendRequestRejected as exc:
                observed = _ObservedSend(BatchStatus.FAILED, error=str(exc), request_rejection=exc)
            except Exception as exc:
                delivery = getattr(exc, "result", None)
                if isinstance(delivery, Mapping):
                    observed = _normalize_send_result(delivery, len(items))
                    observed = replace(observed, error=str(exc) or observed.error)
                else:
                    status = BatchStatus.FAILED if getattr(exc, "submitted", None) is False else BatchStatus.UNKNOWN
                    observed = _ObservedSend(status, error=str(exc) or status.value)

            observed = replace(observed, journal_attempt_number=journal_attempt)
            cancelled = _is_cancel_requested(token)
            rate_limit = observed.flood_wait()
            if gate is not None:
                if rate_limit is not None:
                    gate.cool_down(target_key, rate_limit, schedule.flood_jitter if rate_limit > 0 else 0)
            if observed.status is not BatchStatus.FAILED:
                return observed, cancelled

            last_error = observed.error or tr("Album 内消息发送失败")
            rejection = observed.request_rejection
            try:
                self._journal_call(
                    journal, "update", plan.kind, plan.key, BatchStatus.FAILED.value,
                    error=last_error, message_ids=observed.message_ids,
                    succeeded_ids=observed.succeeded_ids, failed_ids=observed.failed_ids,
                    pending_ids=observed.pending_ids, item_results=observed.item_results,
                    request_rejection=rejection.as_dict() if rejection is not None else None,
                    target=target,
                )
            except Exception as exc:
                return replace(observed, status=BatchStatus.UNKNOWN,
                               error=tr('Album {0} 无法保存 FAILED 日志：{1}').format(ordinal, exc), preserve_journal=True), cancelled

            if not stopped() and prep.remote_album is not None and observed.rejected_file_reference(len(items)):
                prep.remote_album.close()
                prep.remote_album = None
                self._log(sink, "WARNING", tr('Album {0} 的预上传文件引用被拒绝，改用本地文件发送').format(ordinal))
                continue

            eligible_delay = observed.album_retry_delay(
                len(items), complete_album=len(items) == len(plan.items), flood_only=not policy.enabled,
            )
            if cancelled or _stop_after_current_requested(token) or eligible_delay is None:
                return observed, stopped()
            if attempt == last_attempt:
                if max_attempts > 1 and attempt == max_attempts:
                    self._log(sink, "WARNING", tr('Album {0} 已达到最大尝试次数（{1}/{2}）').format(ordinal, attempt, max_attempts))
                return observed, False

            delay = max(policy.delay_seconds if policy.enabled else 0, eligible_delay)
            reason = tr("发送请求被 Telegram 拒绝") if rejection is not None else tr("全部消息明确失败")
            self._log(sink, "WARNING",
                      tr('Album {0} 第 {1} 次尝试{2}：{3}，{4} 秒后重试').format(ordinal, attempt, reason, last_error, f'{delay:g}'))
            deadline = time.monotonic() + delay
            remaining = delay
            while remaining > 0:
                self._emit(sink, AlbumAttemptEvent(
                    ordinal, plan.key, attempt, max_attempts, last_error, math.ceil(remaining)
                ))
                if not cancelable_sleep(min(1.0, remaining), cancel_token=stopped):
                    return observed, True
                remaining = deadline - time.monotonic()
            attempt += 1
        return observed, stopped()

    def _discard_unsent(self, journal, plan, target):
        try:
            self._journal_call(journal, "finalize", plan.kind, plan.key, target=target)
        except Exception as exc:
            raise _JournalProtectionError(tr('清理未发送的 PREPARED 记录失败：{0}').format(exc)) from exc

    def _persist_confirmation(self, prep, observed, context, state, journal):
        """Keep durable send protection until checkpoints and receipts are saved."""
        plan = prep.plan
        ids = observed.succeeded_ids or observed.message_ids
        try:
            self._journal_call(journal, "mark_confirmed", context.kind, plan.key, ids, target=context.target)
        except Exception as error:
            return UploadBatchResult(
                plan.key, BatchStatus.UNKNOWN, message_ids=observed.message_ids,
                error=tr('Album {0} 无法写入 CONFIRMED 日志：{1}').format(plan.key, error), failure_stage="unknown",
            ), False

        finalize_error = None
        try:
            complete_album = getattr(journal, "complete_album", None)
            committed = callable(complete_album) and complete_album(
                state, [_item_payload(item) for item in prep.ready_items], ids,
                kind=context.kind, album_key=plan.key, target=context.target, queue_task_id=context.queue_task_id,
            )
            if not committed:
                self._state_mark_completed(state, prep.ready_items, ids)
        except Exception as error:
            return UploadBatchResult(
                plan.key, BatchStatus.CONFIRMED, message_ids=ids, confirmed_items=prep.ready_items,
                error=tr('Album {0} 状态保存失败：{1}').format(plan.key, error), failure_stage="persistence",
            ), False

        if not committed:
            try:
                self._journal_call(journal, "finalize", context.kind, plan.key, target=context.target)
            except Exception as error:
                finalize_error = tr('Album {0} 日志确认失败：{1}').format(plan.key, error)
        return UploadBatchResult(
            plan.key, BatchStatus.CONFIRMED, message_ids=ids, confirmed_items=prep.ready_items,
            error=finalize_error, failure_stage="persistence" if finalize_error else None,
        ), True

    def _cleanup_confirmed_media(self, prep, context, errors):
        if context.stager is not None:
            try:
                self._cleanup(context.stager, prep.effective_plan, context, confirmed=True)
            except Exception as error:
                errors.append(tr('Album {0} 暂存清理失败：{1}').format(prep.plan.key, error))

        if prep.managed_processed_paths:
            try:
                from ..media.video_prepare import cleanup_processed_group

                cleanup_processed_group(prep.plan.key, prep.managed_processed_paths)
            except Exception as error:
                errors.append(tr('Album {0} 临时视频清理失败：{1}').format(prep.plan.key, error))
