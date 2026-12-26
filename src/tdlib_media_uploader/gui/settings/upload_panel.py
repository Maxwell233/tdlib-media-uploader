# -*- coding: utf-8 -*-
"""Upload parameters configuration panel for Video, Image, and Mixed media."""

from __future__ import annotations

from ...i18n import tr

from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..components.telegram_target_editor import TelegramTargetEditor
from ..config_service import get_cfg as _cfg
from ..icons import set_themed_icon
from ..preferences import UiPreferences
from .base import SettingsPanel


class UploadPanel(SettingsPanel):
    """Panel managing upload targets and media album packaging rules for video/image/mixed."""

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.preferences = preferences if preferences is not None else UiPreferences()
        self._initial_values = {}

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(14)

        # 1. Top Segmented Switcher: [ 视频 ] [ 图片 ] [ 混合 ]
        segment_card = QWidget()
        segment_layout = QHBoxLayout(segment_card)
        segment_layout.setContentsMargins(0, 0, 0, 0)
        segment_layout.setSpacing(6)

        self.btn_group = QButtonGroup(self)
        self.btn_group.setExclusive(True)

        self.btn_video = QPushButton(tr("视频上传参数"))
        self.btn_image = QPushButton(tr("图片上传参数"))
        self.btn_mixed = QPushButton(tr("混合上传参数"))

        for idx, (btn, icon_name) in enumerate(
            [(self.btn_video, "video"), (self.btn_image, "image"), (self.btn_mixed, "mixed")]
        ):
            btn.setCheckable(True)
            btn.setObjectName("segmentedButton")
            set_themed_icon(btn, icon_name)
            self.btn_group.addButton(btn, idx)
            segment_layout.addWidget(btn)

        segment_layout.addStretch(1)
        main_layout.addWidget(segment_card)

        profiles = QHBoxLayout()
        profiles.addWidget(QLabel(tr("参数方案")))
        self.profile = QComboBox()
        self.profile.setAccessibleName(tr("参数方案"))
        self.profile.setPlaceholderText(tr("当前自定义参数"))
        self.profile.setToolTip(tr("选择方案后点击“保存更改”生效。方案仅包含当前媒体类型的处理、排序和分组参数。"))
        profiles.addWidget(self.profile, 1)
        self.save_profile = QPushButton(tr("另存方案…"))
        self.delete_profile = QPushButton(tr("删除方案"))
        for button in (self.save_profile, self.delete_profile):
            button.setObjectName("secondaryButton")
            profiles.addWidget(button)
        main_layout.addLayout(profiles)

        shared, shared_layout = self.create_card(tr("三种媒体共享的准备队列"))
        queue_form = QFormLayout()
        self.prefetch_enabled = QCheckBox(tr("后台准备后续 Album"))
        self.prefetch_slots = QSpinBox()
        self.prefetch_slots.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.prefetch_slots.setRange(1, 16)
        self.prefetch_budget = QSpinBox()
        self.prefetch_budget.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.prefetch_budget.setRange(1, 1_048_576)
        self.prefetch_budget.setSuffix(" MiB")
        queue_form.addRow(tr("并行准备"), self.prefetch_enabled)
        queue_form.addRow(tr("准备槽位"), self.prefetch_slots)
        queue_form.addRow(tr("准备字节预算"), self.prefetch_budget)
        from ...i18n import label as L
        from ..components.caption_styles import CaptionStyleRow
        self.monitor = QCheckBox(L("上传时显示悬浮窗", "Floating monitor"))
        queue_form.addRow(self.monitor)
        self.title_styles = CaptionStyleRow(L("组标题", "Heading"))
        self.file_styles = CaptionStyleRow(L("文件名", "Files"))
        queue_form.addRow(self.title_styles)
        queue_form.addRow(self.file_styles)
        shared_layout.addLayout(queue_form)
        shared_scroll = QScrollArea()
        shared_scroll.setWidgetResizable(True)
        shared_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        shared_scroll.setWidget(shared)
        shared_scroll.setMaximumHeight(215)
        main_layout.addWidget(shared_scroll)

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

        for event in (self.monitor.toggled, self.title_styles.changed, self.file_styles.changed):
            event.connect(self._check_dirty)
        self.profile.activated.connect(self._apply_profile)
        self.save_profile.clicked.connect(self._save_profile)
        self.delete_profile.clicked.connect(self._delete_profile)
        self.stack.currentChanged.connect(self._refresh_profiles)
        self.load()
        self._refresh_profiles()

    def input_snapshot(self):
        inputs = super().input_snapshot()
        inputs.pop(self.profile, None)
        return inputs

    def _caption_mode_box(self):
        box = QComboBox()
        for label, key in ((tr("纯文本"), "plain"), (tr("简易 Markdown"), "markdown"), ("MarkdownV2", "markdown_v2")):
            box.addItem(label, key)
        box.currentIndexChanged.connect(self._check_dirty)
        return box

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
        if profiles.get(match) != fields:
            match = next((name for name, saved in profiles.items() if saved == fields), None)
        self.profile.setCurrentIndex(self.profile.findText(match) if match else -1)
        self.delete_profile.setEnabled(match is not None)

    def _save_profile(self):
        name, accepted = QInputDialog.getText(self, tr("另存方案"), tr("为当前媒体类型的参数方案命名"))
        if not accepted or not name.strip():
            return
        name = name.strip()
        if name in self.preferences.upload_profiles[self._profile_kind()]:
            if QMessageBox.question(self, tr("覆盖方案"), tr('用当前参数覆盖方案“{0}”？').format(name)) != QMessageBox.StandardButton.Yes:
                return
        self._store_profile(name, self._profile_fields())

    def _delete_profile(self):
        name = self.profile.currentText()
        if name and QMessageBox.question(self, tr("删除方案"), tr('删除方案“{0}”？').format(name)) == QMessageBox.StandardButton.Yes:
            self._store_profile(name, None)

    def _store_profile(self, name, fields):
        try:
            self.preferences.set_upload_profile(self._profile_kind(), name, fields)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, tr("方案保存失败"), str(error))
            return
        self._refresh_profiles()
        if fields is not None:
            self._match_profile(name)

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
        QMessageBox.warning(self, tr("无法使用方案"), tr("方案中的参数无效，请重新保存。"))

    def _on_segment_clicked(self, idx: int):
        self.stack.setCurrentIndex(idx)

    def set_current_kind(self, kind: str):
        kind_map = {"video": 0, "image": 1, "mixed": 2}
        idx = kind_map.get(kind, 0)
        btn = self.btn_group.button(idx)
        if btn:
            btn.setChecked(True)
        self.stack.setCurrentIndex(idx)

    # ------------------ VIDEO ------------------
    def _build_video_subpanel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # 1. Target
        card1, l1 = self.create_card(tr("Telegram 上传目标"))
        self.video_target_editor = TelegramTargetEditor("video", self)
        self.video_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.video_target_editor)
        layout.addWidget(card1)

        # 2. Scan & Sort
        card2, l2 = self.create_card(tr("扫描与排序"))
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.video_read_dates = QCheckBox(tr("读取视频日期信息（EXIF / 媒体创建日期）"))
        f2.addRow(tr("日期读取"), self.video_read_dates)

        self.video_missing_date = QComboBox()
        self.video_missing_date.addItem(tr("使用文件修改时间"), "mtime")
        self.video_missing_date.addItem(tr("停止并提示缺失日期"), "error")
        f2.addRow(tr("缺失日期"), self.video_missing_date)

        self.video_media_creation = QCheckBox(tr("读取媒体创建日期"))
        f2.addRow(tr("媒体日期"), self.video_media_creation)

        self.video_sort = QComboBox()
        self.video_sort.addItem(tr("按修改时间"), "mtime")
        self.video_sort.addItem(tr("按文件夹和文件名（自然数字，从小到大）"), "name")
        f2.addRow(tr("扫描排序"), self.video_sort)

        self.video_read_dates.toggled.connect(self._update_video_date_fields)
        self.video_read_dates.toggled.connect(self._check_dirty)
        self.video_missing_date.currentIndexChanged.connect(self._check_dirty)
        self.video_media_creation.toggled.connect(self._check_dirty)
        self.video_sort.currentIndexChanged.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Album Packaging
        card3, l3 = self.create_card(tr("Album 相册分组与标题"))
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.video_group_mode = QComboBox()
        self.video_group_mode.addItem(tr("按日期分组"), "date")
        self.video_group_mode.addItem(tr("按扫描顺序固定分组"), "fixed")
        f3.addRow(tr("分组方式"), self.video_group_mode)

        self.video_album = self._album_size_spin()
        f3.addRow(tr("每组文件数"), self.video_album)

        self.video_group_title = QCheckBox(tr("显示组标题（如 Album 1、25-06）"))
        f3.addRow(tr("组标题"), self.video_group_title)

        self.video_filenames = QCheckBox(tr("标题包含文件名列表"))
        f3.addRow(tr("文件名列表"), self.video_filenames)

        self.video_filename_numbers = QCheckBox(tr("文件名显示序号（1、2、3…）"))
        f3.addRow(tr("文件名格式"), self.video_filename_numbers)

        self.video_separator = QLineEdit()
        f3.addRow(tr("标题分隔符"), self.video_separator)
        self.video_caption_mode = self._caption_mode_box()
        f3.addRow(tr("新标题默认格式"), self.video_caption_mode)

        self.video_group_mode.currentIndexChanged.connect(self._check_dirty)
        self.video_album.valueChanged.connect(self._check_dirty)
        self.video_group_title.toggled.connect(self._check_dirty)
        self.video_filenames.toggled.connect(self._check_dirty)
        self.video_filename_numbers.toggled.connect(self._check_dirty)
        self.video_separator.textChanged.connect(self._check_dirty)

        l3.addLayout(f3)
        layout.addWidget(card3)

        # 4. Preprocessing
        card4, l4 = self.create_card(tr("上传前处理"))
        f4 = QFormLayout()
        f4.setSpacing(10)
        self.video_compat_policy = QComboBox()
        self.video_compat_policy.addItem(tr("兼容重新封装（remux，推荐）：MKV/AVI/TS 等临时无损重新封装为 MP4"), "remux")
        self.video_compat_policy.addItem(tr("仅原生格式（original）：仅允许 MP4/MOV/M4V 直接上传"), "original")
        self.video_compat_policy.setToolTip(
            tr("MP4、MOV、M4V 等原生兼容视频将直接使用原文件上传；\n"
            "对符合条件的 MKV、AVI、TS、MTS、M2TS，将临时无损重新封装为 MP4。\n"
            "原文件不会被修改。")
        )
        f4.addRow(tr("视频兼容处理"), self.video_compat_policy)

        self.video_thumbnail = QCheckBox(tr("生成视频缩略图"))
        f4.addRow(tr("缩略图"), self.video_thumbnail)
        self.video_thumbnail_timestamp = self._thumbnail_timestamp_spin()
        f4.addRow(tr("截图时间"), self.video_thumbnail_timestamp)
        self.video_validate_media = QCheckBox(tr("上传前验证全部媒体可读性"))
        f4.addRow(tr("预检验证"), self.video_validate_media)

        self.video_compat_policy.currentIndexChanged.connect(self._check_dirty)
        self.video_thumbnail.toggled.connect(self._check_dirty)
        self.video_thumbnail.toggled.connect(self._update_video_thumbnail_fields)
        self.video_thumbnail_timestamp.valueChanged.connect(self._check_dirty)
        self.video_validate_media.toggled.connect(self._check_dirty)

        l4.addLayout(f4)
        layout.addWidget(card4)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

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
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # 1. Target
        card1, l1 = self.create_card(tr("Telegram 上传目标"))
        self.image_target_editor = TelegramTargetEditor("image", self)
        self.image_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.image_target_editor)
        layout.addWidget(card1)

        # 2. Sort & Album
        card2, l2 = self.create_card(tr("排序与 Album 分组"))
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.image_sort = QComboBox()
        self.image_sort.addItem(tr("修改时间（从旧到新）"), "mtime")
        self.image_sort.addItem(tr("修改时间（从新到旧）"), "mtime_desc")
        self.image_sort.addItem(tr("拍摄时间（从旧到新）"), "taken")
        self.image_sort.addItem(tr("拍摄时间（从新到旧）"), "taken_desc")
        self.image_sort.addItem(tr("按文件夹和文件名（自然数字，从小到大）"), "name")
        self.image_sort.setToolTip(tr("按拍摄时间排序时优先读取 EXIF，缺失时使用文件修改时间。"))
        f2.addRow(tr("排序方式"), self.image_sort)

        self.image_group_mode = QComboBox()
        self.image_group_mode.addItem(tr("按扫描顺序固定分组"), "fixed")
        self.image_group_mode.addItem(tr("按月分组"), "month")
        self.image_group_mode.addItem(tr("按天分组"), "day")
        self.image_group_mode.setToolTip(tr("按排序所用的时间分组。按文件名排序时使用修改时间。"))
        f2.addRow(tr("分组方式"), self.image_group_mode)

        self.image_album = self._album_size_spin()
        f2.addRow(tr("每组图片数"), self.image_album)

        self.image_numbering = QCheckBox(tr("显示组标题（编号或日期）"))
        f2.addRow(tr("组标题"), self.image_numbering)

        self.image_separator = QLineEdit()
        f2.addRow(tr("标题分隔符"), self.image_separator)
        self.image_caption_mode = self._caption_mode_box()
        f2.addRow(tr("新标题默认格式"), self.image_caption_mode)

        self.image_filenames = QCheckBox(tr("Caption 包含文件名列表"))
        f2.addRow(tr("文件名列表"), self.image_filenames)

        self.image_sort.currentIndexChanged.connect(self._check_dirty)
        self.image_group_mode.currentIndexChanged.connect(self._check_dirty)
        self.image_album.valueChanged.connect(self._check_dirty)
        self.image_numbering.toggled.connect(self._check_dirty)
        self.image_separator.textChanged.connect(self._check_dirty)
        self.image_filenames.toggled.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Preprocessing
        card3, l3 = self.create_card(tr("上传前处理"))
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.image_validate_media = QCheckBox(tr("上传前验证全部图片可读性"))
        f3.addRow(tr("预检验证"), self.image_validate_media)

        self.image_validate_media.toggled.connect(self._check_dirty)

        l3.addLayout(f3)

        image_hint = QLabel(
            tr("支持的静态图片在格式、尺寸、长宽比或文件大小不符合 Telegram Photo 要求时，"
            "会自动生成兼容的缓存副本后上传，原文件不会被修改。")
        )
        image_hint.setObjectName("mutedLabel")
        image_hint.setWordWrap(True)
        l3.addWidget(image_hint)

        layout.addWidget(card3)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    # ------------------ MIXED ------------------
    def _build_mixed_subpanel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # 1. Target
        card1, l1 = self.create_card(tr("Telegram 上传目标"))
        self.mixed_target_editor = TelegramTargetEditor("mixed", self)
        self.mixed_target_editor.changed.connect(self._check_dirty)
        l1.addWidget(self.mixed_target_editor)
        layout.addWidget(card1)

        # 2. Sort & Album
        card2, l2 = self.create_card(tr("排序与 Album 分组"))
        f2 = QFormLayout()
        f2.setSpacing(10)

        self.mixed_sort = QComboBox()
        self.mixed_sort.addItem(tr("按文件夹和文件名（自然数字，从小到大）"), "name")
        self.mixed_sort.addItem(tr("按文件修改时间（从旧到新）"), "mtime")
        f2.addRow(tr("排序方式"), self.mixed_sort)

        self.mixed_album = self._album_size_spin()
        f2.addRow(tr("每组媒体数"), self.mixed_album)

        self.mixed_group_title = QCheckBox(tr("显示组标题（文件夹名称）"))
        f2.addRow(tr("组标题"), self.mixed_group_title)

        self.mixed_filenames = QCheckBox(tr("Caption 包含文件名列表"))
        f2.addRow(tr("文件名列表"), self.mixed_filenames)

        self.mixed_filename_numbers = QCheckBox(tr("文件名显示序号（1、2、3…）"))
        f2.addRow(tr("文件名格式"), self.mixed_filename_numbers)

        self.mixed_separator = QLineEdit()
        f2.addRow(tr("标题分隔符"), self.mixed_separator)
        self.mixed_caption_mode = self._caption_mode_box()
        f2.addRow(tr("新标题默认格式"), self.mixed_caption_mode)

        self.mixed_sort.currentIndexChanged.connect(self._check_dirty)
        self.mixed_album.valueChanged.connect(self._check_dirty)
        self.mixed_group_title.toggled.connect(self._check_dirty)
        self.mixed_filenames.toggled.connect(self._check_dirty)
        self.mixed_filename_numbers.toggled.connect(self._check_dirty)
        self.mixed_separator.textChanged.connect(self._check_dirty)

        l2.addLayout(f2)
        layout.addWidget(card2)

        # 3. Preprocessing
        card3, l3 = self.create_card(tr("上传前处理"))
        f3 = QFormLayout()
        f3.setSpacing(10)

        self.mixed_thumbnail = QCheckBox(tr("视频生成缩略图"))
        f3.addRow(tr("缩略图"), self.mixed_thumbnail)
        self.mixed_thumbnail_timestamp = self._thumbnail_timestamp_spin()
        f3.addRow(tr("截图时间"), self.mixed_thumbnail_timestamp)

        self.mixed_validate_media = QCheckBox(tr("上传前验证全部媒体可读性"))
        f3.addRow(tr("预检验证"), self.mixed_validate_media)

        self.mixed_thumbnail.toggled.connect(self._check_dirty)
        self.mixed_thumbnail.toggled.connect(self._update_mixed_thumbnail_fields)
        self.mixed_thumbnail_timestamp.valueChanged.connect(self._check_dirty)
        self.mixed_validate_media.toggled.connect(self._check_dirty)

        l3.addLayout(f3)
        layout.addWidget(card3)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    @staticmethod
    def _album_size_spin() -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(1, 10)
        return spin

    @staticmethod
    def _thumbnail_timestamp_spin() -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        spin.setRange(0.0, 7 * 24 * 60 * 60)
        spin.setDecimals(2)
        spin.setSingleStep(0.01)
        spin.setSuffix(tr(" 秒"))
        spin.setValue(1.0)
        return spin

    def _update_video_thumbnail_fields(self):
        self.video_thumbnail_timestamp.setEnabled(self.video_thumbnail.isChecked())

    def _update_mixed_thumbnail_fields(self):
        self.mixed_thumbnail_timestamp.setEnabled(self.mixed_thumbnail.isChecked())

    # ------------------ LOAD & DIRTY ------------------
    def load(self):
        self.blockSignals(True)
        self.monitor.setChecked(bool(_cfg("UPLOAD_MONITOR", False)))
        self.title_styles.set_styles(_cfg("CAPTION_GROUP_TITLE_STYLES", ""))
        self.file_styles.set_styles(_cfg("CAPTION_FILENAME_STYLES", ""))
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
        self.video_filenames.setChecked(bool(_cfg("VIDEO_CAPTION_INCLUDE_FILENAMES", False)))
        self.video_filename_numbers.setChecked(bool(_cfg("VIDEO_CAPTION_INCLUDE_FILENAME_NUMBERS", True)))
        self.video_caption_mode.setCurrentIndex(max(0, self.video_caption_mode.findData(_cfg("VIDEO_CAPTION_MODE", "plain"))))
        self.video_separator.setText(str(_cfg("VIDEO_ALBUM_CAPTION_SEPARATOR", " · ")))
        self.video_thumbnail.setChecked(bool(_cfg("VIDEO_GENERATE_THUMBNAIL", True)))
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
        self.image_caption_mode.setCurrentIndex(max(0, self.image_caption_mode.findData(_cfg("IMAGE_CAPTION_MODE", "plain"))))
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
        self.mixed_filenames.setChecked(bool(_cfg("MIXED_CAPTION_INCLUDE_FILENAMES", False)))
        self.mixed_filename_numbers.setChecked(bool(_cfg("MIXED_CAPTION_INCLUDE_FILENAME_NUMBERS", True)))
        self.mixed_caption_mode.setCurrentIndex(max(0, self.mixed_caption_mode.findData(_cfg("MIXED_CAPTION_MODE", "plain"))))
        self.mixed_separator.setText(str(_cfg("MIXED_ALBUM_CAPTION_SEPARATOR", " · ")))
        self.mixed_thumbnail.setChecked(bool(_cfg("MIXED_GENERATE_THUMBNAIL", True)))
        self.mixed_thumbnail_timestamp.setValue(
            float(_cfg("MIXED_THUMBNAIL_TIMESTAMP_SECONDS", 1.0))
        )
        self.mixed_validate_media.setChecked(
            bool(_cfg("MIXED_VERIFY_MEDIA", _cfg("MIXED_VALIDATE_MEDIA", False)))
        )

        self.blockSignals(False)
        self._update_video_thumbnail_fields()
        self._update_mixed_thumbnail_fields()
        self._initial_values = self._current_values_dict()
        self.mark_clean()
        self._match_profile()

    def _current_values_dict(self) -> dict:
        return {
            "monitor": self.monitor.isChecked(),
            "title_styles": self.title_styles.styles(),
            "file_styles": self.file_styles.styles(),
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
            "video_filenames": self.video_filenames.isChecked(),
            "video_filename_numbers": self.video_filename_numbers.isChecked(),
            "video_separator": self.video_separator.text(),
            "video_caption_mode": self.video_caption_mode.currentData(),
            "video_thumbnail": self.video_thumbnail.isChecked(),
            "video_thumbnail_timestamp": self.video_thumbnail_timestamp.value(),
            "video_validate_media": self.video_validate_media.isChecked(),
            "video_compat_policy": self.video_compat_policy.currentData(),
            "image_sort": self.image_sort.currentData(),
            "image_group_mode": self.image_group_mode.currentData(),
            "image_album": self.image_album.value(),
            "image_numbering": self.image_numbering.isChecked(),
            "image_separator": self.image_separator.text(),
            "image_caption_mode": self.image_caption_mode.currentData(),
            "image_filenames": self.image_filenames.isChecked(),
            "image_validate_media": self.image_validate_media.isChecked(),
            "mixed_sort": self.mixed_sort.currentData(),
            "mixed_album": self.mixed_album.value(),
            "mixed_group_title": self.mixed_group_title.isChecked(),
            "mixed_filenames": self.mixed_filenames.isChecked(),
            "mixed_filename_numbers": self.mixed_filename_numbers.isChecked(),
            "mixed_separator": self.mixed_separator.text(),
            "mixed_caption_mode": self.mixed_caption_mode.currentData(),
            "mixed_thumbnail": self.mixed_thumbnail.isChecked(),
            "mixed_thumbnail_timestamp": self.mixed_thumbnail_timestamp.value(),
            "mixed_validate_media": self.mixed_validate_media.isChecked(),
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
        self.set_dirty(targets_dirty or (self._current_values_dict() != self._initial_values))

    def validate(self) -> tuple[bool, str]:
        for editor, name in (
            (self.video_target_editor, tr("视频")),
            (self.image_target_editor, tr("图片")),
            (self.mixed_target_editor, tr("混合")),
        ):
            if not editor.is_dirty():
                continue
            ok, err = editor.validate()
            if not ok:
                return False, tr('{0}上传目标错误：{1}').format(name, err)
        return True, ""

    def collect_values(self) -> dict:
        budget = self.prefetch_budget.value()
        values = {
            ("upload", "monitor"): self.monitor.isChecked(),
            ("upload", "title_styles"): ",".join(self.title_styles.styles()),
            ("upload", "filename_styles"): ",".join(self.file_styles.styles()),
            ("upload", "prefetch_next_album"): self.prefetch_enabled.isChecked(),
            ("upload", "prefetch_slots"): self.prefetch_slots.value(),
            ("upload", "prefetch_max_bytes"): (
                self._prefetch_budget_bytes if budget == self._initial_values.get("prefetch_budget")
                else budget * 1024 ** 2
            ),
        }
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
            ("video", "caption_include_filenames"): self.video_filenames.isChecked(),
            ("video", "caption_include_filename_numbers"): self.video_filename_numbers.isChecked(),
            ("video", "album_caption_separator"): self.video_separator.text(),
            ("video", "caption_mode"): self.video_caption_mode.currentData(),
            ("video", "generate_thumbnail"): self.video_thumbnail.isChecked(),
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
            ("image", "album_caption_separator"): self.image_separator.text(),
            ("image", "caption_mode"): self.image_caption_mode.currentData(),
            ("image", "caption_include_filenames"): self.image_filenames.isChecked(),
            ("image", "verify_all_images_before_upload"): self.image_validate_media.isChecked(),
        })

        values.update({
            ("mixed", "sort_mode"): self.mixed_sort.currentData(),
            ("mixed", "album_size"): self.mixed_album.value(),
            ("mixed", "caption_include_group_title"): self.mixed_group_title.isChecked(),
            ("mixed", "caption_include_filenames"): self.mixed_filenames.isChecked(),
            ("mixed", "caption_include_filename_numbers"): self.mixed_filename_numbers.isChecked(),
            ("mixed", "album_caption_separator"): self.mixed_separator.text(),
            ("mixed", "caption_mode"): self.mixed_caption_mode.currentData(),
            ("mixed", "generate_thumbnail"): self.mixed_thumbnail.isChecked(),
            ("mixed", "thumbnail_timestamp_seconds"): round(
                self.mixed_thumbnail_timestamp.value(),
                2,
            ),
            ("mixed", "verify_media_before_upload"): self.mixed_validate_media.isChecked(),
        })
        return values

    def mark_clean(self):
        super().mark_clean()
        self.video_target_editor.mark_clean()
        self.image_target_editor.mark_clean()
        self.mixed_target_editor.mark_clean()


__all__ = ["UploadPanel"]
