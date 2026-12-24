"""Pure preflight decisions for the generic upload lifecycle."""

from __future__ import annotations

from ..i18n import tr

from dataclasses import dataclass
from enum import Enum
import inspect
from collections.abc import Mapping
from typing import Any, Callable, Iterable

from ..contracts import CancelToken, EventSink, UploadContext
from ..core.concurrency import ContextExecutor, ordered_bounded_map
from ..core.filesystem import io_worker_count
from ..core.models import AlbumPlan, MediaItem, ProgressEvent
from ..core.readiness import FileReadinessError, readiness_category
from .planner import restrict_plan, validate_plan


class PreflightStatus(str, Enum):
    """The non-transport outcomes for one source item."""

    READY = "READY"
    DEFERRED = "DEFERRED"
    FAILED = "FAILED"
    SIZE_LIMIT = "SIZE_LIMIT"


@dataclass(frozen=True, slots=True)
class PreflightDecision:
    """A checker decision that cannot be confused with a send state."""

    status: PreflightStatus
    reason: str = ""

    @classmethod
    def ready(cls, reason: str = "") -> "PreflightDecision":
        return cls(PreflightStatus.READY, str(reason))

    @classmethod
    def deferred(cls, reason: str = "") -> "PreflightDecision":
        return cls(PreflightStatus.DEFERRED, str(reason))

    @classmethod
    def failed(cls, reason: str = "") -> "PreflightDecision":
        return cls(PreflightStatus.FAILED, str(reason))


@dataclass(frozen=True, slots=True)
class PreflightResult:
    """Partition of the exact input sequence without changing its order."""

    original_items: tuple[MediaItem, ...]
    ready_items: tuple[MediaItem, ...] = ()
    deferred_items: tuple[MediaItem, ...] = ()
    failed_items: tuple[MediaItem, ...] = ()
    reasons: tuple[tuple[str, str], ...] = ()
    cancelled: bool = False
    size_limited_items: tuple[MediaItem, ...] = ()  # Subset of failed_items.


def _is_cancelled(token: CancelToken | None) -> bool:
    if token is None:
        return False
    checker = getattr(token, "is_cancelled", None)
    if callable(checker):
        return bool(checker())
    return bool(getattr(token, "cancelled", False))


def _looks_cancelled(error: BaseException) -> bool:
    return bool(getattr(error, "cancelled", False)) or isinstance(error, (KeyboardInterrupt,))


def _raise_if_cancelled(token: CancelToken | None) -> None:
    if token is None:
        return
    raiser = getattr(token, "raise_if_cancelled", None)
    if callable(raiser):
        raiser()
    elif _is_cancelled(token):
        raise RuntimeError(tr("预检已取消"))


def _call_checker(
    checker: Callable[..., Any] | Any,
    item: MediaItem,
    context: UploadContext | None,
) -> Any:
    target = getattr(checker, "check", checker)
    if not callable(target):
        raise TypeError(tr("预检器必须是可调用对象或提供 check() 方法"))
    try:
        signature = inspect.signature(target)
    except (TypeError, ValueError):
        return target(item, context=context) if context is not None else target(item)

    parameters = signature.parameters
    accepts_context = "context" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    if accepts_context:
        return target(item, context=context)
    return target(item)


def _normalize_decision(value: Any) -> PreflightDecision:
    if isinstance(value, PreflightDecision):
        return value
    if isinstance(value, bool):
        return PreflightDecision.ready() if value else PreflightDecision.deferred()
    if value is None:
        return PreflightDecision.ready()

    raw_status: Any = None
    reason: Any = ""
    if isinstance(value, Mapping):
        raw_status = value.get("status", value.get("decision", value.get("ready")))
        reason = value.get("reason", value.get("message", ""))
        if raw_status is True:
            raw_status = PreflightStatus.READY
        elif raw_status is False:
            raw_status = PreflightStatus.DEFERRED
    else:
        raw_status = getattr(value, "status", None)
        reason = getattr(value, "reason", getattr(value, "message", ""))

    if isinstance(raw_status, PreflightStatus):
        return PreflightDecision(raw_status, str(reason or ""))
    normalized = str(raw_status or PreflightStatus.READY.value).strip().upper()
    aliases = {
        "OK": PreflightStatus.READY,
        "READY": PreflightStatus.READY,
        "DEFER": PreflightStatus.DEFERRED,
        "DEFERRED": PreflightStatus.DEFERRED,
        "CHANGED": PreflightStatus.DEFERRED,
        "SKIP": PreflightStatus.DEFERRED,
        "FAILED": PreflightStatus.FAILED,
        "FAIL": PreflightStatus.FAILED,
        "SIZE_LIMIT": PreflightStatus.SIZE_LIMIT,
    }
    try:
        status = aliases[normalized]
    except KeyError as exc:
        raise ValueError(tr('未知预检状态：{0}').format(raw_status)) from exc
    return PreflightDecision(status, str(reason or ""))


def _exception_decision(error: BaseException) -> PreflightDecision:
    if isinstance(error, FileReadinessError):
        if readiness_category(error.readiness) == "deferred":
            return PreflightDecision.deferred(str(error))
        return PreflightDecision.failed(str(error))
    if isinstance(error, (OSError, TimeoutError)):
        return PreflightDecision.deferred(str(error))
    return PreflightDecision.failed(str(error))


def _emit(
    event_sink: EventSink | None,
    event: ProgressEvent,
) -> None:
    emit = getattr(event_sink, "emit", None) if event_sink is not None else None
    if callable(emit):
        try:
            emit(event)
        except Exception:
            # Telemetry must not change a source decision.
            pass


def preflight_items(
    items: Iterable[MediaItem],
    checker: Callable[..., Any] | Any,
    *,
    context: UploadContext | None = None,
    cancel_token: CancelToken | None = None,
    event_sink: EventSink | None = None,
    kind: str = "",
) -> PreflightResult:
    """Classify items while preserving the strategy's original order."""

    original = tuple(items)
    ready: list[MediaItem] = []
    deferred: list[MediaItem] = []
    failed: list[MediaItem] = []
    size_limited: list[MediaItem] = []
    reasons: list[tuple[str, str]] = []
    total = len(original)

    batch = None
    batch_checker = getattr(checker, "check_many", None)
    if callable(batch_checker) and original:
        try:
            _raise_if_cancelled(cancel_token)
            batch = tuple(batch_checker(original, context=context))
            if len(batch) != total:
                raise ValueError(tr("批量预检结果数量与输入不一致"))
        except BaseException as error:
            if _looks_cancelled(error) or _is_cancelled(cancel_token):
                return PreflightResult(original, cancelled=True)
            decision = _exception_decision(error)
            batch = tuple(decision for _ in original)

    def decide(item):
        try:
            _raise_if_cancelled(cancel_token)
            return _normalize_decision(_call_checker(checker, item, context))
        except BaseException as error:
            if _looks_cancelled(error) or _is_cancelled(cancel_token):
                raise
            return _exception_decision(error)

    def decisions():
        if batch is not None:
            for value in batch:
                try:
                    yield _normalize_decision(value)
                except (ValueError, TypeError) as error:
                    yield PreflightDecision.failed(str(error))
            return
        if not original:
            return
        metadata = context.metadata if context is not None else {}
        executor = metadata.get("io_executor")
        count = min(total, io_worker_count(
            original[0].source_root, local=metadata.get("io_workers_local", 4),
            network=metadata.get("io_workers_network", 2),
        ))
        if executor is not None:
            yield from ordered_bounded_map(executor, original, decide, count, cancel_token=cancel_token)
        elif total == 1:
            yield decide(original[0])
        else:
            with ContextExecutor(max_workers=count, thread_name_prefix="tdlib-preflight") as pool:
                yield from ordered_bounded_map(pool, original, decide, count, cancel_token=cancel_token)

    cancelled = False
    try:
        for completed, (item, decision) in enumerate(zip(original, decisions(), strict=True), start=1):
            _raise_if_cancelled(cancel_token)
            if decision.status is PreflightStatus.READY:
                ready.append(item)
            elif decision.status is PreflightStatus.DEFERRED:
                deferred.append(item)
            else:
                failed.append(item)
                if decision.status is PreflightStatus.SIZE_LIMIT:
                    size_limited.append(item)
            if decision.reason:
                reasons.append((str(item.path), decision.reason))
            _emit(
                event_sink,
                ProgressEvent(kind=str(kind), phase="preflight", completed=completed,
                              total=total, path=str(item.path), message=decision.reason),
            )
    except BaseException as error:
        if not (_looks_cancelled(error) or _is_cancelled(cancel_token)):
            raise
        cancelled = True

    return PreflightResult(
        original,
        tuple(ready),
        tuple(deferred),
        tuple(failed),
        tuple(reasons),
        cancelled=cancelled,
        size_limited_items=tuple(size_limited),
    )


def preflight_plan(
    plan: AlbumPlan,
    checker: Callable[..., Any] | Any,
    *,
    context: UploadContext | None = None,
    cancel_token: CancelToken | None = None,
    event_sink: EventSink | None = None,
) -> tuple[AlbumPlan, PreflightResult]:
    """Preflight only pending items and retain the full Album boundary."""

    validate_plan(plan)
    result = preflight_items(
        plan.pending_items,
        checker,
        context=context,
        cancel_token=cancel_token,
        event_sink=event_sink,
        kind=plan.kind,
    )
    return restrict_plan(plan, result.ready_items), result


__all__ = [
    "PreflightDecision",
    "PreflightResult",
    "PreflightStatus",
    "preflight_items",
    "preflight_plan",
]
