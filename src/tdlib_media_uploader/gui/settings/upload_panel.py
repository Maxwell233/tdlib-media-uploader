# -*- coding: utf-8 -*-
"""Upload parameters configuration panel for Video, Image, and Mixed media."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..components.caption_styles import CaptionStyleRow
from ..components.primitives import RoundedSpinBox
from ..components.telegram_target_editor import TelegramTargetEditor
from ..config_service import get_cfg as _cfg
from ..preferences import UiPreferences
from ..theme import SPACE
from .base import SettingsPanel


class UploadPanel(SettingsPanel):
    """Panel managing upload targets and media album packaging rules for video/image/mixed."""

    shared_source_changed = Signal(bool, str)
    profiles_changed = Signal(str)

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.preferences = preferences if preferences is not None else UiPreferences()
        self._initial_values = {}
        self._initial_styles = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content = QWidget()
        content.setMinimumSize(0, 0)
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        # 1. Compact segmented tab bar, left-aligned like the message manager tabs.
        segment_card = QFrame()
        segment_card.setObjectName("segmentedFrame")
        segment_card.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        segment_layout = QHBoxLayout(segment_card)
        segment_layout.setContentsMargins(3, 3, 3, 3)
        segment_layout.setSpacing(2)

        self.btn_group = QButtonGroup(self)
        self.btn_group.setExclusive(True)

        self.btn_video = QPushButton("视频参数")
        self.btn_image = QPushButton("图片参数")
        self.btn_mixed = QPushButton("混合参数")

        for idx, btn in enumerate((self.btn_video, self.btn_image, self.btn_mixed)):
            btn.setCheckable(True)
            btn.setObjectName("segmentedButton")
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_group.addButton(btn, idx)
            segment_layout.addWidget(btn)

        self.segment_card = segment_card

        profiles_host = QWidget()
        profiles_host.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        profiles_host.setMinimumWidth(0)
        profiles = QHBoxLayout(profiles_host)
        profiles.setContentsMargins(0, 0, 0, 0)
        profiles.setSpacing(SPACE["xs"])
        profiles.addWidget(QLabel("参数方案"))
        self.profile = QComboBox()
        self.profile.setAccessibleName("参数方案")
        self.profile.setPlaceholderText("当前自定义参数")
        self.profile.setToolTip("选择方案后点击“保存更改”生效。方案仅包含当前媒体类型的处理、排序和分组参数。")
        self.profile.setMinimumWidth(168)
        self.profile.setMaximumWidth(240)
        profiles.addWidget(self.profile, 1)
        self.save_profile = QPushButton("另存方案…")
        self.delete_profile = QPushButton("删除方案")
        for button in (self.save_profile, self.delete_profile):
            button.setObjectName("secondaryButton")
            profiles.addWidget(button)
        self.profiles_row = profiles_host
        toolbar_row = QHBoxLayout()
        toolbar_row.setContentsMargins(0, 0, 0, 0)
        toolbar_row.setSpacing(SPACE["sm"])
        toolbar_row.addWidget(segment_card)
        toolbar_row.addWidget(profiles_host)
        toolbar_row.addStretch(1)
        main_layout.addLayout(toolbar_row)

        shared, shared_layout = self.create_card("三种媒体共享的准备队列")
        queue_row = QHBoxLayout()
        queue_row.setContentsMargins(0, 0, 0, 0)
        queue_row.setSpacing(8)
        self.prefetch_enabled = QCheckBox("后台准备后续 Album")
        self.prefetch_slots = QSpinBox()
        self.prefetch_slots.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)
        self.prefetch_slots.setRange(1, 16)
        self.prefetch_slots.setFixedWidth(92)
        self.prefetch_budget = QSpinBox()
        self.prefetch_budget.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)
        self.prefetch_budget.setRange(1, 1_048_576)
        self.prefetch_budget.setSuffix(" MiB")
        self.prefetch_budget.setFixedWidth(164)
        queue_row.addWidget(self.prefetch_enabled)
        queue_row.addSpacing(SPACE["sm"])
        queue_row.addWidget(QLabel("准备槽位"))
        queue_row.addWidget(self.prefetch_slots)
        queue_row.addSpacing(SPACE["sm"])
        queue_row.addWidget(QLabel("准备字节预算"))
        queue_row.addWidget(self.prefetch_budget)
        queue_row.addStretch(1)
        shared_layout.addLayout(queue_row)

        shared_dir_row = QHBoxLayout()
        shared_dir_row.setContentsMargins(0, 4, 0, 0)
        shared_dir_row.setSpacing(6)
        self.shared_dir_check = QCheckBox("图片 / 视频 / 混合共用一个本地目录")
        self.shared_dir_check.setToolTip(
            "开启后，三种上传模式共用同一个来源目录；在任一上传页选择目录会自动同步到另外两页。"
        )
        self.shared_dir_edit = QLineEdit()
        self.shared_dir_edit.setPlaceholderText("共用目录路径（可在任一上传页选择后自动同步）")
        self.shared_dir_edit.setAccessibleName("共用来源目录")
        self.shared_dir_browse = QPushButton("浏览…")
        self.shared_dir_browse.setObjectName("secondaryButton")
        shared_dir_row.addWidget(self.shared_dir_check)
        shared_dir_row.addWidget(self.shared_dir_edit, 1)
        shared_dir_row.addWidget(self.shared_dir_browse)
        shared_layout.addLayout(shared_dir_row)
        self.shared_dir_check.toggled.connect(self._save_shared_source)
        self.shared_dir_edit.textChanged.connect(self._save_shared_source)
        self.shared_dir_browse.clicked.connect(self._browse_shared_source)

        self.shared_card = shared
        self._inline_mode = False
        main_layout.addWidget(shared)

        # 2. Stack of 3 media settings sub-panels
        self.stack = QStackedWidget()

        self.video_subpanel = self._build_video_subpanel()
        self.image_subpanel = self._build_image_subpanel()
        self.mixed_subpanel = self._build_mixed_subpanel()

        self.stack.addWidget(self.video_subpanel)
        self.stack.addWidget(self.image_subpanel)
        self.stack.addWidget(self.mixed_subpanel)

        main_layout.addWidget(self.stack, 1)

        self.btn_video.setChecked(True)
        self.btn_group.idClicked.connect(self._on_segment_clicked)
        self.prefetch_enabled.toggled.connect(self._check_dirty)
        self.prefetch_slots.valueChanged.connect(self._check_dirty)
        self.prefetch_budget.valueChanged.connect(self._check_dirty)

        self.profile.activated.connect(self._apply_profile)
        self.save_profile.clicked.connect(self._save_profile)
        self.delete_profile.clicked.connect(self._delete_profile)
        self.stack.currentChanged.connect(self._refresh_profiles)
        self.load()
        self._refresh_profiles()
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def input_snapshot(self):
        inputs = super().input_snapshot()
        inputs.pop(self.profile, None)
        return inputs

    def _profile_kind(self):
        return ("video", "image", "mixed")[self.stack.currentIndex()]

    def _profile_fields(self):
        prefix = self._profile_kind() + "_"
        return {key: value for key, value in self._current_values_dict().items() if key.startswith(prefix)}

    def _refresh_profiles(self):
        self.profile.clear()
        self.profile.addItems(list(self.preferences.upload_profiles[self._profile_kind()]))
        self._match_profile()

    def _match_profile(self, preferred=None):
        fields = self._profile_fields()
        profiles = self.preferences.upload_profiles[self._profile_kind()]
        match = preferred or self.profile.currentText()

        def _matches(saved) -> bool:
            # Profiles written by older versions may contain retired fields
            # (e.g. video_group_title_font_*).  Compare only the fields the
            # current panel actually owns so existing profiles stay usable.
            return isinstance(saved, dict) and all(
                saved.get(key) == value for key, value in fields.items()
            )

        if not _matches(profiles.get(match)):
            match = next((name for name, saved in profiles.items() if _matches(saved)), None)
        self.profile.setCurrentIndex(self.profile.findText(match) if match else -1)
        self.delete_profile.setEnabled(match is not None)

    def _save_profile(self):
        name, accepted = QInputDialog.getText(self, "另存方案", "为当前媒体类型的参数方案命名")
        if not accepted or not name.strip():
            return
        name = name.strip()
        if name in self.preferences.upload_profiles[self._profile_kind()]:
            if QMessageBox.question(self, "覆盖方案", f"用当前参数覆盖方案“{name}”？") != QMessageBox.StandardButton.Yes:
                return
        self._store_profile(name, self._profile_fields())

    def _delete_profile(self):
        name = self.profile.currentText()
        if name and QMessageBox.question(self, "删除方案", f"删除方案“{name}”？") == QMessageBox.StandardButton.Yes:
            self._store_profile(name, None)

    def _store_profile(self, name, fields):
        try:
            self.preferences.set_upload_profile(self._profile_kind(), name, fields)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, "方案保存失败", str(error))
            return
        self._refresh_profiles()
        if fields is not None:
            self._match_profile(name)
        self.profiles_changed.emit(self._profile_kind())

    def _apply_profile(self, index):
        name = self.profile.itemText(index)
        saved = self.preferences.upload_profiles[self._profile_kind()].get(name, {})
        current = self._profile_fields()
        updates = []
        for field, default in current.items():
            value = saved.get(field, default)
            widget = getattr(self, field)
            if type(value) is not type(default):
                break
            if isinstance(widget, QComboBox):
                option = widget.findData(value)
                if option < 0:
                    break
                updates.append((widget.setCurrentIndex, option))
            elif isinstance(widget, QCheckBox):
                updates.append((widget.setChecked, value))
            elif isinstance(widget, QLineEdit):
                updates.append((widget.setText, value))
            else:
                if not widget.minimum() <= value <= widget.maximum():
                    break
                updates.append((widget.setValue, value))
        else:
            for setter, value in updates:
                setter(value)
            self._check_dirty()
            self._match_profile(name)
            return
        self._match_profile()
        QMessageBox.warning(self, "无法使用方案", "方案中的参数无效，请重新保存。")

    def _on_segment_clicked(self, idx: int):
        self.stack.setCurrentIndex(idx)

    def set_current_kind(self, kind: str):
        kind_map = {"video": 0, "image": 1, "mixed": 2}
        idx = kind_map.get(kind, 0)
        btn = self.btn_group.button(idx)
        if btn:
            btn.setChecked(True)
        self.stack.setCurrentIndex(idx)

    def set_inline_mode(self, enabled: bool, kind: str = "video"):
        """Hide the page-level header rows when embedded in an upload workbench."""
        self._inline_mode = bool(enabled)
        self.segment_card.setVisible(not self._inline_mode)
        self.profiles_row.setVisible(not self._inline_mode)
        self.shared_card.setVisible(not self._inline_mode)
        if self._inline_mode:
            self.set_current_kind(kind)

    def profile_names(self, kind: str) -> list[str]:
        return list(self.preferences.upload_profiles.get(kind, {}))

    def active_profile(self, kind: str) -> str:
        self.set_current_kind(kind)
        self._refresh_profiles()
        return self.profile.currentText()

    def apply_profile(self, kind: str, name: str):
        self.set_current_kind(kind)
        self._refresh_profiles()
        idx = self.profile.findText(name)
        if idx >= 0:
            self._apply_profile(idx)

    def save_named_profile(self, kind: str, name: str):
        self.set_current_kind(kind)
        self._store_profile(name, self._profile_fields())

    # ------------------ VIDEO ------------------
    def _build_video_subpanel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 1. Target
        card1, l1 = self.create_card("Telegram 上传目标")
        self.video_target_editor = TelegramTargetEditor("video", self)
        self.video_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.video_target_editor)
        layout.addWidget(card1)

        # 2. Scan & Sort
        card2, l2 = self.create_card("扫描与排序")
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.video_read_dates = QCheckBox("读取视频日期信息（EXIF / 媒体创建日期）")
        f2.addRow("日期读取", self.video_read_dates)

        self.video_missing_date = QComboBox()
        self.video_missing_date.addItem("使用文件修改时间", "mtime")
        self.video_missing_date.addItem("停止并提示缺失日期", "error")
        f2.addRow("缺失日期", self.video_missing_date)

        self.video_media_creation = QCheckBox("读取媒体创建日期")
        f2.addRow("媒体日期", self.video_media_creation)

        self.video_sort = QComboBox()
        self.video_sort.addItem("按修改时间", "mtime")
        self.video_sort.addItem("按文件夹和文件名（自然数字，从小到大）", "name")
        f2.addRow("扫描排序", self.video_sort)

        self.video_read_dates.toggled.connect(self._update_video_date_fields)
        self.video_read_dates.toggled.connect(self._check_dirty)
        self.video_missing_date.currentIndexChanged.connect(self._check_dirty)
        self.video_media_creation.toggled.connect(self._check_dirty)
        self.video_sort.currentIndexChanged.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Album Packaging
        card3, l3 = self.create_card("Album 相册分组与标题")
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.video_group_mode = QComboBox()
        self.video_group_mode.addItem("按日期分组", "date")
        self.video_group_mode.addItem("按扫描顺序固定分组", "fixed")
        f3.addRow("分组方式", self.video_group_mode)

        self.video_album = self._album_size_spin()
        f3.addRow("每组文件数", self.video_album)

        self.video_group_title = QCheckBox("显示组标题（如 Album 1、25-06）")
        f3.addRow("组标题", self.video_group_title)
        self._add_caption_numbering_row(f3, "video")

        self.video_filenames = QCheckBox("标题包含文件名列表")
        f3.addRow("文件名列表", self.video_filenames)

        self.video_filename_numbers = QCheckBox("文件名显示序号（1、2、3…）")
        f3.addRow("文件名格式", self.video_filename_numbers)

        self.video_separator = QLineEdit()
        f3.addRow("标题分隔符", self.video_separator)
        self._add_caption_style_rows(f3, "video")

        self.video_group_mode.currentIndexChanged.connect(self._check_dirty)
        self.video_album.valueChanged.connect(self._check_dirty)
        self.video_group_title.toggled.connect(self._check_dirty)
        self.video_filenames.toggled.connect(self._check_dirty)
        self.video_filename_numbers.toggled.connect(self._check_dirty)
        self.video_separator.textChanged.connect(self._check_dirty)

        l3.addLayout(f3)
        layout.addWidget(card3)

        # 4. Preprocessing
        card4, l4 = self.create_card("上传前处理")
        f4 = QFormLayout()
        f4.setSpacing(10)
        self.video_compat_policy = QComboBox()
        self.video_compat_policy.addItem("兼容重新封装（remux，推荐）：MKV/AVI/TS 等临时无损重新封装为 MP4", "remux")
        self.video_compat_policy.addItem("仅原生格式（original）：仅允许 MP4/MOV/M4V 直接上传", "original")
        self.video_compat_policy.setToolTip(
            "MP4、MOV、M4V 等原生兼容视频将直接使用原文件上传；\n"
            "对符合条件的 MKV、AVI、TS、MTS、M2TS，将临时无损重新封装为 MP4。\n"
            "原文件不会被修改。"
        )
        f4.addRow("视频兼容处理", self.video_compat_policy)

        self.video_thumbnail = QCheckBox("生成视频缩略图")
        f4.addRow("缩略图", self.video_thumbnail)
        self.video_thumbnail_style = self._thumbnail_style_combo()
        self.video_thumbnail_timestamp = self._thumbnail_timestamp_spin()
        thumb_row = QHBoxLayout()
        thumb_row.setSpacing(8)
        thumb_row.addWidget(QLabel("样式"))
        thumb_row.addWidget(self.video_thumbnail_style)
        thumb_row.addSpacing(8)
        thumb_row.addWidget(QLabel("截图时间"))
        thumb_row.addWidget(self.video_thumbnail_timestamp)
        thumb_row.addStretch(1)
        f4.addRow("", thumb_row)
        self.video_validate_media = QCheckBox("上传前验证全部媒体可读性")
        f4.addRow("预检验证", self.video_validate_media)

        self.video_compat_policy.currentIndexChanged.connect(self._check_dirty)
        self.video_thumbnail.toggled.connect(self._check_dirty)
        self.video_thumbnail.toggled.connect(self._update_video_thumbnail_fields)
        self.video_thumbnail_style.currentIndexChanged.connect(self._check_dirty)
        self.video_thumbnail_timestamp.valueChanged.connect(self._check_dirty)
        self.video_validate_media.toggled.connect(self._check_dirty)

        l4.addLayout(f4)
        layout.addWidget(card4)

        layout.addStretch(1)
        return container

    def _update_video_date_fields(self):
        enabled = self.video_read_dates.isChecked()
        self.video_missing_date.setEnabled(enabled)
        self.video_media_creation.setEnabled(enabled)
        self.video_sort.setEnabled(enabled)
        self.video_group_mode.setEnabled(enabled)
        if not enabled:
            name_idx = self.video_sort.findData("name")
            fixed_idx = self.video_group_mode.findData("fixed")
            if name_idx >= 0:
                self.video_sort.setCurrentIndex(name_idx)
            if fixed_idx >= 0:
                self.video_group_mode.setCurrentIndex(fixed_idx)

    # ------------------ IMAGE ------------------
    def _build_image_subpanel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 1. Target
        card1, l1 = self.create_card("Telegram 上传目标")
        self.image_target_editor = TelegramTargetEditor("image", self)
        self.image_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.image_target_editor)
        layout.addWidget(card1)

        # 2. Sort & Album
        card2, l2 = self.create_card("排序与 Album 分组")
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.image_sort = QComboBox()
        self.image_sort.addItem("修改时间（从旧到新）", "mtime")
        self.image_sort.addItem("修改时间（从新到旧）", "mtime_desc")
        self.image_sort.addItem("拍摄时间（从旧到新）", "taken")
        self.image_sort.addItem("拍摄时间（从新到旧）", "taken_desc")
        self.image_sort.addItem("按文件夹和文件名（自然数字，从小到大）", "name")
        self.image_sort.setToolTip("按拍摄时间排序时优先读取 EXIF，缺失时使用文件修改时间。")
        f2.addRow("排序方式", self.image_sort)

        self.image_group_mode = QComboBox()
        self.image_group_mode.addItem("按扫描顺序固定分组", "fixed")
        self.image_group_mode.addItem("按月分组", "month")
        self.image_group_mode.addItem("按天分组", "day")
        self.image_group_mode.setToolTip("按排序所用的时间分组。按文件名排序时使用修改时间。")
        f2.addRow("分组方式", self.image_group_mode)

        self.image_album = self._album_size_spin()
        f2.addRow("每组图片数", self.image_album)

        self.image_numbering = QCheckBox("显示组标题（编号或日期）")
        f2.addRow("组标题", self.image_numbering)
        self._add_caption_numbering_row(f2, "image")

        self.image_separator = QLineEdit()
        f2.addRow("标题分隔符", self.image_separator)

        self.image_filenames = QCheckBox("Caption 包含文件名列表")
        f2.addRow("文件名列表", self.image_filenames)
        self._add_caption_style_rows(f2, "image")

        self.image_sort.currentIndexChanged.connect(self._check_dirty)
        self.image_group_mode.currentIndexChanged.connect(self._check_dirty)
        self.image_album.valueChanged.connect(self._check_dirty)
        self.image_numbering.toggled.connect(self._check_dirty)
        self.image_separator.textChanged.connect(self._check_dirty)
        self.image_filenames.toggled.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Preprocessing
        card3, l3 = self.create_card("上传前处理")
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.image_validate_media = QCheckBox("上传前验证全部图片可读性")
        f3.addRow("预检验证", self.image_validate_media)

        self.image_validate_media.toggled.connect(self._check_dirty)

        l3.addLayout(f3)

        image_hint = QLabel(
            "支持的静态图片在格式、尺寸、长宽比或文件大小不符合 Telegram Photo 要求时，"
            "会自动生成兼容的缓存副本后上传，原文件不会被修改。"
        )
        image_hint.setObjectName("mutedLabel")
        image_hint.setWordWrap(True)
        l3.addWidget(image_hint)

        layout.addWidget(card3)

        layout.addStretch(1)
        return container

    # ------------------ MIXED ------------------
    def _build_mixed_subpanel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 1. Target
        card1, l1 = self.create_card("Telegram 上传目标")
        self.mixed_target_editor = TelegramTargetEditor("mixed", self)
        self.mixed_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.mixed_target_editor)
        layout.addWidget(card1)

        # 2. Sort & Album
        card2, l2 = self.create_card("排序与 Album 分组")
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.mixed_sort = QComboBox()
        self.mixed_sort.addItem("按文件夹和文件名（自然数字，从小到大）", "name")
        self.mixed_sort.addItem("按文件修改时间（从旧到新）", "mtime")
        f2.addRow("排序方式", self.mixed_sort)

        self.mixed_album = self._album_size_spin()
        f2.addRow("每组媒体数", self.mixed_album)

        self.mixed_group_title = QCheckBox("显示组标题（文件夹名称）")
        f2.addRow("组标题", self.mixed_group_title)
        self._add_caption_numbering_row(f2, "mixed")

        self.mixed_filenames = QCheckBox("Caption 包含文件名列表")
        f2.addRow("文件名列表", self.mixed_filenames)

        self.mixed_filename_numbers = QCheckBox("文件名显示序号（1、2、3…）")
        f2.addRow("文件名格式", self.mixed_filename_numbers)

        self.mixed_separator = QLineEdit()
        f2.addRow("标题分隔符", self.mixed_separator)
        self._add_caption_style_rows(f2, "mixed")

        self.mixed_sort.currentIndexChanged.connect(self._check_dirty)
        self.mixed_album.valueChanged.connect(self._check_dirty)
        self.mixed_group_title.toggled.connect(self._check_dirty)
        self.mixed_filenames.toggled.connect(self._check_dirty)
        self.mixed_filename_numbers.toggled.connect(self._check_dirty)
        self.mixed_separator.textChanged.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Preprocessing
        card3, l3 = self.create_card("上传前处理")
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.mixed_thumbnail = QCheckBox("视频生成缩略图")
        f3.addRow("缩略图", self.mixed_thumbnail)
        self.mixed_thumbnail_style = self._thumbnail_style_combo()
        self.mixed_thumbnail_timestamp = self._thumbnail_timestamp_spin()
        thumb_row = QHBoxLayout()
        thumb_row.setSpacing(8)
        thumb_row.addWidget(QLabel("样式"))
        thumb_row.addWidget(self.mixed_thumbnail_style)
        thumb_row.addSpacing(8)
        thumb_row.addWidget(QLabel("截图时间"))
        thumb_row.addWidget(self.mixed_thumbnail_timestamp)
        thumb_row.addStretch(1)
        f3.addRow("", thumb_row)

        self.mixed_validate_media = QCheckBox("上传前验证全部媒体可读性")
        f3.addRow("预检验证", self.mixed_validate_media)

        self.mixed_thumbnail.toggled.connect(self._check_dirty)
        self.mixed_thumbnail.toggled.connect(self._update_mixed_thumbnail_fields)
        self.mixed_thumbnail_style.currentIndexChanged.connect(self._check_dirty)
        self.mixed_thumbnail_timestamp.valueChanged.connect(self._check_dirty)
        self.mixed_validate_media.toggled.connect(self._check_dirty)

        l3.addLayout(f3)
        layout.addWidget(card3)

        layout.addStretch(1)
        return container

    @staticmethod
    def _album_size_spin() -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(1, 10)
        return spin

    @staticmethod
    def _caption_prefix_edit() -> QLineEdit:
        edit = QLineEdit("Album")
        edit.setFixedWidth(96)
        edit.setMaxLength(24)
        edit.setPlaceholderText("Album")
        edit.setAccessibleName("标题前缀")
        edit.setToolTip("组标题前缀，例如 Album 或 合集；留空时使用 Album")
        return edit

    @staticmethod
    def _caption_number_start_spin() -> QSpinBox:
        spin = RoundedSpinBox()
        spin.setRange(1, 9999)
        spin.setValue(1)
        spin.setFixedWidth(118)
        spin.setAccessibleName("起始编号")
        spin.setToolTip("第一组的编号，随后依次递增；例如起始编号 5 → 合集 5、合集 6…")
        return spin

    def _add_caption_numbering_row(self, form: QFormLayout, prefix: str):
        numbering = QCheckBox("启用标题编号")
        numbering.setToolTip(
            "开启后按“前缀 + 起始编号”为上传组标题统一编号（如 合集 1、合集 2…）；"
            "关闭时沿用原有日期/固定分组标签"
        )
        prefix_edit = self._caption_prefix_edit()
        start_spin = self._caption_number_start_spin()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(numbering)
        row.addSpacing(SPACE["sm"])
        row.addWidget(QLabel("前缀"))
        row.addWidget(prefix_edit)
        row.addSpacing(SPACE["sm"])
        row.addWidget(QLabel("起始编号"))
        row.addWidget(start_spin)
        row.addStretch(1)
        form.addRow("标题编号", row)
        setattr(self, f"{prefix}_caption_numbering_enabled", numbering)
        setattr(self, f"{prefix}_caption_prefix", prefix_edit)
        setattr(self, f"{prefix}_caption_number_start", start_spin)
        numbering.toggled.connect(self._check_dirty)
        prefix_edit.textChanged.connect(self._check_dirty)
        start_spin.valueChanged.connect(self._check_dirty)

    def _add_caption_style_rows(self, form: QFormLayout, prefix: str):
        group_row = CaptionStyleRow("组标题样式")
        filename_row = CaptionStyleRow("文件名样式")
        for row in (group_row, filename_row):
            row.changed.connect(self._on_caption_style_changed)
            form.addRow(row)
        setattr(self, f"{prefix}_group_style_row", group_row)
        setattr(self, f"{prefix}_filename_style_row", filename_row)

    def _on_caption_style_changed(self):
        """Keep the shared Telegram caption styles synced across upload kinds."""
        kind = self._profile_kind()
        group = list(getattr(self, f"{kind}_group_style_row").styles())
        filename = list(getattr(self, f"{kind}_filename_style_row").styles())
        for other in ("video", "image", "mixed"):
            if other == kind:
                continue
            other_group = getattr(self, f"{other}_group_style_row")
            other_files = getattr(self, f"{other}_filename_style_row")
            other_group.blockSignals(True)
            other_files.blockSignals(True)
            other_group.set_styles(group)
            other_files.set_styles(filename)
            other_group.blockSignals(False)
            other_files.blockSignals(False)
        self._check_dirty()

    @staticmethod
    def _thumbnail_style_combo() -> QComboBox:
        combo = QComboBox()
        combo.addItem("单帧截图", "single")
        combo.setFixedWidth(168)
        combo.setToolTip("按截图时间取单帧作为视频封面，原视频不变。")
        return combo

    @staticmethod
    def _thumbnail_timestamp_spin() -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        spin.setRange(0.0, 7 * 24 * 60 * 60)
        spin.setDecimals(2)
        spin.setSingleStep(0.01)
        spin.setSuffix(" 秒")
        spin.setValue(1.0)
        spin.setFixedWidth(120)
        return spin

    def _update_video_thumbnail_fields(self):
        enabled = self.video_thumbnail.isChecked()
        self.video_thumbnail_style.setEnabled(enabled)
        self.video_thumbnail_timestamp.setEnabled(enabled)

    def _update_mixed_thumbnail_fields(self):
        enabled = self.mixed_thumbnail.isChecked()
        self.mixed_thumbnail_style.setEnabled(enabled)
        self.mixed_thumbnail_timestamp.setEnabled(enabled)

    # ------------------ LOAD & DIRTY ------------------
    def load(self):
        self._loading_shared = True
        self.blockSignals(True)
        self.prefetch_enabled.setChecked(bool(_cfg("PREFETCH_NEXT_ALBUM", True)))
        self.prefetch_slots.setValue(int(_cfg("PREFETCH_SLOTS", 3)))
        self._prefetch_budget_bytes = int(_cfg("PREFETCH_MAX_BYTES", 8 * 1024 ** 3))
        self.prefetch_budget.setValue((self._prefetch_budget_bytes + 1024 ** 2 - 1) // 1024 ** 2)
        # 1. Video
        self.video_target_editor.load("video")
        read_dates = bool(_cfg("VIDEO_READ_DATES", True))
        self.video_read_dates.setChecked(read_dates)
        idx = self.video_missing_date.findData(_cfg("VIDEO_MISSING_DATE_POLICY", "mtime"))
        self.video_missing_date.setCurrentIndex(idx if idx >= 0 else 0)
        self.video_media_creation.setChecked(bool(_cfg("VIDEO_READ_MEDIA_CREATION_DATE", True)))
        idx = self.video_sort.findData(_cfg("VIDEO_SORT_MODE", "mtime"))
        self.video_sort.setCurrentIndex(idx if idx >= 0 else 0)

        idx = self.video_group_mode.findData(_cfg("VIDEO_GROUP_MODE", "date"))
        self.video_group_mode.setCurrentIndex(idx if idx >= 0 else 0)
        self.video_album.setValue(int(_cfg("VIDEO_ALBUM_SIZE", 10)))
        self.video_group_title.setChecked(bool(_cfg("VIDEO_CAPTION_INCLUDE_GROUP_TITLE", True)))
        self.video_caption_numbering_enabled.setChecked(bool(_cfg("VIDEO_CAPTION_NUMBERING_ENABLED", False)))
        self.video_caption_prefix.setText(str(_cfg("VIDEO_CAPTION_PREFIX", "Album")))
        self.video_caption_number_start.setValue(int(_cfg("VIDEO_CAPTION_NUMBER_START", 1)))
        self.video_filenames.setChecked(bool(_cfg("VIDEO_CAPTION_INCLUDE_FILENAMES", False)))
        self.video_filename_numbers.setChecked(bool(_cfg("VIDEO_CAPTION_INCLUDE_FILENAME_NUMBERS", True)))
        self.video_separator.setText(str(_cfg("VIDEO_ALBUM_CAPTION_SEPARATOR", " · ")))
        self.video_thumbnail.setChecked(bool(_cfg("VIDEO_GENERATE_THUMBNAIL", True)))
        idx = self.video_thumbnail_style.findData(_cfg("VIDEO_THUMBNAIL_STYLE", "single"))
        self.video_thumbnail_style.setCurrentIndex(idx if idx >= 0 else 0)
        self.video_thumbnail_timestamp.setValue(
            float(_cfg("VIDEO_THUMBNAIL_TIMESTAMP_SECONDS", 1.0))
        )
        self.video_validate_media.setChecked(
            bool(_cfg("VIDEO_VERIFY_ALL_METADATA", _cfg("VIDEO_VALIDATE_MEDIA", False)))
        )
        compat_policy = str(
            _cfg("VIDEO_COMPATIBILITY_POLICY", _cfg("VIDEO_TRANSCODE_POLICY", "remux"))
        ).strip().lower()
        if compat_policy == "transcode":
            compat_policy = "remux"
        idx = self.video_compat_policy.findData(compat_policy)
        self.video_compat_policy.setCurrentIndex(idx if idx >= 0 else 0)
        self._update_video_date_fields()

        # 2. Image
        self.image_target_editor.load("image")
        conf_sort = str(_cfg("IMAGE_SORT_MODE", "mtime")).strip().lower()
        if conf_sort == "path":
            conf_sort = "name"
        idx = self.image_sort.findData(conf_sort)
        self.image_sort.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.image_group_mode.findData(_cfg("IMAGE_GROUP_MODE", "fixed"))
        self.image_group_mode.setCurrentIndex(max(0, idx))
        self.image_album.setValue(int(_cfg("IMAGE_ALBUM_SIZE", 10)))
        self.image_numbering.setChecked(bool(_cfg("IMAGE_ALBUM_NUMBERING", True)))
        self.image_caption_numbering_enabled.setChecked(bool(_cfg("IMAGE_CAPTION_NUMBERING_ENABLED", False)))
        self.image_caption_prefix.setText(str(_cfg("IMAGE_CAPTION_PREFIX", "Album")))
        self.image_caption_number_start.setValue(int(_cfg("IMAGE_ALBUM_NUMBER_START", 1)))
        self.image_separator.setText(str(_cfg("IMAGE_ALBUM_CAPTION_SEPARATOR", " · ")))
        self.image_filenames.setChecked(bool(_cfg("IMAGE_CAPTION_INCLUDE_FILENAMES", False)))
        self.image_validate_media.setChecked(
            bool(_cfg("IMAGE_VERIFY_ALL_IMAGES", _cfg("IMAGE_VALIDATE_MEDIA", False)))
        )

        # 3. Mixed
        self.mixed_target_editor.load("mixed")
        idx = self.mixed_sort.findData(_cfg("MIXED_SORT_MODE", "name"))
        self.mixed_sort.setCurrentIndex(idx if idx >= 0 else 0)
        self.mixed_album.setValue(int(_cfg("MIXED_ALBUM_SIZE", 10)))
        self.mixed_group_title.setChecked(bool(_cfg("MIXED_CAPTION_INCLUDE_GROUP_TITLE", True)))
        self.mixed_caption_numbering_enabled.setChecked(bool(_cfg("MIXED_CAPTION_NUMBERING_ENABLED", False)))
        self.mixed_caption_prefix.setText(str(_cfg("MIXED_CAPTION_PREFIX", "Album")))
        self.mixed_caption_number_start.setValue(int(_cfg("MIXED_CAPTION_NUMBER_START", 1)))
        self.mixed_filenames.setChecked(bool(_cfg("MIXED_CAPTION_INCLUDE_FILENAMES", False)))
        self.mixed_filename_numbers.setChecked(bool(_cfg("MIXED_CAPTION_INCLUDE_FILENAME_NUMBERS", True)))
        self.mixed_separator.setText(str(_cfg("MIXED_ALBUM_CAPTION_SEPARATOR", " · ")))
        self.mixed_thumbnail.setChecked(bool(_cfg("MIXED_GENERATE_THUMBNAIL", True)))
        idx = self.mixed_thumbnail_style.findData(_cfg("MIXED_THUMBNAIL_STYLE", "single"))
        self.mixed_thumbnail_style.setCurrentIndex(idx if idx >= 0 else 0)
        self.mixed_thumbnail_timestamp.setValue(
            float(_cfg("MIXED_THUMBNAIL_TIMESTAMP_SECONDS", 1.0))
        )
        self.mixed_validate_media.setChecked(
            bool(_cfg("MIXED_VERIFY_MEDIA", _cfg("MIXED_VALIDATE_MEDIA", False)))
        )

        self.blockSignals(False)
        self.shared_dir_check.setChecked(bool(getattr(self.preferences, "shared_source_dir", False)))
        self.shared_dir_edit.setText(str(getattr(self.preferences, "shared_source_path", "") or ""))
        self.shared_dir_edit.setEnabled(self.shared_dir_check.isChecked())
        self.shared_dir_browse.setEnabled(self.shared_dir_check.isChecked())
        self._loading_shared = False
        self._update_video_thumbnail_fields()
        self._update_mixed_thumbnail_fields()
        group_styles = _cfg("CAPTION_GROUP_TITLE_STYLES", ()) or ()
        filename_styles = _cfg("CAPTION_FILENAME_STYLES", ()) or ()
        for kind in ("video", "image", "mixed"):
            getattr(self, f"{kind}_group_style_row").blockSignals(True)
            getattr(self, f"{kind}_filename_style_row").blockSignals(True)
            getattr(self, f"{kind}_group_style_row").set_styles(group_styles)
            getattr(self, f"{kind}_filename_style_row").set_styles(filename_styles)
            getattr(self, f"{kind}_group_style_row").blockSignals(False)
            getattr(self, f"{kind}_filename_style_row").blockSignals(False)
        self._initial_values = self._current_values_dict()
        self._initial_styles = self._style_values()
        self.mark_clean()
        self._match_profile()

    def _current_values_dict(self) -> dict:
        return {
            "prefetch_enabled": self.prefetch_enabled.isChecked(),
            "prefetch_slots": self.prefetch_slots.value(),
            "prefetch_budget": self.prefetch_budget.value(),
            "video_read_dates": self.video_read_dates.isChecked(),
            "video_missing_date": self.video_missing_date.currentData(),
            "video_media_creation": self.video_media_creation.isChecked(),
            "video_sort": self.video_sort.currentData(),
            "video_group_mode": self.video_group_mode.currentData(),
            "video_album": self.video_album.value(),
            "video_group_title": self.video_group_title.isChecked(),
            "video_caption_numbering_enabled": self.video_caption_numbering_enabled.isChecked(),
            "video_caption_prefix": self.video_caption_prefix.text(),
            "video_caption_number_start": self.video_caption_number_start.value(),
            "video_filenames": self.video_filenames.isChecked(),
            "video_filename_numbers": self.video_filename_numbers.isChecked(),
            "video_separator": self.video_separator.text(),
            "video_thumbnail": self.video_thumbnail.isChecked(),
            "video_thumbnail_style": self.video_thumbnail_style.currentData(),
            "video_thumbnail_timestamp": self.video_thumbnail_timestamp.value(),
            "video_validate_media": self.video_validate_media.isChecked(),
            "video_compat_policy": self.video_compat_policy.currentData(),
            "image_sort": self.image_sort.currentData(),
            "image_group_mode": self.image_group_mode.currentData(),
            "image_album": self.image_album.value(),
            "image_numbering": self.image_numbering.isChecked(),
            "image_caption_numbering_enabled": self.image_caption_numbering_enabled.isChecked(),
            "image_caption_prefix": self.image_caption_prefix.text(),
            "image_caption_number_start": self.image_caption_number_start.value(),
            "image_separator": self.image_separator.text(),
            "image_filenames": self.image_filenames.isChecked(),
            "image_validate_media": self.image_validate_media.isChecked(),
            "mixed_sort": self.mixed_sort.currentData(),
            "mixed_album": self.mixed_album.value(),
            "mixed_group_title": self.mixed_group_title.isChecked(),
            "mixed_caption_numbering_enabled": self.mixed_caption_numbering_enabled.isChecked(),
            "mixed_caption_prefix": self.mixed_caption_prefix.text(),
            "mixed_caption_number_start": self.mixed_caption_number_start.value(),
            "mixed_filenames": self.mixed_filenames.isChecked(),
            "mixed_filename_numbers": self.mixed_filename_numbers.isChecked(),
            "mixed_separator": self.mixed_separator.text(),
            "mixed_thumbnail": self.mixed_thumbnail.isChecked(),
            "mixed_thumbnail_style": self.mixed_thumbnail_style.currentData(),
            "mixed_thumbnail_timestamp": self.mixed_thumbnail_timestamp.value(),
            "mixed_validate_media": self.mixed_validate_media.isChecked(),
        }

    def _style_values(self) -> dict:
        kind = self._profile_kind()
        return {
            ("caption", "group_title_styles"): list(getattr(self, f"{kind}_group_style_row").styles()),
            ("caption", "filename_styles"): list(getattr(self, f"{kind}_filename_style_row").styles()),
        }

    def _check_dirty(self):
        if self.signalsBlocked():
            return
        self._match_profile()
        targets_dirty = (
            self.video_target_editor.is_dirty()
            or self.image_target_editor.is_dirty()
            or self.mixed_target_editor.is_dirty()
        )
        self.set_dirty(
            targets_dirty
            or self._style_values() != self._initial_styles
            or (self._current_values_dict() != self._initial_values)
        )

    def validate(self) -> tuple[bool, str]:
        for editor, name in (
            (self.video_target_editor, "视频"),
            (self.image_target_editor, "图片"),
            (self.mixed_target_editor, "混合"),
        ):
            if not editor.is_dirty():
                continue
            ok, err = editor.validate()
            if not ok:
                return False, f"{name}上传目标错误：{err}"
        return True, ""

    def collect_values(self) -> dict:
        budget = self.prefetch_budget.value()
        values = {
            ("upload", "prefetch_next_album"): self.prefetch_enabled.isChecked(),
            ("upload", "prefetch_slots"): self.prefetch_slots.value(),
            ("upload", "prefetch_max_bytes"): (
                self._prefetch_budget_bytes if budget == self._initial_values.get("prefetch_budget")
                else budget * 1024 ** 2
            ),
        }
        values.update(self._style_values())
        values.update(self.video_target_editor.collect_values("video"))
        values.update(self.image_target_editor.collect_values("image"))
        values.update(self.mixed_target_editor.collect_values("mixed"))

        read_dates = self.video_read_dates.isChecked()
        values.update({
            ("video", "read_dates"): read_dates,
            ("video", "missing_date_policy"): self.video_missing_date.currentData(),
            ("video", "read_media_creation_date"): self.video_media_creation.isChecked(),
            ("video", "sort_mode"): self.video_sort.currentData() if read_dates else "name",
            ("video", "group_mode"): self.video_group_mode.currentData() if read_dates else "fixed",
            ("video", "album_size"): self.video_album.value(),
            ("video", "force_ten_per_album"): (
                self.video_group_mode.currentData() == "fixed" if read_dates else True
            ),
            ("video", "caption_include_group_title"): self.video_group_title.isChecked(),
            ("video", "caption_numbering_enabled"): self.video_caption_numbering_enabled.isChecked(),
            ("video", "caption_prefix"): self.video_caption_prefix.text(),
            ("video", "caption_number_start"): self.video_caption_number_start.value(),
            ("video", "caption_include_filenames"): self.video_filenames.isChecked(),
            ("video", "caption_include_filename_numbers"): self.video_filename_numbers.isChecked(),
            ("video", "album_caption_separator"): self.video_separator.text(),
            ("video", "generate_thumbnail"): self.video_thumbnail.isChecked(),
            ("video", "thumbnail_style"): self.video_thumbnail_style.currentData() or "single",
            ("video", "thumbnail_timestamp_seconds"): round(
                self.video_thumbnail_timestamp.value(),
                2,
            ),
            ("video", "verify_all_metadata_before_upload"): self.video_validate_media.isChecked(),
            ("video", "compatibility_policy"): self.video_compat_policy.currentData() or "remux",
        })

        values.update({
            ("image", "sort_mode"): self.image_sort.currentData(),
            ("image", "group_mode"): self.image_group_mode.currentData(),
            ("image", "album_size"): self.image_album.value(),
            ("image", "album_numbering"): self.image_numbering.isChecked(),
            ("image", "caption_numbering_enabled"): self.image_caption_numbering_enabled.isChecked(),
            ("image", "caption_prefix"): self.image_caption_prefix.text(),
            ("image", "album_number_start"): self.image_caption_number_start.value(),
            ("image", "album_caption_separator"): self.image_separator.text(),
            ("image", "caption_include_filenames"): self.image_filenames.isChecked(),
            ("image", "verify_all_images_before_upload"): self.image_validate_media.isChecked(),
        })

        values.update({
            ("mixed", "sort_mode"): self.mixed_sort.currentData(),
            ("mixed", "album_size"): self.mixed_album.value(),
            ("mixed", "caption_include_group_title"): self.mixed_group_title.isChecked(),
            ("mixed", "caption_numbering_enabled"): self.mixed_caption_numbering_enabled.isChecked(),
            ("mixed", "caption_prefix"): self.mixed_caption_prefix.text(),
            ("mixed", "caption_number_start"): self.mixed_caption_number_start.value(),
            ("mixed", "caption_include_filenames"): self.mixed_filenames.isChecked(),
            ("mixed", "caption_include_filename_numbers"): self.mixed_filename_numbers.isChecked(),
            ("mixed", "album_caption_separator"): self.mixed_separator.text(),
            ("mixed", "generate_thumbnail"): self.mixed_thumbnail.isChecked(),
            ("mixed", "thumbnail_style"): self.mixed_thumbnail_style.currentData() or "single",
            ("mixed", "thumbnail_timestamp_seconds"): round(
                self.mixed_thumbnail_timestamp.value(),
                2,
            ),
            ("mixed", "verify_media_before_upload"): self.mixed_validate_media.isChecked(),
        })
        return values

    def _save_shared_source(self, *_args):
        if getattr(self, "_loading_shared", False):
            return
        enabled = self.shared_dir_check.isChecked()
        path = self.shared_dir_edit.text().strip()
        self.shared_dir_edit.setEnabled(enabled)
        self.shared_dir_browse.setEnabled(enabled)
        if hasattr(self.preferences, "save_shared_source"):
            self.preferences.save_shared_source(enabled, path)
        self.shared_source_changed.emit(enabled, path)

    def _browse_shared_source(self):
        chosen = QFileDialog.getExistingDirectory(
            self, "选择共用媒体目录", self.shared_dir_edit.text().strip()
        )
        if chosen:
            self.shared_dir_edit.setText(chosen)
            self._save_shared_source()

    def set_shared_source_path(self, path: str, *, enabled: bool | None = None):
        """Reflect a directory chosen on an upload page without emitting a loop."""
        self._loading_shared = True
        try:
            if enabled is not None:
                self.shared_dir_check.setChecked(bool(enabled))
            self.shared_dir_edit.setText(str(path or "").strip())
            self.shared_dir_edit.setEnabled(self.shared_dir_check.isChecked())
            self.shared_dir_browse.setEnabled(self.shared_dir_check.isChecked())
        finally:
            self._loading_shared = False

    def mark_clean(self):
        super().mark_clean()
        self.video_target_editor.mark_clean()
        self.image_target_editor.mark_clean()
        self.mixed_target_editor.mark_clean()


__all__ = ["UploadPanel"]
