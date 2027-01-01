# -*- coding: utf-8 -*-
"""Generic QThread worker for review settlement jobs (keeps GUI responsive)."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..core.logging import write_exception


class ReviewTaskWorker(QThread):
    """Run ``job()`` off the GUI thread and emit ``done(result)`` or ``failed(str)``."""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, job, *, parent=None):
        super().__init__(parent)
        self.job = job
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.job()
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc) or type(exc).__name__
            write_exception("核对/重发后台处理失败", exc, source="review")
            self.failed.emit(self.error)
            return
        self.done.emit(self.result)


__all__ = ["ReviewTaskWorker"]
