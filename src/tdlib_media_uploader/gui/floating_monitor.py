# -*- coding: utf-8 -*-
"""Xunlei-style floating upload monitor with progress and speed."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QContextMenuEvent, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from .components.primitives import ElidedLabel
from .theme import SPACE
from ..i18n import label as L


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
    """Always-on-top, draggable, read-only floating upload monitor.

    The window displays progress and speed only; its right-click context menu
    offers show main window, hide and quit (no upload pause control).
    """

    show_main_requested = Signal()
    quit_requested = Signal()
    visibility_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle(L("上传悬浮窗", "Upload monitor"))
        self.setFixedSize(300, 112)
        self.setObjectName("floatingMonitor")
        self.setToolTip(
            L("右键可显示主窗口、隐藏悬浮窗或退出程序", "Right-click for options")
        )
        self._drag_origin = None
        self._ratio = 0.0
        self._positioned = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        layout.setSpacing(SPACE["xs"])

        head = QHBoxLayout()
        head.setSpacing(SPACE["xs"])
        title = QLabel(L("上传监控", "Upload"))
        title.setObjectName("sectionTitle")
        self.speed_label = QLabel("0 KB/s")
        self.speed_label.setObjectName("mutedLabel")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.speed_label)
        layout.addLayout(head)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        layout.addWidget(self.progress)

        percent_row = QHBoxLayout()
        self.percent_label = QLabel("0%")
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        self.percent_label.setFont(font)
        self.detail_label = ElidedLabel(L("空闲", "Idle"))
        self.detail_label.setObjectName("mutedLabel")
        percent_row.addWidget(self.percent_label)
        percent_row.addWidget(self.detail_label, 1)
        layout.addLayout(percent_row)

        self.file_label = ElidedLabel(L("等待上传任务", "Waiting"))
        self.file_label.setObjectName("mutedLabel")
        layout.addWidget(self.file_label)

    def _build_context_menu(self) -> QMenu:
        menu = QMenu(self)
        show_action = QAction(L("显示主窗口", "Show window"), menu)
        hide_action = QAction(L("隐藏悬浮窗", "Hide monitor"), menu)
        quit_action = QAction(L("退出程序", "Exit"), menu)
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
        speed = format_speed(payload.get("speed", 0))
        self.speed_label.setText(speed)
        done = int(payload.get("done_files", 0) or 0)
        total = int(payload.get("total_files", 0) or 0)
        self.detail_label.setText(f"{done}/{total} · {speed}")
        files = payload.get("files") or []
        filename = ""
        for item in files:
            if isinstance(item, dict) and item.get("state") == "uploading":
                filename = str(item.get("name") or "")
                break
        self.file_label.setText(
            filename or str(payload.get("album_number") or L("正在上传", "Uploading"))
        )
        self.file_label.setToolTip(filename)

    def reset(self):
        self._ratio = 0.0
        self.progress.setValue(0)
        self.percent_label.setText("0%")
        self.speed_label.setText("0 KB/s")
        self.detail_label.setText(L("空闲", "Idle"))
        self.file_label.setText(L("等待上传任务", "Waiting"))

    def showEvent(self, event):
        super().showEvent(event)
        if not self._positioned:
            self._positioned = True
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                self.move(
                    area.right() - self.width() - 24, area.bottom() - self.height() - 24
                )
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_origin is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_origin = None
        super().mouseReleaseEvent(event)


__all__ = ["FloatingMonitor", "format_speed"]
