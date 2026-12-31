# -*- coding: utf-8 -*-
"""Worker thread for message forward / list scanning jobs."""

from __future__ import annotations

from threading import Event

from PySide6.QtCore import QThread, Signal

from ..core.logging import write_exception
from ..telegram.message_forward import ForwardCancelled, ForwardPaused
from .toc_worker import CancelView


class ForwardWorker(QThread):
    """Run ``job(report, cancelled, token, ui)`` off the GUI thread."""

    progress = Signal(str)
    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal(object)
    paused = Signal(object)

    def __init__(self, job, *, ui=None, parent=None):
        super().__init__(parent)
        self.job = job
        self.ui = ui
        self.cancel_event = Event()
        self.pause_event = Event()
        self.cancel_token = CancelView(self.cancel_event)
        self.bridge = None
        self.result = None
        self.error = ""

    def report(self, text):
        self.progress.emit(str(text or ""))

    def request_pause(self):
        """Finish the current batch, then pause between batches."""
        self.pause_event.set()

    def request_stop(self):
        self.cancel_event.set()
        if self.ui is not None:
            try:
                self.ui.request_immediate_stop()
            except Exception:  # noqa: BLE001
                pass
        if self.bridge is not None:
            try:
                self.bridge.answer("")
            except Exception:  # noqa: BLE001
                pass

    def run(self):
        try:
            result = self.job(self.report, self.cancel_event.is_set, self.cancel_token, self.ui)
        except ForwardPaused as exc:
            self.paused.emit({"message": str(exc) or "已暂停转发"})
            return
        except ForwardCancelled as exc:
            self.cancelled.emit({"message": str(exc) or "已取消"})
            return
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            write_exception("消息转发任务失败", exc, source="forward")
            self.failed.emit(self.error)
            return
        self.result = result
        self.completed.emit(result)


__all__ = ["ForwardWorker"]
