# -*- coding: utf-8 -*-
"""Sidebar navigation: brand block, grouped routes, connection state, theme switch."""

from __future__ import annotations

from ...i18n import tr

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...config.paths import read_version
from ..icons import get_svg_icon
from ..preferences import UiPreferences
from ..theme import apply_theme, get_current_theme_mode, toggle_theme
from .primitives import BrandMark, ElidedLabel, NavList, StatusDot

#: Flat route table kept for compatibility with existing callers.
NAV_ITEMS = (
    (tr("概览"), "dashboard", "dashboard"),
    (tr("媒体上传"), "upload", "upload"),
    (tr("任务中心"), "task", "task"),
    (tr("消息管理"), "messages", "telegram"),
    (tr("未确认上传"), "inflight", "inflight"),
    (tr("历史记录"), "history", "history"),
    (tr("设置与诊断"), "settings", "settings"),
)

#: Keep route order in sync with the stack in MainWindow.
NAV_GROUPS = (
    (tr("工作区"), (("dashboard", tr("概览"), "dashboard"), ("upload", tr("媒体上传"), "upload"), ("task", tr("任务中心"), "task"),
               ("messages", tr("消息管理"), "telegram"))),
    (tr("核对与记录"), (("inflight", tr("未确认上传"), "inflight"), ("history", tr("历史记录"), "history"))),
    (tr("系统"), (("settings", tr("设置与诊断"), "settings"),)),
)

EXPANDED_WIDTH = 210
COLLAPSED_WIDTH = 64

_BUSY_KEYWORDS = (tr("等待"), tr("正在"), tr("需要登录"), tr("连接"), tr("同步"), tr("关闭"))
_IDLE_KEYWORDS = (tr("未连接"), tr("已断开"), tr("已关闭"), tr("离线"))


def _connection_tone(label: str, connected: bool) -> str:
    if connected:
        return "success"
    text = str(label or "")
    if any(word in text for word in _IDLE_KEYWORDS):
        return "neutral"
    return "warning" if any(word in text for word in _BUSY_KEYWORDS) else "neutral"


class NavigationSidebar(QFrame):
    """Sidebar navigation panel containing branding, grouped routes and status."""

    item_selected = Signal(int)
    theme_save_failed = Signal(str)

    NAV_ITEMS = NAV_ITEMS

    def __init__(self, version: str | None = None, parent=None, *, preferences=None):
        super().__init__(parent)
        self.setObjectName("sidebarFrame")
        self.setFixedWidth(EXPANDED_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.version = str(version or read_version()).strip()
        self.preferences = preferences if preferences is not None else UiPreferences()
        self._collapsed = False
        self.setAccessibleName(tr("主导航"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_brand())
        layout.addWidget(self._build_nav(), 1)
        layout.addWidget(self._build_footer())

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.set_connection_status(False)

    # -- construction --------------------------------------------------
    def _build_brand(self) -> QWidget:
        brand = QWidget()
        brand_layout = QVBoxLayout(brand)
        brand_layout.setContentsMargins(14, 21, 14, 14)
        brand_layout.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)

        self.brand_mark = BrandMark(34)
        title_row.addWidget(self.brand_mark)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(0)
        self.app_title = QLabel("TDLib Uploader")
        self.app_title.setObjectName("sidebarAppTitle")
        text_column.addWidget(self.app_title)
        self.subtitle = QLabel(tr("Telegram 媒体上传"))
        self.subtitle.setObjectName("sidebarSubtitle")
        text_column.addWidget(self.subtitle)
        self._brand_text = QWidget()
        self._brand_text.setLayout(text_column)
        title_row.addWidget(self._brand_text)
        title_row.addStretch(1)

        brand_layout.addLayout(title_row)
        return brand

    def _build_nav(self) -> QWidget:
        self.list = NavList(self)
        self._nav_rows: dict[str, int] = {}
        for group_title, routes in NAV_GROUPS:
            self.list.add_group(group_title)
            for key, label, icon_name in routes:
                self.list.add_item(key, label, icon_name)
                self._nav_rows[key] = self.list.row_for(key)
        self.list.add_stretch()
        return self.list

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(12, 8, 12, 14)
        footer_layout.setSpacing(6)

        self.status_box = QFrame()
        self.status_box.setObjectName("sidebarStatusBox")
        self._status_layout = QHBoxLayout(self.status_box)
        self._status_layout.setContentsMargins(10, 7, 10, 7)
        self._status_layout.setSpacing(8)
        self.status_dot = StatusDot("neutral", 8)
        self.status_text = ElidedLabel(tr("Telegram 未连接"))
        self.status_text.setObjectName("sidebarStatusText")
        self.status_text.setWordWrap(False)
        self._status_layout.addWidget(self.status_dot)
        self._status_layout.addWidget(self.status_text, 1)
        footer_layout.addWidget(self.status_box)

        version_row = QHBoxLayout()
        version_row.setContentsMargins(2, 0, 2, 0)
        version_row.setSpacing(6)
        self.version_label = QLabel(f"v{self.version}")
        self.version_label.setObjectName("sidebarVersionLabel")
        version_row.addWidget(self.version_label)
        version_row.addStretch(1)

        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("themeToggleBtn")
        self.theme_btn.setFixedSize(28, 28)
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.setIconSize(QSize(16, 16))
        self._refresh_theme_button()
        self.theme_btn.clicked.connect(self._toggle_theme)
        version_row.addWidget(self.theme_btn)
        self._version_row = version_row
        footer_layout.addLayout(version_row)
        return footer

    # -- behaviour -----------------------------------------------------
    def _on_row_changed(self, row: int):
        self.item_selected.emit(row)

    def _toggle_theme(self):
        mode = toggle_theme()
        error = None
        try:
            self.preferences.save_theme(mode)
        except (OSError, ValueError) as exc:
            error = tr('主题已切换，保存失败：{0}').format(exc)
        app = QApplication.instance()
        if app is not None:
            apply_theme(app)
            for widget in app.topLevelWidgets():
                if hasattr(widget, "refresh_theme"):
                    widget.refresh_theme()
        self._refresh_theme_button()
        if error:
            self.theme_save_failed.emit(error)

    def _refresh_theme_button(self):
        mode = get_current_theme_mode()
        if self.theme_btn.property("themeMode") == mode:
            return
        self.theme_btn.setIcon(get_svg_icon("sun" if mode == "dark" else "moon", 16, 16))
        self.theme_btn.setProperty("themeMode", mode)
        mode_text = tr("浅色") if mode == "light" else tr("深色")
        self.theme_btn.setAccessibleName(tr("切换主题"))
        self.theme_btn.setAccessibleDescription(tr('当前为{0}模式').format(mode_text))
        self.theme_btn.setToolTip(tr('当前{0}模式，点击切换主题').format(mode_text))

    def set_badge(self, key: str, count: int | None, tone: str = "accent"):
        self.list.set_badge(key, count, tone)

    def set_collapsed(self, collapsed: bool):
        """Switch between the full sidebar and the icon-only rail."""
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        self.setFixedWidth(COLLAPSED_WIDTH if collapsed else EXPANDED_WIDTH)
        self.list.set_collapsed(collapsed)
        self._brand_text.setVisible(not collapsed)
        self.status_text.setVisible(not collapsed)
        self.version_label.setVisible(not collapsed)
        # Centre the remaining affordances so the rail reads as a single column.
        self._status_layout.setAlignment(
            Qt.AlignmentFlag.AlignCenter if collapsed else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._version_row.setAlignment(
            Qt.AlignmentFlag.AlignCenter if collapsed else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

    def is_collapsed(self) -> bool:
        return self._collapsed

    def refresh_theme(self):
        """Refresh styling and re-polish dynamic elements."""
        self._refresh_theme_button()
        self.list.refresh_theme()
        self.brand_mark.update()
        self.status_dot.update()

    def set_connection_status(self, connected: bool, text: str = ""):
        label = text or (tr("Telegram 已连接") if connected else tr("Telegram 未连接"))
        self.status_dot.set_tone(_connection_tone(label, connected))
        self.status_text.setText(label)
        self.status_box.setAccessibleName(label)
        self.status_box.setToolTip(self.status_text.toolTip())

    def setCurrentRow(self, row: int):
        self.list.setCurrentRow(row)

    def currentRow(self) -> int:
        return self.list.currentRow()


__all__ = ["NAV_GROUPS", "NAV_ITEMS", "NavigationSidebar"]
