# -*- coding: utf-8 -*-
"""Media download workbench embedded in the unified Message Manager."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QProgressBar, QPushButton, QSizePolicy, QSplitter, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ...config.paths import DATA_DIR
from ...telegram.media_download import (
    CONTENT_TYPE_LABELS, DownloadItem, DownloadOptions, DownloadResult,
    clear_download_checkpoint, download_target_directory, fallback_filename,
    load_download_checkpoint, resolve_destination,
)
from ..components.primitives import ElidedLabel, EmptyState, MetricTile, Panel
from ..dialogs.download_detail_dialog import DownloadDetailDialog
from ..icons import get_svg_icon
from ..theme import SPACE
from ..tools import open_in_file_manager

_ITEM_ROLE = int(Qt.ItemDataRole.UserRole)
_GROUP_ROLE = _ITEM_ROLE + 1
_COL_CHECK, _COL_DATE, _COL_FILE, _COL_TITLE, _COL_TYPE, _COL_SIZE, _COL_STATUS = range(7)
ALL_TYPES = tuple(CONTENT_TYPE_LABELS)
_EMPTY_HINT = "选择来源与扫描范围后，读取媒体列表"
_PROTECTED_HINT = "受保护内容 · 优先缓存，无缓存自动下载"
_NORMAL_HINT = "普通内容 · 可直接下载"
_PROTECTED_TOOLTIP = (
    "此来源标记为「受保护内容」：优先复用本地缓存；无缓存时会自动尝试正常下载。"
)
_NORMAL_TOOLTIP = "此来源未标记为受保护内容：可直接按所选媒体类型正常下载。"
_DEFAULT_DIR = DATA_DIR / "downloads"
# Bottom info bar aggregates every active file instead of echoing the latest
# single-file signal; throttle + smooth the speed text to avoid flicker.
_INFO_SPEED_INTERVAL_MS = 500
_INFO_SPEED_SMOOTHING = 0.35


def _size_text(size: int) -> str:
    if size <= 0:
        return "-"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def _date_text(timestamp: int) -> str:
    if timestamp <= 0:
        return "-"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")
    except (OSError, ValueError, OverflowError):
        return "-"


def _speed_text(speed_bps: float) -> str:
    value = max(0.0, float(speed_bps or 0.0))
    if value < 1024:
        return f"{value:.0f} B/s"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB/s"
    return f"{value / (1024 * 1024):.1f} MB/s"


def _percent_text(downloaded: int, size: int) -> str:
    if size <= 0:
        return "0%"
    return f"{min(99, max(0, int(downloaded * 100 / size)))}%"


def _active_status_color():
    """Theme-aware accent colour for an in-progress download status."""
    app = QGuiApplication.instance()
    if app is None:
        return None
    return app.palette().color(QPalette.ColorRole.Link)


def _item_status_text(info: dict[str, Any]) -> str:
    """Format an IDM-like per-file status for the list's status column."""
    state = str(info.get("state") or "")
    downloaded = int(info.get("downloaded") or 0)
    size = int(info.get("size") or 0)
    if state == "done":
        return "已下载"
    if state == "failed":
        return "失败"
    if state == "paused":
        return f"暂停 {_percent_text(downloaded, size)}"
    if state == "downloading":
        return f"{_percent_text(downloaded, size)} · {_speed_text(info.get('speed_bps', 0))}"
    return "待下载"


def _group_ranges(items: list[DownloadItem]) -> list[tuple[int, list[DownloadItem]]]:
    """Group consecutive files that share a non-zero Album ID.

    Returns ``(album_number_or_0, items)`` in display order; standalone files
    get ``album_number = 0`` and stay as plain top-level rows.
    """
    groups: list[tuple[int, list[DownloadItem]]] = []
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


class MediaDownloadPage(QWidget):
    """List media from the shared source and download selected files."""

    extract_requested = Signal()
    download_requested = Signal()
    pause_requested = Signal()
    stop_requested = Signal()
    busy_changed = Signal(bool)
    directory_changed = Signal(str)

    def __init__(self, parent=None, *, preferences=None, config=None):
        super().__init__(parent)
        self.preferences = preferences
        self.config = config
        self._items: list[DownloadItem] = []
        self._busy = False
        self._updating_tree = False
        self._protected = False
        self._source_label = ""
        self._progress_snapshot: dict[int, dict[str, Any]] = {}
        self._job_total_size = 0
        self._smoothed_speed_bps = 0.0
        self._last_info_speed_ms = 0
        self._download_active = False
        self._build_ui()
        self._load_options()

    def _build_ui(self):
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACE["xl"], 0, SPACE["xl"], 0)
        root.setSpacing(SPACE["xs"])

        self.protected_hint = QLabel(_NORMAL_HINT)
        self.protected_hint.setObjectName("statusPill")
        self.protected_hint.setProperty("status", "success")
        self.protected_hint.setToolTip(_NORMAL_TOOLTIP)
        self.protected_hint.setWordWrap(False)
        self.protected_hint.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )
        self.protected_hint.hide()

        # Fixed-height, elided status line in the upper row: dynamic text never
        # changes the row height or shifts the selection buttons on the right.
        self.step1_status = ElidedLabel(_EMPTY_HINT)
        self.step1_status.setObjectName("mutedLabel")
        self.step1_status.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.step1_status.setMinimumWidth(120)
        self.select_all_button = QPushButton("全选文件")
        self.select_all_button.setObjectName("compactButton")
        self.select_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button = QPushButton("全不选")
        self.select_none_button.setObjectName("compactButton")
        self.select_none_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.download_button = QPushButton("开始下载")
        self.download_button.setObjectName("primaryButton")
        self.download_button.setIcon(get_svg_icon("download", 13, 13))
        self.download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_button.clicked.connect(self._on_download_clicked)
        # Kept hidden for backwards compatibility: pause is now the primary
        # button itself while a download is active.
        self.pause_button = QPushButton("暂停")
        self.pause_button.setObjectName("secondaryButton")
        self.pause_button.setEnabled(False)
        self.pause_button.hide()
        self.pause_button.clicked.connect(self.pause_requested.emit)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_requested.emit)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["选择", "日期", "文件名", "标题名", "类型", "大小", "状态"])
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setMinimumHeight(140)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tree.setAccessibleName("媒体下载列表")
        self.tree.setToolTip("按 Album 分组；双击组展开详情并勾选要下载的文件；可拖动表头调整各列宽度")
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(48)
        for column in range(7):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(_COL_CHECK, 56)
        for column, width in (
            (_COL_DATE, 104), (_COL_FILE, 220), (_COL_TITLE, 240),
            (_COL_TYPE, 64), (_COL_SIZE, 88), (_COL_STATUS, 140),
        ):
            header.resizeSection(column, width)
        self._columns_initialized = False
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self.tree.itemExpanded.connect(self._on_group_expanded)
        self.tree.itemCollapsed.connect(self._on_group_collapsed)
        self.tree.itemClicked.connect(self._on_group_clicked)

        self.empty_state = EmptyState("download", "尚未读取媒体文件", _EMPTY_HINT, compact=True)
        self.empty_state.setMaximumHeight(16777215)
        self.empty_state.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.empty_state.layout().setAlignment(Qt.AlignmentFlag.AlignVCenter)

        # Match the title/directory work areas: one single outer card, with the
        # toolbar and the themed tree directly inside it (no nested Panel).
        list_host = Panel("", padding=(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"]))
        list_layout = list_host.body
        list_layout.setSpacing(SPACE["xs"])
        # Same placement as the TOC page: selection controls sit at the upper
        # right of the list/preview area, while the primary action stays bottom-right.
        selection_row = QHBoxLayout()
        selection_row.setContentsMargins(0, 0, 0, 0)
        selection_row.setSpacing(SPACE["xs"])
        self.chip_groups = MetricTile("媒体组", compact=True)
        self.chip_files = MetricTile("媒体文件", compact=True)
        self.chip_done = MetricTile("已下载", compact=True)
        for tile in (self.chip_groups, self.chip_files, self.chip_done):
            selection_row.addWidget(tile)
        selection_row.addSpacing(SPACE["xs"])
        selection_row.addWidget(self.protected_hint)
        list_hint = ElidedLabel("勾选要下载的文件，双击组展开详情。")
        list_hint.setObjectName("mutedLabel")
        selection_row.addWidget(list_hint, 1)
        selection_row.addWidget(self.select_all_button)
        selection_row.addWidget(self.select_none_button)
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
        self.step1_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.step1_status.setFixedHeight(32)
        self.info_bar.body.addWidget(self.step1_status)
        footer_host = QWidget()
        footer_host.setObjectName("insetHost")
        footer_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        footer_layout = QVBoxLayout(footer_host)
        footer_layout.setContentsMargins(0, SPACE["xs"], 0, SPACE["sm"])
        footer_layout.setSpacing(0)
        footer_layout.addWidget(self.info_bar)
        # Kept as a hidden child for compatibility; visible status is step1_status above.
        self.info_status = ElidedLabel(_EMPTY_HINT)
        self.info_status.setObjectName("mutedLabel")
        self.info_status.hide()
        self.info_bar.layout().addWidget(self.info_status)
        self.info_progress = QProgressBar()
        self.info_progress.setObjectName("downloadInfoProgress")
        self.info_progress.setRange(0, 100)
        self.info_progress.setValue(0)
        self.info_progress.setTextVisible(False)
        self.info_progress.setFixedSize(120, 6)
        self.info_progress.hide()
        self.info_speed = ElidedLabel("")
        self.info_speed.setObjectName("monoLabel")
        self.info_speed.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.info_speed.setFixedWidth(110)
        self.info_speed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        dir_caption = QLabel("保存目录")
        dir_caption.setObjectName("mutedLabel")
        dir_caption.setFixedWidth(64)
        self.dir_label = ElidedLabel("")
        self.dir_label.setObjectName("monoLabel")
        self.dir_label.setMaximumWidth(240)
        self.choose_dir_button = QPushButton("选择目录…")
        self.choose_dir_button.setObjectName("secondaryButton")
        self.choose_dir_button.setIcon(get_svg_icon("folder", 12, 12))
        self.choose_dir_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose_dir_button.clicked.connect(self._choose_directory)
        self.open_dir_button = QPushButton("打开目录")
        self.open_dir_button.setObjectName("secondaryButton")
        self.open_dir_button.setIcon(get_svg_icon("folder", 12, 12))
        self.open_dir_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_dir_button.setToolTip("打开当前保存目录；已按来源建子目录时打开对应来源文件夹")
        self.open_dir_button.clicked.connect(self.open_current_directory)
        info_layout.addWidget(dir_caption)
        info_layout.addWidget(self.dir_label, 1)
        info_layout.addWidget(self.choose_dir_button)
        info_layout.addWidget(self.open_dir_button)
        info_layout.addStretch(1)
        info_layout.addWidget(self.info_speed)
        info_layout.addWidget(self.info_progress)
        info_layout.addWidget(self.download_button)
        info_layout.addWidget(self.pause_button)
        info_layout.addWidget(self.stop_button)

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
        return self.preferences.get_download_options() if self.preferences is not None else {}

    def _load_options(self):
        # Parameters now live in Settings → 下载; keep the inline shortcut in sync.
        self.refresh_options()

    def refresh_options(self):
        """Sync the inline directory shortcut with the shared preferences."""
        path = self.directory()
        self.dir_label.setText(Path(path).name or path)
        self.dir_label.setToolTip(path)
        self._refresh_existing_status()
        self._update_download_enabled()

    def _choose_directory(self):
        chosen = QFileDialog.getExistingDirectory(self, "选择媒体下载目录", self.directory())
        if chosen:
            self.set_directory(chosen)

    def save_options(self):
        # Compatibility no-op: DownloadOptionsPanel persists every change.
        return

    def by_album(self) -> bool:
        return bool(self._saved_options().get("by_album", True))

    def skip_existing(self) -> bool:
        return bool(self._saved_options().get("skip_existing", True))

    def selected_types(self) -> list[str]:
        types = self._saved_options().get("types")
        if not types:
            return list(ALL_TYPES)
        allowed = set(str(types).split(","))
        return [key for key in ALL_TYPES if key in allowed]

    def directory(self) -> str:
        return str(self._saved_options().get("directory") or _DEFAULT_DIR).strip() or str(_DEFAULT_DIR)

    def set_directory(self, directory: str, *, save: bool = True):
        text = str(directory or _DEFAULT_DIR).strip() or str(_DEFAULT_DIR)
        if save and self.preferences is not None:
            options = self._saved_options()
            options["directory"] = text
            self.preferences.save_download_options(options)
            self.directory_changed.emit(text)
        self.refresh_options()

    def _file_status(self, item: DownloadItem) -> str:
        """Disk completion, or a paused checkpoint left by an earlier session."""
        by_source = self.by_album()
        _, already_complete = resolve_destination(
            self.directory(), item,
            by_album=by_source, by_source=by_source,
            source_label=self._source_label, skip_existing=True,
        )
        if already_complete:
            # A complete copy on disk makes any earlier checkpoint obsolete;
            # drop it so a stale "暂停 99%" cannot survive a UI refresh.
            checkpoint = load_download_checkpoint(
                DATA_DIR / "telegram" / "files",
                message_id=item.message_id, file_id=item.file_id, expected_size=item.size,
            )
            if checkpoint is not None:
                clear_download_checkpoint(
                    DATA_DIR / "telegram" / "files",
                    item.message_id, item.file_id,
                    resume_dir=DATA_DIR / "telegram" / "download_resume",
                    expected_size=item.size,
                )
            return "已下载"
        checkpoint = load_download_checkpoint(
            DATA_DIR / "telegram" / "files",
            message_id=item.message_id, file_id=item.file_id, expected_size=item.size,
        )
        if checkpoint is not None:
            return _item_status_text({
                "state": "paused",
                "downloaded": checkpoint["downloaded_size"],
                "size": checkpoint["expected_size"],
            })
        return "待下载"

    def _sync_group_status(self, parent: QTreeWidgetItem):
        states = [parent.child(index).text(_COL_STATUS) for index in range(parent.childCount())]
        failed = sum(1 for text in states if text == "失败" or text.startswith("失败 "))
        done = states.count("已下载")
        paused = sum(1 for text in states if text.startswith("暂停"))
        active = sum(1 for text in states if "%" in text and not text.startswith("暂停"))
        if failed:
            parent.setText(_COL_STATUS, f"失败 {failed}" if failed < len(states) else "失败")
        elif done == len(states) and states:
            parent.setText(_COL_STATUS, "已下载")
        elif active:
            parent.setText(_COL_STATUS, f"下载中 {active}/{len(states)}")
        elif paused:
            parent.setText(_COL_STATUS, f"暂停 {paused}/{len(states)}")
        elif done:
            parent.setText(_COL_STATUS, f"已下载 {done}/{len(states)}")
        else:
            parent.setText(_COL_STATUS, "待下载")

    def _reset_info_progress(self):
        """Clear the aggregate bottom progress/speed display."""
        self._progress_snapshot.clear()
        self._job_total_size = 0
        self._smoothed_speed_bps = 0.0
        self._last_info_speed_ms = int(monotonic() * 1000)
        self.info_speed.setText("")
        self.info_progress.hide()
        self.info_progress.setValue(0)

    def _update_info_progress(self, info: Mapping[str, Any]):
        """Aggregate active files into a monotonic bar and throttled speed text."""
        # Ignore late queued signals after pause/stop/completion so a stale
        # speed (e.g. "3.3 MB/s") never reappears or flickers.
        if not self._download_active:
            return
        message_id = info.get("message_id")
        if message_id is None:
            return
        self._progress_snapshot[int(message_id)] = {
            "downloaded": max(0, int(info.get("downloaded") or 0)),
            "size": max(0, int(info.get("size") or 0)),
            "speed_bps": max(0.0, float(info.get("speed_bps") or 0.0)),
            "state": str(info.get("state") or ""),
        }
        total_downloaded = sum(
            entry["downloaded"] for entry in self._progress_snapshot.values()
        )
        total_size = self._job_total_size or sum(
            entry["size"] for entry in self._progress_snapshot.values()
        )
        pct = min(99, int(total_downloaded * 100 / total_size)) if total_size > 0 else 0
        # Monotonic within one job: never jump backward when files interleave.
        pct = max(self.info_progress.value(), pct)
        if self.info_progress.isHidden():
            self.info_progress.show()
        self.info_progress.setValue(pct)
        total_speed = sum(
            entry["speed_bps"] for entry in self._progress_snapshot.values()
            if entry["state"] == "downloading"
        )
        self._smoothed_speed_bps = (
            self._smoothed_speed_bps * (1 - _INFO_SPEED_SMOOTHING)
            + total_speed * _INFO_SPEED_SMOOTHING
        )
        now_ms = int(monotonic() * 1000)
        if now_ms - self._last_info_speed_ms >= _INFO_SPEED_INTERVAL_MS:
            self._last_info_speed_ms = now_ms
            self.info_speed.setText(_speed_text(self._smoothed_speed_bps))

    def set_item_progress(self, info: dict[str, Any]):
        """Update a single file's status column with percent and speed."""
        if not isinstance(info, Mapping):
            return
        message_id = info.get("message_id")
        if message_id is None:
            return
        text = _item_status_text(info)
        state = str(info.get("state") or "")
        self._update_info_progress(info)
        for row in self._iter_rows():
            if row.childCount():
                continue
            item = self._item_of(row)
            if item is None or item.message_id != message_id:
                continue
            row.setText(_COL_STATUS, text)
            if state == "downloading":
                row.setToolTip(_COL_STATUS, f"{_speed_text(info.get('speed_bps', 0))} · 可点击「暂停」保留进度")
                color = _active_status_color()
                if color is not None:
                    row.setData(_COL_STATUS, Qt.ItemDataRole.ForegroundRole, color)
                # Reveal the active row once so the user can watch its percent/speed
                # even when the checked file sits outside the current scroll area.
                if not getattr(self, "_revealed_active_row", False):
                    self._revealed_active_row = True
                    self.tree.scrollToItem(row)
            else:
                row.setData(_COL_STATUS, Qt.ItemDataRole.ForegroundRole, None)
                if state == "paused":
                    row.setToolTip(_COL_STATUS, "已暂停并保留进度，点击「开始下载」可继续")
                else:
                    row.setToolTip(_COL_STATUS, "")
            parent = row.parent()
            if parent is not None:
                self._sync_group_status(parent)
            return

    def _update_metric_chips(self):
        """Keep the toolbar readouts aligned with the title/directory toolbars."""
        groups = len({item.album_id for item in self._items if item.album_id})
        self.chip_groups.set_value(str(groups))
        self.chip_files.set_value(str(len(self._items)))
        done = sum(1 for item in self._items if self._file_status(item) == "已下载")
        self.chip_done.set_value(str(done))

    def _refresh_existing_status(self):
        """Refresh the status column against files already present on disk."""
        self._update_metric_chips()
        for row in self._iter_rows():
            if row.childCount():
                continue
            item = self._item_of(row)
            if item is not None:
                row.setText(_COL_STATUS, self._file_status(item))
                row.setData(_COL_STATUS, Qt.ItemDataRole.ForegroundRole, None)
        for row in self._iter_rows():
            if row.childCount():
                self._sync_group_status(row)

    def open_current_directory(self):
        """Open the effective download folder in the OS file manager."""
        base = Path(self.directory())
        target = download_target_directory(
            base, by_source=self.by_album(), source_label=self._source_label,
        )
        if not target.is_dir():
            try:
                base.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            if not target.is_dir():
                target = base
        if not open_in_file_manager(target):
            self.set_status(f"无法打开目录：{target}")

    def set_source_info(self, *, protected: bool = False, source_label: str = ""):
        """Remember the scanned source's protection flag and folder name."""
        self._protected = bool(protected)
        self._source_label = str(source_label or "").strip()
        status = "warning" if self._protected else "success"
        self.protected_hint.setText(_PROTECTED_HINT if self._protected else _NORMAL_HINT)
        self.protected_hint.setProperty("status", status)
        self.protected_hint.setToolTip(_PROTECTED_TOOLTIP if self._protected else _NORMAL_TOOLTIP)
        self.protected_hint.style().unpolish(self.protected_hint)
        self.protected_hint.style().polish(self.protected_hint)
        self.protected_hint.setVisible(True)
        self.download_button.setText("开始下载")
        self._refresh_existing_status()

    def reset_source_info(self):
        """Clear source-specific metadata and restore the pre-scan state."""
        self._protected = False
        self._source_label = ""
        self.protected_hint.hide()
        self.protected_hint.setText(_NORMAL_HINT)
        self.protected_hint.setProperty("status", "success")
        self.protected_hint.setToolTip(_NORMAL_TOOLTIP)
        self.download_button.setText("开始下载")
        self.step1_status.setText(_EMPTY_HINT)
        self.step1_status.setToolTip(_EMPTY_HINT)
        self._reset_info_progress()
        self._refresh_existing_status()

    def _iter_rows(self, parent: QTreeWidgetItem | None = None):
        tree = self.tree
        count = tree.topLevelItemCount() if parent is None else parent.childCount()
        for index in range(count):
            row = tree.topLevelItem(index) if parent is None else parent.child(index)
            yield row
            if row.childCount():
                yield from self._iter_rows(row)

    def _item_of(self, row: QTreeWidgetItem) -> DownloadItem | None:
        data = row.data(0, _ITEM_ROLE)
        return data if isinstance(data, DownloadItem) else None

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
                if row.childCount() == 0:
                    row.setCheckState(0, state)
            for row in self._iter_rows():
                if row.childCount():
                    self._sync_parent_state(row)
        finally:
            self.tree.blockSignals(False)
        self._update_download_enabled()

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
        self._update_download_enabled()

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int = 0):
        if self._busy or item is None:
            return
        if item.childCount():
            parent = item
            parent.setExpanded(True)
            rows = [parent.child(index) for index in range(parent.childCount())]
            album_id = str(parent.data(0, _GROUP_ROLE) or "").split(":", 1)[-1]
            title = parent.text(1)
            subtitle = f"{title} · 双击展开后勾选要下载的文件（Album ID：{album_id}）"
        else:
            rows = [item]
            title = f"文件详情 · {item.text(1)}"
            subtitle = ""
        entries = [self._item_of(row) for row in rows]
        entries = [entry for entry in entries if isinstance(entry, DownloadItem)]
        if not entries:
            return
        checked_ids = {
            entry.message_id for entry in entries if any(
                self._item_of(row) is not None
                and self._item_of(row).message_id == entry.message_id
                and row.checkState(0) == Qt.CheckState.Checked for row in rows
            )
        }
        dialog = DownloadDetailDialog(
            self, title=title, subtitle=subtitle, items=entries, checked_ids=checked_ids,
        )
        if dialog.exec() != DownloadDetailDialog.DialogCode.Accepted:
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
        self._update_download_enabled()

    def _init_column_widths(self):
        if self._columns_initialized:
            return
        available = max(720, self.tree.viewport().width() or self.tree.width() or 900)
        self._columns_initialized = True
        weights = {
            _COL_CHECK: 0.06, _COL_DATE: 0.11, _COL_FILE: 0.24, _COL_TITLE: 0.27,
            _COL_TYPE: 0.07, _COL_SIZE: 0.09, _COL_STATUS: 0.16,
        }
        minimums = {
            _COL_CHECK: 56, _COL_DATE: 96, _COL_FILE: 150, _COL_TITLE: 150,
            _COL_TYPE: 56, _COL_SIZE: 76, _COL_STATUS: 116,
        }
        header = self.tree.header()
        for column, weight in weights.items():
            header.resizeSection(column, max(minimums[column], int(available * weight)))

    def _on_group_expanded(self, item: QTreeWidgetItem):
        if item.childCount():
            text = item.text(_COL_FILE)
            if text.startswith("▸ "):
                item.setText(_COL_FILE, "▾ " + text[2:])

    def _on_group_collapsed(self, item: QTreeWidgetItem):
        if item.childCount():
            text = item.text(_COL_FILE)
            if text.startswith("▾ "):
                item.setText(_COL_FILE, "▸ " + text[2:])

    def _on_group_clicked(self, item: QTreeWidgetItem, column: int):
        if item.childCount() and column != _COL_CHECK:
            item.setExpanded(not item.isExpanded())

    def set_items(self, items: list[DownloadItem], *, scanned: int = 0):
        self._items = list(items)
        self._revealed_active_row = False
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
                    group_caption = next(
                        (str(entry.caption or "").strip() for entry in group if entry.caption and entry.caption.strip()), ""
                    )
                    parent = QTreeWidgetItem([
                        "", date_span, f"▾ Album {number}（{len(group)} 个文件）",
                        " ".join(group_caption.split()), "",
                        _size_text(sum(int(item.size or 0) for item in group)), "待下载",
                    ])
                    parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    parent.setCheckState(0, Qt.CheckState.Checked)
                    parent.setData(0, _GROUP_ROLE, f"album:{first.album_id}")
                    parent.setToolTip(_COL_FILE, f"Album ID：{first.album_id}；{date_span}；双击查看并勾选组内文件")
                    if group_caption:
                        parent.setToolTip(_COL_TITLE, group_caption)
                    for item in group:
                        parent.addChild(self._new_file_row(item))
                    self._sync_group_status(parent)
                    self.tree.addTopLevelItem(parent)
                    self.tree.expandItem(parent)
                else:
                    self.tree.addTopLevelItem(self._new_file_row(group[0]))
        finally:
            self.tree.blockSignals(False)
        self._refresh_existing_status()
        has_items = bool(self._items)
        self.tree.setVisible(has_items)
        self.empty_state.setVisible(not has_items)
        if has_items and not self._columns_initialized:
            QTimer.singleShot(0, self._init_column_widths)
        self._update_download_enabled()
        summary = (
            f"已扫描 {scanned} 条消息，{len(self._items)} 个可下载文件"
            if has_items else f"已扫描 {scanned} 条消息，没有符合类型的媒体文件"
        )
        self.step1_status.setText(summary)
        self.step1_status.setToolTip(self.step1_status.text())
        self._update_metric_chips()

    def _new_file_row(self, item: DownloadItem) -> QTreeWidgetItem:
        name = item.file_name or fallback_filename(item)
        caption = str(item.caption or "").strip()
        row = QTreeWidgetItem([
            "", _date_text(item.date), name, " ".join(caption.split()),
            item.label, _size_text(item.size), self._file_status(item),
        ])
        row.setToolTip(_COL_FILE, name)
        if caption:
            row.setToolTip(_COL_TITLE, caption)
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, Qt.CheckState.Checked)
        row.setData(0, _ITEM_ROLE, item)
        return row

    def selected_items(self) -> list[DownloadItem]:
        items = [self._item_of(row) for row in self._checked_leaf_rows()]
        items = [item for item in items if item is not None]
        items.sort(key=lambda item: item.message_id)
        return items

    def _on_download_clicked(self):
        """The primary button toggles between Start Download and Pause."""
        if self._download_active:
            self.pause_requested.emit()
        else:
            self.download_requested.emit()

    def _update_download_enabled(self):
        self.download_button.setEnabled(
            not self._busy and bool(self._checked_leaf_rows())
        )

    def set_status(self, text: str):
        self.step1_status.setText(text)
        self.step1_status.setToolTip(text)
        self.info_status.setText(text)
        self.info_status.setToolTip(text)

    def set_worker_progress(self, text: str):
        if not text:
            return
        # While downloading, keep the upper hint fixed ("正在下载所选媒体…") and
        # let the bottom speed/progress bar plus per-file status column show live
        # progress; frequent text swaps would otherwise make the hint jump.
        if self._download_active and not any(
            keyword in text for keyword in ("暂停", "停止", "失败", "错误")
        ):
            return
        self.set_status(text)

    def set_busy(self, active: bool, mode: str = ""):
        self._busy = bool(active)
        self._download_active = self._busy and mode == "download"
        if not self._busy:
            self._revealed_active_row = False
            self._reset_info_progress()
        elif self._download_active:
            self._reset_info_progress()
            self._job_total_size = sum(
                int(item.size or 0) for item in self.selected_items()
            )
        enabled = not self._busy
        # Keep the file list enabled while downloading: the status column is the
        # primary place to watch per-file percent/speed, and disabling the whole
        # tree greys out all status text and blocks scrolling/detail inspection.
        for widget in (self.select_all_button, self.select_none_button):
            widget.setEnabled(enabled)
        self.download_button.setText("暂停" if self._download_active else "开始下载")
        self.download_button.setIcon(
            get_svg_icon("pause" if self._download_active else "download", 13, 13)
        )
        self.download_button.setToolTip(
            "暂停下载并保留已下载进度，下次可继续下载" if self._download_active
            else "开始下载所选媒体"
        )
        self.pause_button.hide()
        self.pause_button.setEnabled(False)
        self.stop_button.setVisible(self._busy)
        self.stop_button.setEnabled(self._busy)
        if active and mode == "download":
            self.set_status("正在下载所选媒体…")
            self.info_progress.show()
        self._update_download_enabled()
        if self._download_active:
            # During download this button must stay clickable to pause.
            self.download_button.setEnabled(True)
        self.busy_changed.emit(self._busy)

    def set_paused(self, message: str = ""):
        """Leave paused percentages visible and make the buttons available again."""
        self.set_status(message or "已暂停下载，进度已保留；点击「开始下载」可继续。")
        self._reset_info_progress()
        self.set_busy(False)

    def set_result(self, result: DownloadResult):
        downloaded = len(result.downloaded)
        skipped = len(result.skipped)
        failed = len(result.failed)
        status = f"下载完成：成功 {downloaded}，跳过 {skipped}，失败 {failed}。"
        self.set_status(status)
        self._reset_info_progress()
        self._refresh_existing_status()
        done_names = {Path(path).name for path in (*result.downloaded, *result.skipped)}
        failed_errors = {
            str(fail.get("message_id")): str(fail.get("error") or "未知错误")
            for fail in result.failed
        }
        for row in self._iter_rows():
            if row.childCount():
                continue
            item = self._item_of(row)
            if item is None:
                continue
            row.setToolTip(_COL_STATUS, "")
            if (item.file_name or fallback_filename(item)) in done_names:
                row.setText(_COL_STATUS, "已下载")
            elif str(item.message_id) in failed_errors:
                row.setText(_COL_STATUS, "失败")
                row.setToolTip(
                    _COL_STATUS,
                    f"下载失败：{failed_errors[str(item.message_id)]}",
                )
        for row in self._iter_rows():
            if row.childCount():
                self._sync_group_status(row)
        if failed:
            first = result.failed[0]
            self.setToolTip(f"{first.get('name') or first.get('message_id')}: {first.get('error')}")
        return status

    def download_options(self) -> DownloadOptions:
        from ...config import loader as config_loader

        max_concurrent = getattr(config_loader, "DOWNLOAD_MAX_CONCURRENT", 2)
        max_wait = getattr(config_loader, "RATE_LIMIT_MAX_WAIT_SECONDS", 600)
        return DownloadOptions(
            directory=self.directory(),
            by_album=self.by_album(),
            by_source=self.by_album(),
            source_label=self._source_label,
            protected_content=self._protected,
            cache_dir=DATA_DIR / "telegram" / "files",
            resume_dir=DATA_DIR / "telegram" / "download_resume",
            skip_existing=self.skip_existing(),
            max_concurrent=max_concurrent,
            content_types=tuple(self.selected_types()),
            max_rate_wait=max_wait,
        )


__all__ = ["MediaDownloadPage"]
