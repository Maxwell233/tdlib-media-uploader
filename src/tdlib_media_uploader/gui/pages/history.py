# -*- coding: utf-8 -*-
"""Modern upload history page with metrics and filtering for Beta 4."""

from __future__ import annotations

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
    existing_directory_for,
    format_local_datetime,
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

    snapshot_changed = Signal(object)  # chronological records, or None after a failed read

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        layout.setSpacing(SPACE["md"])

        header = PageHeader("核对与记录", "历史记录", "每次上传任务的结果、文件数与数据量。")
        self.refresh_btn = refresh_btn = QPushButton("刷新")
        refresh_btn.setObjectName("secondaryButton")
        refresh_btn.setIcon(get_svg_icon("refresh", 12, 12))
        refresh_btn.clicked.connect(self.reload_records)
        self.clear_btn = clear_btn = QPushButton("清空历史")
        clear_btn.setObjectName("dangerGhostButton")
        clear_btn.setIcon(get_svg_icon("delete", 12, 12))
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
        self.total_runs_card = StatCard("历史任务数", "0 次", "最近 100 条记录", icon_name="task", compact=True)
        self.total_files_card = StatCard("已上传文件数", "0 个", "本次新增确认合计", icon_name="image", compact=True)
        self.total_bytes_card = StatCard("已确认源文件大小", "0 B", "仅统计有确认数据的记录", icon_name="database", compact=True)
        for card in (self.total_runs_card, self.total_files_card, self.total_bytes_card):
            metrics_layout.addWidget(card, 1)
        layout.addLayout(metrics_layout)

        panel = Panel("记录")
        # Filter bar
        filter_bar = QHBoxLayout()
        filter_bar.setContentsMargins(0, 0, 0, 0)
        filter_bar.setSpacing(SPACE["xs"])

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按来源目录或说明搜索…")
        self.search_edit.setClearButtonEnabled(True)
        self._search_action = self.search_edit.addAction(
            get_svg_icon("search", 13, 13), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search_edit.textChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.search_edit, 1)

        self.kind_filter = QComboBox()
        self.kind_filter.addItem("全部类型", "all")
        self.kind_filter.addItem("视频", "video")
        self.kind_filter.addItem("图片", "image")
        self.kind_filter.addItem("混合", "mixed")
        self.kind_filter.currentIndexChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.kind_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem("全部结果", "all")
        self.status_filter.addItem("仅成功", "success")
        self.status_filter.addItem("未完成", "failed")
        self.status_filter.addItem("仅已跳过", "skipped")
        self.status_filter.currentIndexChanged.connect(self._apply_filter)
        filter_bar.addWidget(self.status_filter)
        panel.body.addLayout(filter_bar)

        # Main Table
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["时间", "类型", "来源", "文件", "数据量", "结果", "说明"])
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # The explanation column absorbs the remaining width so the table fits
        # the workspace at common window sizes without a horizontal scrollbar.
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._show_selected_details())

        self.empty_state = EmptyState(
            "history", "还没有上传记录", "完成一次上传后，这里会列出每次任务的结果与说明。"
        )
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.empty_state)
        self.table_stack.addWidget(self.table)
        panel.body.addWidget(self.table_stack, 1)
        layout.addWidget(panel, 1)

        self._all_records: list[dict] = []
        self._read_error: str | None = None
        self.reload_records()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "table"):
            self._apply_column_widths()

    def _apply_column_widths(self):
        """Keep compact fixed columns and let 说明 fill the remaining space."""
        viewport_width = self.table.viewport().width()
        source_width = 224 if viewport_width >= 860 else 176
        for column, width in ((0, 136), (1, 60), (2, source_width), (3, 54), (4, 90), (5, 84)):
            self.table.setColumnWidth(column, width)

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
        self.clear_btn.setEnabled(bool(records))
        self._apply_filter()
        self.snapshot_changed.emit(records)

    def _update_metrics(self, records: list[dict] | None):
        if records is None:
            for card in (self.total_runs_card, self.total_files_card, self.total_bytes_card):
                card.set_value("—")
            return
        total_runs = len(records)
        if records and not any("confirmed_files" in r for r in records):
            self.total_runs_card.set_value(f"{total_runs} 次")
            self.total_files_card.set_value("—")
            self.total_bytes_card.set_value("—")
            return
        total_files = sum(int(r.get("confirmed_files", 0) or 0) for r in records)
        total_bytes = sum(int(r.get("confirmed_bytes", 0) or 0) for r in records)

        self.total_runs_card.set_value(f"{total_runs} 次")
        self.total_files_card.set_value(f"{total_files} 个")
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
            is_skipped = str(r.get("status", "")).upper() == "SKIPPED"
            if status_mode == "success" and not is_success:
                continue
            if status_mode == "failed" and is_success:
                continue
            if status_mode == "skipped" and not is_skipped:
                continue
            if query:
                source = str(r.get("source_dir", "")).lower()
                msg = str(r.get("message", "")).lower()
                if query not in source and query not in msg:
                    continue
            filtered.append(r)

        self.table.setRowCount(len(filtered))
        for row, record in enumerate(filtered):
            is_success = bool(record.get("success"))
            raw_status = str(record.get("status", ""))
            status = "成功" if is_success else "停止/失败"
            if raw_status == "SKIPPED":
                status = "已跳过"
            raw_time = record.get("finished_at", record.get("started_at", ""))
            values = [
                format_local_datetime(raw_time),
                _kind_label(record.get("kind", "image")),
                record.get("source_dir", ""),
                str(record.get("total_files", 0)),
                _fmt_size(record.get("total_bytes", 0)),
                status,
                record.get("message", ""),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(raw_time) if column == 0 and raw_time else str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, record)
                if column == 5:
                    item.setForeground(QColor(self._record_color(record)))
                self.table.setItem(row, column, item)

        self._apply_column_widths()
        if self._read_error is not None:
            self.empty_state.set_text("读取历史记录失败", self._read_error)
        elif self._all_records:
            self.empty_state.set_text("没有符合筛选条件的记录", "清除搜索内容或调整类型、结果筛选。")
        else:
            self.empty_state.set_text("还没有上传记录", "完成一次上传后，这里会列出每次任务的结果与说明。")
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
        detail_action = menu.addAction("查看记录详情")
        open_action = menu.addAction("打开来源目录")
        open_action.setEnabled(existing_directory_for(source_dir) is not None)
        copy_action = menu.addAction("复制来源路径")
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
        dialog.setWindowTitle("历史上传记录详情")
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        source_dir = str(record.get("source_dir", "") or "")
        status_label = "已跳过" if record.get("status") == "SKIPPED" else (
            "成功" if record.get("success") else "停止/失败"
        )

        def time_line(label, value):
            shown = format_local_datetime(value)
            raw = str(value or "").strip()
            return f"{label}：{shown}" + (f"（{raw}）" if raw and raw != shown else "")

        summary = QLabel(
            f"媒体类型：{_kind_label(record.get('kind', ''))}\n"
            f"结果：{status_label}\n"
            f"{time_line('开始时间', record.get('started_at'))}\n"
            f"{time_line('结束时间', record.get('finished_at'))}\n"
            f"文件数：{record.get('total_files', 0)} · 总大小：{_fmt_size(record.get('total_bytes', 0))}\n"
            f"来源目录：{source_dir or '—'}"
        )
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(summary)

        detail_box = QPlainTextEdit(str(record.get("message", "") or "无附加说明"))
        detail_box.setReadOnly(True)
        detail_box.setMaximumHeight(160)
        layout.addWidget(detail_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if existing_directory_for(source_dir) is not None:
            open_btn = buttons.addButton("打开来源目录", QDialogButtonBox.ButtonRole.ActionRole)
            open_btn.clicked.connect(lambda: open_in_file_manager(source_dir))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def refresh_theme(self):
        """Update table foreground colors on theme change."""
        self._search_action.setIcon(get_svg_icon("search", size=13))
        self.refresh_btn.setIcon(get_svg_icon("refresh", size=12))
        self.clear_btn.setIcon(get_svg_icon("delete", size=12))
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
        if not self._all_records:
            return
        ans = QMessageBox.question(
            self,
            "确认清空历史",
            "确定要清空所有历史上传记录吗？此操作不可恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        # The confirmation dialog runs an event loop; validate the file again
        # before replacing it even if the table showed a valid snapshot.
        try:
            _load_history()
        except (OSError, ValueError) as exc:
            self.reload_records()
            message = f"无法清空历史：读取失败。{exc}"
        else:
            try:
                _save_history([])
            except (OSError, ValueError, TypeError) as exc:
                message = f"无法清空历史：写入失败。{exc}"
            else:
                self.set_write_notice("")
                self.reload_records()
                return
        self.set_write_notice(message)
        write_app_log("ERROR", message, source="ui/history")


__all__ = ["HistoryPage"]
