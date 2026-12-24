"""Keep the Qt event loop and upload workers alive while the window is hidden."""

from ..i18n import tr

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon, QToolButton

from ..upload.queue import TaskStatus


class BackgroundTray(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.preferences = window.nav_sidebar.preferences
        self.background = False
        self.icon = QSystemTrayIcon(window)
        image = window.windowIcon()
        if image.isNull():
            image = window.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.icon.setIcon(image)
        self.menu = QMenu(window)
        self.menu.addAction(tr("显示主窗口"), self.restore)
        self.toggle = self.menu.addAction(tr("暂停队列"), self.toggle_queue)
        self.menu.addSeparator()
        self.menu.addAction(tr("完全退出"), window.request_exit)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self.activated)
        self.icon.messageClicked.connect(self.restore)
        self.menu.aboutToShow.connect(self.refresh)
        window.queue.changed.connect(self.refresh)

        self.button = QToolButton(window)
        self.button.setText(tr("收至托盘"))
        self.button.setToolTip(tr("隐藏主窗口，上传和定时调度继续运行"))
        self.button.clicked.connect(self.hide_window)
        window.statusBar().addPermanentWidget(self.button)
        options = window.task_page.queue_menu
        options.addSeparator()
        self.on_close = options.addAction(tr("关闭窗口时收至托盘"))
        self.on_close.setCheckable(True)
        self.on_close.setChecked(self.preferences.close_to_tray)
        self.on_close.triggered.connect(self.save_choice)
        options.addAction(tr("完全退出"), window.request_exit)
        self.watch = QTimer(self)
        self.watch.setInterval(5000)
        self.watch.timeout.connect(self.check_tray)
        self.refresh()

    def save_choice(self, checked):
        try:
            self.preferences.save_close_to_tray(checked)
        except (OSError, ValueError, RuntimeError) as exc:
            self.on_close.setChecked(self.preferences.close_to_tray)
            self.window.statusBar().showMessage(tr('托盘设置保存失败：{0}').format(exc))

    def refresh(self):
        queue = self.window.queue
        store = queue.store
        count = sum(t.status is TaskStatus.PENDING for t in store.tasks)
        blocked = queue.write_blocked or store.error or store.blocked_reason
        if blocked:
            state = tr("队列需处理")
        elif queue.worker:
            state = tr("上传中 · 后续已暂停") if store.paused else tr("上传中")
        elif queue.recovery_busy:
            state = tr("正在核对任务")
        elif store.paused:
            state = tr("队列已暂停")
        else:
            state = tr("等待调度") if count else tr("空闲")
        self.icon.setToolTip(tr('TDLib Media Uploader · {0} · {1} 个等待').format(state, count))
        self.toggle.setText(tr("继续队列") if store.paused else tr("暂停后续任务"))
        self.toggle.setEnabled(
            not (
                queue.closing
                or queue.recovery_busy
                or queue.write_blocked
                or store.error
            )
        )

    def toggle_queue(self):
        queue = self.window.queue
        if not queue.closing:
            queue.request_paused(not queue.store.paused)

    def available(self):
        return QSystemTrayIcon.isSystemTrayAvailable() and not self.icon.icon().isNull()

    def hide_window(self):
        if self.window.queue.closing or QApplication.activeModalWidget() is not None:
            return False
        if self.available():
            self.icon.show()
            if self.icon.isVisible():
                self.background = True
                self.watch.start()
                self.window.hide()
                return True
        self.window.statusBar().showMessage(tr("当前系统托盘不可用，请使用最小化按钮"))
        return False

    def check_tray(self):
        if self.background and (not self.available() or not self.icon.isVisible()):
            self.restore()
            self.window.statusBar().showMessage(tr("托盘不可用，已恢复主窗口"))

    def activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore()

    def restore(self):
        self.background = False
        self.watch.stop()
        window = self.window
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.show()
        window.raise_()
        window.activateWindow()
        self.icon.hide()

    def reveal_if_hidden(self):
        if self.background:
            self.restore()

    def notify(self, text):
        if self.background and QSystemTrayIcon.supportsMessages():
            self.icon.showMessage("TDLib Media Uploader", text)

    def shutdown(self):
        self.background = False
        self.watch.stop()
        self.icon.hide()
