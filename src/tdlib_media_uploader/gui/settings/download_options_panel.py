# -*- coding: utf-8 -*-
"""Settings panel for media download types and save directory."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ...config.paths import DATA_DIR
from ...telegram.media_download import CONTENT_TYPE_LABELS

_DEFAULT_DIR = DATA_DIR / "downloads"
from ..components.primitives import ElidedLabel
from ..icons import get_svg_icon
from ..theme import SPACE
from .base import SettingsPanel


class DownloadOptionsPanel(SettingsPanel):
    """Persist media types, save directory and download switches."""

    options_changed = Signal()
    open_directory_requested = Signal()
    save_failed = Signal(str)

    def __init__(self, parent=None, *, preferences=None, can_save=None):
        super().__init__(parent)
        self.preferences = preferences
        self.can_save = can_save or (lambda: True)
        self._loading = False
        self._build_ui()
        self.load()

    def _persist(self) -> bool:
        if self._loading or self.preferences is None:
            return False
        if not self.can_save():
            self.save_failed.emit("任务运行中，暂时不能修改界面偏好")
            self.load()
            return False
        ok = bool(self.preferences.save_download_options({
            "directory": self.directory(),
            "by_album": self.by_album_check.isChecked(),
            "skip_existing": self.skip_existing_check.isChecked(),
            "types": ",".join(self.selected_types()),
        }))
        if not ok:
            self.save_failed.emit("无法写入下载偏好（ui_preferences.json），请检查文件权限")
        else:
            self.options_changed.emit()
        return ok

    def _build_ui(self):
        card, body = self.create_card("媒体文件与保存设置")
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content = QWidget()
        content.setMinimumSize(0, 0)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(card)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll, 1)
        body.setSpacing(SPACE["xs"])

        type_row = QHBoxLayout()
        type_row.setContentsMargins(0, 0, 0, 0)
        type_row.setSpacing(SPACE["xs"])
        type_label = QLabel("媒体类型")
        type_label.setObjectName("mutedLabel")
        type_label.setFixedWidth(64)
        type_row.addWidget(type_label)
        self.type_checks: dict[str, QCheckBox] = {}
        for key, label in CONTENT_TYPE_LABELS.items():
            check = QCheckBox(label)
            check.setChecked(True)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            check.toggled.connect(self._persist)
            self.type_checks[key] = check
            type_row.addWidget(check)
        type_row.addStretch(1)
        self.types_all = QPushButton("全选类型")
        self.types_all.setObjectName("compactButton")
        self.types_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.types_all.clicked.connect(lambda: self._set_all_types(True))
        self.types_none = QPushButton("取消全选")
        self.types_none.setObjectName("compactButton")
        self.types_none.setCursor(Qt.CursorShape.PointingHandCursor)
        self.types_none.clicked.connect(lambda: self._set_all_types(False))
        type_row.addWidget(self.types_all)
        type_row.addWidget(self.types_none)
        body.addLayout(type_row)

        dir_row = QHBoxLayout()
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.setSpacing(SPACE["xs"])
        dir_label = QLabel("保存目录")
        dir_label.setObjectName("mutedLabel")
        dir_label.setFixedWidth(64)
        dir_row.addWidget(dir_label)
        self.dir_label = ElidedLabel(str(_DEFAULT_DIR))
        self.dir_label.setObjectName("monoLabel")
        dir_row.addWidget(self.dir_label, 1)
        self.by_album_check = QCheckBox("按频道/群组名建子目录")
        self.by_album_check.setToolTip("在保存目录下以频道名、群名或「群名-话题名」单独建文件夹")
        self.by_album_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.by_album_check.toggled.connect(self._persist)
        self.skip_existing_check = QCheckBox("跳过已存在")
        self.skip_existing_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_existing_check.toggled.connect(self._persist)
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
        self.open_dir_button.clicked.connect(self.open_directory_requested.emit)
        for widget in (
            self.by_album_check, self.skip_existing_check,
            self.choose_dir_button, self.open_dir_button,
        ):
            dir_row.addWidget(widget)
        body.addLayout(dir_row)

    def load(self):
        saved = self.preferences.get_download_options() if self.preferences is not None else {}
        self._loading = True
        try:
            self.set_directory(str(saved.get("directory") or ""), save=False)
            self.by_album_check.setChecked(bool(saved.get("by_album", True)))
            self.skip_existing_check.setChecked(bool(saved.get("skip_existing", True)))
            types = saved.get("types")
            allowed = set(str(types).split(",")) if isinstance(types, str) and types else None
            for key, check in self.type_checks.items():
                check.setChecked(allowed is None or key in allowed)
        finally:
            self._loading = False

    def collect_values(self) -> dict:
        return {}

    def save_preferences(self) -> bool:
        return self._persist()

    def _set_all_types(self, checked: bool):
        self._loading = True
        try:
            for check in self.type_checks.values():
                check.setChecked(checked)
        finally:
            self._loading = False
        self._persist()

    def selected_types(self) -> list[str]:
        return [key for key, check in self.type_checks.items() if check.isChecked()]

    def directory(self) -> str:
        return self.dir_label.text().strip() or str(_DEFAULT_DIR)

    def set_directory(self, directory: str, *, save: bool = True):
        text = str(directory or _DEFAULT_DIR).strip() or str(_DEFAULT_DIR)
        self.dir_label.setText(text)
        self.dir_label.setToolTip(text)
        if save:
            self._persist()

    def _choose_directory(self):
        chosen = QFileDialog.getExistingDirectory(self, "选择媒体下载目录", self.directory())
        if chosen:
            self.set_directory(chosen)


__all__ = ["DownloadOptionsPanel"]
