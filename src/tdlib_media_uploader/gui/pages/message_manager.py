# -*- coding: utf-8 -*-
"""Unified message management workbench (shared scan + title editing / directory).

Step 1 collects the source and scan scope once. Step 2 sits directly below the
scan card and offers "视频标题编辑" / "生成目录" so the user can decide what to
do with the scanned messages. Default options live in "设置 → 目录与标题"; the
"参数设置" button sits after the scan button and jumps directly to the matching settings card.
"""

from __future__ import annotations

from datetime import datetime
from json import dumps, loads
from typing import Callable, Sequence

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.identity import canonical_target
from ...telegram.title_history import TitleHistoryEntry
from ..components.history_table import stretch_history_columns, style_history_table
from ..components.primitives import ElidedLabel, EmptyState, MetricTile, PageHeader, Panel
from ..components.scan_scope import ScanScopeBar
from ..source_names import source_display_ids, source_display_name
from ..icons import get_svg_icon
from ..theme import SPACE

_HISTORY_ENTRY_ROLE = int(Qt.ItemDataRole.UserRole)


def _one_line(text: str, limit: int = 52) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _target_key(target: dict | None) -> str:
    if not isinstance(target, dict):
        return ""
    try:
        canonical = canonical_target(dict(target))
    except ValueError:
        return ""
    return dumps(canonical, sort_keys=True, separators=(",", ":"))


class _CompactStack(QStackedWidget):
    """Avoid inflating the workspace minimum height with embedded preview panes."""

    def minimumSizeHint(self) -> QSize:
        return QSize(280, 120)


class MessageManagerPage(QWidget):
    """One upload-styled workbench: shared scan first, then title or directory."""

    open_settings_requested = Signal(str)
    history_requested = Signal()
    revert_requested = Signal(list)
    pick_source_requested = Signal(str)
    download_requested = Signal()
    download_pause_requested = Signal()
    download_stop_requested = Signal()
    forward_requested = Signal()
    forward_stop_requested = Signal()
    forward_checkpoint_reset_requested = Signal()

    TABS = (
        ("title", "视频标题管理", "title"),
        ("toc", "目录生成", "toc"),
        ("download", "媒体下载", "download"),
        ("forward", "消息转发", "toc"),
        ("history", "操作记录", "history"),
    )

    SUBTITLES = {
        "title": "读取已发媒体消息，生成 Album 标题并在线写回。",
        "toc": "提取每组标题与消息链接，汇总成带超链接的目录消息。",
        "download": "读取来源中的媒体文件，按类型勾选并下载到本地目录。",
        "forward": "读取来源消息，按含来源 / 去引用普通转发或合并转发发送到目标。",
        "history": "查看本地目录与标题操作历史，可勾选并回退标题写回。",
    }

    def __init__(self, *, title_page, toc_page, download_page=None, forward_page=None, preferences=None,
                 parent=None, resolve_names: Callable[[dict], dict[str, str]] | None = None):
        super().__init__(parent)
        self.title_page = title_page
        self.toc_page = toc_page
        if download_page is None:
            from .media_download import MediaDownloadPage
            download_page = MediaDownloadPage(preferences=preferences)
        self.download_page = download_page
        if forward_page is None:
            from .message_forward import MessageForwardPage
            forward_page = MessageForwardPage(preferences=preferences)
        self.forward_page = forward_page
        self.preferences = preferences
        self._resolve_names = resolve_names
        self._resolved_names: dict[str, dict[str, str]] = {}
        self._syncing = False
        self._forward_checkpoint_seen = 0
        self._current_tab = "toc"
        self._history_entries: list[TitleHistoryEntry] = []
        self._build_ui()
        self._install_sync()
        self.set_current_tab("toc")

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = PageHeader("工作区", "消息管理")
        self.header.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["xs"])
        self.stop_buttons: dict[str, QPushButton] = {}
        self.pause_buttons: dict[str, QPushButton] = {}
        all_pages = (
            ("title", self.title_page), ("toc", self.toc_page),
            ("download", self.download_page), ("forward", self.forward_page),
        )
        for key, page in all_pages:
            # Pause lives on the primary Start Download button; no duplicate
            # pause button in the page header.
            stop_button = getattr(page, "stop_button", None)
            if stop_button is not None:
                stop_button.setEnabled(False)
                stop_button.hide()
                self.header.actions.addWidget(stop_button)
                self.stop_buttons[key] = stop_button
            embedded_header = getattr(page, "header", None)
            if embedded_header is not None:
                embedded_header.hide()
            step_pill = getattr(page, "step_pill", None)
            if step_pill is not None:
                step_pill.hide()
            source_panel = getattr(page, "source_panel", None)
            if source_panel is not None:
                source_panel.hide()
            preview_panel = getattr(page, "preview_panel", None)
            if preview_panel is not None and hasattr(preview_panel, "title_label"):
                preview_panel.title_label.hide()
            # Embedded title/directory pages hide their own header; remove the
            # leftover top margin so every tab's preview card starts at the same
            # y directly below the segmented tab bar.
            scroll = getattr(page, "scroll", None)
            scroll_widget = scroll.widget() if hasattr(scroll, "widget") else None
            if scroll_widget is not None and scroll_widget.layout() is not None:
                scroll_widget.layout().setContentsMargins(
                    SPACE["xl"], 0, SPACE["xl"], SPACE["xs"]
                )
            empty_state = getattr(page, "empty_state", None)
            if empty_state is not None:
                # Keep the embedded empty state vertically centered in the
                # expanded preview area instead of hugging the top edge.
                empty_state.setMaximumHeight(16777215)
                empty_state.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                empty_state.layout().setAlignment(Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.header)

        # Step 1: one shared source + scan scope for both follow-up actions.
        scan_card = Panel("第 1 步 · 选择来源与扫描范围", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        scan_card.body.setSpacing(SPACE["xs"])

        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.setSpacing(SPACE["xs"])
        source_lbl = QLabel("频道/超级群")
        source_lbl.setObjectName("mutedLabel")
        source_lbl.setFixedWidth(80)
        # Hidden combo keeps the two sub-pages and the shared card in sync,
        # while the visible card mirrors the upload page's target presentation.
        self.source_combo = QComboBox()
        self.source_combo.setPlaceholderText("选择本地记录中的目标，或点击右侧查找…")
        self.source_combo.hide()
        self.source_name_label = ElidedLabel("未选择来源")
        self.source_name_label.setObjectName("sectionTitle")
        self.source_name_label.setContentsMargins(0, 0, 0, 0)
        self.source_name_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.source_name_label.setMinimumWidth(80)
        self.source_ids_label = QLabel()
        self.source_ids_label.setObjectName("mutedLabel")
        self.source_ids_label.hide()
        self.pick_source_button = QPushButton("选择来源…")
        self.pick_source_button.setObjectName("secondaryButton")
        self.pick_source_button.setIcon(get_svg_icon("search", 12, 12))
        self.pick_source_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_source_button.setToolTip("与上传目标相同的选择方式：在线搜索、常用/最近目标或手动填写 ID")
        self.pick_source_button.clicked.connect(self._shared_pick_clicked)
        source_row.addWidget(source_lbl)
        source_row.addWidget(self.source_name_label, 1)
        source_row.addWidget(self.source_ids_label)
        source_row.addWidget(self.pick_source_button)
        scan_card.body.addLayout(source_row)

        self.scan_bar = ScanScopeBar()
        self.scan_bar.setToolTip("全部扫描 / 按日期范围 / 最近 N 条消息或 N 组媒体")
        self.extract_button = QPushButton("提取分组与链接")
        self.extract_button.setObjectName("primaryButton")
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        self.extract_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.extract_button.clicked.connect(self._extract_clicked)
        self.extract_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.extract_button.customContextMenuRequested.connect(self._scan_context_menu)
        self.options_toggle = QPushButton("参数设置")
        self.options_toggle.setObjectName("secondaryButton")
        self.options_toggle.setIcon(get_svg_icon("sliders", 12, 12))
        self.options_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.options_toggle.setToolTip("打开「设置」中对应栏目的默认参数（目录 / 标题 / 下载 / 转发）")
        self.scan_status = ElidedLabel("选择来源与扫描范围后，提取分组与链接")
        self.scan_status.setObjectName("mutedLabel")
        # Scan bar gets its own row so neither the dropdowns nor the action
        # buttons are squeezed when the sidebar keeps its text at narrow widths.
        scope_row = QHBoxLayout()
        scope_row.setContentsMargins(0, 0, 0, 0)
        scope_row.setSpacing(SPACE["xs"])
        scope_row.addWidget(self.scan_bar, 1)
        scan_card.body.addLayout(scope_row)

        scan_row = QHBoxLayout()
        scan_row.setContentsMargins(0, 0, 0, 0)
        scan_row.setSpacing(SPACE["xs"])
        scan_row.addWidget(self.extract_button)
        scan_row.addWidget(self.options_toggle)
        scan_row.addStretch(1)
        self.scan_row = scan_row
        scan_card.body.addLayout(scan_row)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(SPACE["xs"])
        status_row.addWidget(self.scan_status, 1)
        scan_card.body.addLayout(status_row)
        root.addWidget(scan_card)

        # Step 2: after scanning, choose to edit titles or generate a directory.
        action_card = Panel("第 2 步 · 扫描后选择处理方式", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        action_card.body.setSpacing(SPACE["xs"])
        seg_frame = QFrame()
        seg_frame.setObjectName("segmentedFrame")
        seg_frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        seg_layout = QHBoxLayout(seg_frame)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)

        self.tab_buttons: dict[str, QPushButton] = {}
        for key, label, _icon_name in self.TABS:
            button = QPushButton(label)
            button.setObjectName("segmentedButton")
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, tab=key: self.set_current_tab(tab))
            seg_layout.addWidget(button)
            self.tab_buttons[key] = button
        seg_layout.addStretch(1)
        action_card.body.addWidget(seg_frame, 0, Qt.AlignmentFlag.AlignLeft)

        self.stack = _CompactStack()
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.stack.addWidget(self.title_page)
        self.stack.addWidget(self.toc_page)
        self.stack.addWidget(self.download_page)
        self.stack.addWidget(self.forward_page)
        self.history_widget = self._build_history_widget()
        self.content_stack = QStackedWidget()
        self.content_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.content_stack.addWidget(self.stack)
        self.content_stack.addWidget(self.history_widget)
        action_card.body.addWidget(self.content_stack, 1)
        action_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.addWidget(action_card, 1)

        self.options_toggle.clicked.connect(self._request_settings)
        self.title_page.open_settings_requested.connect(lambda: self.open_settings_requested.emit("title"))
        self.toc_page.open_settings_requested.connect(lambda: self.open_settings_requested.emit("toc"))
        self.download_page.download_requested.connect(self._download_clicked)
        self.download_page.pause_requested.connect(self._download_pause_clicked)
        self.download_page.stop_requested.connect(self._download_stop_clicked)
        self.download_page.busy_changed.connect(lambda busy: self._on_page_busy("download", busy))
        self.forward_page.forward_requested.connect(self._forward_clicked)
        self.forward_page.stop_requested.connect(self._forward_stop_clicked)
        self.forward_page.busy_changed.connect(lambda busy: self._on_page_busy("forward", busy))

    def _build_history_widget(self) -> QWidget:
        """Compact operation-history card matching the title management style."""
        wrapper = QWidget()
        outer = QVBoxLayout(wrapper)
        outer.setContentsMargins(SPACE["xl"], 0, SPACE["xl"], SPACE["sm"])
        outer.setSpacing(0)

        host = Panel("", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        layout = host.body
        layout.setSpacing(SPACE["xs"])

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE["xs"])
        self.chip_history_total = MetricTile("总记录", compact=True)
        self.chip_history_open = MetricTile("可回退", compact=True)
        self.chip_history_done = MetricTile("已回退", compact=True)
        for tile in (self.chip_history_total, self.chip_history_open, self.chip_history_done):
            head.addWidget(tile)
        head.addSpacing(SPACE["xs"])
        self.history_status = ElidedLabel("勾选未回退的标题写回记录，可一键恢复写回前的标题。")
        self.history_status.setObjectName("mutedLabel")
        self.btn_history_refresh = QPushButton("刷新")
        self.btn_history_refresh.setObjectName("compactButton")
        self.btn_history_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_history_refresh.clicked.connect(self.history_requested.emit)
        self.btn_history_revert = QPushButton("回退所选")
        self.btn_history_revert.setObjectName("compactButton")
        self.btn_history_revert.setEnabled(False)
        self.btn_history_revert.clicked.connect(self._revert_selected_history)
        head.addWidget(self.history_status, 1)
        head.addWidget(self.btn_history_refresh)
        head.addWidget(self.btn_history_revert)
        layout.addLayout(head)

        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["选择", "日期", "原始标题", "新标题", "状态"])
        style_history_table(self.history_table)
        stretch_history_columns(self.history_table, fixed={0: 42, 1: 96, 4: 76})
        self.history_table.itemChanged.connect(self._on_history_item_changed)

        self.history_empty = EmptyState(
            "history", "还没有标题写回记录",
            "完成一次标题写回后，这里会列出原始标题与新标题，可勾选并一键回退。",
            compact=True,
        )
        self.history_empty.setMaximumHeight(16777215)
        self.history_empty.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.history_empty.layout().setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.history_stack = QStackedWidget()
        self.history_stack.addWidget(self.history_empty)
        self.history_stack.addWidget(self.history_table)
        self.history_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.history_stack, 1)
        outer.addWidget(host, 1)
        return wrapper

    def set_history_entries(self, entries: Sequence[TitleHistoryEntry]):
        """Populate the inline history table from local title write-back records."""
        self._history_entries = list(entries)
        self.history_table.blockSignals(True)
        self.history_table.setRowCount(0)
        for entry in reversed(self._history_entries):
            row = self.history_table.rowCount()
            self.history_table.insertRow(row)
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsEnabled if entry.reverted
                else Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            check.setCheckState(Qt.CheckState.Unchecked)
            self.history_table.setItem(row, 0, check)
            when = datetime.fromtimestamp(entry.timestamp).strftime("%Y-%m-%d") if entry.timestamp else "-"
            self.history_table.setItem(row, 1, QTableWidgetItem(when))
            self.history_table.setItem(row, 2, QTableWidgetItem(_one_line(entry.old_caption) or "（无标题）"))
            self.history_table.setItem(row, 3, QTableWidgetItem(_one_line(entry.new_caption) or "（无标题）"))
            self.history_table.setItem(row, 4, QTableWidgetItem("已回退" if entry.reverted else "可回退"))
            for col in range(5):
                item = self.history_table.item(row, col)
                if item is not None:
                    item.setData(_HISTORY_ENTRY_ROLE, entry.id)
        self.history_table.blockSignals(False)
        self.history_stack.setCurrentWidget(
            self.history_table if self._history_entries else self.history_empty
        )
        self.history_status.setText(
            f"本地共 {len(self._history_entries)} 条标题写回记录，勾选未回退项即可恢复原标题。"
            if self._history_entries else "勾选未回退的标题写回记录，可一键恢复写回前的标题。"
        )
        self.chip_history_total.set_value(str(len(self._history_entries)))
        self.chip_history_open.set_value(
            str(sum(1 for entry in self._history_entries if not entry.reverted))
        )
        self.chip_history_done.set_value(
            str(sum(1 for entry in self._history_entries if entry.reverted))
        )
        self._on_history_item_changed()

    def selected_history_entries(self) -> list[TitleHistoryEntry]:
        selected_ids = {
            str(self.history_table.item(row, 0).data(_HISTORY_ENTRY_ROLE) or "")
            for row in range(self.history_table.rowCount())
            if self.history_table.item(row, 0) is not None
            and self.history_table.item(row, 0).checkState() == Qt.CheckState.Checked
        }
        by_id = {entry.id: entry for entry in self._history_entries}
        return [
            by_id[entry_id] for entry_id in selected_ids
            if entry_id in by_id and not by_id[entry_id].reverted and by_id[entry_id].message_id
        ]

    def _on_history_item_changed(self, *_args):
        self.btn_history_revert.setEnabled(bool(self.selected_history_entries()))

    def _revert_selected_history(self):
        selected = self.selected_history_entries()
        if selected:
            self.revert_requested.emit(selected)

    def _install_sync(self):
        for key, page in (("title", self.title_page), ("toc", self.toc_page)):
            original_choices = page.set_source_choices
            original_target = page.set_source_target

            def wrap_choices(orig, p):
                def call(choices):
                    orig(choices)
                    self._sync_shared_source(p)
                return call

            def wrap_target(orig, p):
                def call(target, names=None):
                    orig(target, names)
                    self._sync_shared_source(p)
                return call

            page.set_source_choices = wrap_choices(original_choices, page)
            page.set_source_target = wrap_target(original_target, page)
            if hasattr(page, "busy_changed"):
                page.busy_changed.connect(lambda busy, k=key: self._on_page_busy(k, busy))

        self.source_combo.currentIndexChanged.connect(self._shared_source_changed)
        self.scan_bar.changed.connect(self._shared_scan_changed)
        self._sync_shared_source(self.title_page if self.current_tab() == "title" else self.toc_page)
        self._sync_shared_scan(self.title_page if self.current_tab() == "title" else self.toc_page)

    def _sync_shared_source(self, page):
        if self._syncing:
            return
        self._syncing = True
        try:
            combo = self.source_combo
            source = page.source_combo
            # When a source was just picked on one page, the shared selector must
            # follow that page rather than snapping back to the previously shown
            # target (otherwise download/forward scans would still use the old chat).
            previous = _target_key(page.source_selected()) or _target_key(self.source_combo.currentData())
            combo.blockSignals(True)
            combo.clear()
            row = -1
            for index in range(source.count()):
                combo.addItem(source.itemText(index), source.itemData(index))
                if _target_key(source.itemData(index)) == previous:
                    row = combo.count() - 1
            if row < 0 and combo.count():
                row = 0
            if row >= 0:
                combo.setCurrentIndex(row)
            combo.blockSignals(False)
            self._refresh_source_ids()

            other = self.toc_page if page is self.title_page else self.title_page
            key = _target_key(page.source_selected())
            if key and _target_key(other.source_selected()) != key:
                other_combo = other.source_combo
                other_row = -1
                for index in range(other_combo.count()):
                    if _target_key(other_combo.itemData(index)) == key:
                        other_row = index
                        break
                if other_row < 0:
                    for index in range(source.count()):
                        if _target_key(source.itemData(index)) == key:
                            other_combo.blockSignals(True)
                            other_combo.addItem(source.itemText(index), source.itemData(index))
                            other_combo.blockSignals(False)
                            other_row = other_combo.count() - 1
                            break
                if other_row >= 0:
                    other_combo.blockSignals(True)
                    other_combo.setCurrentIndex(other_row)
                    other_combo.blockSignals(False)
                    other._source_names[key] = dict(page._source_names.get(key) or {})
                    other._source_changed()
        finally:
            self._syncing = False
            for page in (self.download_page, self.forward_page):
                reset = getattr(page, "reset_source_info", None)
                if callable(reset):
                    reset()

    def _source_names_for(self, target: dict, key: str) -> dict[str, str]:
        names: dict[str, str] = {}
        page = self.title_page if self.current_tab() == "title" else self.toc_page
        names.update(dict(getattr(page, "_source_names", {}).get(key) or {}))
        if self.preferences is not None:
            names.update(dict(self.preferences.get_target_label(target)))
        is_channel = str(target.get("target_mode", "forum_topic")) == "channel"
        missing = (not names.get("chat_title")) or (
            not is_channel and target.get("forum_topic_id") and not names.get("topic_name")
        )
        if missing and self._resolve_names is not None:
            if key not in self._resolved_names:
                try:
                    self._resolved_names[key] = dict(self._resolve_names(target) or {})
                except Exception:  # noqa: BLE001 - name lookup must never block the UI
                    self._resolved_names[key] = {}
            names.update({k: v for k, v in self._resolved_names[key].items() if v})
            if self._resolved_names[key] and hasattr(page, "_source_names"):
                page._source_names[key] = {**dict(page._source_names.get(key) or {}), **self._resolved_names[key]}
        return names

    def _refresh_source_ids(self):
        target = self.source_combo.currentData()
        if not isinstance(target, dict) or not target.get("chat_id"):
            self.source_name_label.setText("未选择来源")
            self.source_name_label.setToolTip("")
            self.source_ids_label.setText("")
            self.source_ids_label.hide()
            return
        key = _target_key(target)
        names = self._source_names_for(target, key)
        display = source_display_name(target, names)
        ids = source_display_ids(target)
        compact = f"· {target['chat_id']}"
        self.source_name_label.setText(display)
        self.source_name_label.setToolTip(f"{display}\n{ids}" if ids else display)
        self.source_ids_label.setText(compact)
        self.source_ids_label.setToolTip(ids)
        self.source_ids_label.show()

    def _shared_source_changed(self, *_args):
        if self._syncing:
            return
        self._syncing = True
        try:
            key = _target_key(self.source_combo.currentData())
            for page in (self.title_page, self.toc_page):
                combo = page.source_combo
                row = -1
                for index in range(combo.count()):
                    if _target_key(combo.itemData(index)) == key:
                        row = index
                        break
                combo.blockSignals(True)
                if row >= 0:
                    combo.setCurrentIndex(row)
                combo.blockSignals(False)
                if row >= 0:
                    page._source_changed()
            self._refresh_source_ids()
        finally:
            self._syncing = False

    def _sync_shared_scan(self, page):
        if self._syncing:
            return
        self._syncing = True
        try:
            self.scan_bar.apply_scope(page.scan_scope())
        finally:
            self._syncing = False

    def _shared_scan_changed(self, *_args):
        if self._syncing:
            return
        self._syncing = True
        try:
            scope = self.scan_bar.scope()
            for page in (self.title_page, self.toc_page):
                page.scan_bar.apply_scope(scope)
                if hasattr(page, "_save_options"):
                    page._save_options()
                if hasattr(page, "_save_format_options"):
                    page._save_format_options()
        finally:
            self._syncing = False

    def _on_page_busy(self, key: str, busy: bool):
        if key != self.current_tab():
            return
        self.extract_button.setEnabled(not busy)
        self.source_combo.setEnabled(not busy)
        self.pick_source_button.setEnabled(not busy)
        self.scan_bar.setEnabled(not busy)
        for stop_key, stop_button in self.stop_buttons.items():
            stop_button.setVisible(stop_key == key and busy)
            stop_button.setEnabled(busy)
        # All four tabs share the same scan-row status label for visual
        # consistency; download status text stays fixed during a transfer.
        self.scan_status.setVisible(True)
        page = {
            "title": self.title_page, "toc": self.toc_page,
            "download": self.download_page, "forward": self.forward_page,
        }.get(key)
        if page is not None:
            self.scan_status.setText(page.step1_status.text())

    def _shared_pick_clicked(self):
        if self.current_tab() == "history":
            return
        self.pick_source_requested.emit("all")

    def set_forward_checkpoint_seen(self, raw_seen: int) -> None:
        """Reflect a saved forward-scan checkpoint on the shared scan button."""
        self._forward_checkpoint_seen = max(0, int(raw_seen or 0))
        self._refresh_forward_scan_label()

    def _refresh_forward_scan_label(self) -> None:
        if self.current_tab() != "forward":
            return
        if self._forward_checkpoint_seen > 0:
            self.extract_button.setText("从断点继续读取")
            self.extract_button.setToolTip(
                f"从上次中断处继续读取（已扫描 {self._forward_checkpoint_seen} 条）；"
                "右键菜单可放弃断点并从头读取。"
            )
        else:
            self.extract_button.setText("读取消息列表")
            self.extract_button.setToolTip("")

    def _scan_context_menu(self, position):
        if self.current_tab() != "forward" or self._forward_checkpoint_seen <= 0:
            return
        from PySide6.QtWidgets import QMenu  # noqa: PLC0415

        menu = QMenu(self)
        action = menu.addAction("放弃扫描断点，从头读取")
        chosen = menu.exec(self.extract_button.mapToGlobal(position))
        if chosen is action:
            self.forward_checkpoint_reset_requested.emit()

    def _extract_clicked(self):
        tab = self.current_tab()
        if tab == "history":
            return
        if tab == "download":
            self.download_page.extract_requested.emit()
            return
        if tab == "forward":
            self.forward_page.extract_requested.emit()
            return
        page = self.title_page if tab == "title" else self.toc_page
        page.extract_requested.emit()

    def _download_clicked(self):
        if self.current_tab() == "download":
            self.download_requested.emit()

    def _download_pause_clicked(self):
        if self.current_tab() == "download":
            self.download_pause_requested.emit()

    def _download_stop_clicked(self):
        if self.current_tab() == "download":
            self.download_stop_requested.emit()

    def _forward_clicked(self):
        if self.current_tab() == "forward":
            self.forward_requested.emit()

    def _forward_stop_clicked(self):
        if self.current_tab() == "forward":
            self.forward_stop_requested.emit()

    def _request_settings(self):
        tab = self.current_tab()
        self.open_settings_requested.emit(
            tab if tab in ("title", "toc", "download", "forward") else "toc"
        )

    def set_current_tab(self, tab: str, *, keep_options: bool = False):
        if tab not in self.tab_buttons:
            tab = "toc"
        self._current_tab = tab
        for key, button in self.tab_buttons.items():
            active = (key == tab)
            button.setChecked(active)
            button.setProperty("active", "true" if active else "false")
            button.style().unpolish(button)
            button.style().polish(button)
        self.header.set_subtitle(self.SUBTITLES[tab])
        if tab == "history":
            self.content_stack.setCurrentWidget(self.history_widget)
            self.scan_status.setVisible(True)
            self.options_toggle.setEnabled(False)
            self.options_toggle.setVisible(False)
            self.extract_button.setEnabled(False)
            self.extract_button.setText("提取分组与链接")
            self.scan_status.setText("查看本地标题写回与目录操作历史")
            self.history_requested.emit()
            return
        is_download = tab == "download"
        is_forward = tab == "forward"
        standalone = is_download or is_forward
        self.options_toggle.setEnabled(True)
        self.options_toggle.setVisible(True)
        self.extract_button.setText(
            "读取媒体列表" if is_download else ("读取消息列表" if is_forward else "提取分组与链接")
        )
        page = (
            self.download_page if is_download else
            (self.forward_page if is_forward else
             (self.title_page if tab == "title" else self.toc_page))
        )
        self.content_stack.setCurrentWidget(self.stack)
        self.stack.setCurrentWidget(page)
        if not standalone:
            self._sync_shared_scan(page)
        self.scan_status.setText(page.step1_status.text())
        self._on_page_busy(tab, bool(getattr(page, "_busy", False)))
        self._refresh_forward_scan_label()

    def current_tab(self) -> str:
        return self._current_tab

    def toggle_options(self, tab: str = "title"):
        """Open the "设置 → 目录与标题" page for the given tab."""
        if tab not in ("title", "toc"):
            tab = "toc"
        self.open_settings_requested.emit(tab)

    def open_options(self, tab: str = "title"):
        """Open the "设置 → 目录与标题" page for the given tab."""
        self.toggle_options(tab)

    def apply_preferences(self):
        """Refresh both embedded workbenches after default options changed."""
        self.title_page.apply_preferences()
        self.toc_page.apply_preferences()
        self._sync_shared_source(self.title_page if self.current_tab() == "title" else self.toc_page)
        self._sync_shared_scan(self.title_page if self.current_tab() == "title" else self.toc_page)

    def refresh_theme(self):
        """Refresh embedded glyphs on theme switch."""
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        for page in (self.title_page, self.toc_page, self.download_page, self.forward_page):
            if hasattr(page, "refresh_theme"):
                page.refresh_theme()
        self.history_empty.refresh_theme()
