# -*- coding: utf-8 -*-
"""Background worker for reading media history and writing message titles."""

from __future__ import annotations

from threading import Event

from PySide6.QtCore import QThread, Signal

from ..core.logging import write_exception
from ..telegram.titles import TitleCancelled


class CancelView:
    """Adapt a ``threading.Event`` to the token shape TDLibSessionManager expects."""

    __slots__ = ("_event",)

    def __init__(self, event: Event):
        self._event = event

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def stop_after_current(self) -> bool:
        return False


class TitleWorker(QThread):
    """Run one title read or write job on a worker thread.

    ``job(report, cancelled, token, ui)`` receives a progress callback, a
    cancellation predicate, the session-manager cancellation token and the
    TDLib client's UI bridge, and returns a result object.
    """

    progress = Signal(str)
    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal(object)

    def __init__(self, job, *, ui=None, parent=None):
        super().__init__(parent)
        self.job = job
        self.ui = ui
        self.cancel_event = Event()
        self.cancel_token = CancelView(self.cancel_event)
        self.bridge = None
        self.result = None
        self.error = ""
        self.cancelled_result: dict | None = None

    def report(self, text):
        self.progress.emit(str(text or ""))

    def request_stop(self):
        self.cancel_event.set()
        if self.ui is not None:
            try:
                self.ui.request_immediate_stop()
            except Exception:
                pass
        if self.bridge is not None:
            try:
                self.bridge.answer("")
            except Exception:
                pass

    def run(self):
        try:
            result = self.job(self.report, self.cancel_event.is_set, self.cancel_token, self.ui)
        except TitleCancelled as exc:
            self.cancelled_result = {
                "message": str(exc) or "已取消",
                "result": dict(exc.result) if isinstance(exc.result, dict) else None,
            }
            self.cancelled.emit(self.cancelled_result)
            return
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            write_exception("标题编辑任务失败", exc, source="titles")
            self.failed.emit(self.error)
            return
        self.result = result
        self.completed.emit(result)


__all__ = ["CancelView", "TitleWorker"]
