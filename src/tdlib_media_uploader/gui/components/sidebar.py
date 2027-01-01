# -*- coding: utf-8 -*-
"""Sidebar navigation: brand block, grouped routes, connection state, theme switch."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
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

from ...config.paths import format_version_label, read_version
from ..icons import get_svg_icon
from ..preferences import UiPreferences
from ..theme import THEME, apply_theme, get_current_theme_mode, toggle_theme
from .primitives import BrandMark, ElidedLabel, NavList, StatusDot

#: Flat route table kept for compatibility with existing callers.
NAV_ITEMS = (
    ("概览", "dashboard", "dashboard"),
    ("媒体上传", "upload", "upload"),
    ("任务中心", "task", "task"),
    ("消息管理", "messages", "telegram"),
    ("未确认上传", "inflight", "inflight"),
    ("历史记录", "history", "history"),
    ("设置与诊断", "settings", "settings"),
)

#: Routes grouped for the sidebar, preserving the historic row order.
NAV_GROUPS = (
    ("工作区", (
        ("dashboard", "概览", "dashboard"),
        ("upload", "媒体上传", "upload"),
        ("task", "任务中心", "task"),
        ("messages", "消息管理", "telegram"),
    )),
    ("核对与记录", (("inflight", "未确认上传", "inflight"), ("history", "历史记录", "history"))),
    ("系统", (("settings", "设置与诊断", "settings"),)),
)

EXPANDED_WIDTH = 192
COLLAPSED_WIDTH = 62

_BUSY_KEYWORDS = ("等待", "正在", "需要登录", "连接", "同步", "关闭")
_IDLE_KEYWORDS = ("未连接", "已断开", "已关闭", "离线")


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
    login_action_requested = Signal(str)

    NAV_ITEMS = NAV_ITEMS

    def __init__(self, version: str | None = None, parent=None, *, preferences=None):
        super().__init__(parent)
        self.setObjectName("sidebarFrame")
        self.setFixedWidth(EXPANDED_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.version = str(version or read_version()).strip()
        self.preferences = preferences if preferences is not None else UiPreferences()
        self._collapsed = False
        self._login_status = None
        self._avatar_path = ""
        self._avatar_initial = ""
        self.setAccessibleName("主导航")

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
        brand_layout.setContentsMargins(12, 17, 12, 10)
        brand_layout.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(9)

        self.brand_mark = BrandMark(30)
        title_row.addWidget(self.brand_mark)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(0)
        self.app_title = QLabel("TDLib Uploader")
        self.app_title.setObjectName("sidebarAppTitle")
        text_column.addWidget(self.app_title)
        self.subtitle = QLabel("Telegram 媒体上传")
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
        footer_layout.setContentsMargins(10, 8, 10, 12)
        footer_layout.setSpacing(6)

        self.status_box = QFrame()
        self.status_box.setObjectName("sidebarStatusBox")
        self._status_layout = QVBoxLayout(self.status_box)
        self._status_layout.setContentsMargins(8, 7, 8, 7)
        self._status_layout.setSpacing(6)

        account_row = QHBoxLayout()
        account_row.setContentsMargins(0, 0, 0, 0)
        account_row.setSpacing(7)
        self.avatar_label = QLabel()
        self.avatar_label.setObjectName("sidebarAvatar")
        self.avatar_label.setFixedSize(30, 30)
        self.avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        account_row.addWidget(self.avatar_label)

        self._account_column_widget = QWidget()
        self._account_column_widget.setObjectName("sidebarAccountColumn")
        self._account_column = QVBoxLayout(self._account_column_widget)
        self._account_column.setContentsMargins(0, 0, 0, 0)
        self._account_column.setSpacing(0)
        self.name_label = ElidedLabel("Telegram 未登录")
        self.name_label.setObjectName("sidebarAccountName")
        self.name_label.setWordWrap(False)
        self.username_label = ElidedLabel("")
        self.username_label.setObjectName("sidebarAccountUsername")
        self.username_label.setWordWrap(False)
        self.username_label.setVisible(False)
        self.id_label = QLabel("")
        self.id_label.setObjectName("sidebarAccountId")
        self.id_label.setWordWrap(False)
        self.id_label.setVisible(False)
        self.status_text = ElidedLabel("未连接")
        self.status_text.setObjectName("sidebarStatusText")
        self.status_text.setWordWrap(False)
        self._account_column.addWidget(self.name_label)
        self._account_column.addWidget(self.username_label)
        self._account_column.addWidget(self.id_label)
        self._account_column.addWidget(self.status_text)
        account_row.addWidget(self._account_column_widget, 1)

        self.status_dot = StatusDot("neutral", 8)
        account_row.addWidget(self.status_dot)
        self._status_layout.addLayout(account_row)

        self.login_button = QPushButton("登录 Telegram")
        self.login_button.setObjectName("sidebarLoginButton")
        self.login_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_button.setVisible(False)
        self.login_button.clicked.connect(lambda: self.login_action_requested.emit(
            "relogin" if self._login_status is not None and self._login_status.needs_relogin else "login"
        ))
        self._status_layout.addWidget(self.login_button)
        footer_layout.addWidget(self.status_box)
        self._apply_avatar("", "")

        version_row = QHBoxLayout()
        version_row.setContentsMargins(2, 0, 2, 0)
        version_row.setSpacing(6)
        self.version_label = QLabel(format_version_label(self.version))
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
            error = f"主题已切换，保存失败：{exc}"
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
        mode_text = "浅色" if mode == "light" else "深色"
        self.theme_btn.setAccessibleName("切换主题")
        self.theme_btn.setAccessibleDescription(f"当前为{mode_text}模式")
        self.theme_btn.setToolTip(f"当前{mode_text}模式，点击切换主题")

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
        self._account_column_widget.setVisible(not collapsed)
        self.version_label.setVisible(not collapsed)
        if collapsed:
            self.login_button.hide()
        elif self._login_status is not None:
            self.login_button.setVisible(self._login_status.needs_login or self._login_status.needs_relogin)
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
        self._apply_avatar(self._avatar_path, self._avatar_initial)

    def _apply_avatar(self, path: str, initial: str):
        """Render a round avatar, falling back to a themed initial badge."""
        self._avatar_path = str(path or "")
        self._avatar_initial = str(initial or "").strip()
        size = 30
        pixmap = QPixmap()
        if self._avatar_path and not pixmap.load(self._avatar_path):
            pixmap = QPixmap()
        canvas = QPixmap(size, size)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, size, size))
        painter.setClipPath(clip)
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                size, size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(
                QPointF((size - scaled.width()) / 2.0, (size - scaled.height()) / 2.0), scaled
            )
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(THEME.accent))
            painter.drawEllipse(QRectF(0, 0, size, size))
            letter = self._avatar_initial[:1].upper() if self._avatar_initial else "T"
            font = QFont()
            font.setPointSizeF(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()
        self.avatar_label.setPixmap(canvas)

    def set_login_status(self, status):
        """Display nickname, numeric ID, avatar, login state and re-login action."""
        self._login_status = status
        self.status_dot.set_tone(status.tone)
        name = status.display_name or "Telegram 未登录"
        self.name_label.setText(name)
        username = str(getattr(status, "username", "") or "").strip().lstrip("@")
        self.username_label.setText(f"@{username}" if username else "")
        self.username_label.setVisible(bool(username))
        self.id_label.setText(f"ID {status.user_id}" if status.user_id else "")
        self.id_label.setVisible(bool(status.user_id))
        self.status_text.setText(status.label)
        self.name_label.setToolTip(status.tooltip)
        self.username_label.setToolTip(status.tooltip)
        self.id_label.setToolTip(status.tooltip)
        self.status_text.setToolTip(status.tooltip)
        self.status_box.setAccessibleName(status.tooltip)
        self.status_box.setToolTip(status.tooltip)
        self.avatar_label.setToolTip(status.tooltip)
        self._apply_avatar(status.avatar_path, status.display_name or status.first_name or "T")
        if status.needs_relogin:
            self.login_button.setText("重新登录")
        elif status.needs_login:
            self.login_button.setText("登录 Telegram")
        self.login_button.setVisible(
            not self._collapsed and (status.needs_login or status.needs_relogin)
        )
        self._status_layout.setAlignment(
            Qt.AlignmentFlag.AlignCenter if self._collapsed else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )

    def set_connection_status(self, connected: bool, text: str = ""):
        label = text or ("Telegram 已连接" if connected else "Telegram 未连接")
        if self._login_status is not None:
            # Preserve the richer account card (nickname/ID/avatar/status) while
            # still honouring legacy connection-only updates.
            self.status_dot.set_tone(self._login_status.tone)
            return
        self.status_dot.set_tone(_connection_tone(label, connected))
        self.status_text.setText(label)
        self.status_box.setAccessibleName(label)
        self.status_box.setToolTip(self.status_text.toolTip())

    def setCurrentRow(self, row: int):
        self.list.setCurrentRow(row)

    def currentRow(self) -> int:
        return self.list.currentRow()


__all__ = ["NAV_GROUPS", "NAV_ITEMS", "NavigationSidebar"]
