# -*- coding: utf-8 -*-
"""Message forward workbench embedded in the unified Message Manager."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton,
    QSizePolicy, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ...telegram.album_merge import (
    ALBUM_CONTENT_TYPES, CAPTION_FIRST, DEFAULT_ALBUM_SIZE, MAX_ALBUM_SIZE, MIN_ALBUM_SIZE,
    MergeOptions, _merge_batches, build_merge_item,
)
from ...telegram.message_forward import (
    COPY_MODE, FORWARD_MODE, MODE_LABELS, ForwardItem, ForwardOptions, ForwardResult,
)
from ..components.primitives import ElidedLabel, EmptyState, MetricTile, Panel
from ..dialogs.forward_detail_dialog import ForwardDetailDialog
from ..icons import get_svg_icon
from ..theme import SPACE

_ITEM_ROLE = int(Qt.ItemDataRole.UserRole)
_GROUP_ROLE = _ITEM_ROLE + 1
_EMPTY_HINT = "选择来源与扫描范围后，读取消息列表"
_PROTECTED_HINT = "受保护内容 · 可能禁止转发或复制"
_NORMAL_HINT = "普通内容 · 可直接转发或复制"
_PROTECTED_TOOLTIP = (
    "此来源标记为「受保护内容」：Telegram 可能禁止转发或复制这些消息；"
    "可尝试「普通转发（去引用）」，失败消息会在结果中单独列出。"
)
_NORMAL_TOOLTIP = "此来源未标记为受保护内容：可按所选方式正常转发消息。"
_SEND_MODE_FORWARD = "forward"
_SEND_MODE_COPY = "copy"
_SEND_MODE_MERGE = "merge"
_SEND_MODE_LABELS = {
    _SEND_MODE_FORWARD: "普通转发（含来源）",
    _SEND_MODE_COPY: "普通转发（去引用）",
    _SEND_MODE_MERGE: "合并转发",
}
_RECENT_LABEL_SUFFIX = " · 最近目标"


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
    merge_requested = Signal()
    stop_requested = Signal()
    pause_requested = Signal()
    progress_reset_requested = Signal()
    pick_target_requested = Signal()
    target_changed = Signal(object, str)
    send_mode_changed = Signal(str)
    merge_size_changed = Signal(int)
    busy_changed = Signal(bool)

    def __init__(self, parent=None, *, preferences=None, config=None):
        super().__init__(parent)
        self.preferences = preferences
        self.config = config
        self._items: list[ForwardItem] = []
        self._raw_by_id: dict[int, dict[str, Any]] = {}
        self._protected = False
        self._source_label = ""
        self._busy = False
        self._updating_tree = False
        self._target: dict[str, Any] | None = None
        self._send_mode = _SEND_MODE_FORWARD
        self._updating_options = False
        self._build_ui()
        self._load_options()

    def _build_ui(self):
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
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
        self.tree.setToolTip("按 Album 分组，默认折叠且未勾选；Album 只能整组勾选，按组原样转发且组内消息不可拆分；可全部展开/折叠，双击查看组内详情")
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
        list_host = Panel("", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        list_layout = list_host.body
        list_layout.setSpacing(SPACE["xs"])
        selection_row = QHBoxLayout()
        selection_row.setContentsMargins(0, 0, 0, 0)
        selection_row.setSpacing(SPACE["xs"])
        self.chip_groups = MetricTile("媒体组", compact=True)
        self.chip_messages = MetricTile("消息", compact=True)
        self.chip_selected = MetricTile("已选", compact=True)
        for tile in (self.chip_groups, self.chip_messages, self.chip_selected):
            selection_row.addWidget(tile)
        selection_row.addSpacing(SPACE["xs"])
        self.protected_hint = QLabel(_NORMAL_HINT)
        self.protected_hint.setObjectName("statusPill")
        self.protected_hint.setProperty("status", "success")
        self.protected_hint.setToolTip(_NORMAL_TOOLTIP)
        self.protected_hint.setWordWrap(False)
        self.protected_hint.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )
        self.protected_hint.hide()
        selection_row.addWidget(self.protected_hint)
        self.step1_status = ElidedLabel(_EMPTY_HINT)
        self.step1_status.setObjectName("mutedLabel")
        self.step1_status.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.step1_status.setFixedHeight(32)
        list_hint = ElidedLabel("默认折叠未勾选；Album 整组勾选、原样转发，双击组查看组内详情。")
        list_hint.setObjectName("mutedLabel")
        selection_row.addWidget(list_hint, 1)
        list_layout.addLayout(selection_row)
        list_layout.addWidget(self.tree, 1)
        list_layout.addWidget(self.empty_state, 1)

        # Two-row footer card matching the title/directory pages: controls above,
        # fixed-height status below so text updates never shift the layout.
        self.info_bar = Panel("", padding=(SPACE["xs"], SPACE["sm"], SPACE["xs"], SPACE["sm"]))
        self.info_bar.body.setSpacing(SPACE["xs"])
        info_layout = QHBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(SPACE["xs"])
        self.info_bar.body.addLayout(info_layout)
        self.info_bar.body.addWidget(self.step1_status)
        footer_host = QWidget()
        footer_host.setObjectName("insetHost")
        footer_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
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
        self.expand_all_button = QPushButton("全部展开")
        self.expand_all_button.setObjectName("compactButton")
        self.expand_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_all_button.clicked.connect(self._expand_all_groups)
        self.collapse_all_button = QPushButton("全部折叠")
        self.collapse_all_button.setObjectName("compactButton")
        self.collapse_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_all_button.clicked.connect(self._collapse_all_groups)
        self.forward_button = QPushButton("开始转发")
        self.forward_button.setObjectName("primaryButton")
        self.forward_button.setIcon(get_svg_icon("play", 13, 13))
        self.forward_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.forward_button.clicked.connect(self._on_primary_clicked)
        self.forward_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.forward_button.customContextMenuRequested.connect(self._show_forward_menu)
        self.pause_button = QPushButton("暂停")
        self.pause_button.setObjectName("secondaryButton")
        self.pause_button.setEnabled(False)
        self.pause_button.hide()
        self.pause_button.setToolTip("等当前批次完成后暂停，已转发进度会保存，可随时继续，不会拆散 Album")
        self.pause_button.clicked.connect(self.pause_requested.emit)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_requested.emit)
        selection_row.addWidget(self.select_all_button)
        selection_row.addWidget(self.select_none_button)
        selection_row.addWidget(self.expand_all_button)
        selection_row.addWidget(self.collapse_all_button)

        # Single row, three clear segments: target state -> target setup -> send.
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(SPACE["xs"])
        target_caption = QLabel("转发目标")
        target_caption.setObjectName("mutedLabel")
        target_caption.setFixedWidth(64)
        self.target_label = ElidedLabel("尚未选择转发目标")
        self.target_label.setObjectName("monoLabel")
        self.target_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.target_label.setMinimumWidth(140)
        self.target_label.setMaximumWidth(240)
        self.target_id_label = QLabel()
        self.target_id_label.setObjectName("mutedLabel")
        self.target_id_label.setMaximumWidth(140)
        self.target_id_label.hide()
        self.pick_target_button = QPushButton("选择目标…")
        self.pick_target_button.setObjectName("secondaryButton")
        self.pick_target_button.setIcon(get_svg_icon("folder", 12, 12))
        self.pick_target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_target_button.clicked.connect(self.pick_target_requested.emit)

        self.send_mode_menu = QMenu(self)
        self.forward_action = QAction(_SEND_MODE_LABELS[_SEND_MODE_FORWARD], self)
        self.forward_action.setCheckable(True)
        self.forward_action.setChecked(True)
        self.forward_action.setToolTip("保留 Telegram 的「转发自」来源引用头")
        self.forward_action.triggered.connect(lambda: self.set_send_mode(_SEND_MODE_FORWARD))
        self.copy_action = QAction(_SEND_MODE_LABELS[_SEND_MODE_COPY], self)
        self.copy_action.setCheckable(True)
        self.copy_action.setToolTip(
            "作为副本发送，不带「转发自」引用头；如需去掉媒体说明，请在「设置 → 转发」勾选"
        )
        self.copy_action.triggered.connect(lambda: self.set_send_mode(_SEND_MODE_COPY))
        self.merge_button = QAction(_SEND_MODE_LABELS[_SEND_MODE_MERGE], self)
        self.merge_button.setCheckable(True)
        self.merge_button.setToolTip(
            "用云端文件 ID 把勾选的单条照片/视频重发为相册（每条 2–10 个媒体，可在主界面调整）；"
            "需至少勾选 2 条可合并照片/视频并设置目标；删除原消息为可选项，默认关闭"
        )
        self.merge_button.triggered.connect(lambda: self.set_send_mode(_SEND_MODE_MERGE))
        self.send_mode_menu.addAction(self.forward_action)
        self.send_mode_menu.addAction(self.copy_action)
        self.send_mode_menu.addAction(self.merge_button)
        self.send_mode_button = QPushButton(f"{_SEND_MODE_LABELS[_SEND_MODE_FORWARD]} ▾")
        self.send_mode_button.setObjectName("secondaryButton")
        self.send_mode_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_mode_button.setMenu(self.send_mode_menu)
        self.send_mode_button.setToolTip("选择普通转发（含来源 / 去引用）或合并转发")

        self.album_size_combo = QComboBox()
        for size in range(MIN_ALBUM_SIZE, MAX_ALBUM_SIZE + 1):
            self.album_size_combo.addItem(f"每条 {size} 条", size)
        self.album_size_combo.setCurrentIndex(DEFAULT_ALBUM_SIZE - MIN_ALBUM_SIZE)
        self.album_size_combo.setToolTip("合并转发时每个相册包含的媒体数量（2–10 条），超过时按勾选顺序自动分批")
        self.album_size_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.album_size_combo.currentIndexChanged.connect(self._on_album_size_changed)
        self.album_size_combo.hide()

        action_row.addWidget(target_caption)
        action_row.addWidget(self.target_label)
        action_row.addWidget(self.target_id_label)
        action_row.addStretch(1)
        action_row.addWidget(self.pick_target_button)
        action_row.addWidget(self.send_mode_button)
        action_row.addWidget(self.album_size_combo)
        action_row.addWidget(self.forward_button)
        action_row.addWidget(self.pause_button)
        action_row.addWidget(self.stop_button)
        info_layout.addLayout(action_row)

        self.info_splitter = QSplitter(Qt.Orientation.Vertical)
        self.info_splitter.setObjectName("contentSplitter")
        self.info_splitter.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.info_splitter.setChildrenCollapsible(False)
        self.info_splitter.setHandleWidth(6)
        self.info_splitter.addWidget(list_host)
        self.info_splitter.addWidget(footer_host)
        self.info_splitter.setStretchFactor(0, 1)
        self.info_splitter.setStretchFactor(1, 0)
        self.info_splitter.setSizes([400, 96])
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
        stale_cache = False
        if _RECENT_LABEL_SUFFIX in text:
            text = text.replace(_RECENT_LABEL_SUFFIX, "").strip()
            stale_cache = True
        target = self.target()
        if not text:
            text = str(target["chat_id"]) if target else "尚未选择转发目标"
        tooltip = text
        if stale_cache:
            tooltip = f"{text}（来自历史最近目标，请核对当前账号是否仍可发送）"
        self.target_label.setText(text)
        self.target_label.setToolTip(tooltip)
        id_text = self._target_id_text(target)
        if id_text:
            self.target_id_label.setText(id_text)
            self.target_id_label.setToolTip(
                f"Chat ID：{target['chat_id']}"
                + (f"\n话题 ID：{target.get('forum_topic_id')}" if target.get("forum_topic_id") else "")
                + (f"\n类型：{'频道' if target.get('target_mode') == 'channel' else '群组/话题'}")
            )
            self.target_id_label.show()
        else:
            self.target_id_label.clear()
            self.target_id_label.hide()
        saved_mode = str(raw.get("send_mode") or "")
        if saved_mode not in _SEND_MODE_LABELS:
            saved_mode = _SEND_MODE_COPY if str(raw.get("mode") or "") == COPY_MODE else _SEND_MODE_FORWARD
        self._send_mode = saved_mode
        self._apply_send_mode_actions()
        try:
            size = max(
                MIN_ALBUM_SIZE,
                min(MAX_ALBUM_SIZE, int(raw.get("merge_album_size", DEFAULT_ALBUM_SIZE) or DEFAULT_ALBUM_SIZE)),
            )
        except (TypeError, ValueError):
            size = DEFAULT_ALBUM_SIZE
        self._updating_options = True
        try:
            self.album_size_combo.setCurrentIndex(size - MIN_ALBUM_SIZE)
        finally:
            self._updating_options = False
        self._update_forward_enabled()

    @staticmethod
    def _target_id_text(target: dict[str, Any] | None) -> str:
        if not isinstance(target, dict) or not target.get("chat_id"):
            return ""
        chat_id = str(target["chat_id"])
        topic_id = int(target.get("forum_topic_id") or 0)
        return f"· {chat_id} / 话题 {topic_id}" if topic_id else f"· {chat_id}"

    def send_mode(self) -> str:
        return self._send_mode if self._send_mode in _SEND_MODE_LABELS else _SEND_MODE_FORWARD

    def _persist_send_mode(self, mode: str):
        if self.preferences is None:
            return
        options = self._saved_options()
        options["send_mode"] = mode
        if mode in {_SEND_MODE_FORWARD, _SEND_MODE_COPY}:
            options["mode"] = COPY_MODE if mode == _SEND_MODE_COPY else FORWARD_MODE
        self._updating_options = True
        try:
            self.preferences.save_forward_options(options)
        finally:
            self._updating_options = False

    def set_send_mode(self, mode: str):
        if mode not in _SEND_MODE_LABELS:
            return
        if mode == _SEND_MODE_MERGE:
            mergeable, batches = self.merge_stats()
            if not self.target() or not self.target().get("chat_id"):
                self.set_status("请先点击「选择目标…」设置发送目标。")
                return
            if mergeable < MIN_ALBUM_SIZE:
                self.set_status("请至少勾选 2 条单条照片/视频，再选择「合并转发」。")
                return
            size = self._album_size()
            self.set_status(f"已选择合并转发：每条 {size} 条，{mergeable} 条将分为 {batches} 个相册。")
        self._send_mode = mode
        self._persist_send_mode(mode)
        self._apply_send_mode_actions()
        self._update_forward_enabled()
        self.send_mode_changed.emit(self._send_mode)

    def _apply_send_mode_actions(self):
        self.forward_action.setChecked(self._send_mode == _SEND_MODE_FORWARD)
        self.copy_action.setChecked(self._send_mode == _SEND_MODE_COPY)
        self.merge_button.setChecked(self._send_mode == _SEND_MODE_MERGE)

    def _album_size(self) -> int:
        try:
            return max(
                MIN_ALBUM_SIZE,
                min(MAX_ALBUM_SIZE, int(self.album_size_combo.currentData() or DEFAULT_ALBUM_SIZE)),
            )
        except (TypeError, ValueError):
            return DEFAULT_ALBUM_SIZE

    def _on_album_size_changed(self, *_args):
        if self._updating_options or self.preferences is None:
            return
        size = int(self.album_size_combo.currentData() or DEFAULT_ALBUM_SIZE)
        options = self._saved_options()
        options["merge_album_size"] = size
        self._updating_options = True
        try:
            self.preferences.save_forward_options(options)
        finally:
            self._updating_options = False
        self.merge_size_changed.emit(size)
        self._update_forward_enabled()

    def _on_primary_clicked(self):
        if self._send_mode == _SEND_MODE_MERGE:
            self.merge_requested.emit()
        else:
            self.forward_requested.emit()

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
        self._update_metric_chips()

    def _set_groups_expanded(self, expanded: bool):
        self.tree.blockSignals(True)
        try:
            for index in range(self.tree.topLevelItemCount()):
                row = self.tree.topLevelItem(index)
                if row.childCount():
                    row.setExpanded(expanded)
                    text = row.text(2)
                    prefix = "▾ " if expanded else "▸ "
                    if text.startswith("▸ ") or text.startswith("▾ "):
                        row.setText(2, prefix + text[2:])
        finally:
            self.tree.blockSignals(False)

    def _expand_all_groups(self):
        self._set_groups_expanded(True)

    def _collapse_all_groups(self):
        self._set_groups_expanded(False)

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
                        "", date_span, f"▸ Album {number}（{len(group)} 条）",
                        group[0].summary, "待转发",
                    ])
                    parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    parent.setCheckState(0, Qt.CheckState.Unchecked)
                    parent.setData(0, _GROUP_ROLE, f"album:{group[0].album_id}")
                    protected_count = sum(1 for entry in group if entry.protected)
                    tooltip = f"Album ID：{group[0].album_id}；整组勾选、按组原样转发，组内消息不可拆分；双击查看组内详情"
                    if protected_count:
                        tooltip += f"\n其中 {protected_count} 条为受保护内容，整组将跳过以避免拆组"
                    parent.setToolTip(2, tooltip)
                    for item in group:
                        child = self._new_message_row(item, checkable=False)
                        parent.addChild(child)
                    self.tree.addTopLevelItem(parent)
                else:
                    item = group[0]
                    self.tree.addTopLevelItem(self._new_message_row(item))
        finally:
            self.tree.blockSignals(False)
        has_items = bool(self._items)
        self.tree.setVisible(has_items)
        self.empty_state.setVisible(not has_items)
        self._update_forward_enabled()
        self._update_metric_chips()
        self.set_status(
            f"已扫描 {scanned} 条消息，{len(self._items)} 条可转发消息"
            if has_items else f"已扫描 {scanned} 条消息，没有可转发的消息"
        )

    def _update_metric_chips(self):
        """Keep the toolbar readouts aligned with the title/directory toolbars."""
        groups = len({item.album_id for item in self._items if item.album_id})
        self.chip_groups.set_value(str(groups))
        self.chip_messages.set_value(str(len(self._items)))
        self.chip_selected.set_value(str(len(self.selected_items())))

    def _new_message_row(self, item: ForwardItem, *, checkable: bool = True) -> QTreeWidgetItem:
        row = QTreeWidgetItem([
            "", _date_text(item.date), item.label, item.summary,
            "受保护" if item.protected else "待转发",
        ])
        if checkable:
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        else:
            row.setFlags(row.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, Qt.CheckState.Unchecked)
        row.setData(0, _ITEM_ROLE, item)
        if item.protected:
            row.setToolTip(4, _PROTECTED_TOOLTIP)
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
                if item.checkState(0) == Qt.CheckState.PartiallyChecked:
                    item.setCheckState(0, state)
                for index in range(item.childCount()):
                    item.child(index).setCheckState(0, state)
            elif item.parent() is not None:
                # Album groups are atomic: the parent is authoritative and all
                # children always mirror it, never a partial selection.
                parent = item.parent()
                state = Qt.CheckState.Checked if parent.checkState(0) == Qt.CheckState.PartiallyChecked else parent.checkState(0)
                if parent.checkState(0) == Qt.CheckState.PartiallyChecked:
                    parent.setCheckState(0, state)
                for index in range(parent.childCount()):
                    parent.child(index).setCheckState(0, state)
        finally:
            self._updating_tree = False
        self._update_forward_enabled()
        self._update_metric_chips()

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int = 0):
        if self._busy or item is None:
            return
        is_album_group = item.childCount() > 0
        if is_album_group:
            parent = item
            parent.setExpanded(True)
            rows = [parent.child(index) for index in range(parent.childCount())]
            title = parent.text(2)
            subtitle = (
                f"{title} · 组内 {len(rows)} 条消息按原样整组转发，不可拆分"
                f"（Album ID：{parent.data(0, _GROUP_ROLE).split(':', 1)[-1]}）"
            )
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
            self, title=title, subtitle=subtitle, items=entries,
            checked_ids=checked_ids, readonly=is_album_group,
        )
        if dialog.exec() != ForwardDetailDialog.DialogCode.Accepted:
            return
        if is_album_group:
            return
        chosen = dialog.selected_ids()
        self.tree.blockSignals(True)
        try:
            for row in rows:
                entry = self._item_of(row)
                if entry is not None:
                    row.setCheckState(0, Qt.CheckState.Checked if entry.message_id in chosen else Qt.CheckState.Unchecked)
            if item.parent() is not None:
                self._sync_parent_state(item.parent())
        finally:
            self.tree.blockSignals(False)
        self._update_forward_enabled()

    def selected_items(self) -> list[ForwardItem]:
        items = [self._item_of(row) for row in self._checked_leaf_rows()]
        items = [item for item in items if item is not None]
        # Defensive guard: never return a partial Album even if some code path
        # managed to change a single child's check state.
        album_sizes: dict[int, int] = {}
        for entry in self._items:
            if entry.album_id:
                album_sizes[entry.album_id] = album_sizes.get(entry.album_id, 0) + 1
        selected_album_sizes: dict[int, int] = {}
        for item in items:
            if item.album_id:
                selected_album_sizes[item.album_id] = selected_album_sizes.get(item.album_id, 0) + 1
        items = [
            item for item in items
            if not item.album_id
            or selected_album_sizes.get(item.album_id, 0) == album_sizes.get(item.album_id, 0)
        ]
        items.sort(key=lambda item: item.message_id)
        return items

    def set_source_info(self, *, protected: bool = False, source_label: str = ""):
        """Remember the scanned source's protection flag for the status pill."""
        self._protected = bool(protected)
        self._source_label = str(source_label or "").strip()
        status = "warning" if self._protected else "success"
        self.protected_hint.setText(_PROTECTED_HINT if self._protected else _NORMAL_HINT)
        self.protected_hint.setProperty("status", status)
        self.protected_hint.setToolTip(_PROTECTED_TOOLTIP if self._protected else _NORMAL_TOOLTIP)
        self.protected_hint.style().unpolish(self.protected_hint)
        self.protected_hint.style().polish(self.protected_hint)
        self.protected_hint.setVisible(True)

    def reset_source_info(self):
        """Clear source-specific metadata and restore the pre-scan state."""
        self._protected = False
        self._source_label = ""
        self.protected_hint.hide()
        self.protected_hint.setText(_NORMAL_HINT)
        self.protected_hint.setProperty("status", "success")
        self.protected_hint.setToolTip(_NORMAL_TOOLTIP)
        self.set_status(_EMPTY_HINT)

    def set_status(self, text: str):
        self.step1_status.setText(text)
        self.step1_status.setToolTip(text)

    def set_worker_progress(self, text: str):
        if text:
            self.set_status(text)

    def set_raw_messages(self, raw_messages: list[dict[str, Any]]):
        """Remember raw TDLib messages so album merge can reuse their file ids."""
        self._raw_by_id = {
            int(raw.get("id")): raw for raw in (raw_messages or [])
            if isinstance(raw, Mapping) and int(raw.get("id") or 0) > 0
        }
        self._update_forward_enabled()

    def raw_messages_for(self, items: list[ForwardItem]) -> list[dict[str, Any]]:
        return [
            self._raw_by_id[item.message_id] for item in items
            if item.message_id in self._raw_by_id
        ]

    def merge_stats(self) -> tuple[int, int]:
        """Return (mergeable photo/video count, resulting album count)."""
        rows = self._checked_leaf_rows()
        mergeable = 0
        for row in rows:
            item = self._item_of(row)
            if item is None or item.content_type not in ALBUM_CONTENT_TYPES:
                continue
            raw = self._raw_by_id.get(item.message_id)
            if raw is None or build_merge_item(raw) is not None:
                mergeable += 1
        limit = max(2, min(10, int(self._saved_options().get("merge_album_size", DEFAULT_ALBUM_SIZE) or 10)))
        return mergeable, len(_merge_batches(list(range(mergeable)), limit))

    def _update_forward_enabled(self):
        has_selection = bool(self._checked_leaf_rows())
        ready = has_selection and self.target() is not None and not self._busy
        mergeable, _batches = self.merge_stats()
        merge_ready = ready and mergeable >= MIN_ALBUM_SIZE
        if self._send_mode == _SEND_MODE_MERGE and not merge_ready and not self._busy:
            self._send_mode = _SEND_MODE_FORWARD
            self._persist_send_mode(self._send_mode)
            self._apply_send_mode_actions()
        size = self._album_size()
        is_merge = self._send_mode == _SEND_MODE_MERGE
        self.forward_button.setEnabled(merge_ready if is_merge else ready)
        self.forward_button.setText(
            f"合并转发（每条 {size} 条）" if is_merge else f"开始转发（{'去引用' if self._send_mode == _SEND_MODE_COPY else '含来源'}）"
        )
        self.send_mode_button.setText(f"{_SEND_MODE_LABELS[self._send_mode]} ▾")
        self.send_mode_button.setToolTip(
            "当前：" + _SEND_MODE_LABELS[self._send_mode]
            + "；点击切换普通转发（含来源 / 去引用）或合并转发"
        )
        self.album_size_combo.setVisible(is_merge)
        self.album_size_combo.setEnabled(not self._busy)
        self.forward_action.setEnabled(ready)
        self.copy_action.setEnabled(ready)
        self.merge_button.setEnabled(merge_ready)
        for widget in (self.pick_target_button, self.send_mode_button):
            widget.setEnabled(not self._busy)

    def set_busy(self, active: bool, mode: str = ""):
        self._busy = bool(active)
        enabled = not self._busy
        # Keep the message list enabled during forwarding so its state and
        # details remain readable instead of greying out the whole table.
        for widget in (
            self.forward_button, self.merge_button, self.copy_action,
            self.forward_action, self.select_all_button, self.select_none_button,
            self.expand_all_button, self.collapse_all_button,
        ):
            widget.setEnabled(enabled)
        self.forward_button.setText("开始转发")
        self.pause_button.setVisible(self._busy and mode == "forward")
        self.pause_button.setEnabled(self._busy and mode == "forward")
        self.stop_button.setVisible(self._busy)
        self.stop_button.setEnabled(self._busy)
        if active and mode == "forward":
            self.set_status(f"正在{MODE_LABELS[self.mode()]}所选消息…")
        elif active and mode == "merge":
            self.set_status(f"正在合并转发（每条 {self._album_size()} 条）…")
        self._update_forward_enabled()
        self.busy_changed.emit(self._busy)

    def set_paused(self, message: str = ""):
        """Restore idle controls with the primary action offering a resume."""
        self.set_busy(False)
        self.forward_button.setText("继续转发")
        if message:
            self.set_status(message)

    def _show_forward_menu(self, position):
        menu = QMenu(self)
        reset = QAction("放弃转发进度，全部重新发送", self)
        reset.triggered.connect(self.progress_reset_requested.emit)
        menu.addAction(reset)
        menu.exec(self.forward_button.mapToGlobal(position))

    def set_merge_result(self, result):
        """Mark rows after an album merge job, including delete outcomes."""
        status = result.summary
        self.set_status(status)
        deleted_ids = set(result.deleted or [])
        merged_ids = set(result.merged_sources or [])
        failed = {int(item.get("message_id") or 0): str(item.get("error") or "") for item in result.failed}
        delete_failed = {
            int(item.get("message_id") or 0): str(item.get("error") or "")
            for item in result.delete_failed
        }
        skipped = {int(item.get("message_id") or 0): str(item.get("error") or "") for item in result.skipped}
        for row in self._iter_rows():
            item = self._item_of(row)
            if not isinstance(item, ForwardItem) or row.childCount():
                continue
            mid = item.message_id
            if mid in deleted_ids:
                row.setText(4, "已删除")
                row.setToolTip(4, "新相册已发送，原消息已删除")
            elif mid in merged_ids:
                row.setText(4, "已合并发送")
                row.setToolTip(4, delete_failed.get(mid, "已用 inputFileId 重发为新相册"))
            elif mid in failed:
                row.setText(4, "失败")
                row.setToolTip(4, failed[mid])
            elif mid in skipped:
                row.setText(4, "不支持")
                row.setToolTip(4, skipped[mid])
        return status

    def set_result(self, result: ForwardResult):
        status = result.summary
        self.set_status(status)
        failed = {
            int(fail.get("message_id") or 0): str(fail.get("error") or "")
            for fail in result.failed
        }
        for row in self._iter_rows():
            item = self._item_of(row)
            if not isinstance(item, ForwardItem) or row.childCount():
                continue
            if item.message_id in result.forwarded:
                row.setText(4, "已转发")
            elif item.message_id in failed:
                row.setText(4, "失败")
                row.setToolTip(4, failed[item.message_id])
        return status

    def forward_options(self) -> ForwardOptions:
        from ...config import loader as config_loader
        from ...telegram.message_forward import DEFAULT_PACING, pacing_values

        saved = self._saved_options()
        pacing = str(saved.get("pacing") or DEFAULT_PACING)
        batch_size, interval = pacing_values(
            pacing,
            custom_batch_size=saved.get("custom_batch_size"),
            custom_interval=saved.get("custom_interval"),
        )
        try:
            custom_batch = int(saved.get("custom_batch_size") or 1)
        except (TypeError, ValueError):
            custom_batch = 1
        try:
            custom_interval = float(saved.get("custom_interval") or 1.0)
        except (TypeError, ValueError):
            custom_interval = 1.0
        return ForwardOptions(
            mode=self.mode(),
            remove_caption=self.remove_caption(),
            batch_size=batch_size,
            interval=interval,
            max_rate_wait=getattr(config_loader, "RATE_LIMIT_MAX_WAIT_SECONDS", 1800),
            pacing=pacing,
            custom_batch_size=custom_batch,
            custom_interval=custom_interval,
        )

    def merge_options(self) -> MergeOptions:
        from ...config import loader as config_loader

        saved = self._saved_options()
        forward_opts = self.forward_options()
        try:
            album_size = max(2, min(10, int(saved.get("merge_album_size", DEFAULT_ALBUM_SIZE) or 10)))
        except (TypeError, ValueError):
            album_size = DEFAULT_ALBUM_SIZE
        return MergeOptions(
            album_size=album_size,
            interval=forward_opts.interval,
            max_rate_wait=getattr(config_loader, "RATE_LIMIT_MAX_WAIT_SECONDS", 1800),
            caption_policy=str(saved.get("merge_caption_policy") or CAPTION_FIRST),
            remove_caption=self.remove_caption(),
            delete_source=bool(saved.get("merge_delete_source", False)),
        )


__all__ = ["MessageForwardPage"]
