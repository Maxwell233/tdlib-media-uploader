# -*- coding: utf-8 -*-
"""PySide6 desktop interface for TDLib Media Uploader.

The GUI is the only user-facing interface.  Upload cores remain the source of
truth for scanning, Album creation, TDLib requests and resumable state.
"""

from __future__ import annotations

from ..i18n import tr, label as L

from functools import partial
from pathlib import Path
import sys


if __name__ == "__main__" and not getattr(sys, "frozen", False):
    print(
        tr("此应用仅支持从发布包运行，请从 GitHub Releases 下载对应平台的程序包。"),
        file=sys.stderr,
    )
    raise SystemExit(2)

from ..core.filesystem import stable_path
from ..core.identity import canonical_target, validate_send_target
from ..core.logging import write_app_log
from ..core.upload_state import UploadState
from PySide6.QtCore import QObject, QSize, QTimer, Signal, Slot, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QWidget,
)
from ..config.paths import (
    RESOURCE_DIR, DATA_DIR,
    read_version, ensure_data_dirs,
)
from .instance_lock import InstanceLock
from .application import run_self_test
from .events import AuthBridge
from .pages import (
    HomePage,
    ImagePage,
    MixedPage,
    TaskPage,
    UploadHubPage,
    VideoPage,
)
from .workers import ScanWorker, UploadWorker
from .queue_controller import QueueController
from ..config.snapshot import snapshot_config
from ..telegram.session import TDLibSessionManager
from ..telegram.targets import TargetRejected, pending_media_kinds
from .target_lookup import TargetLookupWorker, has_telegram_credentials
from ..upload.queue import ACTION_REQUIRED, ACTIVE, TaskStatus, UploadTask
from ..upload.queue_store import UploadQueue


PROJECT_DIR = RESOURCE_DIR
APP_VERSION = read_version()

from .tools import (
    MEDIA_KINDS,
    KIND_PATH_KEYS,
    KIND_PATH_CONFIG_KEYS,
    require_kind as _require_kind,
    kind_label as _kind_label,
    format_size as _fmt_size,
    format_eta as _fmt_eta,
    prepare_windows_app_identity as _prepare_windows_app_identity,
    prepare_qt_plugins as _prepare_qt_plugins,
    configure_high_dpi as _configure_high_dpi,
    application_icon as _application_icon,
)
from .config_service import (
    _CONFIG_CREATED,
    get_cfg as _cfg,
    target_for as _target_for,
    source_root_for as _source_root_for,
    write_config_values,
)
from . import config_service
from .history_service import load_history as _load_history, save_history as _save_history
from .cache_service import ALL_CACHE_KEYS, current_cache_targets
from .scanner import scan_result as _scan_result


_write_config_values = write_config_values


_prepare_qt_plugins()

from .dialogs import TargetDialog
from .pages import (
    HistoryPage,
    InflightPage,
    SettingsPage,
)
from .components import AppStatusBar, NavigationSidebar
from .theme import initialize_theme
from .preferences import UiPreferences
from .tray import BackgroundTray


class _WorkspaceLayout(QHBoxLayout):
    """Let the viewport use the pages' minimum sizes on short screens.

    The hidden task tabs contain wrapping labels. Using their preferred height
    here pushes the footer of every other page below the viewport.
    """

    def hasHeightForWidth(self):
        return False


class MainWindow(QMainWindow):
    telegram_connection_changed = Signal(str)

    def __init__(self, *, queue_store=None, preferences=None):
        super().__init__()
        global cfg
        cfg = config_service.get_config()
        application = QApplication.instance()
        if application is not None:
            self.setWindowIcon(application.windowIcon())
        self.setWindowTitle(f"TDLib Media Uploader · V{APP_VERSION} · Maximum 2026")
        self.setMinimumSize(880, 580)
        self.resize(1280, 820)
        self._screen_geometry_connection = None
        self._screen_tracking = False
        self._cache_clear_worker = None
        self._target_editor_open = False
        self._target_check_worker = None
        self._target_check_draft = None
        self._close_after_target_check = False
        self._close_after_recovery = False
        self._close_after_upload = False
        self._close_after_session = False
        self.scanners: dict[str, ScanWorker] = {}
        self._build_ui(preferences)
        self.telegram_connection_changed.connect(self._telegram_connection, Qt.ConnectionType.QueuedConnection)
        self.telegram_session = TDLibSessionManager(self.telegram_connection_changed.emit)
        store = queue_store if queue_store is not None else UploadQueue(DATA_DIR / "upload_queue.json")
        self.queue = QueueController(store, self._make_upload_worker, self._can_start_queue, self)
        self.task_page.queue_menu.addAction(tr("定时上传与优先级…"), self._reschedule)
        self.history_page.message_requested.connect(self._history_link)
        self.history_page.rescan_requested.connect(self._rescan_history)
        self._exiting = False
        self.tray = BackgroundTray(self)
        from .floating_monitor import FloatingMonitor
        self.floating_monitor = FloatingMonitor()
        self.floating_monitor.show_main_requested.connect(self.tray.restore)
        self.floating_monitor.quit_requested.connect(self.request_exit)
        self.home.metadata_button.clicked.connect(self._metadata)
        self._add_language_menu()
        from . import review
        review.install(self)
        self.queue.timer.timeout.connect(lambda: review.poll(self))
        self.queue.confirm_binding = self._confirm_binding
        self.queue.changed.connect(self._refresh_queue)
        self.queue.error.connect(self._queue_error)
        self.queue.launched.connect(self._upload_launched)
        self.queue.ended.connect(self._upload_finished)
        self.task_page.queue_pause_requested.connect(self.queue.request_paused)
        self.task_page.disconnect_requested.connect(self._disconnect_telegram)
        self.task_page.queue_move_requested.connect(self.queue.move)
        self.task_page.queue_top_requested.connect(self.queue.move_to_top)
        self.task_page.queue_remove_requested.connect(self.queue.remove)
        self.task_page.queue_clear_requested.connect(self.queue.clear_finished)
        self.task_page.queue_restore_requested.connect(self._restore_queued_task)
        self.task_page.queue_recheck_requested.connect(self._recheck_queued_task)
        self.task_page.queue_skip_requested.connect(self._skip_queued_task)
        self.task_page.album_skip_requested.connect(self._skip_queued_album)
        self.task_page.album_retry_requested.connect(self._retry_queued_album)
        self.task_page.queue_inflight_requested.connect(
            lambda: self.sidebar.setCurrentRow(self.sidebar_rows["inflight"])
        )
        self.queue.skipped.connect(self._record_skipped_task)
        self.queue.recovery_progress.connect(self.task_page.show_recovery_progress)
        self.queue.recovery_finished.connect(self._queue_recovery_finished)
        self.task_page.queue_cancel_requested.connect(self.queue.cancel_recovery)
        self.settings_page.storage_panel.cancel_cleanup_requested.connect(self._cancel_cache_clear)
        from .automation import Automation
        self.automation = Automation(self)
        self._refresh_pages()
        self._refresh_queue()
        if store.error:
            write_app_log("ERROR", store.error, source="upload/queue")
            self.statusBar().showMessage(store.error)
        elif store.paused and any(task.status in ACTION_REQUIRED | {TaskStatus.PENDING} for task in store.tasks):
            self.statusBar().showMessage(tr("发现未完成的上传队列。请在任务中心查看并继续队列。"))

    @property
    def worker(self):
        return self.queue.worker

    def _upload_page(self, kind: str):
        """Return a media page after validating the explicit route kind."""

        return self.upload_pages[_require_kind(kind)]

    def _sidebar_row(self, kind: str) -> int:
        return self.sidebar_rows[_require_kind(kind)]

    def _build_ui(self, preferences=None):
        central = QWidget()
        root = _WorkspaceLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.workspace_scroll = QScrollArea()
        self.workspace_scroll.setWidgetResizable(True)
        self.workspace_scroll.setWidget(central)
        self.setCentralWidget(self.workspace_scroll)

        self.nav_sidebar = NavigationSidebar(version=APP_VERSION, preferences=preferences)
        self.nav_sidebar.theme_save_failed.connect(self._theme_warning)
        self.sidebar = self.nav_sidebar.list
        root.addWidget(self.nav_sidebar)

        self.stack = QStackedWidget()
        self.home = HomePage()
        self.video_page = VideoPage()
        self.image_page = ImagePage()
        self.mixed_page = MixedPage()
        self.upload_hub = UploadHubPage(self.video_page, self.image_page, self.mixed_page)
        self.task_page = TaskPage()
        self.inflight_page = InflightPage(load_on_init=False)
        from .pages.messages import MessagesPage

        self.history_page = HistoryPage()
        self.messages_page = MessagesPage(self)
        messages_scroll = QScrollArea()
        messages_scroll.setWidgetResizable(True)
        messages_scroll.setWidget(self.messages_page)
        self.settings_page = SettingsPage(
            can_save=self._can_change_configuration, preferences=self.nav_sidebar.preferences,
        )
        self.upload_pages = {
            "video": self.video_page,
            "image": self.image_page,
            "mixed": self.mixed_page,
        }
        self.sidebar_rows = {
            "dashboard": 0,
            "upload": 1,
            "video": 1,
            "image": 1,
            "mixed": 1,
            "task": 2,
            "messages": 3,
            "inflight": 4,
            "history": 5,
            "settings": 6,
        }
        for page in (self.home, self.upload_hub, self.task_page, messages_scroll, self.inflight_page,
                     self.history_page, self.settings_page):
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        self.sidebar.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.sidebar.setCurrentRow(0)
        self.setStatusBar(AppStatusBar(self))
        self._sync_sidebar_density()
        self.task_page.open_upload.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["upload"]))
        self.home.start_upload.connect(self._open_upload)
        self.home.open_settings.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["settings"]))
        self.home.open_task_center.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["task"]))
        self.home.open_history.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["history"]))
        prefs = self.nav_sidebar.preferences
        self.task_page.set_target_label_provider(prefs.get_target_label)
        for page in self.upload_pages.values():
            page.quick_profile.activated.connect(lambda idx, p=page: self._quick_profile(p, idx))
            page.quick_profile.opening.connect(lambda p=page: self._profile_popup(p))
            self._profile_popup(page)
            page.set_target_label_provider(prefs.get_target_label)
            page.scan_requested.connect(self._scan)
            page.files_requested.connect(self._scan)
            page.scan_cancel_requested.connect(self._stop_scan)
            page.reset_state_requested.connect(self._reset_upload_state)
            page.start_requested.connect(self._start_upload)
            page.path_selected.connect(self._save_source_path)
            page.edit_target_requested.connect(self._edit_target)
            page.edit_parameters_requested.connect(self._open_upload_parameters)
        self.task_page.safe_stop_requested.connect(self._safe_stop_upload)
        self.task_page.immediate_stop_requested.connect(self._immediate_stop_upload)
        self.inflight_page.records_changed.connect(self._update_inflight_badge)
        self.history_page.snapshot_changed.connect(self.home.set_recent)
        self.inflight_page.reconciliation_requested.connect(self._reconcile_inflight)
        self.settings_page.clear_all_requested.connect(self._clear_all_cache)
        self.settings_page.clear_thumb_requested.connect(self._clear_thumb_cache)
        self.settings_page.clear_video_processed_requested.connect(
            self._clear_video_processed_cache
        )
        self.settings_page.config_saved.connect(self._on_settings_saved)

        self.statusBar().showMessage(tr("就绪"))

    def _update_inflight_badge(self, count: int | None):
        self.nav_sidebar.set_badge("inflight", count, tone="danger")

    def _sync_sidebar_density(self, width=None):
        """Collapse the sidebar to an icon rail when the window gets narrow."""
        self.nav_sidebar.set_collapsed((self.width() if width is None else width) < 1020)

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and not self._screen_tracking:
            self._screen_tracking = True
            handle.screenChanged.connect(self._track_screen)
            self._track_screen(handle.screen())

    def _track_screen(self, screen):
        if self._screen_geometry_connection is not None:
            QObject.disconnect(self._screen_geometry_connection)
            self._screen_geometry_connection = None
        if screen is not None:
            self._screen_geometry_connection = screen.availableGeometryChanged.connect(
                self._fit_available_geometry
            )
            self._fit_available_geometry(screen.availableGeometry())

    def _fit_available_geometry(self, geometry):
        frame = self.frameGeometry().size() - self.size()
        available = (geometry.size() - frame).expandedTo(QSize(1, 1))
        # The workspace scrolls when the desktop is smaller than the contents.
        self.setMinimumSize(QSize(880, 580).boundedTo(available))
        if self.isMaximized() or self.isFullScreen():
            return
        size = self.size().boundedTo(available)
        if size != self.size():
            self.resize(size)
        position = self.frameGeometry().topLeft()
        frame_size = size + frame
        position.setX(max(geometry.left(), min(position.x(), geometry.right() - frame_size.width() + 1)))
        position.setY(max(geometry.top(), min(position.y(), geometry.bottom() - frame_size.height() + 1)))
        if position != self.frameGeometry().topLeft():
            self.windowHandle().setFramePosition(position)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_sidebar_density()

    def _theme_warning(self, message):
        write_app_log("WARNING", message, source="ui/preferences")
        self.statusBar().showMessage(message)

    def refresh_theme(self):
        """Re-apply styling across composite widgets on theme switch."""
        self.statusBar().update()
        for target in (
            self.nav_sidebar,
            self.home,
            self.upload_hub,
            self.task_page,
            self.inflight_page,
            self.history_page,
            self.settings_page,
        ):
            target.refresh_theme()

    def _refresh_pages(self):
        self.video_page.refresh_config()
        self.image_page.refresh_config()
        self.mixed_page.refresh_config()
        self.settings_page.refresh()
        self.inflight_page.reload_records()
        self.history_page.reload_records()
        if _CONFIG_CREATED:
            self.statusBar().showMessage(tr("已创建 config.toml，请先在设置中填写 Telegram 信息"))

    def _on_settings_saved(self):
        affected = set()
        for section, key in getattr(self.settings_page, "saved_fields", ()):
            if section in MEDIA_KINDS:
                affected.add(section)
                if key in {"extensions", "thumbnail_timestamp_seconds"}:
                    affected.add("mixed")
            elif section.startswith("telegram."):
                affected.add(section.split(".")[-1])
            elif section == "paths" and key in KIND_PATH_CONFIG_KEYS.values():
                affected.update(k for k in MEDIA_KINDS if KIND_PATH_CONFIG_KEYS[k] == key)
            elif section not in {"cache", "upload_retry"}:
                affected.update(MEDIA_KINDS)
        for kind in affected:
            self._upload_page(kind).clear_scan_result()
        if affected:
            self.home.clear_scan()
        self._refresh_pages()
        self.statusBar().showMessage(tr("设置已保存并生效"))

    def _open_upload(self, kind: str):
        self.sidebar.setCurrentRow(self._sidebar_row(kind))
        self.upload_hub.set_current_kind(kind)
        raw_dir = str(_cfg(KIND_PATH_KEYS[kind], "") or "").strip()
        if raw_dir:
            self._scan(kind)
        else:
            self._upload_page(kind).status_label.setText(
                tr("请先选择有效的媒体来源目录，然后点击“扫描目录”")
            )

    def _rescan_history(self, record):
        kind = record.get("kind")
        if kind not in self.upload_pages or not record.get("source_dir"):
            return
        if record.get("target") and canonical_target(record["target"]) != canonical_target(_target_for(kind)):
            QMessageBox.warning(self, L("目标不同", "Target changed"),
                                L("请先在上传页选择原目标", "Select the original target on the upload page first."))
            return
        if QMessageBox.question(self, L("重新扫描", "Rescan"), str(record["source_dir"])) == QMessageBox.Yes:
            self.sidebar.setCurrentRow(self._sidebar_row(kind))
            self.upload_hub.set_current_kind(kind)
            self._save_source_path(kind, record["source_dir"], rescan=True)

    def _scan(self, kind: str, selected=None):
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("请等待缓存清理结束，或先取消清理"))
            return False
        kind = _require_kind(kind)
        if getattr(self._upload_page(kind), "source_request", None):
            self.statusBar().showMessage(tr("正在检查来源目录，请稍后扫描"))
            return False
        if self.scanners or self.automation.job:
            self.statusBar().showMessage(tr("已有目录扫描在运行，请等待完成或取消"))
            return False
        config = config_service.get_config()
        if config is None:
            self.statusBar().showMessage(tr("配置不可用，请检查设置"))
            return False
        target = _target_for(kind)
        root = Path(selected[0]).parent if selected else _source_root_for(kind)
        frozen = snapshot_config(config, kind, target, immutable=True,
                                 overrides={KIND_PATH_KEYS[kind]: root} if selected else None)
        runner = partial(_scan_result, config=frozen, target=target, source_root=root)
        if selected:
            from ..core.filesystem import selected_paths
            scan = runner
            paths = tuple(map(Path, selected))

            def runner(*args, **kwargs):
                token = selected_paths.set(paths)
                try:
                    result = scan(*args, **kwargs)
                    result["picked_files"] = len(paths)
                    return result
                finally:
                    selected_paths.reset(token)
        worker = ScanWorker(kind, scan_runner=runner)
        self.scanners[kind] = worker
        self._upload_page(kind).set_scanning(True)
        worker.progress_changed.connect(self._receive_scan_progress, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._receive_scan_finished, Qt.ConnectionType.QueuedConnection)
        worker.start()
        return True

    @Slot(str, object)
    def _receive_scan_progress(self, kind, event):
        if self.scanners.get(kind) is self.sender():
            self._scan_progress(kind, event)

    @Slot()
    def _receive_scan_finished(self):
        worker = self.sender()
        if worker is not None:
            self._scan_finished(worker)

    def _scan_finished(self, worker):
        kind = worker.kind
        if self.scanners.get(kind) is not worker:
            return
        if worker.result is not None:
            self._scan_done(kind, {**worker.result, "scan_id": worker.scan_id})
        else:
            self._scan_failed(kind, worker.error or tr("扫描线程没有返回结果"))
        worker.deleteLater()


    def _checkpoint_reset_allowed(self, kind, source_root, target) -> bool:
        if self.queue.recovery_busy:
            self.statusBar().showMessage(tr("请等待当前队列检查结束后再重置断点"))
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("请等待缓存清理结束后再重置断点"))
            return False
        if self.worker is not None or self.scanners:
            QMessageBox.warning(self, tr("任务运行中"), tr("请等待扫描完成或安全停止上传后再重置断点。"))
            return False
        if self.queue.store.error:
            self.statusBar().showMessage(self.queue.store.error)
            return False
        source_key = stable_path(source_root)
        if any(
            task.status in ACTIVE | ACTION_REQUIRED | {TaskStatus.PENDING}
            and task.kind == kind and task.target == target and stable_path(task.source_root) == source_key
            for task in self.queue.store.tasks
        ):
            self.statusBar().showMessage(tr("当前目录和目标仍有队列任务，请先处理任务再重置断点"))
            return False
        return True

    @Slot(str)
    def _reset_upload_state(self, kind: str):
        kind = _require_kind(kind)
        if not _cfg(KIND_PATH_KEYS[kind], ""):
            self.statusBar().showMessage(tr("请先配置媒体来源目录和 Telegram 目标"))
            return
        source_root = _source_root_for(kind).absolute()
        try:
            target = validate_send_target(_target_for(kind))
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            return
        if not self._checkpoint_reset_allowed(kind, source_root, target):
            return
        store = self.queue.store
        try:
            checkpoint = UploadState(
                kind=kind, source_root=source_root, target=target, create=False,
                state_dir=getattr(store.runtime_paths, f"{kind.upper()}_STATE_DIR"),
                database=store.database,
            )
            count = len(checkpoint.data["completed"])
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, tr("无法读取断点"), str(exc))
            return
        if not count:
            self.statusBar().showMessage(tr("当前目录和目标没有可重置的断点"))
            return
        label = _kind_label(kind)
        summary = self.nav_sidebar.preferences.format_target_summary(target)
        target_ids = f"Chat ID {target['chat_id']}"
        if target["forum_topic_id"]:
            target_ids += f" · Topic ID {target['forum_topic_id']}"
        answer = QMessageBox.warning(
            self,
            tr('确认重置{0}断点').format(label),
            tr('来源：{0}\n目标：{1}（{2}）\n将清除该目录和目标的 {3} 条{4}文件断点。下次扫描时这些文件可能重新列为待上传，继续上传可能产生重复消息。\n\n未确认上传仍需核对处理。是否重置？').format(source_root, summary, target_ids, count, label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes or not self._checkpoint_reset_allowed(kind, source_root, target):
            return
        try:
            checkpoint.reset_completed()
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, tr("断点重置失败"), str(exc))
            return
        self._upload_page(kind).clear_scan_result()
        self.home.clear_scan()
        self.statusBar().showMessage(tr('已重置当前目录和目标的 {0} 条{1}断点，请重新扫描').format(count, label))

    @Slot(str)
    def _stop_scan(self, kind: str):
        kind = _require_kind(kind)
        scanner = self.scanners.get(kind)
        if scanner is None or not scanner.isRunning():
            return
        scanner.request_stop()
        page = self._upload_page(kind)
        page.status_label.setText(tr("正在取消扫描…"))
        self.statusBar().showMessage(tr('正在取消{0}扫描…').format(_kind_label(kind)))

    @Slot(str, object)
    def _scan_progress(self, kind: str, payload: object):
        if not isinstance(payload, dict):
            return
        kind = _require_kind(kind)
        page = self._upload_page(kind)
        phase = str(payload.get("phase", "scan"))
        completed = max(0, int(payload.get("completed", 0) or 0))
        total = max(0, int(payload.get("total", 0) or 0))
        if phase == "exif":
            message = tr('正在读取 ExifTool 日期… {0}/{1}').format(completed, total)
        elif phase == "media_date":
            message = tr('正在读取媒体创建日期… {0}/{1}').format(completed, total)
        elif phase == "date_disabled":
            message = tr("日期读取已关闭，按文件名处理…")
        else:
            message = tr("正在扫描…")
        page.status_label.setText(message)
        self.statusBar().showMessage(message)

    def _scan_done(self, kind: str, result: dict):
        kind = _require_kind(kind)
        scanner = self.scanners.pop(kind, None)
        page = self._upload_page(kind)
        page.set_scanning(False)
        cancelled = bool(
            result.get("cancelled")
            or (scanner is not None and scanner.cancel_event.is_set())
        )
        if cancelled:
            page.set_cancelled(result)
            self.statusBar().showMessage(tr('{0}扫描已取消').format(_kind_label(kind)))
        else:
            page.set_result(result, caption_limit=self.telegram_session.caption_limit)
            self.home.update_scan(result)
            self.statusBar().showMessage(tr('{0}扫描完成').format(_kind_label(kind)))

    def _scan_failed(self, kind: str, message: str):
        kind = _require_kind(kind)
        self.scanners.pop(kind, None)
        page = self._upload_page(kind)
        page.set_scan_failed(message)
        self.statusBar().showMessage(message)

    def _save_source_path(self, kind: str, path: str, *, rescan=False):
        kind = _require_kind(kind)
        if not self._can_change_configuration():
            self._upload_page(kind).refresh_config()
            return
        from threading import Thread
        from ..config.paths import check_media_source, resolve_path

        raw = path.strip().strip('"')
        page = self._upload_page(kind)
        request = object()
        page.source_request = request
        page.draft_revision += 1
        if not raw:
            page.refresh_config()
            return
        source = resolve_path(raw).absolute()
        staging = _cfg("STAGING_DIR", None)
        errors = []

        def validate():
            try:
                check_media_source(source, staging, resolve=True)
                if not source.is_dir():
                    errors.append(tr('目录不可访问：{0}').format(source))
            except (OSError, RuntimeError, ValueError) as exc:
                errors.append(str(exc))

        worker = Thread(target=validate, daemon=True)
        worker.start()

        def complete():
            if page.source_request is not request:
                return
            if worker.is_alive():
                QTimer.singleShot(40, self, complete)
                return
            page.source_request = None
            if errors or not self._can_change_configuration():
                page.refresh_config()
                if errors:
                    QMessageBox.warning(self, tr("目录不可用"), errors[0])
                return
            self._commit_source_path(kind, str(source))
            if rescan and stable_path(_source_root_for(kind)) == stable_path(source):
                self._scan(kind)

        complete()

    def _commit_source_path(self, kind, path):
        normalized = _require_kind(kind)
        section_key = ("paths", KIND_PATH_CONFIG_KEYS[normalized])
        if path == str(_cfg(KIND_PATH_KEYS[normalized], "")):
            return
        error = _write_config_values({section_key: path})
        if error:
            QMessageBox.critical(self, tr("保存失败"), error)
            self._upload_page(kind).refresh_config()
        else:
            self._upload_page(kind).clear_scan_result()
            self.home.clear_scan()
            self._upload_page(kind).refresh_config()
            self.settings_page.refresh()
            self.statusBar().showMessage(tr("目录配置已保存"))

    def _sync_home_queue_state(self):
        tasks = self.queue.store.tasks
        unresolved = [t for t in tasks if t.status in ACTIVE | ACTION_REQUIRED | {TaskStatus.PENDING}]
        blocked = bool(
            self.queue.store.error
            or self.queue.store.blocked_reason
            or any(t.status in ACTION_REQUIRED and t.outcome != "ISOLATED" for t in unresolved)
        )
        self.nav_sidebar.set_badge(
            "task",
            len(unresolved),
            tone="warning" if blocked else "accent",
        )
        if self.worker is None:
            pending_count = sum(t.status is TaskStatus.PENDING for t in unresolved)
            self.home.set_task_idle(queued_count=pending_count, blocked=blocked)

    def _refresh_queue(self):
        recovering = self.queue.recovery_busy
        self.task_page.show_queue(self.queue.store, self.queue.write_blocked, recovering=recovering)
        self.inflight_page.set_review_blocked(recovering)
        immediate = (
            self.worker is None and not recovering and not self.queue.store.paused
            and not self.queue.store.error and not self.queue.store.blocked_reason
        )
        for page in self.upload_pages.values():
            page.set_queue_immediate(immediate)
        self._update_disconnect_button()
        self._sync_home_queue_state()

    def _update_disconnect_button(self):
        self.task_page.disconnect_button.setEnabled(
            self.worker is None and self.messages_page.worker is None
            and self.telegram_session.connection_state not in {"disconnected", "closing"}
        )

    @Slot(str)
    def _telegram_connection(self, _state):
        state = self.telegram_session.connection_state
        label = {
            "disconnected": tr("未连接"),
            "closing": tr("正在关闭 Telegram"),
            "authorization_required": tr("需要登录 Telegram"),
            "connectionStateReady": tr("已连接"),
            "connectionStateWaitingForNetwork": tr("等待网络恢复"),
            "connectionStateConnectingToProxy": tr("正在连接代理"),
            "connectionStateUpdating": tr("正在同步 Telegram"),
        }.get(state, tr("正在连接 Telegram"))
        connected = state == "connectionStateReady"
        account = self.telegram_session.account_label
        self.home.set_connection(label, connected, account=account)
        self.nav_sidebar.set_connection_status(connected, f"{label} · {account}" if account else label)
        self.task_page.set_connection_status(label, connected)
        self._update_disconnect_button()
        if state == "disconnected" and self.statusBar().currentMessage() == tr("正在关闭 Telegram 会话"):
            self.statusBar().showMessage(tr("Telegram 会话已关闭"))

    @Slot()
    def _disconnect_telegram(self):
        if self.worker is not None or not self.queue.set_paused(True):
            return
        try:
            self.telegram_session.disconnect()
        except TimeoutError:
            self.statusBar().showMessage(tr("正在关闭 Telegram 会话"))

    def _queue_recovery_allowed(self):
        if self.queue.recovery_busy:
            self.statusBar().showMessage(tr("请等待当前队列检查结束"))
            return False
        if self._cache_clear_worker is not None:
            self._queue_error(tr("请等待缓存清理结束后再处理队列任务。"))
            return False
        return True

    def _restore_queued_task(self, task_id):
        if self._queue_recovery_allowed():
            self.queue.restore(task_id)

    def _recheck_queued_task(self, task_id):
        if self._queue_recovery_allowed():
            self.queue.recheck(task_id)

    def _queue_recovery_finished(self, result):
        if result.cancelled:
            self.task_page.queue_notice.setText(tr("已取消队列检查。"))
            self.statusBar().showMessage(tr("已取消队列检查。"))
        elif result.error is None:
            retry_msg = tr("已验证所选 Album 的失败文件。继续队列后将重试这些文件。")
            if result.action == "retry_album" and result.task is not None and result.task.retry_album_key:
                scope, _ = result.task.album_retry_policy(result.task.retry_album_key)
                if scope == "album":
                    retry_msg = tr("已验证所选 Album。继续队列后将重试该 Album 中所有未确认文件。")
            from ..i18n import label
            message = {
                "isolate": label("任务已隔离。可以继续其他独立任务，原发送记录仍需核对。",
                                 "Task isolated. Resume independent tasks and review the original delivery separately."),
                "restore": tr("任务已恢复到原位置。请选择继续队列。"),
                "recheck": tr("记录已核对。请选择恢复或跳过此任务。"),
                "skip": tr("已跳过未完成的上传任务。请选择继续队列。"),
                "skip_album": tr("已跳过所选 Album。请继续队列。"),
                "retry_album": retry_msg,
                "refresh_reviews": tr("未确认上传记录已更新。请在任务中心查看恢复状态。"),
            }[result.action]
            self.task_page.queue_notice.setText(message)
            self.statusBar().showMessage(message)
            if result.task is not None and result.action in {"skip", "skip_album"}:
                self._upload_page(result.task.kind).sync_task_outcomes(result.task)
        if self._close_after_recovery:
            self._close_after_recovery = False
            QTimer.singleShot(0, self.request_exit)

    def _skip_queued_task(self, task_id):
        if not self._queue_recovery_allowed():
            return
        task = next((task for task in self.queue.store.tasks if task.task_id == task_id), None)
        if task is None:
            return
        if task.status is TaskStatus.NEEDS_REVIEW:
            from ..i18n import label
            answer = QMessageBox.question(
                self, label("隔离待核对任务", "Isolate task"),
                label("保留发送保护和核对记录，允许继续其他独立任务？此操作不会重发或确认任何文件。",
                      "Keep delivery protection and allow independent tasks to run? No files will be resent or confirmed."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes and self._queue_recovery_allowed():
                self.queue.isolate(task_id)
            return
        answer = QMessageBox.question(
            self, tr("跳过未完成任务"), tr('跳过 {0} 的任务？其余未上传文件将留在原目录。').format(task.source_root),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and self._queue_recovery_allowed():
            self.queue.skip(task_id)

    def _skip_queued_album(self, task_id, album_key):
        if not self._queue_recovery_allowed():
            return
        answer = QMessageBox.question(
            self, tr("跳过 Album"), tr("是否跳过所选 Album 中仍未上传的文件？原始文件将保留。"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and self._queue_recovery_allowed():
            self.queue.skip_album(task_id, album_key)

    def _retry_queued_album(self, task_id, album_key):
        if self._queue_recovery_allowed():
            self.queue.retry_album(task_id, album_key)

    def _record_skipped_task(self, task):
        message = tr("已跳过未完成的上传任务。")
        if task.status is TaskStatus.COMPLETED:
            message = tr("已完成其余上传，剩余分组已跳过。")
        self._record_task_history(task, message)

    def _record_task_history(self, task, message, confirmed=()) -> str:
        known = task.known_confirmed
        sent = [item for item in task.items if stable_path(item.path) in confirmed]
        receipts = []
        if sent:
            for batch in getattr(getattr(self.queue, "last_result", None), "batches", ()):
                if len(batch.confirmed_items) == len(batch.message_ids):
                    receipts.extend([str(item.path.relative_to(task.source_root)), mid]
                                    for item, mid in zip(batch.confirmed_items, batch.message_ids)
                                    if stable_path(item.path) in confirmed and type(mid) is int and mid > 0)
        record = {
            "receipts": receipts, "target": dict(task.target), "account_id": task.account_id,
            "confirmed_files": len(sent),
            "confirmed_bytes": sum(item.snapshot.size for item in sent),
            "previously_confirmed": len(known.difference(confirmed)),
            "failed_files": sum(len(a.failed_paths) for a in task.album_statuses().values()),
            "skipped_files": sum(1 for p in task.plans if task.status is TaskStatus.SKIPPED
                                 or p.key in task.skipped_albums for i in p.items
                                 if stable_path(i.path) not in known),
            "task_id": task.task_id, "started_at": task.started_at, "finished_at": task.finished_at,
            "kind": task.kind, "source_dir": str(task.source_root), "total_files": len(task.items),
            "total_bytes": task.total_bytes, "success": task.status is TaskStatus.COMPLETED,
            "status": task.status.value, "outcome": task.outcome, "message": message,
        }
        from time import monotonic
        elapsed = monotonic() - getattr(self, "transfer_started", monotonic())
        self.transfer_elapsed = max(elapsed,0)
        if elapsed > 0 and sent:
            record["bytes_per_second"] = int(record["confirmed_bytes"] / elapsed)
            record["elapsed_seconds"] = round(elapsed, 3)
            if task.status is TaskStatus.COMPLETED and getattr(self,"observed_transfer",0) > 0:
                record["transfer_bytes"] = self.observed_transfer
        try:
            records = _load_history()
        except (OSError, ValueError) as exc:
            self.history_page.reload_records()
            error = tr('本次结果未写入历史：读取失败。{0}').format(exc)
        else:
            if not any(r.get("task_id") == task.task_id and r.get("finished_at") == task.finished_at
                       and r.get("started_at") == task.started_at and r.get("status") == task.status.value
                       and r.get("confirmed_files") == len(sent) for r in records):
                records.append(record)
            try:
                _save_history(records)
            except (OSError, ValueError, TypeError) as exc:
                error = tr('本次结果未写入历史：写入失败。{0}').format(exc)
            else:
                self.history_page.set_write_notice("")
                self.history_page.reload_records()
                return ""
        self.history_page.set_write_notice(error)
        write_app_log("ERROR", error, source="ui/history")
        return error

    def _queue_error(self, message):
        self.tray.notify(tr("队列异常，请打开任务中心查看"))
        write_app_log("ERROR", message, source="upload/queue")
        self.task_page.queue_notice.setText(message)
        self.statusBar().showMessage(message)

    def _reschedule(self):
        from .dialogs.schedule import edit_schedule
        key = self.task_page._selected_task()
        task = next((t for t in self.queue.store.tasks if t.task_id == key), None)
        if not task or task.status != TaskStatus.PENDING:
            self.statusBar().showMessage(tr("请选择等待中的任务"))
            return
        schedule = edit_schedule(self, task.schedule)
        if schedule and self.queue._change(self.queue.store.reschedule, key, schedule):
            self.queue.schedule()

    def _history_link(self, record, mid, copy):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication
        target = record["target"]

        def lookup(client, stop, report):
            if record.get("account_id") and client.request({"@type": "getMe"})["id"] != record["account_id"]:
                raise ValueError(tr("请切换到上传时的账号"))
            return client.request({"@type": "getMessageLink", "chat_id": target["chat_id"],
                                   "message_id": mid, "for_album": False, "media_timestamp": 0,
                                   "in_message_thread": bool(target.get("forum_topic_id")),
                                   "checklist_task_id": 0, "poll_option_id": ""})["link"]

        def show(url):
            if QUrl(url).scheme() != "https" or QUrl(url).host() != "t.me":
                raise ValueError(tr("返回的 Telegram 链接无效"))
            if copy:
                QApplication.clipboard().setText(url)
                self.statusBar().showMessage(tr("已复制消息链接"))
            elif not QDesktopServices.openUrl(QUrl(url)):
                self.statusBar().showMessage(tr("无法打开链接，请尝试复制链接"))

        self.messages_page._run(lookup, show)
        if not self.messages_page.worker:
            self.statusBar().showMessage(self.messages_page.status.text())

    def _start_upload(self, kind: str):
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("请等待清理完成后重新扫描"))
            return
        if self._target_check_worker is not None:
            self.statusBar().showMessage(tr("正在验证 Telegram 目标"))
            return
        if self.queue.recovery_busy:
            self.statusBar().showMessage(tr("请等待当前队列检查结束后再入队"))
            return
        page = self._upload_page(kind)
        result = page.result
        if getattr(page, "source_request", None):
            self.statusBar().showMessage(tr("请等待来源目录校验完成"))
            return
        if not result or not result.get("pending_files"):
            self.statusBar().showMessage(tr("请先扫描包含待上传媒体的目录"))
            return
        revision = page.draft_revision
        self._duplicates = {}
        if sum(len(p.items) for p in result["plans"]) >= 500 or result["pending_files"] >= 500 or self.automation.settings.get("sample"):
            from .task_builder import build
            build(self, page, result, kind, config_service.get_config(), revision)
            return
        try:
            task = UploadTask.from_preview(kind, result, config_service.get_config(), caption_limit=page.caption_limit)
        except (ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, tr("无法加入队列"), str(exc))
            return

        from ..core.archive import duplicates
        try:
            task = task.with_runtime(account_id=getattr(self.telegram_session, "account_id", 0) or 0)
            task._index["warnings"] = duplicates(task)
        except (RuntimeError, OSError) as exc:
            QMessageBox.warning(self, tr("无法加入队列"), str(exc))
            return
        self._validate_draft(page, result, revision, task)

    def _validate_draft(self, page, result, revision, task):
        self._duplicates = task._index.get("warnings", {})
        client = self.telegram_session.target_client(config_service.get_config())
        if client is None:
            self._confirm_enqueue(page, result, revision, task)
            return
        kinds = pending_media_kinds(task.plans)
        worker = TargetLookupWorker(
            lambda cancelled: TargetLookupWorker.directory(client, cancelled).check(task.target, kinds), self,
        )
        self._target_check_worker = worker
        self._target_check_draft = (page, result, revision, task)
        worker.finished.connect(self._finish_target_check)
        self.statusBar().showMessage(tr("正在验证 Telegram 目标与媒体权限…"))
        worker.start()

    @Slot()
    def _finish_target_check(self):
        worker, self._target_check_worker = self._target_check_worker, None
        page, result, revision, task = self._target_check_draft
        self._target_check_draft = None
        worker.deleteLater()
        if self._close_after_target_check:
            self._close_after_target_check = False
            QTimer.singleShot(0, self.request_exit)
            return
        if worker.cancelled.is_set():
            return
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("待上传清单已更新，请核对预览后重新入队"))
            return
        if isinstance(worker.error, TargetRejected):
            QMessageBox.warning(self, tr("目标验证失败"), str(worker.error))
            return
        detail = tr("等待验证。连接 Telegram 后会在发送前复核。")
        if worker.error is not None:
            detail = tr('等待验证。当前无法完成查询（{0}），发送前会再次复核。').format(worker.error)
        elif worker.result is not None:
            check = worker.result
            preferences = self.nav_sidebar.preferences
            if preferences.save_target_label(task.target, chat_title=check.chat_title, topic_name=check.topic_name):
                page.refresh_target_label()
                self.task_page.refresh_target_labels()
            if check.verified:
                task = task.with_runtime(target_verified=True)
                detail = tr("已验证目标与本批媒体权限。发送前会再次复核。")
        self._confirm_enqueue(page, result, revision, task, verification=detail)

    def _confirm_enqueue(self, page, result, revision, task, *, verification=tr("等待验证。发送前会复核目标与权限。")):
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("待上传清单已更新，请核对预览后重新入队"))
            return
        target = task.target
        preferences = self.nav_sidebar.preferences
        target_summary = preferences.format_target_summary(target)
        groups = [plan for plan in task.plans if plan.pending_items]
        count = sum(len(plan.pending_items) for plan in groups)
        size = sum(item.snapshot.size for plan in groups for item in plan.pending_items)
        detail_lines = [
            tr('待上传 {0} 个文件，约 {1}，共 {2} 组。').format(count, _fmt_size(size), len(groups)),
            tr('来源：{0}').format(task.source_root),
            tr('目标：{0}（Chat ID: {1}').format(target_summary, target['chat_id'])
            + (f" · Topic: {target['forum_topic_id']}）" if target["forum_topic_id"] else tr(" · 频道）")),
            verification,
            tr('发送账号 ID {0}').format(self.telegram_session.account_id) if getattr(self.telegram_session, "account_id",0)
            else tr("当前未绑定账号，首次执行需要手动确认登录账号。"),
            tr("按设定的时间和优先级调度，同优先级按队列顺序执行。"),
        ]
        from .task_builder import estimates
        detail_lines.append(task._index.get("estimate") or estimates(task, size, self.history_page._all_records))
        duplicates = getattr(self, "_duplicates", {})
        if duplicates:
            detail_lines.append(L("注意：历史中有相同、相似或已变更文件，继续可能重复发送。",
                                  "Previous, similar or changed files found. Continuing may send duplicates."))
            detail_lines.append(f"{len(duplicates)} · " + " / ".join(list(duplicates)[:3]))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(tr("确认加入上传队列"))
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("\n".join(detail_lines))
        timed = box.addButton(tr("定时加入…"), QMessageBox.ButtonRole.ActionRole)
        go_btn = box.addButton(tr("加入并前往任务中心"), QMessageBox.ButtonRole.AcceptRole)
        stay_btn = box.addButton(tr("加入并继续扫描"), QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel if duplicates else go_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is timed:
            from .dialogs.schedule import edit_schedule
            schedule = edit_schedule(self, task.schedule, seconds=task._index.get("seconds"))
            if schedule is None:
                return
            task = task.with_runtime(schedule=schedule)
            clicked = go_btn
        if (getattr(self.telegram_session, "account_id", 0) or 0) != task.account_id:
            self.statusBar().showMessage(L("账号已变化，请重新入队", "Account changed. Queue again."))
            return
        if clicked not in (go_btn, stay_btn) or self.queue.recovery_busy:
            return
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("待上传清单已更新，请核对预览后重新入队"))
            return
        def added():
            preferences.remember_target(target)
            if clicked is go_btn:
                self.sidebar.setCurrentRow(self.sidebar_rows["task"])
                self.task_page.select_task(task.task_id)
                self.statusBar().showMessage(tr("上传任务已加入队列"))
            else:
                self.statusBar().showMessage(tr("上传任务已加入队列，可继续扫描"))

        if count >= 500 or sum(len(p.items) for p in task.plans) >= 500:
            from .task_builder import commit
            commit(self, task, added)
        elif self.queue.enqueue(task):
            added()

    def _can_start_queue(self):
        if getattr(getattr(self,"automation",None),"job",None) or self._target_check_worker is not None:
            return False
        if self._cache_clear_worker is not None or self._target_editor_open or self.messages_page.worker:
            return False
        from ..telegram.tdlib_common import TDJsonClient

        if not has_telegram_credentials(config_service.get_config()):
            self.queue.set_paused(True)
            self._queue_error(tr("队列已暂停，请先配置 Telegram API ID 和 API Hash，再继续队列。"))
            return False
        active_client = TDJsonClient.unclosed_instance()
        if active_client is not None and not self.telegram_session.owns(active_client):
            self.queue.set_paused(True)
            self._queue_error(tr("队列已暂停，请等待 Telegram 数据库关闭后再继续。"))
            return False
        return True

    def _make_upload_worker(self, task):
        auth_bridge = AuthBridge()
        worker = UploadWorker(
            task.kind, auth_bridge, task.preview(),
            target_provider=lambda _kind: task.target,
            config=task.execution_config(config_service.get_config()),
            session_manager=self.telegram_session,
            queue_task_id=task.task_id,
        )
        from .dialogs.qr_login import LoginChoice
        worker.login_dialog = LoginChoice(self, auth_bridge, worker)
        worker.wait_for_scheduler = True
        auth_bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_auth_dialog(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        return worker

    def _profile_popup(self, page):
        combo = page.quick_profile
        current = combo.currentText()
        combo.clear()
        combo.addItems(list(self.nav_sidebar.preferences.upload_profiles[page.kind]))
        combo.setCurrentIndex(combo.findText(current) if current else -1)

    def _quick_profile(self, page, index):
        name = page.quick_profile.itemText(index)
        settings = self.settings_page
        if not self._can_change_configuration() or any(p.is_dirty() for p in settings.panels):
            from ..i18n import label
            self.statusBar().showMessage(label("请先保存设置或等待任务结束", "Save changes or wait for current tasks"))
            page.quick_profile.setCurrentIndex(-1)
            return
        panel = settings.upload_panel
        panel.set_current_kind(page.kind)
        panel._refresh_profiles()
        position = panel.profile.findText(name)
        if position >= 0:
            panel._apply_profile(position)
            if panel.is_dirty():
                settings.save_changes()
                if panel.is_dirty():
                    self._open_upload_parameters(page.kind)
                else:
                    page.clear_scan_result()

    def _metadata(self):
        from .dialogs.metadata_dialog import MetadataDialog
        dialog = MetadataDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _upload_launched(self, task, worker):
        from .task_builder import mark_start
        mark_start(self)
        if getattr(config_service.get_config(), "UPLOAD_MONITOR", False):
            self.floating_monitor.show()
        self._holding_awake = self.task_page.prevent_sleep.isChecked()
        if self._holding_awake:
            import ctypes
            self._holding_awake = bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000001))
        plans = task.execution_plans()
        pending = [item for plan in plans for item in plan.pending_items]
        self.task_page.select_task(task.task_id)
        self.task_page.start_session(task.kind, {
            "task_name": task.source_root.name or str(task.source_root),
            "pending_files": len(pending),
            "pending_bytes": sum(item.snapshot.size for item in pending),
            "album_count": sum(bool(plan.pending_items) for plan in plans),
        })
        for signal, callback in (
            (worker.ui.message_added, self.task_page.add_message),
            (worker.ui.progress_changed, self._on_worker_progress),
            (worker.ui.rate_limit_changed, self.task_page.show_rate_limit),
            (worker.ui.album_changed, self.task_page.show_album),
            (worker.ui.album_attempt_changed, self.task_page.show_album_attempt),
            (worker.ui.album_settled_changed, self.task_page.show_album_settled),
            (worker.ui.preliminary_progress_changed, self.task_page.show_preliminary_progress),
            (worker.ui.target_changed, self._target_from_worker),
        ):
            signal.connect(
                lambda *args, w=worker, handler=callback: handler(*args) if self.worker is w else None,
                Qt.ConnectionType.QueuedConnection,
            )
        for page in self.upload_pages.values():
            page.set_running(True)
        self.home.set_task_running(task.kind, tr('{0} 个待上传文件 · {1} 个 Album').format(len(pending), len(plans)))
        self._update_disconnect_button()

    def _on_worker_progress(self, payload: dict):
        self.observed_transfer = payload.get("transfer_bytes",0)
        if self.floating_monitor.isVisible():
            self.floating_monitor.update_progress(payload)
        self.task_page.show_progress(payload)
        current = int(payload.get("done_files", 0) or 0)
        total = int(payload.get("total_files", 0) or 0)
        speed_val = float(payload.get("speed", 0) or 0)
        speed_str = f"{_fmt_size(speed_val)}/s" if speed_val > 0 else ""
        eta_val = payload.get("eta")
        eta_str = _fmt_eta(eta_val) if eta_val is not None else ""
        self.home.set_task_progress(current, total, speed_str, eta_str)

    def _target_from_worker(self, payload: dict):
        mode = str(payload.get("target_mode") or "forum_topic")
        is_channel = mode == "channel"
        chat_id = payload.get("chat_id", 0)
        topic_id = payload.get("topic_id", 0)
        chat_title = str(payload.get("chat_title") or "")
        topic_name = str(payload.get("topic_name") or "")
        target = {
            "target_mode": mode,
            "chat_id": chat_id,
            "forum_topic_id": 0 if is_channel else topic_id,
            "channel_chat_id": chat_id if is_channel else 0,
        }
        if self.nav_sidebar.preferences.save_target_label(
            target,
            chat_title=chat_title,
            topic_name="" if is_channel else topic_name,
        ):
            saved_target = canonical_target(target)
            for page in self.upload_pages.values():
                getter = getattr(getattr(page, "services", None), "target_getter", None)
                page_target = getter(page.kind) if callable(getter) else _target_for(page.kind)
                if canonical_target(dict(page_target or {})) == saved_target:
                    page.refresh_target_label()
            self.task_page.refresh_target_labels()
        self.statusBar().showMessage(
            tr('目标已确认：{0}').format(chat_title)
            + (tr("（频道）") if is_channel else f" / {topic_name}")
        )

    def _safe_stop_upload(self):
        worker = self.worker
        if worker is not None and worker.isRunning():
            answer = QMessageBox.question(
                self,
                tr("安全停止上传"),
                tr("当前正在发送的 Album 会继续完成并保存断点；完成后不再开始新的 Album。"
                "是否安全停止？"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes and self.worker is worker:
                self.queue.stop_current()
                self.task_page.task_status.setText(tr("当前 Album 完成后安全停止…"))
                self.statusBar().showMessage(tr("已请求安全停止，当前 Album 将继续完成…"))

    def _immediate_stop_upload(self):
        worker = self.worker
        if worker is not None and worker.isRunning():
            answer = QMessageBox.warning(
                self,
                tr("立即中断上传"),
                tr("将立即请求取消当前 TDLib 上传。当前 Album 可能已经部分或全部提交给 Telegram，"
                "结果可能进入“未确认上传”，需要人工核对后才能继续。是否继续？"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes and self.worker is worker:
                worker.request_immediate_stop()
                self.task_page.task_status.setText(tr("正在立即中断…"))
                self.statusBar().showMessage(tr("正在立即中断上传任务；当前 Album 可能进入 UNKNOWN…"))

    def _upload_finished(self, task):
        if getattr(self, "_holding_awake", False):
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            self._holding_awake = False
        success = task.status is TaskStatus.COMPLETED
        history_error = ""
        if self.queue.write_blocked:
            message = tr("任务结果未写入队列，已停止调度。请检查数据目录后重启。")
        else:
            message = {
                TaskStatus.COMPLETED: tr("上传任务完成。"),
                TaskStatus.PENDING: tr("每日上传时段已结束，等待下次自动继续。"),
                TaskStatus.NEEDS_REVIEW: tr("请在“未确认上传”核对发送记录。"),
                TaskStatus.INTERRUPTED: tr("任务已停止。可在任务中心重新验证并恢复。"),
                TaskStatus.FAILED: tr("任务部分完成。") if task.outcome == "PARTIAL" else tr("任务未完成。"),
            }[task.status]
            if success and task.scan_errors:
                message += tr(' 扫描遗漏 {0} 项，请重新扫描目录。').format(len(task.scan_errors))
            if task.error:
                message += f" {task.error}"
            history_error = self._record_task_history(task, message, self.queue.newly_confirmed)

        level = ("ERROR" if self.queue.write_blocked else "INFO" if success or task.outcome in
                 {"WINDOW_CLOSED", "CANCELLED"} else "ERROR" if task.outcome == "FAILED" else "WARNING")
        write_app_log(level, message, source=f"upload/{task.kind}")
        if task.status is not TaskStatus.PENDING:
            self.tray.notify(tr("上传任务完成") if success and not history_error and not self.queue.write_blocked
                             else tr("上传任务需要处理，请打开任务中心查看"))
        self.floating_monitor.hide()
        self.floating_monitor.reset()
        self.automation.finished(task)
        self.task_page.finish_session(success, message, paused=task.outcome == "WINDOW_CLOSED")
        for upload_page in self.upload_pages.values():
            upload_page.set_running(False)
        if not self.queue.write_blocked:
            self._upload_page(task.kind).sync_task_outcomes(task)
        self._sync_home_queue_state()
        self._update_disconnect_button()
        self.statusBar().showMessage(f"{message}\n{history_error}" if history_error else message)
        self.inflight_page.reload_records()
        if self._close_after_upload:
            self._close_after_upload = False
            QTimer.singleShot(0, self.request_exit)
        elif success and not self.queue.write_blocked and not self.queue.closing:
            if self.queue.newly_confirmed:
                if not self.automation.settings.get("catalog_delay"):
                    try:
                        self.automation.catalog_tick(task.account_id)
                    except (RuntimeError, ValueError, OSError) as exc:
                        self.statusBar().showMessage(str(exc))
            if self.task_page.quit_when_done.isChecked() and not history_error:
                if self.messages_page.worker:
                    self.messages_page.worker.finished.connect(self._exit_if_finished, Qt.ConnectionType.QueuedConnection)
                else:
                    QTimer.singleShot(0, self._exit_if_finished)

    def _exit_if_finished(self):
        if (self.task_page.quit_when_done.isChecked() and not self.queue.write_blocked
                and not self.scanners and not self.messages_page.worker and not self.queue.recovery_busy
                and all(t.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED} for t in self.queue.store.tasks)):
            from ..core.archive import database
            from ..i18n import label
            try:
                with database().read() as db:
                    pending = db.execute("SELECT COUNT(*) FROM catalog_jobs").fetchone()[0]
            except RuntimeError as err:
                self.statusBar().showMessage(str(err))
                return
            if pending and QMessageBox.question(self, label("待更新目录","Catalogs pending"),
                    label(f"仍有 {pending} 项目录更新，下次连接账号后继续。现在退出？",
                          f"{pending} catalog updates will resume on the next login. Exit now?"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.task_page.quit_when_done.setChecked(False)
                return
            self.request_exit()

    @Slot(object, bool)
    def _reconcile_inflight(self, record: object, sent: bool):
        """Apply a confirmed manual decision without querying Telegram."""

        if not self._queue_recovery_allowed():
            return
        if not isinstance(record, dict):
            return
        if self.worker is not None or any(scanner.isRunning() for scanner in self.scanners.values()):
            QMessageBox.warning(
                self,
                tr("任务运行中"),
                tr("扫描或上传任务运行时不能处理未确认记录，请等待任务完成或安全停止后再试。"),
            )
            return
        kind = str(record.get("kind", "")).strip().lower()
        album_key = str(record.get("album_key", ""))
        if kind not in MEDIA_KINDS or not album_key:
            QMessageBox.warning(self, tr("记录无效"), tr("这条未确认记录缺少媒体类型或 Album 标识。"))
            return
        source_root = None
        try:
            from ..upload.reconciliation import ReconciliationService, SourceRootRequired

            client = ReconciliationService()
            target = record.get("target") if isinstance(record.get("target"), dict) else {
                key: record.get(key)
                for key in ("target_mode", "chat_id", "forum_topic_id", "channel_chat_id")
                if key in record
            }
            from ..core.upload_journal import _record_target
            if not _record_target(record) and (sent or record.get("item_results")):
                target = validate_send_target(dict(_target_for(kind)))
                summary = self.nav_sidebar.preferences.format_target_summary(target)
                if QMessageBox.warning(
                    self, tr("核对旧记录的实际目标"),
                    tr('确认将已送达的{0}写入下列目标的断点？\n{1} · Chat ID {2} · Topic ID {3}').format(_kind_label(kind), summary, target['chat_id'], target['forum_topic_id']),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes or not self._queue_recovery_allowed():
                    return
            try:
                confirmation = client.reconcile_inflight(album_key, sent=bool(sent), kind=kind, target=target or None)
            except SourceRootRequired:
                source_root = QFileDialog.getExistingDirectory(
                    self, tr("旧记录缺少来源目录：请选择当时扫描的根目录"))
                if not source_root or not self._queue_recovery_allowed():
                    return
                confirmation = client.reconcile_inflight(
                    album_key, sent=bool(sent), kind=kind, target=target or None, source_root=source_root,
                )
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("人工处理未完成"),
                tr('{0}\n\n记录仍会保留，以避免重复上传。').format(exc),
            )
            return
        self.inflight_page.reload_records()
        self.queue.refresh_reviews(record)
        page = self._upload_page(kind)
        sync_outcome = page.sync_reconciled_album(confirmation)
        if isinstance(sync_outcome, tuple):
            synced, sync_message = sync_outcome
        else:
            synced, sync_message = bool(sync_outcome), ""
        if not synced and sync_message:
            self.statusBar().showMessage(sync_message)
            if page.result is not None and not page.result.get("cancelled"):
                page.status_label.setText(sync_message)

    def _cache_operation_allowed(self) -> bool:
        if self.automation.job:
            self.statusBar().showMessage(tr("已有目录扫描在运行，请等待完成或取消"))
            return False
        if self.messages_page.worker:
            self.statusBar().showMessage(tr("请等待消息管理任务结束"))
            return False
        if self._target_check_worker is not None:
            self.statusBar().showMessage(tr("请等待目标验证结束再清理缓存"))
            return False
        if self.queue.recovery_busy:
            self.statusBar().showMessage(tr("请等待当前队列检查结束后再清理缓存"))
            return False
        from ..telegram.tdlib_common import TDJsonClient
        active_client = TDJsonClient.unclosed_instance()
        if active_client is not None and not self.telegram_session.owns(active_client):
            self.statusBar().showMessage(tr("请等待 Telegram 任务和数据库关闭后再清理缓存"))
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("请等待缓存清理结束，或先取消清理"))
            return False
        if self.worker is not None:
            QMessageBox.warning(self, tr("任务运行中"), tr("上传任务运行时不能清理缓存，请先安全停止任务。"))
            return False
        active_scans = [worker for worker in self.scanners.values() if worker.isRunning()]
        if active_scans:
            QMessageBox.warning(self, tr("扫描运行中"), tr("目录扫描运行时不能清理缓存，请等待扫描完成。"))
            return False
        return True

    def _finish_cache_clear(self, keys: tuple[str, ...], *, reset_scan: bool):
        if not self._cache_operation_allowed():
            return
        if reset_scan and not self._can_clear_all():
            return
        from .workers import CacheClearWorker
        worker = CacheClearWorker(keys, current_cache_targets(), self)
        worker.protected_sources = tuple(task.source_root for task in self.queue.store.tasks
                                         if task.status not in {TaskStatus.COMPLETED, TaskStatus.SKIPPED})
        self._cache_clear_worker = worker
        self._cache_reset_scan = reset_scan
        panel = self.settings_page.storage_panel
        panel.set_cleaning(True)
        worker.progress.connect(panel.cache_status.setText)
        worker.finished.connect(self._cache_clear_done)
        worker.start()

    def _cancel_cache_clear(self):
        worker = self._cache_clear_worker
        if worker is not None:
            worker.request_stop()

    def _cache_clear_done(self):
        worker = self._cache_clear_worker
        if worker is None:
            return
        removed, errors = worker.result
        cancelled = worker.cancel_event.is_set()
        reset_scan = self._cache_reset_scan
        self._cache_clear_worker = None
        worker.deleteLater()
        panel = self.settings_page.storage_panel
        panel.set_cleaning(False)
        panel.cache_status.setText(tr("清理部分完成") if errors else tr("缓存清理完成") if removed else tr("没有可清理的缓存"))
        self.settings_page.refresh()
        self.queue.schedule()
        if reset_scan:
            for upload_page in self.upload_pages.values():
                upload_page.clear_scan_result()
            self.home.clear_scan()
            self.history_page.reload_records()
        if cancelled:
            self.statusBar().showMessage(tr("清理已取消；已删除的缓存不会恢复"))
            self.settings_page.storage_panel.cache_status.setText(tr("清理已取消"))
            return
        if errors:
            detail = "\n".join(errors)
            QMessageBox.warning(self, tr("缓存清理未完成"), tr('部分项目无法删除：\n{0}').format(detail))
            self.statusBar().showMessage(tr("缓存清理部分完成"))
            return
        if removed:
            self.statusBar().showMessage(tr("缓存清理完成"))
            QMessageBox.information(self, tr("缓存清理完成"), tr("已清理：") + "、".join(removed))
        else:
            self.statusBar().showMessage(tr("没有发现可清理的缓存"))
            QMessageBox.information(self, tr("缓存清理"), tr("没有发现可清理的缓存。"))

    def _can_clear_all(self):
        if self.queue.store.error or any(
            task.status in ACTIVE | ACTION_REQUIRED | {TaskStatus.PENDING} for task in self.queue.store.tasks
        ):
            self.statusBar().showMessage(tr("请先处理未完成的上传任务，再清理断点和缓存"))
            return False
        return True

    def _clear_all_cache(self):
        if not self._cache_operation_allowed() or not self._can_clear_all():
            return
        answer = QMessageBox.warning(
            self,
            tr("确认清理所有缓存"),
            tr("将清空视频/图片/混合上传断点、标题、媒体缓存、历史记录、暂存副本和运行日志。\n\n"
            "未确认上传记录、队列、配置和 Telegram 登录数据库将保留。是否继续？"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._finish_cache_clear(ALL_CACHE_KEYS, reset_scan=True)

    def _clear_thumb_cache(self):
        if not self._cache_operation_allowed():
            return
        answer = QMessageBox.question(
            self,
            tr("确认清理视频封面"),
            tr("只清空视频封面缓存，保留目录本身，不影响上传状态和历史记录。是否继续？"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._finish_cache_clear(("thumb_cache",), reset_scan=False)

    def _clear_video_processed_cache(self):
        if not self._cache_operation_allowed():
            return
        answer = QMessageBox.question(
            self,
            tr("确认清理已处理视频缓存"),
            tr("只清空临时重新封装的已处理视频缓存，不影响原文件、视频封面缓存、上传状态和历史记录。是否继续？"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._finish_cache_clear(("video_processed",), reset_scan=False)

    def _edit_target(self, kind: str = "video"):
        kind = _require_kind(kind)
        if not self._can_change_configuration():
            return
        previous = canonical_target(_target_for(kind))
        dialog = TargetDialog(
            kind, self, session=self.telegram_session, config=config_service.get_config(),
            preferences=self.nav_sidebar.preferences, can_login=lambda: self.worker is None,
        )
        self._target_editor_open = True
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._target_editor_open = False
            self.queue.schedule()
        if accepted:
            saved_kind = dialog.kind
            page = self._upload_page(saved_kind)
            changed = previous != canonical_target(_target_for(saved_kind))
            if changed:
                page.clear_scan_result()
                self.home.clear_scan()
            page.refresh_target_label()
            self.settings_page.refresh()
            self.task_page.refresh_target_labels()
            message = tr("已更改，请重新扫描目录") if changed else tr("未变，已保留扫描结果")
            self.statusBar().showMessage(tr('{0}上传目标{1}').format(_kind_label(saved_kind), message))
        dialog.deleteLater()

    def _open_upload_parameters(self, kind: str = "video"):
        kind = _require_kind(kind)
        if not self._can_change_configuration():
            return
        self.sidebar.setCurrentRow(self.sidebar_rows["settings"])
        self.settings_page.open_upload_parameters(kind)

    def _can_change_configuration(self):
        if self.messages_page.worker:
            self.statusBar().showMessage(tr("请等待消息管理任务结束"))
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage(tr("请等待缓存清理结束，或先取消清理"))
            return False
        if self.scanners:
            QMessageBox.information(self, tr("正在扫描"), tr("请等待扫描完成或先取消扫描，再修改配置。"))
            return False
        return True

    def _invalidate_previews(self):
        for upload_page in self.upload_pages.values():
            upload_page.clear_scan_result()
        self.home.clear_scan()

    def _add_language_menu(self):
        from PySide6.QtGui import QActionGroup
        from PySide6.QtWidgets import QMenu, QToolButton
        from ..i18n import language

        prefs = self.nav_sidebar.preferences
        button = QToolButton(self)
        button.setText("English" if language() == "en" else "简体中文")
        button.setAccessibleName("Language / 语言")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        group = QActionGroup(menu)
        for key, label in (("auto", tr("跟随系统")), ("en", "English"), ("zh_CN", "简体中文")):
            action = menu.addAction(label)
            action.setData(key)
            action.setCheckable(True)
            group.addAction(action)
            action.setChecked(key == prefs.language)
        group.triggered.connect(self._save_language)
        button.setMenu(menu)
        self.statusBar().addPermanentWidget(button)
        self.language_menu = menu

    def _save_language(self, action):
        prefs = self.nav_sidebar.preferences
        if action.data() == prefs.language:
            return
        try:
            prefs.save_language(action.data())
        except (OSError, ValueError, RuntimeError) as exc:
            for option in self.language_menu.actions():
                option.setChecked(option.data() == prefs.language)
            self.statusBar().showMessage(tr("语言设置保存失败：{0}").format(exc))
            return
        QMessageBox.information(self, "Language / 语言", tr("完全退出并重新打开应用后，语言设置将生效。"))

    def _confirm_binding(self, account):
        self.tray.reveal_if_hidden()
        return QMessageBox.question(
            self, tr("首次绑定上传账号"), tr('任务未绑定账号。确认使用当前 Telegram 用户 ID {0} 上传并绑定此任务？').format(account),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _show_auth_dialog(self, worker, prompt: str, password: bool):
        if self.worker is not worker or worker.ui.safe_stop_requested:
            return
        if getattr(self, "tray", None):
            self.tray.reveal_if_hidden()
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, tr("Telegram 登录"), prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.ui.auth_bridge.answer(value)
        else:
            worker.ui.auth_bridge.answer("")
            if self.worker is worker:
                worker.request_stop()

    def request_exit(self):
        self.tray.reveal_if_hidden()
        self._exiting = True
        try:
            self.close()
        finally:
            self._exiting = False

    def closeEvent(self, event):
        if not self._exiting and not self.queue.closing and self.tray.on_close.isChecked():
            if not self.tray.hide_window() and QApplication.activeModalWidget() is None:
                self.showMinimized()
            event.ignore()
            return
        if self.messages_page.worker:
            self.messages_page.cancel()
            self.queue.closing = True
            self.messages_page.worker.finished.connect(self.request_exit, Qt.ConnectionType.QueuedConnection)
            self.statusBar().showMessage(tr("正在停止消息管理任务，等待当前请求确认后退出"))
            event.ignore()
            return
        if self._target_check_worker is not None:
            self._close_after_target_check = True
            self._target_check_worker.request_stop()
            event.ignore()
            return
        if self._close_after_upload:
            event.ignore()
            return
        if self.queue.recovery_busy:
            self._close_after_recovery = True
            self.queue.closing = True
            self.queue.cancel_recovery()
            self.statusBar().showMessage(tr("正在等待队列检查安全结束后关闭窗口"))
            event.ignore()
            return
        cleanup = self._cache_clear_worker
        if cleanup is not None and cleanup.isRunning():
            cleanup.request_stop()
            if not cleanup.wait(1000):
                self.statusBar().showMessage(tr("正在停止缓存清理，请稍后再关闭窗口"))
                event.ignore()
                return
        worker = self.worker
        if worker is not None and worker.isRunning():
            self.queue.confirming_exit = True
            answer = QMessageBox.question(
                self,
                tr("任务运行中"),
                tr("上传任务仍在运行。是否等待当前 Album 完成后退出？"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            self.queue.resolve_exit(answer == QMessageBox.StandardButton.Yes)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            if self.worker is worker and worker.isRunning():
                self._close_after_upload = True
                self.queue.set_paused(True)
                worker.request_safe_stop()
                self.statusBar().showMessage(tr("正在等待当前 Album 安全停止后退出"))
                event.ignore()
                return
        if self.automation.before_close(event):
            return
        self.queue.closing = True
        self.queue.finish_after_wait()
        from ..telegram.tdlib_common import TDJsonClient
        closing_client = TDJsonClient.unclosed_instance()
        try:
            if closing_client is None or self.telegram_session.owns(closing_client):
                self.telegram_session.disconnect()
            else:
                closing_client.close(timeout=0)
        except TimeoutError:
            self.statusBar().showMessage(tr("正在等待 Telegram 安全关闭数据库"))
            if not self._close_after_session:
                self._close_after_session = True
                QTimer.singleShot(100, self._retry_close_session)
            event.ignore()
            return
        for scanner in list(self.scanners.values()):
            if scanner.isRunning():
                scanner.request_stop()
                if not scanner.wait(5000):
                    QMessageBox.warning(self, tr("仍在扫描"), tr("扫描任务尚未结束，请稍候再关闭窗口。"))
                    self.queue.closing = False
                    event.ignore()
                    return
        cache_worker = self.settings_page.storage_panel._cache_worker
        if cache_worker is not None and cache_worker.isRunning():
            cache_worker.request_stop()
            if not cache_worker.wait(1000):
                self.statusBar().showMessage(tr("正在停止缓存统计，请稍后再关闭窗口"))
                self.queue.closing = False
                event.ignore()
                return
        self.floating_monitor.close()
        self.tray.shutdown()
        event.accept()

    def _retry_close_session(self):
        self._close_after_session = False
        self.request_exit()


def _maintain_startup_cache(config, store):
    from ..core.upload_journal import InflightJournal
    from ..media.artifact_cache import prune_media_artifacts
    from ..media.common import prune_staging_cache

    try:
        if store.error or any(t.status not in {TaskStatus.COMPLETED, TaskStatus.SKIPPED} for t in store.tasks):
            return
        if InflightJournal().list_unresolved():
            return
        from ..config.paths import check_media_source
        for kind in MEDIA_KINDS:
            check_media_source(getattr(config, KIND_PATH_KEYS[kind]), config.STAGING_DIR, resolve=True)
        prune_media_artifacts(config, startup=True)
        prune_staging_cache(config, startup=True)
    except (OSError, RuntimeError, ValueError) as exc:
        write_app_log("WARNING", tr('跳过启动清理：{0}').format(exc), source="startup")


def main() -> int:
    global cfg, _CONFIG_CREATED
    if not getattr(sys, "frozen", False):
        print(
            tr("此应用仅支持从发布包运行，请从 GitHub Releases 下载对应平台的程序包。"),
            file=sys.stderr,
        )
        return 2
    if "--self-test" in sys.argv[1:]:
        return run_self_test()
    _prepare_windows_app_identity()
    _prepare_qt_plugins()
    _configure_high_dpi()
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        ensure_data_dirs()
    except OSError as exc:
        error = tr('无法初始化数据目录：{0}\n{1}: {2}').format(DATA_DIR, type(exc).__name__, exc)
        print(error, file=sys.stderr)
        write_app_log("ERROR", error, source="startup")
        QMessageBox.critical(app.activeWindow(), tr("启动失败"), error)
        return 1
    error = config_service.initialize_config()
    if error:
        print(error, file=sys.stderr)
        write_app_log("ERROR", error, source="startup")
        QMessageBox.critical(app.activeWindow(), tr("配置初始化失败"), error)
        return 1
    cfg = config_service.get_config()
    _CONFIG_CREATED = config_service._CONFIG_CREATED
    instance_lock = InstanceLock(DATA_DIR / "app.lock")
    if not instance_lock.acquire():
        QMessageBox.warning(app.activeWindow(), tr("程序已在运行"), tr("TDLib Media Uploader 已在运行。"))
        app.quit()
        return 1
    try:
        write_app_log("INFO", tr('启动 TDLib Media Uploader V{0}').format(APP_VERSION), source="startup")
        app.setApplicationName("TDLib Media Uploader")
        if sys.platform.startswith("linux"):
            app.setDesktopFileName("tdlib-media-uploader")
        app.setApplicationVersion(APP_VERSION)
        app.setWindowIcon(_application_icon())
        app.setStyle("Fusion")
        preferences = UiPreferences()
        initialize_theme(app, preferences)
        window = MainWindow(preferences=preferences)
        _maintain_startup_cache(cfg, window.queue.store)
        if preferences.error:
            window._theme_warning(preferences.error)
        window.setWindowIcon(app.windowIcon())
        window.show()
        return app.exec()
    finally:
        instance_lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
