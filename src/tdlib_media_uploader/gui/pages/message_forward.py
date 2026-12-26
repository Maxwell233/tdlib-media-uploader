# -*- coding: utf-8 -*-
"""Message forward workbench embedded in the unified Message Manager."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSizePolicy,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ...telegram.message_forward import (
    COPY_MODE, FORWARD_MODE, MODE_LABELS, ForwardItem, ForwardOptions, ForwardResult,
)
from ..components.primitives import ElidedLabel, EmptyState, Panel
from ..dialogs.forward_detail_dialog import ForwardDetailDialog
from ..icons import get_svg_icon
from ..theme import SPACE

_ITEM_ROLE = int(Qt.ItemDataRole.UserRole)
_GROUP_ROLE = _ITEM_ROLE + 1
_EMPTY_HINT = "选择来源与扫描范围后，读取消息列表"


def _date_text(timestamp: int) -> str:
    if timestamp <= 0:
        return "-"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "-"


def _group_ranges(items: list[ForwardItem]) -> list[tuple[int, list[ForwardItem]]]:
    """Group consecutive messages that share a non-zero Album ID.

    Returns ``(album_number_or_0, items)`` in display order; single messages
    get ``album_number = 0`` and are rendered as plain top-level rows.
    """
    groups: list[tuple[int, list[ForwardItem]]] = []
    album_number = 0
    current_album = 0
    for item in items:
        album = int(item.album_id or 0)
        if album and album == current_album and groups and groups[-1][0] > 0:
            groups[-1][1].append(item)
        elif album:
            album_number += 1
            current_album = album
            groups.append((album_number, [item]))
        else:
            current_album = 0
            groups.append((0, [item]))
    return groups


class MessageForwardPage(QWidget):
    """List messages from the shared source and forward them to a chosen target."""

    extract_requested = Signal()
    forward_requested = Signal()
    stop_requested = Signal()
    pick_target_requested = Signal()
    target_changed = Signal(object, str)
    busy_changed = Signal(bool)

    def __init__(self, parent=None, *, preferences=None, config=None):
        super().__init__(parent)
        self.preferences = preferences
        self.config = config
        self._items: list[ForwardItem] = []
        self._busy = False
        self._updating_tree = False
        self._target: dict[str, Any] | None = None
        self._build_ui()
        self._load_options()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACE["xl"], 0, SPACE["xl"], 0)
        root.setSpacing(SPACE["xs"])

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["选择", "日期", "类型 / 分组", "内容摘要", "状态"])
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setMinimumHeight(140)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tree.setAccessibleName("消息转发列表")
        self.tree.setToolTip("按 Album 分组；双击消息组展开详情并勾选要转发的消息；可拖动表头调整各列宽度")
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(48)
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        for column, width in ((0, 56), (1, 140), (2, 150), (3, 360), (4, 120)):
            header.resizeSection(column, width)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self.tree.itemExpanded.connect(self._on_group_expanded)
        self.tree.itemCollapsed.connect(self._on_group_collapsed)
        self.tree.itemClicked.connect(self._on_group_clicked)

        self.empty_state = EmptyState("toc", "尚未读取消息", _EMPTY_HINT, compact=True)
        self.empty_state.setMaximumHeight(16777215)
        self.empty_state.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.empty_state.layout().setAlignment(Qt.AlignmentFlag.AlignVCenter)

        # Match the title/directory work areas: one single outer card, with the
        # toolbar and the themed tree directly inside it (no nested Panel).
        list_host = QWidget()
        list_layout = QVBoxLayout(list_host)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(SPACE["xs"])
        selection_row = QHBoxLayout()
        selection_row.setContentsMargins(0, 0, 0, 0)
        selection_row.setSpacing(SPACE["xs"])
        self.step1_status = ElidedLabel(_EMPTY_HINT)
        self.step1_status.setObjectName("mutedLabel")
        self.step1_status.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.step1_status.setMinimumWidth(120)
        selection_row.addWidget(self.step1_status, 1)
        list_layout.addLayout(selection_row)
        list_layout.addWidget(self.tree, 1)
        list_layout.addWidget(self.empty_state, 1)

        # Compact single-row footer card matching the title/directory pages.
        self.info_bar = Panel("", padding=(SPACE["xs"], SPACE["sm"], SPACE["xs"], SPACE["sm"]))
        self.info_bar.body.setSpacing(0)
        info_layout = QHBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(SPACE["xs"])
        self.info_bar.body.addLayout(info_layout)
        footer_host = QWidget()
        footer_layout = QVBoxLayout(footer_host)
        footer_layout.setContentsMargins(0, SPACE["xs"], 0, SPACE["sm"])
        footer_layout.setSpacing(0)
        footer_layout.addWidget(self.info_bar)

        self.select_all_button = QPushButton("全选消息")
        self.select_all_button.setObjectName("compactButton")
        self.select_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button = QPushButton("全不选")
        self.select_none_button.setObjectName("compactButton")
        self.select_none_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.forward_button = QPushButton("开始转发")
        self.forward_button.setObjectName("primaryButton")
        self.forward_button.setIcon(get_svg_icon("play", 13, 13))
        self.forward_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.forward_button.clicked.connect(self.forward_requested.emit)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_requested.emit)
        selection_row.addWidget(self.select_all_button)
        selection_row.addWidget(self.select_none_button)
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(SPACE["xs"])
        target_caption = QLabel("转发目标")
        target_caption.setObjectName("mutedLabel")
        target_caption.setFixedWidth(64)
        self.target_label = ElidedLabel("尚未选择转发目标")
        self.target_label.setObjectName("monoLabel")
        self.target_label.setMaximumWidth(240)
        self.pick_target_button = QPushButton("选择目标…")
        self.pick_target_button.setObjectName("secondaryButton")
        self.pick_target_button.setIcon(get_svg_icon("folder", 12, 12))
        self.pick_target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_target_button.clicked.connect(self.pick_target_requested.emit)
        action_row.addWidget(target_caption)
        action_row.addWidget(self.target_label, 1)
        action_row.addWidget(self.pick_target_button)
        action_row.addStretch(1)
        action_row.addWidget(self.forward_button)
        action_row.addWidget(self.stop_button)
        info_layout.addLayout(action_row)

        self.info_splitter = QSplitter(Qt.Orientation.Vertical)
        self.info_splitter.setObjectName("contentSplitter")
        self.info_splitter.setChildrenCollapsible(False)
        self.info_splitter.setHandleWidth(6)
        self.info_splitter.addWidget(list_host)
        self.info_splitter.addWidget(footer_host)
        self.info_splitter.setStretchFactor(0, 1)
        self.info_splitter.setStretchFactor(1, 0)
        self.info_splitter.setSizes([400, 62])
        root.addWidget(self.info_splitter, 1)

        self.tree.hide()
        self.empty_state.show()

    def _saved_options(self) -> dict[str, Any]:
        return self.preferences.get_forward_options() if self.preferences is not None else {}

    def _load_options(self):
        # Parameters now live in Settings → 转发; keep the inline shortcut in sync.
        self.refresh_options()

    def refresh_options(self):
        """Sync the inline target shortcut with the shared preferences."""
        raw = self._saved_options()
        text = str(raw.get("target_label") or "")
        if not text:
            target = self.target()
            text = str(target["chat_id"]) if target else "尚未选择转发目标"
        self.target_label.setText(text)
        self.target_label.setToolTip(text)
        self._update_forward_enabled()

    def save_options(self):
        # Compatibility no-op: ForwardOptionsPanel persists every change.
        return

    def mode(self) -> str:
        return COPY_MODE if str(self._saved_options().get("mode") or FORWARD_MODE) == COPY_MODE else FORWARD_MODE

    def remove_caption(self) -> bool:
        return bool(self._saved_options().get("remove_caption", False))

    def target(self) -> dict[str, Any] | None:
        raw = self._saved_options().get("target")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            decoded = json.loads(raw)
        except ValueError:
            return None
        return dict(decoded) if isinstance(decoded, dict) and decoded.get("chat_id") else None

    def set_target(self, target: dict[str, Any] | None, label: str = "", *, save: bool = True):
        if save and self.preferences is not None:
            options = self._saved_options()
            if isinstance(target, dict) and target.get("chat_id"):
                options["target"] = json.dumps(target, ensure_ascii=False, sort_keys=True)
                if label:
                    options["target_label"] = str(label)
            else:
                options.pop("target", None)
                options.pop("target_label", None)
            self.preferences.save_forward_options(options)
            self.target_changed.emit(target, str(label or ""))
        self.refresh_options()

    def _iter_rows(self, parent: QTreeWidgetItem | None = None):
        tree = self.tree
        count = tree.topLevelItemCount() if parent is None else parent.childCount()
        for index in range(count):
            row = tree.topLevelItem(index) if parent is None else parent.child(index)
            yield row
            if row.childCount():
                yield from self._iter_rows(row)

    def _item_of(self, row: QTreeWidgetItem) -> ForwardItem | None:
        data = row.data(0, _ITEM_ROLE)
        return data if isinstance(data, ForwardItem) else None

    def _leaf_of(self, row: QTreeWidgetItem) -> ForwardItem | None:
        if row.childCount():
            return None
        return self._item_of(row)

    def _checked_leaf_rows(self) -> list[QTreeWidgetItem]:
        return [
            row for row in self._iter_rows()
            if row.childCount() == 0 and row.checkState(0) == Qt.CheckState.Checked
            and self._item_of(row) is not None
        ]

    def _set_all_checked(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.tree.blockSignals(True)
        try:
            for row in self._iter_rows():
                row.setCheckState(0, state)
        finally:
            self.tree.blockSignals(False)
        self._update_forward_enabled()

    def _on_group_expanded(self, item: QTreeWidgetItem):
        if item.childCount():
            text = item.text(2)
            if text.startswith("▸ "):
                item.setText(2, "▾ " + text[2:])

    def _on_group_collapsed(self, item: QTreeWidgetItem):
        if item.childCount():
            text = item.text(2)
            if text.startswith("▾ "):
                item.setText(2, "▸ " + text[2:])

    def _on_group_clicked(self, item: QTreeWidgetItem, column: int):
        if item.childCount() and column != 0:
            item.setExpanded(not item.isExpanded())

    def set_items(self, items: list[ForwardItem], *, scanned: int = 0):
        self._items = list(items)
        self.tree.blockSignals(True)
        self.tree.clear()
        try:
            for number, group in _group_ranges(self._items):
                if number:
                    first = group[0]
                    last = group[-1]
                    date_span = _date_text(first.date)
                    if len(group) > 1 and _date_text(last.date) != date_span:
                        date_span = f"{date_span} ~ {_date_text(last.date)}"
                    parent = QTreeWidgetItem([
                        "", date_span, f"▾ Album {number}（{len(group)} 条）",
                        group[0].summary, "待转发",
                    ])
                    parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    parent.setCheckState(0, Qt.CheckState.Checked)
                    parent.setData(0, _GROUP_ROLE, f"album:{group[0].album_id}")
                    parent.setToolTip(2, f"Album ID：{group[0].album_id}；双击查看并勾选组内消息")
                    for item in group:
                        child = self._new_message_row(item)
                        parent.addChild(child)
                    self.tree.addTopLevelItem(parent)
                    self.tree.expandItem(parent)
                else:
                    item = group[0]
                    self.tree.addTopLevelItem(self._new_message_row(item))
        finally:
            self.tree.blockSignals(False)
        has_items = bool(self._items)
        self.tree.setVisible(has_items)
        self.empty_state.setVisible(not has_items)
        self._update_forward_enabled()
        self.set_status(
            f"已扫描 {scanned} 条消息，{len(self._items)} 条可转发消息"
            if has_items else f"已扫描 {scanned} 条消息，没有可转发的消息"
        )

    def _new_message_row(self, item: ForwardItem) -> QTreeWidgetItem:
        row = QTreeWidgetItem([
            "", _date_text(item.date), item.label, item.summary, "待转发",
        ])
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, Qt.CheckState.Checked)
        row.setData(0, _ITEM_ROLE, item)
        return row

    @staticmethod
    def _sync_parent_state(parent: QTreeWidgetItem):
        states = [parent.child(index).checkState(0) for index in range(parent.childCount())]
        if not states:
            return
        if all(state == Qt.CheckState.Checked for state in states):
            state = Qt.CheckState.Checked
        elif all(state == Qt.CheckState.Unchecked for state in states):
            state = Qt.CheckState.Unchecked
        else:
            state = Qt.CheckState.PartiallyChecked
        parent.setCheckState(0, state)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int):
        if column != 0 or self._updating_tree:
            return
        self._updating_tree = True
        try:
            if item.childCount():
                state = Qt.CheckState.Checked if item.checkState(0) == Qt.CheckState.PartiallyChecked else item.checkState(0)
                for index in range(item.childCount()):
                    item.child(index).setCheckState(0, state)
            elif item.parent() is not None:
                self._sync_parent_state(item.parent())
        finally:
            self._updating_tree = False
        self._update_forward_enabled()

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int = 0):
        if self._busy or item is None:
            return
        if item.childCount():
            parent = item
            parent.setExpanded(True)
            rows = [parent.child(index) for index in range(parent.childCount())]
            title = parent.text(2)
            subtitle = f"{title} · 双击展开后勾选要转发的消息（Album ID：{parent.data(0, _GROUP_ROLE).split(':', 1)[-1]}）"
        elif item.parent() is not None:
            rows = [item]
            title = f"消息详情 · {item.text(1)}"
            subtitle = ""
        else:
            rows = [item]
            title = f"消息详情 · {item.text(1)}"
            subtitle = ""
        entries = [self._item_of(row) for row in rows]
        entries = [entry for entry in entries if isinstance(entry, ForwardItem)]
        if not entries:
            return
        checked_ids = {entry.message_id for entry in entries if any(
            self._item_of(row) is not None and self._item_of(row).message_id == entry.message_id
            and row.checkState(0) == Qt.CheckState.Checked for row in rows
        )}
        dialog = ForwardDetailDialog(
            self, title=title, subtitle=subtitle, items=entries, checked_ids=checked_ids,
        )
        if dialog.exec() != ForwardDetailDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected_ids()
        self.tree.blockSignals(True)
        try:
            for row in rows:
                entry = self._item_of(row)
                if entry is not None:
                    row.setCheckState(0, Qt.CheckState.Checked if entry.message_id in chosen else Qt.CheckState.Unchecked)
            if item.parent() is None and item.childCount():
                self._sync_parent_state(item)
            elif item.parent() is not None:
                self._sync_parent_state(item.parent())
        finally:
            self.tree.blockSignals(False)
        self._update_forward_enabled()

    def selected_items(self) -> list[ForwardItem]:
        items = [self._item_of(row) for row in self._checked_leaf_rows()]
        items = [item for item in items if item is not None]
        items.sort(key=lambda item: item.message_id)
        return items

    def set_status(self, text: str):
        self.step1_status.setText(text)
        self.step1_status.setToolTip(text)

    def set_worker_progress(self, text: str):
        if text:
            self.set_status(text)

    def _update_forward_enabled(self):
        has_selection = bool(self._checked_leaf_rows())
        self.forward_button.setEnabled(has_selection and self.target() is not None and not self._busy)

    def set_busy(self, active: bool, mode: str = ""):
        self._busy = bool(active)
        enabled = not self._busy
        # Keep the message list enabled during forwarding so its state and
        # details remain readable instead of greying out the whole table.
        for widget in (self.forward_button, self.select_all_button, self.select_none_button):
            widget.setEnabled(enabled)
        self.stop_button.setVisible(self._busy)
        self.stop_button.setEnabled(self._busy)
        if active and mode == "forward":
            self.set_status(f"正在{MODE_LABELS[self.mode()]}所选消息…")
        self._update_forward_enabled()
        self.busy_changed.emit(self._busy)

    def set_result(self, result: ForwardResult):
        status = result.summary
        self.set_status(status)
        failed_ids = {str(fail.get("message_id")) for fail in result.failed}
        for row in self._iter_rows():
            item = self._item_of(row)
            if not isinstance(item, ForwardItem) or row.childCount():
                continue
            if item.message_id in result.forwarded:
                row.setText(4, "已转发")
            elif str(item.message_id) in failed_ids:
                row.setText(4, "失败")
        return status

    def forward_options(self) -> ForwardOptions:
        from ...config import loader as config_loader
        from ...telegram.message_forward import DEFAULT_PACING, pacing_values

        pacing = str(self._saved_options().get("pacing") or DEFAULT_PACING)
        batch_size, interval = pacing_values(pacing)
        return ForwardOptions(
            mode=self.mode(),
            remove_caption=self.remove_caption(),
            batch_size=batch_size,
            interval=interval,
            max_rate_wait=getattr(config_loader, "RATE_LIMIT_MAX_WAIT_SECONDS", 600),
            pacing=pacing,
        )


__all__ = ["MessageForwardPage"]
