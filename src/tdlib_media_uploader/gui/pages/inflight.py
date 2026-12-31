# -*- coding: utf-8 -*-
"""Review unconfirmed Telegram uploads by Album."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PureWindowsPath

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
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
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

    def __init__(self, parent=None, *, load_on_init=True):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        layout.setSpacing(SPACE["md"])

        self.header = PageHeader("核对与记录", "未确认上传", "尚未读取待核对记录。")
        self.hint = self.header.subtitle
        self.record_count: int | None = None
        layout.addWidget(self.header)

        # Explanation banner
        banner = QFrame()
        banner.setObjectName("bannerFrame")
        banner.setProperty("tone", "warning")
        banner_layout = QVBoxLayout(banner)
        banner_layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        banner_text = QLabel(
            "未收到确认的媒体组可能已经送达。为避免重复发送，可先点「自动核对」由 Telegram 只读核实；\n"
            "核实不出结果时再人工核对整组文件，选择「标记为已发送」或「允许重新上传」。\n"
            "如需跳过只读核对并默认重发，可在「设置 → 高级选项」关闭“上传待核对时自动只读核对”。"
        )
        banner_text.setWordWrap(True)
        banner_text.setObjectName("mutedLabel")
        banner_layout.addWidget(banner_text)
        layout.addWidget(banner)
        self.banner = banner
        # The warning is only meaningful when there really are records to review.
        banner.setVisible(False)

        panel = Panel("待核对记录")
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            [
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
        panel.body.addWidget(self.table_stack, 1)
        layout.addWidget(panel, 1)

        # Action buttons
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(SPACE["xs"])
        self.refresh_button = QPushButton("刷新列表")
        self.refresh_button.setObjectName("secondaryButton")
        self.refresh_button.setIcon(get_svg_icon("refresh", size=12))
        self.refresh_button.clicked.connect(self.reload_records)

        self.detail_button = QPushButton("查看详情")
        self.detail_button.setObjectName("secondaryButton")
        self.detail_button.setEnabled(False)
        self.detail_button.clicked.connect(self._show_record_details)

        self.sent_button = QPushButton("标记为已发送")
        self.sent_button.setObjectName("primaryButton")
        self.sent_button.setIcon(get_svg_icon("check", size=12, color=THEME.accent_text))
        self.sent_button.clicked.connect(lambda: self._emit_choice(True))

        self.not_sent_button = QPushButton("允许重新上传")
        self.not_sent_button.setObjectName("dangerButton")
        self.not_sent_button.clicked.connect(lambda: self._emit_choice(False))

        self.auto_button = QPushButton("自动核对")
        self.auto_button.setObjectName("secondaryButton")
        self.auto_button.setEnabled(False)
        self.auto_button.clicked.connect(self._request_auto_reconcile)

        self.auto_all_button = QPushButton("自动核对全部")
        self.auto_all_button.setObjectName("secondaryButton")
        self.auto_all_button.setEnabled(False)
        self.auto_all_button.clicked.connect(self._request_auto_reconcile_all)

        buttons.addWidget(self.refresh_button)
        buttons.addWidget(self.detail_button)
        buttons.addWidget(self.auto_button)
        buttons.addWidget(self.auto_all_button)
        buttons.addStretch(1)
        buttons.addWidget(self.sent_button)
        buttons.addWidget(self.not_sent_button)
        layout.addLayout(buttons)
        self._auto_busy = False

        self.table.itemSelectionChanged.connect(self._update_actions)
        self._update_actions()
        if load_on_init:
            self.reload_records()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Timestamps and the error column stay reachable through "查看详情";
        # dropping them keeps the primary columns readable without scrolling.
        width = event.size().width()
        self.table.setColumnHidden(3, width < 1180)
        self.table.setColumnHidden(4, width < 1180)
        self.table.setColumnHidden(8, width < 1240)
        # File count is secondary; hiding it on narrower pages avoids a
        # horizontal scrollbar while every essential column stays readable.
        self.table.setColumnHidden(7, width < 980)

    @staticmethod
    def _item_paths(record: Mapping) -> list[str]:
        values = record.get("items", []) if isinstance(record, Mapping) else []
        if not isinstance(values, list):
            return []
        paths: list[str] = []
        for raw in values:
            value = raw.get("path") if isinstance(raw, Mapping) else raw
            if value not in (None, ""):
                paths.append(str(value))
        return paths

    @staticmethod
    def _filename(path: str) -> str:
        return (PureWindowsPath(path).name if "\\" in path else Path(path).name) or path

    @classmethod
    def _summary(cls, record: Mapping) -> str:
        paths = cls._item_paths(record)
        if not paths:
            return (
                "损坏的上传记录"
                if str(record.get("status", "")).upper() == "CORRUPT"
                else "旧版记录，缺少源文件信息"
            )
        if len(paths) == 1:
            return cls._filename(paths[0])
        return f"{cls._filename(paths[0])} 等 {len(paths)} 个文件"

    @staticmethod
    def _source_text(paths: list[str]) -> str:
        if not paths:
            return "旧版记录，缺少源文件信息"
        first = paths[0]
        parent = PureWindowsPath(first).parent if "\\" in first else Path(first).parent
        parents = {
            str(PureWindowsPath(path).parent if "\\" in path else Path(path).parent)
            for path in paths
        }
        if len(parents) == 1:
            return str(parent)
        return f"多个目录（首个：{parent}）"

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
        from ...core.upload_journal import _record_target

        target = _record_target(dict(record))
        if not target:
            return "⚠ 旧版记录：目标未知"
        mode = str(target.get("target_mode", "")).lower()
        chat_id = target.get("chat_id", "")
        if mode == "channel":
            return f"频道 · Chat ID {chat_id}"
        return f"群组 · Chat ID {chat_id} · Topic {target.get('forum_topic_id', '')}"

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
            self.auto_button.setEnabled(record is not None and status != "CORRUPT")
            self.auto_all_button.setEnabled(not blocked and bool(self.record_count))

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
                if column == 2:
                    cell.setForeground(QColor(status_color(raw_status)))
                self.table.setItem(row, column, cell)
        apply_capped_column_widths(
            self.table,
            max_widths={1: 170, 3: 140, 4: 140, 5: 140, 6: 180, 8: 220},
            min_widths={0: 70, 2: 128, 7: 48},
        )
        self._update_actions()
        self.record_count = len(records)
        self.header.set_subtitle(
            f"当前有 {len(records)} 条未确认记录。处理“已发送”前必须先核对 Telegram。"
            if records else "没有未确认上传记录。"
        )
        self.records_changed.emit(self.record_count)

    def refresh_theme(self):
        """Re-render inflight view on theme switch."""
        self.pending_read.refresh_theme()
        self.empty_state.refresh_theme()
        self.read_error.refresh_theme()
        self.refresh_button.setIcon(get_svg_icon("refresh", size=12))
        self.sent_button.setIcon(get_svg_icon("check", size=12, color=THEME.accent_text))
        for row in range(self.table.rowCount()):
            record = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            self.table.item(row, 2).setForeground(QColor(status_color(record.get("status", ""))))


__all__ = ["InflightPage"]
