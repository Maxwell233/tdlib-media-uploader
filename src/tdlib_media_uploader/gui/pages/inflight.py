# -*- coding: utf-8 -*-
"""Review unconfirmed Telegram uploads by Album."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...upload.auto_resend import AUTO_RESEND_LIMIT, load_history
from ...upload.manual_review import load_history as load_manual_history
from ...upload.resend_service import (
    item_paths as _service_item_paths,
    source_text as _service_source_text,
    summarize_record as _service_summarize_record,
    target_label as _service_target_label,
)
from ..components.primitives import EmptyState, PageHeader, Panel
from ..icons import get_svg_icon
from ..theme import SPACE, THEME, status_color
from ..tools import (
    apply_capped_column_widths,
    existing_directory_for,
    kind_label as _kind_label,
    open_in_file_manager,
)


class InflightPage(QWidget):
    """Review send attempts whose Telegram result was not confirmed."""

    reconciliation_requested = Signal(object, bool)
    auto_reconcile_requested = Signal(object)  # list[dict] of records to verify read-only
    records_changed = Signal(object)  # int after a successful read, None when unknown
    resend_policy_changed = Signal(bool)

    def __init__(self, parent=None, *, load_on_init=True, preferences=None):
        super().__init__(parent)
        self.preferences = preferences
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])
        # Do not let wide review tables or tall review panels inflate the shared
        # stacked widget's minimum size (pages must stay reachable at minimum window size).
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        self.header = PageHeader("核对与记录", "未确认上传", "尚未读取待核对记录。")
        self.hint = self.header.subtitle
        self.record_count: int | None = None
        layout.addWidget(self.header)

        # The two mutually exclusive mode choices live inside their own cards below.
        saved_options = preferences.get_inflight_options() if preferences is not None else {}
        self._saved_auto_resend = bool(saved_options.get("auto_resend", False))

        # Explanation banner
        banner = QFrame()
        banner.setObjectName("bannerFrame")
        banner.setProperty("tone", "warning")
        banner_layout = QVBoxLayout(banner)
        banner_layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        self.banner_text.setObjectName("mutedLabel")
        banner_layout.addWidget(self.banner_text)
        layout.addWidget(banner)
        self.banner = banner
        # The warning is only meaningful when there really are records to review.
        banner.setVisible(False)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACE["sm"])
        # Equal-width columns; automatic processing on the left, manual on the right.
        body.addWidget(self._build_auto_panel(), 1)
        body.addWidget(self._build_manual_panel(), 1)
        layout.addLayout(body, 1)
        self._auto_history_entries: list[dict] = []
        self._manual_history_entries: list[dict] = []

        self._auto_busy = False

        self.table.itemSelectionChanged.connect(self._update_actions)
        self._apply_policy_ui()
        if load_on_init:
            self.reload_records()

    @staticmethod
    def _entry_processed(entry: Mapping, *, manual: bool) -> bool:
        """Prefer explicit ``resolved`` flag; fall back to legacy wording only when absent."""
        resolved = entry.get("resolved")
        if isinstance(resolved, bool):
            return resolved
        if manual:
            return True
        action = str(entry.get("action", ""))
        return not any(word in action for word in ("达到上限", "结案失败", "需重新扫描"))

    @staticmethod
    def _set_state_cell(cell: QTableWidgetItem, processed: bool):
        """Render a green '已处理' or yellow '未处理' status cell."""
        cell.setText("已处理" if processed else "未处理")
        cell.setForeground(QColor(THEME.success_text if processed else THEME.warning_text))
        cell.setBackground(QColor(THEME.success_bg if processed else THEME.warning_bg))

    @staticmethod
    def _configure_history_table(table: QTableWidget, headers: list[str]):
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)

    @staticmethod
    def _empty_hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("mutedLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return label

    def _build_manual_panel(self) -> QWidget:
        panel = Panel("手动处理记录", padding=(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"]))
        self.manual_summary = QLabel("")
        self.manual_summary.setObjectName("mutedLabel")
        panel.header.addWidget(self.manual_summary)
        # Refresh sits at the top of the card, above the mode choice and records.
        self.refresh_button = QPushButton("刷新列表")
        self.refresh_button.setObjectName("secondaryButton")
        self.refresh_button.setIcon(get_svg_icon("refresh", size=12))
        self.refresh_button.clicked.connect(self.reload_records)
        panel.header.addWidget(self.refresh_button)

        self.manual_mode_check = QRadioButton("手动处理（核对后人工确认）")
        self.manual_mode_check.setObjectName("modeOptionCheck")
        self.manual_mode_check.blockSignals(True)
        self.manual_mode_check.setChecked(not self._saved_auto_resend)
        self.manual_mode_check.blockSignals(False)
        self.manual_mode_check.setToolTip("通过 Telegram 只读核实未确认的 Album，再人工确认是否送达。")
        self.manual_mode_check.toggled.connect(
            lambda checked: self._on_mode_changed(auto=False, checked=checked)
        )
        panel.body.addWidget(self.manual_mode_check)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            [
                "处理状态",
                "媒体类型",
                "文件/Album 摘要",
                "状态",
                "创建时间",
                "最后更新",
                "Telegram 目标",
                "源文件目录/路径",
                "文件数",
                "错误信息",
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._show_record_details())

        self.empty_state = EmptyState(
            "check",
            "没有未确认的上传记录",
            "当前读取到的记录中没有需要核对的 Album。",
        )
        self.read_error = EmptyState(
            "info", "读取未确认记录失败", "当前无法确认是否有待核对记录。", "重试读取",
        )
        self.read_error.action_button.clicked.connect(self.reload_records)
        self.pending_read = EmptyState("inflight", "待核对数量未知", "读取记录后会显示需要核对的 Album。")
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.pending_read)
        self.table_stack.addWidget(self.empty_state)
        self.table_stack.addWidget(self.read_error)
        self.table_stack.addWidget(self.table)
        panel.body.addWidget(self.table_stack, 3)

        processed_title = QLabel("人工处理历史（双击查看详情）")
        processed_title.setObjectName("mutedLabel")
        panel.body.addWidget(processed_title)
        self.manual_history_table = QTableWidget(0, 7)
        self._configure_history_table(
            self.manual_history_table,
            ["处理状态", "时间", "媒体类型", "文件/Album", "处理动作", "Telegram 目标", "说明"],
        )
        self.manual_history_empty = self._empty_hint("暂无人工处理记录")
        self.manual_history_stack = QStackedWidget()
        self.manual_history_stack.addWidget(self.manual_history_empty)
        self.manual_history_stack.addWidget(self.manual_history_table)
        self.manual_history_stack.setCurrentWidget(self.manual_history_empty)
        self.manual_history_table.cellDoubleClicked.connect(
            lambda row, _c: self._show_history_entry(row, auto=False)
        )
        panel.body.addWidget(self.manual_history_stack, 2)

        # Manual review actions belong inside the manual processing column.
        actions_box = QWidget()
        actions_col = QVBoxLayout(actions_box)
        actions_col.setContentsMargins(0, 0, 0, 0)
        actions_col.setSpacing(SPACE["xs"])
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(SPACE["xs"])
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(SPACE["xs"])
        self.detail_button = QPushButton("查看详情")
        self.detail_button.setObjectName("secondaryButton")
        self.detail_button.setEnabled(False)
        self.detail_button.clicked.connect(self._show_record_details)

        self.auto_button = QPushButton("自动核对")
        self.auto_button.setObjectName("secondaryButton")
        self.auto_button.setEnabled(False)
        self.auto_button.clicked.connect(self._request_auto_reconcile)

        self.auto_all_button = QPushButton("自动核对全部")
        self.auto_all_button.setObjectName("secondaryButton")
        self.auto_all_button.setEnabled(False)
        self.auto_all_button.clicked.connect(self._request_auto_reconcile_all)

        self.sent_button = QPushButton("标记为已发送")
        self.sent_button.setObjectName("primaryButton")
        self.sent_button.setIcon(get_svg_icon("check", size=12, color=THEME.accent_text))
        self.sent_button.clicked.connect(lambda: self._emit_choice(True))

        self.not_sent_button = QPushButton("允许重新上传")
        self.not_sent_button.setObjectName("dangerButton")
        self.not_sent_button.clicked.connect(lambda: self._emit_choice(False))

        for btn in (self.detail_button, self.auto_button, self.auto_all_button):
            row1.addWidget(btn)
        row1.addStretch(1)
        for btn in (self.sent_button, self.not_sent_button):
            row2.addWidget(btn)
        row2.addStretch(1)
        actions_col.addLayout(row1)
        actions_col.addLayout(row2)
        panel.body.addWidget(actions_box)
        return panel

    def _build_auto_panel(self) -> QWidget:
        panel = Panel("自动处理记录", padding=(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"]))
        self.history_button = QPushButton("刷新列表")
        self.history_button.setObjectName("secondaryButton")
        self.history_button.setIcon(get_svg_icon("refresh", size=12))
        self.history_button.setToolTip("刷新自动处理与人工处理记录")
        self.history_button.clicked.connect(self.reload_records)
        panel.header.addWidget(self.history_button)
        self.auto_resend_check = QRadioButton("自动重发（未确认按未发送处理）")
        self.auto_resend_check.setObjectName("modeOptionCheck")
        self.auto_resend_check.blockSignals(True)
        self.auto_resend_check.setChecked(self._saved_auto_resend)
        self.auto_resend_check.blockSignals(False)
        self.auto_resend_check.setToolTip(
            "勾选后跳过 Telegram 只读核对：系统不确定是否送达时统一按未发送处理，"
            "不弹核对提示并自动重新发送（可能产生重复消息）；同一范围最多自动重发 "
            f"{AUTO_RESEND_LIMIT} 次以防死循环。"
        )
        self.auto_resend_check.toggled.connect(
            lambda checked: self._on_mode_changed(auto=True, checked=checked)
        )
        panel.body.addWidget(self.auto_resend_check)

        self.auto_history_table = QTableWidget(0, 7)
        self._configure_history_table(
            self.auto_history_table,
            ["处理状态", "时间", "媒体类型", "文件/Album", "Telegram 目标", "系统处理", "次数/说明"],
        )
        self.auto_history_empty = self._empty_hint("暂无系统自动处理记录")
        self.auto_history_stack = QStackedWidget()
        self.auto_history_stack.addWidget(self.auto_history_empty)
        self.auto_history_stack.addWidget(self.auto_history_table)
        self.auto_history_stack.setCurrentWidget(self.auto_history_empty)
        self.auto_history_table.cellDoubleClicked.connect(
            lambda row, _c: self._show_history_entry(row, auto=True)
        )
        panel.body.addWidget(self.auto_history_stack, 1)
        return panel

    def _refresh_history_tables(self):
        """Populate both history tables with green processed / yellow pending pills."""
        manual = list(reversed(load_manual_history()))
        self._manual_history_entries = manual
        self.manual_history_table.setRowCount(len(manual))
        manual_pending = 0
        for row, entry in enumerate(manual):
            processed = self._entry_processed(entry, manual=True)
            if not processed:
                manual_pending += 1
            values = [
                "已处理" if processed else "未处理",
                entry.get("time", ""),
                _kind_label(entry.get("kind", "unknown")),
                entry.get("album", ""),
                entry.get("action", ""),
                entry.get("target", ""),
                entry.get("detail", ""),
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                if column == 0:
                    self._set_state_cell(cell, processed)
                self.manual_history_table.setItem(row, column, cell)
        apply_capped_column_widths(
            self.manual_history_table,
            max_widths={1: 140, 2: 70, 3: 180, 4: 110, 5: 150, 6: 220},
            min_widths={0: 72},
        )
        self.manual_history_stack.setCurrentWidget(
            self.manual_history_table if manual else self.manual_history_empty
        )
        manual_done = len(manual) - manual_pending
        self.manual_summary.setText(
            f"未处理 {(self.record_count or 0) + manual_pending} · 已处理 {manual_done}"
            if self.record_count is not None else f"已处理 {manual_done}"
        )

        auto = list(reversed(load_history()))
        self._auto_history_entries = auto
        self.auto_history_table.setRowCount(len(auto))
        for row, entry in enumerate(auto):
            action = str(entry.get("action", ""))
            processed = self._entry_processed(entry, manual=False)
            values = [
                "已处理" if processed else "未处理",
                entry.get("time", ""),
                _kind_label(entry.get("kind", "unknown")),
                entry.get("album", ""),
                entry.get("target", ""),
                action,
                f"第 {entry.get('attempt', '—')} 次" if entry.get("attempt") else str(entry.get("detail", "")),
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                if column == 0:
                    self._set_state_cell(cell, processed)
                self.auto_history_table.setItem(row, column, cell)
        apply_capped_column_widths(
            self.auto_history_table,
            max_widths={1: 118, 2: 66, 3: 150, 4: 150, 5: 200, 6: 200},
            min_widths={0: 72},
        )
        self.auto_history_table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.Stretch
        )
        self.auto_history_stack.setCurrentWidget(
            self.auto_history_table if auto else self.auto_history_empty
        )

    def is_auto_resend(self) -> bool:
        return self.auto_resend_check.isChecked()

    def _on_policy_toggled(self, checked: bool):
        """Backward-compatible alias for the auto-resend mode checkbox."""
        self._on_mode_changed(auto=True, checked=checked)

    def _on_mode_changed(self, auto: bool, checked: bool):
        """Two cards are mutually exclusive; exactly one mode stays selected."""
        source = self.auto_resend_check if auto else getattr(self, "manual_mode_check", None)
        other = getattr(self, "manual_mode_check", None) if auto else getattr(self, "auto_resend_check", None)
        if not checked:
            if source is not None and not source.isChecked():
                source.blockSignals(True)
                source.setChecked(True)
                source.blockSignals(False)
            return
        if other is not None and other.isChecked():
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
        if self.preferences is not None:
            from ...upload.auto_resend import reset_all_counts

            options = self.preferences.get_inflight_options()
            options["auto_resend"] = bool(auto)
            self.preferences.save_inflight_options(options)
            # Switching policy starts a fresh automatic-resend budget.
            reset_all_counts()
        self._apply_policy_ui()
        self.resend_policy_changed.emit(bool(auto))

    def _apply_policy_ui(self):
        auto_resend = self.is_auto_resend()
        self.banner.setProperty("tone", "danger" if auto_resend else "warning")
        self.banner_text.setText(
            "已开启「未确认结果按未发送处理，自动重发」：系统不确定是否送达时直接按未发送处理，"
            "不弹出核对提示，并由系统自动重新发送，可能收到重复消息。\n"
            f"同一上传范围最多自动重发 {AUTO_RESEND_LIMIT} 次；达到上限后保留保护记录。"
            if auto_resend else
            "未收到确认的媒体组可能已经送达。为避免重复发送，可先点「自动核对」由 Telegram 只读核实；\n"
            "核实不出结果时再人工核对整组文件，选择「标记为已发送」或「允许重新上传」。"
        )
        for button in (self.auto_button, self.auto_all_button):
            button.setToolTip(
                "自动重发模式下不执行只读核对；切换到「手动处理」后可手动核对。"
                if auto_resend else ""
            )
        self._update_actions()

    def _apply_column_visibility(self):
        """Hide secondary columns per panel width so primary columns stay readable."""
        width = self.table.width()
        self.table.setColumnHidden(9, width < 900)   # 错误信息
        self.table.setColumnHidden(5, width < 820)   # 最后更新
        self.table.setColumnHidden(7, width < 760)   # 源文件目录/路径
        self.table.setColumnHidden(4, width < 680)   # 创建时间
        self.table.setColumnHidden(8, width < 720)   # 文件数

        # Equal-width columns are narrower; prioritise status, summary and action.
        manual_width = self.manual_history_table.width()
        self.manual_history_table.setColumnHidden(5, manual_width < 780)  # Telegram 目标
        self.manual_history_table.setColumnHidden(6, manual_width < 680)  # 说明
        self.manual_history_table.setColumnHidden(1, manual_width < 640)  # 时间
        self.manual_history_table.setColumnHidden(2, manual_width < 520)  # 媒体类型

        auto_width = self.auto_history_table.width()
        self.auto_history_table.setColumnHidden(4, auto_width < 780)      # Telegram 目标
        self.auto_history_table.setColumnHidden(6, auto_width < 680)      # 次数/说明
        self.auto_history_table.setColumnHidden(1, auto_width < 640)      # 时间
        self.auto_history_table.setColumnHidden(2, auto_width < 520)      # 媒体类型

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_column_visibility()

    @staticmethod
    def _item_paths(record: Mapping) -> list[str]:
        return _service_item_paths(record)

    @staticmethod
    def _filename(path: str) -> str:
        from ...upload.resend_service import filename_of

        return filename_of(path)

    @staticmethod
    def _summary(record: Mapping) -> str:
        return _service_summarize_record(record)

    @staticmethod
    def _source_text(paths: list[str]) -> str:
        return _service_source_text(paths)

    @staticmethod
    def _status_text(status: str) -> str:
        return {
            "PREPARED": "待确认 / 尚未完成发送",
            "SUBMITTED": "已提交 / 等待确认",
            "UNKNOWN": "未确认 / 禁止自动重试",
            "CONFIRMED": "Telegram 已确认 / 本地断点待修复",
            "CORRUPT": "损坏的上传记录",
        }.get(str(status).upper(), str(status or "未知"))

    @staticmethod
    def _target_text(record: Mapping) -> str:
        return _service_target_label(record)

    def _selected_record(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return value if isinstance(value, dict) else None

    def set_review_blocked(self, blocked):
        self._review_blocked = blocked
        self._update_actions()

    def set_auto_busy(self, busy: bool):
        """Disable review actions while a read-only verification is running."""

        self._auto_busy = bool(busy)
        self._update_actions()

    def _update_actions(self):
        blocked = bool(getattr(self, "_review_blocked", False) or getattr(self, "_auto_busy", False))
        record = None if blocked else self._selected_record()
        selected = self._selected_record()
        if hasattr(self, "detail_button"):
            self.detail_button.setEnabled(selected is not None)
        status = str(record.get("status", "")).upper() if record else ""
        self.sent_button.setEnabled(record is not None and status != "CORRUPT")
        self.not_sent_button.setEnabled(status in {"PREPARED", "SUBMITTED", "UNKNOWN"})
        if hasattr(self, "auto_button"):
            auto_resend = self.is_auto_resend()
            self.auto_button.setEnabled(not auto_resend and record is not None and status != "CORRUPT")
            self.auto_all_button.setEnabled(not auto_resend and not blocked and bool(self.record_count))

    def _request_auto_reconcile(self):
        record = None if getattr(self, "_review_blocked", False) else self._selected_record()
        if isinstance(record, dict):
            self.auto_reconcile_requested.emit([record])

    def _request_auto_reconcile_all(self):
        if getattr(self, "_review_blocked", False) or getattr(self, "_auto_busy", False):
            return
        records = [
            self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            for row in range(self.table.rowCount())
            if self.table.item(row, 0) is not None
        ]
        records = [record for record in records if isinstance(record, dict)]
        if records:
            self.auto_reconcile_requested.emit(records)

    def _show_context_menu(self, pos):
        record = self._selected_record()
        if record is None:
            return
        paths = self._item_paths(record)
        source_dir = self._source_text(paths) if paths else ""
        directory = existing_directory_for(paths[0]) if paths else None
        menu = QMenu(self)
        detail_action = menu.addAction("查看组内文件与详情")
        open_action = menu.addAction("打开所在目录")
        open_action.setEnabled(directory is not None)
        copy_action = menu.addAction("复制源目录路径")
        copy_action.setEnabled(bool(source_dir) and paths != [])
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen == detail_action:
            self._show_record_details()
        elif chosen == open_action and directory is not None:
            open_in_file_manager(directory)
        elif chosen == copy_action and paths:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(str(directory or source_dir))

    def _show_record_details(self):
        record = self._selected_record()
        if record is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("未确认上传记录详情")
        dialog.setMinimumSize(580, 420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        status = str(record.get("status", "")).upper()
        paths = self._item_paths(record)
        info = QLabel(
            f"媒体类型：{_kind_label(record.get('kind', 'unknown'))} · "
            f"状态：{self._status_text(status)}\n"
            f"Telegram 目标：{self._target_text(record)}\n"
            f"创建时间：{record.get('created_at', '—')} · 最后更新：{record.get('updated_at', '—')}\n"
            f"源目录：{self._source_text(paths)}"
        )
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(info)

        files_list = QListWidget()
        item_results = record.get("item_results") or ()
        per_item_state = {
            entry.get("index"): str(entry.get("status", ""))
            for entry in item_results
            if isinstance(entry, Mapping)
        }
        state_labels = {"succeeded": "已送达", "failed": "失败", "pending": "待确认"}
        for idx, path_str in enumerate(paths):
            item_state = per_item_state.get(idx)
            suffix = f" [{state_labels.get(item_state, item_state)}]" if item_state else ""
            files_list.addItem(f"{idx + 1}. {path_str}{suffix}")
        if not paths:
            files_list.addItem("（无文件明细：旧版记录或记录已损坏）")
        layout.addWidget(files_list, 1)

        err_text = str(record.get("error", "") or "")
        if err_text:
            err_box = QPlainTextEdit(err_text)
            err_box.setReadOnly(True)
            err_box.setMaximumHeight(96)
            layout.addWidget(err_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if paths and existing_directory_for(paths[0]) is not None:
            open_btn = buttons.addButton("打开所在目录", QDialogButtonBox.ButtonRole.ActionRole)
            open_btn.clicked.connect(lambda: open_in_file_manager(paths[0]))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _show_history_entry(self, row: int, *, auto: bool):
        """Show full details for a double-clicked automatic or manual history row."""
        entries = self._auto_history_entries if auto else self._manual_history_entries
        if row < 0 or row >= len(entries):
            return
        entry = entries[row]
        action = str(entry.get("action", ""))
        processed = self._entry_processed(entry, manual=not auto)
        fields = [
            ("处理状态", "已处理" if processed else "未处理"),
            ("时间", entry.get("time", "—")),
            ("媒体类型", _kind_label(entry.get("kind", "unknown"))),
            ("文件/Album", entry.get("album", "—")),
        ]
        if auto:
            fields.extend([
                ("Telegram 目标", entry.get("target", "—")),
                ("系统处理", action or "—"),
                (
                    "次数/说明",
                    f"第 {entry.get('attempt')} 次"
                    if entry.get("attempt") else str(entry.get("detail", "—")),
                ),
            ])
        else:
            fields.extend([
                ("处理动作", action or "—"),
                ("Telegram 目标", entry.get("target", "—")),
                ("说明", entry.get("detail", "—")),
            ])
        dialog = QDialog(self)
        dialog.setWindowTitle("系统自动处理记录详情" if auto else "人工处理记录详情")
        dialog.setMinimumSize(520, 300)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        detail_box = QPlainTextEdit("\n".join(f"{label}：{value}" for label, value in fields))
        detail_box.setReadOnly(True)
        detail_box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(detail_box, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _emit_choice(self, sent: bool):
        if getattr(self, "_review_blocked", False):
            return
        record = self._selected_record()
        if record is None:
            QMessageBox.information(self, "请选择记录", "请先选择一条未确认上传记录。")
            return
        status = str(record.get("status", "")).upper()
        if status == "CORRUPT":
            QMessageBox.warning(
                self,
                "记录损坏",
                f"这条记录无法安全处理，文件已保留：\n{record.get('journal_path', '')}",
            )
            return
        if not sent and status == "CONFIRMED":
            return
        action = (
            "修复本地断点并清理保护记录"
            if status == "CONFIRMED"
            else "标记为 Telegram 已发送"
            if sent
            else "允许下次重新发送"
        )
        target = self._target_text(record)
        summary = self._summary(record)
        paths = self._item_paths(record)
        message = (
            f"将{action}：\n"
            f"文件/Album：{summary}\n"
            f"状态：{self._status_text(status)}\n"
            f"源文件：{self._source_text(paths)}\n"
            f"文件数量：{len(paths) if paths else '未知'}\n"
            f"Telegram 目标：{target}\n\n"
            "请确认你已经核对 Telegram 中的目标和整个 Album。"
        )
        if not sent:
            message += "\n\n下次上传将跳过日志中已确认成功的文件。请确认其余文件可以重新上传。"
            if record.get("succeeded_ids") and not record.get("item_results"):
                message += "\n旧日志无法区分已发送的文件时会保留原始保护记录。"
        if sent and target.startswith("⚠"):
            message += (
                "\n\n这是一条旧版未记录 Telegram 目标的上传记录。"
                "\n程序无法确认它当时发送到哪个群组/Topic/频道。"
                "\n\n只有在你确认“当前配置的 Telegram 目标”就是当时发送该 Album 的目标时，"
                "才能选择“已发送”。"
                "\n\n如果目标不一致，请不要确认已发送。"
            )
        answer = QMessageBox.warning(
            self,
            "确认人工处理",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.reconciliation_requested.emit(record, sent)

    def reload_records(self):
        try:
            from ...core.upload_journal import InflightJournal, UNRESOLVED

            records = [
                record for record in InflightJournal().list_unresolved(refresh=True)
                if str(record.get("status", "")).upper() in UNRESOLVED
            ]
        except Exception as exc:
            self.table.setRowCount(0)
            self.record_count = None
            self.header.set_subtitle("当前无法确认是否有待核对记录。")
            self.banner.setVisible(False)
            self.read_error.set_text("读取未确认记录失败", str(exc) or type(exc).__name__)
            self.table_stack.setCurrentWidget(self.read_error)
            self._refresh_history_tables()
            self._update_actions()
            self.records_changed.emit(None)
            return
        self.banner.setVisible(bool(records))
        self.table.setRowCount(len(records))
        self.table_stack.setCurrentWidget(self.table if records else self.empty_state)
        for row, record in enumerate(records):
            paths = self._item_paths(record)
            raw_status = str(record.get("status", "")).upper()
            values = [
                "未处理",
                _kind_label(record.get("kind", "unknown")),
                self._summary(record),
                self._status_text(raw_status),
                record.get("created_at", ""),
                record.get("updated_at", ""),
                self._target_text(record),
                self._source_text(paths),
                len(paths) if paths else "未知",
                record.get("error", ""),
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, record)
                    self._set_state_cell(cell, False)
                if column == 3:
                    cell.setForeground(QColor(status_color(raw_status)))
                self.table.setItem(row, column, cell)
        apply_capped_column_widths(
            self.table,
            max_widths={2: 170, 4: 140, 5: 140, 6: 140, 7: 180, 9: 220},
            min_widths={0: 72, 1: 70, 3: 128, 8: 48},
        )
        self.record_count = len(records)
        self._refresh_history_tables()
        self._update_actions()
        self.header.set_subtitle(
            (
                f"当前有 {len(records)} 条未确认记录，系统将按未发送自动重发。"
                if self.is_auto_resend() else
                f"当前有 {len(records)} 条未确认记录。处理“已发送”前必须先核对 Telegram。"
            )
            if records else "没有未确认上传记录。"
        )
        self._apply_column_visibility()
        self.records_changed.emit(self.record_count)

    def refresh_theme(self):
        """Re-render inflight view on theme switch."""
        self.pending_read.refresh_theme()
        self.empty_state.refresh_theme()
        self.read_error.refresh_theme()
        self.refresh_button.setIcon(get_svg_icon("refresh", size=12))
        self.history_button.setIcon(get_svg_icon("refresh", size=12))
        self.sent_button.setIcon(get_svg_icon("check", size=12, color=THEME.accent_text))
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            record = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
            if cell is not None:
                self._set_state_cell(cell, False)
            if isinstance(record, dict) and self.table.item(row, 3) is not None:
                self.table.item(row, 3).setForeground(QColor(status_color(record.get("status", ""))))
        for row in range(self.manual_history_table.rowCount()):
            cell = self.manual_history_table.item(row, 0)
            if cell is not None:
                self._set_state_cell(cell, True)
        for row in range(self.auto_history_table.rowCount()):
            cell = self.auto_history_table.item(row, 0)
            action = self.auto_history_table.item(row, 5)
            processed = (
                not any(word in action.text() for word in ("达到上限", "结案失败"))
                if action is not None else True
            )
            if cell is not None:
                self._set_state_cell(cell, processed)


__all__ = ["InflightPage"]
