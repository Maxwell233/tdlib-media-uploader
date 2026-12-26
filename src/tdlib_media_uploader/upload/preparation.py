"""Preserve album boundaries while resolving protection, preflight and staging."""
from __future__ import annotations

from ..i18n import tr

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ..contracts import CancelToken, EventSink, UploadContext
from ..core.compat import call_supported as _call_supported
from ..core.concurrency import CancellationRequested
from ..core.filesystem import stable_path
from ..core.models import (
    AlbumPlan,
    BatchStatus,
    ContentBuildResult,
    MediaItem,
    UploadBatchResult,
)
from .operations import UploadOperations, _check_cancel, _is_cancel_error, _item_payload
from .planner import restrict_plan, validate_plan
from .prefetch import _is_cancel_requested, _stop_after_current_requested
from .preflight import preflight_plan
from .prepared_media import PreparedMedia, SourceChanged, capture_prepared_media
from .stores import _item_key


def _strict_sequential(context: UploadContext | None) -> bool:
    if context is None or not isinstance(context.metadata, Mapping):
        return False
    send_policy = context.metadata.get("queue_send_policy")
    if send_policy is None:
        return False
    flag = getattr(send_policy, "is_strict_sequential", None)
    if flag is not None:
        return bool(flag)
    return str(getattr(send_policy, "error_policy", "") or "").strip().lower() == "pause_on_error"


@dataclass(slots=True)
class _PreparedBatch:
    plan: AlbumPlan
    recovered_items: tuple[MediaItem, ...] = ()
    effective_plan: AlbumPlan | None = None
    send_plan: AlbumPlan | None = None
    contents: Sequence[Mapping[str, Any]] = ()
    ready_items: tuple[MediaItem, ...] = ()
    batch_deferred: tuple[MediaItem, ...] = ()
    plan_deferred: tuple[MediaItem, ...] = ()
    build_deferred: tuple[MediaItem, ...] = ()
    build_failed: tuple[MediaItem, ...] = ()
    preflight_failed: tuple[MediaItem, ...] = ()
    preflight_deferred: tuple[MediaItem, ...] = ()
    extra_failed_items: tuple[MediaItem, ...] = ()
    errors: list[str] = field(default_factory=list)
    skipped: bool = False
    incomplete_deferred: bool = False
    cancelled: bool = False
    ambiguous: bool = False
    confirmed_recovery_failed: bool = False
    batch_result: UploadBatchResult | None = None
    pause_on_failure: bool = True
    managed_processed_paths: tuple[Path, ...] = ()
    prepared_media: PreparedMedia | None = None
    remote_album: Any = None




class AlbumPreparation(UploadOperations):
    @staticmethod
    def _normalize_content_result(
        value: Any,
        plan: AlbumPlan,
    ) -> tuple[
        tuple[Mapping[str, Any], ...],
        tuple[MediaItem, ...],
        tuple[MediaItem, ...],
        tuple[MediaItem, ...],
        tuple[MediaItem, ...],
        tuple[str, ...],
    ]:
        """Normalize plain strategy output or an item-aware build result."""

        if isinstance(value, ContentBuildResult):
            contents = tuple(value.contents)
            deferred = tuple(value.deferred_items)
            failed = tuple(value.failed_items)
            size_limited = tuple(value.size_limited_items)
            explicit_ready = value.ready_items
            if explicit_ready is None:
                excluded = {_item_key(item) for item in (*deferred, *failed)}
                ready = tuple(
                    item for item in plan.pending_items if _item_key(item) not in excluded
                )
            else:
                ready = tuple(explicit_ready)
            errors = tuple(str(error) for error in value.errors if str(error))
        else:
            contents = tuple(value)
            ready = tuple(plan.pending_items)
            deferred = ()
            failed = ()
            size_limited = ()
            errors = ()

        pending_keys = [_item_key(item) for item in plan.pending_items]
        pending_set = set(pending_keys)
        if len(pending_set) != len(pending_keys):
            raise ValueError(tr("Album 待上传项 identity 重复"))

        def validate_partition(name: str, items: Sequence[MediaItem]) -> tuple[MediaItem, ...]:
            normalized = tuple(items)
            keys = [_item_key(item) for item in normalized]
            if len(set(keys)) != len(keys):
                raise ValueError(tr('内容构建结果的 {0} identity 重复').format(name))
            unknown = set(keys) - pending_set
            if unknown:
                raise ValueError(tr('内容构建结果的 {0} 包含不属于当前 Album 的项').format(name))
            return normalized

        ready = validate_partition("ready_items", ready)
        deferred = validate_partition("deferred_items", deferred)
        failed = validate_partition("failed_items", failed)
        ready_keys = {_item_key(item) for item in ready}
        deferred_keys = {_item_key(item) for item in deferred}
        failed_keys = {_item_key(item) for item in failed}
        size_limited_keys = {_item_key(item) for item in size_limited}
        if len(size_limited_keys) != len(size_limited) or not size_limited_keys <= failed_keys:
            raise ValueError(tr("内容构建结果的 size_limited_items 必须是 failed_items 的子集"))
        if ready_keys & deferred_keys or ready_keys & failed_keys or deferred_keys & failed_keys:
            raise ValueError(tr("内容构建结果的 item outcome 不能重叠"))
        if ready_keys | deferred_keys | failed_keys != pending_set:
            raise ValueError(tr("内容构建结果没有覆盖全部 Album 待上传项"))
        if len(contents) != len(ready):
            raise ValueError(tr("策略生成的 Telegram 内容数量必须与 ready_items 数量一致"))
        return contents, ready, deferred, failed, size_limited, errors

    def _resolve_protection(self, plan, run_context, state, journal, sink, kind, recovered_items):
        """Resolve durable guards before media preparation or any new send."""
        plan_deferred: tuple[MediaItem, ...] = ()
        protected_items: tuple[MediaItem, ...] = ()
        try:
            validate_plan(plan)
            try:
                unresolved = self._journal_call(
                    journal,
                    "unresolved",
                    kind,
                    plan.key,
                    target=run_context.target,
                )
            except Exception as journal_error:
                message = (
                    tr('Album {0} 上传日志读取失败：{1}；为避免重复上传已阻止自动重试').format(plan.key, journal_error)
                )
                self._log(sink, "ERROR", message)
                return _PreparedBatch(
                    plan=plan,
                    ambiguous=True,
                    errors=[message],
                    batch_result=UploadBatchResult(plan.key, BatchStatus.UNKNOWN, error=message),
                )
            overlap_check = getattr(journal, "unresolved_for_items", None)
            if unresolved is None and callable(overlap_check):
                unresolved = overlap_check(
                    kind,
                    [_item_payload(item) for item in plan.pending_items],
                    target=run_context.target,
                )
            if unresolved is not None and unresolved.get("reconciled") and callable(overlap_check):
                protected_items = tuple(item for item in plan.pending_items
                                        if overlap_check(kind, [_item_payload(item)],
                                                         target=run_context.target) is not None)
                protected_keys = {_item_key(item) for item in protected_items}
                retryable = tuple(item for item in plan.pending_items
                                  if _item_key(item) not in protected_keys
                                  and not self._state_completed(state, item))
                if retryable:
                    # The old Album key still guards its pending members. Use
                    # a stable attempt key for only the released source snapshots.
                    suffix = hashlib.sha256(repr(tuple(_item_key(item) for item in retryable)).encode()).hexdigest()[:16]
                    plan = replace(restrict_plan(plan, retryable), key=f"{plan.key}:retry:{suffix}")
                    plan_deferred = protected_items
                    unresolved = self._journal_call(journal, "unresolved", kind, plan.key,
                                                    target=run_context.target)
            while unresolved is not None:
                protected_key = str(unresolved.get("album_key") or plan.key)
                status = str(unresolved.get("status", BatchStatus.UNKNOWN.value)).upper()
                if status == BatchStatus.CONFIRMED.value:
                    from .reconciliation import ReconciliationService

                    try:
                        recorded_root = ReconciliationService._resolve_record_source_root(
                            unresolved, require_explicit=False,
                        )
                        from ..core.upload_journal import _record_target
                        if recorded_root is None or not _record_target(unresolved):
                            message = tr("已确认记录缺少目标或来源目录，请在未确认上传中人工核对")
                            return _PreparedBatch(
                                plan=plan, ambiguous=True, errors=[message],
                                batch_result=UploadBatchResult(plan.key, BatchStatus.UNKNOWN, error=message),
                            )
                        if unresolved.get("kind",kind) != kind:
                            from ..i18n import label
                            raise ValueError(label("其他上传模式的回执需要在原任务中核对",
                                                   "Review this receipt in its original upload mode"))
                        if str(recorded_root) != stable_path(run_context.source_root):
                            raise ValueError(tr("已确认的记录属于其他来源目录，请先在原目录核对上传断点"))
                        saved = set(ReconciliationService._to_snapshots(
                            ReconciliationService._snapshot_items(unresolved)
                        ))
                        repaired = ReconciliationService(journal).recover_confirmed(
                            kind,
                            protected_key,
                            target=run_context.target,
                            state=state,
                            record=unresolved,
                        )
                    except Exception as recovery_error:
                        message = tr('Album {0} CONFIRMED 断点恢复失败：{1}').format(plan.key, recovery_error)
                        self._log(sink, "ERROR", message)
                        return _PreparedBatch(
                            plan=plan,
                            confirmed_recovery_failed=True,
                            errors=[message],
                            batch_result=UploadBatchResult(
                                plan.key,
                                BatchStatus.CONFIRMED,
                                error=message,
                            ),
                        )
                    if repaired:
                        self._log(sink, "INFO", tr('Album {0} 已恢复本地断点并清理保护记录').format(plan.key))
                        recovered_items.extend(
                            item for item in plan.pending_items
                            if replace(item.snapshot, path=stable_path(item.path)) in saved
                            and item not in recovered_items
                        )
                        # A regrouped Album can cover snapshots from several
                        # journals. Repairing one leaves the others protected.
                        remaining = self._journal_call(
                            journal, "unresolved", kind, plan.key, target=run_context.target,
                        )
                        if remaining is None and callable(overlap_check):
                            remaining = overlap_check(
                                kind, [_item_payload(item) for item in plan.pending_items
                                       if item not in recovered_items and not self._state_completed(state, item)],
                                target=run_context.target,
                            )
                        if remaining != unresolved:
                            unresolved = remaining
                            continue
                message = (
                    tr('Album {0} 的发送状态为 {1}，为避免重复上传已阻止自动重试').format(protected_key, status)
                )
                self._log(sink, "WARNING", message)
                return _PreparedBatch(
                    plan=plan,
                    ambiguous=True,
                    errors=[message],
                    batch_result=UploadBatchResult(plan.key, BatchStatus.UNKNOWN, error=message),
                )
            pending = tuple(
                item for item in plan.pending_items
                if item not in recovered_items and not self._state_completed(state, item)
            )
            current_plan = restrict_plan(plan, pending)
        except Exception as error:
            message = tr('Album {0} 状态检查失败：{1}').format(getattr(plan, 'key', '<unknown>'), error)
            return _PreparedBatch(
                plan=plan,
                errors=[message],
                extra_failed_items=tuple(getattr(plan, "pending_items", ())),
                batch_result=UploadBatchResult(
                    album_key=str(getattr(plan, "key", "<unknown>")),
                    status=BatchStatus.FAILED,
                    error=message,
                    failure_stage="pre_submit",
                ),
            )

        if not current_plan.pending_items:
            return _PreparedBatch(plan=plan, skipped=True)

        return plan, current_plan, plan_deferred, protected_items

    def _prepare_plan(
        self,
        strategy: Any,
        plan: AlbumPlan,
        run_context: UploadContext,
        state: Any,
        journal: Any,
        token: CancelToken | None,
        sink: EventSink | None,
        kind: str,
        recovered_items: list[MediaItem],
    ) -> _PreparedBatch:
        # Strategy adapters may emit through context.event_sink instead of the
        # explicit event_sink argument. Keep both paths isolated for prefetch.
        run_context = replace(
            run_context,
            cancel_token=token if token is not None else run_context.cancel_token,
            event_sink=sink if sink is not None else run_context.event_sink,
        )
        if _stop_after_current_requested(token) or _is_cancel_requested(token):
            return _PreparedBatch(plan=plan, cancelled=True)

        retries = run_context.metadata.get("offline_retries",0)
        if retries:
            from .availability import wait_for_volume
            if not wait_for_volume(run_context.source_root, retries,
                                   lambda: _stop_after_current_requested(token) or _is_cancel_requested(token),
                                   lambda message: self._log(sink,"WARNING",message)):
                return _PreparedBatch(plan=plan, cancelled=True)

        selection = self._resolve_protection(plan, run_context, state, journal, sink, kind, recovered_items)
        if isinstance(selection, _PreparedBatch):
            return selection
        plan, current_plan, plan_deferred, protected_items = selection

        strict_order = _strict_sequential(run_context)
        errors: list[str] = []
        preflight_failed: tuple[MediaItem, ...] = ()
        preflight_deferred: tuple[MediaItem, ...] = ()
        checker = run_context.preflight
        if checker is not None:
            try:
                current_plan, preflight_result = preflight_plan(
                    current_plan,
                    checker,
                    context=run_context,
                    cancel_token=token,
                    event_sink=sink,
                )
            except Exception as error:
                if _is_cancel_error(error, token):
                    return _PreparedBatch(plan=plan, cancelled=True)
                message = tr('Album {0} 预检失败：{1}').format(plan.key, error)
                return _PreparedBatch(
                    plan=plan,
                    errors=[message],
                    extra_failed_items=tuple(current_plan.pending_items),
                    batch_result=UploadBatchResult(
                        plan.key, BatchStatus.FAILED, error=message, failure_stage="pre_submit",
                    ),
                )
            preflight_deferrals = preflight_result.deferred_items
            plan_deferred = tuple((*plan_deferred, *preflight_deferrals))
            preflight_deferred = plan_deferred
            preflight_failed = preflight_result.failed_items
            if preflight_result.cancelled:
                return _PreparedBatch(
                    plan=plan,
                    cancelled=True,
                    plan_deferred=plan_deferred,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                )
            failed_paths = {str(item.path) for item in preflight_failed}
            deferred_paths = {str(item.path) for item in preflight_deferrals}
            failed_reason = "; ".join(
                reason for path, reason in preflight_result.reasons if path in failed_paths
            )
            defer_reason = "; ".join(
                reason for path, reason in preflight_result.reasons if path in deferred_paths
            )
            blocking_failure = len(preflight_failed) > len(preflight_result.size_limited_items)
            if preflight_failed:
                failed_reason = failed_reason or tr("预检失败")
                action = tr("预检失败") if blocking_failure else tr("跳过超限文件")
                errors.append(f"Album {plan.key} {action}：{failed_reason}")
            if preflight_deferrals and defer_reason:
                errors.append(tr('Album {0} 预检暂缓：{1}').format(plan.key, defer_reason))
            if preflight_failed and (not current_plan.pending_items or (strict_order and blocking_failure)):
                return _PreparedBatch(
                    plan=plan,
                    errors=errors,
                    plan_deferred=plan_deferred,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                    pause_on_failure=blocking_failure or bool(plan_deferred),
                    batch_result=UploadBatchResult(
                        plan.key,
                        BatchStatus.FAILED,
                        error=failed_reason,
                        deferred_items=plan_deferred,
                        failure_stage="pre_submit",
                    ),
                )
            if not current_plan.pending_items or (strict_order and preflight_deferrals):
                return _PreparedBatch(
                    plan=plan,
                    incomplete_deferred=True,
                    errors=errors,
                    plan_deferred=plan_deferred,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                )
            if getattr(checker, "validated_file_readiness", False):
                run_context = replace(run_context, metadata={**run_context.metadata, "preflight_verified": True})

        ready_items = tuple(current_plan.pending_items)
        batch_deferred = tuple(plan_deferred)
        effective_plan = current_plan
        if run_context.stager is not None:
            try:
                effective_plan = self._stage(run_context.stager, current_plan, run_context)
            except Exception as error:
                if _is_cancel_error(error, token) or _stop_after_current_requested(token):
                    cleanup_errors = list(errors)
                    self._cleanup_unconfirmed_staging(
                        plan, run_context.stager, current_plan, run_context, cleanup_errors,
                    )
                    return _PreparedBatch(
                        plan=plan,
                        cancelled=True,
                        errors=cleanup_errors,
                        plan_deferred=plan_deferred,
                        preflight_failed=preflight_failed,
                        preflight_deferred=preflight_deferred,
                    )
                message = tr('Album {0} 暂存失败：{1}').format(plan.key, error)
                errors.append(message)
                return _PreparedBatch(
                    plan=plan,
                    errors=errors,
                    extra_failed_items=ready_items,
                    plan_deferred=plan_deferred,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                    batch_result=UploadBatchResult(
                        plan.key,
                        BatchStatus.FAILED,
                        error=message,
                        deferred_items=plan_deferred,
                        failure_stage="pre_submit",
                    ),
                )

        if (getattr(strategy, "validate_source_snapshots", False)
                and not run_context.metadata.get("preflight_verified")):
            try:
                capture_prepared_media(effective_plan.pending_items, ())
            except SourceChanged as exc:
                self._cleanup_unconfirmed_staging(
                    plan, run_context.stager, effective_plan, run_context, errors,
                )
                return _PreparedBatch(
                    plan=plan,
                    incomplete_deferred=True,
                    errors=[*errors, str(exc)],
                    plan_deferred=tuple((*plan_deferred, *effective_plan.pending_items)),
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                )
        try:
            _check_cancel(token)
            built_contents = _call_supported(
                getattr(strategy, "build_contents"),
                (effective_plan,),
                cancel_token=token,
                event_sink=sink,
                context=run_context,
            )
            (
                contents,
                ready_items,
                build_deferred,
                build_failed,
                build_size_limited,
                build_errors,
            ) = self._normalize_content_result(built_contents, effective_plan)
            batch_deferred = tuple((*plan_deferred, *build_deferred))
            blocking_failure = len(build_failed) > len(build_size_limited)
            build_action = (
                tr("跳过超限文件")
                if build_size_limited and not blocking_failure and not build_deferred
                else tr("内容构建提示")
            )
            for build_error in build_errors:
                errors.append(f"Album {plan.key} {build_action}：{build_error}")
            build_failed_stop = bool(build_failed and (not ready_items or (strict_order and blocking_failure)))
            build_deferred_stop = bool(not ready_items or (strict_order and build_deferred))
            if build_failed_stop or build_deferred_stop:
                self._cleanup_unconfirmed_staging(
                    plan, run_context.stager, effective_plan, run_context, errors,
                )
                if build_failed_stop:
                    message = "; ".join(build_errors) or tr("内容构建失败")
                    if blocking_failure or not build_errors:
                        errors.append(tr('Album {0} 内容构建失败：{1}').format(plan.key, message))
                    return _PreparedBatch(
                        plan=plan,
                        errors=errors,
                        batch_deferred=batch_deferred,
                        plan_deferred=plan_deferred,
                        build_deferred=build_deferred,
                        build_failed=build_failed,
                        preflight_failed=preflight_failed,
                        preflight_deferred=preflight_deferred,
                        pause_on_failure=blocking_failure or bool(batch_deferred),
                        batch_result=UploadBatchResult(
                            plan.key,
                            BatchStatus.FAILED,
                            error=message,
                            deferred_items=batch_deferred,
                            failure_stage="pre_submit",
                        ),
                    )
                return _PreparedBatch(
                    plan=plan,
                    incomplete_deferred=True,
                    errors=errors,
                    batch_deferred=batch_deferred,
                    plan_deferred=plan_deferred,
                    build_deferred=build_deferred,
                    build_failed=build_failed,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                )
            if not contents:
                raise ValueError(tr("不能发送空的 Telegram Album"))
        except SourceChanged as exc:
            self._cleanup_unconfirmed_staging(
                plan, run_context.stager, effective_plan, run_context, errors,
            )
            errors.append(str(exc))
            return _PreparedBatch(
                plan=plan,
                incomplete_deferred=True,
                errors=errors,
                plan_deferred=tuple((*plan_deferred, *effective_plan.pending_items)),
                preflight_failed=preflight_failed,
                preflight_deferred=preflight_deferred,
            )
        except Exception as error:
            if _is_cancel_error(error, token):
                self._cleanup_unconfirmed_staging(
                    plan, run_context.stager, effective_plan, run_context, errors,
                )
                return _PreparedBatch(plan=plan, cancelled=True, errors=errors)
            message = tr('Album {0} 内容构建失败：{1}').format(plan.key, error)
            errors.append(message)
            self._cleanup_unconfirmed_staging(
                plan, run_context.stager, effective_plan, run_context, errors,
            )
            return _PreparedBatch(
                plan=plan,
                errors=errors,
                extra_failed_items=tuple(effective_plan.pending_items),
                plan_deferred=plan_deferred,
                preflight_failed=preflight_failed,
                preflight_deferred=preflight_deferred,
                batch_result=UploadBatchResult(
                    plan.key, BatchStatus.FAILED, error=message, failure_stage="pre_submit",
                ),
            )

        if _stop_after_current_requested(token) or _is_cancel_requested(token):
            self._cleanup_unconfirmed_staging(
                plan, run_context.stager, effective_plan, run_context, errors,
            )
            return _PreparedBatch(plan=plan, cancelled=True, errors=errors)

        managed_paths: list[Path] = []
        for item, content in zip(ready_items, contents):
            if not isinstance(content, Mapping) or content.get("@type") != "inputMessageVideo":
                continue
            video = content.get("video")
            local = video.get("video") if isinstance(video, Mapping) else None
            if isinstance(local, Mapping) and local.get("@type") == "inputFileLocal":
                path = local.get("path")
                if path and stable_path(path) != stable_path(item.path):
                    managed_paths.append(Path(path))

        prepared_media = None
        if getattr(strategy, "validate_source_snapshots", False):
            try:
                prepared_media = capture_prepared_media(ready_items, contents)
            except SourceChanged as exc:
                # Defer the complete Album to preserve its caption and membership.
                self._cleanup_unconfirmed_staging(
                    plan, run_context.stager, effective_plan, run_context, errors,
                )
                errors.append(str(exc))
                deferred_all = tuple((*plan_deferred, *ready_items))
                batch_deferred_all = tuple((*deferred_all, *build_deferred))
                if preflight_failed or build_failed:
                    return _PreparedBatch(
                        plan=plan,
                        errors=errors,
                        batch_deferred=batch_deferred_all,
                        plan_deferred=deferred_all,
                        build_deferred=build_deferred,
                        build_failed=build_failed,
                        preflight_failed=preflight_failed,
                        preflight_deferred=preflight_deferred,
                        batch_result=UploadBatchResult(
                            plan.key,
                            BatchStatus.FAILED,
                            error=str(exc),
                            deferred_items=batch_deferred_all,
                            failure_stage="pre_submit",
                        ),
                    )
                return _PreparedBatch(
                    plan=plan,
                    incomplete_deferred=True,
                    errors=errors,
                    batch_deferred=batch_deferred_all,
                    plan_deferred=deferred_all,
                    build_deferred=build_deferred,
                    build_failed=build_failed,
                    preflight_failed=preflight_failed,
                    preflight_deferred=preflight_deferred,
                )

        send_plan = restrict_plan(effective_plan, ready_items)
        remote_album = None
        prepare_remote = getattr(run_context.sender, "prepare_remote", None)
        if callable(prepare_remote):
            try:
                remote_album = prepare_remote(contents, context=run_context)
            except CancellationRequested:
                return _PreparedBatch(plan=plan, effective_plan=effective_plan, cancelled=True, errors=errors)
            except Exception as error:
                self._log(sink, "WARNING", tr('Album {0} 预上传不可用：{1}').format(plan.key, error))
        return _PreparedBatch(
            plan=plan,
            effective_plan=effective_plan,
            ambiguous=bool(protected_items),
            send_plan=send_plan,
            contents=contents,
            ready_items=ready_items,
            batch_deferred=batch_deferred,
            plan_deferred=plan_deferred,
            build_deferred=build_deferred,
            build_failed=build_failed,
            preflight_failed=preflight_failed,
            preflight_deferred=preflight_deferred,
            errors=errors,
            managed_processed_paths=tuple(managed_paths),
            prepared_media=prepared_media,
            remote_album=remote_album,
        )
