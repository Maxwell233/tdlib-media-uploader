# -*- coding: utf-8 -*-
"""Upload queue, current transfer and task details."""

from __future__ import annotations

from ...i18n import tr

from collections.abc import Callable, Mapping
from typing import Any

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.filesystem import stable_path
from ...core.models import AlbumSettledEvent, BatchStatus
from ...upload.queue import ACTIVE, RECOVERABLE, AlbumStatus, TaskStatus, album_outcome_from_result
from ..components.primitives import ElidedLabel, EmptyState, PageHeader, Panel, ProgressRail
from ..theme import SPACE, status_color
from ..tools import format_eta, format_size, kind_label


_ALBUM_STATUS_LABELS = {
    AlbumStatus.PENDING: tr("待上传"), AlbumStatus.COMPLETED: tr("已完成"),
    AlbumStatus.PARTIAL: tr("部分完成"), AlbumStatus.DEFERRED: tr("暂缓"),
    AlbumStatus.FAILED: tr("失败"), AlbumStatus.UNKNOWN: tr("待核对"), AlbumStatus.SKIPPED: tr("已跳过"),
}


class TaskPage(QWidget):
    """Display the live transfer independently of the selected queue task."""

    open_upload = Signal()
    safe_stop_requested = Signal()
    immediate_stop_requested = Signal()
    disconnect_requested = Signal()
    queue_pause_requested = Signal(bool)
    queue_move_requested = Signal(str, int)
    queue_top_requested = Signal(str)
    queue_remove_requested = Signal(str)
    queue_clear_requested = Signal()
    queue_restore_requested = Signal(str)
    queue_skip_requested = Signal(str)
    queue_recheck_requested = Signal(str)
    queue_inflight_requested = Signal()
    queue_cancel_requested = Signal()
    album_skip_requested = Signal(str, str)
    album_retry_requested = Signal(str, str)

    def __init__(
        self,
        *,
        size_formatter: Callable[[float | int | None], str] | None = None,
        eta_formatter: Callable[[float | int | None], str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._size_formatter = size_formatter or format_size
        self._eta_formatter = eta_formatter or format_eta
        self._target_label_provider: Callable[[Mapping[str, Any]], Mapping[str, str]] | None = None
        self._live_album_key: str | None = None
        self._live_album_rows: list[str] = []
        self._active_album_plans = {}
        self._active_confirmed: set[str] = set()
        self._settled_albums = {}
        self._log_entries: list[tuple[str, str]] = []

        self._connection_notice = ""
        self._cooldown_seconds = 0
        self._has_transfer = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        layout.setSpacing(SPACE["sm"])

        header = PageHeader(tr("工作区"), tr("任务中心"), tr("查看上传进度，调整队列顺序或核对媒体组。"))
        self.title = header.title
        self.stop_button = QPushButton(tr("安全停止"))
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setToolTip(tr("当前 Album 发送完并保存断点后停止"))
        self.stop_button.clicked.connect(self.safe_stop_requested)
        self.immediate_stop_button = QPushButton(tr("立即中断"))
        self.immediate_stop_button.setObjectName("dangerButton")
        self.immediate_stop_button.clicked.connect(self.immediate_stop_requested)
        header.actions.addWidget(self.stop_button)
        header.actions.addWidget(self.immediate_stop_button)
        layout.addWidget(header)

        transfer = Panel(tr("当前传输"), padding=(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"]))
        self.task_status = ElidedLabel(tr("无正在运行的任务"))
        self.task_status.setObjectName("valueLabel")
        self.active_task_label = ElidedLabel()
        self.active_task_label.setObjectName("valueLabel")
        self.album_label = ElidedLabel()
        self.album_label.setObjectName("mutedLabel")
        self.transfer_notice = ElidedLabel()
        self.transfer_notice.setObjectName("valueLabel")
        self.attempt_label = ElidedLabel()
        self.attempt_label.setObjectName("mutedLabel")
        self.metrics = ElidedLabel()
        self.metrics.setObjectName("monoLabel")
        self.preliminary_metrics = ElidedLabel()
        self.preliminary_metrics.setObjectName("monoLabel")
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(SPACE["sm"])
        status_row.addWidget(self.active_task_label, 2)
        status_row.addWidget(self.task_status, 1)
        transfer.body.addLayout(status_row)
        group_status = QHBoxLayout()
        group_status.setContentsMargins(0, 0, 0, 0)
        group_status.setSpacing(SPACE["sm"])
        group_status.addWidget(self.album_label, 1)
        group_status.addWidget(self.transfer_notice, 1)
        transfer.body.addLayout(group_status)
        self.progress = ProgressRail()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        transfer.body.addWidget(self.progress)
        transfer.body.addWidget(self.metrics)
        transfer.body.addWidget(self.attempt_label)
        transfer.body.addWidget(self.preliminary_metrics)
        layout.addWidget(transfer)
        for widget in (
            self.stop_button, self.immediate_stop_button, self.active_task_label, self.album_label, self.transfer_notice,
            self.metrics, self.attempt_label, self.preliminary_metrics,
        ):
            widget.hide()
        self.stop_button.setEnabled(False)
        self.immediate_stop_button.setEnabled(False)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE["sm"])
        body.addWidget(self._build_queue(), 6)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setObjectName("taskDetailTabs")
        self.detail_tabs.addTab(self._build_album_details(), tr("Album 明细"))
        self.detail_tabs.addTab(self._build_log(), tr("实时日志"))
        body.addWidget(self.detail_tabs, 5)
        layout.addLayout(body, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 920
        for column in (0, 4):
            self.queue_list.setColumnHidden(column, compact)
        self.queue_list.setColumnWidth(1, 86 if compact else 110)
        self.queue_list.setColumnWidth(2, 58 if compact else 68)
        self.albums.setColumnHidden(2, compact)
        self.albums.setColumnWidth(1, 86 if compact else 104)
        self.albums.setColumnWidth(3, 58 if compact else 70)
        self.albums.setColumnWidth(4, 36 if compact else 62)
        self.albums.set_heading(4, "" if compact else tr("详情"))

    def _build_album_details(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)

        from ..album_view import AlbumView
        self.albums = AlbumView()
        self.albums.setObjectName("taskAlbumList")
        self.albums.setRootIsDecorated(False)
        self.albums.setHeaderLabels(["Album", tr("状态"), tr("文件"), tr("进度"), tr("详情")])
        self.albums.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.albums.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.albums.setToolTip(tr("点击 Album 查看文件和处理原因"))
        self.albums.setMinimumHeight(66)
        header = self.albums.header()
        # Allow the stretch column to fit beside the compact status, progress and detail columns.
        header.setMinimumSectionSize(24)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for column in (0, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.albums.setColumnWidth(1, 104)
        self.albums.setColumnWidth(3, 70)
        self.albums.setColumnWidth(4, 62)
        self.albums.itemSelectionChanged.connect(self._on_album_selection_changed)
        self.albums.itemClicked.connect(self._open_album_details)
        self.albums.itemActivated.connect(self._open_album_details)
        self.album_views = QStackedWidget()
        self.album_views.addWidget(self.albums)
        self.album_empty = EmptyState(
            "mixed",
            tr("尚未选择任务"),
            tr("选择左侧任务，查看媒体组和文件。"),
        )
        self.album_empty.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.album_views.addWidget(self.album_empty)
        layout.addWidget(self.album_views)

        self.album_details = QWidget()
        details = QVBoxLayout(self.album_details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(4)

        controls = QHBoxLayout()
        back = QPushButton(tr("返回列表"))
        back.setObjectName("ghostButton")
        back.clicked.connect(self._back_to_album_list)
        controls.addWidget(back)
        self.album_details_title = ElidedLabel()
        self.album_details_title.setObjectName("valueLabel")
        controls.addWidget(self.album_details_title, 1)
        details.addLayout(controls)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.album_skip = QPushButton(tr("跳过 Album"))
        self.album_retry = QPushButton(tr("重试该 Album"))
        for button in (self.album_skip, self.album_retry):
            button.setObjectName("secondaryButton")
            button.hide()
            actions.addWidget(button)
        self.album_skip.clicked.connect(
            lambda: self.album_skip_requested.emit(self._selected_task(), self._selected_album())
        )
        self.album_retry.clicked.connect(
            lambda: self.album_retry_requested.emit(self._selected_task(), self._selected_album())
        )
        self.album_reason = QPlainTextEdit()
        self.album_reason.setObjectName("taskAlbumReason")
        self.album_reason.setAccessibleName(tr("Album 处理原因"))
        self.album_reason.setReadOnly(True)
        self.album_reason.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.album_reason.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.album_reason.setMinimumHeight(44)
        self.album_reason.setMaximumHeight(130)
        self.album_reason.hide()
        details.addWidget(self.album_reason, 1)

        self.album_files = QListWidget()
        self.album_files.setObjectName("albumFilesList")
        self.album_files.setAccessibleName(tr("所选 Album 的文件"))
        self.album_files.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.album_files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.album_files.setMinimumHeight(34)
        self.album_files.itemActivated.connect(self._show_file_details)
        details.addWidget(self.album_files, 2)
        details.addLayout(actions)
        self.album_views.addWidget(self.album_details)
        return page

    def _build_log(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.log_filter = QComboBox()
        self.log_filter.addItem(tr("全部日志"), "all")
        self.log_filter.addItem(tr("仅警告/错误"), "issues")
        self.log_filter.currentIndexChanged.connect(self._rebuild_log_view)
        controls.addWidget(self.log_filter)

        controls.addStretch(1)

        log_options = QPushButton(tr("更多"))
        log_options.setObjectName("ghostButton")
        log_options.setAccessibleName(tr("更多日志操作"))
        menu = QMenu(log_options)
        self.auto_scroll = menu.addAction(tr("自动滚动"))
        self.auto_scroll.setCheckable(True)
        self.auto_scroll.setChecked(True)
        menu.addSeparator()
        menu.addAction(tr("复制日志"), self._copy_log)
        menu.addAction(tr("清空日志"), self._clear_log)
        log_options.setMenu(menu)
        controls.addWidget(log_options)
        layout.addLayout(controls)

        self.log = QPlainTextEdit()
        self.log.setObjectName("taskLog")
        self.log.setReadOnly(True)
        self.log.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.log.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.log.setMinimumHeight(80)
        self.log.setMaximumBlockCount(3000)
        layout.addWidget(self.log, 1)
        return page

    def set_target_label_provider(
        self,
        provider: Callable[[Mapping[str, Any]], Mapping[str, str]] | None,
    ):
        self._target_label_provider = provider
        self.refresh_target_labels()

    def _format_task_target(self, target: Mapping[str, Any]) -> tuple[str, str]:
        raw = str(target.get("chat_id", ""))
        if target.get("forum_topic_id"):
            raw += f" / {target['forum_topic_id']}"
        if self._target_label_provider is not None:
            cached = dict(self._target_label_provider(target) or {})
            chat_title = str(cached.get("chat_title", "") or "").strip()
            topic_name = str(cached.get("topic_name", "") or "").strip()
            if chat_title or topic_name:
                chat_part = chat_title or str(target.get("chat_id", ""))
                if target.get("forum_topic_id"):
                    topic_part = topic_name or str(target["forum_topic_id"])
                    display = f"{chat_part} / {topic_part}"
                else:
                    display = tr('{0}（频道）').format(chat_part) if chat_title else raw
                return display, f"{display}\nID: {raw}"
        return raw, raw

    def refresh_target_labels(self):
        for task_id, row in self._queue_rows.items():
            task = self._queue_tasks.get(task_id)
            if task is None:
                continue
            display, tooltip = self._format_task_target(task.target)
            row.setText(4, display)
            row.setToolTip(4, tooltip)

    def _build_queue(self) -> QWidget:
        page = Panel("", padding=(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"]))
        layout = page.body
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(SPACE["2xs"])
        title = QLabel(tr("上传队列"))
        title.setObjectName("sectionTitle")
        controls.addWidget(title)
        controls.addStretch(1)
        self.queue_toggle = QPushButton(tr("暂停队列"))
        self.queue_toggle.setObjectName("secondaryButton")
        self.queue_toggle.clicked.connect(lambda: self.queue_pause_requested.emit(not self._queue_paused))
        controls.addWidget(self.queue_toggle)

        options = QPushButton(tr("更多"))
        options.setObjectName("ghostButton")
        options.setAccessibleName(tr("更多队列操作"))
        self.queue_menu = QMenu(options)
        options.setMenu(self.queue_menu)
        controls.addWidget(options)
        self.queue_task_details = self.queue_menu.addAction(tr("查看任务详情"), self._show_task_details)
        self.queue_up = self.queue_menu.addAction(tr("上移"), lambda: self.queue_move_requested.emit(self._selected_task(), -1))
        self.queue_down = self.queue_menu.addAction(tr("下移"), lambda: self.queue_move_requested.emit(self._selected_task(), 1))
        self.queue_top = self.queue_menu.addAction(tr("置顶"), lambda: self.queue_top_requested.emit(self._selected_task()))
        self.queue_remove = self.queue_menu.addAction(tr("移除"), lambda: self.queue_remove_requested.emit(self._selected_task()))
        self.quit_when_done = self.queue_menu.addAction(tr("队列全部成功后退出（本次运行）"))
        self.quit_when_done.setCheckable(True)
        self.prevent_sleep = self.queue_menu.addAction(tr("上传期间避免系统休眠（Windows）"))
        self.prevent_sleep.setCheckable(True)
        import sys
        self.prevent_sleep.setVisible(sys.platform == "win32")
        self.queue_menu.addSeparator()
        self.queue_clear = self.queue_menu.addAction(tr("清理已结束"), self.queue_clear_requested.emit)
        self.queue_clear.setEnabled(False)
        self.disconnect_button = self.queue_menu.addAction(tr("断开 Telegram"), self.disconnect_requested.emit)
        self.disconnect_button.setEnabled(False)
        layout.addLayout(controls)

        self.queue_list = QTreeWidget()
        self.queue_list.setObjectName("taskQueueList")
        self.queue_list.setRootIsDecorated(False)
        self.queue_list.setAlternatingRowColors(True)
        self.queue_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue_list.setHeaderLabels([tr("序"), tr("状态"), tr("进度"), tr("任务"), tr("目标"), ""])
        self.queue_list.setMinimumHeight(57)
        header = self.queue_list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for column in (3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 36), (1, 110), (2, 68), (5, 34)):
            self.queue_list.setColumnWidth(column, width)
        header.moveSection(2, 4)
        self.queue_list.itemSelectionChanged.connect(self._queue_selection_changed)
        self.queue_list.itemClicked.connect(self._open_row_menu)
        self.queue_empty = EmptyState(
            "task",
            tr("队列是空的"),
            tr("扫描媒体目录后，将任务加入队列。"),
            tr("前往媒体上传"),
        )
        self.queue_empty.action_button.clicked.connect(self.open_upload)
        self.queue_views = QStackedWidget()
        self.queue_views.addWidget(self.queue_empty)
        self.queue_views.addWidget(self.queue_list)
        layout.addWidget(self.queue_views, 1)

        self.queue_notice = ElidedLabel()
        self.queue_notice.setObjectName("mutedLabel")
        notice_row = QHBoxLayout()
        notice_row.addWidget(self.queue_notice, 1)
        layout.addLayout(notice_row)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addStretch(1)
        self.queue_restore = QPushButton(tr("重新验证并恢复"))
        from ...i18n import label
        self.queue_skip = QPushButton(tr("跳过此任务"))
        self.queue_isolate = QPushButton(label("隔离此任务", "Isolate task"))
        self.queue_isolate.setObjectName("secondaryButton")
        notice_row.addWidget(self.queue_isolate)
        self.queue_isolate.clicked.connect(lambda: self.queue_skip_requested.emit(self._selected_task()))
        self.queue_recheck = QPushButton(tr("重新核对状态"))
        self.queue_inflight = QPushButton(tr("前往未确认上传"))
        self.queue_cancel = QPushButton(tr("取消检查"))
        for button in (self.queue_restore, self.queue_skip, self.queue_recheck,
                       self.queue_inflight, self.queue_cancel):
            button.setObjectName("secondaryButton")
            actions.addWidget(button)
        self.queue_restore.clicked.connect(lambda: self.queue_restore_requested.emit(self._selected_task()))
        self.queue_skip.clicked.connect(lambda: self.queue_skip_requested.emit(self._selected_task()))
        self.queue_recheck.clicked.connect(lambda: self.queue_recheck_requested.emit(self._selected_task()))
        self.queue_inflight.clicked.connect(self.queue_inflight_requested)
        self.queue_cancel.clicked.connect(self.queue_cancel_requested)
        self.queue_cancel.hide()
        layout.addLayout(actions)
        self._queue_paused = False
        self._queue_pending = []
        self._queue_actions_allowed = False
        self._queue_recovering = False
        self._blocked_for_review = False
        self._queue_states = {}
        self._queue_tasks = {}
        self._queue_rows = {}
        self._active_task_id = None
        self._displayed_task = None
        self._album_rows = {}
        self._update_queue_controls()
        return page

    def _open_row_menu(self, item, column):
        if column == 5 and self.queue_list.currentItem() is item:
            rect = self.queue_list.visualItemRect(item)
            self.queue_menu.popup(self.queue_list.viewport().mapToGlobal(rect.bottomRight()))

    def _show_task_details(self):
        task = self._queue_tasks.get(self._selected_task())
        if task is None:
            return
        row = self._queue_rows[task.task_id]
        fields = [
            tr('媒体类型：{0}').format(kind_label(task.kind)),
            tr('状态：{0}').format(row.text(1)),
            tr('来源目录：{0}').format(task.source_root),
            tr('目标：{0}').format(self._format_task_target(task.target)[1]),
            tr('文件：{0} · 大小：{1}').format(len(task.items), self._size_formatter(task.total_bytes)),
        ]
        if task.error:
            fields.extend(("", tr("任务处理信息"), task.error))
        self._show_text_details(tr("上传任务详情"), "\n".join(fields), str(task.source_root))

    def _show_file_details(self, item):
        if item.flags() & Qt.ItemFlag.ItemIsSelectable:
            path = item.toolTip()
            text = f"{item.text()}\n\n{path}" if path else item.text()
            self._show_text_details(tr("文件详情"), text, path)

    def _show_text_details(self, title, text, path):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(490, 280)
        layout = QVBoxLayout(dialog)
        content = QPlainTextEdit(text)
        content.setReadOnly(True)
        content.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.addWidget(content)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if path:
            copy = buttons.addButton(tr("复制路径"), QDialogButtonBox.ButtonRole.ActionRole)
            copy.clicked.connect(lambda: QApplication.clipboard().setText(path))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _selected_task(self):
        row = self.queue_list.currentItem()
        return row.data(0, Qt.ItemDataRole.UserRole) if row is not None else ""

    def select_task(self, task_id):
        row = self._queue_rows.get(task_id)
        if row is not None:
            self.queue_list.setCurrentItem(row)

    def _update_queue_controls(self):
        selected = self._selected_task()
        pending = self._queue_pending
        index = pending.index(selected) if selected in pending else -1
        self.queue_task_details.setEnabled(bool(selected))
        self.queue_up.setEnabled(index > 0)
        self.queue_top.setEnabled(index > 0)
        self.queue_down.setEnabled(0 <= index < len(pending) - 1)
        self.queue_remove.setEnabled(index >= 0)
        status = self._queue_states.get(selected)
        recoverable = status in RECOVERABLE
        review = status is TaskStatus.NEEDS_REVIEW
        self.queue_restore.setVisible(recoverable and not self._queue_recovering)
        self.queue_restore.setEnabled(recoverable and self._queue_actions_allowed)
        isolate = review and self._queue_tasks[selected].outcome != "ISOLATED"
        self.queue_isolate.setVisible(isolate and not self._queue_recovering)
        self.queue_isolate.setEnabled(isolate and self._queue_actions_allowed)
        self.queue_skip.setVisible(recoverable and not self._queue_recovering)
        self.queue_skip.setEnabled(recoverable and self._queue_actions_allowed)
        self.queue_recheck.setVisible(review and not self._queue_recovering)
        self.queue_recheck.setEnabled(review and self._queue_actions_allowed)
        self.queue_inflight.setVisible((review or self._blocked_for_review) and not self._queue_recovering)

    def _queue_selection_changed(self):
        self._update_queue_controls()
        self._render_albums(self._queue_tasks.get(self._selected_task()))

    def _selected_album(self):
        row = self.albums.currentItem()
        return row.data(0, Qt.ItemDataRole.UserRole) if row is not None else ""

    def _on_album_selection_changed(self):
        self._update_album_controls()
        self._render_album_files()

    def _open_album_details(self, row, _column):
        if self.albums.currentItem() is row:
            self.album_views.setCurrentWidget(self.album_details)
            self.album_files.setFocus(Qt.FocusReason.OtherFocusReason)

    def _update_album_controls(self):
        task = self._displayed_task
        row = self.albums.currentItem()
        if task is None or row is None:
            self.album_skip.hide()
            self.album_retry.setText(tr("重试该 Album"))
            self.album_retry.setToolTip("")
            self.album_retry.setEnabled(False)
            self.album_retry.hide()
            return
        outcome = row.data(1, Qt.ItemDataRole.UserRole)
        scope, _ = task.album_retry_policy(outcome.album_key)
        if scope == "review_required":
            self.album_retry.setText(tr("需要人工核对"))
            self.album_retry.setToolTip(tr("存在未确认、持久化异常或缺少阶段信息的旧记录，请先核对或使用整任务“重新验证并恢复”"))
        elif scope == "failed_files":
            self.album_retry.setText(tr("仅重试失败文件"))
            self.album_retry.setToolTip(tr("仅重试部分投递中明确失败且已解除保护的未确认成员"))
        else:
            self.album_retry.setText(tr("重试该 Album"))
            self.album_retry.setToolTip(tr("按原 Album 顺序、目标与标题重试全部未确认成员"))
        can_skip = task.status in RECOVERABLE | {TaskStatus.PENDING} and outcome.status not in {
            AlbumStatus.COMPLETED, AlbumStatus.UNKNOWN, AlbumStatus.SKIPPED,
        }
        can_retry = task.status in RECOVERABLE and scope in {"album", "failed_files"}
        self.album_skip.setVisible(can_skip and self._queue_actions_allowed)
        self.album_retry.setVisible(can_retry and self._queue_actions_allowed)
        self.album_skip.setEnabled(can_skip and self._queue_actions_allowed)
        self.album_retry.setEnabled(can_retry and self._queue_actions_allowed)

    def _update_album_reason(self):
        row = self.albums.currentItem()
        name = row.text(0) if row is not None else ""
        self.album_details_title.setText(name)
        self.album_details_title.setToolTip(name)
        reason = row.toolTip(4) if row is not None else ""
        if reason != self.album_reason.toPlainText():
            self.album_reason.setPlainText(reason)
        self.album_reason.setVisible(bool(reason))

    def _render_album_files(self):
        task = self._displayed_task
        album_key = self._selected_album()
        is_live_view = (
            bool(self._live_album_rows)
            and (
                task is None
                or (
                    task.task_id == self._active_task_id
                    and (not album_key or not self._live_album_key or album_key == self._live_album_key)
                )
            )
            and album_key not in self._settled_albums
        )
        self._update_album_reason()
        self.album_files.clear()
        if is_live_view:
            for row in self._live_album_rows:
                self.album_files.addItem(str(row))
            return
        if task is None:
            return
        plan = task.by_key.get(album_key)
        if plan is None:
            return
        outcome = self._album_rows[plan.key].data(1, Qt.ItemDataRole.UserRole)
        confirmed = self._active_confirmed if task.task_id == self._active_task_id else task.known_confirmed
        failed = set(outcome.failed_paths) if outcome is not None else set()
        deferred = set(outcome.deferred_paths) if outcome is not None else set()
        for item in plan.items:
            key = stable_path(item.path)
            if outcome is not None and outcome.status is AlbumStatus.UNKNOWN:
                state_text = tr("待核对")
            elif key in confirmed:
                state_text = tr("已完成")
            elif (outcome is not None and outcome.status is AlbumStatus.SKIPPED) or task.status is TaskStatus.SKIPPED:
                state_text = tr("已跳过")
            elif key in failed:
                state_text = tr("失败")
            elif key in deferred:
                state_text = tr("暂缓")
            else:
                state_text = tr("待上传")
            entry = QListWidgetItem(
                f"{kind_label(item.media_kind)} · {state_text} · {self._size_formatter(item.snapshot.size)} · {item.path.name}"
            )
            entry.setData(Qt.ItemDataRole.UserRole, state_text)
            entry.setForeground(QColor(status_color(state_text)))
            entry.setToolTip(str(item.path))
            self.album_files.addItem(entry)

    def _back_to_album_list(self):
        view = self._show_album_list()
        view.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_album_list(self):
        view = self.albums if self.albums.topLevelItemCount() else self.album_empty
        self.album_views.setCurrentWidget(view)
        return view

    def _sync_album_view(self):
        """Show the guidance block while there is no Album row to inspect."""
        if self.album_views.currentWidget() is not self.album_details or not self._selected_album():
            self._show_album_list()

    def _render_albums(self, task):
        if task == self._displayed_task:
            self._update_album_controls()
            self._render_album_files()
            self._sync_album_view()
            return
        selection = self._selected_album() if (
            task is not None and self._displayed_task is not None
            and task.task_id == self._displayed_task.task_id
        ) else None
        if not selection:
            self.album_views.setCurrentWidget(self.albums)
        self._displayed_task = task
        self.albums.blockSignals(True)
        plans = task.plans if task else ()
        active = task and task.task_id == self._active_task_id

        confirmed = self._active_confirmed if active else task.known_confirmed if task else set()

        def create(plan):
            outcome = (self._settled_albums.get(plan.key) if active else None) or task.album_state(plan)
            names = [item.path.name for item in plan.items]
            summary = "、".join(names[:3])
            if len(names) > 3:
                summary += tr(' 等 {0} 个').format(len(names))
            row = self.albums.create_row([f"{plan.group_label} · {plan.number}", "", summary, "", "›"])
            row.setData(0, Qt.ItemDataRole.UserRole, plan.key)
            row.setToolTip(2, "\n".join(names))
            self._apply_album_outcome(row, plan, outcome, confirmed)
            row.setTextAlignment(4, Qt.AlignmentFlag.AlignCenter)
            return row

        self.albums.reset_plans(plans, create)
        self._album_rows = self.albums.source.rows
        if selection and selection in self._album_rows.positions:
            self.albums.setCurrentItem(self._album_rows[selection])
        self.albums.blockSignals(False)
        self._update_album_controls()
        self._render_album_files()
        self._sync_album_view()

    @staticmethod
    def _apply_album_outcome(row, plan, outcome, confirmed):
        status = _ALBUM_STATUS_LABELS[outcome.status]
        done = sum(stable_path(item.path) in confirmed for item in plan.items)
        row.setData(1, Qt.ItemDataRole.UserRole, outcome)
        row.setText(1, status)
        row.setForeground(1, QColor(status_color(status)))
        row.setText(3, "—" if outcome.status is AlbumStatus.UNKNOWN and done == len(plan.items) else f"{done}/{len(plan.items)}")
        row.setToolTip(4, outcome.error or "")

    @Slot(str, bool)
    def show_recovery_progress(self, message, cancelable):
        self.queue_notice.setText(message)
        self.queue_cancel.setEnabled(cancelable)

    def show_queue(self, store, blocked=False, *, recovering=False):
        selected = self._selected_task()
        self._queue_tasks = {task.task_id: task for task in store.tasks}
        active = next((task for task in store.tasks if task.status in ACTIVE), None)
        active_id = active.task_id if active is not None else None
        if active_id != self._active_task_id:
            self._settled_albums.clear()
            self._active_album_plans = {plan.key: plan for plan in active.plans} if active is not None else {}
            self._active_confirmed = set(active.known_confirmed) if active is not None else set()
        self._active_task_id = active_id
        if selected not in self._queue_tasks and store.tasks:
            selected = self._active_task_id or store.tasks[0].task_id
        self._queue_paused = store.paused
        self._queue_recovering = recovering
        self._queue_pending = []
        self._queue_states = {task.task_id: task.status for task in store.tasks}
        self._blocked_for_review = TaskStatus.NEEDS_REVIEW in self._queue_states.values()
        self._queue_actions_allowed = not (
            recovering or blocked or store.error or any(status in ACTIVE for status in self._queue_states.values())
        )
        self.queue_list.blockSignals(True)
        scroll = self.queue_list.verticalScrollBar().value()
        self.queue_list.clear()
        self._queue_rows.clear()
        labels = {
            TaskStatus.PENDING: tr("等待中"), TaskStatus.PREPARING: tr("准备中"), TaskStatus.RUNNING: tr("上传中"),
            TaskStatus.COMPLETED: tr("已完成"), TaskStatus.FAILED: tr("失败"), TaskStatus.INTERRUPTED: tr("已中断"),
            TaskStatus.NEEDS_REVIEW: tr("待核对"), TaskStatus.SKIPPED: tr("已跳过"),
        }
        for index, task in enumerate(store.tasks, 1):
            state = tr("部分完成") if task.status is TaskStatus.FAILED and task.outcome == "PARTIAL" else labels[task.status]
            if task.status is TaskStatus.PENDING and not task.target_verified:
                state = tr("等待验证")
            if task.status is TaskStatus.PENDING and task.schedule.label():
                state = task.schedule.label()
            if task.status is TaskStatus.NEEDS_REVIEW and task.outcome == "ISOLATED":
                from ...i18n import label
                state = label("已隔离 · 待核对", "Isolated · Review")
            status_tooltip = task.error or state
            if task.task_id == self._active_task_id and self._cooldown_seconds:
                state = tr("冷却中")
                status_tooltip = tr('{0} 秒后重试').format(self._cooldown_seconds)
            display_target, target_tooltip = self._format_task_target(task.target)
            name = task.source_root.name or str(task.source_root)
            progress = (
                f"{self.progress.value() / 10:.0f}%"
                if task.task_id == self._active_task_id and self._has_transfer
                else "100%" if task.status is TaskStatus.COMPLETED else "—"
            )
            row = QTreeWidgetItem([
                str(index), state, progress, f"{name} · {kind_label(task.kind)}", display_target, "⋯",
            ])
            row.setData(0, Qt.ItemDataRole.UserRole, task.task_id)
            row.setData(1, Qt.ItemDataRole.UserRole, state)
            row.setForeground(1, QColor(status_color(state)))
            row.setToolTip(1, status_tooltip)
            row.setToolTip(3, str(task.source_root))
            row.setToolTip(4, target_tooltip)
            row.setToolTip(5, tr("任务操作"))
            row.setTextAlignment(5, Qt.AlignmentFlag.AlignCenter)
            self.queue_list.addTopLevelItem(row)
            self._queue_rows[task.task_id] = row
            if task.status is TaskStatus.PENDING and not (recovering or blocked or store.error):
                self._queue_pending.append(task.task_id)
            if task.task_id == selected:
                self.queue_list.setCurrentItem(row)
        self.queue_list.blockSignals(False)
        self.queue_views.setCurrentWidget(self.queue_list if store.tasks else self.queue_empty)
        if scroll:
            self.queue_list.doItemsLayout()
            self.queue_list.verticalScrollBar().setValue(scroll)
        has_finished = any(
            status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}
            for status in self._queue_states.values()
        )
        self.queue_clear.setEnabled(has_finished and not recovering and not blocked and not store.error)
        self.queue_toggle.setText(tr("继续队列") if store.paused else tr("暂停队列"))
        self.queue_toggle.setEnabled(not (
            recovering or blocked or store.error
        ))
        self.queue_cancel.setVisible(recovering)
        if not recovering and not blocked:
            self.queue_notice.setText(store.error or store.blocked_reason or (
                tr("队列已暂停。继续后按顺序执行等待任务。") if store.paused else
                tr('{0} 个任务等待上传').format(len(self._queue_pending)) if self._queue_pending else
                tr("没有等待上传的任务") if store.tasks else tr("暂无上传任务")
            ))
        if not blocked and not recovering and not store.paused and not store.blocked_reason and not active:
            from datetime import datetime
            from ...i18n import label
            now = datetime.now()
            times = [t.schedule.next_time(now) for t in store.tasks if t.status is TaskStatus.PENDING]
            if times and min(times) > now:
                self.queue_notice.setText(label("下次运行 ", "Next run ") + str(min(times)))
        self._queue_selection_changed()

    def show_album_attempt(self, event):
        text = tr('Album {0} · 第 {1}/{2} 次尝试').format(event.album_number, event.attempt, event.max_attempts)
        if event.last_error:
            text += tr(' · 上次失败 {0}').format(event.last_error.splitlines()[0][:160])
        if event.retry_in_seconds is not None:
            text += tr(' · {0} 秒后重试').format(event.retry_in_seconds)
        self.attempt_label.setText(text)
        self.attempt_label.show()
        self._show_queue_cooldown(self._cooldown_seconds or event.retry_in_seconds)
        if self._selected_task() == self._active_task_id:
            key = event.album_key.split(":retry:", 1)[0]
            row = self._album_rows.get(key) if key not in self._settled_albums else None
            if row is not None:
                status = tr("冷却中") if event.retry_in_seconds is not None else tr("上传中")
                row.setText(1, status)
                row.setForeground(1, QColor(status_color(status)))
                row.setToolTip(4, event.last_error or "")
                self.albums.changed(row)
                if row is self.albums.currentItem():
                    self._update_album_reason()

    @Slot(object)
    def show_album_settled(self, event: AlbumSettledEvent):
        batch = event.batch
        key = batch.album_key.split(":retry:", 1)[0]
        plan = self._active_album_plans.get(key)
        if plan is None:
            return
        if batch.status is BatchStatus.CONFIRMED and not batch.error:
            self._active_confirmed.update(stable_path(item.path) for item in batch.confirmed_items)
        task = self._queue_tasks[self._active_task_id]
        prior = None
        if task.retry_album_key == key:
            prior = next((outcome for outcome in task.album_outcomes if outcome.album_key == key), None)
        outcome = album_outcome_from_result(
            plan, batch, self._active_confirmed,
            {stable_path(item.path) for item in event.failed_items},
            {stable_path(item.path) for item in event.deferred_items}, retry_prior=prior,
        )
        self._settled_albums[key] = outcome
        if self._selected_task() == self._active_task_id:
            if key not in self._album_rows:
                return
            row = self._album_rows[key]
            self._apply_album_outcome(row, plan, outcome, self._active_confirmed)
            self.albums.changed(row)
            if row is self.albums.currentItem():
                self._update_album_controls()
                self._render_album_files()

    def start_session(self, kind: str, result: dict):
        self._has_transfer = True
        self._cooldown_seconds = 0
        self.preliminary_metrics.hide()
        self._live_album_key = None
        self._live_album_rows = []
        name = result.get("task_name") or kind_label(kind)
        self.active_task_label.setText(tr('当前任务：{0}').format(name) if len(name) <= 72 else tr('当前任务：{0}…').format(name[:71]))
        self.active_task_label.setToolTip(name)
        self.task_status.setText(tr("正在启动…"))
        self.stop_button.setEnabled(True)
        self.immediate_stop_button.setEnabled(True)
        for widget in (self.active_task_label, self.stop_button, self.immediate_stop_button, self.metrics):
            widget.show()
        self.progress.setValue(0)
        self.album_label.hide()
        self.attempt_label.hide()
        self.metrics.setText(
            tr('待上传 {0} 个 · {1} · {2} 个 Album').format(result['pending_files'], self._size_formatter(result['pending_bytes']), result['album_count'])
        )
        self._update_transfer_notice()
        self._render_album_files()
        self._clear_log()

    def _clear_log(self):
        self._log_entries.clear()
        self.log.clear()

    def _copy_log(self):
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.log.toPlainText())

    def _log_matches_filter(self, level: str) -> bool:
        mode = self.log_filter.currentData() if hasattr(self, "log_filter") else "all"
        if mode == "issues":
            return level in {"warning", "error"}
        return True

    def _append_log_line(self, level: str, line: str):
        self._log_entries.append((level, line))
        if len(self._log_entries) > 3000:
            self._log_entries = self._log_entries[-3000:]
        if self._log_matches_filter(level):
            self.log.appendPlainText(line)
            if self.auto_scroll.isChecked():
                self.log.moveCursor(QTextCursor.MoveOperation.End)

    def _rebuild_log_view(self):
        self.log.setUpdatesEnabled(False)
        try:
            self.log.clear()
            lines = [line for level, line in self._log_entries if self._log_matches_filter(level)]
            if lines:
                self.log.setPlainText("\n".join(lines))
                if self.auto_scroll.isChecked():
                    self.log.moveCursor(QTextCursor.MoveOperation.End)
        finally:
            self.log.setUpdatesEnabled(True)

    @Slot(str, str)
    def add_message(self, level: str, text: str):
        prefix = {"success": "✓", "warning": "!", "error": "✗", "info": "ℹ"}.get(level, "·")
        self._append_log_line(level, f"{prefix} {text}")

    @Slot(object)
    def show_album(self, payload: dict):
        title = str(payload.get("title") or "")
        self.album_label.setText(title if len(title) <= 105 else f"{title[:104]}…")
        self.album_label.setToolTip(" · ".join(part for part in (title, payload.get("subtitle")) if part))
        self.album_label.setVisible(bool(title))
        if self.task_status.text() == tr("正在启动…"):
            self.task_status.setText(tr("上传中"))
        self._live_album_key = str(payload.get("album_key") or "").split(":retry:", 1)[0] or None
        self._live_album_rows = [str(row) for row in payload.get("rows", [])]
        self._render_album_files()

    @Slot(object)
    def show_progress(self, payload: dict):
        ratio = max(0.0, min(float(payload.get("ratio", 0)), 1.0))
        self.progress.setValue(round(ratio * 1000))
        if "transfer_bytes" in payload:
            self.progress.setToolTip(
                tr('源文件进度 {0} / {1}\n观测到的传输量 {2} · 预计处理后总量 {3}').format(self._size_formatter(payload['done_bytes']), self._size_formatter(payload['total_bytes']), self._size_formatter(payload['transfer_bytes']), self._size_formatter(payload['estimated_transfer_total']))
            )
        speed = float(payload.get("speed", 0) or 0)
        self.metrics.setText(
            tr('速度 {0}/s · 剩余 {1} · 文件 {2}/{3} · 已传 {4} / {5}').format(self._size_formatter(speed), self._eta_formatter(payload.get('eta')), payload.get('done_files', 0), payload.get('total_files', 0), self._size_formatter(payload.get('done_bytes', 0)), self._size_formatter(payload.get('total_bytes', 0)))
        )
        active_row = self._queue_rows.get(self._active_task_id)
        if active_row is not None:
            active_row.setText(2, f"{ratio:.0%}")
        if self._selected_task() == self._active_task_id:
            key = str(payload.get("album_key") or "").split(":retry:", 1)[0]
            row = self._album_rows.get(key) if key not in self._settled_albums else None
            if row is not None and "album_ratio" in payload:
                row.setText(3, f"{float(payload['album_ratio']):.0%}")
                self.albums.changed(row)

    @Slot(int)
    def show_rate_limit(self, seconds: int):
        self._cooldown_seconds = seconds
        self._update_transfer_notice()
        self._show_queue_cooldown(seconds or None)

    def set_connection_status(self, label: str, connected: bool):
        self._connection_notice = "" if connected else label
        self._update_transfer_notice()

    def _update_transfer_notice(self):
        cooldown = tr('Telegram 限流，{0} 秒后重试').format(self._cooldown_seconds) if self._cooldown_seconds else ""
        text = " · ".join(part for part in (cooldown, self._connection_notice) if part)
        self.transfer_notice.setText(text)
        self.transfer_notice.setVisible(self._has_transfer and bool(text))

    def _show_queue_cooldown(self, seconds):
        row = self._queue_rows.get(self._active_task_id)
        if row is not None:
            status = tr("上传中") if seconds is None else tr("冷却中")
            row.setText(1, status)
            row.setData(1, Qt.ItemDataRole.UserRole, status)
            row.setForeground(1, QColor(status_color(status)))
            row.setToolTip(1, status if seconds is None else tr('{0} 秒后重试').format(seconds))

    @Slot(object)
    def show_preliminary_progress(self, event):
        size = self._size_formatter
        self.preliminary_metrics.setText(
            tr('预上传 {0} / {1} · {2}/s').format(size(event.uploaded_bytes), size(event.total_bytes), size(event.bytes_per_second))
        )
        self.preliminary_metrics.show()

    def finish_session(self, success: bool, message: str, *, paused=False):
        if success:
            self.progress.setValue(self.progress.maximum())
        self._has_transfer = False
        self._cooldown_seconds = 0
        self._update_transfer_notice()
        self.stop_button.setEnabled(False)
        self.immediate_stop_button.setEnabled(False)
        for widget in (
            self.stop_button, self.immediate_stop_button, self.active_task_label, self.album_label,
            self.metrics, self.attempt_label, self.preliminary_metrics,
        ):
            widget.hide()
        self.task_status.setText(tr("已完成") if success else message)
        if paused:
            self._append_log_line("info", message)
        else:
            self._append_log_line("success" if success else "warning", ("✓ " if success else "! ") + message)

    def refresh_theme(self):
        """Re-apply dynamic theme styling."""
        self.queue_empty.refresh_theme()
        self.album_empty.refresh_theme()
        for row in self._queue_rows.values():
            state = row.data(1, Qt.ItemDataRole.UserRole) or row.text(1)
            row.setForeground(1, QColor(status_color(str(state))))
        for row in self._album_rows.values():
            row.setForeground(1, QColor(status_color(row.text(1))))
        for i in range(self.album_files.count()):
            item = self.album_files.item(i)
            if item is not None:
                state = item.data(Qt.ItemDataRole.UserRole)
                if state:
                    item.setForeground(QColor(status_color(str(state))))
__all__ = ["TaskPage", "format_eta", "format_size", "kind_label"]
