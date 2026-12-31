# -*- coding: utf-8 -*-
"""Modern upload history page with metrics and filtering for Beta 4."""

from __future__ import annotations

from ...i18n import tr, label as display

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.logging import write_app_log
from ..components.cards import StatCard
from ..components.primitives import ElidedLabel, EmptyState, PageHeader, Panel
from ..history_service import load_history, save_history
from ..icons import get_svg_icon
from ..theme import SPACE, status_color
from ..tools import (
    apply_capped_column_widths,
    existing_directory_for,
    format_size,
    kind_label,
    open_in_file_manager,
)


_kind_label = kind_label
_load_history = load_history
_save_history = save_history
_fmt_size = format_size


class HistoryPage(QWidget):
    """Modern upload session history viewer with aggregated metrics and filter controls."""

    rescan_requested = Signal(object)
    message_requested = Signal(object, object, bool)
    snapshot_changed = Signal(object)  # chronological records, or None after a failed read

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        layout.setSpacing(SPACE["md"])

        header = PageHeader(tr("核对与记录"), tr("历史记录"), tr("每次上传任务的结果、文件数与数据量。"))
        self.refresh_btn = refresh_btn = QPushButton(tr("刷新"))
        refresh_btn.setObjectName("secondaryButton")
        refresh_btn.setIcon(get_svg_icon("refresh", 14, 14))
        refresh_btn.clicked.connect(self.reload_records)
        self.clear_btn = clear_btn = QPushButton(tr("清空历史"))
        clear_btn.setObjectName("dangerGhostButton")
        clear_btn.setIcon(get_svg_icon("delete", 14, 14))
        clear_btn.clicked.connect(self._clear_history)
        header.actions.addWidget(refresh_btn)
        header.actions.addWidget(clear_btn)
        layout.addWidget(header)
        self.write_notice = ElidedLabel()
        self.write_notice.setObjectName("configStatus")
        self.write_notice.setProperty("status", "danger")
        self.write_notice.hide()
        layout.addWidget(self.write_notice)

        # Summary metrics
        metrics_layout = QHBoxLayout()
        metrics_layout.setContentsMargins(0, 0, 0, 0)
        metrics_layout.setSpacing(SPACE["sm"])
        self.total_runs_card = StatCard(tr("历史任务数"), tr("0 次"), tr("最近 100 条记录"), icon_name="task")
        self.total_files_card = StatCard(tr("已上传文件数"), tr("0 个"), tr("本次新增确认合计"), icon_name="image")
        self.total_bytes_card = StatCard(tr("已确认源文件大小"), "0 B", tr("仅统计有确认数据的记录"), icon_name="database")
        for card in (self.total_runs_card, self.total_files_card, self.total_bytes_card):
            metrics_layout.addWidget(card, 1)
        layout.addLayout(metrics_layout)

        panel = Panel(tr("记录"))
        # Filter bar
        filter_bar = QHBoxLayout()
        filter_bar.setContentsMargins(0, 0, 0, 0)
        filter_bar.setSpacing(SPACE["xs"])

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("按文件、来源目录、目标 ID 或说明搜索…"))
        self.search_edit.setClearButtonEnabled(True)
        self._search_action = self.search_edit.addAction(
            get_svg_icon("search", 15, 15), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search_edit.textChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.search_edit, 1)

        self.kind_filter = QComboBox()
        self.kind_filter.addItem(tr("全部类型"), "all")
        self.kind_filter.addItem(tr("视频"), "video")
        self.kind_filter.addItem(tr("图片"), "image")
        self.kind_filter.addItem(tr("混合"), "mixed")
        self.kind_filter.currentIndexChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.kind_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem(tr("全部结果"), "all")
        self.status_filter.addItem(tr("仅成功"), "success")
        self.status_filter.addItem(tr("未完成"), "failed")
        from ...i18n import label
        self.status_filter.addItem(label("仅已跳过", "Skipped only"), "skipped")
        self.status_filter.currentIndexChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.status_filter)
        archive = QPushButton(display("历史库 / CSV", "Archive / CSV"))
        archive.clicked.connect(self.open_archive)
        filter_bar.addWidget(archive)
        panel.body.addLayout(filter_bar)

        # Main Table
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([tr("时间"), tr("类型"), tr("来源"), tr("文件"), tr("数据量"), tr("结果"), tr("说明")])
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._show_selected_details())

        self.empty_state = EmptyState(
            "history", tr("还没有上传记录"), tr("完成一次上传后，这里会列出每次任务的结果与说明。")
        )
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.empty_state)
        self.table_stack.addWidget(self.table)
        panel.body.addWidget(self.table_stack, 1)
        layout.addWidget(panel, 1)

        self._all_records: list[dict] = []
        self._read_error: str | None = None
        self.reload_records()

    def open_archive(self):
        from ..archive_dialog import ArchiveDialog
        ArchiveDialog(self).exec()

    def reload_records(self):
        try:
            records = _load_history()
            self._update_metrics(records)
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            self._read_error = str(exc) or type(exc).__name__
            records = None
            self._update_metrics(None)
        else:
            self._read_error = None
        self._all_records = list(reversed(records or []))
        from ..history_service import has_completed
        self.clear_btn.setEnabled(records is not None and (bool(records) or has_completed()))
        self._apply_filter()
        self.snapshot_changed.emit(records)

    def _update_metrics(self, records: list[dict] | None):
        if records is None:
            for card in (self.total_runs_card, self.total_files_card, self.total_bytes_card):
                card.set_value("—")
            return
        total_runs = len(records)
        if records and not any("confirmed_files" in r for r in records):
            self.total_runs_card.set_value(tr('{0} 次').format(total_runs))
            self.total_files_card.set_value("—")
            self.total_bytes_card.set_value("—")
            return
        total_files = sum(int(r.get("confirmed_files", 0) or 0) for r in records)
        total_bytes = sum(int(r.get("confirmed_bytes", 0) or 0) for r in records)

        self.total_runs_card.set_value(tr('{0} 次').format(total_runs))
        self.total_files_card.set_value(tr('{0} 个').format(total_files))
        self.total_bytes_card.set_value(_fmt_size(total_bytes))

    def _apply_filter(self):
        query = self.search_edit.text().strip().lower()
        kind = self.kind_filter.currentData()
        status_mode = self.status_filter.currentData()

        filtered = []
        for r in self._all_records:
            if kind != "all" and str(r.get("kind", "")).lower() != kind:
                continue
            is_success = bool(r.get("success"))
            if status_mode == "skipped" and r.get("status") != "SKIPPED":
                continue
            if status_mode == "success" and not is_success:
                continue
            if status_mode == "failed" and (is_success or r.get("outcome") in {"WINDOW_CLOSED","CANCELLED"}):
                continue
            if query:
                source = str(r.get("source_dir", "")).lower()
                msg = str(r.get("message", "")).lower()
                target = str(r.get("target", "")).lower()
                if query not in source and query not in msg and query not in target and not any(
                        query in name.lower() for name, _ in r.get("receipts", ())):
                    continue
            filtered.append(r)

        self.table.setRowCount(len(filtered))
        for row, record in enumerate(filtered):
            is_success = bool(record.get("success"))
            raw_status = str(record.get("status", ""))
            status = tr("成功") if is_success else tr("停止/失败")
            if record.get("outcome") == "WINDOW_CLOSED":
                status = display("等待下一时段", "Waiting for next window")
            elif record.get("outcome") == "CANCELLED":
                status = display("已停止", "Stopped")
            if raw_status == "SKIPPED":
                status = tr("已跳过")
            values = [
                record.get("finished_at", record.get("started_at", "")),
                _kind_label(record.get("kind", "image")),
                record.get("source_dir", ""),
                str(record.get("total_files", 0)),
                _fmt_size(record.get("total_bytes", 0)),
                status,
                record.get("message", ""),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, record)
                if column == 5:
                    item.setForeground(QColor(self._record_color(record)))
                self.table.setItem(row, column, item)

        apply_capped_column_widths(
            self.table,
            max_widths={0: 175, 2: 280, 6: 320},
            min_widths={1: 68, 3: 64, 4: 86, 5: 84},
        )
        if self._read_error is not None:
            self.empty_state.set_text(tr("读取历史记录失败"), self._read_error)
        elif self._all_records:
            self.empty_state.set_text(tr("没有符合筛选条件的记录"), tr("清除搜索内容或调整类型、结果筛选。"))
        else:
            self.empty_state.set_text(tr("还没有上传记录"), tr("完成一次上传后，这里会列出每次任务的结果与说明。"))
        self.table_stack.setCurrentWidget(self.table if filtered else self.empty_state)

    @staticmethod
    def _record_color(record):
        if record.get("status") == "SKIPPED":
            return status_color("SKIPPED")
        return status_color("SUCCESS" if record.get("success") else "WARNING")

    def _selected_record(self) -> dict | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return value if isinstance(value, dict) else None

    def _show_context_menu(self, pos):
        record = self._selected_record()
        if record is None:
            return
        source_dir = str(record.get("source_dir", "") or "")
        menu = QMenu(self)
        detail_action = menu.addAction(tr("查看记录详情"))
        open_action = menu.addAction(tr("打开来源目录"))
        open_action.setEnabled(existing_directory_for(source_dir) is not None)
        copy_action = menu.addAction(tr("复制来源路径"))
        copy_action.setEnabled(bool(source_dir))
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == detail_action:
            self._show_selected_details()
        elif chosen == open_action:
            open_in_file_manager(source_dir)
        elif chosen == copy_action:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(source_dir)

    def _show_selected_details(self):
        record = self._selected_record()
        if record is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("历史上传记录详情"))
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        source_dir = str(record.get("source_dir", "") or "")
        status_label = tr("已跳过") if record.get("status") == "SKIPPED" else (
            tr("成功") if record.get("success") else tr("停止/失败")
        )
        if record.get("outcome") == "WINDOW_CLOSED":
            status_label = display("等待下一时段", "Waiting for next window")
        summary = QLabel(
            tr('媒体类型：{0}\n结果：{1}\n开始时间：{2}\n结束时间：{3}\n文件数：{4} · 总大小：{5}\n来源目录：{6}').format(_kind_label(record.get('kind', '')), status_label, record.get('started_at', '—'), record.get('finished_at', '—'), record.get('total_files', 0), _fmt_size(record.get('total_bytes', 0)), source_dir or '—')
        )
        if type(record.get("bytes_per_second")) is int:
            summary.setText(summary.text() + display("\n平均处理速度 ", "\nAverage throughput ") +
                            _fmt_size(record["bytes_per_second"]) + "/s")
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(summary)

        detail_box = QPlainTextEdit(str(record.get("message", "") or tr("无附加说明")))
        detail_box.setReadOnly(True)
        detail_box.setMaximumHeight(160)
        layout.addWidget(detail_box)

        if record.get("receipts"):
            files = QComboBox()
            files.setEditable(True)
            files.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            for name, mid in record["receipts"]:
                files.addItem(name, str(mid))
            layout.addWidget(files)
            for label, copy in ((tr("打开 Telegram 消息"), False), (tr("复制消息链接"), True)):
                action = QPushButton(label)
                def request(_checked=False, copy_link=copy):
                    index = files.findText(files.currentText())
                    if index >= 0:
                        dialog.accept()
                        self.message_requested.emit(record, int(files.itemData(index)), copy_link)
                action.clicked.connect(request)
                layout.addWidget(action)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if existing_directory_for(source_dir) is not None:
            open_btn = buttons.addButton(tr("打开来源目录"), QDialogButtonBox.ButtonRole.ActionRole)
            open_btn.clicked.connect(lambda: open_in_file_manager(source_dir))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def refresh_theme(self):
        """Update table foreground colors on theme change."""
        self._search_action.setIcon(get_svg_icon("search", size=15))
        self.refresh_btn.setIcon(get_svg_icon("refresh", size=14))
        self.clear_btn.setIcon(get_svg_icon("delete", size=14))
        self.empty_state.refresh_theme()
        for card in (self.total_runs_card, self.total_files_card, self.total_bytes_card):
            card.refresh_theme()
        for row in range(self.table.rowCount()):
            record = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            self.table.item(row, 5).setForeground(QColor(self._record_color(record)))

    def set_write_notice(self, message: str):
        self.write_notice.setText(message)
        self.write_notice.setVisible(bool(message))

    def _clear_history(self):
        from ...i18n import label
        from ..history_service import _read_legacy
        if not self.clear_btn.isEnabled():
            return
        ans = QMessageBox.question(
            self,
            tr("确认清空历史"),
            label("清空上传历史、已完成任务及断点，允许原文件重新上传？自动上传规则将暂停。保留未确认发送保护，不删除 Telegram 消息。此操作不可撤销。",
                  "Clear history, finished tasks and checkpoints to allow re-upload? Watch rules will pause. Unconfirmed sends and Telegram messages are preserved. This cannot be undone."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        # The confirmation dialog runs an event loop; validate the file again
        # before replacing it even if the table showed a valid snapshot.
        try:
            host = self.window()
            if hasattr(host, "queue") and (host.worker or host.scanners or host.queue.committing
                    or host.automation.job or host.queue.recovery_busy or host._target_check_worker
                    or host._cache_clear_worker or host.messages_page.worker or not host._can_clear_all()):
                self.set_write_notice(label("请先等待任务结束或处理未完成任务", "Finish or resolve open tasks first"))
                return
            _read_legacy()
            _load_history()
        except (OSError, ValueError) as exc:
            self.reload_records()
            self.clear_btn.setEnabled(False)
            message = tr('无法清空历史：读取失败。{0}').format(exc)
        else:
            try:
                _save_history([])
            except (OSError, ValueError, TypeError) as exc:
                message = tr('无法清空历史：写入失败。{0}').format(exc)
            else:
                if hasattr(host, "queue"):
                    host.queue.clear_finished()
                    host.automation.refresh()
                    host._invalidate_previews()
                self.set_write_notice("")
                self.reload_records()
                return
        self.set_write_notice(message)
        write_app_log("ERROR", message, source="ui/history")


__all__ = ["HistoryPage"]
