"""Bounded preparation scheduling that preserves Album order and byte reservations."""

from __future__ import annotations

from ..i18n import tr

from concurrent.futures import wait
from dataclasses import replace
import threading
from typing import Any

from ..contracts import CancelToken, EventSink
from ..core.concurrency import CancellationRequested, UploadPreparationExecutor
from ..core.filesystem import io_worker_count
from ..core.models import ProgressEvent


def _is_cancel_requested(token: CancelToken) -> bool:
    checker = getattr(token, "is_cancelled", None)
    if callable(checker):
        return bool(checker())
    return bool(getattr(token, "cancelled", False))


def _stop_after_current_requested(token: CancelToken) -> bool:
    """Return whether the caller requested a cooperative Album-boundary stop."""

    checker = getattr(token, "stop_after_current", None)
    if callable(checker):
        return bool(checker())
    return bool(getattr(token, "stop_after_current_requested", False))


class _PrefetchEventSink:
    """Keep speculative and cancelled preparation from overwriting live progress."""

    def __init__(self, target_sink: EventSink | None, token: CancelToken, *, show_progress: bool):
        self.target_sink = target_sink
        self.token = token
        self.show_progress = show_progress

    def emit(self, event: Any) -> None:
        if self.token.is_cancelled() or (not self.show_progress and isinstance(event, ProgressEvent)):
            return
        if self.target_sink is not None:
            emit = getattr(self.target_sink, "emit", None)
            if callable(emit):
                try:
                    emit(event)
                except Exception:
                    pass


class _PrefetchCancelToken:
    """Cancel background preparation on either run cancellation or safe stop."""

    def __init__(self, parent: CancelToken | None):
        self.parent = parent
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def event(self):
        return self

    def is_set(self) -> bool:
        return self.is_cancelled()

    def is_cancelled(self) -> bool:
        return (
            self._cancelled.is_set()
            or _is_cancel_requested(self.parent)
            or _stop_after_current_requested(self.parent)
        )

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise CancellationRequested(tr("后台预取已取消"))



class AlbumPrefetch:
    def __init__(self, context, plans, sizes, *, enabled, prepare, discard):
        self.plans = plans
        self.sizes = sizes
        self.enabled = enabled
        self.prepare = prepare
        self.discard = discard
        self.token = context.cancel_token
        self.slots = max(1, int(context.metadata.get("prefetch_slots", 3)))
        self.byte_limit = max(1, int(context.metadata.get("prefetch_max_bytes", 8 * 1024 ** 3)))
        workers = io_worker_count(
            context.source_root, local=context.metadata.get("io_workers_local", 4),
            network=context.metadata.get("io_workers_network", 2),
        )
        self.io_executor = UploadPreparationExecutor(workers, "tdlib-media-io")
        self.context = replace(context, metadata={**context.metadata, "io_executor": self.io_executor})
        self.executor = UploadPreparationExecutor(self.slots if enabled else 1, "tdlib-prepare")
        self.budget = context.metadata.get("disk_budget")
        self.depth = self.slots
        self.pending = {}
        self.reserved_bytes = 0
        self.next_index = 0
        self.consumed_index = None

    def _stopped(self):
        return _is_cancel_requested(self.token) or _stop_after_current_requested(self.token)

    def _schedule(self, index, plan, amount, *, show_progress):
        token = _PrefetchCancelToken(self.token)
        sink = _PrefetchEventSink(self.context.event_sink, token, show_progress=show_progress)
        context = replace(self.context, cancel_token=token, event_sink=sink)
        future = self.executor.submit(self.prepare, plan, context)
        self.pending[index] = (future, token, amount)
        self.reserved_bytes += amount
        return future

    def _refill(self):
        if not self.enabled:
            return
        while self.next_index < len(self.plans) and len(self.pending) < self.slots and not self._stopped():
            index = self.next_index
            amount = self.sizes[index]
            if self.reserved_bytes + amount > self.byte_limit:
                return
            if self.budget and (len(self.pending) >= self.depth or not self.budget.reserve(index, self.plans[index])):
                return
            self._schedule(index, self.plans[index], amount, show_progress=index == 0)
            self.next_index += 1

    def next_future(self, index, plan, *, tail_retry):
        if not tail_retry:
            self._refill()
        slot = None if tail_retry else self.pending.get(index)
        if slot is None:
            # Oversized Albums prepare only when active, outside the speculative buffer.
            if not tail_retry:
                self.next_index = index + 1
            if self.budget:
                from ..i18n import label
                from time import sleep
                while not self.budget.reserve(index, plan):
                    self.budget.report(label("可用空间不足，30 秒后重试，可安全停止",
                                             "Low disk space. Retrying in 30 s. Safe stop is available."))
                    for _ in range(120):
                        if self._stopped():
                            return None
                        sleep(0.25)
            future = self._schedule(index, plan, 0, show_progress=True)
        else:
            future = slot[0]
            if self.budget:
                # A ready backlog indicates that preparation is outrunning transmission.
                if future.done() and len(self.pending) > 1:
                    self.depth = max(2, self.depth - 1)
                else:
                    self.depth = min(self.slots, self.depth + 1)
        while not future.done() and not self._stopped():
            wait((future,), timeout=0.05)
        if self._stopped():
            return None
        self.consumed_index = index
        return future

    def release(self):
        if self.consumed_index is not None:
            if self.budget:
                self.budget.release(self.consumed_index)
            self.reserved_bytes -= self.pending.pop(self.consumed_index)[2]
            self.consumed_index = None

    def close(self):
        unfinished = []
        for index, (future, token, _) in self.pending.items():
            if index != self.consumed_index:
                self.discard(future, token, self.context)
                if not future.done():
                    unfinished.append(future)
        if unfinished and not _is_cancel_requested(self.token):
            wait(unfinished, timeout=1.0)
        if self.budget:
            for index, (future, _, _) in self.pending.items():
                future.add_done_callback(lambda _, key=index: self.budget.release(key))
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.io_executor.shutdown(wait=False, cancel_futures=True)
