"""Shared upload lifecycle for image, mixed and video strategies.

The engine owns the generic lifecycle shared by image, mixed and video
strategies: state filtering, Album-boundary preservation, preflight, optional
staging, journal transitions, transport invocation and durable checkpointing.
Media-specific code is injected through :class:`MediaStrategy` and the small
collaborator protocols below. The GUI injects durable state, journal and
TDLib adapters; in-memory stores support standalone engine use and tests.
"""

from __future__ import annotations

from ..i18n import tr

import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from itertools import chain
from pathlib import Path
from typing import Any, Protocol

from ..contracts import CancelToken, EventSink, MediaStrategy, UploadContext
from ..core.compat import call_supported as _call_supported
from ..core.concurrency import cancelable_sleep
from ..core.models import (
    AlbumAttemptEvent,
    AlbumPlan,
    AlbumSettledEvent,
    BatchStatus,
    MediaItem,
    ProgressEvent,
    ScanResult,
    UploadBatchResult,
    UploadRunResult,
)
from .attempts import AlbumDelivery
from .delivery import _ObservedSend
from .operations import (
    UploadCancelled,
    _check_cancel,
    _is_cancel_error,
    _JournalProtectionError,
)
from .prefetch import AlbumPrefetch, _is_cancel_requested, _stop_after_current_requested
from .preparation import AlbumPreparation
from .prepared_media import SourceChanged
from .retry import AlbumRetryPolicy
from .stores import MemoryJournalStore, MemoryStateStore

RUN_COMPLETED = "COMPLETED"
RUN_PARTIAL = "PARTIAL"
RUN_FAILED = "FAILED"
RUN_CANCELLED = "CANCELLED"
RUN_UNKNOWN = "UNKNOWN"

class StateStore(Protocol):
    """Minimum checkpoint adapter required by the generic engine."""

    def is_completed(self, item: Any) -> bool:
        """Return whether one source item is already durably completed."""

    def mark_album_completed(self, items: Sequence[Any], message_ids=None) -> None:
        """Atomically persist all source items for one confirmed Album."""


class JournalStore(Protocol):
    """Minimum durable send-journal adapter."""

    def unresolved(self, kind: str, album_key: str, target=None) -> Mapping[str, Any] | None:
        """Return a record that must block an automatic resend."""

    def prepare(self, kind: str, album_key: str, items=None, *, target=None) -> Any:
        """Persist PREPARED immediately before the sender is called."""

    def submitted(self, kind: str, album_key: str, message_ids, *, target=None) -> Any:
        """Persist that the transport request was handed off."""

    def update(self, kind: str, album_key: str, status: str, **kwargs) -> Any:
        """Persist a durable send state and observed identifiers."""

    def finalize(self, kind: str, album_key: str, *, target=None) -> bool:
        """Remove a confirmed record after state persistence succeeds."""


class Sender(Protocol):
    """Transport adapter; ``send_contents`` is also supported for TDLib V2."""

    def send(self, contents, *, target, plan, context) -> Any:
        """Send one complete Album and return an observed result."""


class Stager(Protocol):
    """Optional local staging adapter."""

    def stage(self, plan: AlbumPlan, *, context: UploadContext) -> AlbumPlan:
        """Return a content plan, retaining the source plan for identity."""

    def cleanup(self, plan: AlbumPlan, *, context: UploadContext, confirmed: bool) -> None:
        """Release staged files after a confirmed or abandoned attempt."""


class _NeverCancelToken:
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self) -> None:
        return None


class _NullEventSink:
    def emit(self, event) -> None:
        return None



class UploadEngine(AlbumPreparation, AlbumDelivery):
    """Coordinate preparation, confirmed delivery and durable checkpoints."""

    def __init__(
        self,
        *,
        sender: Sender | Any | None = None,
        state: StateStore | Any | None = None,
        journal: JournalStore | Any | None = None,
        stager: Stager | Any | None = None,
        preflight: Callable[..., Any] | Any | None = None,
        prefetch_next: bool | None = None,
    ):
        self.sender = sender
        self.state = state
        self.journal = journal
        self.stager = stager
        self.preflight = preflight
        self.prefetch_next = prefetch_next

    def _context(
        self,
        strategy: MediaStrategy,
        *,
        source_root: Path | None,
        target: Mapping[str, Any] | None,
        cancel_token: CancelToken | None,
        event_sink: EventSink | None,
        context: UploadContext | None,
    ) -> UploadContext:
        source = Path(source_root if source_root is not None else context.source_root if context else ".")
        destination = target if target is not None else context.target if context else {}
        token = cancel_token or (context.cancel_token if context else None) or _NeverCancelToken()
        sink = event_sink or (context.event_sink if context else None) or _NullEventSink()
        state = context.state if context and context.state is not None else self.state
        journal = context.journal if context and context.journal is not None else self.journal
        sender = context.sender if context and context.sender is not None else self.sender
        stager = context.stager if context and context.stager is not None else self.stager
        preflight_checker = (
            context.preflight if context and context.preflight is not None else self.preflight
        )
        metadata = dict(context.metadata) if context else {}
        return UploadContext(
            source_root=source,
            target=destination,
            cancel_token=token,
            event_sink=sink,
            kind=str(getattr(strategy, "kind", "")),
            state=state,
            journal=journal,
            sender=sender,
            stager=stager,
            preflight=preflight_checker,
            metadata=metadata,
            scan_result=context.scan_result if context else None,
            plans=context.plans if context else None,
            queue_task_id=context.queue_task_id if context else None,
        )

    @staticmethod
    def _final_status(ambiguous, confirmed_recovery_failed, confirmed_count,
                      deferred_items, errors, failed_items):
        if ambiguous:
            status = RUN_UNKNOWN
        elif confirmed_recovery_failed:
            # Telegram already confirmed this Album.  A local checkpoint
            # failure is actionable recovery work, not a failed send.
            status = RUN_PARTIAL
        elif confirmed_count == 0 and not deferred_items and (errors or failed_items):
            status = RUN_FAILED
        elif errors or deferred_items or failed_items:
            status = RUN_PARTIAL
        else:
            status = RUN_COMPLETED
        return status

    def run(
        self,
        strategy: MediaStrategy,
        *,
        source_root: Path | None = None,
        target: Mapping[str, Any] | None = None,
        cancel_token: CancelToken | None = None,
        event_sink: EventSink | None = None,
        context: UploadContext | None = None,
    ) -> UploadRunResult:
        """Run one strategy while preserving the five durable send states."""

        run_context = self._context(
            strategy,
            source_root=source_root,
            target=target,
            cancel_token=cancel_token,
            event_sink=event_sink,
            context=context,
        )
        token = run_context.cancel_token
        sink = run_context.event_sink
        kind = run_context.kind
        if not kind:
            return UploadRunResult(RUN_FAILED, error=tr("MediaStrategy.kind 不能为空"))
        if _stop_after_current_requested(token):
            return UploadRunResult(
                RUN_CANCELLED,
                error=tr("已安全停止，未开始新的 Album"),
                cancelled=True,
            )

        state = run_context.state if run_context.state is not None else MemoryStateStore()
        run_context = replace(run_context, state=state)
        journal = run_context.journal if run_context.journal is not None else MemoryJournalStore()
        run_context = replace(run_context, journal=journal)

        batches: list[UploadBatchResult] = []
        deferred_items: list[MediaItem] = []
        failed_items: list[MediaItem] = []
        scanned_items: tuple[MediaItem, ...] = ()
        errors: list[str] = []
        ambiguous = False
        cancelled = False
        confirmed_count = 0
        recovered_items = []
        confirmed_recovery_failed = False
        retry_policy = run_context.metadata.get("album_retry", AlbumRetryPolicy())
        send_policy = run_context.metadata.get("queue_send_policy")
        reserve_tail_attempt = (retry_policy.enabled and send_policy is not None
                                and send_policy.error_policy == "skip_and_retry")
        paused = False
        tail = []
        delayed_failures = {}

        def record_batch(batch, prep=None, *, failed=()):
            batches.append(batch)
            deferred = ()
            if prep is not None:
                failed = (*prep.extra_failed_items, *prep.preflight_failed, *prep.build_failed, *failed)
                deferred = (*prep.plan_deferred, *prep.build_deferred)
            self._emit(sink, AlbumSettledEvent(batch, tuple(failed), deferred))

        def should_pause(*, unknown=False):
            return send_policy is not None and send_policy.pauses_for(unknown=unknown)

        try:
            _check_cancel(token)
            scan_result = run_context.scan_result
            if scan_result is None:
                scan_result = _call_supported(
                    getattr(strategy, "scan"),
                    (run_context.source_root,),
                    cancel_token=token,
                    event_sink=sink,
                    context=run_context,
                )
            if not isinstance(scan_result, ScanResult):
                raise TypeError(tr("MediaStrategy.scan() 必须返回 ScanResult"))
            scanned_items = tuple(scan_result.items)
            self._emit(
                sink,
                ProgressEvent(
                    kind=kind,
                    phase="scan",
                    completed=len(scanned_items),
                    total=len(scanned_items),
                    message=tr("扫描完成"),
                ),
            )
            for message in scan_result.warnings:
                self._log(sink, "WARNING", str(message))
            if scan_result.errors:
                errors.extend(str(message) for message in scan_result.errors)
                for message in scan_result.errors:
                    self._log(sink, "ERROR", str(message))
            if scan_result.cancelled:
                return UploadRunResult(
                    RUN_CANCELLED,
                    error=tr("扫描已取消"),
                    scanned_items=scanned_items,
                    cancelled=True,
                )
            _check_cancel(token)
            if _stop_after_current_requested(token):
                return UploadRunResult(
                    RUN_CANCELLED,
                    error=tr("已安全停止，未开始新的 Album"),
                    scanned_items=scanned_items,
                    cancelled=True,
                )
            raw_plans = run_context.plans
            if raw_plans is None:
                raw_plans = _call_supported(
                    getattr(strategy, "build_plans"),
                    (scan_result,),
                    target=run_context.target,
                    state=state,
                    context=run_context,
                )
            candidates = []
            candidate_bytes = []
            pending_total = 0
            for plan in raw_plans:
                _check_cancel(token)
                pending = tuple(item for item in plan.pending_items if not self._state_completed(state, item))
                if pending:
                    pending_total += 1
                    candidates.append(plan)
                    candidate_bytes.append(sum(max(0, item.snapshot.size) for item in pending))
                elif plan.pending_items:
                    # A fully checkpointed Album can still carry a protected
                    # journal record from an interrupted finalization.
                    try:
                        unresolved = self._journal_call(journal, "unresolved", kind, plan.key, target=run_context.target)
                    except Exception:
                        unresolved = True
                    if unresolved:
                        candidates.append(plan)
                        candidate_bytes.append(0)
            plans = tuple(candidates)
            run_context = replace(run_context, metadata={**run_context.metadata, "pending_plan_total": pending_total})
            if _stop_after_current_requested(token):
                return UploadRunResult(
                    RUN_CANCELLED,
                    error=tr("已安全停止，未开始新的 Album"),
                    scanned_items=scanned_items,
                    cancelled=True,
                )
        except Exception as error:
            if _is_cancel_error(error, token):
                return UploadRunResult(
                    RUN_CANCELLED,
                    error=str(error) or tr("上传已取消"),
                    scanned_items=scanned_items,
                    cancelled=True,
                )
            return UploadRunResult(
                RUN_FAILED,
                error=str(error),
                scanned_items=scanned_items,
            )

        prefetch_enabled = (
            self.prefetch_next
            if self.prefetch_next is not None
            else bool(run_context.metadata.get("prefetch_next", False))
        )
        def prepare_album(plan, context):
            repaired = []
            prepared = self._prepare_plan(
                strategy, plan, context, state, journal, context.cancel_token, context.event_sink, kind,
                repaired,
            )
            prepared.recovered_items = tuple(repaired)
            return prepared

        prefetch = AlbumPrefetch(
            run_context, plans, candidate_bytes, enabled=prefetch_enabled,
            prepare=prepare_album, discard=self._cancel_prefetch,
        )
        run_context = prefetch.context
        active_prep = None

        try:
            primary = ((index, plan, False) for index, plan in enumerate(plans))
            for plan_index, initial_plan, tail_retry in chain(primary, tail):
                plan = initial_plan
                if active_prep is not None and active_prep.remote_album is not None:
                    active_prep.remote_album.close()
                active_prep = None
                prefetch.release()
                if _stop_after_current_requested(token) or _is_cancel_requested(token):
                    cancelled = True
                    break

                if tail_retry:
                    previous, _, _, retry_at = delayed_failures[initial_plan.key]
                    while (remaining := retry_at - time.monotonic()) > 0:
                        self._emit(sink, AlbumAttemptEvent(
                            plan_index + 1, initial_plan.key, retry_policy.max_attempts,
                            retry_policy.max_attempts, previous.error, math.ceil(remaining),
                        ))
                        if not cancelable_sleep(min(1.0, remaining), cancel_token=lambda: (
                            _is_cancel_requested(token) or _stop_after_current_requested(token)
                        )):
                            cancelled = True
                            break
                    if cancelled:
                        break

                prefetch_future = prefetch.next_future(plan_index, plan, tail_retry=tail_retry)
                if prefetch_future is None:
                    cancelled = True
                    break
                try:
                    prep = prefetch_future.result()
                except Exception as exc:
                    message = tr('Album {0} 预加载异常：{1}').format(plan.key, exc)
                    errors.append(message)
                    failed = tuple(getattr(plan, "pending_items", ()))
                    record_batch(
                        UploadBatchResult(plan.key, BatchStatus.FAILED, error=message, failure_stage="pre_submit"),
                        failed=failed,
                    )
                    failed_items.extend(failed)
                    if (paused := should_pause()):
                        break
                    continue

                plan = prep.plan
                active_prep = prep
                recovered_items.extend(prep.recovered_items)
                errors.extend(prep.errors)
                failed_items.extend(prep.extra_failed_items)
                failed_items.extend(prep.preflight_failed)
                failed_items.extend(prep.build_failed)
                deferred_items.extend(prep.plan_deferred)
                deferred_items.extend(prep.build_deferred)

                if prep.ambiguous:
                    ambiguous = True
                if prep.confirmed_recovery_failed:
                    confirmed_recovery_failed = True

                if prep.cancelled:
                    cancelled = True
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, prep.effective_plan, run_context, errors,
                    )
                    break

                if prep.batch_result is not None:
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, prep.effective_plan, run_context, errors,
                    )
                    record_batch(prep.batch_result, prep)
                    if prep.confirmed_recovery_failed and (paused := should_pause(unknown=True)):
                        break
                    if (prep.batch_result.status is BatchStatus.FAILED
                            and prep.pause_on_failure and (paused := should_pause())):
                        break
                    if prep.batch_result.status in {BatchStatus.PREPARED, BatchStatus.SUBMITTED, BatchStatus.UNKNOWN}:
                        if (paused := should_pause(unknown=True)):
                            break
                    continue

                if prep.incomplete_deferred:
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, prep.effective_plan, run_context, errors,
                    )
                    if prep.ambiguous and (paused := should_pause(unknown=True)):
                        break
                    if (paused := should_pause()):
                        break
                    continue

                if prep.skipped:
                    if (prep.ambiguous or prep.confirmed_recovery_failed) and (paused := should_pause(unknown=True)):
                        break
                    continue

                effective_plan = prep.effective_plan
                send_plan = prep.send_plan
                contents = prep.contents
                ready_items = prep.ready_items
                batch_deferred = prep.batch_deferred

                if prep.ambiguous and should_pause(unknown=True):
                    paused = True
                    record_batch(UploadBatchResult(plan.key, BatchStatus.UNKNOWN, error=tr("Album 有待核对的发送记录")), prep)
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, effective_plan, run_context, errors,
                    )
                    break

                if not ready_items or send_plan is None or not contents:
                    continue

                if _stop_after_current_requested(token) or _is_cancel_requested(token):
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, effective_plan, run_context, errors,
                    )
                    cancelled = True
                    break

                if run_context.sender is None:
                    message = tr("UploadEngine 未配置 sender，未发起 Telegram 请求")
                    errors.append(f"Album {plan.key} {message}")
                    failed_items.extend(ready_items)
                    record_batch(
                        UploadBatchResult(plan.key, BatchStatus.FAILED, error=message, failure_stage="pre_submit"),
                        prep, failed=ready_items,
                    )
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, effective_plan, run_context, errors,
                    )
                    if (paused := should_pause()):
                        break
                    continue

                try:
                    observed, attempt_cancelled = self._attempts(
                        prep, run_context, plan_index + 1, retry_policy,
                        first_attempt=retry_policy.max_attempts if tail_retry else 1,
                        last_attempt=retry_policy.max_attempts - 1 if reserve_tail_attempt and not tail_retry else None,
                        previous=delayed_failures[initial_plan.key][0] if tail_retry else None,
                    )
                except SourceChanged as error:
                    deferred_items.extend(ready_items)
                    errors.append(str(error))
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, effective_plan, run_context, errors,
                    )
                    if (paused := should_pause()):
                        break
                    continue
                except _JournalProtectionError as error:
                    observed = _ObservedSend(BatchStatus.UNKNOWN, error=str(error), preserve_journal=True)
                    attempt_cancelled = _is_cancel_requested(token) or _stop_after_current_requested(token)
                cancelled = cancelled or attempt_cancelled
                if observed is None:
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, effective_plan, run_context, errors,
                    )
                    break

                if tail_retry:
                    delayed_failures.pop(initial_plan.key, None)

                if observed.status is BatchStatus.FAILED:
                    message = observed.error or tr("Album 发送失败")
                    self._log(sink, "ERROR", message)
                    stage = "request_rejected" if observed._unsubmitted_rejection() is not None else "send_failed"
                    batch = UploadBatchResult(
                        plan.key, BatchStatus.FAILED, message_ids=observed.message_ids,
                        error=message, deferred_items=batch_deferred, failure_stage=stage,
                    )
                    tail_delay = observed.album_retry_delay(
                        len(ready_items), complete_album=len(ready_items) == len(plan.items),
                    ) if reserve_tail_attempt and not tail_retry and not cancelled else None
                    if tail_delay is not None:
                        retry_at = time.monotonic() + max(tail_delay, retry_policy.delay_seconds)
                        delayed_failures[initial_plan.key] = (observed, batch, ready_items, retry_at)
                        tail.append((plan_index, initial_plan, True))
                        self._log(sink, "INFO", tr('Album {0} 已排入队尾重试').format(plan.key))
                    else:
                        failed_items.extend(ready_items)
                        errors.append(tr('Album {0} 发送失败：{1}').format(plan.key, message))
                        record_batch(batch, prep, failed=ready_items)
                    if run_context.stager is not None and effective_plan is not None:
                        try:
                            self._cleanup(run_context.stager, effective_plan, run_context, confirmed=False)
                        except Exception as cleanup_error:
                            errors.append(tr('Album {0} 暂存清理失败：{1}').format(plan.key, cleanup_error))
                    if cancelled or (paused := should_pause()):
                        break
                    continue

                try:
                    if not observed.preserve_journal and observed.status is not BatchStatus.PREPARED and (
                        observed.message_ids or observed.status is not BatchStatus.UNKNOWN
                    ):
                        self._journal_call(
                            journal,
                            "submitted",
                            kind,
                            plan.key,
                            observed.message_ids,
                            target=run_context.target,
                        )
                    if observed.status is BatchStatus.UNKNOWN and not observed.preserve_journal:
                        self._journal_call(
                            journal,
                            "update",
                            kind,
                            plan.key,
                            BatchStatus.UNKNOWN.value,
                            error=observed.error or tr("Album 发送结果无法确认"),
                            succeeded_ids=observed.succeeded_ids or None,
                            failed_ids=observed.failed_ids or None,
                            pending_ids=observed.pending_ids or None,
                            item_results=observed.item_results or None,
                            target=run_context.target,
                        )
                    elif observed.status is BatchStatus.PREPARED and not observed.preserve_journal:
                        self._journal_call(
                            journal,
                            "update",
                            kind,
                            plan.key,
                            BatchStatus.PREPARED.value,
                            error=observed.error or tr("发送器仍处于 PREPARED"),
                            target=run_context.target,
                        )
                except Exception as journal_error:
                    message = tr('Album {0} 发送日志状态不完整：{1}').format(plan.key, journal_error)
                    errors.append(message)
                    record_batch(
                        UploadBatchResult(
                            plan.key,
                            BatchStatus.UNKNOWN,
                            message_ids=observed.message_ids,
                            error=message,
                            failure_stage="unknown",
                        ),
                        prep,
                    )
                    ambiguous = True
                    if cancelled or (paused := should_pause(unknown=True)):
                        break
                    continue

                if observed.status is not BatchStatus.CONFIRMED:
                    message = observed.error or tr("Album 发送结果无法确认")
                    errors.append(tr('Album {0} 发送结果未确认：{1}').format(plan.key, message))
                    record_batch(
                        UploadBatchResult(
                            plan.key,
                            observed.status,
                            message_ids=observed.message_ids,
                            error=message,
                            failure_stage="unknown",
                        ),
                        prep,
                    )
                    ambiguous = True
                    if (paused := should_pause(unknown=True)):
                        break
                    continue

                batch, checkpoint_saved = self._persist_confirmation(prep, observed, run_context, state, journal)
                if batch.error:
                    errors.append(batch.error)
                    if batch.status is BatchStatus.UNKNOWN:
                        ambiguous = True
                    else:
                        confirmed_recovery_failed = True
                record_batch(batch, prep)
                if not checkpoint_saved:
                    if (paused := should_pause(unknown=True)):
                        break
                    continue

                self._cleanup_confirmed_media(prep, run_context, errors)
                confirmed_count += 1
                confirmed = getattr(run_context.sender, "confirmed", None)
                if callable(confirmed):
                    try:
                        confirmed(ready_items)
                    except Exception as exc:
                        self._log(sink, "WARNING", tr('无法更新 Album 进度：{0}').format(exc))
                self._emit(
                    sink,
                    ProgressEvent(
                        kind=kind,
                        phase="upload",
                        completed=confirmed_count,
                        total=pending_total,
                        path=str(ready_items[-1].path),
                        message=tr('Album {0} 已确认').format(plan.key),
                    ),
                )
                if cancelled:
                    break
                if batch.error and (paused := should_pause(unknown=True)):
                    break
        finally:
            if active_prep is not None and active_prep.remote_album is not None:
                active_prep.remote_album.close()
            prefetch.close()

        for _, batch, items, _ in delayed_failures.values():
            record_batch(batch, failed=items)
            failed_items.extend(items)
            errors.append(tr('Album {0} 发送失败：{1}').format(batch.album_key, batch.error))

        if cancelled:
            return UploadRunResult(
                RUN_UNKNOWN if ambiguous else RUN_CANCELLED,
                batches=tuple(batches),
                error="；".join(errors) or tr("上传已取消"),
                deferred_items=tuple(deferred_items),
                failed_items=tuple(failed_items),
                scanned_items=scanned_items,
                cancelled=True,
                confirmed_before_run=tuple(recovered_items),
            )

        status = self._final_status(ambiguous, confirmed_recovery_failed, confirmed_count,
                                    deferred_items, errors, failed_items)
        return UploadRunResult(
            status,
            paused=paused,
            batches=tuple(batches),
            error="；".join(errors) if errors else None,
            deferred_items=tuple(deferred_items),
            failed_items=tuple(failed_items),
            scanned_items=scanned_items,
            cancelled=False,
            confirmed_before_run=tuple(recovered_items),
        )


__all__ = [
    "JournalStore",
    "MemoryJournalStore",
    "MemoryStateStore",
    "RUN_CANCELLED",
    "RUN_COMPLETED",
    "RUN_FAILED",
    "RUN_PARTIAL",
    "RUN_UNKNOWN",
    "Sender",
    "StateStore",
    "Stager",
    "UploadCancelled",
    "UploadEngine",
]
