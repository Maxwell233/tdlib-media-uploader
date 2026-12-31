# -*- coding: utf-8 -*-
"""Title editor page: read channel/topic media, edit ``Album N`` titles and write them back."""

from __future__ import annotations

from dataclasses import replace
from json import dumps
from typing import Any, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.album import DEFAULT_CAPTION_LIMIT
from ...core.caption_style import caption_html
from ...core.identity import canonical_target
from ...telegram.scan_scope import COUNT_MODE, MESSAGE_UNIT, ScanScope
from ...telegram.titles import (
    DEFAULT_TITLE_HISTORY_LIMIT,
    MAX_TITLE_HISTORY_LIMIT,
    SKIP_REASON_LABELS,
    TitleExtraction,
    TitleGroup,
    TitleItem,
    TitleOptions,
    clean_original_caption,
    format_title_caption,
    summarize_edit_result,
    title_base_label,
)
from ..components.caption_styles import CaptionRichDelegate, CaptionStyleRow
from ..components.primitives import (
    ElidedLabel, EmptyState, MetricTile, PageHeader, Panel, RoundedSpinBox,
)
from ..config_service import get_cfg, write_config_values
from ..components.scan_scope import ScanScopeBar
from ..components.steps import StepPill, StepRail
from ..dialogs.title_apply_dialog import TitlePreviewDialog
from ..icons import get_svg_icon
from ..theme import SPACE

_GROUP_ROLE = int(Qt.ItemDataRole.UserRole)
_ORIGINAL_ROLE = _GROUP_ROLE + 8
_EMPTY_HINT = "选择频道、超级群或话题后点击“读取媒体并生成标题”，这里会列出 Album 1、Album 2… 与对应文件名。"
_INITIAL_HINT = "请选择来源频道或超级群，然后点击“读取媒体并生成标题”。"
_TITLE_PREVIEW_ITEMS = (
    TitleItem(1, "messageVideo", "旅行01.mp4", caption="旅行实拍 · 原说明"),
    TitleItem(2, "messageVideo", "旅行02.mp4"),
    TitleItem(3, "messagePhoto", "@image#1:Clipboard_Screenshot.png"),
)
_TITLE_PREVIEW_ORIGINAL = _TITLE_PREVIEW_ITEMS[0].caption


def _target_key(target: dict | None) -> str:
    if not isinstance(target, dict):
        return ""
    try:
        canonical = canonical_target(dict(target))
    except ValueError:
        return ""
    return dumps(canonical, sort_keys=True, separators=(",", ":"))


def _first_line(text: str, limit: int = 60) -> str:
    for raw in str(text or "").splitlines():
        line = " ".join(raw.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return ""


class TitlePage(QWidget):
    """Read media messages, generate ``Album N`` titles and edit sent messages."""

    extract_requested = Signal()
    apply_requested = Signal()
    stop_requested = Signal()
    pick_source_requested = Signal(str)
    open_settings_requested = Signal()
    history_requested = Signal()
    busy_changed = Signal(bool)

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.preferences = preferences
        self._applying_preferences = False
        self.extraction: TitleExtraction | None = None
        self._display: list[TitleGroup] = []
        self._overrides: dict[str, str] = {}
        self.last_result: dict[str, Any] | None = None
        self.caption_limit = DEFAULT_CAPTION_LIMIT
        self._busy = False
        self._busy_mode = ""
        self._updating_tree = False
        self._updating_options = False
        self._updating_prefix = False
        self._loading_caption = False
        self._caption_over_limit = False
        self._limit_notice = False
        self._source_names: dict[str, dict[str, str]] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Kept for compatibility with the step-flow regression tests; the visible
        # step hint is the zero-row StepPill in the page header.
        self.step_rail = StepRail([
            ("选择来源", "选择频道/超级群、话题与标题规则"),
            ("核对生成标题", "检查 Album 顺序、文件名与提示"),
            ("写回 Telegram", "修改已发送媒体消息的标题"),
        ])
        self.step_rail.hide()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll, 1)

        # Action card stays pinned below the workbench so the write-back button
        # is always reachable without moving the page up and down.
        footer_host = QWidget()
        footer_layout = QVBoxLayout(footer_host)
        footer_layout.setContentsMargins(SPACE["xl"], SPACE["xs"], SPACE["xl"], SPACE["sm"])
        footer_layout.setSpacing(0)
        footer_layout.addWidget(self._build_apply_panel())
        outer.addWidget(footer_host)

        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACE["xl"], SPACE["sm"], SPACE["xl"], SPACE["xs"])
        layout.setSpacing(SPACE["md"])

        self.header = PageHeader(
            "整理与发布", "编辑标题",
            "读取已发媒体消息，生成 Album 标题并在线写回。",
        )
        self.step_pill = StepPill([
            ("选择来源", ""), ("核对并编辑", ""), ("预览并写回", ""),
        ])
        self.header.actions.addWidget(self.step_pill)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setIcon(get_svg_icon("stop", 12, 12))
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.clicked.connect(self.stop_requested)
        self.stop_button.hide()
        self.header.actions.addWidget(self.stop_button)
        layout.addWidget(self.header)

        self.source_panel = self._build_source_panel()
        self.preview_panel = self._build_preview_panel()
        layout.addWidget(self.source_panel)
        layout.addWidget(self.preview_panel, 1)

        stored = (
            self.preferences.get_page_options("title")
            if self.preferences is not None and hasattr(self.preferences, "get_page_options")
            else {}
        )
        self.load_caption_styles()
        self.apply_preferences(stored)
        self.step1_status.setText(_INITIAL_HINT)
        self.step1_status.setToolTip(_INITIAL_HINT)
        self._update_editor()
        self._update_chips()
        self._update_steps()

    # -- construction --------------------------------------------------
    def _build_source_panel(self) -> Panel:
        panel = Panel("第 1 步 · 选择来源与扫描范围", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        panel.body.setSpacing(SPACE["xs"])

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE["xs"])
        label = QLabel("频道/超级群")
        label.setObjectName("mutedLabel")
        label.setFixedWidth(92)
        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(220)
        self.source_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source_combo.setPlaceholderText("选择本地记录中的目标，或点击右侧查找…")
        self.source_combo.currentIndexChanged.connect(self._source_changed)
        self.pick_channel_button = QPushButton("查找频道…")
        self.pick_channel_button.setObjectName("secondaryButton")
        self.pick_channel_button.setIcon(get_svg_icon("search", 12, 12))
        self.pick_channel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_channel_button.setToolTip("与上传目标相同的选择方式：搜索、手动填写 ID，并在线核对当前账号")
        self.pick_channel_button.clicked.connect(lambda: self.pick_source_requested.emit("channel"))
        self.pick_group_button = QPushButton("查找群组和话题…")
        self.pick_group_button.setObjectName("secondaryButton")
        self.pick_group_button.setIcon(get_svg_icon("search", 12, 12))
        self.pick_group_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_group_button.setToolTip("与上传目标相同的选择方式：搜索、手动填写 ID，并在线核对当前账号")
        self.pick_group_button.clicked.connect(lambda: self.pick_source_requested.emit("forum_topic"))
        row.addWidget(label)
        row.addWidget(self.source_combo, 1)
        row.addWidget(self.pick_channel_button)
        row.addWidget(self.pick_group_button)
        panel.body.addLayout(row)

        self.target_ids_label = ElidedLabel()
        self.target_ids_label.setObjectName("monoLabel")
        self.target_ids_label.setContentsMargins(label.width() + SPACE["xs"], 0, 0, 0)
        panel.body.addWidget(self.target_ids_label)

        # Title rules and numbering defaults now live in Settings ->
        # Directory & Titles; keep the controls hidden for page state logic.
        self.options_box = QWidget()
        options_box_layout = QVBoxLayout(self.options_box)
        options_box_layout.setContentsMargins(0, 0, 0, 0)
        options_box_layout.setSpacing(SPACE["sm"])
        self.options_box.hide()

        # Block 1: group heading (first line of the generated caption).
        heading_frame = QFrame()
        heading_frame.setObjectName("insetFrame")
        heading_box = QVBoxLayout(heading_frame)
        heading_box.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
        heading_box.setSpacing(SPACE["xs"])
        self.group_title_check = QCheckBox("显示组标题")
        self.group_title_check.setChecked(True)
        self.group_title_check.setToolTip("关闭后生成的标题不包含第一行组标题")
        heading_box.addWidget(self.group_title_check)
        heading_detail = QHBoxLayout()
        heading_detail.setContentsMargins(0, 0, 0, 0)
        heading_detail.setSpacing(SPACE["xs"])
        self.numbering_enabled_check = QCheckBox("启用标题编号")
        self.numbering_enabled_check.setChecked(True)
        self.numbering_enabled_check.setToolTip(
            "关闭后组标题只显示前缀，不带数字序号；开启时按前缀与起始编号生成 Album 1、2、3…"
        )
        prefix_caption = QLabel("前缀")
        prefix_caption.setObjectName("mutedLabel")
        self.prefix_edit = QLineEdit("Album")
        self.prefix_edit.setFixedWidth(128)
        self.prefix_edit.setMaxLength(24)
        self.prefix_edit.setPlaceholderText("Album")
        self.prefix_edit.setAccessibleName("标题前缀")
        self.prefix_edit.setToolTip(
            "自定义每组标题的前缀，例如 Album 或 合集；留空时使用 Album。"
            "修改后自动标题立即重新生成，无需重新读取。"
        )
        start_caption = QLabel("起始编号")
        start_caption.setObjectName("mutedLabel")
        self.start_spin = RoundedSpinBox()
        self.start_spin.setObjectName("startSpin")
        self.start_spin.setRange(1, 9999)
        self.start_spin.setValue(1)
        self.start_spin.setFixedWidth(118)
        self.start_spin.setAccessibleName("起始编号")
        self.start_spin.setToolTip(
            "第一组的编号，随后各组依次递增；例如前缀 Album、起始编号 5 → Album 5、Album 6…"
        )
        heading_detail.addWidget(self.numbering_enabled_check)
        heading_detail.addSpacing(SPACE["sm"])
        heading_detail.addWidget(prefix_caption)
        heading_detail.addWidget(self.prefix_edit)
        heading_detail.addSpacing(SPACE["sm"])
        heading_detail.addWidget(start_caption)
        heading_detail.addWidget(self.start_spin)
        heading_detail.addStretch(1)
        heading_box.addLayout(heading_detail)
        self.group_style_row = CaptionStyleRow("组标题样式")
        self.group_style_row.changed.connect(self._caption_styles_changed)
        heading_box.addWidget(self.group_style_row)
        options_box_layout.addWidget(heading_frame)

        # Block 2: file name list (remaining lines of the generated caption).
        files_frame = QFrame()
        files_frame.setObjectName("insetFrame")
        files_box = QVBoxLayout(files_frame)
        files_box.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
        files_box.setSpacing(SPACE["xs"])
        self.keep_original_check = QCheckBox("保留原标题")
        self.keep_original_check.setChecked(False)
        self.keep_original_check.setToolTip(
            "开启后保留该组原有的消息说明文字，位置在新标题下方、文件名上方"
        )
        files_box.addWidget(self.keep_original_check)

        self.filenames_check = QCheckBox("包含文件名")
        self.filenames_check.setChecked(True)
        self.filenames_check.setToolTip(
            "开启时在组标题下方逐行列出组内媒体文件名"
        )
        files_box.addWidget(self.filenames_check)
        files_detail = QHBoxLayout()
        files_detail.setContentsMargins(0, 0, 0, 0)
        files_detail.setSpacing(SPACE["xs"])
        self.numbered_check = QCheckBox("文件名显示序号")
        self.numbered_check.setChecked(True)
        self.numbered_check.setToolTip(
            "按顺序显示 1. 名称、2. 名称…；无文件名的项用占位名称并占据序号"
        )
        files_detail.addWidget(self.numbered_check)
        files_detail.addStretch(1)
        files_box.addLayout(files_detail)
        self.filename_style_row = CaptionStyleRow("文件名样式")
        self.filename_style_row.changed.connect(self._caption_styles_changed)
        files_box.addWidget(self.filename_style_row)
        options_box_layout.addWidget(files_frame)

        for check in (
            self.group_title_check, self.keep_original_check,
            self.filenames_check, self.numbered_check,
            self.numbering_enabled_check,
        ):
            check.toggled.connect(self._options_changed)
        self.prefix_edit.textChanged.connect(self._options_changed)
        self.start_spin.valueChanged.connect(self._options_changed)

        self.rules_reset_button = QPushButton("恢复默认规则")
        self.rules_reset_button.setObjectName("compactButton")
        self.rules_reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rules_reset_button.setToolTip("恢复默认标题规则：Album 1 起、显示组标题、包含文件名与序号")
        self.rules_reset_button.clicked.connect(self.reset_title_options)
        self.options_preview_label = QLabel("实时预览：")
        self.options_preview_label.setObjectName("mutedLabel")
        self.options_preview_label.setWordWrap(True)
        preview_row = QHBoxLayout()
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(SPACE["xs"])
        preview_row.addWidget(self.options_preview_label, 1)
        preview_row.addWidget(self.rules_reset_button)
        options_box_layout.addLayout(preview_row)
        self._sync_options_enabled()
        self._refresh_options_preview()

        self.scan_bar = ScanScopeBar()
        self.scan_bar.setToolTip("全部扫描 / 按日期范围 / 最近 N 条消息或 N 组媒体")
        self.limit_spin = self.scan_bar.count_spin
        self.limit_spin.valueChanged.connect(self._limit_changed)
        self.scan_bar.changed.connect(self._scan_scope_changed)
        self.extract_button = QPushButton("读取媒体并生成标题")
        self.extract_button.setObjectName("primaryButton")
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        self.extract_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.extract_button.clicked.connect(self._request_extract)
        self.step1_status = ElidedLabel(_INITIAL_HINT)
        self.step1_status.setObjectName("mutedLabel")
        self.step1_status.setToolTip(_INITIAL_HINT)
        self.options_summary = ElidedLabel()
        self.options_summary.setObjectName("mutedLabel")
        self.options_summary.setToolTip("标题规则与编号设置；点击右侧按钮打开「设置 → 目录与标题」")
        self.options_button = QPushButton("标题选项…")
        self.options_button.setObjectName("compactButton")
        self.options_button.setIcon(get_svg_icon("sliders", 12, 12))
        self.options_button.setCheckable(True)
        self.options_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.options_button.setToolTip("展开/收起标题规则与标题编号选项")
        self.options_button.clicked.connect(self.open_settings_requested)
        scan_row = QHBoxLayout()
        scan_row.setContentsMargins(0, 0, 0, 0)
        scan_row.setSpacing(SPACE["xs"])
        scan_row.addWidget(self.scan_bar)
        scan_row.addWidget(self.extract_button)
        scan_row.addWidget(self.step1_status, 1)
        scan_row.addWidget(self.options_button)
        panel.body.addLayout(scan_row)
        return panel

    def _build_preview_panel(self) -> Panel:
        panel = Panel("第 2 步 · 核对并编辑标题", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        panel.body.setSpacing(SPACE["xs"])

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(SPACE["xs"])
        self.chip_groups = MetricTile("媒体组", compact=True)
        self.chip_items = MetricTile("媒体文件", compact=True)
        self.chip_changes = MetricTile("将更新", compact=True)
        for tile in (self.chip_groups, self.chip_items, self.chip_changes):
            toolbar.addWidget(tile)
        toolbar.addSpacing(SPACE["xs"])
        self.list_hint = ElidedLabel("勾选要写回的组，双击组可预览并编辑标题。")
        self.list_hint.setObjectName("mutedLabel")
        self.select_all_button = QPushButton("全选")
        self.select_all_button.setObjectName("compactButton")
        self.select_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button = QPushButton("全不选")
        self.select_none_button.setObjectName("compactButton")
        self.select_none_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        toolbar.addWidget(self.list_hint, 1)
        toolbar.addWidget(self.select_all_button)
        toolbar.addWidget(self.select_none_button)
        panel.body.addLayout(toolbar)

        self.titles_tree = QTreeWidget()
        self.titles_tree.setHeaderLabels(["Album / 媒体文件名", "类型", "当前标题", "新标题"])
        self.titles_tree.setRootIsDecorated(True)
        self.titles_tree.setUniformRowHeights(True)
        self.titles_tree.setAlternatingRowColors(True)
        self.titles_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.titles_tree.setMinimumHeight(120)
        self.titles_tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.titles_tree.setAccessibleName("媒体组标题列表")
        self.titles_tree.setToolTip("双击媒体组预览并编辑标题")
        header = self.titles_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.titles_tree.setItemDelegateForColumn(
            3, CaptionRichDelegate(
                lambda: (self.group_style_row.styles(), self.filename_style_row.styles()),
                self.titles_tree, middle_role=_ORIGINAL_ROLE,
            ),
        )
        self.titles_tree.itemChanged.connect(self._item_changed)
        self.titles_tree.currentItemChanged.connect(lambda *_args: self._update_editor())
        self.titles_tree.itemDoubleClicked.connect(self._preview_group)

        editor_side = QWidget()
        editor_side_layout = QVBoxLayout(editor_side)
        editor_side_layout.setContentsMargins(0, 0, 0, 0)
        editor_side_layout.setSpacing(SPACE["xs"])
        editor_head = QHBoxLayout()
        editor_head.setContentsMargins(0, 0, 0, 0)
        editor_head.setSpacing(SPACE["xs"])
        editor_title = QLabel("选中组的新标题（可修改）")
        editor_title.setObjectName("sectionTitle")
        self.caption_count = QLabel("")
        self.caption_count.setObjectName("captionCount")
        self.reset_title_button = QPushButton("恢复自动标题")
        self.reset_title_button.setObjectName("compactButton")
        self.reset_title_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_title_button.clicked.connect(self._reset_title)
        editor_head.addWidget(editor_title)
        editor_head.addWidget(self.caption_count, 1)
        editor_head.addWidget(self.reset_title_button)
        editor_side_layout.addLayout(editor_head)

        self.caption_edit = QPlainTextEdit()
        self.caption_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.caption_edit.setTabChangesFocus(True)
        self.caption_edit.setMinimumHeight(96)
        self.caption_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.caption_edit.setPlaceholderText("选择左侧媒体组后在此修改标题；手动修改只影响本次写回。")
        self.caption_edit.setAccessibleName("选中组的新标题")
        self.caption_edit.textChanged.connect(self._caption_edited)
        editor_side_layout.addWidget(self.caption_edit, 1)
        # Caption editing now happens on double-click in a modal preview dialog.
        editor_side.hide()

        self.preview_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.preview_splitter.addWidget(self.titles_tree)
        self.preview_splitter.addWidget(editor_side)
        self.preview_splitter.setStretchFactor(0, 1)
        self.preview_splitter.setStretchFactor(1, 0)
        self.preview_splitter.setSizes([880, 0])
        self.preview_splitter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.empty_state = EmptyState("edit", "尚未读取媒体消息", _EMPTY_HINT, compact=True)
        self.entries_stack = QStackedWidget()
        self.entries_stack.addWidget(self.empty_state)
        self.entries_stack.addWidget(self.preview_splitter)
        self.entries_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.entries_stack.setMinimumHeight(100)
        panel.body.addWidget(self.entries_stack, 1)
        return panel

    def _build_apply_panel(self) -> Panel:
        panel = Panel("", padding=(SPACE["xs"], SPACE["sm"], SPACE["xs"], SPACE["sm"]))
        panel.body.setSpacing(SPACE["xs"])
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE["xs"])
        self.apply_button = QPushButton("预览并修改标题")
        self.apply_button.setObjectName("primaryButton")
        self.apply_button.setIcon(get_svg_icon("telegram", 13, 13))
        self.apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._request_apply)
        note = (
            "每组标题写入该 Album 的首条媒体消息（单条媒体即该消息本身）；"
            "无编辑权限、超过编辑时限或标题未变化的组会自动跳过。"
        )
        self.apply_button.setToolTip(note)
        self.apply_status = ElidedLabel("读取并生成标题后，在这里预览、修改并确认写回 Telegram。")
        self.apply_status.setObjectName("mutedLabel")
        self.apply_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.apply_status.setFixedHeight(32)
        self.apply_status.setToolTip(note)
        row.addStretch(1)
        row.addWidget(self.apply_button)
        panel.body.addLayout(row)
        panel.body.addWidget(self.apply_status)
        return panel

    # -- helpers -------------------------------------------------------
    def current_limit(self) -> int:
        return int(self.limit_spin.value())

    def scan_scope(self) -> ScanScope:
        return self.scan_bar.scope()

    def _scan_scope_changed(self, *_args):
        if not self._applying_preferences:
            self._save_options()
        self._update_steps()

    def title_options(self) -> TitleOptions:
        return TitleOptions(
            include_title=self.group_title_check.isChecked(),
            include_filenames=self.filenames_check.isChecked(),
            numbered=self.numbered_check.isChecked(),
            numbering_enabled=self.numbering_enabled_check.isChecked(),
            keep_original_caption=self.keep_original_check.isChecked(),
            prefix=self.prefix_edit.text(),
            start=int(self.start_spin.value()),
        ).normalized()

    def _middle_caption(self, group: TitleGroup) -> str:
        """Return the preserved original caption when it appears in the new caption."""
        if not self.title_options().keep_original_caption:
            return ""
        original = clean_original_caption(group.original_caption)
        return original if original and original in str(group.caption or "") else ""

    def apply_preferences(self, data: Any = None):
        """Load saved title rules, numbering and read limit into the page."""

        stored = data if isinstance(data, dict) else (
            self.preferences.get_page_options("title")
            if self.preferences is not None and hasattr(self.preferences, "get_page_options")
            else {}
        )
        self._applying_preferences = True
        try:
            self._apply_options(stored)
        finally:
            self._applying_preferences = False
        self._refresh_options_summary()
        self._update_steps()

    def load_caption_styles(self):
        """Load shared Telegram caption styles from config.toml."""
        self.group_style_row.set_styles(get_cfg("CAPTION_GROUP_TITLE_STYLES", ()))
        self.filename_style_row.set_styles(get_cfg("CAPTION_FILENAME_STYLES", ()))

    def _caption_styles_changed(self):
        if self._busy or self._updating_options or self._applying_preferences:
            return
        write_config_values({
            ("caption", "group_title_styles"): list(self.group_style_row.styles()),
            ("caption", "filename_styles"): list(self.filename_style_row.styles()),
        })
        self._refresh_options_summary()
        if self.extraction is not None:
            self._refresh_display()
            self._update_editor()

    def _sync_options_enabled(self):
        """Grey out dependent controls when their parent switch is off."""
        show_heading = self.group_title_check.isChecked()
        self.numbering_enabled_check.setEnabled(show_heading)
        self.prefix_edit.setEnabled(show_heading)
        self.start_spin.setEnabled(show_heading and self.numbering_enabled_check.isChecked())
        self.group_style_row.setEnabled(show_heading)
        show_files = self.filenames_check.isChecked()
        self.numbered_check.setEnabled(show_files)
        self.filename_style_row.setEnabled(show_files)

    def _refresh_options_preview(self):
        options = self.title_options()
        original = clean_original_caption(_TITLE_PREVIEW_ORIGINAL) if options.keep_original_caption else ""
        caption = format_title_caption(
            options.start,
            _TITLE_PREVIEW_ITEMS,
            include_title=options.include_title,
            include_filenames=options.include_filenames,
            numbered=options.numbered,
            numbering_enabled=options.numbering_enabled,
            keep_original_caption=options.keep_original_caption,
            original_caption=original,
            prefix=options.prefix,
        )
        middle = original if original and original in caption else ""
        sample = caption_html(
            caption,
            self.group_style_row.styles(),
            self.filename_style_row.styles(),
            split_mode="first_line",
            line_separator=" ／ ",
            middle_text=middle,
        )
        self.options_preview_label.setTextFormat(Qt.TextFormat.RichText)
        self.options_preview_label.setText(f"实时预览：{sample}" if sample else "实时预览：（空标题）")

    def _refresh_options_summary(self):
        self._sync_options_enabled()
        self._refresh_options_preview()
        options = self.title_options()
        parts = [f"{options.prefix} {options.start} 起" if options.numbering_enabled else "标题编号已关闭"]
        if options.include_title:
            parts.append("显示组标题")
        if options.keep_original_caption:
            parts.append("保留原标题")
        if options.include_filenames:
            parts.append("包含文件名")
        if options.numbered:
            parts.append("文件名显示序号")
        text = "标题规则：" + " · ".join(parts)
        self.options_summary.setText(text)
        self.options_summary.setToolTip(text + "（点击“标题选项…”打开设置）")
        self.options_button.setToolTip(text + "\n点击打开「设置 → 目录与标题」中的视频标题默认选项")

    def _limit_changed(self, _value: int):
        self._update_steps()
        if not self._applying_preferences:
            self._save_options()

    def _save_options(self):
        preferences = self.preferences
        if preferences is None or not hasattr(preferences, "save_page_options"):
            return
        payload = self.title_options().to_dict()
        try:
            preferences.save_page_options("title", payload)
            preferences.save_page_scan_scope("title", self.scan_scope().to_dict())
        except Exception:
            pass

    def _apply_options(self, data: Any):
        """Load saved title rules and scan scope into the controls."""
        values = data if isinstance(data, dict) else {}
        options = TitleOptions.from_dict(values)
        self._updating_options = True
        try:
            self.group_title_check.setChecked(options.include_title)
            self.keep_original_check.setChecked(options.keep_original_caption)
            self.filenames_check.setChecked(options.include_filenames)
            self.numbered_check.setChecked(options.numbered)
            self.numbering_enabled_check.setChecked(options.numbering_enabled)
            self.prefix_edit.setText(options.prefix)
            self.start_spin.setValue(options.start)
            saved_scope = values.get("scan_scope")
            if not isinstance(saved_scope, dict) and self.preferences is not None and hasattr(
                self.preferences, "get_page_scan_scope"
            ):
                saved_scope = self.preferences.get_page_scan_scope("title")
            parsed = (
                ScanScope.from_dict(saved_scope)
                if isinstance(saved_scope, dict) and saved_scope else None
            )
            if parsed is None:
                # Migrate the legacy "limit" preference once when no scan scope exists yet.
                try:
                    legacy_limit = int(values.get("limit", DEFAULT_TITLE_HISTORY_LIMIT))
                except (TypeError, ValueError):
                    legacy_limit = DEFAULT_TITLE_HISTORY_LIMIT
                effective = ScanScope(
                    mode=COUNT_MODE, unit=MESSAGE_UNIT,
                    count=max(20, min(MAX_TITLE_HISTORY_LIMIT, legacy_limit)),
                )
            else:
                effective = parsed
            self.scan_bar.apply_scope(effective)
        finally:
            self._updating_options = False

    def reset_title_options(self):
        """Restore the default title rules, prefix and start number (scan scope stays untouched)."""
        if self._busy:
            return
        self._updating_options = True
        try:
            self.group_title_check.setChecked(True)
            self.keep_original_check.setChecked(False)
            self.filenames_check.setChecked(True)
            self.numbered_check.setChecked(True)
            self.numbering_enabled_check.setChecked(True)
            self.prefix_edit.setText("Album")
            self.start_spin.setValue(1)
        finally:
            self._updating_options = False
        self._save_options()
        self._refresh_options_summary()
        if self.extraction is not None:
            self._refresh_display()
            self._update_editor()

    def source_selected(self) -> dict | None:
        data = self.source_combo.currentData()
        return dict(data) if isinstance(data, dict) and data.get("chat_id") else None

    def source_names(self) -> dict[str, str]:
        target = self.source_selected()
        return dict(self._source_names.get(_target_key(target), {})) if target else {}

    @staticmethod
    def _format_choice(target: dict, names: dict[str, str] | None = None, records: int | None = None) -> str:
        names = names or {}
        kind = (
            "频道" if target.get("target_mode") == "channel"
            else ("群组话题" if target.get("forum_topic_id") else "群组")
        )
        title = str(names.get("chat_title") or "").strip() or f"Chat ID {target.get('chat_id', 0)}"
        if target.get("target_mode") == "forum_topic":
            topic = str(names.get("topic_name") or "").strip()
            if not topic and target.get("forum_topic_id"):
                topic = f"话题 {target['forum_topic_id']}"
            if topic:
                title = f"{title} / {topic}"
        label = f"{title} · {kind}"
        if records is not None:
            label += f" · {records} 条记录"
        return label

    def _source_label(self) -> str:
        target = self.source_selected()
        if target is None:
            return ""
        names = self.source_names()
        text = str(names.get("chat_title") or "").strip() or f"Chat ID {target.get('chat_id', 0)}"
        topic = str(names.get("topic_name") or "").strip()
        if target.get("target_mode") == "forum_topic" and topic:
            text = f"{text} / {topic}"
        return text

    def _auto_caption(self, group: TitleGroup, number: int | None = None) -> str:
        options = self.title_options()
        return format_title_caption(
            group.number if number is None else number, group.items,
            include_title=options.include_title,
            include_filenames=options.include_filenames, numbered=options.numbered,
            numbering_enabled=options.numbering_enabled,
            keep_original_caption=options.keep_original_caption,
            original_caption=group.original_caption,
            prefix=options.prefix, limit=self.caption_limit,
        )

    def _group_label(self, group: TitleGroup) -> str:
        options = self.title_options()
        return title_base_label(options, group.number) or f"{options.prefix} {group.number}"

    def _display_group(self, group: TitleGroup, index: int = 0) -> TitleGroup:
        options = self.title_options()
        number = options.start + index
        auto = self._auto_caption(group, number)
        override = self._overrides.get(group.key)
        return replace(
            group, number=number,
            base_title=title_base_label(options, number),
            caption=override if override is not None else auto,
        )

    def display_groups(self) -> list[TitleGroup]:
        return list(self._display)

    def _top_items(self) -> list[QTreeWidgetItem]:
        return [
            self.titles_tree.topLevelItem(row)
            for row in range(self.titles_tree.topLevelItemCount())
        ]

    def _row_for_key(self, key: str) -> QTreeWidgetItem | None:
        for item in self._top_items():
            if item.data(0, _GROUP_ROLE) == key:
                return item
        return None

    def _current_key(self) -> str:
        item = self.titles_tree.currentItem()
        if item is None:
            return ""
        if item.parent() is not None:
            item = item.parent()
        return str(item.data(0, _GROUP_ROLE) or "")

    def _preview_group(self, item: QTreeWidgetItem, _column: int = 0):
        """Double-click a media group to preview and edit its caption in a modal dialog."""
        if self._busy or item is None:
            return
        if item.parent() is not None:
            item = item.parent()
        key = str(item.data(0, _GROUP_ROLE) or "")
        group = next((g for g in self._display if g.key == key), None)
        if group is None:
            return
        auto = self._auto_caption(group)
        dialog = TitlePreviewDialog(
            self,
            number=group.number,
            leader_id=group.leader_id,
            current=group.caption,
            auto=auto,
            original=group.original_caption,
            caption_limit=self.caption_limit,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.titles_tree.setCurrentItem(item)
        self._loading_caption = True
        try:
            self.caption_edit.setPlainText(dialog.caption)
        finally:
            self._loading_caption = False
        self._caption_edited()

    def checked_groups(self) -> list[TitleGroup]:
        checked = {
            str(item.data(0, _GROUP_ROLE) or "")
            for item in self._top_items()
            if item.checkState(0) == Qt.CheckState.Checked
        }
        return [group for group in self._display if group.key in checked]

    def selected_groups(self) -> list[TitleGroup]:
        """Checked groups whose title actually differs from the sent message."""
        return [group for group in self.checked_groups() if group.changed]

    def groups_for_results(self, records) -> list[TitleGroup]:
        """Return current groups matching failed/skipped result records."""
        items = [row for row in (records or ()) if isinstance(row, Mapping)]
        keys = {str(row.get("key") or "") for row in items if row.get("key")}
        by_key = {group.key: group for group in self._display}
        groups = [by_key[key] for key in keys if key in by_key]
        if groups:
            return groups
        ids = {int(row.get("message_id") or 0) for row in items if row.get("message_id")}
        return [group for group in self._display if group.leader_id in ids]

    # -- state updates -------------------------------------------------
    def set_source_choices(self, choices: list[dict[str, Any]]):
        preferred_keys = []
        current_key = _target_key(self.source_selected())
        if current_key:
            preferred_keys.append(current_key)
        if self.preferences is not None:
            if hasattr(self.preferences, "get_shared_message_source"):
                shared_key = _target_key(self.preferences.get_shared_message_source())
                if shared_key:
                    preferred_keys.append(shared_key)
            saved = (self.preferences.get_page_options("title") or {}).get("source")
            if isinstance(saved, str) and saved.strip():
                try:
                    from json import loads

                    saved_key = _target_key(loads(saved))
                    if saved_key:
                        preferred_keys.append(saved_key)
                except (ValueError, TypeError):
                    pass
        combo = self.source_combo
        combo.blockSignals(True)
        combo.clear()
        self._source_names.clear()
        selected_row = -1
        best_priority = len(preferred_keys)
        for choice in choices or ():
            target = choice.get("target")
            if not isinstance(target, dict) or not target.get("chat_id"):
                continue
            key = _target_key(target)
            if not key:
                continue
            names = dict(choice.get("names") or {})
            self._source_names[key] = names
            label = str(choice.get("label") or self._format_choice(target, names, choice.get("records")))
            combo.addItem(label, dict(target))
            if key in preferred_keys:
                priority = preferred_keys.index(key)
                if priority < best_priority:
                    best_priority = priority
                    selected_row = combo.count() - 1
        if selected_row >= 0:
            combo.setCurrentIndex(selected_row)
        elif combo.count():
            combo.setCurrentIndex(0)
        combo.blockSignals(False)
        self._source_changed()

    def set_source_target(self, target: dict | None, names: dict[str, str] | None = None):
        if not isinstance(target, dict):
            return
        canonical = canonical_target(dict(target))
        key = _target_key(canonical)
        if not key:
            return
        combo = self.source_combo
        row = -1
        for index in range(combo.count()):
            if _target_key(combo.itemData(index)) == key:
                row = index
                break
        if row < 0:
            self._source_names[key] = dict(names or {})
            label = self._format_choice(canonical, names or {})
            combo.blockSignals(True)
            combo.addItem(label, canonical)
            combo.blockSignals(False)
            row = combo.count() - 1
        elif names:
            self._source_names[key] = dict(names)
        combo.blockSignals(True)
        combo.setCurrentIndex(row)
        combo.blockSignals(False)
        self._source_changed()

    def _source_changed(self, *_args):
        self._refresh_target_ids()
        self._save_source()
        self._invalidate("已更换来源，请重新读取媒体并生成标题。")

    def _save_source(self):
        preferences = self.preferences
        if preferences is None or not hasattr(preferences, "save_page_options"):
            return
        stored = preferences.get_page_options("title")
        payload = dict(stored) if isinstance(stored, dict) else {}
        target = self.source_selected()
        canonical = None
        if target:
            try:
                canonical = canonical_target(dict(target))
            except ValueError:
                canonical = None
        if canonical:
            payload["source"] = dumps(canonical, sort_keys=True, separators=(",", ":"))
        else:
            payload.pop("source", None)
        try:
            preferences.save_page_options("title", payload)
            if hasattr(preferences, "save_shared_message_source"):
                preferences.save_shared_message_source(canonical)
        except Exception:
            pass

    def _refresh_target_ids(self):
        target = self.source_selected()
        if not target:
            self.target_ids_label.setText("")
            return
        parts = [f"Chat ID {target.get('chat_id', 0)}"]
        if target.get("topic_id"):
            parts.append(f"Topic ID {target['topic_id']}")
        self.target_ids_label.setText("   ".join(parts))

    def _options_changed(self, *_args):
        if self._busy or self._updating_options or self._applying_preferences:
            return
        self._save_options()
        self._refresh_options_summary()
        if self.extraction is None:
            return
        # Manual overrides stay; automatic titles follow the new options.
        self._refresh_display()
        self._update_editor()

    def _invalidate(self, message: str | None = None):
        if self._busy:
            return
        self.extraction = None
        self._display = []
        self._overrides.clear()
        self.last_result = None
        self._updating_tree = True
        self.titles_tree.clear()
        self._updating_tree = False
        self.entries_stack.setCurrentWidget(self.empty_state)
        self.empty_state.set_text("尚未读取媒体消息", _EMPTY_HINT)
        self._loading_caption = True
        self.caption_edit.clear()
        self._loading_caption = False
        self._caption_over_limit = False
        self.apply_status.setText("读取并生成标题后，在这里预览、修改并确认写回 Telegram。")
        self.apply_status.setToolTip("")
        if message is not None:
            self.step1_status.setText(message)
            self.step1_status.setToolTip(message)
        self._update_editor()
        self._update_chips()
        self._update_steps()

    def apply_extraction(self, extraction: TitleExtraction):
        self.extraction = extraction
        self._overrides.clear()
        self.last_result = None
        self._refresh_display(rebuild=True)
        has_groups = extraction.count > 0
        self.entries_stack.setCurrentWidget(self.preview_splitter if has_groups else self.empty_state)
        if not has_groups:
            hint = "；".join(extraction.warnings) or _EMPTY_HINT
            self.empty_state.set_text("没有可编辑标题的媒体消息", hint)
        warnings = "；".join(extraction.warnings)
        summary = f"已读取 {extraction.scanned} 条媒体消息，生成 {extraction.count} 个媒体组标题"
        if warnings:
            summary += f"；{warnings}"
        elif has_groups:
            summary += "。请核对顺序与文件名，勾选要写回的组。"
        self.step1_status.setText(summary)
        self.step1_status.setToolTip(summary)
        if has_groups:
            self.apply_status.setText("核对并勾选要更新的媒体组，然后点击“预览并修改标题”。")
        else:
            self.apply_status.setText("没有可写回的媒体组。")
        self.apply_status.setToolTip("")
        self._update_editor()
        self._update_chips()
        self._update_steps()

    def _refresh_display(self, *, rebuild: bool = False):
        groups = list(self.extraction.groups) if self.extraction is not None else []
        self._display = [self._display_group(group, index) for index, group in enumerate(groups)]
        if rebuild:
            self._populate_tree()
        else:
            self._refresh_tree_rows()
        self._update_chips()
        self._update_steps()
        self._update_apply_state()

    def _populate_tree(self):
        self._updating_tree = True
        self.titles_tree.clear()
        try:
            for group in self._display:
                changed = group.changed
                label = self._group_label(group)
                item = QTreeWidgetItem([
                    label, f"{group.count} 个媒体",
                    _first_line(group.original_caption) or "（无标题）",
                    _first_line(group.caption) or "（空标题）",
                ])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if changed else Qt.CheckState.Unchecked)
                item.setData(0, _GROUP_ROLE, group.key)
                kind_text = {"image": "图片相册", "video": "视频相册"}.get(group.kind, "混合相册")
                item.setToolTip(0, f"{label} · {kind_text} · 首条消息 {group.leader_id}")
                item.setToolTip(1, f"共 {group.count} 个媒体文件")
                item.setData(3, _ORIGINAL_ROLE, self._middle_caption(group))
                item.setToolTip(2, group.original_caption or "当前没有标题")
                item.setToolTip(3, group.caption or "新标题为空（写回后清空标题）")
                for index, media in enumerate(group.items, 1):
                    placeholder = "" if media.has_file_name else " · 占位"
                    child = QTreeWidgetItem([
                        f"{index}. {media.display_name}", f"{media.type_label}{placeholder}", "", "",
                    ])
                    child.setToolTip(
                        0,
                        media.file_name or f"无原始文件名，使用占位“{media.display_name}”并占据序号",
                    )
                    child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    item.addChild(child)
                self.titles_tree.addTopLevelItem(item)
        finally:
            self._updating_tree = False
        changed_items = [item for item in self._top_items() if item.checkState(0) == Qt.CheckState.Checked]
        if changed_items:
            self.titles_tree.setCurrentItem(changed_items[0])
            changed_items[0].setExpanded(True)
        elif self._top_items():
            self.titles_tree.setCurrentItem(self._top_items()[0])

    def _refresh_tree_rows(self):
        self._updating_tree = True
        try:
            for group in self._display:
                item = self._row_for_key(group.key)
                if item is None:
                    continue
                label = self._group_label(group)
                item.setText(0, label)
                item.setToolTip(0, f"{label} · 首条消息 {group.leader_id}")
                item.setText(2, _first_line(group.original_caption) or "（无标题）")
                item.setText(3, _first_line(group.caption) or "（空标题）")
                item.setData(3, _ORIGINAL_ROLE, self._middle_caption(group))
                item.setToolTip(2, group.original_caption or "当前没有标题")
                item.setToolTip(3, group.caption or "新标题为空（写回后清空标题）")
        finally:
            self._updating_tree = False

    def _update_chips(self):
        groups = self._display
        selected = len(self.selected_groups()) if groups else 0
        total_items = self.extraction.item_count if self.extraction is not None else 0
        self.chip_groups.set_value(str(len(groups)) if groups else "—")
        self.chip_items.set_value(str(total_items) if groups else "—")
        self.chip_changes.set_value(str(selected) if groups else "—", tone="accent" if selected else None)

    def _update_apply_state(self):
        selected = len(self.selected_groups()) if self._display else 0
        can = bool(not self._busy and selected > 0 and not self._caption_over_limit)
        self.apply_button.setEnabled(can)
        if self._display and not self._busy and self._caption_over_limit:
            self.apply_status.setText(
                f"选中的标题超过 {self.caption_limit} 字符上限，请缩短后再写回。"
            )

    def _update_editor(self):
        key = self._current_key()
        group = next((g for g in self._display if g.key == key), None)
        self._loading_caption = True
        try:
            if group is None:
                self.caption_edit.clear()
                self.caption_edit.setEnabled(False)
                self.reset_title_button.setEnabled(False)
                self._caption_over_limit = False
                self.caption_count.setText("")
                self.caption_count.setProperty("over_limit", "false")
            else:
                self.caption_edit.setEnabled(not self._busy)
                self.reset_title_button.setEnabled(not self._busy and key in self._overrides)
                self.caption_edit.setPlainText(group.caption)
                self._update_caption_count(group.caption)
        finally:
            self._loading_caption = False
        self._repolish_caption_count()

    def _update_caption_count(self, text: str):
        length = len(text)
        self._caption_over_limit = length > self.caption_limit
        suffix = ""
        key = self._current_key()
        if key and key in self._overrides:
            suffix = " · 已手动修改"
        if self._caption_over_limit:
            suffix = f" · 超出上限 {length - self.caption_limit} 字符"
        self.caption_count.setText(f"{length}/{self.caption_limit} 字符{suffix}")
        self.caption_count.setProperty("over_limit", "true" if self._caption_over_limit else "false")

    def _repolish_caption_count(self):
        self.caption_count.style().unpolish(self.caption_count)
        self.caption_count.style().polish(self.caption_count)

    def _caption_edited(self):
        if self._loading_caption or self._busy:
            return
        key = self._current_key()
        group = next((g for g in self._display if g.key == key), None)
        if group is None:
            return
        text = self.caption_edit.toPlainText()
        self._update_caption_count(text)
        self._repolish_caption_count()
        if self._caption_over_limit:
            # Keep the previous valid caption; only the counter turns red.
            self._limit_notice = True
            self._update_apply_state()
            self._update_steps()
            return
        if self._limit_notice and not self._busy:
            self._limit_notice = False
            self.apply_status.setText("核对并勾选要更新的媒体组，然后点击“预览并修改标题”。")
        auto = self._auto_caption(group)
        if text == auto:
            self._overrides.pop(key, None)
        else:
            self._overrides[key] = text
        self._update_caption_count(text)
        self._repolish_caption_count()
        updated = replace(group, caption=text)
        self._display = [updated if g.key == key else g for g in self._display]
        row = self._row_for_key(key)
        if row is not None:
            self._updating_tree = True
            try:
                row.setText(3, _first_line(text) or "（空标题）")
                row.setToolTip(3, text or "新标题为空（写回后清空标题）")
                row.setCheckState(
                    0, Qt.CheckState.Checked if updated.changed else Qt.CheckState.Unchecked,
                )
            finally:
                self._updating_tree = False
        self.reset_title_button.setEnabled(key in self._overrides)
        self._update_chips()
        self._update_steps()
        self._update_apply_state()

    def _reset_title(self):
        if self._busy:
            return
        key = self._current_key()
        group = next((g for g in self._display if g.key == key), None)
        if group is None:
            return
        self._overrides.pop(key, None)
        auto = self._auto_caption(group)
        self._loading_caption = True
        try:
            self.caption_edit.setPlainText(auto)
        finally:
            self._loading_caption = False
        self._update_caption_count(auto)
        self._repolish_caption_count()
        updated = replace(group, caption=auto)
        self._display = [updated if g.key == key else g for g in self._display]
        row = self._row_for_key(key)
        if row is not None:
            self._updating_tree = True
            try:
                row.setText(3, _first_line(auto) or "（空标题）")
                row.setToolTip(3, auto or "新标题为空（写回后清空标题）")
                row.setCheckState(0, Qt.CheckState.Checked if updated.changed else Qt.CheckState.Unchecked)
            finally:
                self._updating_tree = False
        self.reset_title_button.setEnabled(False)
        self._update_chips()
        self._update_steps()
        self._update_apply_state()

    def _item_changed(self, *_args):
        if self._updating_tree:
            return
        self._update_chips()
        self._update_steps()
        self._update_apply_state()

    def _set_all_checked(self, checked: bool):
        if self._busy or not self._display:
            return
        self._updating_tree = True
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        try:
            for item in self._top_items():
                item.setCheckState(0, state)
        finally:
            self._updating_tree = False
        self._update_chips()
        self._update_steps()
        self._update_apply_state()

    def _update_steps(self):
        has_source = self.source_selected() is not None
        groups = self._display
        selected = len(self.selected_groups()) if groups else 0
        if self._busy and self._busy_mode == "extract":
            active = 1
            second = "正在读取媒体消息并生成标题…"
        elif groups:
            active = 2 if selected else 1
            second = f"{len(groups)} 组 · 已选 {selected} 组"
        else:
            active = 0
            second = "读取后核对 Album 编号与文件名"
        first = "已选择来源" if has_source else "未选择来源"
        if self._busy and self._busy_mode == "apply":
            active = 2
            third = "正在写回标题…"
        elif groups and selected:
            third = "点击“预览并修改标题”"
        elif groups:
            third = "勾选至少一个标题有变化的组"
        else:
            third = "核对后写回 Telegram"
        hints = [first, second, third]
        self.step_rail.set_current(active, hints)
        self.step_pill.set_current(active, hints)

    # -- busy / results ------------------------------------------------
    def set_busy(self, active: bool, mode: str = ""):
        self._busy = bool(active)
        self._busy_mode = mode if active else ""
        enabled = not self._busy
        for widget in (
            self.source_combo, self.pick_channel_button, self.pick_group_button,
            self.group_title_check, self.filenames_check, self.numbered_check,
            self.numbering_enabled_check,
            self.group_style_row, self.filename_style_row,
            self.prefix_edit, self.start_spin, self.rules_reset_button, self.options_button,
            self.limit_spin, self.extract_button, self.select_all_button,
            self.select_none_button, self.titles_tree, self.caption_edit,
            self.scan_bar.mode_combo, self.scan_bar.unit_combo,
            self.scan_bar.start_date, self.scan_bar.end_date,
        ):
            widget.setEnabled(enabled)
        self.reset_title_button.setEnabled(enabled and self._current_key() in self._overrides)
        self.stop_button.setVisible(self._busy)
        self.stop_button.setEnabled(self._busy)
        if active:
            if mode == "extract":
                self.step1_status.setText("正在读取媒体消息并生成标题…")
                self.step1_status.setToolTip(self.step1_status.text())
            else:
                self.apply_status.setText("正在写回 Telegram 标题…")
                self.apply_status.setToolTip(self.apply_status.text())
        self._update_apply_state()
        self.busy_changed.emit(self._busy)
        if not active and self._display:
            self.apply_status.setText("已停止或完成当前操作；可继续核对标题或再次写回。")
        self._update_steps()

    def set_worker_progress(self, text: str):
        text = str(text or "")
        if not text:
            return
        if self._busy_mode == "apply":
            self.apply_status.setText(text)
            self.apply_status.setToolTip(text)
        else:
            self.step1_status.setText(text)
            self.step1_status.setToolTip(text)

    def mark_edited(self, records: list[dict[str, Any]]):
        """Update original captions after a successful write-back."""
        edited = {
            str(record.get("key") or ""): str(record.get("caption") or "")
            for record in records or () if isinstance(record, dict)
        }
        if not edited or self.extraction is None:
            return
        groups = tuple(
            replace(group, original_caption=edited[group.key]) if group.key in edited else group
            for group in self.extraction.groups
        )
        self.extraction = replace(self.extraction, groups=groups)
        self._refresh_display(rebuild=False)
        self._populate_tree_preserve()
        self._update_editor()
        self._update_chips()
        self._update_apply_state()

    def _populate_tree_preserve(self):
        current_key = self._current_key()
        expanded = {str(item.data(0, _GROUP_ROLE)) for item in self._top_items() if item.isExpanded()}
        self._populate_tree()
        self._updating_tree = True
        try:
            for item in self._top_items():
                key = str(item.data(0, _GROUP_ROLE) or "")
                if key in expanded or key == current_key:
                    item.setExpanded(True)
            if current_key:
                row = self._row_for_key(current_key)
                if row is not None:
                    self.titles_tree.setCurrentItem(row)
        finally:
            self._updating_tree = False

    def apply_result(self, result: dict[str, Any]):
        self.last_result = dict(result) if isinstance(result, dict) else None
        if not isinstance(result, dict):
            return
        summary = summarize_edit_result(result)
        self.apply_status.setText(summary + "。")
        prefix = self.title_options().prefix
        lines: list[str] = []
        for record in result.get("edited") or ():
            lines.append(
                f"{prefix} {record.get('number')} · 已更新 · 消息 {record.get('message_id')}"
            )
        for record in result.get("skipped") or ():
            reason = SKIP_REASON_LABELS.get(str(record.get("reason") or ""), str(record.get("reason") or "已跳过"))
            detail = f"（{record.get('detail')}）" if record.get("detail") else ""
            lines.append(f"{prefix} {record.get('number')} · 跳过：{reason}{detail}")
        for record in result.get("failed") or ():
            lines.append(
                f"{prefix} {record.get('number')} · 失败：{record.get('detail') or '未知错误'}"
            )
        self.apply_status.setToolTip("\n".join(lines))
        edited = [record for record in (result.get("edited") or ()) if isinstance(record, dict)]
        if edited:
            self.mark_edited(edited)

    def set_extract_notice(self, text: str):
        self.step1_status.setText(str(text or ""))
        self.step1_status.setToolTip(str(text or ""))

    def set_apply_notice(self, text: str):
        self.apply_status.setText(str(text or ""))
        self.apply_status.setToolTip(str(text or ""))

    # -- requests ------------------------------------------------------
    def _request_extract(self):
        if self._busy:
            return
        if self.source_selected() is None:
            self.step1_status.setText("请先选择来源频道或超级群。")
            self.step1_status.setToolTip(self.step1_status.text())
            return
        self.extract_requested.emit()

    def _request_apply(self):
        if self._busy:
            return
        if self._caption_over_limit:
            self.apply_status.setText(f"选中的标题超过 {self.caption_limit} 字符上限，请缩短后再写回。")
            return
        if not self._display:
            self.apply_status.setText("请先读取媒体并生成标题。")
            return
        if not self.selected_groups():
            self.apply_status.setText("请先勾选至少一个标题有变化的媒体组。")
            self.apply_status.setToolTip(self.apply_status.text())
            return
        self.apply_requested.emit()

    def refresh_theme(self):
        self.pick_channel_button.setIcon(get_svg_icon("search", 12, 12))
        self.pick_group_button.setIcon(get_svg_icon("search", 12, 12))
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        self.apply_button.setIcon(get_svg_icon("telegram", 13, 13))
        self.stop_button.setIcon(get_svg_icon("stop", 12, 12))
        self.empty_state.refresh_theme()
        self.step_rail.update()
        self.step_pill.update()
        for tile in (self.chip_groups, self.chip_items, self.chip_changes):
            tile.value.style().unpolish(tile.value)
            tile.value.style().polish(tile.value)
        self._repolish_caption_count()


__all__ = ["TitlePage"]
