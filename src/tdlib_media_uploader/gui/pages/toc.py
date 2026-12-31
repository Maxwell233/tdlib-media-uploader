# -*- coding: utf-8 -*-
"""Directory-message page: extract group titles and links, preview and send a TOC."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QSizePolicy,
)

from ...core.identity import canonical_target
from ...telegram.scan_scope import COUNT_MODE, MESSAGE_UNIT, ScanScope
from ...telegram.toc import (
    DEFAULT_HISTORY_LIMIT,
    GROUPINGS,
    HISTORY_GROUPINGS,
    LAYOUT_MODES,
    MAX_HISTORY_LIMIT,
    SOURCE_MODES,
    TIME_MODES,
    TOC_TITLE_DEFAULT,
    TocDocument,
    TocExtraction,
    TocFormatOptions,
    TocGroup,
    compose_toc,
    parse_toc_message_ids,
    utf16_length,
)
from ..components.primitives import ElidedLabel, EmptyState, MetricTile, PageHeader, Panel
from ..components.scan_scope import ScanScopeBar
from ..components.steps import StepPill, StepRail
from ..dialogs.toc_preview_dialog import TocPreviewDialog
from ..icons import get_svg_icon
from ..theme import SPACE

_MODES = SOURCE_MODES
_GROUP_ROLE = int(Qt.ItemDataRole.UserRole)

_EMPTY_HINT = "选择来源与分组方式后点击“提取分组与链接”，目录条目会显示在这里。"
_INITIAL_HINT = "请选择来源频道或超级群，然后点击“提取分组与链接”。"


def _target_key(target: dict | None) -> str:
    if not isinstance(target, dict):
        return ""
    try:
        canonical = canonical_target(dict(target))
    except ValueError:
        return ""
    from json import dumps

    return dumps(canonical, sort_keys=True, separators=(",", ":"))


class TocPage(QWidget):
    """Build and send one hyperlinked directory message to Telegram."""

    extract_requested = Signal()
    send_requested = Signal()
    stop_requested = Signal()
    pick_source_requested = Signal(str)
    pick_dest_requested = Signal(str)
    open_settings_requested = Signal()
    fetch_existing_requested = Signal()
    busy_changed = Signal(bool)

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.preferences = preferences
        self._applying_preferences = False
        self.result: TocExtraction | None = None
        self.document: TocDocument | None = None
        self.dest_target: dict | None = None
        self.dest_names: dict[str, str] = {}
        self._source_names: dict[str, dict[str, str]] = {}
        self._busy = False
        self._busy_mode = ""
        self._recomposing = False
        self._updating_tree = False
        self._updating_format = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Kept for compatibility with the step-flow regression tests; the visible
        # step hint is the zero-row StepPill in the page header.
        self.step_rail = StepRail([
            ("选择来源", "选择频道/超级群与分组方式"),
            ("核对目录", "勾选要发布的条目并预览消息"),
            ("发送消息", "选择目标并发送带超链接的目录"),
        ])
        self.step_rail.hide()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll, 1)

        # Action card stays pinned below the workbench so the destination picker
        # and send button are always reachable without moving the page.
        footer_host = QWidget()
        footer_layout = QVBoxLayout(footer_host)
        footer_layout.setContentsMargins(SPACE["xl"], SPACE["xs"], SPACE["xl"], SPACE["sm"])
        footer_layout.setSpacing(0)
        footer_layout.addWidget(self._build_send_panel())
        outer.addWidget(footer_host)

        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACE["xl"], SPACE["sm"], SPACE["xl"], SPACE["xs"])
        layout.setSpacing(SPACE["md"])

        self.header = PageHeader(
            "整理与发布", "目录消息",
            "提取每组标题与消息链接，汇总成带超链接的目录消息。",
        )
        self.step_pill = StepPill([
            ("选择来源", ""), ("核对目录", ""), ("发送消息", ""),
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
            self.preferences.get_page_options("toc")
            if self.preferences is not None and hasattr(self.preferences, "get_page_options")
            else {}
        )
        self.apply_preferences(stored)
        self.step1_status.setText(_INITIAL_HINT)
        self.step1_status.setToolTip(_INITIAL_HINT)
        self._refresh_dest_label()
        self._recompose()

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
        self.source_combo.setMinimumWidth(240)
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

        # Formatting defaults now live in Settings -> Directory & Titles.  The
        # controls stay instantiated (hidden) so page logic and previews keep
        # working while the workbench stays uncluttered.
        self.options_box = QWidget()
        options_box_layout = QVBoxLayout(self.options_box)
        options_box_layout.setContentsMargins(0, 0, 0, 0)
        options_box_layout.setSpacing(SPACE["sm"])
        self.options_box.hide()

        options = QHBoxLayout()
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(SPACE["xs"])
        mode_label = QLabel("来源方式")
        mode_label.setObjectName("mutedLabel")
        mode_label.setFixedWidth(92)
        self.mode_combo = QComboBox()
        for key, text in _MODES:
            self.mode_combo.addItem(text, key)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        grouping_label = QLabel("分组方式")
        grouping_label.setObjectName("mutedLabel")
        self.grouping_combo = QComboBox()
        for key, text in GROUPINGS:
            self.grouping_combo.addItem(text, key)
        self.grouping_combo.currentIndexChanged.connect(self._grouping_changed)
        options.addWidget(mode_label)
        options.addWidget(self.mode_combo)
        options.addSpacing(SPACE["sm"])
        options.addWidget(grouping_label)
        options.addWidget(self.grouping_combo)
        options.addStretch(1)
        options_box_layout.addLayout(options)

        self.scan_bar = ScanScopeBar()
        self.scan_bar.setToolTip("全部扫描 / 按日期范围 / 最近 N 条消息或 N 组")
        self.limit_spin = self.scan_bar.count_spin
        self.limit_spin.setAccessibleName("目录提取条数")
        self.limit_spin.valueChanged.connect(self._limit_changed)
        self.scan_bar.changed.connect(self._scan_scope_changed)
        self.extract_button = QPushButton("提取分组与链接")
        self.extract_button.setObjectName("primaryButton")
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        self.extract_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.extract_button.clicked.connect(self._request_extract)
        self.step1_status = ElidedLabel(_INITIAL_HINT)
        self.step1_status.setObjectName("mutedLabel")
        self.step1_status.setToolTip(_INITIAL_HINT)
        self.options_summary = ElidedLabel()
        self.options_summary.setObjectName("mutedLabel")
        self.options_summary.setToolTip("目录格式、分组与排版选项；点击右侧按钮打开「设置 → 目录与标题」")
        self.options_button = QPushButton("目录选项…")
        self.options_button.setObjectName("compactButton")
        self.options_button.setIcon(get_svg_icon("sliders", 12, 12))
        self.options_button.setCheckable(True)
        self.options_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.options_button.setToolTip("展开/收起来源方式、分组、条目内容与排版选项")
        self.options_button.clicked.connect(self.open_settings_requested)
        scan_row = QHBoxLayout()
        scan_row.setContentsMargins(0, 0, 0, 0)
        scan_row.setSpacing(SPACE["xs"])
        scan_row.addWidget(self.scan_bar)
        scan_row.addWidget(self.extract_button)
        scan_row.addWidget(self.step1_status, 1)
        scan_row.addWidget(self.options_button)
        panel.body.addLayout(scan_row)

        # Entry formatting: choose which details follow each linked title.
        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(SPACE["xs"])
        format_label = QLabel("条目内容")
        format_label.setObjectName("mutedLabel")
        format_label.setFixedWidth(92)
        format_tip = (
            "自定义目录条目的附加信息（时间、数量、相册数、序号）；"
            "修改后预览与字符数立即更新，不需要重新提取。"
        )
        format_label.setToolTip(format_tip)
        time_label = QLabel("时间")
        time_label.setObjectName("mutedLabel")
        time_label.setToolTip(format_tip)
        self.time_combo = QComboBox()
        for key, text in TIME_MODES:
            self.time_combo.addItem(text, key)
        self.time_combo.setFixedWidth(132)
        self.time_combo.setAccessibleName("目录时间显示")
        self.time_combo.setToolTip("目录条目中显示的时间：日期 + 时间、仅日期，或不显示时间")
        self.time_combo.currentIndexChanged.connect(self._format_changed)
        self.count_check = QCheckBox("数量")
        self.count_check.setChecked(True)
        self.count_check.setToolTip("显示每组的文件数或消息数（例如 3 个文件 / 3 条消息）")
        self.count_check.toggled.connect(self._format_changed)
        self.albums_check = QCheckBox("相册数")
        self.albums_check.setChecked(True)
        self.albums_check.setToolTip("按来源目录或媒体类型分组时显示相册数量（例如 4 个相册）")
        self.albums_check.toggled.connect(self._format_changed)
        self.index_check = QCheckBox("序号")
        self.index_check.setChecked(True)
        self.index_check.setToolTip("在每条标题前显示 1.、2.、3.… 序号")
        self.index_check.toggled.connect(self._format_changed)
        self.format_reset_button = QPushButton("恢复默认")
        self.format_reset_button.setObjectName("compactButton")
        self.format_reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.format_reset_button.setToolTip("恢复默认条目内容与排版：连续排列、完整时间、数量、相册数与序号")
        self.format_reset_button.clicked.connect(self.reset_format_options)
        format_row.addWidget(format_label)
        format_row.addWidget(time_label)
        format_row.addWidget(self.time_combo)
        format_row.addSpacing(SPACE["sm"])
        format_row.addWidget(self.count_check)
        format_row.addWidget(self.albums_check)
        format_row.addWidget(self.index_check)
        format_row.addStretch(1)
        format_row.addWidget(self.format_reset_button)
        options_box_layout.addLayout(format_row)

        # Entry layout: one title per line wastes space; several entries can
        # share a line (compact flow) or be packed 2 / 3 per line.
        layout_row = QHBoxLayout()
        layout_row.setContentsMargins(0, 0, 0, 0)
        layout_row.setSpacing(SPACE["xs"])
        layout_label = QLabel("排版")
        layout_label.setObjectName("mutedLabel")
        layout_label.setFixedWidth(92)
        layout_tip = (
            "设置目录条目的排列方式：连续排列把多个标题放在同一行并用 ｜ 分隔，"
            "在消息气泡内自动换行更省空间；也可改为每行 1、2 或 3 条。"
        )
        layout_label.setToolTip(layout_tip)
        self.layout_combo = QComboBox()
        for key, text in LAYOUT_MODES:
            self.layout_combo.addItem(text, key)
        self.layout_combo.setFixedWidth(196)
        self.layout_combo.setAccessibleName("目录排版")
        self.layout_combo.setToolTip(layout_tip)
        self.layout_combo.currentIndexChanged.connect(self._format_changed)
        layout_row.addWidget(layout_label)
        layout_row.addWidget(self.layout_combo)
        layout_row.addStretch(1)
        options_box_layout.addLayout(layout_row)

        return panel

    def _build_preview_panel(self) -> Panel:
        panel = Panel("第 2 步 · 核对目录内容", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        panel.body.setSpacing(SPACE["xs"])

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(SPACE["xs"])
        self.chip_groups = MetricTile("分组", compact=True)
        self.chip_selected = MetricTile("已选条目", compact=True)
        self.chip_pages = MetricTile("预计消息", compact=True)
        for tile in (self.chip_groups, self.chip_selected, self.chip_pages):
            top.addWidget(tile)
        top.addSpacing(SPACE["xs"])
        title_label = QLabel("目录标题")
        title_label.setObjectName("mutedLabel")
        self.title_edit = QLineEdit(TOC_TITLE_DEFAULT)
        self.title_edit.setMaxLength(80)
        self.title_edit.setFixedWidth(180)
        self.title_edit.setPlaceholderText("目录消息首行标题，例如：📑 目录")
        self.title_edit.setToolTip("作为目录消息的标题行；可在发送前随时修改，预览会同步更新")
        self.title_edit.textChanged.connect(lambda _text: self._recompose())
        self.select_all_button = QPushButton("全选")
        self.select_all_button.setObjectName("compactButton")
        self.select_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button = QPushButton("全不选")
        self.select_none_button.setObjectName("compactButton")
        self.select_none_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.preview_button = QPushButton("预览目录消息")
        self.preview_button.setObjectName("compactButton")
        self.preview_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_button.setToolTip("双击目录条目或点击此处预览完整目录消息")
        self.preview_button.clicked.connect(self._preview_toc)
        top.addWidget(title_label)
        top.addWidget(self.title_edit)
        top.addSpacing(SPACE["xs"])
        hint = ElidedLabel("勾选目录条目并预览内容后，在下方选择发送目标。")
        hint.setObjectName("mutedLabel")
        top.addWidget(hint, 1)
        top.addWidget(self.select_all_button)
        top.addWidget(self.select_none_button)
        top.addWidget(self.preview_button)
        panel.body.addLayout(top)

        self.entries_tree = QTreeWidget()
        self.entries_tree.setHeaderLabels(["标题（勾选以发布）", "时间", "数量"])
        self.entries_tree.setRootIsDecorated(False)
        self.entries_tree.setUniformRowHeights(True)
        self.entries_tree.setAlternatingRowColors(True)
        self.entries_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.entries_tree.setMinimumHeight(120)
        self.entries_tree.setAccessibleName("目录条目")
        self.entries_tree.setToolTip("双击条目预览目录消息")
        header = self.entries_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.entries_tree.itemChanged.connect(self._item_changed)
        self.entries_tree.itemDoubleClicked.connect(lambda *_args: self._preview_toc())

        preview_side = QWidget()
        preview_side_layout = QVBoxLayout(preview_side)
        preview_side_layout.setContentsMargins(0, 0, 0, 0)
        preview_side_layout.setSpacing(SPACE["xs"])
        preview_head = QHBoxLayout()
        preview_head.setContentsMargins(0, 0, 0, 0)
        preview_head.setSpacing(SPACE["xs"])
        preview_title = QLabel("消息预览")
        preview_title.setObjectName("sectionTitle")
        self.preview_info = ElidedLabel("")
        self.preview_info.setObjectName("mutedLabel")
        preview_head.addWidget(preview_title)
        preview_head.addWidget(self.preview_info, 1)
        preview_side_layout.addLayout(preview_head)

        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.preview_edit.setTabChangesFocus(True)
        self.preview_edit.setMinimumHeight(96)
        self.preview_edit.setPlaceholderText("提取后在此预览带超链接的目录消息；实际发送时标题文字会变成可点击链接。")
        self.preview_edit.setAccessibleName("目录消息预览")
        preview_side_layout.addWidget(self.preview_edit, 1)
        # Full directory preview opens on double-click in a modal dialog.
        preview_side.hide()

        self.preview_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.preview_splitter.addWidget(self.entries_tree)
        self.preview_splitter.addWidget(preview_side)
        self.preview_splitter.setStretchFactor(0, 1)
        self.preview_splitter.setStretchFactor(1, 0)
        self.preview_splitter.setSizes([880, 0])
        self.preview_splitter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.empty_state = EmptyState("toc", "尚未提取目录", _EMPTY_HINT, compact=True)
        self.entries_stack = QStackedWidget()
        self.entries_stack.addWidget(self.empty_state)
        self.entries_stack.addWidget(self.preview_splitter)
        self.entries_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.entries_stack.setMinimumHeight(100)
        panel.body.addWidget(self.entries_stack, 1)
        return panel

    def _build_send_panel(self) -> Panel:
        panel = Panel("", padding=(SPACE["xs"], SPACE["sm"], SPACE["xs"], SPACE["sm"]))
        panel.body.setSpacing(SPACE["xs"])

        self.publish_mode_combo = QComboBox()
        self.publish_mode_combo.addItem("发送新目录", "new")
        self.publish_mode_combo.addItem("更新现有目录", "update")
        self.publish_mode_combo.setFixedWidth(148)
        self.publish_mode_combo.setToolTip(
            "发送新目录：在目标聊天新建目录消息；"
            "更新现有目录：原地编辑已有的目录消息，不产生新消息。"
        )
        self.publish_mode_combo.currentIndexChanged.connect(self._publish_mode_changed)

        dest = QHBoxLayout()
        dest.setContentsMargins(0, 0, 0, 0)
        dest.setSpacing(SPACE["xs"])
        self.same_dest_check = QCheckBox("发送到来源频道/群组")
        self.same_dest_check.setChecked(True)
        self.same_dest_check.toggled.connect(self._dest_mode_changed)
        self.dest_channel_button = QPushButton("选频道…")
        self.dest_channel_button.setObjectName("secondaryButton")
        self.dest_channel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dest_channel_button.clicked.connect(lambda: self.pick_dest_requested.emit("channel"))
        self.dest_group_button = QPushButton("选超级群/话题…")
        self.dest_group_button.setObjectName("secondaryButton")
        self.dest_group_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dest_group_button.clicked.connect(lambda: self.pick_dest_requested.emit("forum_topic"))
        self.dest_label = ElidedLabel("")
        self.dest_label.setObjectName("mutedLabel")
        self.send_button = QPushButton("发送目录消息")
        self.send_button.setObjectName("primaryButton")
        self.send_button.setIcon(get_svg_icon("telegram", 13, 13))
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._request_send)
        dest.addWidget(self.same_dest_check)
        dest.addWidget(self.dest_channel_button)
        dest.addWidget(self.dest_group_button)
        dest.addWidget(self.dest_label, 1)
        dest.addWidget(self.publish_mode_combo)
        dest.addWidget(self.send_button)
        panel.body.addLayout(dest)

        # Both modes share the same single footer line: switching “发送新目录 /
        # 更新现有目录” never inserts a row or shifts the layout.
        self._send_footer = QStackedWidget()
        self._send_footer.setObjectName("tocSendFooter")

        self.send_status = ElidedLabel("提取目录并选择发送目标后才能发送。")
        self.send_status.setObjectName("mutedLabel")
        self.send_status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._send_footer.addWidget(self.send_status)

        update_page = QWidget()
        update_row = QHBoxLayout(update_page)
        update_row.setContentsMargins(0, 0, 0, 0)
        update_row.setSpacing(SPACE["xs"])
        self.update_ids_edit = QLineEdit()
        self.update_ids_edit.setPlaceholderText("填写现有目录消息链接或消息 ID，多条用逗号分隔")
        self.update_ids_edit.setAccessibleName("现有目录消息 ID")
        self.update_ids_edit.setToolTip(
            "粘贴目录消息的 t.me 链接，或填写消息 ID（多条目录消息用逗号分隔，例如 123,124）。"
            "更新时不会新建消息，且会自动记住该目标上次更新的消息 ID。"
        )
        self.update_ids_edit.textChanged.connect(self._update_ids_changed)
        self.fetch_existing_button = QPushButton("获取已有目录")
        self.fetch_existing_button.setObjectName("compactButton")
        self.fetch_existing_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fetch_existing_button.setToolTip("从目标聊天自动读取已有的目录消息，供直接勾选更新")
        self.fetch_existing_button.clicked.connect(self.fetch_existing_requested)
        self.update_status_label = ElidedLabel("")
        self.update_status_label.setObjectName("mutedLabel")
        self.update_status_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.update_status_label.setFixedWidth(220)
        self.update_status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        update_row.addWidget(self.update_ids_edit, 1)
        update_row.addWidget(self.fetch_existing_button)
        update_row.addWidget(self.update_status_label)
        self._send_footer.addWidget(update_page)
        self._send_footer.setFixedHeight(32)
        self._update_row = update_row
        self.update_ids_edit.hide()
        self.fetch_existing_button.hide()
        self.update_status_label.hide()
        panel.body.addWidget(self._send_footer)
        return panel

    # -- helpers -------------------------------------------------------
    def current_mode(self) -> str:
        return str(self.mode_combo.currentData() or "local")

    def current_grouping(self) -> str:
        return str(self.grouping_combo.currentData() or "album")

    def source_selected(self) -> dict | None:
        data = self.source_combo.currentData()
        return dict(data) if isinstance(data, dict) and data.get("chat_id") else None

    def source_names(self) -> dict[str, str]:
        target = self.source_selected()
        return dict(self._source_names.get(_target_key(target), {})) if target else {}

    def history_limit(self) -> int:
        return int(self.limit_spin.value())

    def scan_scope(self) -> ScanScope:
        return self.scan_bar.scope()

    def _scan_scope_changed(self, *_args):
        if not self._applying_preferences:
            self._save_format_options()
        self._update_steps()

    def format_options(self) -> TocFormatOptions:
        return TocFormatOptions(
            include_index=self.index_check.isChecked(),
            include_count=self.count_check.isChecked(),
            include_albums=self.albums_check.isChecked(),
            time_mode=str(self.time_combo.currentData() or "datetime"),
            layout=str(self.layout_combo.currentData() or "flow"),
        ).normalized()

    def set_format_options(self, options: TocFormatOptions | None):
        options = options.normalized() if isinstance(options, TocFormatOptions) else TocFormatOptions()
        self._updating_format = True
        try:
            index = self.time_combo.findData(options.time_mode)
            self.time_combo.setCurrentIndex(max(0, index))
            layout_index = self.layout_combo.findData(options.layout)
            self.layout_combo.setCurrentIndex(max(0, layout_index))
            self.count_check.setChecked(options.include_count)
            self.albums_check.setChecked(options.include_albums)
            self.index_check.setChecked(options.include_index)
        finally:
            self._updating_format = False

    def apply_preferences(self, stored=None):
        """Load saved source, grouping, format and limit defaults into the page."""

        values = stored if isinstance(stored, dict) else (
            self.preferences.get_page_options("toc")
            if self.preferences is not None and hasattr(self.preferences, "get_page_options")
            else {}
        )
        self._applying_preferences = True
        try:
            mode_index = self.mode_combo.findData(str(values.get("mode") or "local"))
            self.mode_combo.setCurrentIndex(max(0, mode_index))
            grouping_index = self.grouping_combo.findData(str(values.get("grouping") or "album"))
            self.grouping_combo.setCurrentIndex(max(0, grouping_index))
            saved_scope = values.get("scan_scope")
            if not isinstance(saved_scope, dict) and self.preferences is not None and hasattr(
                self.preferences, "get_page_scan_scope"
            ):
                saved_scope = self.preferences.get_page_scan_scope("toc")
            parsed = (
                ScanScope.from_dict(saved_scope)
                if isinstance(saved_scope, dict) and saved_scope else None
            )
            if parsed is None:
                # Migrate the legacy "limit" preference once when no scan scope exists yet.
                try:
                    legacy_limit = int(values.get("limit", DEFAULT_HISTORY_LIMIT))
                except (TypeError, ValueError):
                    legacy_limit = DEFAULT_HISTORY_LIMIT
                effective = ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=legacy_limit)
            else:
                effective = parsed
            self.scan_bar.apply_scope(effective)
            self.set_format_options(TocFormatOptions.from_dict(values))
            self._mode_changed()
        finally:
            self._applying_preferences = False
        self._refresh_options_summary()
        self._recompose()
        self._update_steps()

    def _refresh_options_summary(self):
        mode = dict(_MODES).get(self.current_mode(), "本地上传记录")
        grouping = dict(GROUPINGS).get(self.current_grouping(), "按相册")
        options = self.format_options()
        time_text = dict(TIME_MODES).get(options.time_mode, "日期 + 时间")
        layout_text = dict(LAYOUT_MODES).get(options.layout, "连续排列")
        details = [time_text]
        if options.include_count:
            details.append("数量")
        if options.include_albums:
            details.append("相册数")
        if options.include_index:
            details.append("序号")
        text = f"来源：{mode} · 分组：{grouping} · 条目：{' / '.join(details)} · 排版：{layout_text}"
        self.options_summary.setText(text)
        self.options_summary.setToolTip(text + "（点击“目录选项…”打开设置）")
        self.options_button.setToolTip(text + "\n点击打开「设置 → 目录与标题」中的目录消息默认选项")

    def _limit_changed(self, _value: int):
        self._update_steps()
        if not self._applying_preferences:
            self._save_format_options()

    def reset_format_options(self):
        if self._busy:
            return
        self.set_format_options(TocFormatOptions())
        self._save_format_options()
        self._refresh_options_summary()
        self._recompose()

    def _save_format_options(self):
        preferences = self.preferences
        if preferences is None or not hasattr(preferences, "save_page_options"):
            return
        stored = preferences.get_page_options("toc")
        payload = dict(stored) if isinstance(stored, dict) else {}
        payload.update({
            "mode": self.current_mode(),
            "grouping": self.current_grouping(),
            **self.format_options().to_dict(),
        })
        try:
            preferences.save_page_options("toc", payload)
            preferences.save_page_scan_scope("toc", self.scan_scope().to_dict())
        except Exception:
            pass

    def _format_changed(self, *_args):
        if self._updating_format or self._applying_preferences:
            return
        self._save_format_options()
        self._refresh_options_summary()
        self._recompose()

    @staticmethod
    def _format_choice(target: dict, names: dict[str, str] | None = None, records: int | None = None) -> str:
        names = names or {}
        plain_group = target.get("target_mode") == "forum_topic" and not target.get("forum_topic_id")
        kind = "频道" if target.get("target_mode") == "channel" else ("群组" if plain_group else "群组话题")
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

    def _checked_groups(self) -> list[TocGroup]:
        groups: list[TocGroup] = []
        for row in range(self.entries_tree.topLevelItemCount()):
            item = self.entries_tree.topLevelItem(row)
            if item.checkState(0) == Qt.CheckState.Checked:
                group = item.data(0, _GROUP_ROLE)
                if isinstance(group, TocGroup):
                    groups.append(group)
        return groups

    def _selected_count(self) -> int:
        return sum(
            1 for row in range(self.entries_tree.topLevelItemCount())
            if self.entries_tree.topLevelItem(row).checkState(0) == Qt.CheckState.Checked
        )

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

    def effective_dest(self) -> tuple[dict | None, dict[str, str]]:
        if self.same_dest_check.isChecked():
            target = self.source_selected()
            return (target, self.source_names()) if target is not None else (None, {})
        if self.dest_target is None:
            return None, {}
        return dict(self.dest_target), dict(self.dest_names)

    def publish_mode(self) -> str:
        return str(self.publish_mode_combo.currentData() or "new")

    def update_message_ids(self) -> list[int]:
        """Parse the existing directory message IDs for update mode."""
        from ...core.identity import canonical_target

        dest, _names = self.effective_dest()
        chat_id = None
        topic_id = 0
        if isinstance(dest, dict) and dest.get("chat_id"):
            canonical = canonical_target(dict(dest))
            chat_id = int(canonical["chat_id"])
            topic_id = int(canonical.get("forum_topic_id") or 0)
        return parse_toc_message_ids(
            self.update_ids_edit.text(), chat_id=chat_id, topic_id=topic_id,
        )

    def _update_target_key(self) -> str:
        if self.preferences is None:
            return ""
        from ...core.identity import canonical_target

        dest, _names = self.effective_dest()
        if not isinstance(dest, dict) or not dest.get("chat_id"):
            return ""
        try:
            key = canonical_target(dict(dest))
        except ValueError:
            return ""
        return f"{key.get('target_mode', '')}:{key['chat_id']}:{key.get('forum_topic_id', 0)}"

    def _remembered_update_ids(self) -> str:
        key = self._update_target_key()
        if not key or not hasattr(self.preferences, "get_toc_update_ids"):
            return ""
        return self.preferences.get_toc_update_ids(key)

    def save_update_message_ids(self, message_ids):
        key = self._update_target_key()
        if not key or not hasattr(self.preferences, "save_toc_update_ids"):
            return
        ids = [str(int(value)) for value in (message_ids or []) if int(value) > 0]
        self.preferences.save_toc_update_ids(key, ",".join(ids))

    def _send_status_label(self) -> ElidedLabel:
        return self.update_status_label if self.publish_mode() == "update" else self.send_status

    def _publish_mode_changed(self, *_args):
        updating = self.publish_mode() == "update"
        self._send_footer.setCurrentIndex(1 if updating else 0)
        self.update_ids_edit.setVisible(updating)
        self.fetch_existing_button.setVisible(updating)
        self.update_status_label.setVisible(updating)
        if updating and not self.update_ids_edit.text().strip():
            remembered = self._remembered_update_ids()
            if remembered:
                self.update_ids_edit.blockSignals(True)
                self.update_ids_edit.setText(remembered)
                self.update_ids_edit.blockSignals(False)
            elif not self._busy:
                hint = "点击「获取已有目录」或手动填写 ID"
                self.update_status_label.setText(hint)
                self.update_status_label.setToolTip(hint)
        # Switching modes never fetches from Telegram; the user must click
        # “获取已有目录” explicitly.
        self._recompose()
        self._update_steps()

    def _update_ids_changed(self):
        self._recompose()
        self._update_steps()

    # -- state updates -------------------------------------------------
    def set_source_choices(self, choices: list[dict[str, Any]]):
        """Populate the source combo with local records and recent targets."""
        preferred_keys = []
        current_key = _target_key(self.source_selected())
        if current_key:
            preferred_keys.append(current_key)
        if self.preferences is not None:
            if hasattr(self.preferences, "get_shared_message_source"):
                shared_key = _target_key(self.preferences.get_shared_message_source())
                if shared_key:
                    preferred_keys.append(shared_key)
            saved = (self.preferences.get_page_options("toc") or {}).get("source")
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
        """Add (if needed) and select the target picked from Telegram."""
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
        self.source_combo.blockSignals(True)
        self.source_combo.setCurrentIndex(row)
        self.source_combo.blockSignals(False)
        self._source_changed()

    def set_dest_target(self, target: dict | None, names: dict[str, str] | None = None):
        if not isinstance(target, dict):
            return
        canonical = canonical_target(dict(target))
        if not canonical.get("chat_id"):
            return
        self.dest_target = canonical
        self.dest_names = dict(names or {})
        self.same_dest_check.blockSignals(True)
        self.same_dest_check.setChecked(False)
        self.same_dest_check.blockSignals(False)
        self._dest_mode_changed()

    def _source_changed(self, *_args):
        self._refresh_target_ids()
        self._save_source()
        self._invalidate("已更换来源，请重新提取目录。")
        self._refresh_dest_label()

    def _save_source(self):
        preferences = self.preferences
        if preferences is None or not hasattr(preferences, "save_page_options"):
            return
        stored = preferences.get_page_options("toc")
        payload = dict(stored) if isinstance(stored, dict) else {}
        canonical = None
        target = self.source_selected()
        if target:
            try:
                from ...core.identity import canonical_target
                from json import dumps

                canonical = canonical_target(dict(target))
                payload["source"] = dumps(canonical, sort_keys=True, separators=(",", ":"))
            except ValueError:
                canonical = None
        if not canonical:
            payload.pop("source", None)
        try:
            preferences.save_page_options("toc", payload)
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

    def _mode_changed(self, *_args):
        history = self.current_mode() == "history"
        allowed = HISTORY_GROUPINGS if history else tuple(key for key, _ in GROUPINGS)
        model = self.grouping_combo.model()
        for index in range(self.grouping_combo.count()):
            key = self.grouping_combo.itemData(index)
            item = model.item(index) if hasattr(model, "item") else None
            if item is not None:
                item.setEnabled(key in allowed)
        if self.current_grouping() not in allowed:
            self.grouping_combo.blockSignals(True)
            self.grouping_combo.setCurrentIndex(self.grouping_combo.findData("album"))
            self.grouping_combo.blockSignals(False)
        else:
            self.grouping_combo.setEnabled(not self._busy)
        self.scan_bar.setVisible(history)
        self.grouping_combo.setToolTip(
            "按相册（上传 Album / 媒体相册）、按日期或按月分组；按来源目录和按媒体类型仅适用于本地上传记录。"
            if history else
            "按相册（每次上传的 Album）、按日期、按月、按来源目录或按媒体类型分组。"
        )
        self._refresh_options_summary()
        self._invalidate("已更换来源方式，请重新提取目录。")
        if not self._applying_preferences:
            self._save_format_options()

    def _grouping_changed(self, *_args):
        self._refresh_options_summary()
        self._invalidate("已更换分组方式，请重新提取目录。")
        if not self._applying_preferences:
            self._save_format_options()

    def _invalidate(self, message: str | None = None):
        if self._busy:
            return
        self.result = None
        self.document = None
        self._updating_tree = True
        self.entries_tree.clear()
        self._updating_tree = False
        self.entries_stack.setCurrentWidget(self.empty_state)
        self.empty_state.set_text("尚未提取目录", _EMPTY_HINT)
        self.chip_groups.set_value("—")
        self.chip_selected.set_value("—")
        self.chip_pages.set_value("—")
        self.preview_edit.clear()
        self.preview_info.setText("")
        if message is not None:
            self.step1_status.setText(message)
        self.send_button.setEnabled(False)
        self._update_steps()

    def _item_changed(self, *_args):
        if self._updating_tree:
            return
        self._recompose()

    def _set_all_checked(self, checked: bool):
        if self.result is None:
            return
        self._updating_tree = True
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        try:
            for row in range(self.entries_tree.topLevelItemCount()):
                self.entries_tree.topLevelItem(row).setCheckState(0, state)
        finally:
            self._updating_tree = False
        self._recompose()

    def _dest_mode_changed(self, *_args):
        self._refresh_dest_label()
        if self.publish_mode() == "update":
            remembered = self._remembered_update_ids()
            if remembered:
                self.update_ids_edit.blockSignals(True)
                self.update_ids_edit.setText(remembered)
                self.update_ids_edit.blockSignals(False)
        self._recompose()

    def _refresh_dest_label(self):
        same = self.same_dest_check.isChecked()
        self.dest_channel_button.setEnabled(not same and not self._busy)
        self.dest_group_button.setEnabled(not same and not self._busy)
        if same:
            target = self.source_selected()
            self.dest_label.setText(
                "与来源相同：" + self._source_label() if target is not None else "尚未选择来源"
            )
        elif self.dest_target is not None:
            self.dest_label.setText("发送到：" + self._format_choice(self.dest_target, self.dest_names))
        else:
            self.dest_label.setText("尚未选择其他发送目标，请点击右侧按钮选择")
        self.dest_label.setToolTip(self.dest_label.text())

    def _preview_toc(self):
        """Double-click / button opens the full directory message preview."""
        dialog = TocPreviewDialog(
            self,
            text=self.preview_edit.toPlainText(),
            info=self.preview_info.text(),
        )
        dialog.exec()

    def _recompose(self):
        if self._recomposing:
            return
        self._recomposing = True
        try:
            groups = self._checked_groups()
            title = self.title_edit.text().strip() or TOC_TITLE_DEFAULT
            document = compose_toc(
                groups, title=title, source_label=self._source_label(),
                options=self.format_options(),
            )
            self.document = document
            total_groups = self.result.count if self.result is not None else 0
            self.chip_groups.set_value(str(total_groups))
            self.chip_selected.set_value(str(len(groups)), tone="accent" if groups else None)
            pages = len(document.pages)
            self.chip_pages.set_value(str(pages), tone="warning" if pages > 1 else None)
            if document.pages:
                first = document.pages[0]
                info = (
                    f"共 {pages} 条消息 · 首条 {first.entry_count} 个条目 / "
                    f"{utf16_length(first.text)} 字符"
                )
                if pages > 1:
                    info += " · 超出单条上限，将依次发送多条"
                self.preview_info.setText(info)
                self.preview_info.setToolTip("\n".join(page.text for page in document.pages))
                self.preview_edit.setPlainText(
                    "\n\n——— 下一条消息 ———\n\n".join(page.text for page in document.pages)
                )
            else:
                self.preview_info.setText("尚未勾选可发送的条目" if total_groups else "")
                self.preview_info.setToolTip("")
                self.preview_edit.clear()
            dest, _names = self.effective_dest()
            self.send_button.setText("更新现有目录" if self.publish_mode() == "update" else "发送目录消息")
            self.send_button.setEnabled(bool(not self._busy and not document.is_empty and dest is not None))
        finally:
            self._recomposing = False
        self._update_steps()

    def _update_steps(self):
        has_source = self.source_selected() is not None
        has_groups = self.result is not None and self.result.count > 0
        can_send = self.document is not None and not self.document.is_empty and self.effective_dest()[0] is not None
        if self._busy and self._busy_mode == "extract":
            active = 1
            second = "正在提取分组与链接…"
        elif can_send:
            active = 2
            second = f"{self.result.count} 组 · 已选 {self._selected_count()} 条"
        elif has_groups:
            active = 1
            second = "勾选要发布的条目"
        else:
            active = 0
            second = "提取后在此核对目录"
        if has_source:
            first = "已选择来源"
        else:
            first = "未选择来源"
        if self._busy and self._busy_mode == "send":
            third = "正在发送目录消息…"
        elif can_send:
            third = (
                "点击“更新现有目录”原地更新"
                if self.publish_mode() == "update" else "点击“发送目录消息”发布"
            )
        elif has_groups:
            third = "勾选条目并确认发送目标"
        else:
            third = "确认目标后发送"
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
            self.mode_combo, self.grouping_combo, self.limit_spin,
            self.scan_bar.mode_combo, self.scan_bar.unit_combo,
            self.scan_bar.start_date, self.scan_bar.end_date,
            self.time_combo, self.layout_combo, self.count_check, self.albums_check, self.index_check,
            self.format_reset_button, self.options_button,
            self.extract_button, self.title_edit, self.select_all_button, self.select_none_button,
            self.same_dest_check, self.publish_mode_combo, self.update_ids_edit,
            self.fetch_existing_button,
        ):
            widget.setEnabled(enabled)
        self.stop_button.setVisible(self._busy)
        self.stop_button.setEnabled(self._busy)
        if active:
            if mode == "extract":
                self.step1_status.setText("正在提取分组与链接…")
            elif mode == "fetch_existing":
                self._send_status_label().setText("正在读取已有目录消息…")
            else:
                self._send_status_label().setText(
                    "正在更新目录消息…" if self.publish_mode() == "update" else "正在发送目录消息…"
                )
        self._refresh_dest_label()
        self._recompose()
        self.busy_changed.emit(self._busy)

    def set_worker_progress(self, text: str):
        text = str(text or "")
        if not text:
            return
        if self._busy_mode == "send":
            self._send_status_label().setText(text)
            self._send_status_label().setToolTip(text)
        else:
            self.step1_status.setText(text)
            self.step1_status.setToolTip(text)

    def apply_extract_result(self, extraction: TocExtraction):
        self.result = extraction
        self._updating_tree = True
        self.entries_tree.clear()
        try:
            for group in extraction.groups:
                item = QTreeWidgetItem([group.title, group.date_text or "—", str(group.count)])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked)
                item.setData(0, _GROUP_ROLE, group)
                tooltip = group.title
                if group.subtitle:
                    tooltip += f"\n{group.subtitle}"
                if group.url:
                    tooltip += f"\n{group.url}"
                item.setToolTip(0, tooltip)
                item.setToolTip(1, group.date_text)
                item.setToolTip(2, f"{group.count} 项")
                self.entries_tree.addTopLevelItem(item)
        finally:
            self._updating_tree = False
        has_groups = extraction.count > 0
        self.entries_stack.setMinimumHeight(120 if has_groups else 100)
        self.entries_stack.setMaximumHeight(16777215)
        self.entries_stack.setCurrentWidget(self.preview_splitter if has_groups else self.empty_state)
        if not has_groups:
            hint = "；".join(extraction.warnings) or _EMPTY_HINT
            self.empty_state.set_text("没有可提取的目录条目", hint)
            self.preview_info.setText("")
            self.preview_edit.clear()
        warnings = "；".join(extraction.warnings)
        summary = f"已提取 {extraction.count} 组（扫描 {extraction.scanned} 条记录）"
        if warnings:
            summary += f"；{warnings}"
        if has_groups:
            summary += "。请勾选要发布的条目。"
        self.step1_status.setText(summary)
        self.step1_status.setToolTip(summary)
        if has_groups:
            self._send_status_label().setText("核对目录与发送目标后，点击“发送目录消息”。")
        else:
            self._send_status_label().setText("没有可发送的目录条目。")
        self._recompose()

    def apply_send_result(self, result: dict):
        links = [str(link) for link in (result.get("links") or []) if link]
        count = len(result.get("message_ids") or ())
        verb = "已更新" if result.get("updated") else "已发送"
        text = f"{verb} {count} 条目录消息"
        if links:
            text += f" · {links[0]}"
        self._send_status_label().setText(text)
        self._send_status_label().setToolTip("\n".join(links))

    def set_send_notice(self, text: str):
        self._send_status_label().setText(str(text or ""))
        self._send_status_label().setToolTip(str(text or ""))

    def set_extract_notice(self, text: str):
        self.step1_status.setText(str(text or ""))
        self.step1_status.setToolTip(str(text or ""))

    # -- requests ------------------------------------------------------
    def _request_extract(self):
        if self._busy:
            return
        if self.source_selected() is None:
            self.step1_status.setText("请先选择来源频道或超级群。")
            return
        self.extract_requested.emit()

    def _request_send(self):
        if self._busy:
            return
        if self.document is None or self.document.is_empty:
            self._send_status_label().setText("请先提取目录并勾选至少一个条目。")
            return
        dest, _names = self.effective_dest()
        if dest is None:
            self._send_status_label().setText("请先选择发送目标。")
            return
        self.send_requested.emit()

    def refresh_theme(self):
        self.pick_channel_button.setIcon(get_svg_icon("search", 12, 12))
        self.pick_group_button.setIcon(get_svg_icon("search", 12, 12))
        self.extract_button.setIcon(get_svg_icon("refresh", 13, 13))
        self.send_button.setIcon(get_svg_icon("telegram", 13, 13))
        self.stop_button.setIcon(get_svg_icon("stop", 12, 12))
        self.empty_state.refresh_theme()
        self.step_rail.update()
        self.step_pill.update()
        for tile in (self.chip_groups, self.chip_selected, self.chip_pages):
            tile.value.style().unpolish(tile.value)
            tile.value.style().polish(tile.value)


__all__ = ["TocPage"]
