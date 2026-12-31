"""Coordinate uploads and background recovery from the GUI thread."""

from ..i18n import tr

from copy import deepcopy

from PySide6.QtCore import QObject, Qt, Signal, QTimer

from ..core.models import UploadRunResult
from ..core.filesystem import stable_path
from ..upload.queue import TaskStatus
from ..upload.queue_store import UploadQueue
from .workers import QueueRecoveryResult, QueueRecoveryWorker


class QueueController(QObject):
    changed = Signal()
    error = Signal(str)
    launched = Signal(object, object)
    ended = Signal(object)
    skipped = Signal(object)
    recovery_progress = Signal(str, bool)
    recovery_finished = Signal(object)

    def __init__(self, store: UploadQueue, make_worker, can_start, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self._tick)
        self._timed_stop = False
        self.confirm_binding = None
        self.timer.start()
        self.store = store
        self.make_worker = make_worker
        self.can_start = can_start
        self.worker = None
        self.newly_confirmed = set()
        self.recovery_worker = None
        self.task = None
        self.closing = False
        self.committing = False
        self.confirming_exit = False
        self.pending_ready = None
        self.user_stop = False
        self.next_start = 0.0
        self.write_blocked = False
        self._resume_after_recovery = False

    @property
    def recovery_busy(self):
        return self.recovery_worker is not None

    def _change(self, action, *args):
        if self.recovery_busy or self.committing:
            return False
        try:
            action(*args)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            self.error.emit(str(exc))
            return False
        self.changed.emit()
        return True

    def enqueue(self, task):
        if not self._change(self.store.enqueue, task):
            return False
        self.schedule()
        return True

    def set_paused(self, paused):
        if self.write_blocked:
            self.error.emit(tr("任务结果尚未安全写入队列，请检查数据目录后重启。"))
            return False
        if not self._change(self.store.set_paused, paused):
            return False
        if not paused:
            self.schedule()
        return True

    def request_paused(self, paused):
        if paused:
            self.set_paused(True)
            return
        if self.worker is not None:
            self.set_paused(False)
            return
        head = self.store._head()
        resumable = head is not None and (
            head.status is TaskStatus.INTERRUPTED
            or head.status is TaskStatus.FAILED and head.paused_by_policy
        )
        if (resumable
                and self.store._review_task() is None):
            self._resume_after_recovery = self.restore(head.task_id)
            return
        self.set_paused(False)

    def move(self, task_id, direction):
        self._change(self.store.move, task_id, direction)

    def move_to_top(self, task_id):
        self._change(self.store.move_to_top, task_id)

    def remove(self, task_id):
        self._change(self.store.remove, task_id)

    def clear_finished(self):
        if self.write_blocked:
            return False
        return self._change(self.store.clear_finished)

    def restore(self, task_id):
        return self._start_recovery("restore", task_id)

    def recheck(self, task_id):
        return self._start_recovery("recheck", task_id)

    def refresh_reviews(self, record):
        return self._start_recovery("refresh_reviews", deepcopy(record))

    def isolate(self, task_id):
        return self._start_recovery("isolate", task_id)

    def skip(self, task_id):
        return self._start_recovery("skip", task_id)

    def skip_album(self, task_id, album_key):
        return self._start_recovery("skip_album", (task_id, album_key))

    def retry_album(self, task_id, album_key):
        return self._start_recovery("retry_album", (task_id, album_key))

    def _start_recovery(self, action, subject):
        if self.recovery_busy:
            return False
        if self.committing or self.write_blocked or self.store.error or self.closing or self.worker is not None:
            self.error.emit(tr("当前无法安全修改任务，请等待上传结束或检查队列文件。"))
            return False

        worker = QueueRecoveryWorker(self.store, action, subject, self.store.revision)
        self.recovery_worker = worker
        worker.progress.connect(
            lambda message, cancelable, w=worker: self._recovery_progress(w, message, cancelable),
            Qt.ConnectionType.QueuedConnection,
        )
        worker.finished.connect(
            lambda w=worker: self._recovery_finished(w), Qt.ConnectionType.QueuedConnection
        )
        self.changed.emit()
        self.recovery_progress.emit(tr("正在验证任务…"), True)
        try:
            worker.start()
        except RuntimeError as exc:
            worker.result = QueueRecoveryResult(action, error=str(exc))
            self._recovery_finished(worker)
            return False
        return True

    def _recovery_progress(self, worker, message, cancelable):
        if self.recovery_worker is worker and not worker.cancel_event.is_set():
            self.recovery_progress.emit(message, cancelable)

    def cancel_recovery(self):
        if self.recovery_worker is not None:
            self.recovery_worker.request_stop()
            self.recovery_progress.emit(tr("已请求取消，等待当前步骤安全结束…"), False)

    def _recovery_finished(self, worker):
        if self.recovery_worker is not worker or worker.isRunning():
            return
        result = worker.result or QueueRecoveryResult(worker.action, error=tr("后台操作未返回结果"))
        auto_resume = self._resume_after_recovery
        self._resume_after_recovery = False
        self.recovery_worker = None
        worker.deleteLater()
        self.changed.emit()
        if result.error:
            self.error.emit(tr('队列操作失败：{0}').format(result.error))
        elif (result.task is not None and (result.action == "skip" or
                result.action == "skip_album" and result.task.status in {TaskStatus.SKIPPED, TaskStatus.COMPLETED})):
            self.skipped.emit(result.task)
        self.recovery_finished.emit(result)
        if auto_resume and not result.error and not result.cancelled and not self.closing:
            self.set_paused(False)

    def resolve_exit(self, exiting):
        self.confirming_exit = False
        self.closing = exiting
        pending, self.pending_ready = self.pending_ready, None
        if pending is not None and pending is self.worker and not exiting:
            self._ready(pending)
        if not exiting:
            self.schedule()

    def stop_current(self):
        self.user_stop = True
        self.worker.request_safe_stop()


    def _tick(self):
        from datetime import datetime
        if self.worker is None:
            self.schedule()
            return
        if (self.task and (self.task.schedule.begin != self.task.schedule.end or getattr(self.task.schedule, "days",127) != 127)
                and not self.task.schedule.ready(datetime.now())
                and not self._timed_stop and not self.closing):
            ui = self.worker.ui
            if not ui.safe_stop_requested and not ui.cancel_event.is_set():
                self._timed_stop = True
                self.worker.request_safe_stop()

    def schedule(self):
        from time import monotonic
        if (self.recovery_busy or self.worker is not None or self.closing or self.confirming_exit or self.committing
                or self.write_blocked or monotonic() < self.next_start):
            return
        task = self.store.next_pending()
        if task is None:
            return
        try:
            if not self.can_start():
                return
            self.task = self.store.prepare(task)
        except (OSError, ValueError, RuntimeError) as exc:
            self.error.emit(tr('无法保存任务准备状态：{0}').format(exc))
            return
        try:
            worker = self.make_worker(self.task)
            self.worker = worker
            worker.ready_to_run.connect(
                lambda w=worker: self._ready(w), Qt.ConnectionType.QueuedConnection
            )
            worker.finished.connect(
                lambda w=worker: self._finished(w), Qt.ConnectionType.QueuedConnection
            )
            self.changed.emit()
            self.launched.emit(self.task, worker)
            worker.start()
        except Exception as exc:
            self._finish(UploadRunResult("FAILED", error=tr('无法启动上传任务：{0}').format(exc)))

    def _ready(self, worker):
        if self.committing:
            QTimer.singleShot(50, lambda: self._ready(worker))
            return
        if self.worker is not worker or worker.prepared.is_set():
            return
        if self.confirming_exit:
            self.pending_ready = worker
            return
        if self.closing:
            worker.request_safe_stop()
            return
        try:
            account = getattr(worker, "preview_result", {}).get("verified_account", 0)
            if account and not self.task.account_id and self.confirm_binding and not self.confirm_binding(account):
                worker.preparation_error = tr("用户未确认发送账号，已停止任务")
            else:
                self.task = self.store.start(self.task, account=account) if account else self.store.start(self.task)
        except (OSError, ValueError, RuntimeError) as exc:
            worker.preparation_error = tr('无法保存任务运行状态：{0}').format(exc)
        self.changed.emit()
        worker.prepared.set()

    def _finished(self, worker):
        if self.committing:
            QTimer.singleShot(50, lambda: self._finished(worker))
            return
        if self.worker is not worker or worker.isRunning():
            return
        self._finish(worker.result or UploadRunResult("UNKNOWN", error=tr("上传线程没有返回结果")))
        worker.deleteLater()

    def _finish(self, result):
        task = self.task
        timed = (self._timed_stop and not self.user_stop and not self.closing and self.worker is not None
                 and not self.worker.ui.cancel_event.is_set())
        self._timed_stop = False
        self.user_stop = False
        self.pending_ready = None
        if task.schedule.gap:
            from time import monotonic
            self.next_start = monotonic() + task.schedule.gap
        self.last_result = result
        self.worker = self.task = None
        try:
            previous = task.known_confirmed | {stable_path(i.path) for i in result.confirmed_before_run}
            task = self.store.finish(task, result, timed=True) if timed else self.store.finish(task, result)
            self.newly_confirmed = task.known_confirmed - previous
        except (OSError, ValueError, RuntimeError) as exc:
            self.write_blocked = True
            self.error.emit(tr('任务结果未写入，队列已停止：{0}').format(exc))
        self.changed.emit()
        self.ended.emit(task)
        self.schedule()

    def finish_after_wait(self):
        if self.worker is not None:
            self._finished(self.worker)
