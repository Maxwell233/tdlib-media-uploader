# -*- coding: utf-8 -*-
"""Sidebar navigation: brand block, grouped routes, connection state, theme switch."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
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
COLLAPSED_WIDTH = 72


def _hamburger_icon(color: str) -> QIcon:
    """Three-bar toggle icon like Telegram Desktop's rail header."""
    canvas = QPixmap(24, 24)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    for y in (6.0, 12.0, 18.0):
        painter.drawLine(QPointF(4.5, y), QPointF(19.5, y))
    painter.end()
    return QIcon(canvas)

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
    collapse_requested = Signal()
    collapsed_changed = Signal(bool)

    NAV_ITEMS = NAV_ITEMS

    def __init__(self, version: str | None = None, parent=None, *, preferences=None):
        super().__init__(parent)
        self.setObjectName("sidebarFrame")
        self.setFixedWidth(COLLAPSED_WIDTH)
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

        self.list.setObjectName("navList")
        self.list.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.set_collapsed(True)
        self.set_connection_status(False)

    # -- construction --------------------------------------------------
    def _build_brand(self) -> QWidget:
        brand = QWidget()
        brand.setObjectName("sidebarBrandBox")
        brand.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        brand_layout = QVBoxLayout(brand)
        brand_layout.setContentsMargins(12, 17, 12, 10)
        brand_layout.setSpacing(2)
        self._brand_layout = brand_layout

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(9)
        self._title_row = title_row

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
        self._title_stretch = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        title_row.addItem(self._title_stretch)

        self.collapse_btn = QPushButton()
        self.collapse_btn.setObjectName("sidebarCollapseBtn")
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setFixedSize(28, 28)
        self.collapse_btn.setIconSize(QSize(16, 16))
        self.collapse_btn.setIcon(_hamburger_icon(THEME.text_muted))
        self.collapse_btn.setToolTip("切换窄栏模式（图标 + 短文字）")
        self.collapse_btn.setAccessibleName("切换侧栏宽度")
        self.collapse_btn.setVisible(False)
        self.collapse_btn.clicked.connect(self.collapse_requested.emit)
        title_row.addWidget(self.collapse_btn)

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
        footer.setObjectName("sidebarFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 8, 8, 10)
        footer_layout.setSpacing(6)
        self._footer_layout = footer_layout

        self.status_box = QFrame()
        self.status_box.setObjectName("sidebarStatusBox")
        self._status_layout = QVBoxLayout(self.status_box)
        self._status_layout.setContentsMargins(5, 7, 5, 7)
        self._status_layout.setSpacing(6)

        account_row = QHBoxLayout()
        account_row.setContentsMargins(0, 0, 0, 0)
        account_row.setSpacing(5)
        self.avatar_label = QLabel()
        self.avatar_label.setObjectName("sidebarAvatar")
        self.avatar_label.setFixedSize(32, 32)
        self.avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        account_row.addWidget(self.avatar_label)
        account_row.setAlignment(self.avatar_label, Qt.AlignmentFlag.AlignTop)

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
        self._version_stretch = QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        version_row.addItem(self._version_stretch)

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
        """Always-on 72px icon+label rail (expanded sidebar mode removed)."""
        del collapsed
        already_narrow = self._collapsed and getattr(self.list, "_collapsed", False)
        self._collapsed = True
        self.setFixedWidth(COLLAPSED_WIDTH)
        if already_narrow:
            self.brand_mark.setVisible(True)
            self.collapse_btn.setVisible(False)
            return
        collapsed = True
        self.list.set_collapsed(True)
        self._brand_text.setVisible(False)
        self.brand_mark.setVisible(True)
        self.brand_mark.setToolTip("TDLib Uploader")
        self._brand_layout.setContentsMargins(0, 12, 0, 6)
        self._title_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Expanded mode is retired: no hamburger switch, brand mark sits on the
        # 36px centre line and the full account identity lives in the top chip.
        self.collapse_btn.setVisible(False)
        self._title_stretch.changeSize(0, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        self._version_stretch.changeSize(0, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        self._title_row.invalidate()
        self._version_row.invalidate()

        self._account_column_widget.setVisible(not collapsed)
        self.version_label.setVisible(not collapsed)
        self.status_dot.setVisible(not collapsed)
        self.status_box.setProperty("compact", "true" if collapsed else "false")
        self.status_box.style().unpolish(self.status_box)
        self.status_box.style().polish(self.status_box)
        self._footer_layout.setContentsMargins(*( (6, 4, 6, 8) if collapsed else (8, 8, 8, 10) ))
        self._status_layout.setContentsMargins(*( (0, 4, 0, 4) if collapsed else (5, 7, 5, 7) ))
        self._status_layout.setSpacing(0 if collapsed else 6)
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
        self.layout().invalidate()
        self.layout().activate()
        self._apply_avatar(self._avatar_path, self._avatar_initial)
        self.collapsed_changed.emit(collapsed)

    def showEvent(self, event):
        super().showEvent(event)
        # Once mapped on screen devicePixelRatioF() reflects the real monitor DPI
        # (e.g. 1.25 at 125%); re-render the round avatar at native pixel density.
        self._apply_avatar(self._avatar_path, self._avatar_initial)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def refresh_theme(self):
        """Refresh styling and re-polish dynamic elements."""
        self._refresh_theme_button()
        self.collapse_btn.setIcon(_hamburger_icon(THEME.text_muted))
        self.list.refresh_theme()
        self.brand_mark.update()
        self.status_dot.update()
        self._apply_avatar(self._avatar_path, self._avatar_initial)

    def _apply_avatar(self, path: str, initial: str):
        """Render a round avatar, falling back to a themed initial badge."""
        self._avatar_path = str(path or "")
        self._avatar_initial = str(initial or "").strip()
        size = 32
        self.avatar_label.setFixedSize(size, size)
        pixmap = QPixmap()
        if self._avatar_path and not pixmap.load(self._avatar_path):
            pixmap = QPixmap()
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        phys = max(1, int(round(size * dpr)))
        canvas = QPixmap(phys, phys)
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
        painter.setClipPath(clip)
        if not pixmap.isNull():
            side = min(pixmap.width(), pixmap.height())
            src = QRectF(
                (pixmap.width() - side) / 2.0, (pixmap.height() - side) / 2.0,
                side, side,
            )
            painter.drawPixmap(QRectF(0, 0, size, size), pixmap, src)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(THEME.accent))
            painter.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
            letter = self._avatar_initial[:1].upper() if self._avatar_initial else "T"
            font = QFont()
            font.setPixelSize(14)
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
        self.avatar_label.setToolTip(self.status_text.toolTip() or label)

    def setCurrentRow(self, row: int):
        self.list.setCurrentRow(row)

    def currentRow(self) -> int:
        return self.list.currentRow()


__all__ = ["NAV_GROUPS", "NAV_ITEMS", "NavigationSidebar"]
