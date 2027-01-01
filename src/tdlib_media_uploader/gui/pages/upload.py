# -*- coding: utf-8 -*-
"""Modern package-owned media upload page shared by the three media routes."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QTimer, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.caption_dialog import CaptionEditDialog
from ...core.album import (
    CaptionLimitError,
    CaptionStore,
    compose_caption,
    format_upload_caption,
)
from ...core.filesystem import stable_path
from ...core.identity import canonical_target
from ...config.paths import RESOURCE_DIR
from ...upload.queue import AlbumStatus, TaskStatus
from ...upload.reconciliation import ReconciledAlbum
from ..components.primitives import ElidedLabel, EmptyState, Hairline, MetricTile, PageHeader, Panel
from ..components.steps import StepRail
from ..icons import get_svg_icon
from ..preferences import UiPreferences
from ..settings.upload_panel import UploadPanel
from ..theme import SPACE, THEME
from ..config_service import get_cfg as _config_getter, target_for as _target_getter
from ..models import item_size as _item_size
from ..preview_tree import (
    PATH_COLUMN, PathColumnDelegate, PreviewRow, PreviewTreeFilter, PreviewTreeModel,
)
from ..tools import (
    KIND_PATH_KEYS,
    existing_directory_for,
    format_size as _format_size,
    kind_label as _kind_label,
    open_in_file_manager,
    path_text as _path_text,
    require_kind as _require_kind,
)


def _item_path(value: Any) -> Path:
    if isinstance(value, Mapping):
        value = value.get("path")
    return Path(value)


def _common_parent(paths: Sequence[Path]) -> Path:
    """Return the deepest directory containing every selected file."""
    parents = [str(Path(path).absolute().parent) for path in paths]
    if len(parents) == 1:
        return Path(parents[0])
    try:
        return Path(os.path.commonpath(parents))
    except ValueError:
        return Path(parents[0])


@dataclass
class UploadPageServices:
    """Dependencies needed to keep the upload page independent of the window."""

    require_kind: Callable[[str], str] = _require_kind
    kind_label: Callable[[str], str] = _kind_label
    config_getter: Callable[[str, Any], Any] = _config_getter
    target_getter: Callable[[str], Mapping[str, Any]] = _target_getter
    path_keys: Mapping[str, str] = field(default_factory=lambda: dict(KIND_PATH_KEYS))
    project_dir: Path = Path(RESOURCE_DIR)
    path_text: Callable[[Any], str] = _path_text
    size_formatter: Callable[[float | int | None], str] = _format_size
    item_size: Callable[[Any], int] = _item_size
    stable_path: Callable[[Any], str] = stable_path
    render_caption: Callable[..., str] = format_upload_caption
    compose_caption: Callable[..., str] = compose_caption
    caption_store_factory: Callable[[str], Any] = CaptionStore
    caption_limit: int | None = None
    dialog_class: Any = QDialog
    message_box_class: Any = QMessageBox
    file_dialog_class: Any = QFileDialog


class UploadPage(QWidget):
    """Modern workbench for media scanning, preview filtering, captioning and upload dispatch."""

    start_requested = Signal(str)
    path_selected = Signal(str, str)
    files_selected = Signal(str, list)
    scan_requested = Signal(str)
    scan_cancel_requested = Signal(str)
    reset_state_requested = Signal(str)
    edit_target_requested = Signal(str)
    edit_parameters_requested = Signal(str)
    options_saved = Signal(str, object)
    profile_applied = Signal(str)

    def __init__(self, kind: str, *, services: UploadPageServices | None = None,
                 preferences=None, parent=None):
        super().__init__(parent)
        self.services = services or UploadPageServices()
        self.kind = self.services.require_kind(kind)
        self.preferences = preferences if preferences is not None else UiPreferences()
        self.result = None
        self.draft_revision = 0
        self.caption_limit = self.services.caption_limit
        self._running = False
        self._scanning = False
        self._scan_cancelled = False
        self._scan_error: str | None = None
        self._target_label_provider: Callable[[Mapping[str, Any]], Mapping[str, str]] | None = None
        self._file_rows = {}
        self._album_rows = {}
        self._group_rows = []
        self._album_delivery: dict[str, str] = {}
        self._album_errors: dict[str, str] = {}
        self._album_issues: dict[str, tuple[str, str]] = {}
        self._file_delivery: dict[str, str] = {}
        self._file_errors: dict[str, str] = {}
        self._path_to_album_key: dict[str, str] = {}
        self._album_to_group_idx: dict[str, int] = {}
        self._album_plan_by_key: dict[str, dict[str, Any]] = {}
        self._plan_index_by_key: dict[str, int] = {}
        self._preview_item_snaps: dict[str, tuple[int, int] | None] = {}
        self._selected_files: tuple[str, ...] = ()
        self._skipped_file_keys: set[str] = set()
        self._album_metrics: dict[str, tuple[int, int, int, int, int, int]] = {}
        self._group_metrics: list[list[int]] = []
        self._total_metrics: list[int] = [0, 0, 0, 0, 0, 0]
        accent = self.services.kind_label(self.kind)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Three-step state kept for logic/tests; the rail itself is removed to
        # reclaim vertical space (the pinned action card shows the current step).
        rail_host = QWidget(self)
        rail_layout = QVBoxLayout(rail_host)
        rail_layout.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["xs"])
        rail_layout.setSpacing(0)
        self.step_rail = StepRail([
            ("选择目录", "填写或浏览媒体目录"),
            ("扫描预览", "检查分组、标题与待上传项"),
            ("确认入队", "加入队列后前往任务中心上传"),
        ])
        rail_layout.addWidget(self.step_rail)
        rail_host.hide()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumWidth(0)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll, 1)
        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACE["lg"], SPACE["xs"], SPACE["lg"], SPACE["xs"])
        layout.setSpacing(SPACE["sm"])

        # 1. Source & target
        st_card = Panel("第 1 步 · 选择目录与目标", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        st_card.body.setSpacing(SPACE["xs"])
        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.setSpacing(SPACE["xs"])
        source_lbl = QLabel("媒体来源")
        source_lbl.setObjectName("mutedLabel")
        source_lbl.setFixedWidth(72)
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("输入或粘贴媒体目录路径，按 Enter 保存；也可点击右侧浏览选择…")
        self.source_edit.editingFinished.connect(self._commit_source)
        self.source_edit.textChanged.connect(self._on_source_text_changed)

        self.browse_button = browse = QPushButton("选择目录")
        browse.setObjectName("secondaryButton")
        browse.setIcon(get_svg_icon("folder", 12, 12))
        browse.clicked.connect(self._browse)

        self.files_button = files_btn = QPushButton("选择文件")
        files_btn.setObjectName("secondaryButton")
        files_btn.setIcon(get_svg_icon(self.kind if self.kind in {"image", "video", "mixed"} else "folder", 12, 12))
        files_btn.setToolTip("直接选中多个媒体文件，仅预览和上传选中的文件")
        files_btn.clicked.connect(self._browse_files)

        source_row.addWidget(source_lbl)
        source_row.addWidget(self.source_edit, 1)
        source_row.addWidget(browse)
        source_row.addWidget(files_btn)
        st_card.body.addLayout(source_row)

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(SPACE["xs"])
        target_lbl = QLabel("上传目标")
        target_lbl.setObjectName("mutedLabel")
        target_lbl.setFixedWidth(72)

        self.chat_label = ElidedLabel("未配置")
        self.chat_label.setObjectName("valueLabel")
        self.chat_label.setTextFormat(Qt.TextFormat.PlainText)

        self.topic_tag = QLabel("话题")
        self.topic_tag.setObjectName("mutedLabel")
        self.topic_label = ElidedLabel("未配置")
        self.topic_label.setObjectName("valueLabel")
        self.topic_label.setTextFormat(Qt.TextFormat.PlainText)

        edit_target = QPushButton("修改目标")
        edit_target.setObjectName("secondaryButton")
        edit_target.clicked.connect(lambda: self.edit_target_requested.emit(self.kind))

        target_row.addWidget(target_lbl)
        target_row.addWidget(self.chat_label, 2)
        target_row.addSpacing(SPACE["xs"])
        target_row.addWidget(self.topic_tag)
        target_row.addWidget(self.topic_label, 2)
        target_row.addWidget(edit_target)
        st_card.body.addLayout(target_row)

        # Keep the profile controls in the card header to save a full row of
        # vertical space for the scan preview below.
        self.target_ids_label = ElidedLabel()
        self.target_ids_label.setObjectName("monoLabel")
        self.target_ids_label.setMaximumWidth(220)
        st_card.header.addWidget(self.target_ids_label)
        profile_lbl = QLabel("参数方案")
        profile_lbl.setObjectName("mutedLabel")
        profile_lbl.setFixedWidth(64)
        self.profile_combo = QComboBox()
        self.profile_combo.setAccessibleName("参数方案")
        self.profile_combo.setToolTip(
            "直接选择当前媒体类型已保存的参数方案并立即生效；可在「设置 → 上传参数」中另存方案"
        )
        self.profile_combo.setMaximumWidth(200)
        self.profile_combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.profile_combo.currentIndexChanged.connect(self._profile_selected)
        st_card.header.addWidget(profile_lbl)
        st_card.header.addWidget(self.profile_combo)
        self.edit_params_button = QPushButton("上传参数")
        self.edit_params_button.setObjectName("secondaryButton")
        self.edit_params_button.setIcon(get_svg_icon("sliders", 12, 12))
        self.edit_params_button.setToolTip(f"跳转至设置页面调整{accent}上传参数")
        self.edit_params_button.clicked.connect(lambda: self.edit_parameters_requested.emit(self.kind))
        st_card.header.addWidget(self.edit_params_button)
        st_card.header.setSpacing(SPACE["xs"])
        layout.addWidget(st_card)

        # Hidden helper panel used only by the quick profile selector above;
        # editing upload parameters itself happens on the settings page.
        self.options_panel = UploadPanel(self, preferences=self.preferences)
        self.options_panel.set_inline_mode(True, self.kind)
        self.options_panel.setVisible(False)
        self._options_baseline = self.options_panel.collect_values()

        # 2. Scan metrics live inside the preview step so scan output reads as one block.
        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(SPACE["xs"])
        self.chip_files = self._make_metric(chips_row, "文件总数")
        self.chip_bytes = self._make_metric(chips_row, "数据总量")
        self.chip_done = self._make_metric(chips_row, "已完成")
        self.chip_pending = self._make_metric(chips_row, "待上传")
        self.chip_albums = self._make_metric(chips_row, "Album 媒体组")
        chips_row.addStretch(1)

        preview_container = Panel("第 2 步 · 扫描预览", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        preview_container.body.setSpacing(SPACE["xs"])
        preview_container.body.addLayout(chips_row)
        self.expand_button = expand_btn = QPushButton("展开全部")
        expand_btn.setObjectName("compactButton")
        expand_btn.setToolTip("展开所有媒体组和文件")
        self.collapse_button = collapse_btn = QPushButton("收起全部")
        collapse_btn.setObjectName("compactButton")
        collapse_btn.setToolTip("收起所有媒体组，只保留分组行")
        expand_btn.setEnabled(False)
        collapse_btn.setEnabled(False)

        filters = QHBoxLayout()
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(SPACE["xs"])

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索文件名、路径或标题")
        self.search_edit.setToolTip("按文件名、路径或 Album 标题筛选预览列表")
        self.search_edit.setClearButtonEnabled(True)
        self._search_action = self.search_edit.addAction(
            get_svg_icon("search", 13, 13), QLineEdit.ActionPosition.LeadingPosition
        )

        self.pending_only = QCheckBox("只看待上传")

        self.select_all_button = QPushButton("全选", self)
        self.select_all_button.setObjectName("compactButton")
        self.select_all_button.setToolTip("勾选所有待上传文件，取消文件级跳过并恢复跳过的整组")
        self.select_all_button.setEnabled(False)
        self.select_all_button.clicked.connect(lambda: self._set_all_files_checked(True))

        self.select_none_button = QPushButton("全不选", self)
        self.select_none_button.setObjectName("compactButton")
        self.select_none_button.setToolTip("取消勾选所有待上传文件，全部跳过本次入队")
        self.select_none_button.setEnabled(False)
        self.select_none_button.clicked.connect(lambda: self._set_all_files_checked(False))

        self.edit_caption_button = QPushButton("编辑标题", self)
        self.edit_caption_button.setObjectName("secondaryButton")
        self.edit_caption_button.setIcon(get_svg_icon("edit", 12, 12))
        self.edit_caption_button.setToolTip("双击媒体组或点击此处预览并编辑标题")
        self.edit_caption_button.setEnabled(False)
        self.edit_caption_button.setVisible(True)
        self.edit_caption_button.clicked.connect(lambda: self._edit_album(self.tree.currentIndex()))

        filters.addWidget(self.search_edit, 1)
        filters.addWidget(self.pending_only)
        filters.addWidget(self.select_all_button)
        filters.addWidget(self.select_none_button)
        filters.addWidget(expand_btn)
        filters.addWidget(collapse_btn)
        filters.addWidget(self.edit_caption_button)
        preview_container.body.addLayout(filters)

        self.tree = QTreeView()
        self._preview_model = PreviewTreeModel(
            self._load_file_rows, self.tree, on_check_toggle=self._on_check_toggle
        )
        self._preview_filter = PreviewTreeFilter(self._preview_model, self._file_matches, self.tree)
        self.tree.setModel(self._preview_filter)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tree.setItemDelegateForColumn(PATH_COLUMN, PathColumnDelegate(self.tree))
        self.tree.setColumnWidth(4, 52)
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setMinimumHeight(130)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_context_menu)
        self.tree.doubleClicked.connect(self._edit_album)
        self.tree.expanded.connect(self._expand_album)
        self.tree.selectionModel().currentChanged.connect(self._update_edit_button)
        self.tree.setToolTip("双击媒体组即可预览并编辑标题")

        self.preview_empty = EmptyState(
            "search",
            "尚未扫描目录",
            "选择来源目录后点击“扫描目录”，这里会列出分组、文件与待上传状态。",
        )

        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.preview_empty)
        self.preview_stack.addWidget(self.tree)
        self.preview_stack.setMinimumHeight(150)
        self.preview_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        preview_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        preview_container.body.addWidget(self.preview_stack, 1)

        expand_btn.clicked.connect(self._expand_preview)
        collapse_btn.clicked.connect(self.tree.collapseAll)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(180)
        self.search_timer.timeout.connect(self._filter_preview)
        self.search_edit.textChanged.connect(lambda: self.search_timer.start())
        self.pending_only.toggled.connect(self._filter_preview)

        self.summary_label = ElidedLabel("尚未扫描目录")
        self.summary_label.setObjectName("mutedLabel")
        preview_container.body.addWidget(self.summary_label)
        layout.addWidget(preview_container, 1)

        # 3. Action & status footer -- pinned below the scrolling workbench.
        footer_host = QWidget()
        footer_host_layout = QVBoxLayout(footer_host)
        footer_host_layout.setContentsMargins(SPACE["xl"], SPACE["xs"], SPACE["xl"], SPACE["md"])
        footer_host_layout.setSpacing(0)

        footer_card = QFrame()
        footer_card.setObjectName("surfaceCard")
        footer_layout = QVBoxLayout(footer_card)
        footer_layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        footer_layout.setSpacing(SPACE["xs"])

        footer_head = QHBoxLayout()
        footer_head.setContentsMargins(0, 0, 0, 0)
        footer_head.setSpacing(SPACE["xs"])
        footer_title = QLabel("第 3 步 · 确认入队")
        footer_title.setObjectName("sectionTitle")
        footer_hint = QLabel("检查预览与状态无误后，将待上传媒体加入队列")
        footer_hint.setObjectName("mutedLabel")
        footer_head.addWidget(footer_title)
        footer_head.addWidget(footer_hint)
        footer_head.addStretch(1)
        footer_layout.addLayout(footer_head)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(SPACE["xs"])

        self.reset_state_button = QPushButton("重置断点")
        self.reset_state_button.setObjectName("dangerGhostButton")
        self.reset_state_button.setToolTip(f"重置当前目录和 Telegram 目标的{accent}上传断点")
        self.reset_state_button.clicked.connect(lambda: self.reset_state_requested.emit(self.kind))

        self.status_label = ElidedLabel("就绪")
        self.status_label.setObjectName("valueLabel")

        self.scan_button = QPushButton("扫描目录")
        self.scan_button.setObjectName("scanButton")
        self.scan_button.clicked.connect(self._scan_button_clicked)

        self.start_button = QPushButton("加入上传队列")
        self.start_button.setObjectName("primaryButton")
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self.start_button.clicked.connect(lambda: self.start_requested.emit(self.kind))

        bottom.addWidget(self.reset_state_button)
        bottom.addWidget(self.status_label, 1)
        bottom.addWidget(self.scan_button)
        bottom.addWidget(self.start_button)
        footer_layout.addLayout(bottom)
        footer_host_layout.addWidget(footer_card)
        outer.addWidget(footer_host)

        self.refresh_config()
        self._sync_preview_empty_state()
        self._update_steps()

    @staticmethod
    def _make_metric(row: QHBoxLayout, label: str) -> QLabel:
        tile = MetricTile(label, compact=True)
        row.addWidget(tile)
        return tile.value

    def _sync_preview_empty_state(self):
        has_rows = bool(self._preview_filter.rowCount())
        if hasattr(self, "expand_button"):
            self.expand_button.setEnabled(has_rows)
            self.collapse_button.setEnabled(has_rows)
        if hasattr(self, "select_all_button"):
            has_selectable = bool(self._selectable_file_keys()) and not self._scanning
            self.select_all_button.setEnabled(has_selectable)
            self.select_none_button.setEnabled(has_selectable)
        if has_rows:
            self.preview_stack.setMinimumHeight(170)
            self.preview_stack.setMaximumHeight(16777215)
            if self.preview_stack.currentWidget() is not self.tree:
                self.preview_stack.setCurrentWidget(self.tree)
            return
        if self._scanning:
            title, hint = "正在扫描目录", "扫描完成后，这里会显示媒体和待上传状态。"
        elif self._scan_error is not None:
            title, hint = "读取目录失败", self._scan_error
        elif self._scan_cancelled:
            title, hint = "扫描已取消", "重新扫描以获取完整的媒体列表。"
        elif self.result is None:
            title, hint = "尚未扫描目录", "选择来源目录后点击“扫描目录”。"
        elif not self._preview_model.rowCount():
            warning = self.result.get("warning")
            if self.result.get("scan_errors"):
                title, hint = "部分项目读取失败，未生成预览", warning or "检查来源目录的访问权限后重新扫描。"
            else:
                title, hint = "扫描完成，未找到可预览的媒体", warning or "检查来源目录和当前媒体类型。"
        else:
            title, hint = "没有符合筛选条件的媒体", "清除搜索内容或取消“只看待上传”。"
        self.preview_empty.set_text(title, hint)
        self.preview_stack.setMinimumHeight(150)
        self.preview_stack.setMaximumHeight(16777215)
        self.preview_stack.setCurrentWidget(self.preview_empty)


    def _on_source_text_changed(self, _text: str):
        self._update_steps()

    def _step_source_hint(self) -> str:
        path = self.source_edit.text().strip()
        if not path:
            return "填写或浏览媒体目录"
        # Let the rail elide the folder name to its real column width; the
        # full path stays available as the rail tooltip.
        return Path(path).name or path

    def _update_steps(self):
        """Sync the three-step rail with the current scan / queue-readiness state."""
        rail = getattr(self, "step_rail", None)
        if rail is None or not hasattr(self, "source_edit"):
            return
        has_source = bool(self.source_edit.text().strip())
        has_result = self.result is not None and not self.result.get("cancelled")
        ready = hasattr(self, "start_button") and self.start_button.isEnabled()
        if self._scanning:
            active = 1
        elif has_result:
            active = 2
        elif has_source:
            active = 1
        else:
            active = 0
        if self._scanning:
            step2 = "正在扫描目录…"
        elif has_result:
            step2 = "扫描完成，检查分组与标题"
        else:
            step2 = "扫描目录后在此预览"
        if ready:
            step3 = "点击「加入上传队列」开始上传"
        elif has_result:
            step3 = "没有可入队的待上传项"
        elif self._scanning:
            step3 = "等待扫描完成"
        else:
            step3 = "加入队列后前往任务中心上传"
        rail.set_current(active, [self._step_source_hint(), step2, step3])
        path = self.source_edit.text().strip()
        rail.setToolTip(f"媒体来源：{path}" if path else "")

    def set_target_label_provider(
        self,
        provider: Callable[[Mapping[str, Any]], Mapping[str, str]] | None,
    ):
        self._target_label_provider = provider
        self.refresh_target_label()

    def refresh_target_label(self):
        target = dict(self.services.target_getter(self.kind) or {})
        mode = str(target.get("target_mode", "forum_topic"))
        target_name = "频道" if mode == "channel" else "群组"
        chat_id = str(target.get("chat_id", "未配置"))
        topic_id = str(target.get("forum_topic_id", "未配置"))
        cached = dict(self._target_label_provider(target) or {}) if self._target_label_provider else {}
        chat_title = str(cached.get("chat_title", "") or "").strip()
        topic_name = str(cached.get("topic_name", "") or "").strip()

        if chat_title:
            self.chat_label.setText(f"{target_name} · {chat_title}")
            self.chat_label.setToolTip(f"{chat_title}\nChat ID: {chat_id}")
        else:
            self.chat_label.setText(f"{target_name} · {chat_id}")
            self.chat_label.setToolTip(f"Chat ID: {chat_id}")

        is_channel = mode == "channel"
        self.topic_tag.setVisible(not is_channel)
        self.topic_label.setVisible(not is_channel)
        ids = f"Chat ID {chat_id}" if is_channel else f"Chat ID {chat_id} · Topic ID {topic_id}"
        self.target_ids_label.setText(ids)
        self.target_ids_label.setVisible(bool(chat_title or (topic_name and not is_channel)))
        if is_channel:
            return
        if topic_name:
            self.topic_label.setText(topic_name)
            self.topic_label.setToolTip(f"{topic_name}\nTopic ID: {topic_id}")
        else:
            self.topic_label.setText(topic_id)
            self.topic_label.setToolTip(f"Topic ID: {topic_id}")

    def _cfg(self, name: str, default=None):
        return self.services.config_getter(name, default)

    def _size(self, value: Any) -> int:
        return self.services.item_size(value)

    def _stable(self, value: Any) -> str:
        return str(self.services.stable_path(value))

    def refresh_config(self):
        path_name = self.services.path_keys[self.kind]
        self.source_edit.setText(self.services.path_text(self._cfg(path_name, "")))
        self.refresh_target_label()
        self._refresh_profile_combo()
        self._apply_group_title_font()
        self._update_steps()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_profile_combo()

    def _refresh_profile_combo(self):
        self.options_panel.load()
        self.options_panel.mark_clean()
        self._options_baseline = self.options_panel.collect_values()
        current = self.options_panel.active_profile(self.kind)
        names = list(self.preferences.upload_profiles.get(self.kind, {}))
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem("当前自定义参数", "")
        for name in names:
            self.profile_combo.addItem(name, name)
        idx = self.profile_combo.findData(current)
        self.profile_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.profile_combo.blockSignals(False)

    def _profile_selected(self, index: int):
        name = self.profile_combo.itemData(index)
        if not name or self._scanning:
            return
        self.options_panel.apply_profile(self.kind, name)
        valid, _message = self.options_panel.validate()
        if not valid:
            self._refresh_profile_combo()
            return
        values = self.options_panel.collect_values()
        dirty = {key: value for key, value in values.items()
                 if self._options_baseline.get(key) != value}
        if dirty:
            self.options_saved.emit(self.kind, dirty)
            self._options_baseline = values
        self._refresh_profile_combo()
        idx = self.profile_combo.findData(name)
        saved = self.preferences.upload_profiles.get(self.kind, {}).get(name)
        fields = self.options_panel._profile_fields()
        if (idx >= 0 and isinstance(saved, dict)
                and all(saved.get(key) == value for key, value in fields.items())):
            self.profile_combo.blockSignals(True)
            self.profile_combo.setCurrentIndex(idx)
            self.profile_combo.blockSignals(False)
        self.profile_applied.emit(name)

    def _apply_group_title_font(self):
        """Reflect Telegram heading styles in the local group row font."""
        styles = set(self._cfg("CAPTION_GROUP_TITLE_STYLES", ()) or ())
        font = QFont() if styles else None
        if font is not None:
            font.setBold("bold" in styles)
            font.setItalic("italic" in styles)
            font.setUnderline("underline" in styles)
            font.setStrikeOut("strikethrough" in styles)
            if "code" in styles:
                font.setFamily("Consolas")
        self._preview_model.group_title_font = font
        self.tree.viewport().update()

    def _clear_selected_files(self):
        self._selected_files = ()
        if hasattr(self, "scan_button") and not self._scanning:
            self.scan_button.setText("扫描目录")

    def _file_dialog_filter(self) -> str:
        image_ext = "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.heic *.heif *.gif"
        video_ext = "*.mp4 *.mov *.mkv *.avi *.m4v *.wmv *.flv *.webm *.ts *.mts *.3gp"
        if self.kind == "image":
            return f"图片文件 ({image_ext});;所有文件 (*)"
        if self.kind == "video":
            return f"视频文件 ({video_ext});;所有文件 (*)"
        return f"媒体文件 ({image_ext} {video_ext});;所有文件 (*)"

    def _browse(self):
        path = self.services.file_dialog_class.getExistingDirectory(
            self,
            "选择媒体来源目录",
            self.source_edit.text() or str(self.services.project_dir),
        )
        if path:
            self._clear_selected_files()
            self.source_edit.setText(path)
            self.path_selected.emit(self.kind, path)

    def _browse_files(self):
        start = self.source_edit.text().strip() or str(self.services.project_dir)
        start_path = Path(start)
        if not start_path.is_dir():
            start_path = start_path.parent if start_path.parent.is_dir() else Path(self.services.project_dir)
        chosen, _ = self.services.file_dialog_class.getOpenFileNames(
            self, "选择多个媒体文件", str(start_path), self._file_dialog_filter(),
        )
        if not chosen:
            return
        selected = []
        seen = set()
        for raw in chosen:
            path = Path(raw).absolute()
            key = self._stable(path)
            if key not in seen:
                seen.add(key)
                selected.append(path)
        self._selected_files = tuple(str(path) for path in selected)
        self.source_edit.setText(str(_common_parent(selected)))
        self.scan_button.setText("扫描选中文件")
        self.status_label.setText(f"已选中 {len(selected)} 个文件，正在扫描…")
        self.files_selected.emit(self.kind, list(self._selected_files))

    def _commit_source(self):
        path = self.source_edit.text().strip()
        saved = str(self._cfg(self.services.path_keys[self.kind], ""))
        if path != saved:
            self._clear_selected_files()
            self.path_selected.emit(self.kind, path)

    def set_scanning(self, active: bool):
        self._scanning = active
        if active:
            self.scan_button.setText("停止扫描")
        elif self._selected_files:
            self.scan_button.setText("扫描选中文件")
        else:
            self.scan_button.setText("扫描目录")
        self._refresh_scan_action()
        self.reset_state_button.setEnabled(not active and not self._running)
        if active:
            self.clear_scan_result()
            self.status_label.setText("正在扫描目录…")
        self._update_edit_button()
        self._sync_preview_empty_state()
        self._update_steps()

    def set_scan_failed(self, message: str):
        self.set_scanning(False)
        self.clear_scan_result()
        self._scan_error = message or "扫描线程没有返回结果"
        self.summary_label.setText("扫描失败")
        self.status_label.setText(self._scan_error)
        self._sync_preview_empty_state()

    @staticmethod
    def _combined_status(delivery_status: str, excluded: bool) -> str:
        if excluded and delivery_status not in {"已完成", "已跳过"}:
            return f"{delivery_status} · 已排除"
        return delivery_status

    def _unfinished_items(self, plan: Mapping[str, Any], completed: set[str]) -> list[Any]:
        return [
            entry for entry in plan.get("pending_items", ())
            if self._stable(_item_path(entry)) not in completed
        ]

    def _caption_filenames(self) -> tuple[bool, bool]:
        prefix = f"{self.kind.upper()}_CAPTION_"
        return (
            bool(self._cfg(f"{prefix}INCLUDE_FILENAMES", False)),
            bool(self._cfg(f"{prefix}INCLUDE_FILENAME_NUMBERS", True)),
        )

    def _caption_tooltip(self, plan: Mapping[str, Any], filenames: tuple[bool, bool]) -> str:
        caption = (plan.get("caption") or {}).get("text", "")
        pending = plan.get("pending_items", ())
        if pending:
            try:
                caption = self.services.render_caption(
                    caption, pending, *filenames,
                    account_limit=self.caption_limit,
                )
            except CaptionLimitError as exc:
                return str(exc)
        return caption or "无标题"

    @staticmethod
    def _item_snapshot(item: Any) -> tuple[int, int] | None:
        if isinstance(item, Mapping):
            size_val = item.get("scan_size", item.get("size"))
            mtime_val = item.get("scan_mtime_ns", item.get("mtime_ns"))
        else:
            snapshot = getattr(item, "snapshot", None)
            size_val = getattr(snapshot, "size", None)
            mtime_val = getattr(snapshot, "mtime_ns", None)
        if size_val is None or mtime_val is None:
            return None
        try:
            return int(size_val), int(mtime_val)
        except (TypeError, ValueError):
            return None

    def _update_scan_summary_chips_and_labels(self, result: dict):
        total_files = int(result.get("total_files", 0) or 0)
        total_bytes = int(result.get("total_bytes", 0) or 0)
        completed_files = int(result.get("completed_files", 0) or 0)
        pending_files = int(result.get("pending_files", 0) or 0)
        pending_bytes = int(result.get("pending_bytes", 0) or 0)
        skipped_files = int(result.get("skipped_files", 0) or 0)
        skipped_albums = int(result.get("skipped_albums", 0) or 0)
        album_count = int(result.get("album_count", 0) or 0)

        self.chip_files.setText(f"{total_files} 个")
        self.chip_bytes.setText(self.services.size_formatter(total_bytes))
        self.chip_done.setText(f"{completed_files} 个")
        self.chip_pending.setText(
            f"{pending_files} 个（跳过 {skipped_files}）" if skipped_files else f"{pending_files} 个"
        )
        self.chip_albums.setText(
            f"{album_count} 组（跳过 {skipped_albums}）" if skipped_albums else f"{album_count} 组"
        )

        summary_text = (
            f"共 {total_files} 个 · {self.services.size_formatter(total_bytes)} · "
            f"已完成 {completed_files} · 待上传 {pending_files}"
            f"（{self.services.size_formatter(pending_bytes)}） · "
            f"{album_count} 组待上传"
        )
        if skipped_albums or skipped_files:
            summary_text += f" · 已跳过 {skipped_albums} 组（{skipped_files} 个文件）"
        if result.get("missing"):
            summary_text += f" · 缺失日期 {len(result['missing'])}"
        if result.get("scan_skipped_files"):
            summary_text += f" · 扫描跳过超限 {result['scan_skipped_files']} 个"
        if result.get("scan_compress_files"):
            summary_text += f" · 上传时压缩 {result['scan_compress_files']} 个"
        self.summary_label.setText(summary_text)

        unknown_albums = sum(1 for status in self._album_delivery.values() if status == "待核对")
        if total_files == 0:
            self.status_label.setText(result.get("warning") or "未找到可上传媒体，请检查目录或文件格式")
        elif unknown_albums:
            extra = f"（已排除 {skipped_albums} 组）" if skipped_albums else ""
            self.status_label.setText(
                f"存在待核对记录（{unknown_albums} 组{extra}），请先在“未确认上传”核对保护记录"
            )
        elif result.get("warning"):
            self.status_label.setText(result["warning"])
        elif pending_files == 0 and skipped_files == 0:
            self.status_label.setText("全部项目已上传")
        elif pending_files == 0 and skipped_files > 0:
            self.status_label.setText("所有待上传 Album 已跳过")
        elif skipped_albums > 0:
            self.status_label.setText(
                f"待上传 {pending_files} 个（{album_count} 组），已跳过 {skipped_files} 个（{skipped_albums} 组）"
            )
        else:
            self.status_label.setText("扫描完成，可加入上传队列")
        can_start = bool(pending_files and not result.get("cancelled"))
        self.start_button.setEnabled(can_start)
        self._refresh_scan_action()
        self._update_steps()

    def _refresh_scan_action(self):
        """Draw attention to scanning until an upload can be started."""
        highlight = not self._scanning and not self.start_button.isEnabled()
        if self.scan_button.property("highlight") != highlight:
            self.scan_button.setProperty("highlight", highlight)
            self.scan_button.style().unpolish(self.scan_button)
            self.scan_button.style().polish(self.scan_button)
        color = THEME.accent_text if highlight else THEME.text_primary
        self.scan_button.setIcon(get_svg_icon("search", size=12, color=color))
        upload_color = THEME.accent_text if self.start_button.isEnabled() else THEME.text_muted
        self.start_button.setIcon(get_svg_icon("upload", size=12, color=upload_color))

    @staticmethod
    def _display_path(path: Path, source_root: Path | None) -> str:
        if source_root is not None:
            try:
                return path.relative_to(source_root).as_posix()
            except ValueError:
                pass
        return str(path)

    def _clear_preview_indexes(self):
        self._file_rows.clear()
        self._album_rows.clear()
        self._group_rows.clear()
        self._album_delivery.clear()
        self._album_errors.clear()
        self._album_issues.clear()
        self._file_delivery.clear()
        self._file_errors.clear()
        self._path_to_album_key.clear()
        self._album_to_group_idx.clear()
        self._album_plan_by_key.clear()
        self._plan_index_by_key.clear()
        self._preview_item_snaps.clear()
        self._album_metrics.clear()
        self._group_metrics.clear()
        self._total_metrics = [0, 0, 0, 0, 0, 0]

    def _album_selection(self, plan: Mapping[str, Any], completed: set[str], skipped_albums: set[str]):
        """Resolve per-file selection for an Album, honoring both group and file skips."""
        items = plan.get("items", ())
        unfinished = self._unfinished_items(plan, completed)
        album_excluded = str(plan.get("key", "")) in skipped_albums and bool(unfinished)
        done = sum(1 for item in items if self._stable(_item_path(item)) in completed)
        selected = [
            item for item in unfinished
            if not album_excluded and self._stable(_item_path(item)) not in self._skipped_file_keys
        ]
        excluded_count = len(unfinished) - len(selected)
        pending_bytes = sum(self._size(item) for item in selected)
        return done, unfinished, selected, excluded_count, pending_bytes, album_excluded

    def _derive_skipped_albums(self, completed: set[str], groups=None) -> set[str]:
        """Derive Album-level skips from the single file-level skip set."""
        if groups is None:
            groups = (self.result or {}).get("groups", ())
        skipped_albums = set()
        for group in groups:
            for plan in group.get("album_plans", ()):
                key = str(plan.get("key", ""))
                unfinished = self._unfinished_items(plan, completed)
                if unfinished and all(
                    self._stable(_item_path(item)) in self._skipped_file_keys
                    for item in unfinished
                ):
                    skipped_albums.add(key)
        return skipped_albums

    def _normalize_skipped_selection(self, result: dict, completed: set[str]) -> set[str]:
        """Expand legacy Album-level skips into file-level state and re-derive both."""
        groups = result.get("groups", ())
        plans = [
            plan for group in groups for plan in group.get("album_plans", ())
        ]
        valid_keys = set()
        for plan in plans:
            entries = plan.get("pending_items") or plan.get("items", ())
            for item in entries:
                stable = self._stable(_item_path(item))
                if stable not in completed:
                    valid_keys.add(stable)
        self._skipped_file_keys &= valid_keys
        for key in result.get("skipped_album_keys", ()):
            for plan in plans:
                if str(plan.get("key", "")) != key:
                    continue
                entries = plan.get("pending_items") or plan.get("items", ())
                for item in entries:
                    stable = self._stable(_item_path(item))
                    if stable not in completed:
                        self._skipped_file_keys.add(stable)
        skipped = self._derive_skipped_albums(completed, groups)
        result["skipped_album_keys"] = tuple(sorted(skipped))
        result["skipped_file_keys"] = tuple(sorted(self._skipped_file_keys))
        return skipped

    @staticmethod
    def _aggregate_checked(states: Sequence[bool | None]) -> bool | None:
        if not states or all(state is True for state in states):
            return True
        if all(state is False for state in states):
            return False
        return None

    def _selectable_file_keys(self) -> list[str]:
        if not self.result:
            return []
        completed = set(self.result.get("completed_paths", ()))
        return [key for key in self._path_to_album_key if key not in completed]

    def _sync_checkbox_states(
        self, completed: set[str], skipped_albums: set[str], album_keys=None
    ):
        if album_keys is None:
            album_keys = set(self._album_rows)
        touched_groups: set[int] = set()
        for key in album_keys:
            album_row = self._album_rows.get(key)
            if album_row is None:
                continue
            g_idx = self._album_to_group_idx.get(key)
            if g_idx is not None:
                touched_groups.add(g_idx)
            states = [
                file_key not in self._skipped_file_keys
                for file_key in album_row.file_keys
                if file_key not in completed
            ]
            self._preview_model.update_row(
                album_row, checked=self._aggregate_checked(states), checkable=bool(states)
            )
        for g_idx in touched_groups:
            group_row = self._group_rows[g_idx]
            if group_row is None:
                continue
            states = [
                self._album_rows[key].checked
                for key, idx in self._album_to_group_idx.items()
                if idx == g_idx and self._album_rows[key].checkable
            ]
            self._preview_model.update_row(
                group_row, checked=self._aggregate_checked(states), checkable=bool(states)
            )

    def _apply_file_selection_updates(self, completed: set[str], changed_album_keys):
        if self.result is None:
            return
        self._skipped_file_keys -= completed
        skipped_albums = self._derive_skipped_albums(completed)
        self.result["skipped_album_keys"] = tuple(sorted(skipped_albums))
        self.result["skipped_file_keys"] = tuple(sorted(self._skipped_file_keys))
        self.tree.setUpdatesEnabled(False)
        try:
            self._apply_album_updates(
                completed, skipped_albums, changed_album_keys, refresh_plans=False
            )
            self._sync_checkbox_states(completed, skipped_albums, changed_album_keys)
        finally:
            self.tree.setUpdatesEnabled(True)
        self._update_scan_summary_chips_and_labels(self.result)
        self._update_edit_button()

    def _set_all_files_checked(self, checked: bool):
        if self._scanning or self.result is None:
            return
        keys = self._selectable_file_keys()
        if not keys:
            return
        completed = set(self.result.get("completed_paths", ()))
        if checked:
            self._skipped_file_keys.clear()
        else:
            self._skipped_file_keys.update(keys)
        self._apply_file_selection_updates(completed, set(self._album_rows))

    def _on_check_toggle(self, row: PreviewRow, checked: bool):
        if self._scanning or self.result is None:
            return
        completed = set(self.result.get("completed_paths", ()))
        if row.plan is not None:
            keys = list(row.file_keys)
            affected = {row.plan["key"]}
        elif row.parent is not None and row.parent.plan is not None:
            keys = [row.key]
            affected = {row.parent.plan["key"]}
        else:
            keys = [file_key for child in row.children for file_key in child.file_keys]
            affected = {
                self._path_to_album_key[file_key]
                for file_key in keys if file_key in self._path_to_album_key
            }
        changed = False
        for key in keys:
            if key in completed:
                continue
            if checked:
                if key in self._skipped_file_keys:
                    self._skipped_file_keys.discard(key)
                    changed = True
            else:
                if key not in self._skipped_file_keys:
                    self._skipped_file_keys.add(key)
                    changed = True
        if changed:
            self._apply_file_selection_updates(completed, affected)

    def _build_scan_result_tree(self, result: dict, completed_paths: set[str]):
        root = PreviewRow()
        self._clear_preview_indexes()
        skipped = self._normalize_skipped_selection(result, completed_paths)
        caption_filenames = self._caption_filenames()
        self._plan_index_by_key = {
            getattr(plan_obj, "key", ""): idx
            for idx, plan_obj in enumerate(result.get("plans", ()))
            if getattr(plan_obj, "key", None) is not None
        }
        total_done = total_albums = total_pending_files = total_pending_bytes = total_skipped_albums = total_skipped_files = 0
        for group_idx, group in enumerate(result["groups"]):
            grouped = self.kind != "image" or group.get("date_group")
            top = PreviewRow(["分组", group["label"], "", ""], root) if grouped else root
            self._group_rows.append(top if grouped else None)
            g_done = g_pending = g_albums = g_skipped = 0
            for plan in group["album_plans"]:
                key = plan["key"]
                album_items = plan.get("items", [])
                (
                    completed_count, unfinished, selected_items,
                    excluded_count, pending_bytes, album_excluded,
                ) = self._album_selection(plan, completed_paths, skipped)
                plan["pending_items"] = unfinished
                if not unfinished:
                    skipped.discard(key)
                selected_count = len(selected_items)
                album_delivery = (
                    "已完成"
                    if not unfinished
                    else ("部分完成" if completed_count else "待上传")
                )
                self._album_delivery[key] = album_delivery
                album_status = self._combined_status(album_delivery, album_excluded)
                album_tooltip = f"{album_status}"
                desc = f"{len(album_items)} 个文件 · 已完成 {completed_count} · 待上传 {selected_count}"
                if excluded_count:
                    desc += f" · 已跳过 {excluded_count}"
                album_row = PreviewRow(
                    [
                        album_status,
                        self._album_title(plan),
                        self.services.size_formatter(
                            sum(self._size(item) for item in album_items)
                        ),
                        desc,
                    ],
                    top,
                    plan=plan,
                    delivery_status=album_delivery,
                    excluded=album_excluded,
                )
                album_row.tooltips[0] = album_tooltip
                album_row.tooltips[1] = self._caption_tooltip(plan, caption_filenames)
                self._album_rows[key] = album_row
                self._album_to_group_idx[key] = group_idx
                self._album_plan_by_key[key] = plan
                file_keys = []
                for item in album_items:
                    stable = self._stable(_item_path(item))
                    file_keys.append(stable)
                    self._path_to_album_key[stable] = key
                    self._preview_item_snaps[stable] = self._item_snapshot(item)
                    self._file_delivery[stable] = "已完成" if stable in completed_paths else "待上传"
                album_row.file_keys = tuple(file_keys)
                active_flag = 1 if selected_items else 0
                self._album_metrics[key] = (
                    completed_count,
                    active_flag,
                    selected_count,
                    pending_bytes,
                    excluded_count,
                    1 if album_excluded else 0,
                )
                g_done += completed_count
                g_pending += selected_count
                g_albums += active_flag
                g_skipped += excluded_count
                total_done += completed_count
                if album_excluded:
                    total_skipped_albums += 1
                if unfinished:
                    total_skipped_files += excluded_count
                    if selected_items:
                        total_albums += 1
                        total_pending_files += selected_count
                        total_pending_bytes += pending_bytes
            if not group["album_plans"]:
                g_pending = group["pending"]
            group.update(pending=g_pending, completed=g_done, albums=g_albums)
            self._group_metrics.append([g_done, g_pending, g_albums, g_skipped])
            if top is not root:
                group_desc = (
                    f"{group['label']} · {len(group['items'])} 个 · 已完成 {g_done} · "
                    f"待上传 {g_pending} · {g_albums} 组待上传"
                )
                if g_skipped:
                    group_desc += f" · 已跳过 {g_skipped}"
                top.values[3] = group_desc

        if not result.get("groups"):
            total_done = len(completed_paths)
        self._total_metrics = [
            total_done,
            total_albums,
            total_pending_files,
            total_pending_bytes,
            total_skipped_albums,
            total_skipped_files,
        ]
        if completed_paths:
            result["plans"] = tuple(
                replace(
                    plan_obj,
                    pending_items=tuple(
                        item for item in plan_obj.pending_items if self._stable(item.path) not in completed_paths
                    ),
                )
                for plan_obj in result["plans"]
            )
        result.update(
            completed_paths=sorted(completed_paths),
            completed_files=total_done,
            pending_files=total_pending_files,
            pending_bytes=total_pending_bytes,
            skipped_files=total_skipped_files,
            skipped_albums=total_skipped_albums,
            album_count=total_albums,
            skipped_album_keys=tuple(sorted(skipped)),
            skipped_file_keys=tuple(sorted(self._skipped_file_keys)),
        )
        self._preview_model.set_root(root)
        for column, width in enumerate((148, 240, 96)):
            self.tree.setColumnWidth(column, width)
        self.tree.setColumnWidth(4, 52)
        self._sync_checkbox_states(completed_paths, set(result["skipped_album_keys"]))
        if any(self._group_rows):
            self.tree.expandToDepth(0)
        self._filter_preview()

    def _file_preview_values(self, item, path, status, source_root):
        date_value = None
        if isinstance(item, Mapping):
            date_value = item.get("capture_time")
            if self.kind == "mixed":
                date_value = "图片" if item.get("media_kind") == "image" else "视频"
        date = self._format_date(date_value)
        return (status, date, self.services.size_formatter(self._size(item)), self._display_path(path, source_root))

    def _load_file_rows(self, album):
        source_root = self._preview_source_root
        for key, item in zip(album.file_keys, album.plan["items"]):
            path = _item_path(item)
            delivery = self._file_delivery[key]
            excluded = (album.excluded or key in self._skipped_file_keys) and delivery != "已完成"
            status = self._combined_status(delivery, excluded)
            row = PreviewRow(
                self._file_preview_values(item, path, status, source_root), album,
                delivery_status=delivery, excluded=excluded,
                key=key, checked=not excluded, checkable=delivery != "已完成",
            )
            error = self._file_errors.get(key)
            row.tooltips[0] = f"{error}（本次已排除入队）" if excluded and error else error or status
            row.tooltips[3] = str(path)
            if isinstance(item, Mapping):
                row.tooltips[1] = f"{row.values[1]}\n日期来源：{item.get('date_tag') or '未知'}"
            self._file_rows[key] = row

    def _file_matches(self, album, index, inherited, query, pending_only):
        key = album.file_keys[index]
        delivery = self._file_delivery[key]
        if pending_only and (
            album.excluded or delivery in {"已完成", "已跳过"} or key in self._skipped_file_keys
        ):
            return False
        path = key.casefold()
        return inherited or not query or query in path or query in path.replace("\\", "/")

    def _expand_album(self, index):
        self._preview_model.fetchMore(self._preview_filter.mapToSource(index))

    def _expand_preview(self):
        for album in self._album_rows.values():
            source = self._preview_model.index_for_row(album)
            if self._preview_filter.mapFromSource(source).isValid():
                self._preview_model.fetchMore(source)
        self.tree.expandAll()

    def set_result(self, result: dict, *, caption_limit: int | None = None):
        result = dict(result or {})
        completed_paths = set()
        normalized_completed_paths = []
        for path in result.get("completed_paths", []):
            stable = self._stable(path)
            if stable not in completed_paths:
                completed_paths.add(stable)
                normalized_completed_paths.append(stable)
        result["completed_paths"] = normalized_completed_paths
        self.result = result
        self._skipped_file_keys = {
            self._stable(path) for path in result.get("skipped_file_keys", ())
        }
        result["skipped_file_keys"] = tuple(sorted(self._skipped_file_keys))
        self._scan_cancelled = False
        self._scan_error = None
        self._preview_source_root = Path(result["source_dir"]) if result.get("source_dir") else None
        self.caption_limit = self.services.caption_limit if caption_limit is None else caption_limit
        self.tree.setUpdatesEnabled(False)
        try:
            self._build_scan_result_tree(result, completed_paths)
        finally:
            self.tree.setUpdatesEnabled(True)

        self._update_scan_summary_chips_and_labels(result)
        self._update_edit_button()
        self._sync_preview_empty_state()
        self._update_steps()

    def _matches_preview(self, source_root, target):
        result = self.result
        return bool(
            result
            and not result.get("cancelled")
            and target
            and result.get("target")
            and source_root
            and result.get("source_dir")
            and self._stable(result["source_dir"]) == self._stable(source_root)
            and canonical_target(dict(result["target"])) == canonical_target(dict(target))
        )

    def _derive_album_delivery(self, plan: Mapping[str, Any], completed: set[str]) -> tuple[str, str | None]:
        key = str(plan.get("key", ""))
        issue = self._album_issues.get(key)
        items = plan.get("items", ())
        paths = [self._stable(_item_path(item)) for item in items]
        leaf_errors = [self._file_errors.get(path) for path in paths if self._file_errors.get(path)]
        error = (issue[1] if issue is not None and issue[1] else None) or (leaf_errors[0] if leaf_errors else None)
        if issue is not None and issue[0] == "待核对":
            return "待核对", error
        if not items:
            return "已完成", None
        leaf_states = [self._file_delivery.get(path, "待上传") for path in paths]
        if "待核对" in leaf_states:
            return "待核对", error
        if all(path in completed for path in paths):
            return "已完成", None
        if any(path in completed for path in paths):
            return "部分完成", error
        if "失败" in leaf_states:
            return "失败", error
        if "暂缓" in leaf_states:
            return "暂缓", error
        if "已跳过" in leaf_states and all(state in {"已完成", "已跳过"} for state in leaf_states):
            return "已跳过", error
        return "待上传", None

    def sync_reconciled_album(self, confirmation) -> tuple[bool, str]:
        if self.result is None or self.result.get("cancelled"):
            if isinstance(confirmation, ReconciledAlbum) and not confirmation.syncable:
                return False, confirmation.reason or "旧记录缺少目标或文件快照，已完成持久化对账，请重新扫描目录。"
            return False, ""
        if not isinstance(confirmation, ReconciledAlbum):
            return False, "对账结果格式无效，请重新扫描目录。"
        if not confirmation.syncable:
            return False, confirmation.reason or "旧记录缺少目标、来源目录或完整文件快照，已完成持久化对账，请重新扫描目录。"
        conf_kind = str(confirmation.kind or "").strip().lower()
        if not conf_kind or conf_kind != self.kind:
            return False, ""
        if not confirmation.target or not self.result.get("target"):
            return False, "对账记录缺少 Telegram 目标，已完成持久化对账，请重新扫描目录。"
        if canonical_target(dict(confirmation.target)) != canonical_target(dict(self.result["target"])):
            return False, ""
        if not confirmation.source_root or not self.result.get("source_dir"):
            return False, "对账记录缺少来源目录，已完成持久化对账，请重新扫描目录。"
        if self._stable(confirmation.source_root) != self._stable(self.result["source_dir"]):
            return False, ""

        confirmed_snaps = tuple(
            confirmation.confirmed_snapshots or (confirmation.snapshots if confirmation.sent else ())
        )
        reupload_snaps = tuple(confirmation.reupload_snapshots)
        all_snaps = (*confirmed_snaps, *reupload_snaps)
        if not all_snaps:
            return False, "对账记录缺少完整文件快照，已完成持久化对账，请重新扫描目录。"

        for snapshot in all_snaps:
            stable = self._stable(snapshot.path)
            if stable not in self._preview_item_snaps:
                return False, "对账文件与当前预览列表不匹配，已完成持久化对账，请重新扫描目录。"
            preview_snap = self._preview_item_snaps.get(stable)
            if preview_snap is None or preview_snap != (int(snapshot.size), int(snapshot.mtime_ns)):
                return False, "预览中的文件快照与对账记录不一致，已完成持久化对账，请重新扫描目录。"
            try:
                disk_stat = Path(snapshot.path).stat()
            except OSError:
                return False, "源文件不存在、不可读取或来源目录已断开，已完成持久化对账，请重新扫描目录。"
            if (disk_stat.st_size, disk_stat.st_mtime_ns) != (
                int(snapshot.size),
                int(snapshot.mtime_ns),
            ):
                return False, "文件大小或修改时间已发生变化，已完成持久化对账，请重新扫描目录。"

        completed = set(self.result.get("completed_paths", ()))
        skipped = set(self.result.get("skipped_album_keys", ()))
        touched_albums: set[str] = set()
        if confirmation.album_key and confirmation.album_key in self._album_rows:
            self._album_issues.pop(confirmation.album_key, None)
            touched_albums.add(confirmation.album_key)
        for snapshot in confirmed_snaps:
            stable = self._stable(snapshot.path)
            completed.add(stable)
            self._file_delivery[stable] = "已完成"
            self._file_errors.pop(stable, None)
            album_key = self._path_to_album_key.get(stable)
            if album_key:
                self._album_issues.pop(album_key, None)
                touched_albums.add(album_key)
        for snapshot in reupload_snaps:
            stable = self._stable(snapshot.path)
            if stable in completed:
                self._file_delivery[stable] = "已完成"
            else:
                self._file_delivery[stable] = "待上传"
                self._file_errors.pop(stable, None)
            album_key = self._path_to_album_key.get(stable)
            if album_key:
                self._album_issues.pop(album_key, None)
                touched_albums.add(album_key)

        self.tree.setUpdatesEnabled(False)
        try:
            self._apply_album_updates(
                completed, skipped, touched_albums, refresh_plans=bool(confirmed_snaps),
            )
        finally:
            self.tree.setUpdatesEnabled(True)
        self._update_scan_summary_chips_and_labels(self.result)
        self._update_edit_button()
        return True, ""

    def sync_task_outcomes(self, task):
        if not self._matches_preview(task.source_root, task.target):
            return
        completed = set(self.result.get("completed_paths", ()))
        skipped = set(self.result.get("skipped_album_keys", ()))
        outcomes = task.album_statuses()
        known_confirmed = task.known_confirmed
        task_skipped = task.status is TaskStatus.SKIPPED
        affected_albums: set[str] = set()
        completed_changed = False
        for plan in task.plans:
            outcome = outcomes[plan.key]
            failed = set(outcome.failed_paths)
            deferred = set(outcome.deferred_paths)
            all_matched = True
            matched_any = False
            for item in plan.items:
                path = self._stable(item.path)
                preview_snap = self._preview_item_snaps.get(path)
                if preview_snap != item.snapshot.as_tuple():
                    all_matched = False
                    continue
                matched_any = True
                if path in known_confirmed and (
                    outcome.status is not AlbumStatus.UNKNOWN or outcome.failure_stage != "persistence"
                ):
                    status = "已完成"
                    if path not in completed:
                        completed.add(path)
                        completed_changed = True
                elif outcome.status is AlbumStatus.UNKNOWN:
                    status = "已完成" if (path in completed and outcome.failure_stage != "persistence") else "待核对"
                elif outcome.status is AlbumStatus.SKIPPED or task_skipped:
                    status = "已跳过"
                elif path in failed or (outcome.status is AlbumStatus.FAILED and not failed and not deferred):
                    status = "失败"
                elif path in deferred:
                    status = "暂缓"
                else:
                    continue
                self._file_delivery[path] = status
                if outcome.error and status != "已完成":
                    self._file_errors[path] = outcome.error
                else:
                    self._file_errors.pop(path, None)
                album_key = self._path_to_album_key.get(path)
                if album_key:
                    affected_albums.add(album_key)
            if plan.key in self._album_rows:
                if matched_any and all_matched and outcome.status is AlbumStatus.UNKNOWN:
                    self._album_issues[plan.key] = ("待核对", outcome.error or "请先在未确认上传核对")
                    affected_albums.add(plan.key)
                elif self._album_issues.pop(plan.key, None) is not None:
                    affected_albums.add(plan.key)

        if not affected_albums:
            return
        self.tree.setUpdatesEnabled(False)
        try:
            self._apply_album_updates(
                completed, skipped, affected_albums, refresh_plans=completed_changed,
            )
        finally:
            self.tree.setUpdatesEnabled(True)
        self._update_scan_summary_chips_and_labels(self.result)
        self._update_edit_button()

    def _apply_album_updates(
        self,
        completed: set[str],
        skipped: set[str],
        album_keys: set[str],
        *,
        refresh_plans: bool = False,
    ):
        result = self.result
        self._skipped_file_keys -= completed
        skipped = self._derive_skipped_albums(completed)
        self.draft_revision += 1
        touched_groups: set[int] = set()
        touched_plan_indices: list[int] = []
        touched_album_rows: list[PreviewRow] = []
        caption_filenames = self._caption_filenames()

        for key in album_keys:
            plan = self._album_plan_by_key.get(key)
            row = self._album_rows.get(key)
            g_idx = self._album_to_group_idx.get(key)
            if plan is None or row is None or g_idx is None:
                continue
            touched_groups.add(g_idx)
            touched_album_rows.append(row)
            items = plan["items"]
            done, pending, selected_items, excluded_count, selected_bytes, excluded = (
                self._album_selection(plan, completed, skipped)
            )
            plan["pending_items"] = pending
            if not pending:
                skipped.discard(key)
            selected_count = len(selected_items)

            for item in items:
                path = self._stable(_item_path(item))
                is_done = path in completed
                if is_done:
                    leaf_delivery = "已完成"
                    leaf_error = "已完成"
                    self._file_delivery[path] = leaf_delivery
                    self._file_errors.pop(path, None)
                else:
                    leaf_delivery = self._file_delivery.get(path, "待上传")
                    leaf_error = self._file_errors.get(path)
                leaf_excluded = not is_done and (excluded or path in self._skipped_file_keys)
                display_leaf = self._combined_status(leaf_delivery, leaf_excluded)
                leaf_tooltip = (
                    f"{leaf_error}（本次已排除入队）"
                    if leaf_excluded and leaf_error
                    else (leaf_error or display_leaf)
                )
                file_row = self._file_rows.get(path)
                if file_row is None:
                    continue
                self._preview_model.update_row(
                    file_row,
                    text={0: display_leaf},
                    tooltips={0: leaf_tooltip},
                    delivery_status=leaf_delivery,
                    excluded=leaf_excluded,
                    checked=not leaf_excluded,
                    checkable=not is_done,
                )

            album_delivery, derived_err = self._derive_album_delivery(plan, completed)
            self._album_delivery[key] = album_delivery
            if derived_err:
                self._album_errors[key] = derived_err
            else:
                self._album_errors.pop(key, None)
            display_album = self._combined_status(album_delivery, excluded)
            album_error = self._album_errors.get(key)
            album_tooltip = (
                f"{album_error}（本次已排除入队）"
                if excluded and album_error
                else (album_error or display_album)
            )
            desc = f"{len(items)} 个文件 · 已完成 {done} · 待上传 {selected_count}"
            if excluded_count:
                desc += f" · 已跳过 {excluded_count}"
            self._preview_model.update_row(
                row,
                text={0: display_album, 3: desc},
                tooltips={0: album_tooltip, 1: self._caption_tooltip(plan, caption_filenames)},
                delivery_status=album_delivery,
                excluded=excluded,
            )

            (
                old_done, old_active, old_pending, old_bytes, old_skipped, old_album_excluded,
            ) = self._album_metrics[key]
            active_flag = 1 if selected_items else 0
            self._album_metrics[key] = (
                done, active_flag, selected_count, selected_bytes, excluded_count,
                1 if excluded else 0,
            )

            gm = self._group_metrics[g_idx]
            gm[0] += done - old_done
            gm[1] += selected_count - old_pending
            gm[2] += active_flag - old_active
            gm[3] += excluded_count - old_skipped

            tm = self._total_metrics
            tm[0] += done - old_done
            tm[1] += active_flag - old_active
            tm[2] += selected_count - old_pending
            tm[3] += selected_bytes - old_bytes
            tm[4] += (1 if excluded else 0) - old_album_excluded
            tm[5] += excluded_count - old_skipped

            if refresh_plans:
                plan_idx = self._plan_index_by_key.get(key)
                if plan_idx is not None:
                    touched_plan_indices.append(plan_idx)

        groups = result["groups"]
        for g_idx in touched_groups:
            group = groups[g_idx]
            g_done, g_pending, g_albums, g_skipped = self._group_metrics[g_idx]
            group.update(pending=g_pending, completed=g_done, albums=g_albums)
            group_row = self._group_rows[g_idx]
            if group_row is not None:
                label = group["label"]
                group_desc = (
                    f"{label} · {len(group['items'])} 个 · 已完成 {g_done} · "
                    f"待上传 {g_pending} · {g_albums} 组待上传"
                )
                if g_skipped:
                    group_desc += f" · 已跳过 {g_skipped}"
                self._preview_model.update_row(group_row, text={3: group_desc})

        if touched_plan_indices:
            plans_list = list(result["plans"])
            for plan_idx in touched_plan_indices:
                plan_obj = plans_list[plan_idx]
                plans_list[plan_idx] = replace(
                    plan_obj,
                    pending_items=tuple(
                        item for item in plan_obj.pending_items if self._stable(item.path) not in completed
                    ),
                )
            result["plans"] = tuple(plans_list)

        tm = self._total_metrics
        result.update(
            completed_paths=sorted(completed) if refresh_plans else result["completed_paths"],
            completed_files=tm[0],
            album_count=tm[1],
            pending_files=tm[2],
            pending_bytes=tm[3],
            skipped_albums=tm[4],
            skipped_files=tm[5],
            skipped_album_keys=tuple(sorted(skipped)),
            skipped_file_keys=tuple(sorted(self._skipped_file_keys)),
        )
        self._filter_preview(updated_album_rows=touched_album_rows)

    def _album_fully_skipped(self, plan: Mapping[str, Any], completed: set[str]) -> bool:
        pending = self._unfinished_items(plan, completed)
        return bool(pending) and all(
            self._stable(_item_path(item)) in self._skipped_file_keys for item in pending
        )

    def _toggle_album_skip(self, index):
        """Internal helper (no UI entry point): flip all pending files of an Album."""
        item = self._album_row(index)
        if item is None or self._scanning or self.result is None:
            return
        plan = item.plan
        key = plan["key"]
        completed = set(self.result.get("completed_paths", ()))
        pending = self._unfinished_items(plan, completed)
        if not pending:
            return
        restore = self._album_fully_skipped(plan, completed)
        for entry in pending:
            stable = self._stable(_item_path(entry))
            if restore:
                self._skipped_file_keys.discard(stable)
            else:
                self._skipped_file_keys.add(stable)
        self._apply_file_selection_updates(completed, {key})

    @staticmethod
    def _format_date(value) -> str:
        if value is None:
            return "—"
        formatter = getattr(value, "strftime", None)
        if callable(formatter):
            return formatter("%Y-%m-%d %H:%M:%S")
        return str(value)

    def set_cancelled(self, result: dict | None = None):
        self.result = result
        self._skipped_file_keys.clear()
        self._scan_cancelled = True
        self._scan_error = None
        self._clear_preview_rows()
        self.chip_files.setText("—")
        self.chip_bytes.setText("—")
        self.chip_done.setText("—")
        self.chip_pending.setText("—")
        self.chip_albums.setText("—")
        self.summary_label.setText("扫描已取消；请重新扫描以获取完整列表")
        self.status_label.setText("扫描已取消")
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self._update_edit_button()
        self._sync_preview_empty_state()
        self._update_steps()

    def _selected_leaf_path(self, index) -> str:
        if not index.isValid():
            return ""
        row = self._preview_model.row(self._preview_filter.mapToSource(index))
        if row.plan is not None or not row.parent or row.parent.plan is None:
            return ""
        return str(row.tooltips.get(3) or "")

    def _show_tree_context_menu(self, pos):
        index = self.tree.indexAt(pos)
        album_item = self._album_row(index)
        if self._scanning or album_item is None:
            return
        index = QPersistentModelIndex(index)
        menu = QMenu(self)
        edit_action = menu.addAction("编辑标题")
        leaf_path = self._selected_leaf_path(QModelIndex(index))
        open_action = copy_action = None
        if leaf_path:
            menu.addSeparator()
            open_action = menu.addAction("打开所在目录")
            open_action.setEnabled(existing_directory_for(leaf_path) is not None)
            copy_action = menu.addAction("复制文件路径")
        action = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if action == edit_action:
            self._edit_album(QModelIndex(index))
        elif open_action is not None and action == open_action:
            open_in_file_manager(leaf_path)
        elif copy_action is not None and action == copy_action:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(leaf_path)

    def _album_row(self, index):
        if not index.isValid():
            return None
        row = self._preview_model.row(self._preview_filter.mapToSource(index))
        album = row if row.plan is not None else row.parent
        return album if album is not None and album.plan is not None else None

    def _edit_album(self, index):
        item = self._album_row(index)
        if item is None or self._scanning:
            return
        plan = item.plan
        current = plan.get("caption") or {}
        base_label = str(current.get("base_label", ""))
        custom_text = str(current.get("custom_text", ""))
        prefix = self.kind.upper()
        separator = str(self._cfg(f"{prefix}_ALBUM_CAPTION_SEPARATOR", " · "))
        base_key = "IMAGE_ALBUM_NUMBERING" if self.kind == "image" else f"{prefix}_CAPTION_INCLUDE_GROUP_TITLE"
        include_base = bool(self._cfg(base_key, True))
        caption_filenames = self._caption_filenames()

        dialog = CaptionEditDialog(
            base_label=base_label,
            custom_text=custom_text,
            separator=separator,
            items=plan.get("pending_items", []),
            kind=self.kind,
            caption_limit=self.caption_limit,
            include_filenames=caption_filenames[0],
            include_filename_numbers=caption_filenames[1],
            include_base=include_base,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._commit_caption(item, dialog.base_text, dialog.custom_text)

    def _caption_context(self):
        prefix = self.kind.upper()
        separator = str(self._cfg(f"{prefix}_ALBUM_CAPTION_SEPARATOR", " · "))
        base_key = "IMAGE_ALBUM_NUMBERING" if self.kind == "image" else f"{prefix}_CAPTION_INCLUDE_GROUP_TITLE"
        include_base = bool(self._cfg(base_key, True))
        return separator, include_base, self._caption_filenames()

    def _commit_caption(self, item, new_base: str, new_custom: str) -> bool:
        """Persist a base/custom caption edit and refresh the preview row."""
        plan = item.plan
        separator, include_base, caption_filenames = self._caption_context()
        caption = self.services.compose_caption(new_base if include_base else "", new_custom, separator)
        try:
            rendered = self.services.render_caption(
                caption, plan.get("pending_items", ()), *caption_filenames,
                account_limit=self.caption_limit,
            )
        except CaptionLimitError as exc:
            self.status_label.setText(f"标题未保存：{exc}")
            QMessageBox.warning(self, "标题过长", str(exc))
            return False
        try:
            store = self.services.caption_store_factory(self.kind)
            store.set(plan["key"], base_label=new_base, custom_text=new_custom)
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "标题保存失败", str(exc))
            return False
        if self.result is not None:
            self.draft_revision += 1
            self.result.setdefault("caption_overrides", {})[plan["key"]] = caption
        plan["caption"] = {
            "text": caption,
            "base_label": new_base,
            "custom_text": new_custom,
        }
        self._preview_model.update_row(item, text={1: self._album_title(plan)},
                                       tooltips={1: rendered or "无标题"})
        self._filter_preview(updated_album_rows=[item])
        return True

    def _update_edit_button(self):
        album_item = self._album_row(self.tree.currentIndex())
        self.edit_caption_button.setEnabled(not self._scanning and album_item is not None)

    def _album_title(self, plan: dict) -> str:
        caption = plan.get("caption", {}) or {}
        text = str(caption.get("base_label") or caption.get("text") or "").strip()
        num = plan.get("number")
        if text and num is not None:
            return f"第 {num} 组 · {text}"
        if num is not None:
            return f"第 {num} 组"
        return text or "未命名"

    def _scan_button_clicked(self):
        if self._scanning:
            self.scan_cancel_requested.emit(self.kind)
        elif self._selected_files:
            self.files_selected.emit(self.kind, list(self._selected_files))
        else:
            self.scan_requested.emit(self.kind)

    def _filter_preview(self, *, updated_album_rows: list[PreviewRow] | None = None):
        query = self.search_edit.text().strip().casefold()
        pending_only = self.pending_only.isChecked()
        if updated_album_rows is not None:
            self._preview_filter.update_album_rows(updated_album_rows, query, pending_only)
        else:
            self._preview_filter.set_filters(query, pending_only)
            if query and any(self._group_rows):
                self.tree.expandToDepth(0)
        self._sync_preview_empty_state()

    def _clear_preview_rows(self):
        self._preview_model.set_root()
        self._clear_preview_indexes()
        self._filter_preview()

    def clear_scan_result(self):
        self.result = None
        self._skipped_file_keys.clear()
        self.draft_revision = 0
        self._scan_cancelled = False
        self._scan_error = None
        self._clear_preview_rows()
        self.chip_files.setText("—")
        self.chip_bytes.setText("—")
        self.chip_done.setText("—")
        self.chip_pending.setText("—")
        self.chip_albums.setText("—")
        self.summary_label.setText("尚未扫描")
        self.status_label.setText("准备扫描")
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self._update_edit_button()
        self._sync_preview_empty_state()
        self._update_steps()

    def set_running(self, active: bool):
        self._running = active
        self.reset_state_button.setEnabled(not active and not self._scanning)
        self._update_steps()

    def set_queue_immediate(self, immediate: bool):
        self.start_button.setText("加入上传队列")
        self.start_button.setToolTip(
            "加入队列，按队列顺序自动上传" if immediate else "加入队列，等待当前任务结束后按序上传"
        )

    def refresh_theme(self):
        """Re-apply dynamic status styles when theme is toggled."""
        self.browse_button.setIcon(get_svg_icon("folder", size=12))
        self.files_button.setIcon(
            get_svg_icon(self.kind if self.kind in {"image", "video", "mixed"} else "folder", 12, 12)
        )
        self.edit_caption_button.setIcon(get_svg_icon("edit", 12, 12))
        self.edit_params_button.setIcon(get_svg_icon("sliders", 12, 12))
        self._refresh_scan_action()
        self._search_action.setIcon(get_svg_icon("search", 13, 13))
        self.preview_empty.refresh_theme()
        self.tree.viewport().update()
        self._apply_group_title_font()


class VideoPage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, preferences=None, parent=None):
        super().__init__("video", services=services, preferences=preferences, parent=parent)


class ImagePage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, preferences=None, parent=None):
        super().__init__("image", services=services, preferences=preferences, parent=parent)


class MixedPage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, preferences=None, parent=None):
        super().__init__("mixed", services=services, preferences=preferences, parent=parent)


class UploadHubPage(QWidget):
    """Container hosting Video, Image and Mixed upload workbenches under a segmented selector."""

    def __init__(
        self,
        video_page: UploadPage,
        image_page: UploadPage,
        mixed_page: UploadPage,
        parent=None,
    ):
        super().__init__(parent)
        self.video_page = video_page
        self.image_page = image_page
        self.mixed_page = mixed_page
        self.pages = {
            "video": video_page,
            "image": image_page,
            "mixed": mixed_page,
        }

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = PageHeader("工作区", "媒体上传")
        self.header.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["xs"])
        seg_frame = QFrame()
        seg_frame.setObjectName("segmentedFrame")
        seg_layout = QHBoxLayout(seg_frame)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)

        self.buttons: dict[str, QPushButton] = {}
        for kind, label in (
            ("video", "视频上传"),
            ("image", "图片上传"),
            ("mixed", "混合上传"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("segmentedButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=kind: self.set_current_kind(k))
            seg_layout.addWidget(btn)
            self.buttons[kind] = btn

        self.header.actions.addWidget(seg_frame)
        layout.addWidget(self.header)

        self.stack = QStackedWidget()
        for page in self.pages.values():
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)

        self.set_current_kind("video")

    def set_current_kind(self, kind: str):
        if kind not in self.pages:
            return
        idx = {"video": 0, "image": 1, "mixed": 2}[kind]
        self.header.set_subtitle({
            "video": "按拍摄月份或指定数量分组，可自动提取封面。",
            "image": "按文件名、修改时间或拍摄时间排序，可按天或按月分组。",
            "mixed": "按子文件夹分组，保留照片和视频的排列顺序。",
        }[kind])
        self.stack.setCurrentIndex(idx)
        for k, btn in self.buttons.items():
            active = (k == kind)
            btn.setChecked(active)
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def current_kind(self) -> str:
        idx = self.stack.currentIndex()
        return ("video", "image", "mixed")[idx]

    def refresh_theme(self):
        for p in self.pages.values():
            p.refresh_theme()


__all__ = [
    "ImagePage",
    "MixedPage",
    "UploadHubPage",
    "UploadPage",
    "UploadPageServices",
    "VideoPage",
]
