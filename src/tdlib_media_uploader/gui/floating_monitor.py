# -*- coding: utf-8 -*-
"""Rounded, theme-aware floating upload monitor with progress and speed."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtCore import QRectF
from PySide6.QtGui import QAction, QBrush, QColor, QContextMenuEvent, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .components.primitives import ElidedLabel
from .theme import SPACE, THEME


def format_speed(speed: float) -> str:
    """Human readable transfer speed in bytes per second."""
    value = max(0.0, float(speed or 0))
    if value <= 0:
        return "0 KB/s"
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.0f} {unit}" if unit == "B/s" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB/s"


class FloatingMonitor(QWidget):
    """Always-on-top, draggable floating upload monitor.

    Three clean rows: title + speed, thin progress rail + percent / file count,
    and the current file name.  Top-right hover-friendly buttons open the main
    window, collapse details or hide the card; right-click keeps the full menu.
    """

    show_main_requested = Signal()
    quit_requested = Signal()
    visibility_changed = Signal(bool)

    EXPANDED_HEIGHT = 136
    COMPACT_HEIGHT = 76

    def __init__(self, parent=None):
        super().__init__(
            None if parent is None else parent,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle("上传悬浮窗")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("floatingMonitor")
        self.setMinimumSize(300, self.COMPACT_HEIGHT)
        self.resize(360, self.EXPANDED_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setToolTip("拖动可移动位置；右上角可显示主窗口、折叠或隐藏；右键查看更多选项")
        self._drag_origin = None
        self._ratio = 0.0
        self._positioned = False
        self._compact = False
        self._last_album_text = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(6)

        # Row 1: title on left, compact text action buttons on right.
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        self.title_label = QLabel("上传监控")
        self.title_label.setObjectName("floatingTitle")
        head.addWidget(self.title_label)
        head.addStretch(1)

        self.compact_button = QPushButton("收起")
        self.compact_button.setObjectName("floatingChipButton")
        self.compact_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.compact_button.setToolTip("折叠为紧凑小条 / 展开详情")
        self.compact_button.clicked.connect(self.toggle_compact)
        self.open_main_button = QPushButton("主窗口")
        self.open_main_button.setObjectName("floatingChipButton")
        self.open_main_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_main_button.setToolTip("显示主窗口")
        self.open_main_button.clicked.connect(self.show_main_requested.emit)
        self.hide_button = QPushButton("隐藏")
        self.hide_button.setObjectName("floatingChipButton")
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.setToolTip("隐藏悬浮窗（可在托盘菜单重新打开）")
        self.hide_button.clicked.connect(self.hide)
        for button in (self.compact_button, self.open_main_button, self.hide_button):
            head.addWidget(button)
        layout.addLayout(head)

        # Row 2: slim rounded progress bar + percent at the end of the bar.
        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(0, 0, 0, 0)
        bar_row.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setObjectName("floatingProgress")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("floatingPercent")
        self.percent_label.setMinimumWidth(34)
        self.percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar_row.addWidget(self.progress, 1)
        bar_row.addWidget(self.percent_label)
        layout.addLayout(bar_row)

        # Row 3: speed on left, file count on right (each piece of info shown once).
        speed_row = QHBoxLayout()
        speed_row.setContentsMargins(0, 0, 0, 0)
        speed_row.setSpacing(8)
        self.speed_label = QLabel("0 KB/s")
        self.speed_label.setObjectName("floatingSpeed")
        self.detail_label = ElidedLabel("空闲")
        self.detail_label.setObjectName("floatingDetail")
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        speed_row.addWidget(self.speed_label)
        speed_row.addStretch(1)
        speed_row.addWidget(self.detail_label, 1)
        layout.addLayout(speed_row)

        # Row 4: current file name (full name in tooltip).
        self.file_label = ElidedLabel("等待上传任务")
        self.file_label.setObjectName("floatingDetail")
        layout.addWidget(self.file_label)
        # Store layout wrappers so compact mode hides all widgets on those rows.
        self._compact_widgets = (self.speed_label, self.detail_label, self.file_label)

        self.refresh_theme()

    def paintEvent(self, event):
        """Paint an opaque rounded card so corners are cleanly transparent."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setBrush(QBrush(QColor(THEME.bg_card)))
        painter.setPen(QPen(QColor(THEME.border_hover), 1.0))
        painter.drawRoundedRect(rect, 12, 12)
        painter.end()
        super().paintEvent(event)

    def refresh_theme(self):
        """Repaint card surface and polish when the application theme changes."""
        self.compact_button.setText("展开" if self._compact else "收起")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_compact(self, compact: bool):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        for widget in self._compact_widgets:
            widget.setVisible(not compact)
        self.resize(self.width(), self.COMPACT_HEIGHT if compact else self.EXPANDED_HEIGHT)
        self.refresh_theme()

    def toggle_compact(self):
        self.set_compact(not self._compact)

    def _build_context_menu(self) -> QMenu:
        menu = QMenu(self)
        show_action = QAction("显示主窗口", menu)
        hide_action = QAction("隐藏悬浮窗", menu)
        quit_action = QAction("退出程序", menu)
        for action in (show_action, hide_action, quit_action):
            menu.addAction(action)
        show_action.triggered.connect(self.show_main_requested.emit)
        hide_action.triggered.connect(self.hide)
        quit_action.triggered.connect(self.quit_requested.emit)
        return menu

    def _show_context_menu(self, global_pos):
        self._build_context_menu().exec(global_pos)

    def contextMenuEvent(self, event: QContextMenuEvent):
        self._show_context_menu(event.globalPos())
        event.accept()

    def update_progress(self, payload: dict):
        """Feed a worker progress payload into the floating monitor."""
        if not isinstance(payload, dict):
            return
        raw_ratio = payload.get("ratio")
        try:
            ratio = float(raw_ratio) if raw_ratio is not None else 0.0
        except (TypeError, ValueError):
            ratio = 0.0
        self._ratio = min(1.0, max(0.0, ratio))
        self.progress.setValue(round(self._ratio * 100))
        self.percent_label.setText(f"{round(self._ratio * 100)}%")
        self.speed_label.setText(format_speed(payload.get("speed", 0)))
        done = int(payload.get("done_files", 0) or 0)
        total = int(payload.get("total_files", 0) or 0)
        self.detail_label.setText(f"{done} / {total} 个文件" if total > 0 else ("空闲" if done == 0 else f"已完成 {done} 个文件"))

        album_number = payload.get("album_number")
        album_total = payload.get("album_total")
        if isinstance(album_number, int) and album_number > 0:
            self.title_label.setText(
                f"上传监控 · 第 {album_number} / {album_total} 组"
                if isinstance(album_total, int) and album_total > 0
                else f"上传监控 · 第 {album_number} 组"
            )
        else:
            self.title_label.setText("上传监控")

        files = payload.get("files") or []
        filename = ""
        for item in files:
            if isinstance(item, dict) and item.get("state") == "uploading":
                filename = str(item.get("name") or "")
                break
        if not filename and total > 0 and done >= total:
            filename = "全部文件已处理完成"
        self.file_label.setText(filename or "正在处理当前分组…")

    def reset(self):
        self._ratio = 0.0
        self.progress.setValue(0)
        self.percent_label.setText("0%")
        self.speed_label.setText("0 KB/s")
        self.detail_label.setText("空闲")
        self.file_label.setText("等待上传任务")
        self.title_label.setText("上传监控")

    def showEvent(self, event):
        super().showEvent(event)
        if not self._positioned:
            self._positioned = True
            screen = QGuiApplication.screenAt(self.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                self.move(area.right() - self.width() - 24, area.bottom() - self.height() - 24)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_compact()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_origin = None
        super().mouseReleaseEvent(event)


__all__ = ["FloatingMonitor", "format_speed"]
