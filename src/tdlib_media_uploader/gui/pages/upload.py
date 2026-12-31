# -*- coding: utf-8 -*-
"""Modern package-owned media upload page shared by the three media routes."""

from __future__ import annotations

from ...i18n import tr, label as L

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.caption_dialog import CaptionEditDialog
from ...telegram.rich_text import parse_caption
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
from ..icons import get_svg_icon
from ..theme import SPACE, THEME
from ..config_service import get_cfg as _config_getter, target_for as _target_getter
from ..models import item_size as _item_size
from ..preview_tree import PreviewRow, PreviewTreeFilter, PreviewTreeModel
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


class ProfileSelector(QComboBox):
    opening = Signal()

    def showPopup(self):
        self.opening.emit()
        super().showPopup()


class UploadPage(QWidget):
    """Modern workbench for media scanning, preview filtering, captioning and upload dispatch."""

    start_requested = Signal(str)
    path_selected = Signal(str, str)
    files_requested = Signal(str, object)
    scan_requested = Signal(str)
    scan_cancel_requested = Signal(str)
    reset_state_requested = Signal(str)
    edit_target_requested = Signal(str)
    edit_parameters_requested = Signal(str)

    def __init__(self, kind: str, *, services: UploadPageServices | None = None, parent=None):
        super().__init__(parent)
        self.services = services or UploadPageServices()
        self.kind = self.services.require_kind(kind)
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
        self._album_metrics: dict[str, tuple[int, int, int, int, int]] = {}
        self._group_metrics: list[list[int]] = []
        self._total_metrics: list[int] = [0, 0, 0, 0, 0, 0]
        accent = self.services.kind_label(self.kind)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll, 1)
        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACE["xl"], 0, SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["md"])

        # 1. Source & target
        from ...i18n import label as L
        st_card = Panel(L("① 来源与目标   →   ② 扫描预览   →   ③ 确认入队", "① Source & target   →   ② Preview   →   ③ Queue"))
        self.quick_profile = ProfileSelector()
        self.quick_profile.setMaximumWidth(145)
        self.quick_profile.setPlaceholderText(tr("参数方案"))
        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.setSpacing(SPACE["xs"])
        source_lbl = QLabel(tr("媒体来源"))
        source_lbl.setObjectName("mutedLabel")
        source_lbl.setFixedWidth(72)
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(tr("输入或粘贴媒体目录路径，按 Enter 保存；也可点击右侧浏览选择…"))
        self.source_edit.editingFinished.connect(self._commit_source)

        self.browse_button = browse = QPushButton(tr("选择目录"))
        browse.setObjectName("secondaryButton")
        browse.setIcon(get_svg_icon("folder", 14, 14))
        browse.clicked.connect(self._browse)

        source_row.addWidget(source_lbl)
        source_row.addWidget(self.source_edit, 1)
        source_row.addWidget(browse)
        self.files_button = QPushButton(L("选择文件", "Pick files"))
        self.files_button.clicked.connect(self._pick_files)
        source_row.addWidget(self.files_button)
        self.filter_button = QPushButton(L("筛选文件", "Filter files"))
        self.filter_button.setEnabled(False)
        self.filter_button.clicked.connect(self._select_files)
        source_row.addWidget(self.filter_button)
        self.setAcceptDrops(True)
        st_card.body.addLayout(source_row)
        self.selection_note = QLabel()
        self.selection_note.setTextFormat(Qt.PlainText)
        self.selection_note.setWordWrap(True)
        self.selection_note.hide()
        st_card.body.addWidget(self.selection_note)

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(SPACE["xs"])
        target_lbl = QLabel(tr("上传目标"))
        target_lbl.setObjectName("mutedLabel")
        target_lbl.setFixedWidth(72)

        self.chat_label = ElidedLabel(tr("未配置"))
        self.chat_label.setObjectName("valueLabel")
        self.chat_label.setTextFormat(Qt.TextFormat.PlainText)

        self.topic_tag = QLabel(tr("话题"))
        self.topic_tag.setObjectName("mutedLabel")
        self.topic_label = ElidedLabel(tr("未配置"))
        self.topic_label.setObjectName("valueLabel")
        self.topic_label.setTextFormat(Qt.TextFormat.PlainText)

        edit_target = QPushButton(tr("修改目标"))
        edit_target.setObjectName("secondaryButton")
        edit_target.clicked.connect(lambda: self.edit_target_requested.emit(self.kind))

        self.edit_params_button = QPushButton(tr("上传参数"))
        self.edit_params_button.setObjectName("secondaryButton")
        self.edit_params_button.setIcon(get_svg_icon("sliders", 14, 14))
        self.edit_params_button.setToolTip(tr('跳转至设置页面调整{0}分卷规则与高级参数').format(accent))
        self.edit_params_button.clicked.connect(lambda: self.edit_parameters_requested.emit(self.kind))

        target_row.addWidget(target_lbl)
        target_row.addWidget(self.chat_label, 2)
        target_row.addSpacing(SPACE["xs"])
        target_row.addWidget(self.topic_tag)
        target_row.addWidget(self.topic_label, 2)
        target_row.addWidget(self.quick_profile)
        target_row.addWidget(edit_target)
        target_row.addWidget(self.edit_params_button)
        st_card.body.addLayout(target_row)

        self.target_ids_label = ElidedLabel()
        self.target_ids_label.setObjectName("monoLabel")
        self.target_ids_label.setContentsMargins(target_lbl.width() + SPACE["xs"], 0, 0, 0)
        st_card.body.addWidget(self.target_ids_label)
        layout.addWidget(st_card)

        # 2. Scan metrics -- a plain row of readouts, no wrapper card.
        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(SPACE["xs"])
        self.chip_files = self._make_metric(chips_row, tr("文件总数"))
        self.chip_bytes = self._make_metric(chips_row, tr("数据总量"))
        self.chip_done = self._make_metric(chips_row, tr("已完成"))
        self.chip_pending = self._make_metric(chips_row, tr("待上传"))
        self.chip_albums = self._make_metric(chips_row, tr("Album 媒体组"))
        layout.addLayout(chips_row)

        # 3. Preview
        preview_container = Panel(tr("预览"))
        expand_btn = QPushButton(tr("展开全部"))
        expand_btn.setObjectName("ghostButton")
        expand_btn.setObjectName("compactButton")
        collapse_btn = QPushButton(tr("收起全部"))
        collapse_btn.setObjectName("compactButton")
        preview_container.add_header_widget(expand_btn)
        preview_container.add_header_widget(collapse_btn)

        filters = QHBoxLayout()
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(SPACE["xs"])

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("搜索文件名、路径或标题…"))
        self.search_edit.setClearButtonEnabled(True)
        self._search_action = self.search_edit.addAction(
            get_svg_icon("search", 15, 15), QLineEdit.ActionPosition.LeadingPosition
        )

        self.pending_only = QCheckBox(tr("只看待上传"))

        self.edit_caption_button = QPushButton(tr("编辑标题"), self)
        self.edit_caption_button.setObjectName("secondaryButton")
        self.edit_caption_button.setIcon(get_svg_icon("edit", 14, 14))
        self.edit_caption_button.setToolTip(tr("编辑所选媒体组标题，也可双击媒体组"))
        self.edit_caption_button.setEnabled(False)
        self.edit_caption_button.setVisible(True)
        self.edit_caption_button.clicked.connect(lambda: self._edit_album(self.tree.currentIndex()))

        self.toggle_skip_button = QPushButton(tr("跳过该组"), self)
        self.toggle_skip_button.setObjectName("secondaryButton")
        self.toggle_skip_button.setToolTip(tr("在加入队列前跳过或恢复当前选中的 Album"))
        self.toggle_skip_button.setEnabled(False)
        self.toggle_skip_button.clicked.connect(lambda: self._toggle_album_skip(self.tree.currentIndex()))

        filters.addWidget(self.search_edit, 1)
        filters.addWidget(self.pending_only)
        filters.addWidget(self.edit_caption_button)
        filters.addWidget(self.toggle_skip_button)
        preview_container.body.addLayout(filters)

        self.tree = QTreeView()
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self._preview_model = PreviewTreeModel(self._load_file_rows, self.tree)
        self._preview_filter = PreviewTreeFilter(self._preview_model, self._file_matches, self.tree)
        self.tree.setModel(self._preview_filter)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setMinimumHeight(150)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_context_menu)
        self.tree.doubleClicked.connect(self._edit_album)
        self.tree.expanded.connect(self._expand_album)
        self.tree.selectionModel().currentChanged.connect(self._update_edit_button)

        self.preview_empty = EmptyState(
            "search",
            tr("尚未扫描目录"),
            tr("选择来源目录后点击“扫描目录”，这里会列出分组、文件与待上传状态。"),
        )

        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.preview_empty)
        self.preview_stack.addWidget(self.tree)
        preview_container.body.addWidget(self.preview_stack, 1)

        expand_btn.clicked.connect(self._expand_preview)
        collapse_btn.clicked.connect(self.tree.collapseAll)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(180)
        self.search_timer.timeout.connect(self._filter_preview)
        self.search_edit.textChanged.connect(lambda: self.search_timer.start())
        self.pending_only.toggled.connect(self._filter_preview)

        self.summary_label = ElidedLabel(tr("尚未扫描目录"))
        self.summary_label.setObjectName("mutedLabel")
        preview_container.body.addWidget(self.summary_label)
        layout.addWidget(preview_container, 1)

        # 4. Action & status bar
        bottom = QHBoxLayout()
        bottom.setContentsMargins(SPACE["xl"], SPACE["sm"], SPACE["xl"], SPACE["md"])
        bottom.setSpacing(SPACE["xs"])

        self.reset_state_button = QPushButton(tr("重置断点"))
        self.reset_state_button.setObjectName("dangerGhostButton")
        self.reset_state_button.setToolTip(tr('重置当前目录和 Telegram 目标的{0}上传断点').format(accent))
        self.reset_state_button.clicked.connect(lambda: self.reset_state_requested.emit(self.kind))

        self.status_label = ElidedLabel(tr("就绪"))
        self.status_label.setObjectName("valueLabel")

        self.scan_button = QPushButton(tr("扫描目录"))
        self.scan_button.setObjectName("scanButton")
        self.scan_button.clicked.connect(self._scan_button_clicked)

        self.start_button = QPushButton(tr("加入上传队列"))
        self.start_button.setObjectName("primaryButton")
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self.start_button.clicked.connect(lambda: self.start_requested.emit(self.kind))

        bottom.addWidget(self.reset_state_button)
        bottom.addWidget(self.status_label, 1)
        bottom.addWidget(self.scan_button)
        bottom.addWidget(self.start_button)
        outer.addWidget(Hairline())
        outer.addLayout(bottom)

        self.refresh_config()
        self._sync_preview_empty_state()

    @staticmethod
    def _make_metric(row: QHBoxLayout, label: str) -> QLabel:
        tile = MetricTile(label)
        row.addWidget(tile, 1)
        return tile.value

    def _sync_preview_empty_state(self):
        if self._preview_filter.rowCount():
            if self.preview_stack.currentWidget() is not self.tree:
                self.preview_stack.setCurrentWidget(self.tree)
            return
        if self._scanning:
            title, hint = tr("正在扫描目录"), tr("扫描完成后，这里会显示媒体和待上传状态。")
        elif self._scan_error is not None:
            title, hint = tr("读取目录失败"), self._scan_error
        elif self._scan_cancelled:
            title, hint = tr("扫描已取消"), tr("重新扫描以获取完整的媒体列表。")
        elif self.result is None:
            title, hint = tr("尚未扫描目录"), tr("选择来源目录后点击“扫描目录”。")
        elif not self._preview_model.rowCount():
            warning = self.result.get("warning")
            if self.result.get("scan_errors"):
                title, hint = tr("部分项目读取失败，未生成预览"), warning or tr("检查来源目录的访问权限后重新扫描。")
            else:
                title, hint = tr("扫描完成，未找到可预览的媒体"), warning or tr("检查来源目录和当前媒体类型。")
        else:
            title, hint = tr("没有符合筛选条件的媒体"), tr("清除搜索内容或取消“只看待上传”。")
        self.preview_empty.set_text(title, hint)
        self.preview_stack.setCurrentWidget(self.preview_empty)


    def set_target_label_provider(
        self,
        provider: Callable[[Mapping[str, Any]], Mapping[str, str]] | None,
    ):
        self._target_label_provider = provider
        self.refresh_target_label()

    def refresh_target_label(self):
        target = dict(self.services.target_getter(self.kind) or {})
        mode = str(target.get("target_mode", "forum_topic"))
        target_name = tr("频道") if mode == "channel" else tr("群组")
        chat_id = str(target.get("chat_id", tr("未配置")))
        topic_id = str(target.get("forum_topic_id", tr("未配置")))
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

    def _pick_files(self):
        files, _ = self.services.file_dialog_class.getOpenFileNames(
            self, L("选择媒体文件", "Choose media files"), self.source_edit.text())
        if files:
            self.files_requested.emit(self.kind, files)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self._scanning and urls and all(url.isLocalFile() for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event):
        files = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if self._scanning or not files:
            return
        if len(files) == 1 and files[0].is_dir():
            self.path_selected.emit(self.kind, str(files[0]))
        elif len({p.parent for p in files}) == 1 and all(p.is_file() for p in files):
            self.files_requested.emit(self.kind, files)
        else:
            self.status_label.setText(L("请选择同一目录下的文件", "Choose files from one directory"))
            return
        event.acceptProposedAction()

    def _select_files(self):
        from ..dialogs.file_selection import select_files
        current = self.result
        if not current or self._scanning or self._running:
            return
        revision = self.draft_revision
        result = select_files(self, current, _item_path)
        if result is None or self.result is not current or revision != self.draft_revision:
            return
        # A filter rebuilds the tree but must not reset delivery evidence.
        state = current.get("_delivery_state", ({}, {}, {}))
        for saved, live, visible in (
            (state[0], self._file_delivery, self._path_to_album_key),
            (state[1], self._file_errors, self._path_to_album_key),
            (state[2], self._album_issues, self._album_rows),
        ):
            for key in visible:
                saved.pop(key, None)
            saved.update(live)
        result["_delivery_state"] = state
        self.set_result(result, caption_limit=self.caption_limit)
        self._file_delivery.update(state[0])
        self._file_errors.update(state[1])
        self._album_issues.update(state[2])
        self._apply_album_updates(set(result["completed_paths"]), set(result["skipped_album_keys"]),
                                  set(self._album_rows))
        self._update_scan_summary_chips_and_labels(self.result)
        if n := len(result["excluded_paths"]):
            self.filter_button.setText(L("已排除 ", "Excluded ") + str(n))

    def _browse(self):
        path = self.services.file_dialog_class.getExistingDirectory(
            self,
            tr("选择媒体来源目录"),
            self.source_edit.text() or str(self.services.project_dir),
        )
        if path:
            self.source_edit.setText(path)
            self.path_selected.emit(self.kind, path)

    def _commit_source(self):
        path = self.source_edit.text().strip()
        saved = str(self._cfg(self.services.path_keys[self.kind], ""))
        if path != saved:
            self.path_selected.emit(self.kind, path)

    def set_scanning(self, active: bool):
        self._scanning = active
        self.files_button.setEnabled(not active)
        self.scan_button.setText(tr("停止扫描") if active else tr("扫描目录"))
        self._refresh_scan_action()
        self.reset_state_button.setEnabled(not active and not self._running)
        if active:
            self.clear_scan_result()
            self.status_label.setText(tr("正在扫描目录…"))
        self._update_edit_button()
        self._sync_preview_empty_state()

    def set_scan_failed(self, message: str):
        self.set_scanning(False)
        self.clear_scan_result()
        self._scan_error = message or tr("扫描线程没有返回结果")
        self.summary_label.setText(tr("扫描失败"))
        self.status_label.setText(self._scan_error)
        self._sync_preview_empty_state()

    @staticmethod
    def _combined_status(delivery_status: str, excluded: bool) -> str:
        if excluded and delivery_status not in {tr("已完成"), tr("已跳过")}:
            return tr('{0} · 已排除').format(delivery_status)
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
                draft = plan.get("caption") or {}
                caption = parse_caption(caption, draft.get("custom_text", ""), draft.get("mode", "plain"))["text"]
                caption = self.services.render_caption(caption, pending, *filenames, account_limit=self.caption_limit)
            except CaptionLimitError as exc:
                return str(exc)
        return caption or tr("无标题")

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

        self.chip_files.setText(tr('{0} 个').format(total_files))
        self.chip_bytes.setText(self.services.size_formatter(total_bytes))
        self.chip_done.setText(tr('{0} 个').format(completed_files))
        self.chip_pending.setText(
            tr('{0} 个（跳过 {1}）').format(pending_files, skipped_files) if skipped_files else tr('{0} 个').format(pending_files)
        )
        self.chip_albums.setText(
            tr('{0} 组（跳过 {1}）').format(album_count, skipped_albums) if skipped_albums else tr('{0} 组').format(album_count)
        )

        summary_text = (
            tr('共 {0} 个 · {1} · 已完成 {2} · 待上传 {3}（{4}） · {5} 组待上传').format(total_files, self.services.size_formatter(total_bytes), completed_files, pending_files, self.services.size_formatter(pending_bytes), album_count)
        )
        if skipped_albums or skipped_files:
            summary_text += tr(' · 已跳过 {0} 组（{1} 个文件）').format(skipped_albums, skipped_files)
        if result.get("missing"):
            summary_text += tr(' · 缺失日期 {0}').format(len(result['missing']))
        if result.get("scan_skipped_files"):
            summary_text += tr(' · 扫描跳过超限 {0} 个').format(result['scan_skipped_files'])
        if result.get("scan_compress_files"):
            summary_text += tr(' · 上传时压缩 {0} 个').format(result['scan_compress_files'])
        self.summary_label.setText(summary_text)

        unknown_albums = sum(1 for status in self._album_delivery.values() if status == tr("待核对"))
        if total_files == 0:
            self.status_label.setText(result.get("warning") or tr("未找到可上传媒体，请检查目录或文件格式"))
        elif unknown_albums:
            extra = tr('（已排除 {0} 组）').format(skipped_albums) if skipped_albums else ""
            self.status_label.setText(
                tr('存在待核对记录（{0} 组{1}），请先在“未确认上传”核对保护记录').format(unknown_albums, extra)
            )
        elif result.get("warning"):
            self.status_label.setText(result["warning"])
        elif pending_files == 0 and skipped_files == 0:
            self.status_label.setText(tr("全部项目已上传"))
        elif pending_files == 0 and skipped_files > 0:
            self.status_label.setText(tr("所有待上传 Album 已跳过"))
        elif skipped_albums > 0:
            self.status_label.setText(
                tr('待上传 {0} 个（{1} 组），已跳过 {2} 个（{3} 组）').format(pending_files, album_count, skipped_files, skipped_albums)
            )
        else:
            self.status_label.setText(tr("扫描完成，可加入上传队列"))
        self.start_button.setEnabled(
            bool(
                pending_files
                and not result.get("cancelled")
            )
        )
        self._refresh_scan_action()

    def _refresh_scan_action(self):
        """Draw attention to scanning until an upload can be started."""
        highlight = not self._scanning and not self.start_button.isEnabled()
        if self.scan_button.property("highlight") != highlight:
            self.scan_button.setProperty("highlight", highlight)
            self.scan_button.style().unpolish(self.scan_button)
            self.scan_button.style().polish(self.scan_button)
        color = THEME.accent_text if highlight else THEME.text_primary
        self.scan_button.setIcon(get_svg_icon("search", size=14, color=color))
        upload_color = THEME.accent_text if self.start_button.isEnabled() else THEME.text_muted
        self.start_button.setIcon(get_svg_icon("upload", size=14, color=upload_color))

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

    def _build_scan_result_tree(self, result: dict, completed_paths: set[str]):
        root = PreviewRow()
        self._clear_preview_indexes()
        skipped = set(result.get("skipped_album_keys", ()))
        caption_filenames = self._caption_filenames()
        self._plan_index_by_key = {
            getattr(plan_obj, "key", ""): idx
            for idx, plan_obj in enumerate(result.get("plans", ()))
            if getattr(plan_obj, "key", None) is not None
        }
        total_done = total_albums = total_pending_files = total_pending_bytes = total_skipped_albums = total_skipped_files = 0
        for group_idx, group in enumerate(result["groups"]):
            grouped = self.kind != "image" or group.get("date_group")
            label = group["label"]
            if self.kind != "mixed" and label in {"全部视频（按顺序分组）", "日期未知"}:
                label = tr(label)
            top = PreviewRow([tr("分组"), label, "", ""], root) if grouped else root
            self._group_rows.append(top if grouped else None)
            g_done = g_pending = g_albums = g_skipped = 0
            for plan in group["album_plans"]:
                key = plan["key"]
                album_items = plan.get("items", [])
                unfinished = self._unfinished_items(plan, completed_paths)
                plan["pending_items"] = unfinished
                if not unfinished:
                    skipped.discard(key)
                album_excluded = key in skipped and bool(unfinished)
                selected_count = 0 if album_excluded else len(unfinished)
                excluded_count = len(unfinished) if album_excluded else 0
                pending_bytes = sum(self._size(item) for item in unfinished)
                completed_count = 0
                for item in album_items:
                    if self._stable(_item_path(item)) in completed_paths:
                        completed_count += 1
                album_delivery = (
                    tr("已完成")
                    if not unfinished
                    else (tr("部分完成") if completed_count else tr("待上传"))
                )
                self._album_delivery[key] = album_delivery
                album_status = self._combined_status(album_delivery, album_excluded)
                album_tooltip = f"{album_status}"
                desc = tr('{0} 个文件 · 已完成 {1} · 待上传 {2}').format(len(album_items), completed_count, selected_count)
                if excluded_count:
                    desc += tr(' · 已跳过 {0}').format(excluded_count)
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
                    self._file_delivery[stable] = tr("已完成") if stable in completed_paths else tr("待上传")
                album_row.file_keys = tuple(file_keys)
                active_flag = 1 if (unfinished and not album_excluded) else 0
                selected_bytes = 0 if album_excluded else pending_bytes
                self._album_metrics[key] = (
                    completed_count,
                    active_flag,
                    selected_count,
                    selected_bytes,
                    excluded_count,
                )
                g_done += completed_count
                g_pending += selected_count
                g_albums += active_flag
                g_skipped += excluded_count
                total_done += completed_count
                if album_excluded:
                    total_skipped_albums += 1
                    total_skipped_files += excluded_count
                elif unfinished:
                    total_albums += 1
                    total_pending_files += selected_count
                    total_pending_bytes += selected_bytes
            if not group["album_plans"]:
                g_pending = group["pending"]
            group.update(pending=g_pending, completed=g_done, albums=g_albums)
            self._group_metrics.append([g_done, g_pending, g_albums, g_skipped])
            if top is not root:
                group_desc = (
                    tr('{0} · {1} 个 · 已完成 {2} · 待上传 {3} · {4} 组待上传').format(top.values[1], len(group['items']), g_done, g_pending, g_albums)
                )
                if g_skipped:
                    group_desc += tr(' · 已跳过 {0}').format(g_skipped)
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
        )
        self._preview_model.set_root(root)
        for column, width in enumerate((148, 240, 96)):
            self.tree.setColumnWidth(column, width)
        if any(self._group_rows):
            self.tree.expandToDepth(0)
        self._filter_preview()

    def _file_preview_values(self, item, path, status, source_root):
        date_value = None
        if isinstance(item, Mapping):
            date_value = item.get("capture_time")
            if self.kind == "mixed":
                date_value = tr("图片") if item.get("media_kind") == "image" else tr("视频")
        date = self._format_date(date_value)
        return (status, date, self.services.size_formatter(self._size(item)), self._display_path(path, source_root))

    def _load_file_rows(self, album):
        source_root = self._preview_source_root
        for key, item in zip(album.file_keys, album.plan["items"]):
            path = _item_path(item)
            delivery = self._file_delivery[key]
            excluded = album.excluded and delivery != tr("已完成")
            status = self._combined_status(delivery, excluded)
            row = PreviewRow(
                self._file_preview_values(item, path, status, source_root), album,
                delivery_status=delivery, excluded=excluded,
            )
            error = self._file_errors.get(key)
            row.tooltips[0] = tr('{0}（本次已排除入队）').format(error) if excluded and error else error or status
            row.tooltips[3] = str(path)
            if isinstance(item, Mapping):
                row.tooltips[1] = tr('{0}\n日期来源：{1}').format(row.values[1], tr(item.get('date_tag') or '未知'))
            self._file_rows[key] = row

    def _file_matches(self, album, index, inherited, query, pending_only):
        key = album.file_keys[index]
        delivery = self._file_delivery[key]
        if pending_only and (album.excluded or delivery in {tr("已完成"), tr("已跳过")}):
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
        self.selection_note.setVisible(bool(result.get("picked_files")))
        if result.get("picked_files"):
            self.selection_note.setText(L("本次仅扫描所选文件，目录设置不变 · ", "Selected files only. Folder setting unchanged · ")
                                        + str(result["source_dir"]))
            self.reset_state_button.setEnabled(False)
        self.filter_button.setEnabled(not self._running and bool(result.get("plans")))
        self.filter_button.setText(L("筛选文件", "Filter files"))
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
        if issue is not None and issue[0] == tr("待核对"):
            return tr("待核对"), error
        if not items:
            return tr("已完成"), None
        leaf_states = [self._file_delivery.get(path, tr("待上传")) for path in paths]
        if tr("待核对") in leaf_states:
            return tr("待核对"), error
        if all(path in completed for path in paths):
            return tr("已完成"), None
        if any(path in completed for path in paths):
            return tr("部分完成"), error
        if tr("失败") in leaf_states:
            return tr("失败"), error
        if tr("暂缓") in leaf_states:
            return tr("暂缓"), error
        if tr("已跳过") in leaf_states and all(state in {tr("已完成"), tr("已跳过")} for state in leaf_states):
            return tr("已跳过"), error
        return tr("待上传"), None

    def sync_reconciled_album(self, confirmation) -> tuple[bool, str]:
        if self.result is None or self.result.get("cancelled"):
            if isinstance(confirmation, ReconciledAlbum) and not confirmation.syncable:
                return False, confirmation.reason or tr("旧记录缺少目标或文件快照，已完成持久化对账，请重新扫描目录。")
            return False, ""
        if not isinstance(confirmation, ReconciledAlbum):
            return False, tr("对账结果格式无效，请重新扫描目录。")
        if not confirmation.syncable:
            return False, confirmation.reason or tr("旧记录缺少目标、来源目录或完整文件快照，已完成持久化对账，请重新扫描目录。")
        conf_kind = str(confirmation.kind or "").strip().lower()
        if not conf_kind or conf_kind != self.kind:
            return False, ""
        if not confirmation.target or not self.result.get("target"):
            return False, tr("对账记录缺少 Telegram 目标，已完成持久化对账，请重新扫描目录。")
        if canonical_target(dict(confirmation.target)) != canonical_target(dict(self.result["target"])):
            return False, ""
        if not confirmation.source_root or not self.result.get("source_dir"):
            return False, tr("对账记录缺少来源目录，已完成持久化对账，请重新扫描目录。")
        if self._stable(confirmation.source_root) != self._stable(self.result["source_dir"]):
            return False, ""

        confirmed_snaps = tuple(
            confirmation.confirmed_snapshots or (confirmation.snapshots if confirmation.sent else ())
        )
        reupload_snaps = tuple(confirmation.reupload_snapshots)
        all_snaps = (*confirmed_snaps, *reupload_snaps)
        if not all_snaps:
            return False, tr("对账记录缺少完整文件快照，已完成持久化对账，请重新扫描目录。")

        for snapshot in all_snaps:
            stable = self._stable(snapshot.path)
            if stable not in self._preview_item_snaps:
                return False, tr("对账文件与当前预览列表不匹配，已完成持久化对账，请重新扫描目录。")
            preview_snap = self._preview_item_snaps.get(stable)
            if preview_snap is None or preview_snap != (int(snapshot.size), int(snapshot.mtime_ns)):
                return False, tr("预览中的文件快照与对账记录不一致，已完成持久化对账，请重新扫描目录。")
            try:
                disk_stat = Path(snapshot.path).stat()
            except OSError:
                return False, tr("源文件不存在、不可读取或来源目录已断开，已完成持久化对账，请重新扫描目录。")
            if (disk_stat.st_size, disk_stat.st_mtime_ns) != (
                int(snapshot.size),
                int(snapshot.mtime_ns),
            ):
                return False, tr("文件大小或修改时间已发生变化，已完成持久化对账，请重新扫描目录。")

        completed = set(self.result.get("completed_paths", ()))
        skipped = set(self.result.get("skipped_album_keys", ()))
        touched_albums: set[str] = set()
        if confirmation.album_key and confirmation.album_key in self._album_rows:
            self._album_issues.pop(confirmation.album_key, None)
            touched_albums.add(confirmation.album_key)
        for snapshot in confirmed_snaps:
            stable = self._stable(snapshot.path)
            completed.add(stable)
            self._file_delivery[stable] = tr("已完成")
            self._file_errors.pop(stable, None)
            album_key = self._path_to_album_key.get(stable)
            if album_key:
                self._album_issues.pop(album_key, None)
                touched_albums.add(album_key)
        for snapshot in reupload_snaps:
            stable = self._stable(snapshot.path)
            if stable in completed:
                self._file_delivery[stable] = tr("已完成")
            else:
                self._file_delivery[stable] = tr("待上传")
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
                    status = tr("已完成")
                    if path not in completed:
                        completed.add(path)
                        completed_changed = True
                elif outcome.status is AlbumStatus.UNKNOWN:
                    status = tr("已完成") if (path in completed and outcome.failure_stage != "persistence") else tr("待核对")
                elif outcome.status is AlbumStatus.SKIPPED or task_skipped:
                    status = tr("已跳过")
                elif path in failed or (outcome.status is AlbumStatus.FAILED and not failed and not deferred):
                    status = tr("失败")
                elif path in deferred:
                    status = tr("暂缓")
                else:
                    continue
                self._file_delivery[path] = status
                if outcome.error and status != tr("已完成"):
                    self._file_errors[path] = outcome.error
                else:
                    self._file_errors.pop(path, None)
                album_key = self._path_to_album_key.get(path)
                if album_key:
                    affected_albums.add(album_key)
            if plan.key in self._album_rows:
                if matched_any and all_matched and outcome.status is AlbumStatus.UNKNOWN:
                    self._album_issues[plan.key] = (tr("待核对"), outcome.error or tr("请先在未确认上传核对"))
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
            pending = self._unfinished_items(plan, completed)
            plan["pending_items"] = pending
            if not pending:
                skipped.discard(key)
            excluded = key in skipped and bool(pending)

            done = 0
            for item in items:
                path = self._stable(_item_path(item))
                is_done = path in completed
                if is_done:
                    done += 1
                    leaf_delivery = tr("已完成")
                    leaf_error = tr("已完成")
                    self._file_delivery[path] = leaf_delivery
                    self._file_errors.pop(path, None)
                else:
                    leaf_delivery = self._file_delivery.get(path, tr("待上传"))
                    leaf_error = self._file_errors.get(path)
                leaf_excluded = not is_done and excluded
                display_leaf = self._combined_status(leaf_delivery, leaf_excluded)
                leaf_tooltip = (
                    tr('{0}（本次已排除入队）').format(leaf_error)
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
                tr('{0}（本次已排除入队）').format(album_error)
                if excluded and album_error
                else (album_error or display_album)
            )
            selected_count = 0 if excluded else len(pending)
            excluded_count = len(pending) if excluded else 0
            desc = tr('{0} 个文件 · 已完成 {1} · 待上传 {2}').format(len(items), done, selected_count)
            if excluded_count:
                desc += tr(' · 已跳过 {0}').format(excluded_count)
            self._preview_model.update_row(
                row,
                text={0: display_album, 3: desc},
                tooltips={0: album_tooltip, 1: self._caption_tooltip(plan, caption_filenames)},
                delivery_status=album_delivery,
                excluded=excluded,
            )

            old_done, old_active, old_pending, old_bytes, old_skipped = self._album_metrics[key]
            active_flag = 1 if (pending and not excluded) else 0
            selected_bytes = 0 if excluded else sum(self._size(item) for item in pending)
            self._album_metrics[key] = (
                done, active_flag, selected_count, selected_bytes, excluded_count,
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
            tm[4] += (1 if excluded else 0) - (1 if old_skipped else 0)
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
                label = group_row.values[1]
                group_desc = (
                    tr('{0} · {1} 个 · 已完成 {2} · 待上传 {3} · {4} 组待上传').format(label, len(group['items']), g_done, g_pending, g_albums)
                )
                if g_skipped:
                    group_desc += tr(' · 已跳过 {0}').format(g_skipped)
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
        )
        self._filter_preview(updated_album_rows=touched_album_rows)

    def _toggle_album_skip(self, index):
        item = self._album_row(index)
        if item is None or self._scanning or self.result is None:
            return
        plan = item.plan
        key = plan["key"]
        completed = set(self.result.get("completed_paths", ()))
        skipped = set(self.result.get("skipped_album_keys", ()))
        pending = self._unfinished_items(plan, completed)
        if not pending and key not in skipped:
            return
        if key in skipped:
            skipped.remove(key)
        else:
            skipped.add(key)
        self.tree.setUpdatesEnabled(False)
        try:
            self._apply_album_updates(completed, skipped, {key}, refresh_plans=False)
        finally:
            self.tree.setUpdatesEnabled(True)
        self._update_scan_summary_chips_and_labels(self.result)
        self._update_edit_button()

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
        self._scan_cancelled = True
        self._scan_error = None
        self._clear_preview_rows()
        self.chip_files.setText("—")
        self.chip_bytes.setText("—")
        self.chip_done.setText("—")
        self.chip_pending.setText("—")
        self.chip_albums.setText("—")
        self.summary_label.setText(tr("扫描已取消；请重新扫描以获取完整列表"))
        self.status_label.setText(tr("扫描已取消"))
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self._update_edit_button()
        self._sync_preview_empty_state()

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
        edit_action = menu.addAction(tr("编辑标题"))
        key = album_item.plan["key"]
        skipped = set((self.result or {}).get("skipped_album_keys", ()))
        completed = set((self.result or {}).get("completed_paths", ()))
        has_pending = bool(self._unfinished_items(album_item.plan, completed))
        skip_action = None
        if has_pending or key in skipped:
            skip_action = menu.addAction(tr("恢复此 Album（纳入本次入队）") if key in skipped else tr("跳过此 Album（暂不入队）"))
        leaf_path = self._selected_leaf_path(QModelIndex(index))
        open_action = copy_action = filter_action = None
        if leaf_path:
            filter_action = menu.addAction(L("筛选本次上传文件…", "Filter files for this upload…"))
            filter_action.setEnabled(not self._running)
            menu.addSeparator()
            open_action = menu.addAction(tr("打开所在目录"))
            open_action.setEnabled(existing_directory_for(leaf_path) is not None)
            copy_action = menu.addAction(tr("复制文件路径"))
        action = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if action == edit_action:
            self._edit_album(QModelIndex(index))
        elif skip_action is not None and action == skip_action:
            self._toggle_album_skip(QModelIndex(index))
        elif filter_action is not None and action == filter_action:
            self._select_files()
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
            mode=current.get("mode", "plain") if custom_text else self._cfg(f"{prefix}_CAPTION_MODE", "plain"),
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
            new_base = dialog.base_text
            new_custom = dialog.custom_text
            mode = getattr(dialog, "mode", "plain")
            caption = self.services.compose_caption(new_base if include_base else "", new_custom, separator)
            try:
                rendered = self.services.render_caption(
                    parse_caption(caption, new_custom, mode)["text"], plan.get("pending_items", ()),
                    *caption_filenames, account_limit=self.caption_limit,
                )
            except CaptionLimitError as exc:
                self.status_label.setText(tr('标题未保存：{0}').format(exc))
                QMessageBox.warning(self, tr("标题过长"), str(exc))
                return
            try:
                store = self.services.caption_store_factory(self.kind)
                store.set(plan["key"], base_label=new_base, custom_text=new_custom, mode=mode)
            except (OSError, RuntimeError, ValueError) as exc:
                QMessageBox.warning(self, tr("标题保存失败"), str(exc))
                return
            if self.result is not None:
                self.draft_revision += 1
                self.result.setdefault("caption_overrides", {})[plan["key"]] = caption
            plan["caption"] = {
                "text": caption,
                "base_label": new_base,
                "custom_text": new_custom,
                "mode": mode,
            }
            self._preview_model.update_row(item, text={1: self._album_title(plan)},
                                           tooltips={1: rendered or tr("无标题")})
            self._filter_preview(updated_album_rows=[item])


    def _update_edit_button(self):
        album_item = self._album_row(self.tree.currentIndex())
        enabled = not self._scanning and album_item is not None
        self.edit_caption_button.setEnabled(enabled)
        if not enabled or self.result is None:
            self.toggle_skip_button.setEnabled(False)
            self.toggle_skip_button.setText(tr("跳过该组"))
            return
        key = album_item.plan["key"]
        skipped = set(self.result.get("skipped_album_keys", ()))
        completed = set(self.result.get("completed_paths", ()))
        has_pending = bool(self._unfinished_items(album_item.plan, completed))
        is_skipped = key in skipped
        self.toggle_skip_button.setText(tr("恢复该组") if is_skipped else tr("跳过该组"))
        self.toggle_skip_button.setEnabled(has_pending or is_skipped)

    def _album_title(self, plan: dict) -> str:
        caption = plan.get("caption", {}) or {}
        text = str(caption.get("base_label") or caption.get("text") or "").strip()
        num = plan.get("number")
        if text and num is not None:
            return tr('第 {0} 组 · {1}').format(num, text)
        if num is not None:
            return tr('第 {0} 组').format(num)
        return text or tr("未命名")

    def _scan_button_clicked(self):
        if self._scanning:
            self.scan_cancel_requested.emit(self.kind)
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
        self.selection_note.hide()
        self.reset_state_button.setEnabled(not self._scanning and not self._running)
        self.filter_button.setEnabled(False)
        self.filter_button.setText(L("筛选文件", "Filter files"))
        self.result = None
        self.draft_revision = 0
        self._scan_cancelled = False
        self._scan_error = None
        self._clear_preview_rows()
        self.chip_files.setText("—")
        self.chip_bytes.setText("—")
        self.chip_done.setText("—")
        self.chip_pending.setText("—")
        self.chip_albums.setText("—")
        self.summary_label.setText(tr("尚未扫描"))
        self.status_label.setText(tr("准备扫描"))
        self.start_button.setEnabled(False)
        self._refresh_scan_action()
        self._update_edit_button()
        self._sync_preview_empty_state()

    def set_running(self, active: bool):
        self._running = active
        self.filter_button.setEnabled(not active and not self._scanning and bool((self.result or {}).get("plans")))
        self.filter_button.setToolTip(L("上传结束后可筛选文件", "Filter files after uploading") if active else "")
        self.reset_state_button.setEnabled(not active and not self._scanning and not (self.result or {}).get("picked_files"))

    def set_queue_immediate(self, immediate: bool):
        self.start_button.setText(tr("立即上传") if immediate else tr("加入上传队列"))

    def refresh_theme(self):
        """Re-apply dynamic status styles when theme is toggled."""
        self.browse_button.setIcon(get_svg_icon("folder", size=14))
        self.edit_caption_button.setIcon(get_svg_icon("edit", 14, 14))
        self.edit_params_button.setIcon(get_svg_icon("sliders", 14, 14))
        self._refresh_scan_action()
        self._search_action.setIcon(get_svg_icon("search", 15, 15))
        self.preview_empty.refresh_theme()
        self.tree.viewport().update()


class VideoPage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, parent=None):
        super().__init__("video", services=services, parent=parent)


class ImagePage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, parent=None):
        super().__init__("image", services=services, parent=parent)


class MixedPage(UploadPage):
    def __init__(self, *, services: UploadPageServices | None = None, parent=None):
        super().__init__("mixed", services=services, parent=parent)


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

        self.header = PageHeader(tr("工作区"), tr("媒体上传"))
        self.header.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["md"])
        seg_frame = QFrame()
        seg_frame.setObjectName("segmentedFrame")
        seg_layout = QHBoxLayout(seg_frame)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)


        self.buttons: dict[str, QPushButton] = {}
        for kind, label, icon_name in (
            ("video", tr("视频上传"), "video"),
            ("image", tr("图片上传"), "image"),
            ("mixed", tr("混合上传"), "mixed"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("segmentedButton")
            btn.setIcon(get_svg_icon(icon_name, size=16))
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
            "video": tr("按拍摄月份或指定数量分组，可自动提取封面。"),
            "image": tr("按文件名、修改时间或拍摄时间排序，可按天或按月分组。"),
            "mixed": tr("按子文件夹分组，保留照片和视频的排列顺序。"),
        }[kind])
        self.stack.setCurrentIndex(idx)
        for k, btn in self.buttons.items():
            active = (k == kind)
            btn.setChecked(active)
            btn.setProperty("active", "true" if active else "false")
            color = THEME.text_primary if active else THEME.text_muted
            btn.setIcon(get_svg_icon(k, color=color, size=16))
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def current_kind(self) -> str:
        idx = self.stack.currentIndex()
        return ("video", "image", "mixed")[idx]

    def refresh_theme(self):
        curr_k = self.current_kind()
        for kind, btn in self.buttons.items():
            active = (kind == curr_k)
            color = THEME.text_primary if active else THEME.text_muted
            btn.setIcon(get_svg_icon(kind, color=color, size=16))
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
