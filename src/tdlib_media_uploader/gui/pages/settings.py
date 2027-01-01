# -*- coding: utf-8 -*-
"""Modern inline settings page for TDLib Media Uploader."""

from __future__ import annotations


from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QFrame,
    QScrollArea,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ...config.paths import CONFIG_PATH
from .. import config_service
from ..config_service import (
    get_cfg as _cfg,
    write_config_values as _write_config_values,
)
from ..components.primitives import ElidedLabel, PageHeader
from ..icons import get_svg_icon, set_themed_icon
from ..theme import SPACE, THEME
from ..settings import (
    AdvancedPanel,
    DirectoryTitlePanel,
    DownloadOptionsPanel,
    EnvironmentLicensePanel,
    ForwardOptionsPanel,
    GeneralPanel,
    StoragePanel,
    TelegramPanel,
    UploadPanel,
)


_DIRTY_NAV_ROLE = Qt.ItemDataRole.UserRole + 51


class _SettingsNavDelegate(QStyledItemDelegate):
    """Draw a small warning dot on categories with unsaved changes."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.data(_DIRTY_NAV_ROLE):
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            text_rect = opt.widget.style().subElementRect(
                QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget
            ) if opt.widget is not None else option.rect
            x = min(text_rect.right() + 10, option.rect.right() - 10)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(THEME.warning))
            painter.drawEllipse(QPointF(x, option.rect.center().y()), 3.2, 3.2)
            painter.restore()


class SettingsPage(QWidget):
    """Inline settings hub with instant sub-navigation and unified persistence."""

    clear_all_requested = Signal()
    clear_thumb_requested = Signal()
    clear_video_processed_requested = Signal()
    config_saved = Signal()

    SETTINGS_CATEGORIES = (
        ("常规", "settings"),
        ("Telegram", "telegram"),
        ("上传参数", "upload"),
        ("目录", "toc"),
        ("标题", "title"),
        ("下载", "download"),
        ("转发", "play"),
        ("高级选项", "sliders"),
        ("存储与缓存", "database"),
        ("环境与许可", "info"),
    )

    def __init__(self, parent=None, *, can_save=None, preferences=None):
        super().__init__(parent)
        self.can_save = can_save or (lambda: True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["sm"], SPACE["xl"], SPACE["xs"])
        layout.setSpacing(SPACE["sm"])

        header = PageHeader("系统", "设置与诊断", "点击「保存更改」后写入 config.toml，并同步目录与标题默认选项。")
        layout.addWidget(header)

        self.config_status = ElidedLabel()
        self.config_status.setObjectName("configStatus")
        layout.addWidget(self.config_status)

        # Main 2-level content container
        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(SPACE["md"])

        # Left sub-navigation
        self.nav_list = QListWidget()
        self.nav_list.setObjectName("settingsNav")
        self.nav_list.setFixedWidth(164)
        self.nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav_list.setItemDelegate(_SettingsNavDelegate(self.nav_list))
        self.nav_list.setAccessibleName("设置分类")
        self.nav_list.setIconSize(QSize(16, 16))

        for label, icon_name in self.SETTINGS_CATEGORIES:
            item = QListWidgetItem(label)
            item.setIcon(get_svg_icon(icon_name, size=16, selected_color=THEME.text_primary))
            self.nav_list.addItem(item)

        body_layout.addWidget(self.nav_list)

        # Right side: stack + bottom action bar
        right_container = QWidget()
        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(SPACE["sm"])

        self.stack = QStackedWidget()
        self.general_panel = GeneralPanel(self)
        self.telegram_panel = TelegramPanel(self)
        self.upload_panel = UploadPanel(self, preferences=preferences)
        self.directory_panel = DirectoryTitlePanel(self, preferences=preferences, section="toc")
        self.title_panel = DirectoryTitlePanel(self, preferences=preferences, section="title")
        self.download_options_panel = DownloadOptionsPanel(
            self, preferences=preferences, can_save=self.can_save,
        )
        self.forward_options_panel = ForwardOptionsPanel(
            self, preferences=preferences, can_save=self.can_save,
        )
        self.advanced_panel = AdvancedPanel(self)
        self.storage_panel = StoragePanel(self)
        self.env_panel = EnvironmentLicensePanel(self)

        self.panels = [
            self.general_panel,
            self.telegram_panel,
            self.upload_panel,
            self.directory_panel,
            self.title_panel,
            self.download_options_panel,
            self.forward_options_panel,
            self.advanced_panel,
            self.storage_panel,
            self.env_panel,
        ]

        for p in self.panels:
            self.stack.addWidget(p)
            p.dirty_changed.connect(self._on_dirty_changed)
            if hasattr(p, "save_failed"):
                p.save_failed.connect(lambda msg: self._set_status(msg, "danger"))

        right_layout.addWidget(self.stack, 1)

        # Forward storage panel signals
        self.storage_panel.clear_all_requested.connect(self.clear_all_requested.emit)
        self.storage_panel.clear_thumb_requested.connect(self.clear_thumb_requested.emit)
        self.storage_panel.clear_video_processed_requested.connect(
            self.clear_video_processed_requested.emit
        )

        # Bottom docked save card (always visible, never pushed off-screen)
        save_bar = QFrame()
        save_bar.setObjectName("settingsSaveBar")
        actions_bar = QHBoxLayout(save_bar)
        actions_bar.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
        actions_bar.setSpacing(SPACE["xs"])

        self.save_status_label = ElidedLabel()
        self.save_status_label.setObjectName("saveStatusLabel")
        actions_bar.addWidget(self.save_status_label, 1)

        self.btn_revert = QPushButton("放弃更改")
        self.btn_revert.setObjectName("secondaryButton")
        self.btn_revert.setMinimumHeight(32)
        self.btn_revert.setEnabled(False)
        self.btn_revert.setToolTip("放弃尚未保存的修改")
        self.btn_revert.clicked.connect(self.revert_changes)
        actions_bar.addWidget(self.btn_revert)

        self.btn_save = QPushButton("保存更改")
        self.btn_save.setObjectName("primaryButton")
        self.btn_save.setMinimumWidth(112)
        self.btn_save.setMinimumHeight(32)
        self.btn_save.setEnabled(False)
        self.btn_save.setToolTip("保存更改（Ctrl+S）")
        self.btn_save.clicked.connect(self.save_changes)
        actions_bar.addWidget(self.btn_save)

        # Ctrl+S works while focus is inside any settings panel.
        self.save_shortcut = QShortcut(QKeySequence.StandardKey.Save, self)
        self.save_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.save_shortcut.activated.connect(self.save_changes)

        right_layout.addWidget(save_bar, 0)
        self.save_bar = save_bar
        body_layout.addWidget(right_container, 1)
        layout.addLayout(body_layout, 1)

        # Connect navigation
        self.nav_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav_list.setCurrentRow(0)

        self._baselines = {p: p.collect_values() for p in self.panels}
        self._input_baselines = {p: p.input_snapshot() for p in self.panels}
        self._conflicts = {}
        self.refresh()

    @property
    def cache_status(self) -> QLabel:
        return self.storage_panel.cache_status

    @property
    def env_labels(self) -> dict[str, QLabel]:
        return self.env_panel.env_labels

    def _on_dirty_changed(self, _dirty: bool):
        dirty_panels = [p for p in self.panels if p.is_dirty()]
        has_dirty = bool(dirty_panels)
        self.btn_save.setEnabled(has_dirty)
        self.btn_revert.setEnabled(has_dirty)
        self.btn_save.setText(f"保存更改（{len(dirty_panels)} 类）" if has_dirty else "保存更改")
        for row, panel in enumerate(self.panels):
            item = self.nav_list.item(row)
            if item is None:
                continue
            dirty = panel.is_dirty()
            item.setData(_DIRTY_NAV_ROLE, dirty)
            label = self.SETTINGS_CATEGORIES[row][0]
            item.setToolTip(f"{label}：有未保存的更改" if dirty else label)
        self.nav_list.viewport().update()
        status = self.save_status_label.property("status")
        if has_dirty:
            if not self.save_status_label.text() or status in ("", "muted", "success"):
                names = "、".join(self.SETTINGS_CATEGORIES[self.panels.index(p)][0] for p in dirty_panels[:3])
                more = f" 等 {len(dirty_panels)} 类" if len(dirty_panels) > 3 else ""
                self._set_status(f"{names}{more}有未保存更改", "warning")
        elif status == "warning":
            self._set_status("", "")

    def revert_changes(self):
        """Discard uncommitted modifications in panels and reload loaded values."""
        for p in self.panels:
            p.reset()
        self._baselines = {p: p.collect_values() for p in self.panels}
        self._input_baselines = {p: p.input_snapshot() for p in self.panels}
        self._conflicts = {}
        self._on_dirty_changed(False)
        self._set_status("已恢复未保存修改", "muted")

    def save_changes(self):
        """Validate and commit dirty configuration values to config.toml."""
        if not self.can_save():
            self._set_status("任务运行中，暂时不能保存配置", "warning")
            return
        for panel, conflicts in self._conflicts.items():
            current = panel.collect_values()
            if any(current.get(key) == value and value != self._baselines[panel].get(key)
                   for key, value in conflicts.items()):
                self._set_status("同一配置已在其他页面修改；请恢复或重新编辑冲突项后保存", "warning")
                return
        dirty_panels = [panel for panel in self.panels if panel.is_dirty()]
        for p in dirty_panels:
            valid, msg = p.validate()
            if not valid:
                self._set_status(f"保存失败：{msg}", "danger")
                return

        dirty_values = {}
        pref_panels = []
        for p in dirty_panels:
            if hasattr(p, "save_preferences"):
                pref_panels.append(p)
                continue
            baseline = self._baselines.get(p, {})
            dirty_values.update({key: value for key, value in p.collect_values().items()
                                 if baseline.get(key) != value})

        if not dirty_values and not pref_panels:
            self._set_status("没有检测到更改", "muted")
            return

        for p in pref_panels:
            if not p.save_preferences():
                self._set_status("保存失败：无法写入界面偏好设置", "danger")
                return

        if dirty_values:
            err = _write_config_values(dirty_values)
            if err:
                self._set_status(f"保存失败：{err}", "danger")
                return

        for p in self.panels:
            p.mark_clean()
        self._on_dirty_changed(False)
        self._set_status("✓ 设置已保存", "success")
        saved_fields = list(dirty_values)
        if pref_panels:
            saved_fields.append(("ui_preferences", "page_options"))
        self.saved_fields = tuple(saved_fields)
        self.config_saved.emit()
        self.refresh()

    def _set_status(self, text: str, status_prop: str = ""):
        self.save_status_label.setText(text)
        self.save_status_label.setProperty("status", status_prop)
        self.save_status_label.style().unpolish(self.save_status_label)
        self.save_status_label.style().polish(self.save_status_label)

    def refresh_cache_stats(self):
        self.storage_panel.refresh_cache_stats()

    def refresh_theme(self):
        for button in self.findChildren(QPushButton):
            spec = getattr(button, "_theme_icon", None)
            if spec is not None:
                name, size, color = spec
                set_themed_icon(button, name, size, color=color)
        for idx, (_, icon_name) in enumerate(self.SETTINGS_CATEGORIES):
            item = self.nav_list.item(idx)
            if item is not None:
                item.setIcon(get_svg_icon(icon_name, size=16, selected_color=THEME.text_primary))

    def refresh(self, update_cache: bool = False):
        if config_service._CONFIG_ERROR:
            self.config_status.setText(f"配置不可用：{config_service._CONFIG_ERROR}")
            self.config_status.setProperty("status", "danger")
        elif (
            _cfg("API_ID", 12345678) == 12345678
            or not str(_cfg("API_HASH", "")).strip()
            or str(_cfg("API_HASH", "")).strip() == "YOUR_API_HASH"
        ):
            self.config_status.setText("Telegram API 仍为示例值，请先配置。")
            self.config_status.setProperty("status", "warning")
        else:
            self.config_status.setText(f"配置文件已就绪：{CONFIG_PATH}")
            self.config_status.setProperty("status", "success")
        self.config_status.style().unpolish(self.config_status)
        self.config_status.style().polish(self.config_status)

        for panel in self.panels:
            previous = self._baselines.get(panel, {})
            edited = panel.collect_values()
            inputs = panel.input_snapshot()
            changed_inputs = {
                widget: value for widget, value in inputs.items()
                if panel.is_dirty() and self._input_baselines.get(panel, {}).get(widget) != value
            }
            panel.load()
            latest = panel.collect_values()
            self._baselines[panel] = latest
            self._input_baselines[panel] = panel.input_snapshot()
            for widget, (setter, value) in changed_inputs.items():
                getattr(widget, setter)(value)
            conflicts = self._conflicts.setdefault(panel, {})
            conflicts.update({key: value for key, value in edited.items()
                              if changed_inputs and previous.get(key) != value
                              and latest.get(key) != previous.get(key) and latest.get(key) != value})
            current = panel.collect_values()
            self._conflicts[panel] = {key: value for key, value in conflicts.items()
                                     if current.get(key) == value and latest.get(key) != value}
        if any(self._conflicts.values()):
            self._set_status("配置已同步；有未保存项与其他页面冲突，请恢复或重新编辑冲突项", "warning")
        if update_cache:
            self.refresh_cache_stats()

    def open_upload_parameters(self, kind: str):
        """Navigate directly to Upload Parameters category and select the specific kind subpanel."""
        self.nav_list.setCurrentRow(2)
        self.upload_panel.set_current_kind(kind)

    def open_directory_title_settings(self, section: str = "title"):
        """Navigate to the matching 目录 / 标题 / 下载 / 转发 settings category."""
        rows = {"toc": 3, "history": 3, "title": 4, "download": 5, "forward": 6}
        row = rows.get(section, 4)
        self.nav_list.setCurrentRow(row)
        return self.panels[row]


__all__ = ["SettingsPage"]
