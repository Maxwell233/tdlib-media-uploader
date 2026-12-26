# -*- coding: utf-8 -*-
"""System tray icon with a small set of upload shortcuts."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .floating_monitor import FloatingMonitor


class TrayController(QSystemTrayIcon):
    """Provide quick access to the main window, pause/resume and the monitor."""

    def __init__(self, window, parent=None):
        icon = window.windowIcon() or QApplication.windowIcon() or QIcon()
        super().__init__(icon, parent)
        self.window = window
        self.setToolTip("TDLib Media Uploader")

        menu = QMenu()
        self.show_action = QAction("显示主窗口", menu)
        self.pause_action = QAction("暂停 / 继续上传", menu)
        self.monitor_action = QAction("显示 / 隐藏悬浮窗", menu)
        self.quit_action = QAction("退出程序", menu)
        for action in (self.show_action, self.pause_action, self.monitor_action, self.quit_action):
            menu.addAction(action)
        self.setContextMenu(menu)

        self.show_action.triggered.connect(self._show_window)
        self.pause_action.triggered.connect(self._toggle_pause)
        self.monitor_action.triggered.connect(self._toggle_monitor)
        self.quit_action.triggered.connect(self._quit)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_window()

    def _show_window(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def _toggle_pause(self):
        toggle = getattr(self.window, "_toggle_queue_pause", None)
        if callable(toggle):
            toggle()
            return
        queue = getattr(self.window, "queue", None)
        if queue is not None:
            queue.set_paused(not queue.store.paused)

    def _toggle_monitor(self):
        monitor = getattr(self.window, "floating_monitor", None)
        if isinstance(monitor, FloatingMonitor):
            monitor.setVisible(not monitor.isVisible())

    def _quit(self):
        # closeEvent may minimize to tray instead of quitting; mark an explicit
        # tray quit before asking the window to close. Defer the close until the
        # tray context menu has returned so Windows does not swallow it.
        self.window._tray_quit = True
        self.hide()
        QTimer.singleShot(0, self.window.close)


__all__ = ["TrayController"]
