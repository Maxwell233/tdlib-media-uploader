# -*- coding: utf-8 -*-
"""Settings panel for directory-message and title-editor defaults."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ...core.caption_style import caption_html
from ...telegram.titles import TitleItem, TitleOptions, clean_original_caption, format_title_caption
from ...telegram.toc import GROUPINGS, LAYOUT_MODES, SOURCE_MODES, TIME_MODES, TocFormatOptions
from ..components.caption_styles import CaptionStyleRow
from ..components.primitives import RoundedSpinBox
from ..config_service import get_cfg, write_config_values
from ..theme import SPACE
from .base import SettingsPanel

_TITLE_PREVIEW_ITEMS = (
    TitleItem(1, "messageVideo", "旅行01.mp4", caption="旅行实拍 · 原说明"),
    TitleItem(2, "messageVideo", "旅行02.mp4"),
    TitleItem(3, "messagePhoto", "@image#1:Clipboard_Screenshot.png"),
)
_TITLE_PREVIEW_ORIGINAL = _TITLE_PREVIEW_ITEMS[0].caption


class DirectoryTitlePanel(SettingsPanel):
    """Persist shared defaults for the directory and title workbenches."""

    def __init__(self, parent=None, *, preferences=None, section: str = "both"):
        super().__init__(parent)
        self.preferences = preferences
        self.section = section if section in ("both", "toc", "title") else "both"
        self._loading = False
        self._build_ui()
        self.load()

    def _watch(self, widget, signal):
        signal.connect(lambda *_: self._changed())

    def _changed(self):
        self._sync_title_enabled()
        self._refresh_title_preview()
        if not self._loading:
            self.set_dirty(True)
            if hasattr(self, "toc_profile_combo"):
                self._match_profile("toc")
            if hasattr(self, "title_profile_combo"):
                self._match_profile("title")

    def _sync_title_enabled(self):
        """Grey out dependent controls when their parent switch is off."""
        if not hasattr(self, "title_group_check"):
            return
        show_heading = self.title_group_check.isChecked()
        numbered_heading = show_heading and self.title_numbering_enabled_check.isChecked()
        self.title_numbering_enabled_check.setEnabled(show_heading)
        self.title_prefix_edit.setEnabled(show_heading)
        self.title_start_spin.setEnabled(numbered_heading)
        self.group_style_row.setEnabled(show_heading)
        show_files = self.title_filenames_check.isChecked()
        self.title_numbered_check.setEnabled(show_files)
        self.filename_style_row.setEnabled(show_files)

    def _refresh_title_preview(self):
        """Render a live caption sample matching Telegram's native text styles."""
        if not hasattr(self, "title_preview_label"):
            return
        keep_original = self.title_keep_original_check.isChecked()
        original = clean_original_caption(_TITLE_PREVIEW_ORIGINAL) if keep_original else ""
        caption = format_title_caption(
            int(self.title_start_spin.value()),
            _TITLE_PREVIEW_ITEMS,
            include_title=self.title_group_check.isChecked(),
            include_filenames=self.title_filenames_check.isChecked(),
            numbered=self.title_numbered_check.isChecked(),
            numbering_enabled=self.title_numbering_enabled_check.isChecked(),
            keep_original_caption=keep_original,
            original_caption=original,
            prefix=self.title_prefix_edit.text(),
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
        self.title_preview_label.setTextFormat(Qt.TextFormat.RichText)
        self.title_preview_label.setText(f"实时预览：{sample}" if sample else "实时预览：（空标题）")

    def _label(self, text: str, width: int = 64) -> QLabel:
        label = QLabel(text)
        label.setObjectName("mutedLabel")
        label.setFixedWidth(width)
        return label

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Scroll inside the panel so a short window never forces the whole
        # workspace to grow taller than the viewport.
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        scroll_content = QWidget()
        scroll_content.setMinimumSize(0, 0)
        cards = QVBoxLayout(scroll_content)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(SPACE["md"])
        outer.addWidget(scroll, 1)

        self.toc_card = None
        self.title_card = None
        if self.section in ("both", "toc"):
            self.toc_card, toc_body = self.create_card("目录消息默认选项")
            cards.addWidget(self.toc_card)
            self._add_profile_row("toc", toc_body, "目录消息配置方案")

            row = QHBoxLayout()
            row.setSpacing(SPACE["xs"])
            self.toc_mode_combo = QComboBox()
            self.toc_mode_combo.setFixedWidth(240)
            for key, text in SOURCE_MODES:
                self.toc_mode_combo.addItem(text, key)
            self.toc_mode_combo.setToolTip(
                "本地上传记录：离线从本软件的上传历史生成目录；"
                "Telegram 聊天历史：在线读取频道/群组消息生成目录。"
            )
            self.toc_grouping_combo = QComboBox()
            self.toc_grouping_combo.setFixedWidth(264)
            for key, text in GROUPINGS:
                self.toc_grouping_combo.addItem(text, key)
            self.toc_grouping_combo.setToolTip(
                "决定如何把消息合并成一条目录：按相册每次上传、按日期、按月；"
                "按来源目录和按媒体类型仅适用于本地上传记录。"
            )
            self.toc_layout_combo = QComboBox()
            for key, text in LAYOUT_MODES:
                self.toc_layout_combo.addItem(text, key)
            self.toc_layout_combo.setFixedWidth(216)
            self.toc_layout_combo.setToolTip(
                "目录中条目的排列方式：连续排列把多个标题放在同一行更省空间，"
                "也可固定每行 1 / 2 / 3 条。"
            )
            row.addWidget(self._label("来源方式", 72))
            row.addWidget(self.toc_mode_combo)
            row.addSpacing(SPACE["sm"])
            row.addWidget(self._label("分组方式", 72))
            row.addWidget(self.toc_grouping_combo)
            row.addStretch(1)
            toc_body.addLayout(row)

            layout_row = QHBoxLayout()
            layout_row.setSpacing(SPACE["xs"])
            layout_row.addWidget(self._label("排版", 72))
            layout_row.addWidget(self.toc_layout_combo)
            layout_row.addStretch(1)
            toc_body.addLayout(layout_row)

            content = QHBoxLayout()
            content.setSpacing(SPACE["xs"])
            self.toc_time_combo = QComboBox()
            for key, text in TIME_MODES:
                self.toc_time_combo.addItem(text, key)
            self.toc_time_combo.setFixedWidth(140)
            self.toc_time_combo.setAccessibleName("目录时间显示")
            self.toc_count_check = QCheckBox("数量")
            self.toc_count_check.setToolTip("每条目录标题后显示组内的文件数或消息数")
            self.toc_albums_check = QCheckBox("相册数")
            self.toc_albums_check.setToolTip("每条目录标题后显示包含的相册数量")
            self.toc_index_check = QCheckBox("序号")
            self.toc_index_check.setToolTip("每条目录前显示 1.、2.、3.… 序号")
            self.toc_reset_button = QPushButton("恢复默认")
            self.toc_reset_button.setObjectName("compactButton")
            self.toc_reset_button.setToolTip("恢复默认来源、分组、条目内容与排版")
            self.toc_reset_button.clicked.connect(self.reset_toc_defaults)
            content.addWidget(self._label("条目内容", 72))
            content.addWidget(self.toc_time_combo)
            content.addSpacing(SPACE["sm"])
            for check in (self.toc_count_check, self.toc_albums_check, self.toc_index_check):
                content.addWidget(check)
            content.addStretch(1)
            content.addWidget(self.toc_reset_button)
            toc_body.addLayout(content)

            toc_help = QLabel(
                "怎么设置：来源方式与分组方式决定“有哪些条目”；条目内容与排版决定“每条显示什么、怎么排”。"
            )
            toc_help.setObjectName("mutedLabel")
            toc_help.setWordWrap(True)
            toc_help.setVisible(False)
            toc_body.addWidget(toc_help)

        if self.section in ("both", "title"):
            self.title_card, title_body = self.create_card("视频标题默认选项")
            cards.addWidget(self.title_card)
            self._add_profile_row("title", title_body, "编辑标题配置方案")

            # Block 1: group heading (first line of the generated caption).
            heading_frame = QFrame()
            heading_frame.setObjectName("insetFrame")
            heading_box = QVBoxLayout(heading_frame)
            heading_box.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
            heading_box.setSpacing(SPACE["xs"])
            self.title_group_check = QCheckBox("显示组标题")
            self.title_group_check.setToolTip("关闭后生成的标题不包含第一行组标题")
            heading_box.addWidget(self.title_group_check)

            heading_detail = QHBoxLayout()
            heading_detail.setSpacing(SPACE["xs"])
            self.title_numbering_enabled_check = QCheckBox("启用标题编号")
            self.title_numbering_enabled_check.setToolTip("关闭后组标题只显示前缀，不带数字序号")
            self.title_prefix_edit = QLineEdit("Album")
            self.title_prefix_edit.setFixedWidth(96)
            self.title_prefix_edit.setMaxLength(24)
            self.title_prefix_edit.setPlaceholderText("Album")
            self.title_prefix_edit.setAccessibleName("标题前缀")
            self.title_prefix_edit.setToolTip("组标题前缀，例如 Album 或 合集；留空时使用 Album")
            self.title_start_spin = RoundedSpinBox()
            self.title_start_spin.setObjectName("titleStartSpin")
            self.title_start_spin.setRange(1, 9999)
            self.title_start_spin.setValue(1)
            self.title_start_spin.setFixedWidth(118)
            self.title_start_spin.setAccessibleName("起始编号")
            self.title_start_spin.setToolTip("第一组的编号，随后依次递增；例如起始编号 5 → Album 5、Album 6…")
            heading_detail.addWidget(self.title_numbering_enabled_check)
            heading_detail.addSpacing(SPACE["sm"])
            heading_detail.addWidget(self._label("前缀", 44))
            heading_detail.addWidget(self.title_prefix_edit)
            heading_detail.addSpacing(SPACE["sm"])
            heading_detail.addWidget(self._label("起始编号", 64))
            heading_detail.addWidget(self.title_start_spin)
            heading_detail.addStretch(1)
            heading_box.addLayout(heading_detail)
            self.group_style_row = CaptionStyleRow("组标题样式")
            self.group_style_row.changed.connect(self._changed)
            heading_box.addWidget(self.group_style_row)
            title_body.addWidget(heading_frame)

            # Block 2: file name list (remaining lines of the generated caption).
            files_frame = QFrame()
            files_frame.setObjectName("insetFrame")
            files_box = QVBoxLayout(files_frame)
            files_box.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
            files_box.setSpacing(SPACE["xs"])
            self.title_keep_original_check = QCheckBox("保留原标题")
            self.title_keep_original_check.setToolTip(
                "开启后保留该组原有的消息说明文字，位置在新标题下方、文件名上方；原标题不套用样式"
            )
            files_box.addWidget(self.title_keep_original_check)

            self.title_filenames_check = QCheckBox("包含文件名")
            self.title_filenames_check.setToolTip("开启时在组标题下方逐行列出组内媒体文件名")
            files_box.addWidget(self.title_filenames_check)

            files_detail = QHBoxLayout()
            files_detail.setSpacing(SPACE["xs"])
            self.title_numbered_check = QCheckBox("文件名显示序号")
            self.title_numbered_check.setToolTip("在文件名前显示 1. 2. 3.… 序号")
            files_detail.addWidget(self.title_numbered_check)
            files_detail.addStretch(1)
            files_box.addLayout(files_detail)
            self.filename_style_row = CaptionStyleRow("文件名样式")
            self.filename_style_row.changed.connect(self._changed)
            files_box.addWidget(self.filename_style_row)
            title_body.addWidget(files_frame)

            self.title_reset_button = QPushButton("恢复默认规则")
            self.title_reset_button.setObjectName("compactButton")
            self.title_reset_button.clicked.connect(self.reset_title_defaults)
            preview_card = QFrame()
            preview_card.setObjectName("previewCard")
            preview_box_layout = QVBoxLayout(preview_card)
            preview_box_layout.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
            preview_box_layout.setSpacing(4)
            preview_head = QHBoxLayout()
            preview_head.setContentsMargins(0, 0, 0, 0)
            preview_caption = QLabel("预览效果（与 Telegram 原生样式一致）")
            preview_caption.setObjectName("previewCaption")
            preview_head.addWidget(preview_caption)
            preview_head.addStretch(1)
            preview_head.addWidget(self.title_reset_button)
            preview_box_layout.addLayout(preview_head)
            self.title_preview_label = QLabel("实时预览：")
            self.title_preview_label.setObjectName("titlePreviewText")
            self.title_preview_label.setWordWrap(True)
            preview_box_layout.addWidget(self.title_preview_label)
            title_body.addWidget(preview_card)

            title_help = QLabel(
                "怎么设置：标题规则与编号在这里设置；扫描范围在消息管理页顶部选择并自动记忆。"
            )
            title_help.setObjectName("mutedLabel")
            title_help.setWordWrap(True)
            title_help.setVisible(False)
            title_body.addWidget(title_help)

        for widget, signal in (
            (getattr(self, "toc_mode_combo", None), "currentIndexChanged"),
            (getattr(self, "toc_grouping_combo", None), "currentIndexChanged"),
            (getattr(self, "toc_time_combo", None), "currentIndexChanged"),
            (getattr(self, "toc_count_check", None), "toggled"),
            (getattr(self, "toc_albums_check", None), "toggled"),
            (getattr(self, "toc_index_check", None), "toggled"),
            (getattr(self, "toc_layout_combo", None), "currentIndexChanged"),
            (getattr(self, "title_group_check", None), "toggled"),
            (getattr(self, "title_keep_original_check", None), "toggled"),
            (getattr(self, "title_filenames_check", None), "toggled"),
            (getattr(self, "title_numbered_check", None), "toggled"),
            (getattr(self, "title_numbering_enabled_check", None), "toggled"),
            (getattr(self, "title_prefix_edit", None), "textChanged"),
            (getattr(self, "title_start_spin", None), "valueChanged"),
        ):
            if widget is not None:
                self._watch(widget, getattr(widget, signal))
        self._sync_title_enabled()
        self._refresh_title_preview()
        cards.addStretch(1)
        scroll.setWidget(scroll_content)

    def _add_profile_row(self, page: str, body, title: str):
        row = QHBoxLayout()
        row.setSpacing(SPACE["xs"])
        label = QLabel("配置方案")
        label.setObjectName("mutedLabel")
        label.setFixedWidth(64)
        combo = QComboBox()
        combo.setAccessibleName(title)
        combo.setPlaceholderText("当前自定义配置")
        combo.setToolTip("选择方案后点击“保存更改”生效；也可将当前配置另存为方案。")
        save_button = QPushButton("另存方案…")
        delete_button = QPushButton("删除方案")
        for button in (save_button, delete_button):
            button.setObjectName("compactButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(label)
        row.addWidget(combo, 1)
        row.addWidget(save_button)
        row.addWidget(delete_button)
        body.addLayout(row)
        setattr(self, f"{page}_profile_combo", combo)
        setattr(self, f"{page}_profile_save", save_button)
        setattr(self, f"{page}_profile_delete", delete_button)
        combo.activated.connect(lambda index, p=page: self._apply_profile(p, index))
        save_button.clicked.connect(lambda _=False, p=page: self._save_profile(p))
        delete_button.clicked.connect(lambda _=False, p=page: self._delete_profile(p))

    def _profiles(self, page: str) -> dict:
        if self.preferences is None or not hasattr(self.preferences, "page_profiles"):
            return {}
        return self.preferences.page_profiles.get(page, {})

    def _payload_for(self, page: str) -> dict:
        return self.toc_payload() if page == "toc" else self.title_payload()

    def _stored_options(self, page: str) -> dict:
        if self.preferences is None or not hasattr(self.preferences, "get_page_options"):
            return {}
        return self.preferences.get_page_options(page)

    def _refresh_profiles(self, page: str, preferred: str | None = None):
        combo = getattr(self, f"{page}_profile_combo")
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(list(self._profiles(page)))
        combo.blockSignals(False)
        self._match_profile(page, preferred)

    def _match_profile(self, page: str, preferred: str | None = None):
        combo = getattr(self, f"{page}_profile_combo")
        profiles = self._profiles(page)
        payload = self._payload_for(page)
        match = preferred or combo.currentText()
        if payload != profiles.get(match):
            match = next((name for name, saved in profiles.items() if saved == payload), None)
        combo.setCurrentIndex(combo.findText(match) if match else -1)
        getattr(self, f"{page}_profile_delete").setEnabled(match is not None)

    def _apply_profile(self, page: str, index: int):
        profile = getattr(self, f"{page}_profile_combo").itemText(index)
        payload = self._profiles(page).get(profile)
        if not payload:
            return
        stored = self._stored_options(page)
        self._load_payloads(
            {**stored, **payload} if page == "toc" else self._stored_options("toc"),
            {**stored, **payload} if page == "title" else self._stored_options("title"),
        )
        self.set_dirty(True)

    def _save_profile(self, page: str):
        label = "目录消息" if page == "toc" else "编辑标题"
        name, accepted = QInputDialog.getText(self, "另存配置方案", f"为{label}配置方案命名")
        name = str(name or "").strip()
        if not accepted or not name:
            return
        if name in self._profiles(page):
            if QMessageBox.question(
                self, "覆盖方案", f"用当前配置覆盖方案“{name}”？"
            ) != QMessageBox.StandardButton.Yes:
                return
        if self.preferences is None or not hasattr(self.preferences, "set_page_profile"):
            QMessageBox.warning(self, "方案保存失败", "当前没有可用的偏好存储。")
            return
        if not self.preferences.set_page_profile(page, name, self._payload_for(page)):
            QMessageBox.warning(self, "方案保存失败", "无法保存配置方案，请检查偏好文件是否可写。")
            return
        self._refresh_profiles(page, name)

    def _delete_profile(self, page: str):
        name = getattr(self, f"{page}_profile_combo").currentText()
        if not name:
            return
        if QMessageBox.question(
            self, "删除方案", f"删除方案“{name}”？"
        ) != QMessageBox.StandardButton.Yes:
            return
        if self.preferences is not None and hasattr(self.preferences, "set_page_profile"):
            self.preferences.set_page_profile(page, name, None)
        self._refresh_profiles(page)

    @staticmethod
    def _set_combo(combo: QComboBox, key: str, default: str):
        index = combo.findData(str(key))
        combo.setCurrentIndex(max(0, index) if index >= 0 else combo.findData(default))

    def load(self):
        self._load_payloads(self._stored_options("toc"), self._stored_options("title"))
        if hasattr(self, "toc_profile_combo"):
            self._refresh_profiles("toc")
        if hasattr(self, "title_profile_combo"):
            self._refresh_profiles("title")

    def _load_payloads(self, stored, title_stored):
        toc = TocFormatOptions.from_dict(stored)
        title = TitleOptions.from_dict(title_stored)
        self._loading = True
        try:
            if hasattr(self, "toc_mode_combo"):
                mode = str(stored.get("mode") or "local")
                self._set_combo(self.toc_mode_combo, mode, "local")
                grouping = str(stored.get("grouping") or "album")
                self._set_combo(self.toc_grouping_combo, grouping, "album")
                self._set_combo(self.toc_time_combo, toc.time_mode, "datetime")
                self.toc_count_check.setChecked(toc.include_count)
                self.toc_albums_check.setChecked(toc.include_albums)
                self.toc_index_check.setChecked(toc.include_index)
                self._set_combo(self.toc_layout_combo, toc.layout, "flow")

            if hasattr(self, "title_group_check"):
                self.title_group_check.setChecked(title.include_title)
                self.title_keep_original_check.setChecked(title.keep_original_caption)
                self.title_filenames_check.setChecked(title.include_filenames)
                self.title_numbered_check.setChecked(title.numbered)
                self.title_numbering_enabled_check.setChecked(title.numbering_enabled)
                self.title_prefix_edit.setText(title.prefix)
                self.title_start_spin.setValue(title.start)
                self.group_style_row.set_styles(get_cfg("CAPTION_GROUP_TITLE_STYLES", ()))
                self.filename_style_row.set_styles(get_cfg("CAPTION_FILENAME_STYLES", ()))
        finally:
            self._loading = False
        self._sync_title_enabled()
        self._refresh_title_preview()

    def caption_style_values(self) -> dict:
        if not hasattr(self, "group_style_row"):
            return {}
        return {
            ("caption", "group_title_styles"): list(self.group_style_row.styles()),
            ("caption", "filename_styles"): list(self.filename_style_row.styles()),
        }

    def collect_values(self) -> dict:
        return self.caption_style_values()

    def validate(self) -> tuple[bool, str]:
        return True, ""

    def toc_payload(self) -> dict:
        if not hasattr(self, "toc_mode_combo"):
            return {}
        return {
            "mode": str(self.toc_mode_combo.currentData() or "local"),
            "grouping": str(self.toc_grouping_combo.currentData() or "album"),
            **TocFormatOptions(
                include_index=self.toc_index_check.isChecked(),
                include_count=self.toc_count_check.isChecked(),
                include_albums=self.toc_albums_check.isChecked(),
                time_mode=str(self.toc_time_combo.currentData() or "datetime"),
                layout=str(self.toc_layout_combo.currentData() or "flow"),
            ).normalized().to_dict(),
        }

    def title_payload(self) -> dict:
        if not hasattr(self, "title_group_check"):
            return {}
        return {
            **TitleOptions(
                include_title=self.title_group_check.isChecked(),
                keep_original_caption=self.title_keep_original_check.isChecked(),
                include_filenames=self.title_filenames_check.isChecked(),
                numbered=self.title_numbered_check.isChecked(),
                numbering_enabled=self.title_numbering_enabled_check.isChecked(),
                prefix=self.title_prefix_edit.text(),
                start=int(self.title_start_spin.value()),
            ).normalized().to_dict(),
        }

    def save_preferences(self) -> bool:
        if self.preferences is None:
            return False
        ok = True
        if self.section in ("both", "toc"):
            ok = self.preferences.save_page_options("toc", self.toc_payload()) and ok
        if self.section in ("both", "title"):
            ok = self.preferences.save_page_options("title", self.title_payload()) and ok
        current = {
            ("caption", "group_title_styles"): list(get_cfg("CAPTION_GROUP_TITLE_STYLES", ()) or ()),
            ("caption", "filename_styles"): list(get_cfg("CAPTION_FILENAME_STYLES", ()) or ()),
        }
        changed_styles = {
            key: value for key, value in self.caption_style_values().items()
            if current.get(key) != value
        }
        if changed_styles and write_config_values(changed_styles):
            return False
        if hasattr(self, "toc_profile_combo"):
            self._match_profile("toc")
        if hasattr(self, "title_profile_combo"):
            self._match_profile("title")
        return ok

    def reset_toc_defaults(self):
        if not hasattr(self, "toc_mode_combo"):
            return
        self._loading = True
        try:
            self._set_combo(self.toc_mode_combo, "local", "local")
            self._set_combo(self.toc_grouping_combo, "album", "album")
            defaults = TocFormatOptions()
            self._set_combo(self.toc_time_combo, defaults.time_mode, "datetime")
            self.toc_count_check.setChecked(defaults.include_count)
            self.toc_albums_check.setChecked(defaults.include_albums)
            self.toc_index_check.setChecked(defaults.include_index)
            self._set_combo(self.toc_layout_combo, defaults.layout, "flow")
        finally:
            self._loading = False
        self.set_dirty(True)

    def reset_title_defaults(self):
        if not hasattr(self, "title_group_check"):
            return
        self._loading = True
        try:
            defaults = TitleOptions()
            self.title_group_check.setChecked(defaults.include_title)
            self.title_keep_original_check.setChecked(defaults.keep_original_caption)
            self.title_filenames_check.setChecked(defaults.include_filenames)
            self.title_numbered_check.setChecked(defaults.numbered)
            self.title_numbering_enabled_check.setChecked(defaults.numbering_enabled)
            self.title_prefix_edit.setText(defaults.prefix)
            self.title_start_spin.setValue(defaults.start)
        finally:
            self._loading = False
        self._sync_title_enabled()
        self._refresh_title_preview()
        self.set_dirty(True)


__all__ = ["DirectoryTitlePanel"]
