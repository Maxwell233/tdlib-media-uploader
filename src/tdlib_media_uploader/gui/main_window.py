# -*- coding: utf-8 -*-
"""PySide6 desktop interface for TDLib Media Uploader.

The GUI is the only user-facing interface.  Upload cores remain the source of
truth for scanning, Album creation, TDLib requests and resumable state.
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from pathlib import Path
import sys
from typing import Any, Mapping


if __name__ == "__main__" and not getattr(sys, "frozen", False):
    print(
        "此应用仅支持从发布包运行，请从 GitHub Releases 下载对应平台的程序包。",
        file=sys.stderr,
    )
    raise SystemExit(2)

from ..core.filesystem import stable_path
from ..core.identity import canonical_target, validate_send_target
from ..core.logging import write_app_log
from ..core.upload_state import UploadState
from PySide6.QtCore import QEvent, QObject, QPoint, QSize, QThread, QTimer, Signal, Slot, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)
from ..config.paths import (
    RESOURCE_DIR, DATA_DIR,
    format_window_title, read_version, ensure_data_dirs,
)
from .instance_lock import InstanceLock
from .application import run_self_test
from .dialogs.qr_login_dialog import QrLoginDialog
from .events import AuthBridge, GuiConsoleUI
from .login_status import LoginStatus, LoginStatusMonitor
from .pages import (
    HomePage,
    ImagePage,
    MixedPage,
    TaskPage,
    UploadHubPage,
    VideoPage,
)
from .workers import ScanWorker, UploadWorker
from .toc_worker import TocWorker
from .title_worker import TitleWorker
from .queue_controller import QueueController
from .floating_monitor import FloatingMonitor
from .tray import TrayController
from ..config.snapshot import snapshot_config
from ..telegram.session import TDLibSessionManager
from ..telegram.toc import (
    TocCancelled,
    extract_history_groups,
    extract_local_groups,
    fetch_existing_toc_messages,
    local_targets,
    send_toc_document,
    update_toc_document,
)
from ..telegram.title_history import TitleHistoryStore, revert_groups
from ..telegram.titles import (
    SKIP_REASON_LABELS,
    TitleCancelled,
    apply_title_edits,
    extract_title_history,
    summarize_edit_result,
)
from ..telegram.media_download import DownloadCancelled, DownloadOptions
from ..telegram.message_forward import ForwardCancelled, ForwardOptions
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
from .source_names import resolve_source_names
from ..config import loader as _config_loader
from .history_service import load_history as _load_history, save_history as _save_history
from .cache_service import ALL_CACHE_KEYS, current_cache_targets
from .scanner import scan_result as _scan_result


_write_config_values = write_config_values


_SOURCE_CHAT_HINT = (
    "\n\n当前登录账号无法读取该聊天：可能已退出该频道/群组、聊天已删除，"
    "或该「最近目标」来自其他账号。请点「选择来源…」里的「查找目标」按当前账号重新选择来源。"
)


def _source_error_message(message: Any) -> str:
    text = str(message or "")
    if "chat not found" in text.lower() or "无法访问聊天" in text or "无法访问群" in text:
        return text + _SOURCE_CHAT_HINT
    return text


def _prepare_history_source(client, target: dict):
    """Materialize and verify a history source with the current TDLib account."""
    from ..telegram.targets import TargetDirectory  # noqa: PLC0415

    return TargetDirectory(client.request_target_info).verify_source(target)


def _rate_limit_options(config: Any = None) -> dict[str, float]:
    """Read active pacing / flood-wait limits from the ``[tdlib]`` config.

    ``config_service.get_config()`` returns the ``config.loader`` module, while
    tests may pass a plain mapping; support both shapes.
    """
    source = config if config is not None else _config_loader
    tdlib = source.get("tdlib") or {} if isinstance(source, Mapping) else None

    def _num(key: str, attr: str, default: float, low: float, high: float) -> float:
        try:
            value = tdlib.get(key, default) if tdlib is not None else getattr(source, attr, default)
            return max(low, min(high, float(value)))
        except (TypeError, ValueError):
            return default

    return {
        "edit_interval": _num(
            "title_edit_interval_seconds", "TITLE_EDIT_INTERVAL_SECONDS",
            _config_loader.TITLE_EDIT_INTERVAL_SECONDS, 0.0, 10.0,
        ),
        "scan_interval": _num(
            "history_scan_interval_seconds", "HISTORY_SCAN_INTERVAL_SECONDS",
            _config_loader.HISTORY_SCAN_INTERVAL_SECONDS, 0.0, 10.0,
        ),
        "max_rate_wait": _num(
            "rate_limit_max_wait_seconds", "RATE_LIMIT_MAX_WAIT_SECONDS",
            _config_loader.RATE_LIMIT_MAX_WAIT_SECONDS, 0.0, 3600.0,
        ),
    }


_prepare_qt_plugins()

from .dialogs.existing_toc_dialog import ExistingTocDialog
from .dialogs.target_picker import TargetPicker
from .dialogs.title_apply_dialog import TitleApplyDialog
from .dialogs.title_apply_result import TitleApplyResultDialog
from .dialogs.title_history_dialog import TitleHistoryDialog
from .dialogs.metadata_dialog import MetadataDialog
from .download_worker import DownloadWorker
from .forward_worker import ForwardWorker
from .pages import (
    HistoryPage,
    InflightPage,
    MediaDownloadPage,
    MessageForwardPage,
    MessageManagerPage,
    SettingsPage,
    TitlePage,
    TocPage,
)
from .components import AppStatusBar, NavigationSidebar, StatusDot
from .components.sidebar import _hamburger_icon
from .theme import THEME, get_current_theme_mode, initialize_theme, install_wheel_guard
from .preferences import UiPreferences


def _apply_native_window_chrome(widget) -> None:
    """Enable dark title bar and rounded corners on Windows without custom frame hacks.

    Keeps native Aero Snap, resize borders and window shadows intact; every step
    is best-effort so older Windows 10 builds or non-Windows platforms simply skip it.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if get_current_theme_mode() == "dark" else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on Win10 20H1+/11, 19 on older Win10)
            if dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), wintypes.DWORD(attr), ctypes.byref(dark), ctypes.sizeof(dark)
            ) == 0:
                break
        corner = ctypes.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), wintypes.DWORD(33), ctypes.byref(corner), ctypes.sizeof(corner)
        )
    except Exception:
        pass


def _brief_caption(text, limit: int = 48) -> str:
    """One-line caption preview for confirmation and result dialogs."""
    for raw in str(text or "").splitlines():
        line = " ".join(raw.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return "（无标题）"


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
            install_wheel_guard(application)
            self.setWindowIcon(application.windowIcon())
        self.setWindowTitle(self._window_title())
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
        self._close_after_toc = False
        self._toc_worker = None
        self._toc_operation = ""
        self._toc_resume_queue = False
        self._close_after_title = False
        self._title_worker = None
        self._title_operation = ""
        self._title_revert_ids: list[str] | None = None
        self._title_resume_queue = False
        self._download_worker = None
        self._download_operation = ""
        self._download_resume_queue = False
        self._close_after_download = False
        self._forward_worker = None
        self._forward_operation = ""
        self._forward_resume_queue = False
        self._close_after_forward = False
        self.scanners: dict[str, ScanWorker] = {}
        self._build_ui(preferences)
        # Keep the floating monitor parentless so hiding the main window to tray
        # never hides the always-on-top monitor with it.
        self.floating_monitor = FloatingMonitor(None)
        self.floating_monitor.show_main_requested.connect(self._restore_main_window)
        self.floating_monitor.quit_requested.connect(self._quit_from_monitor)
        self._tray_quit = False
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = TrayController(self, self)
            self.tray.quit_action.triggered.connect(self._mark_tray_quit)
        shell_prefs = getattr(self.nav_sidebar, "preferences", None)
        shell = (
            shell_prefs.get_shell_options()
            if shell_prefs is not None and hasattr(shell_prefs, "get_shell_options")
            else {}
        )
        self.settings_page.general_panel.load_shell_options(shell)
        self._on_shell_options_changed(self.settings_page.general_panel.shell_payload(), save=False)
        self.telegram_connection_changed.connect(self._telegram_connection, Qt.ConnectionType.QueuedConnection)
        self.telegram_session = TDLibSessionManager(self.telegram_connection_changed.emit)
        self._login_status = LoginStatus()
        self._sync_header_account()
        self._login_auth_bridge = AuthBridge()
        self._login_ui = GuiConsoleUI(self._login_auth_bridge)
        self._login_auth_bridge.requested.connect(self._show_login_prompt, Qt.ConnectionType.QueuedConnection)
        self._qr_dialog: QrLoginDialog | None = None
        self._qr_dialog_ui = None
        self._bind_qr_signals(self._login_auth_bridge, self._login_ui)
        self.nav_sidebar.login_action_requested.connect(self._on_login_action)
        # Keep the QThread parentless: Qt test teardown deletes top-level widgets
        # directly, which would destroy a running child QThread.
        self.login_monitor = LoginStatusMonitor(
            self.telegram_session, self._login_ui, config_service.get_config
        )
        self.login_monitor.status_changed.connect(self._on_login_status, Qt.ConnectionType.QueuedConnection)
        if has_telegram_credentials(config_service.get_config()):
            self.login_monitor.start()
            QTimer.singleShot(1200, self.login_monitor.request_poll)
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self._stop_login_monitor)
        store = queue_store if queue_store is not None else UploadQueue(DATA_DIR / "upload_queue.json")
        self.queue = QueueController(store, self._make_upload_worker, self._can_start_queue, self)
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
        prefs = getattr(self.nav_sidebar, "preferences", None)
        if prefs is not None and getattr(prefs, "shared_source_dir", False):
            shared = str(getattr(prefs, "shared_source_path", "") or "").strip()
            if shared and Path(shared).is_dir():
                self._apply_shared_source(shared, notify=False)
        self._refresh_pages()
        self._refresh_queue()
        if store.error:
            write_app_log("ERROR", store.error, source="upload/queue")
            self.statusBar().showMessage(store.error)
        elif store.paused and any(task.status in ACTION_REQUIRED | {TaskStatus.PENDING} for task in store.tasks):
            self.statusBar().showMessage("发现未完成的上传队列。请在任务中心查看并继续队列。")

    @property
    def worker(self):
        return self.queue.worker

    @staticmethod
    def _window_title() -> str:
        return format_window_title(APP_VERSION)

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
        self.workspace_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.workspace_scroll.setWidget(central)
        self.setCentralWidget(self.workspace_scroll)

        self.nav_sidebar = NavigationSidebar(version=APP_VERSION, preferences=preferences)
        self._sidebar_manual_collapsed: bool | None = None
        self.nav_sidebar.theme_save_failed.connect(self._theme_warning)
        self.sidebar = self.nav_sidebar.list
        prefs = self.nav_sidebar.preferences
        root.addWidget(self.nav_sidebar)

        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(0)
        self.stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.home = HomePage()
        self.video_page = VideoPage(preferences=prefs)
        self.image_page = ImagePage(preferences=prefs)
        self.mixed_page = MixedPage(preferences=prefs)
        self.upload_hub = UploadHubPage(self.video_page, self.image_page, self.mixed_page)
        self.task_page = TaskPage()
        self.inflight_page = InflightPage(load_on_init=False, preferences=prefs)
        self.history_page = HistoryPage()
        self.toc_page = TocPage(preferences=prefs)
        self.title_page = TitlePage(preferences=prefs)
        self.download_page = MediaDownloadPage(
            preferences=prefs, config=config_service.get_config(),
        )
        self.forward_page = MessageForwardPage(
            preferences=prefs, config=config_service.get_config(),
        )
        self.message_manager = MessageManagerPage(
            title_page=self.title_page, toc_page=self.toc_page,
            download_page=self.download_page, forward_page=self.forward_page,
            preferences=prefs, resolve_names=self._resolve_source_label,
        )
        self.message_manager.pick_source_requested.connect(self._pick_shared_source)
        self.message_manager.download_pause_requested.connect(self._download_pause)
        self.download_page.extract_requested.connect(self._download_scan)
        self.download_page.download_requested.connect(self._download_start_job)
        self.download_page.stop_requested.connect(self._download_stop)
        self.forward_page.extract_requested.connect(self._forward_scan)
        self.forward_page.forward_requested.connect(self._forward_start_job)
        self.forward_page.merge_requested.connect(self._merge_start_job)
        self.forward_page.stop_requested.connect(self._forward_stop)
        self.forward_page.pause_requested.connect(self._forward_pause)
        self.forward_page.progress_reset_requested.connect(self._forward_reset_progress)
        self.message_manager.forward_checkpoint_reset_requested.connect(
            self._forward_reset_checkpoint
        )
        self._forward_sync_checkpoint_button()
        self.settings_page = SettingsPage(
            can_save=self._can_change_configuration, preferences=prefs,
        )
        self.settings_page.upload_panel.profiles_changed.connect(
            lambda _kind: self._refresh_upload_profiles()
        )
        self.settings_page.download_options_panel.options_changed.connect(
            self.download_page.refresh_options
        )
        self.settings_page.download_options_panel.open_directory_requested.connect(
            self.download_page.open_current_directory
        )
        self.download_page.directory_changed.connect(
            lambda path: self.settings_page.download_options_panel.set_directory(path, save=False)
        )
        self.settings_page.forward_options_panel.pick_target_requested.connect(
            self._pick_forward_target
        )
        self.forward_page.pick_target_requested.connect(self._pick_forward_target)
        self.forward_page.target_changed.connect(
            lambda target, label: self.settings_page.forward_options_panel.set_target(
                target, label, save=False
            )
        )
        self.settings_page.forward_options_panel.options_changed.connect(
            self.forward_page.refresh_options
        )
        self.forward_page.send_mode_changed.connect(
            lambda _mode: self.settings_page.forward_options_panel.load()
        )
        self.forward_page.merge_size_changed.connect(
            lambda size: self.settings_page.forward_options_panel.set_merge_size(size, save=False)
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
            "toc": 3,
            "title": 3,
            "inflight": 4,
            "history": 5,
            "settings": 6,
        }
        for page in (
            self.home, self.upload_hub, self.task_page, self.message_manager,
            self.inflight_page, self.history_page, self.settings_page,
        ):
            self.stack.addWidget(page)
        work_column = QWidget()
        work_column.setMinimumWidth(0)
        work_column.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        work_layout = QVBoxLayout(work_column)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(0)

        self.app_header_bar = QFrame()
        self.app_header_bar.setObjectName("appHeaderBar")
        self.app_header_bar.setFixedHeight(32)
        header_layout = QHBoxLayout(self.app_header_bar)
        header_layout.setContentsMargins(14, 0, 12, 0)
        header_layout.setSpacing(8)

        self.header_page_label = QLabel("概览")
        self.header_page_label.setObjectName("headerPageTitle")
        header_layout.addWidget(self.header_page_label)
        header_layout.addStretch(1)

        self.header_account_chip = QFrame()
        self.header_account_chip.setObjectName("headerAccountChip")
        chip_layout = QHBoxLayout(self.header_account_chip)
        chip_layout.setContentsMargins(9, 1, 9, 1)
        chip_layout.setSpacing(6)
        self.header_status_dot = StatusDot("neutral", 7)
        chip_layout.addWidget(self.header_status_dot)
        self.header_name_label = QLabel("Telegram 未登录")
        self.header_name_label.setObjectName("headerAccountName")
        chip_layout.addWidget(self.header_name_label)
        self.header_username_label = QLabel("")
        self.header_username_label.setObjectName("headerAccountUsername")
        self.header_username_label.setVisible(False)
        chip_layout.addWidget(self.header_username_label)
        self.header_login_btn = QPushButton("登录")
        self.header_login_btn.setObjectName("headerLoginButton")
        self.header_login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_login_btn.setVisible(False)
        self.header_login_btn.clicked.connect(
            lambda: self._on_login_action(
                "relogin"
                if self._login_status is not None and self._login_status.needs_relogin
                else "login"
            )
        )
        chip_layout.addWidget(self.header_login_btn)
        header_layout.addWidget(self.header_account_chip)

        work_layout.addWidget(self.app_header_bar)
        work_layout.addWidget(self.stack, 1)
        root.addWidget(work_column, 1)

        self.sidebar.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.sidebar.currentRowChanged.connect(self._sync_header_page_title)
        self.sidebar.currentRowChanged.connect(self._on_sidebar_row_changed_flyout)
        self._build_mm_flyout()
        self.sidebar.setCurrentRow(0)
        self._sync_header_page_title(0)
        self.setStatusBar(AppStatusBar(self))
        self._sync_sidebar_density()
        self.task_page.open_upload.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["upload"]))
        self.home.start_upload.connect(self._open_upload)
        self.home.open_upload.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["upload"]))
        self.home.open_settings.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["settings"]))
        self.home.open_task_center.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["task"]))
        self.home.open_history.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["history"]))
        self.home.open_inflight.connect(lambda: self.sidebar.setCurrentRow(self.sidebar_rows["inflight"]))
        self.home.open_messages.connect(
            lambda: self.sidebar.setCurrentRow(self.sidebar_rows["messages"])
        )
        self.home.open_toc.connect(self._open_messages_tab("toc"))
        self.home.open_title.connect(self._open_messages_tab("title"))
        self.message_manager.open_settings_requested.connect(self._open_directory_title_settings)
        self.message_manager.history_requested.connect(self._message_manager_history)
        self.message_manager.revert_requested.connect(self._title_revert)
        self.home.open_metadata.connect(self._open_metadata_dialog)
        self.toc_page.extract_requested.connect(self._toc_extract)
        self.toc_page.send_requested.connect(self._toc_send)
        self.toc_page.fetch_existing_requested.connect(self._toc_fetch_existing)
        self.toc_page.stop_requested.connect(self._toc_stop)
        self.toc_page.pick_source_requested.connect(lambda mode: self._toc_pick_target(mode, "source"))
        self.toc_page.pick_dest_requested.connect(lambda mode: self._toc_pick_target(mode, "dest"))
        self.title_page.extract_requested.connect(self._title_extract)
        self.title_page.apply_requested.connect(self._title_apply)
        self.title_page.stop_requested.connect(self._title_stop)
        self.title_page.pick_source_requested.connect(self._title_pick_source)
        self.title_page.history_requested.connect(self._title_history)
        self.task_page.set_target_label_provider(prefs.get_target_label)
        for page in self.upload_pages.values():
            page.set_target_label_provider(prefs.get_target_label)
            page.scan_requested.connect(self._scan)
            page.files_selected.connect(self._scan_selected_files)
            page.scan_cancel_requested.connect(self._stop_scan)
            page.reset_state_requested.connect(self._reset_upload_state)
            page.start_requested.connect(self._start_upload)
            page.path_selected.connect(self._save_source_path)
            page.edit_target_requested.connect(self._edit_target)
            page.edit_parameters_requested.connect(self._open_upload_parameters)
            page.options_saved.connect(self._on_upload_options_saved)
            page.profile_applied.connect(
                lambda name: self.statusBar().showMessage(f"已应用参数方案「{name}」")
            )
        self.task_page.safe_stop_requested.connect(self._safe_stop_upload)
        self.task_page.immediate_stop_requested.connect(self._immediate_stop_upload)
        self.inflight_page.records_changed.connect(self._update_inflight_badge)
        self.inflight_page.resend_policy_changed.connect(self._on_resend_policy_changed)
        self.history_page.snapshot_changed.connect(self.home.set_recent)
        self.inflight_page.reconciliation_requested.connect(self._reconcile_inflight)
        self.inflight_page.auto_reconcile_requested.connect(self._auto_reconcile_inflight)
        self.settings_page.clear_all_requested.connect(self._clear_all_cache)
        self.settings_page.clear_thumb_requested.connect(self._clear_thumb_cache)
        self.settings_page.clear_video_processed_requested.connect(
            self._clear_video_processed_cache
        )
        self.settings_page.config_saved.connect(self._on_settings_saved)
        self.settings_page.upload_panel.shared_source_changed.connect(self._on_shared_source_changed)
        self.settings_page.general_panel.shell_options_changed.connect(self._on_shell_options_changed)

        self.statusBar().showMessage("就绪")

    def _update_inflight_badge(self, count: int | None):
        self.nav_sidebar.set_badge("inflight", count, tone="danger")

    def _sync_sidebar_density(self, width=None):
        """Sidebar stays on the 72px icon+label rail at every window width."""
        del width
        self.nav_sidebar.set_collapsed(True)

    def _toggle_sidebar_collapsed(self):
        # Expanded sidebar mode was retired per user request; keep rail narrow.
        self.nav_sidebar.set_collapsed(True)

    def _build_mm_flyout(self):
        """Sidebar-anchored flyout holding the five message-management categories."""
        from PySide6.QtWidgets import QVBoxLayout as _QVBoxLayout

        self._mm_flyout = QFrame(self)
        self._mm_flyout.setObjectName("mmCategoryFlyout")
        self._mm_flyout.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        fly_layout = _QVBoxLayout(self._mm_flyout)
        fly_layout.setContentsMargins(8, 8, 8, 8)
        fly_layout.setSpacing(4)
        fly_title = QLabel("消息管理 · 分类")
        fly_title.setObjectName("mmFlyoutTitle")
        fly_layout.addWidget(fly_title)
        for key, _label, _icon in self.message_manager.TABS:
            button = self.message_manager.tab_buttons[key]
            button.setFixedWidth(176)
            button.setFixedHeight(32)
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            fly_layout.addWidget(button)
            button.clicked.connect(self._close_mm_flyout)
            button.clicked.connect(lambda *_args: self._sync_header_page_title())
        self._mm_flyout.setFixedWidth(196)
        self._mm_flyout.hide()
        self._mm_flyout_filter_installed = False

        mm_row = self.sidebar_rows["messages"]
        mm_item = self.sidebar.item_at(mm_row)
        if mm_item is not None:
            mm_item.setToolTip("消息管理：点击展开分类（视频标题管理 / 目录生成 / 媒体下载 / 消息转发 / 操作记录）")
            mm_item.clicked.connect(self._toggle_mm_flyout)
        self.header_page_label.setToolTip("点击左侧「消息管理」图标可展开分类菜单")

    def _position_mm_flyout(self):
        mm_row = self.sidebar_rows["messages"]
        mm_item = self.sidebar.item_at(mm_row)
        if mm_item is None or not hasattr(self, "_mm_flyout"):
            return
        anchor = self.mapFromGlobal(mm_item.mapToGlobal(QPoint(mm_item.width(), 0)))
        x = self.nav_sidebar.width() + 4
        y = max(8, anchor.y())
        fly_h = self._mm_flyout.sizeHint().height()
        max_y = max(8, self.height() - fly_h - 56)
        self._mm_flyout.resize(196, fly_h)
        self._mm_flyout.move(x, min(y, max_y))

    def _toggle_mm_flyout(self, *_args):
        if self._mm_flyout.isVisible():
            self._close_mm_flyout()
        else:
            self._open_mm_flyout()

    def _open_mm_flyout(self):
        self._position_mm_flyout()
        self._mm_flyout.show()
        self._mm_flyout.raise_()
        app = QApplication.instance()
        if app is not None and not self._mm_flyout_filter_installed:
            app.installEventFilter(self)
            self._mm_flyout_filter_installed = True

    def _close_mm_flyout(self):
        if not hasattr(self, "_mm_flyout"):
            return
        self._mm_flyout.hide()
        app = QApplication.instance()
        if app is not None and self._mm_flyout_filter_installed:
            app.removeEventFilter(self)
            self._mm_flyout_filter_installed = False

    def _on_sidebar_row_changed_flyout(self, row: int):
        if row != self.sidebar_rows["messages"]:
            self._close_mm_flyout()

    def eventFilter(self, watched, event):
        if (
            hasattr(self, "_mm_flyout")
            and self._mm_flyout.isVisible()
            and event.type() == QEvent.Type.MouseButtonPress
        ):
            try:
                gpos = event.globalPosition().toPoint()
            except AttributeError:
                gpos = event.globalPos()
            local = self.mapFromGlobal(gpos)
            in_flyout = self._mm_flyout.geometry().contains(local)
            mm_item = self.sidebar.item_at(self.sidebar_rows["messages"])
            in_nav = False
            if mm_item is not None:
                nav_tl = mm_item.mapTo(self, QPoint(0, 0))
                in_nav = mm_item.rect().translated(nav_tl).contains(local)
            if not in_flyout and not in_nav:
                self._close_mm_flyout()
        return super().eventFilter(watched, event)

    def _sync_header_page_title(self, row: int | None = None):
        current = self.sidebar.currentRow() if row is None else int(row)
        item = self.sidebar.item_at(current) if current >= 0 else None
        text = item.label_text if item is not None else "概览"
        if current == self.sidebar_rows.get("messages") and hasattr(self, "message_manager"):
            button = self.message_manager.tab_buttons.get(self.message_manager.current_tab())
            if button is not None:
                text = f"{text} · {button.text()}"
        self.header_page_label.setText(text)

    def _sync_header_account(self):
        """Always-visible nickname + @username chip in the top header."""
        status = getattr(self, "_login_status", None)
        name = "Telegram 未登录"
        username = ""
        tone = "neutral"
        tooltip = ""
        needs_login = False
        if status is not None:
            name = str(status.display_name or "").strip() or ("已连接" if status.connected else "Telegram 未登录")
            username = str(getattr(status, "username", "") or "").strip().lstrip("@")
            tone = status.tone
            tooltip = status.tooltip or ""
            needs_login = bool(status.needs_login or status.needs_relogin)
        self.header_name_label.setText(name)
        self.header_username_label.setText(f"@{username}" if username else "")
        self.header_username_label.setVisible(bool(username))
        self.header_status_dot.set_tone(tone)
        self.header_login_btn.setText("重新登录" if (status is not None and status.needs_relogin) else "登录")
        self.header_login_btn.setVisible(needs_login)
        chip_tip = tooltip or f"{name} {f'@{username}' if username else ''}".strip()
        self.header_account_chip.setToolTip(chip_tip)
        self.header_account_chip.setAccessibleName(chip_tip)

    def showEvent(self, event):
        super().showEvent(event)
        _apply_native_window_chrome(self)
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
        if hasattr(self, "_mm_flyout") and self._mm_flyout.isVisible():
            self._position_mm_flyout()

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
            self.message_manager,
            self.inflight_page,
            self.history_page,
            self.toc_page,
            self.title_page,
            self.settings_page,
        ):
            target.refresh_theme()
        self.floating_monitor.refresh_theme()
        _apply_native_window_chrome(self)

    def _refresh_pages(self):
        self.video_page.refresh_config()
        self.image_page.refresh_config()
        self.mixed_page.refresh_config()
        self.settings_page.refresh()
        self.inflight_page.reload_records()
        self.history_page.reload_records()
        self._refresh_toc_sources()
        self._refresh_title_sources()
        if _CONFIG_CREATED:
            self.statusBar().showMessage("已创建 config.toml，请先在设置中填写 Telegram 信息")

    def _on_shell_options_changed(self, values, *, save: bool = True):
        values = dict(values or {})
        prefs = getattr(self.nav_sidebar, "preferences", None)
        if save and prefs is not None and hasattr(prefs, "save_shell_options"):
            prefs.save_shell_options(values)
        if self.tray is not None:
            self.tray.setVisible(bool(values.get("tray_enabled", True)))
        monitor_enabled = bool(values.get("monitor_enabled", True))
        queue = getattr(self, "queue", None)
        if monitor_enabled and queue is not None and queue.worker is not None:
            self.floating_monitor.show()
        else:
            self.floating_monitor.hide()
            if not monitor_enabled:
                self.floating_monitor.reset()

    def _toggle_queue_pause(self):
        self.queue.set_paused(not self.queue.store.paused)

    def _restore_main_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_from_monitor(self):
        self._mark_tray_quit()
        self.close()

    def _mark_tray_quit(self):
        self._tray_quit = True

    def _on_settings_saved(self):
        affected = set()
        pref_updated = False
        for section, key in getattr(self.settings_page, "saved_fields", ()):
            if section == "ui_preferences":
                pref_updated = True
            elif section in MEDIA_KINDS:
                affected.add(section)
                if key in {"extensions", "thumbnail_timestamp_seconds"}:
                    affected.add("mixed")
            elif section.startswith("telegram."):
                affected.add(section.split(".")[-1])
            elif section == "paths" and key in KIND_PATH_CONFIG_KEYS.values():
                affected.update(k for k in MEDIA_KINDS if KIND_PATH_CONFIG_KEYS[k] == key)
            elif section not in {"cache", "upload_retry"}:
                affected.update(MEDIA_KINDS)
        if pref_updated:
            self.message_manager.apply_preferences()
        self.title_page.load_caption_styles()
        self.title_page._refresh_options_summary()
        for kind in affected:
            self._upload_page(kind).clear_scan_result()
        if affected:
            self.home.clear_scan()
        self._refresh_pages()
        self.statusBar().showMessage("设置已保存并生效")
        monitor = getattr(self, "login_monitor", None)
        if monitor is not None:
            if has_telegram_credentials(config_service.get_config()) and not monitor.isRunning():
                monitor.start()
            monitor.request_poll()

    def _open_upload(self, kind: str):
        self.sidebar.setCurrentRow(self._sidebar_row(kind))
        self.upload_hub.set_current_kind(kind)
        raw_dir = str(_cfg(KIND_PATH_KEYS[kind], "") or "").strip()
        if raw_dir:
            self._scan(kind)
        else:
            self._upload_page(kind).status_label.setText(
                "请先选择有效的媒体来源目录，然后点击“扫描目录”"
            )

    def _scan(self, kind: str, *, selected_files=None, source_root=None):
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束，或先取消清理")
            return False
        kind = _require_kind(kind)
        if getattr(self._upload_page(kind), "source_request", None):
            self.statusBar().showMessage("正在检查来源目录，请稍后扫描")
            return False
        if self.scanners:
            self.statusBar().showMessage("已有目录扫描在运行，请等待完成或取消")
            return False
        config = config_service.get_config()
        if config is None:
            self.statusBar().showMessage("配置不可用，请检查设置")
            return False
        target = _target_for(kind)
        root = Path(source_root) if source_root else _source_root_for(kind)
        frozen = snapshot_config(config, kind, target, immutable=True)
        runner = partial(
            _scan_result, config=frozen, target=target, source_root=root,
            selected_files=selected_files,
        )
        worker = ScanWorker(kind, scan_runner=runner)
        self.scanners[kind] = worker
        self._upload_page(kind).set_scanning(True)
        worker.progress_changed.connect(
            lambda k, event, w=worker: self._scan_progress(k, event)
            if self.scanners.get(k) is w else None, Qt.ConnectionType.QueuedConnection,
        )
        worker.finished.connect(
            lambda w=worker: self._scan_finished(w), Qt.ConnectionType.QueuedConnection
        )
        worker.start()
        return True

    @Slot(str, list)
    def _scan_selected_files(self, kind: str, paths):
        kind = _require_kind(kind)
        selected = tuple(paths or ())
        if not selected:
            return
        root = self._upload_page(kind).source_edit.text().strip()
        if not root:
            self.statusBar().showMessage("请先确认选中文件所在的目录")
            return
        self._scan(kind, selected_files=selected, source_root=root)

    def _scan_finished(self, worker):
        kind = worker.kind
        if self.scanners.get(kind) is not worker:
            return
        if worker.result is not None:
            self._scan_done(kind, {**worker.result, "scan_id": worker.scan_id})
        else:
            self._scan_failed(kind, worker.error or "扫描线程没有返回结果")
        worker.deleteLater()


    def _checkpoint_reset_allowed(self, kind, source_root, target) -> bool:
        if self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前队列检查结束后再重置断点")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束后再重置断点")
            return False
        if self.worker is not None or self.scanners:
            QMessageBox.warning(self, "任务运行中", "请等待扫描完成或安全停止上传后再重置断点。")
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
            self.statusBar().showMessage("当前目录和目标仍有队列任务，请先处理任务再重置断点")
            return False
        return True

    @Slot(str)
    def _reset_upload_state(self, kind: str):
        kind = _require_kind(kind)
        if not _cfg(KIND_PATH_KEYS[kind], ""):
            self.statusBar().showMessage("请先配置媒体来源目录和 Telegram 目标")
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
            QMessageBox.warning(self, "无法读取断点", str(exc))
            return
        if not count:
            self.statusBar().showMessage("当前目录和目标没有可重置的断点")
            return
        label = _kind_label(kind)
        summary = self.nav_sidebar.preferences.format_target_summary(target)
        target_ids = f"Chat ID {target['chat_id']}"
        if target["forum_topic_id"]:
            target_ids += f" · Topic ID {target['forum_topic_id']}"
        answer = QMessageBox.warning(
            self,
            f"确认重置{label}断点",
            f"来源：{source_root}\n目标：{summary}（{target_ids}）\n"
            f"将清除该目录和目标的 {count} 条{label}文件断点。"
            "下次扫描时这些文件可能重新列为待上传，继续上传可能产生重复消息。\n\n"
            "未确认上传仍需核对处理。是否重置？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes or not self._checkpoint_reset_allowed(kind, source_root, target):
            return
        try:
            checkpoint.reset_completed()
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "断点重置失败", str(exc))
            return
        self._upload_page(kind).clear_scan_result()
        self.home.clear_scan()
        self.statusBar().showMessage(f"已重置当前目录和目标的 {count} 条{label}断点，请重新扫描")

    @Slot(str)
    def _stop_scan(self, kind: str):
        kind = _require_kind(kind)
        scanner = self.scanners.get(kind)
        if scanner is None or not scanner.isRunning():
            return
        scanner.request_stop()
        page = self._upload_page(kind)
        page.status_label.setText("正在取消扫描…")
        self.statusBar().showMessage(f"正在取消{_kind_label(kind)}扫描…")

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
            message = f"正在读取 ExifTool 日期… {completed}/{total}"
        elif phase == "media_date":
            message = f"正在读取媒体创建日期… {completed}/{total}"
        elif phase == "date_disabled":
            message = "日期读取已关闭，按文件名处理…"
        else:
            message = "正在扫描…"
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
            self.statusBar().showMessage(f"{_kind_label(kind)}扫描已取消")
        else:
            page.set_result(result, caption_limit=self.telegram_session.caption_limit)
            self.home.update_scan(result)
            self.statusBar().showMessage(f"{_kind_label(kind)}扫描完成")

    def _scan_failed(self, kind: str, message: str):
        kind = _require_kind(kind)
        self.scanners.pop(kind, None)
        page = self._upload_page(kind)
        page.set_scan_failed(message)
        self.statusBar().showMessage(message)

    def _save_source_path(self, kind: str, path: str):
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
                    errors.append(f"目录不可访问：{source}")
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
                    QMessageBox.warning(self, "目录不可用", errors[0])
                return
            self._commit_source_path(kind, str(source))

        complete()

    def _apply_shared_source(self, path: str, *, notify: bool = True):
        """Write one local source directory to all three upload modes."""
        path = str(path or "").strip()
        if not path:
            return
        values = {("paths", KIND_PATH_CONFIG_KEYS[kind]): path for kind in MEDIA_KINDS}
        error = _write_config_values(values)
        if error:
            QMessageBox.critical(self, "保存失败", error)
            for page in self.upload_pages.values():
                page.refresh_config()
            return
        for page in self.upload_pages.values():
            page.clear_scan_result()
            page.refresh_config()
        self.home.clear_scan()
        self.settings_page.refresh()
        if notify:
            self.statusBar().showMessage("图片 / 视频 / 混合已共用同一个来源目录")

    def _on_shared_source_changed(self, enabled: bool, path: str):
        if enabled and path and Path(path).is_dir():
            current = {str(_cfg(KIND_PATH_KEYS[kind], "") or "") for kind in MEDIA_KINDS}
            if len(current) > 1 or path not in current:
                self._apply_shared_source(path)

    def _commit_source_path(self, kind, path):
        normalized = _require_kind(kind)
        preferences = getattr(self.nav_sidebar, "preferences", None)
        if preferences is not None and getattr(preferences, "shared_source_dir", False):
            shared = str(getattr(preferences, "shared_source_path", "") or "").strip() or path
            if shared != path:
                preferences.save_shared_source(True, path)
                self.settings_page.upload_panel.set_shared_source_path(path, enabled=True)
            self._apply_shared_source(path)
            return
        section_key = ("paths", KIND_PATH_CONFIG_KEYS[normalized])
        if path == str(_cfg(KIND_PATH_KEYS[normalized], "")):
            return
        error = _write_config_values({section_key: path})
        if error:
            QMessageBox.critical(self, "保存失败", error)
            self._upload_page(kind).refresh_config()
        else:
            self._upload_page(kind).clear_scan_result()
            self.home.clear_scan()
            self._upload_page(kind).refresh_config()
            self.settings_page.refresh()
            self.statusBar().showMessage("目录配置已保存")

    def _sync_home_queue_state(self):
        tasks = self.queue.store.tasks
        unresolved = [t for t in tasks if t.status in ACTIVE | ACTION_REQUIRED | {TaskStatus.PENDING}]
        blocked = bool(
            self.queue.store.error
            or self.queue.store.blocked_reason
            or any(t.status in ACTION_REQUIRED for t in unresolved)
        )
        self.nav_sidebar.set_badge(
            "task",
            len(unresolved),
            tone="warning" if blocked else "accent",
        )
        if self.worker is None:
            pending_count = sum(t.status is TaskStatus.PENDING for t in unresolved)
            self.home.set_task_idle(queued_count=pending_count, blocked=blocked)
            self.floating_monitor.hide()
            self.floating_monitor.reset()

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
            self.worker is None and self.telegram_session.connection_state not in {"disconnected", "closing"}
        )

    @Slot(object)
    def _on_login_status(self, status: LoginStatus):
        """Render the active login status and profile in the bottom-left card."""
        self._login_status = status
        self.nav_sidebar.set_login_status(status)
        self._sync_header_account()
        account = status.display_name or ""
        self.home.set_connection(status.label, status.connected, account=account)
        self.task_page.set_connection_status(status.label, status.connected)
        self._update_disconnect_button()
        if status.connected:
            self.message_manager._resolved_names.clear()
            self.message_manager._refresh_source_ids()
        if status.needs_relogin:
            message = status.detail or f"{status.label}，请点击左下角「重新登录」"
            show_message = getattr(self.statusBar(), "show_message", None)
            if callable(show_message):
                show_message(message, tone="danger")
            else:
                self.statusBar().showMessage(message)

    @Slot(str, bool)
    def _show_login_prompt(self, prompt: str, password: bool):
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, "Telegram 登录", prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            self._login_auth_bridge.answer(value)
        else:
            self._login_auth_bridge.answer("")
            self._login_ui.request_safe_stop()

    def _bind_qr_signals(self, bridge: AuthBridge, ui: GuiConsoleUI):
        bridge.qr_requested.connect(
            lambda link, target_ui=ui: self._show_qr_dialog(link, target_ui),
            Qt.ConnectionType.QueuedConnection,
        )
        bridge.qr_hidden.connect(self._hide_qr_dialog, Qt.ConnectionType.QueuedConnection)

    def _show_qr_dialog(self, link: str, ui: GuiConsoleUI):
        dialog = getattr(self, "_qr_dialog", None)
        if dialog is None:
            dialog = QrLoginDialog(self)
            dialog.refresh_requested.connect(self._refresh_qr_code)
            dialog.phone_login_requested.connect(self._switch_qr_to_phone)
            dialog.cancelled.connect(self._cancel_qr_login)
            self._qr_dialog = dialog
        self._qr_dialog_ui = ui
        dialog.set_link(link)
        dialog.show()
        dialog.raise_()
        self.statusBar().showMessage("请使用已登录 Telegram 的设备扫码确认登录。")

    def _hide_qr_dialog(self):
        dialog = getattr(self, "_qr_dialog", None)
        if dialog is not None:
            dialog.hide()
        self._qr_dialog_ui = None

    def _refresh_qr_code(self):
        ui = getattr(self, "_qr_dialog_ui", None)
        client = getattr(ui, "_client", None)
        if client is None:
            if self._qr_dialog is not None:
                self._qr_dialog.set_status("Telegram 尚未连接，请稍候再点刷新。")
            return
        try:
            client.request({"@type": "requestQrCodeAuthentication", "other_user_ids": []}, timeout=20)
            if self._qr_dialog is not None:
                self._qr_dialog.set_status("已请求新的二维码，请稍候…")
        except Exception as exc:
            if self._qr_dialog is not None:
                self._qr_dialog.set_status(f"刷新失败：{type(exc).__name__}: {exc}")

    def _switch_qr_to_phone(self):
        ui = getattr(self, "_qr_dialog_ui", None)
        if ui is not None:
            ui.qr_mode = "phone"
            ui.info("已切换为手机号登录。")
        if self._qr_dialog is not None:
            self._qr_dialog.set_status("正在切换为手机号验证码登录…")

    def _cancel_qr_login(self):
        ui = getattr(self, "_qr_dialog_ui", None)
        self._hide_qr_dialog()
        if ui is not None:
            ui.request_immediate_stop()
        self.statusBar().showMessage("已取消扫码登录。")

    def _can_relogin(self) -> bool:
        if self.worker is not None:
            self.statusBar().showMessage("请等待上传任务结束后再重新登录")
            return False
        for attr in (
            "_toc_worker", "_title_worker", "_download_worker", "_forward_worker",
            "_cache_clear_worker", "_target_check_worker",
        ):
            if getattr(self, attr, None) is not None:
                self.statusBar().showMessage("请等待当前 Telegram 任务结束后再重新登录")
                return False
        if not has_telegram_credentials(config_service.get_config()):
            self.statusBar().showMessage("请先在设置中填写 Telegram API ID 与 API Hash")
            return False
        return True

    def _stop_login_monitor(self):
        monitor = getattr(self, "login_monitor", None)
        if monitor is not None and monitor.isRunning():
            monitor.stop_monitor()
            monitor.wait(2000)

    @Slot(str)
    def _on_login_action(self, action: str):
        monitor = getattr(self, "login_monitor", None)
        if monitor is None:
            return
        if not monitor.isRunning() and has_telegram_credentials(config_service.get_config()):
            monitor.start()
        if action == "relogin":
            if not self._can_relogin():
                return
            answer = QMessageBox.warning(
                self,
                "重新登录 Telegram",
                "将关闭当前 Telegram 会话，并把本地授权数据库移至备份后重新验证手机号。\n"
                "上传队列、配置与下载记录均会保留。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            monitor.request_relogin()
            self.statusBar().showMessage("正在重置 Telegram 登录，请在弹窗中完成验证…")
        else:
            monitor.allow_login()
            self.statusBar().showMessage("请在弹窗中完成 Telegram 登录…")

    @Slot(str)
    def _telegram_connection(self, _state):
        state = self.telegram_session.connection_state
        connected = state == "connectionStateReady"
        self._update_disconnect_button()
        if connected:
            self.message_manager._resolved_names.clear()
            self.message_manager._refresh_source_ids()
        if state == "disconnected" and self.statusBar().currentMessage() == "正在关闭 Telegram 会话":
            self.statusBar().showMessage("Telegram 会话已关闭")
        monitor = getattr(self, "login_monitor", None)
        if monitor is not None:
            monitor.request_poll()
            return
        label = {
            "disconnected": "未连接",
            "closing": "正在关闭 Telegram",
            "authorization_required": "需要登录 Telegram",
            "connectionStateReady": "已连接",
            "connectionStateWaitingForNetwork": "等待网络恢复",
            "connectionStateConnectingToProxy": "正在连接代理",
            "connectionStateUpdating": "正在同步 Telegram",
        }.get(state, "正在连接 Telegram")
        account = self.telegram_session.account_label
        self.home.set_connection(label, connected, account=account)
        self.nav_sidebar.set_connection_status(connected, f"{label} · {account}" if account else label)
        if self._login_status is None or not self._login_status.connected:
            self.header_status_dot.set_tone("success" if connected else "neutral")
        self.task_page.set_connection_status(label, connected)

    @Slot()
    def _disconnect_telegram(self):
        if self.worker is not None or not self.queue.set_paused(True):
            return
        try:
            self.telegram_session.disconnect()
        except TimeoutError:
            self.statusBar().showMessage("正在关闭 Telegram 会话")

    def _auto_resend_enabled(self) -> bool:
        """Whether uncertain uploads are silently treated as not-sent and resent."""

        prefs = getattr(self, "nav_sidebar", None)
        prefs = getattr(prefs, "preferences", None) if prefs is not None else None
        if prefs is not None:
            options = prefs.get_inflight_options()
            if "auto_resend" in options:
                return bool(options["auto_resend"])
        # Legacy config.toml fallback for users who turned off auto-reconcile earlier.
        return not bool(config_service.get_cfg("UPLOAD_AUTO_RECONCILE", True))

    def _on_resend_policy_changed(self, enabled: bool):
        self.statusBar().showMessage(
            "已开启自动重发：未确认结果按未发送处理并自动重发，不弹核对提示。"
            if enabled else "已开启只读自动核对：未确认结果先通过 Telegram 核实。"
        )
        self.inflight_page.reload_records()

    def _queue_recovery_allowed(self):
        if self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前队列检查结束")
            return False
        if self._cache_clear_worker is not None:
            self._queue_error("请等待缓存清理结束后再处理队列任务。")
            return False
        return True

    def _restore_queued_task(self, task_id):
        if self._queue_recovery_allowed():
            self.queue.restore(task_id)

    def _recheck_queued_task(self, task_id):
        if self._queue_recovery_allowed():
            self.queue.recheck(task_id)

    def _queue_recovery_finished(self, result):
        # Silent auto-resend: once all refresh_reviews recoveries settle, restore
        # the interrupted task and resume the queue without any confirmation prompt.
        if getattr(self, "_auto_resend_resume", False):
            if self.queue.recovery_busy:
                return
            self._auto_resend_resume = False
            if result.error is None and not result.cancelled and self._auto_resend_enabled():
                head = next(
                    (task for task in self.queue.store.tasks if task.status is TaskStatus.INTERRUPTED),
                    None,
                )
                if head is not None and not any(
                    task.status is TaskStatus.NEEDS_REVIEW for task in self.queue.store.tasks
                ):
                    self._auto_resend_restoring = True
                    if self.queue.restore(head.task_id):
                        return
                    self._auto_resend_restoring = False
                try:
                    self.queue.set_paused(False)
                except (OSError, ValueError, RuntimeError) as exc:
                    self.statusBar().showMessage(f"自动重发恢复队列失败：{exc}")
                    return
                self.task_page.queue_notice.setText("未确认结果已按未发送自动重发。")
                self.statusBar().showMessage("未确认结果已按未发送自动重发，正在继续上传。")
                return
        if getattr(self, "_auto_resend_restoring", False):
            self._auto_resend_restoring = False
            if result.error is None and not result.cancelled:
                try:
                    self.queue.set_paused(False)
                except (OSError, ValueError, RuntimeError) as exc:
                    self.statusBar().showMessage(f"自动重发恢复队列失败：{exc}")
                    return
                self.task_page.queue_notice.setText("未确认结果已按未发送自动重发。")
                self.statusBar().showMessage("未确认结果已按未发送自动重发，正在继续上传。")
                return
        if result.cancelled:
            self.task_page.queue_notice.setText("已取消队列检查。")
            self.statusBar().showMessage("已取消队列检查。")
        elif result.error is None:
            retry_msg = "已验证所选 Album 的失败文件。继续队列后将重试这些文件。"
            if result.action == "retry_album" and result.task is not None and result.task.retry_album_key:
                scope, _ = result.task.album_retry_policy(result.task.retry_album_key)
                if scope == "album":
                    retry_msg = "已验证所选 Album。继续队列后将重试该 Album 中所有未确认文件。"
            message = {
                "restore": "任务已恢复到原位置。请选择继续队列。",
                "recheck": "记录已核对。请选择恢复或跳过此任务。",
                "skip": "已跳过未完成的上传任务。请选择继续队列。",
                "skip_album": "已跳过所选 Album。请继续队列。",
                "retry_album": retry_msg,
                "refresh_reviews": "未确认上传记录已更新。请在任务中心查看恢复状态。",
            }[result.action]
            self.task_page.queue_notice.setText(message)
            self.statusBar().showMessage(message)
            if result.task is not None and result.action in {"skip", "skip_album"}:
                self._upload_page(result.task.kind).sync_task_outcomes(result.task)
        if self._close_after_recovery:
            self._close_after_recovery = False
            QTimer.singleShot(0, self.close)

    def _skip_queued_task(self, task_id):
        if not self._queue_recovery_allowed():
            return
        task = next((task for task in self.queue.store.tasks if task.task_id == task_id), None)
        if task is None:
            return
        answer = QMessageBox.question(
            self, "跳过未完成任务", f"跳过 {task.source_root} 的任务？其余未上传文件将留在原目录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and self._queue_recovery_allowed():
            self.queue.skip(task_id)

    def _skip_queued_album(self, task_id, album_key):
        if not self._queue_recovery_allowed():
            return
        answer = QMessageBox.question(
            self, "跳过 Album", "是否跳过所选 Album 中仍未上传的文件？原始文件将保留。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and self._queue_recovery_allowed():
            self.queue.skip_album(task_id, album_key)

    def _retry_queued_album(self, task_id, album_key):
        if self._queue_recovery_allowed():
            self.queue.retry_album(task_id, album_key)

    def _record_skipped_task(self, task):
        message = "已跳过未完成的上传任务。"
        if task.status is TaskStatus.COMPLETED:
            message = "已完成其余上传，剩余分组已跳过。"
        self._record_task_history(task, message)

    def _record_task_history(self, task, message, confirmed=()) -> str:
        known = task.known_confirmed
        sent = [item for item in task.items if stable_path(item.path) in confirmed]
        record = {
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
            "status": task.status.value, "message": message,
        }
        try:
            records = _load_history()
        except (OSError, ValueError) as exc:
            self.history_page.reload_records()
            error = f"本次结果未写入历史：读取失败。{exc}"
        else:
            if not any(r.get("task_id") == task.task_id and r.get("finished_at") == task.finished_at
                       and r.get("started_at") == task.started_at and r.get("status") == task.status.value
                       and r.get("confirmed_files") == len(sent) for r in records):
                records.append(record)
            try:
                _save_history(records)
            except (OSError, ValueError, TypeError) as exc:
                error = f"本次结果未写入历史：写入失败。{exc}"
            else:
                self.history_page.set_write_notice("")
                self.history_page.reload_records()
                return ""
        self.history_page.set_write_notice(error)
        write_app_log("ERROR", error, source="ui/history")
        return error

    def _queue_error(self, message):
        write_app_log("ERROR", message, source="upload/queue")
        self.task_page.queue_notice.setText(message)
        self.statusBar().showMessage(message)

    def _start_upload(self, kind: str):
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待清理完成后重新扫描")
            return
        if self._target_check_worker is not None:
            self.statusBar().showMessage("正在验证 Telegram 目标")
            return
        if self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前队列检查结束后再入队")
            return
        page = self._upload_page(kind)
        result = page.result
        if getattr(page, "source_request", None):
            self.statusBar().showMessage("请等待来源目录校验完成")
            return
        if not result or not result.get("pending_files"):
            self.statusBar().showMessage("请先扫描包含待上传媒体的目录")
            return
        revision = page.draft_revision
        try:
            task = UploadTask.from_preview(kind, result, config_service.get_config(), caption_limit=page.caption_limit)
        except (ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, "无法加入队列", str(exc))
            return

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
        self.statusBar().showMessage("正在验证 Telegram 目标与媒体权限…")
        worker.start()

    @Slot(str)
    @Slot()
    def _finish_target_check(self):
        worker, self._target_check_worker = self._target_check_worker, None
        page, result, revision, task = self._target_check_draft
        self._target_check_draft = None
        worker.deleteLater()
        if self._close_after_target_check:
            self._close_after_target_check = False
            QTimer.singleShot(0, self.close)
            return
        if worker.cancelled.is_set():
            return
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage("待上传清单已更新，请核对预览后重新入队")
            return
        if isinstance(worker.error, TargetRejected):
            QMessageBox.warning(self, "目标验证失败", str(worker.error))
            return
        detail = "等待验证。连接 Telegram 后会在发送前复核。"
        if worker.error is not None:
            detail = f"等待验证。当前无法完成查询（{worker.error}），发送前会再次复核。"
        elif worker.result is not None:
            check = worker.result
            preferences = self.nav_sidebar.preferences
            if preferences.save_target_label(task.target, chat_title=check.chat_title, topic_name=check.topic_name):
                page.refresh_target_label()
                self.task_page.refresh_target_labels()
            if check.verified:
                task = replace(task, target_verified=True)
                detail = "已验证目标与本批媒体权限。发送前会再次复核。"
        self._confirm_enqueue(page, result, revision, task, verification=detail)

    def _confirm_enqueue(self, page, result, revision, task, *, verification="等待验证。发送前会复核目标与权限。"):
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage("待上传清单已更新，请核对预览后重新入队")
            return
        target = task.target
        preferences = self.nav_sidebar.preferences
        target_summary = preferences.format_target_summary(target)
        groups = [plan for plan in task.plans if plan.pending_items]
        count = sum(len(plan.pending_items) for plan in groups)
        size = sum(item.snapshot.size for plan in groups for item in plan.pending_items)
        detail_lines = [
            f"待上传 {count} 个文件，约 {_fmt_size(size)}，共 {len(groups)} 组。",
            f"来源：{task.source_root}",
            f"目标：{target_summary}（Chat ID: {target['chat_id']}"
            + (f" · Topic: {target['forum_topic_id']}）" if target["forum_topic_id"] else " · 频道）"),
            verification,
            "入队后会按队列顺序自动执行。",
        ]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("确认加入上传队列")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("\n".join(detail_lines))
        go_btn = box.addButton("加入并前往任务中心", QMessageBox.ButtonRole.AcceptRole)
        stay_btn = box.addButton("加入并继续扫描", QMessageBox.ButtonRole.ActionRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (go_btn, stay_btn) or self.queue.recovery_busy:
            return
        if page.result is not result or page.draft_revision != revision or self._cache_clear_worker is not None:
            self.statusBar().showMessage("待上传清单已更新，请核对预览后重新入队")
            return
        if self.queue.enqueue(task):
            preferences.remember_target(target)
            if clicked is go_btn:
                self.sidebar.setCurrentRow(self.sidebar_rows["task"])
                self.task_page.select_task(task.task_id)
                self.statusBar().showMessage("上传任务已加入队列")
            else:
                self.statusBar().showMessage("上传任务已加入队列，可继续扫描")

    def _can_start_queue(self):
        if self._cache_clear_worker is not None or self._target_editor_open:
            return False
        from ..telegram.tdlib_common import TDJsonClient

        if not has_telegram_credentials(config_service.get_config()):
            self.queue.set_paused(True)
            self._queue_error("队列已暂停，请先配置 Telegram API ID 和 API Hash，再继续队列。")
            return False
        active_client = TDJsonClient.unclosed_instance()
        if active_client is not None and not self.telegram_session.owns(active_client):
            self.queue.set_paused(True)
            self._queue_error("队列已暂停，请等待 Telegram 数据库关闭后再继续。")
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
        worker.wait_for_scheduler = True
        auth_bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_auth_dialog(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        self._bind_qr_signals(auth_bridge, worker.ui)
        return worker

    def _upload_launched(self, task, worker):
        prefs = getattr(self.nav_sidebar, "preferences", None)
        shell = prefs.get_shell_options() if prefs is not None and hasattr(prefs, "get_shell_options") else {}
        if bool(shell.get("monitor_enabled", True)):
            self.floating_monitor.show()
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
        self.home.set_task_running(task.kind, f"{len(pending)} 个待上传文件 · {len(plans)} 个 Album")
        self._update_disconnect_button()

    def _on_worker_progress(self, payload: dict):
        self.task_page.show_progress(payload)
        current = int(payload.get("done_files", 0) or 0)
        total = int(payload.get("total_files", 0) or 0)
        speed_val = float(payload.get("speed", 0) or 0)
        speed_str = f"{_fmt_size(speed_val)}/s" if speed_val > 0 else ""
        eta_val = payload.get("eta")
        eta_str = _fmt_eta(eta_val) if eta_val is not None else ""
        self.home.set_task_progress(current, total, speed_str, eta_str)
        self.floating_monitor.update_progress(payload)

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
            f"目标已确认：{chat_title}"
            + ("（频道）" if is_channel else f" / {topic_name}")
        )

    def _safe_stop_upload(self):
        worker = self.worker
        if worker is not None and worker.isRunning():
            answer = QMessageBox.question(
                self,
                "安全停止上传",
                "当前正在发送的 Album 会继续完成并保存断点；完成后不再开始新的 Album。"
                "是否安全停止？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes and self.worker is worker:
                worker.request_safe_stop()
                self.task_page.task_status.setText("当前 Album 完成后安全停止…")
                self.statusBar().showMessage("已请求安全停止，当前 Album 将继续完成…")

    def _immediate_stop_upload(self):
        worker = self.worker
        if worker is not None and worker.isRunning():
            auto_resend = self._auto_resend_enabled()
            review_hint = (
                "已开启自动重发：未确认结果将按未发送处理并自动重新发送，不会弹出核对提示（可能产生重复消息）。"
                if auto_resend else
                "程序会先尝试通过 Telegram 只读自动核对，只有核不出结果时才需要人工核对。"
            )
            answer = QMessageBox.warning(
                self,
                "立即中断上传",
                "将立即请求取消当前 TDLib 上传。当前 Album 可能已经部分或全部提交给 Telegram，"
                "结果可能进入“未确认上传”；" + review_hint + "是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes and self.worker is worker:
                worker.request_immediate_stop()
                self.task_page.task_status.setText("正在立即中断…")
                self.statusBar().showMessage("正在立即中断上传任务；当前 Album 可能进入 UNKNOWN…")

    def _upload_finished(self, task):
        success = task.status is TaskStatus.COMPLETED
        history_error = ""
        if self.queue.write_blocked:
            message = "任务结果未写入队列，已停止调度。请检查数据目录后重启。"
        else:
            auto_resend = self._auto_resend_enabled() and task.status is TaskStatus.NEEDS_REVIEW
            message = {
                TaskStatus.COMPLETED: "上传任务完成。",
                TaskStatus.NEEDS_REVIEW: (
                    "结果未确认，已按未发送自动重发（可能重复）。"
                    if auto_resend else "请在“未确认上传”核对发送记录。"
                ),
                TaskStatus.INTERRUPTED: "任务已停止。可在任务中心重新验证并恢复。",
                TaskStatus.FAILED: "任务部分完成。" if task.outcome == "PARTIAL" else "任务未完成。",
            }[task.status]
            if success and task.scan_errors:
                message += f" 扫描遗漏 {len(task.scan_errors)} 项，请重新扫描目录。"
            if task.error:
                message += f" {task.error}"
            history_error = self._record_task_history(task, message, self.queue.newly_confirmed)

        write_app_log("INFO" if success else "ERROR", message, source=f"upload/{task.kind}")
        self.task_page.finish_session(success, message)
        for upload_page in self.upload_pages.values():
            upload_page.set_running(False)
        if not self.queue.write_blocked:
            self._upload_page(task.kind).sync_task_outcomes(task)
        self._sync_home_queue_state()
        self._update_disconnect_button()
        self.statusBar().showMessage(f"{message}\n{history_error}" if history_error else message)
        self.inflight_page.reload_records()
        if task.status is TaskStatus.NEEDS_REVIEW and self.worker is None and self._queue_recovery_allowed():
            from ..core.upload_journal import InflightJournal, UNRESOLVED

            pending = [
                record for record in InflightJournal().list_unresolved(refresh=True)
                if str(record.get("status", "")).upper() in UNRESOLVED
            ]
            if pending:
                if self._auto_resend_enabled():
                    self._auto_resend_unresolved(
                        pending, fallback_source_root=str(getattr(task, "source_root", "") or "")
                    )
                else:
                    self._auto_reconcile_inflight(pending, automatic=True)
        if success:
            from ..upload.auto_resend import resend_key, reset_key

            reset_key(resend_key(task.kind, getattr(task, "target", None), getattr(task, "source_root", "")))
        if self._close_after_upload:
            self._close_after_upload = False
            if getattr(self, "_auto_resend_resume", False):
                self.statusBar().showMessage("自动重发进行中，已取消上传后自动关闭。")
            else:
                QTimer.singleShot(0, self.close)

    @Slot(object, bool)
    def _reconcile_inflight(self, record: object, sent: bool, *, _run_sync: bool = False):
        """Apply a confirmed manual decision without querying Telegram."""

        if not self._queue_recovery_allowed():
            return
        if not isinstance(record, dict):
            return
        if self.worker is not None or any(scanner.isRunning() for scanner in self.scanners.values()):
            QMessageBox.warning(
                self,
                "任务运行中",
                "扫描或上传任务运行时不能处理未确认记录，请等待任务完成或安全停止后再试。",
            )
            return
        kind = str(record.get("kind", "")).strip().lower()
        album_key = str(record.get("album_key", ""))
        if kind not in MEDIA_KINDS or not album_key:
            QMessageBox.warning(self, "记录无效", "这条未确认记录缺少媒体类型或 Album 标识。")
            return
        target = record.get("target") if isinstance(record.get("target"), dict) else {
            key: record.get(key)
            for key in ("target_mode", "chat_id", "forum_topic_id", "channel_chat_id")
            if key in record
        }
        try:
            from ..core.upload_journal import _record_target
            if not _record_target(record) and (sent or record.get("item_results")):
                target = validate_send_target(dict(_target_for(kind)))
                summary = self.nav_sidebar.preferences.format_target_summary(target)
                if QMessageBox.warning(
                    self, "核对旧记录的实际目标",
                    f"确认将已送达的{_kind_label(kind)}写入下列目标的断点？\n"
                    f"{summary} · Chat ID {target['chat_id']} · Topic ID {target['forum_topic_id']}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes or not self._queue_recovery_allowed():
                    return
        except Exception as exc:
            QMessageBox.warning(self, "人工处理未完成", f"{exc}\n\n记录仍会保留，以避免重复上传。")
            return
        self._start_manual_reconcile(record, sent, kind, target, source_root=None, _run_sync=_run_sync)

    def _start_manual_reconcile(self, record, sent, kind, target, *, source_root, _run_sync=False):
        """Run slow reconciliation off the GUI thread; apply results back on it."""
        from ..upload.reconciliation import ReconciliationService, SourceRootRequired

        album_key = str(record.get("album_key", ""))

        def job():
            try:
                confirmation = ReconciliationService().reconcile_inflight(
                    album_key, sent=bool(sent), kind=kind, target=target or None,
                    source_root=source_root,
                )
            except SourceRootRequired:
                return {"state": "need_source_root"}
            except Exception as exc:  # noqa: BLE001
                return {"state": "error", "error": str(exc) or type(exc).__name__}
            return {"state": "ok", "confirmation": confirmation}

        if _run_sync:
            self._finish_manual_reconcile(record, sent, kind, target, source_root, job(), _run_sync=True)
            return

        from .review_worker import ReviewTaskWorker

        if getattr(self, "_manual_reconcile_worker", None) is not None:
            return
        worker = ReviewTaskWorker(job, parent=self)
        self._manual_reconcile_worker = worker
        self.inflight_page.set_auto_busy(True)
        self.statusBar().showMessage("正在后台处理未确认记录，请稍候…")
        worker.done.connect(
            lambda outcome, w=worker: self._on_manual_reconcile_worker_done(
                w, record, sent, kind, target, source_root, outcome
            )
        )
        worker.failed.connect(
            lambda message, w=worker: self._on_manual_reconcile_worker_done(
                w, record, sent, kind, target, source_root, {"state": "error", "error": message}
            )
        )
        worker.start()

    def _on_manual_reconcile_worker_done(self, worker, record, sent, kind, target, source_root, outcome):
        if getattr(self, "_manual_reconcile_worker", None) is worker:
            self._manual_reconcile_worker = None
        worker.deleteLater()
        self._finish_manual_reconcile(record, sent, kind, target, source_root, outcome, _run_sync=False)

    def _finish_manual_reconcile(self, record, sent, kind, target, source_root, outcome, *, _run_sync=False):
        from ..upload.resend_service import item_paths, source_text, summarize_record, target_label

        if hasattr(self.inflight_page, "set_auto_busy"):
            self.inflight_page.set_auto_busy(False)
        state = outcome.get("state")
        if state == "need_source_root" and not source_root:
            chosen = QFileDialog.getExistingDirectory(
                self, "旧记录缺少来源目录：请选择当时扫描的根目录")
            if not chosen or not self._queue_recovery_allowed():
                return
            self._start_manual_reconcile(
                record, sent, kind, target, source_root=chosen, _run_sync=_run_sync,
            )
            return
        if state != "ok":
            QMessageBox.warning(
                self,
                "人工处理未完成",
                f"{outcome.get('error', '')}\n\n记录仍会保留，以避免重复上传。",
            )
            return

        confirmation = outcome["confirmation"]
        # Manual "allow re-upload" only counts as done once a re-upload can
        # actually be recovered; otherwise leave it yellow for manual follow-up.
        resolved = bool(sent or getattr(confirmation, "syncable", True))
        try:
            from ..upload.manual_review import append_history as append_manual_history

            append_manual_history({
                "kind": kind,
                "album": summarize_record(record),
                "target": target_label(record),
                "action": "标记为已发送" if sent else "允许重新上传",
                "detail": source_text(item_paths(record)),
                "outcome": "marked_sent" if sent else ("reupload_queued" if resolved else "needs_rescan"),
                "resolved": resolved,
            })
        except (OSError, ValueError, TypeError):
            pass
        self.inflight_page.reload_records()
        refreshed = self.queue.refresh_reviews(record)
        if resolved and not sent and refreshed is False and not source_root:
            # Queue recovery busy / blocked: keep the record yellow with a note.
            self.statusBar().showMessage("已解除未确认保护，但队列正在忙，请在任务中心手动恢复重传。")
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

    def _auto_resend_unresolved(self, records: object, *, fallback_source_root: str = "", _run_sync: bool = False):
        """Silently treat uncertain journals as not-sent and actually resend them."""

        if not self._auto_resend_enabled() or not self._queue_recovery_allowed():
            return
        if self.worker is not None or any(scanner.isRunning() for scanner in self.scanners.values()):
            return
        if getattr(self, "_auto_reconcile_worker", None) is not None:
            return
        if getattr(self, "_review_settle_worker", None) is not None and not _run_sync:
            return
        if not isinstance(records, list) or not records:
            return

        from ..upload.resend_service import settle_auto_resend_records

        def job():
            return settle_auto_resend_records(
                records, fallback_source_root=fallback_source_root,
            )

        if _run_sync:
            MainWindow._apply_auto_resend_outcomes(self, job())
            return

        from .review_worker import ReviewTaskWorker

        worker = ReviewTaskWorker(job, parent=self)
        self._review_settle_worker = worker
        self.inflight_page.set_auto_busy(True)
        self.statusBar().showMessage("正在后台按未发送结案未确认记录…")

        def _done(batch):
            self._review_settle_worker = None
            self.inflight_page.set_auto_busy(False)
            worker.deleteLater()
            self._apply_auto_resend_outcomes(batch)

        def _failed(message):
            self._review_settle_worker = None
            self.inflight_page.set_auto_busy(False)
            worker.deleteLater()
            self.statusBar().showMessage(f"自动重发结案失败：{message}")

        worker.done.connect(_done)
        worker.failed.connect(_failed)
        worker.start()

    def _apply_auto_resend_outcomes(self, batch):
        """Apply a settled batch on the GUI thread and trigger ONE queue recovery."""
        from ..upload.reconciliation import ReconciledAlbum

        for _record, confirmation in batch.confirmations:
            if isinstance(confirmation, ReconciledAlbum) and confirmation.kind in MEDIA_KINDS:
                try:
                    self._upload_page(confirmation.kind).sync_reconciled_album(confirmation)
                except (OSError, ValueError, RuntimeError):
                    pass

        recovery_started = True
        if batch.settled_records:
            # One refresh_reviews call for the whole batch: per-record calls would
            # be dropped by QueueController's recovery_busy guard.
            refreshed = self.queue.refresh_reviews(batch.settled_records)
            recovery_started = refreshed is not False

        if (batch.resent or batch.needs_rescan) and recovery_started:
            # Let all refresh_reviews recoveries settle, then restore and schedule
            # the queued task automatically without asking the user.
            self._auto_resend_resume = True
        self.inflight_page.reload_records()

        parts = batch.summary_parts()
        if not recovery_started:
            parts.append("队列当前忙碌，未能自动启动重传恢复，请在任务中心手动恢复")
        self.statusBar().showMessage("；".join(parts) + "。")

    def _auto_reconcile_inflight(self, records: object, *, automatic: bool = False):
        """Read-only Telegram verification for unconfirmed upload journals."""

        if self._auto_resend_enabled():
            if not automatic:
                self.statusBar().showMessage("当前为自动重发模式，不执行只读核对。")
            return
        self._auto_reconcile_automatic = bool(automatic)
        if not self._queue_recovery_allowed():
            return
        if getattr(self, "_auto_reconcile_worker", None) is not None or self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前核对结束后再试")
            return
        if self.worker is not None or any(scanner.isRunning() for scanner in self.scanners.values()):
            if not automatic:
                QMessageBox.warning(
                    self,
                    "任务运行中",
                    "扫描或上传任务运行时不能处理未确认记录，请等待任务完成或安全停止后再试。",
                )
            return
        if not isinstance(records, list) or not records:
            return
        from ..telegram.tdlib_common import TDJsonClient

        client = TDJsonClient.unclosed_instance()
        if client is None:
            if not automatic:
                QMessageBox.warning(self, "Telegram 未连接", "请先登录并连接 Telegram 后再执行自动核对。")
            return
        self.inflight_page.set_auto_busy(True)
        self.statusBar().showMessage("正在通过 Telegram 只读核对待确认上传…")
        worker = _AutoReconcileWorker(client, records, self)
        self._auto_reconcile_worker = worker
        worker.completed.connect(self._auto_reconcile_finished)
        worker.start()

    @Slot(object, str)
    def _auto_reconcile_finished(self, results: object, error: str):
        worker = getattr(self, "_auto_reconcile_worker", None)
        self._auto_reconcile_worker = None
        automatic = bool(getattr(self, "_auto_reconcile_automatic", False))
        self._auto_reconcile_automatic = False
        if worker is not None:
            worker.deleteLater()
        self.inflight_page.set_auto_busy(False)
        if error:
            if not automatic:
                QMessageBox.warning(self, "自动核对未完成", f"{error}\n\n保护记录已保留，不会重复上传。")
            else:
                self.statusBar().showMessage(f"自动核对未完成：{error}")
            return
        from ..upload.auto_reconcile import CONFIRMED_DECISION, NOT_SENT_DECISION
        from ..upload.reconciliation import ReconciledAlbum

        rows = list(results or ())
        confirmed = [row for row in rows if row.reconciled and row.decision is CONFIRMED_DECISION]
        not_sent = [row for row in rows if row.reconciled and row.decision is NOT_SENT_DECISION]
        manual = [row for row in rows if row.needs_manual]
        for row in (*confirmed, *not_sent):
            if isinstance(row.record, dict):
                self.queue.refresh_reviews(row.record)
            if isinstance(row.confirmation, ReconciledAlbum):
                self._upload_page(row.confirmation.kind).sync_reconciled_album(row.confirmation)
        self.inflight_page.reload_records()
        self._sync_home_queue_state()
        summary = f"自动核对完成：已送达 {len(confirmed)} 条，允许重发 {len(not_sent)} 条"
        if manual:
            details = "\n".join(f"· {row.album_key}：{row.reason}" for row in manual[:5])
            more = f"\n…另有 {len(manual) - 5} 条" if len(manual) > 5 else ""
            summary += f"，需人工核对 {len(manual)} 条。\n\n{details}{more}"
            if not automatic:
                QMessageBox.information(self, "自动核对完成", summary + "\n\n需要人工核对的记录已保留保护。")
        elif not automatic:
            QMessageBox.information(self, "自动核对完成", summary + "。")
        self.statusBar().showMessage(
            summary.replace("\n", " ") if automatic else summary.splitlines()[0]
        )

    def _cache_operation_allowed(self) -> bool:
        if self._target_check_worker is not None:
            self.statusBar().showMessage("请等待目标验证结束再清理缓存")
            return False
        if self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前队列检查结束后再清理缓存")
            return False
        from ..telegram.tdlib_common import TDJsonClient
        active_client = TDJsonClient.unclosed_instance()
        if active_client is not None and not self.telegram_session.owns(active_client):
            self.statusBar().showMessage("请等待 Telegram 任务和数据库关闭后再清理缓存")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束，或先取消清理")
            return False
        if self.worker is not None:
            QMessageBox.warning(self, "任务运行中", "上传任务运行时不能清理缓存，请先安全停止任务。")
            return False
        for worker, label in (
            (self._download_worker, "媒体下载任务"),
            (self._forward_worker, "消息转发任务"),
            (self._title_worker, "标题编辑任务"),
            (self._toc_worker, "目录消息任务"),
            (self._target_check_worker, "来源核对任务"),
        ):
            if worker is not None and worker.isRunning():
                QMessageBox.warning(
                    self, "任务运行中", f"{label}运行时不能清理缓存，请先停止或等待完成。"
                )
                return False
        active_scans = [worker for worker in self.scanners.values() if worker.isRunning()]
        if active_scans:
            QMessageBox.warning(self, "扫描运行中", "目录扫描运行时不能清理缓存，请等待扫描完成。")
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
        panel.cache_status.setText("清理部分完成" if errors else "缓存清理完成" if removed else "没有可清理的缓存")
        self.settings_page.refresh()
        self.queue.schedule()
        if reset_scan:
            for upload_page in self.upload_pages.values():
                upload_page.clear_scan_result()
            self.home.clear_scan()
            self.history_page.reload_records()
        if cancelled:
            self.statusBar().showMessage("清理已取消；已删除的缓存不会恢复")
            self.settings_page.storage_panel.cache_status.setText("清理已取消")
            return
        if errors:
            detail = "\n".join(errors)
            QMessageBox.warning(self, "缓存清理未完成", f"部分项目无法删除：\n{detail}")
            self.statusBar().showMessage("缓存清理部分完成")
            return
        if removed:
            self.statusBar().showMessage("缓存清理完成")
            QMessageBox.information(self, "缓存清理完成", "已清理：" + "、".join(removed))
        else:
            self.statusBar().showMessage("没有发现可清理的缓存")
            QMessageBox.information(self, "缓存清理", "没有发现可清理的缓存。")

    def _can_clear_all(self):
        if self.queue.store.error or any(
            task.status in ACTIVE | ACTION_REQUIRED | {TaskStatus.PENDING} for task in self.queue.store.tasks
        ):
            self.statusBar().showMessage("请先处理未完成的上传任务，再清理断点和缓存")
            return False
        return True

    def _clear_all_cache(self):
        if not self._cache_operation_allowed() or not self._can_clear_all():
            return
        answer = QMessageBox.warning(
            self,
            "确认清理所有缓存",
            "将清空视频/图片/混合上传断点、标题、媒体缓存、历史记录、暂存副本和运行日志。\n\n"
            "未确认上传记录、队列、配置和 Telegram 登录数据库将保留。是否继续？",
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
            "确认清理视频封面",
            "只清空视频封面缓存，保留目录本身，不影响上传状态和历史记录。是否继续？",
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
            "确认清理已处理视频缓存",
            "只清空临时重新封装的已处理视频缓存，不影响原文件、视频封面缓存、上传状态和历史记录。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._finish_cache_clear(("video_processed",), reset_scan=False)

    def _pick_target(self, *, source_mode: bool = False):
        """Open the single merged Telegram target picker used by every entry."""
        preferences = self.nav_sidebar.preferences
        dialog = TargetPicker(
            self.telegram_session, config_service.get_config(), preferences,
            can_login=lambda: self.worker is None, parent=self,
            target_mode="all", source_mode=source_mode,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        selection = dialog.selection if accepted else None
        dialog.deleteLater()
        return selection

    @staticmethod
    def _remember_picked_target(preferences, target, names):
        names = dict(names or {})
        preferences.save_target_label(
            target, chat_title=names.get("chat_title", ""), topic_name=names.get("topic_name", ""),
        )
        preferences.remember_target(target)

    def _edit_target(self, kind: str = "video"):
        kind = _require_kind(kind)
        if not self._can_change_configuration():
            return
        previous = canonical_target(_target_for(kind))
        self._target_editor_open = True
        try:
            selection = self._pick_target()
        finally:
            self._target_editor_open = False
            self.queue.schedule()
        if not selection:
            return
        target, names = selection
        if target != previous:
            section = f"telegram.{kind}"
            values = {(section, "target_mode"): target["target_mode"]}
            if target["target_mode"] == "channel":
                values[(section, "channel_chat_id")] = int(target["chat_id"])
            else:
                values[(section, "chat_id")] = int(target["chat_id"])
                values[(section, "forum_topic_id")] = int(target.get("forum_topic_id") or 0)
            error = _write_config_values(values)
            if error:
                QMessageBox.critical(self, "保存失败", error)
                return
        self._remember_picked_target(self.nav_sidebar.preferences, target, names)
        page = self._upload_page(kind)
        changed = previous != canonical_target(_target_for(kind))
        if changed:
            page.clear_scan_result()
            self.home.clear_scan()
        page.refresh_target_label()
        self.settings_page.refresh()
        self.task_page.refresh_target_labels()
        message = "已更改，请重新扫描目录" if changed else "未变，已保留扫描结果"
        self.statusBar().showMessage(f"{_kind_label(kind)}上传目标{message}")

    # -- directory (TOC) messages --------------------------------------
    @staticmethod
    def _toc_target_key(target) -> tuple:
        try:
            canonical = canonical_target(dict(target or {}))
        except ValueError:
            return ()
        if not canonical.get("chat_id"):
            return ()
        return (
            canonical.get("target_mode", ""), canonical.get("chat_id"),
            canonical.get("forum_topic_id", 0),
        )

    def _toc_source_choices(self) -> list[dict]:
        preferences = self.nav_sidebar.preferences
        choices: list[dict] = []
        seen: set[tuple] = set()
        try:
            local = local_targets(DATA_DIR / "uploader.db")
        except (OSError, RuntimeError, ValueError) as exc:
            write_app_log("WARNING", f"读取本地上传目录目标失败：{exc}", source="toc")
            local = []
        for entry in local:
            target = dict(entry.get("target") or {})
            key = self._toc_target_key(target)
            if not key or key in seen:
                continue
            seen.add(key)
            names = preferences.get_target_label(target)
            choices.append({
                "target": target, "names": names, "records": entry.get("records", 0),
                "label": TocPage._format_choice(target, names, entry.get("records", 0)),
            })
        for raw in preferences.recent_targets:
            target = dict(raw)
            key = self._toc_target_key(target)
            if not key or key in seen:
                continue
            seen.add(key)
            names = preferences.get_target_label(target)
            choices.append({
                "target": target, "names": names, "records": None,
                "label": TocPage._format_choice(target, names) + " · 最近目标",
            })
        return choices

    def _refresh_toc_sources(self):
        if self._toc_worker is not None:
            return
        self.toc_page.set_source_choices(self._toc_source_choices())

    def _resolve_source_label(self, target: dict) -> dict[str, str]:
        """Fetch chat/topic names from the connected account and cache them."""
        return resolve_source_names(
            target,
            preferences=self.nav_sidebar.preferences,
            online=False,
        )

    def _pick_shared_source(self, mode: str = "all"):
        if self._toc_worker is not None or self._title_worker is not None:
            self.statusBar().showMessage("目录消息或标题编辑任务正在处理中，请稍候或先停止")
            return
        if mode not in {"all", "channel", "forum_topic"}:
            return
        selection = self._pick_target(source_mode=True)
        if not selection:
            return
        target, names = selection
        preferences = self.nav_sidebar.preferences
        self._remember_picked_target(preferences, target, names)
        page = self.title_page if self.message_manager.current_tab() == "title" else self.toc_page
        page.set_source_target(target, names)
        self.statusBar().showMessage("已选择来源：" + self.message_manager.source_name_label.text())

    def _toc_pick_target(self, mode: str, purpose: str):
        if self._toc_worker is not None or self._title_worker is not None:
            self.statusBar().showMessage("目录消息或标题编辑任务正在处理中，请稍候或先停止")
            return
        if mode not in {"all", "channel", "forum_topic"}:
            return
        preferences = self.nav_sidebar.preferences
        selection = self._pick_target(source_mode=purpose == "source")
        if not selection:
            return
        target, names = selection
        self._remember_picked_target(preferences, target, names)
        if purpose == "source":
            self.toc_page.set_source_target(target, names)
            self.statusBar().showMessage("已选择目录来源：" + self.toc_page._source_label())
            return
        self.toc_page.set_dest_target(target, dict(names or {}))
        self.statusBar().showMessage("已选择目录发送目标：" + preferences.format_target_summary(target))

    def _pick_forward_target(self):
        """Pick any channel, plain group or forum topic without touching upload config."""
        if self._forward_worker is not None or self._download_worker is not None:
            self.statusBar().showMessage("媒体下载或消息转发任务正在运行，请稍候或先停止")
            return
        selection = self._pick_target()
        if not selection:
            return
        target, names = selection
        preferences = self.nav_sidebar.preferences
        self._remember_picked_target(preferences, target, names)
        label = preferences.format_target_summary(target)
        self.forward_page.set_target(target, label)
        self.settings_page.forward_options_panel.set_target(target, label)
        self.statusBar().showMessage("已选择转发目标：" + label)

    def _toc_can_start(self, action: str) -> bool:
        if self._toc_worker is not None:
            self.statusBar().showMessage("目录消息任务正在运行，请稍候或先停止")
            return False
        if self._title_worker is not None:
            self.statusBar().showMessage("标题编辑任务正在运行，请稍候或先停止")
            return False
        if self._download_worker is not None:
            self.statusBar().showMessage("媒体下载任务正在运行，请稍候或先停止")
            return False
        if self._forward_worker is not None:
            self.statusBar().showMessage("消息转发任务正在运行，请稍候或先停止")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束后再处理目录消息")
            return False
        if action == "send":
            if self.worker is not None:
                QMessageBox.warning(
                    self, "上传任务运行中", "请等待上传任务完成或安全停止后，再发送目录消息。"
                )
                return False
            if self._target_check_worker is not None:
                self.statusBar().showMessage("正在验证上传目标，请稍候再发送目录消息")
                return False
            if self.queue.recovery_busy:
                self.statusBar().showMessage("请等待当前队列检查结束后再发送目录消息")
                return False
        return True

    def _toc_pause_queue(self) -> bool:
        if self.queue.store.paused:
            self._toc_resume_queue = False
            return True
        if not self.queue.set_paused(True):
            self.statusBar().showMessage("无法暂停上传队列，请稍后再处理目录消息")
            return False
        self._toc_resume_queue = True
        return True

    def _toc_start(self, operation: str, job, *, pause_queue: bool):
        if pause_queue and not self._toc_pause_queue():
            return
        bridge = AuthBridge()
        ui = GuiConsoleUI(bridge, "toc")
        worker = TocWorker(job, ui=ui, parent=self)
        worker.bridge = bridge
        bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_toc_auth(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        self._bind_qr_signals(bridge, ui)
        worker.progress.connect(
            lambda text, w=worker: self.toc_page.set_worker_progress(text) if self._toc_worker is w else None,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.completed.connect(self._toc_completed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._toc_failed, Qt.ConnectionType.QueuedConnection)
        worker.cancelled.connect(self._toc_cancelled, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        self._toc_worker = worker
        self._toc_operation = operation
        self.toc_page.set_busy(True, operation)
        self.statusBar().showMessage(
            "正在提取目录分组与链接…" if operation == "extract"
            else "正在读取已有目录消息…" if operation == "fetch_existing"
            else "正在更新目录消息…" if self.toc_page.publish_mode() == "update"
            else "正在发送目录消息…"
        )
        worker.start()

    def _toc_stop(self):
        worker = self._toc_worker
        if worker is None:
            return
        worker.request_stop()
        self.toc_page.set_worker_progress("正在停止…")
        self.statusBar().showMessage("正在停止目录消息任务…")

    def _toc_release(self):
        self._toc_worker = None
        self._toc_operation = ""
        self.toc_page.set_busy(False)
        if self._toc_resume_queue:
            self._toc_resume_queue = False
            self.queue.set_paused(False)
        if self._close_after_toc:
            self._close_after_toc = False
            QTimer.singleShot(0, self.close)

    def _show_toc_auth(self, worker, prompt: str, password: bool):
        if self._toc_worker is not worker or worker.bridge is None:
            return
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, "Telegram 登录", prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.bridge.answer(value)
        else:
            worker.bridge.answer("")
            worker.request_stop()

    def _toc_extract(self):
        if not self._toc_can_start("extract"):
            return
        page = self.toc_page
        target = page.source_selected()
        if target is None:
            page.set_extract_notice("请先选择来源频道或超级群。")
            return
        mode = page.current_mode()
        grouping = page.current_grouping()
        config = config_service.get_config()
        session = self.telegram_session
        if mode == "history":
            if self.worker is not None:
                QMessageBox.warning(
                    self, "上传任务运行中",
                    "请等待上传任务完成或安全停止后，再从 Telegram 聊天历史提取目录。",
                )
                return
            if not has_telegram_credentials(config):
                QMessageBox.warning(
                    self, "需要 Telegram 配置",
                    "从聊天历史提取目录前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
                )
                return
            topic_id = int(target.get("forum_topic_id") or 0) if target.get("target_mode") == "forum_topic" else 0
            scope = page.scan_scope()

            def job(report, cancelled, token, ui):
                from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

                with session.acquire(
                    ui, "TDLib Directory Message", config=config, factory=TDJsonClient,
                ) as client:
                    if not session.wait_until_ready(token):
                        raise TocCancelled("已取消提取")
                    _prepare_history_source(client, target)
                    report("已连接 Telegram，正在读取聊天历史…")
                    rate_opts = _rate_limit_options(config)
                    return extract_history_groups(
                        lambda query: client.request_target_info(query, cancelled=cancelled),
                        int(target["chat_id"]), target=target, topic_id=topic_id,
                        grouping=grouping, scope=scope,
                        cancelled=cancelled, progress=report,
                        scan_interval=rate_opts["scan_interval"],
                        max_rate_wait=rate_opts["max_rate_wait"],
                    )

            self._toc_start("extract", job, pause_queue=True)
            return
        database = DATA_DIR / "uploader.db"

        def job(report, cancelled, token, ui):
            client = session.target_client(config)
            request = (
                (lambda query: client.request_target_info(query, cancelled=cancelled))
                if client is not None else None
            )
            return extract_local_groups(
                database, target=target, grouping=grouping, request=request,
                cancelled=cancelled, progress=report,
            )

        self._toc_start("extract", job, pause_queue=False)

    def _toc_fetch_existing(self):
        """Automatically list existing directory messages in the send target."""
        if not self._toc_can_start("extract"):
            return
        page = self.toc_page
        dest, _names = page.effective_dest()
        if dest is None:
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            return
        session = self.telegram_session
        target = dict(dest)
        topic_id = (
            int(target.get("forum_topic_id") or 0)
            if target.get("target_mode") == "forum_topic" else 0
        )

        def job(report, cancelled, token, ui):
            from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

            with session.acquire(
                ui, "TDLib Directory Message", config=config, factory=TDJsonClient,
            ) as client:
                if not session.wait_until_ready(token):
                    raise TocCancelled("已取消获取已有目录")
                _prepare_history_source(client, target)
                rate_opts = _rate_limit_options(config)
                return fetch_existing_toc_messages(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    int(target["chat_id"]), topic_id=topic_id,
                    cancelled=cancelled, progress=report,
                    scan_interval=rate_opts["scan_interval"],
                    max_rate_wait=rate_opts["max_rate_wait"],
                )

        self._toc_start("fetch_existing", job, pause_queue=False)

    def _toc_send(self):
        if not self._toc_can_start("send"):
            return
        page = self.toc_page
        document = page.document
        if document is None or document.is_empty:
            page.set_send_notice("请先提取目录并勾选至少一个条目。")
            return
        dest, _names = page.effective_dest()
        if dest is None:
            page.set_send_notice("请先选择发送目标。")
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "发送目录消息前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        preferences = self.nav_sidebar.preferences
        updating = page.publish_mode() == "update"
        update_ids: list[int] = []
        if updating:
            try:
                update_ids = page.update_message_ids()
            except ValueError as exc:
                page.set_send_notice(str(exc))
                return
            if len(document.pages) > len(update_ids):
                page.set_send_notice(
                    f"当前目录需要 {len(document.pages)} 条消息，但只提供了 {len(update_ids)} 个消息 ID；"
                    "请补全消息 ID 或改用“发送新目录”。"
                )
                return
        preview = document.pages[0].text
        if len(preview) > 520:
            preview = preview[:520].rstrip() + "…"
        target_line = preferences.format_target_summary(dest) + f"（Chat ID {dest['chat_id']}"
        target_line += f" · Topic {dest['forum_topic_id']}）" if dest.get("forum_topic_id") else "）"
        action = "原地更新" if updating else "向以下目标发送"
        detail = "\n".join([
            f"将{action} {len(document.pages)} 条目录消息（共 {document.total_entries} 个条目）：",
            f"目标：{target_line}",
            *( [f"更新的消息 ID：{', '.join(str(value) for value in update_ids)}"] if updating else [] ),
            "",
            "首条消息预览：",
            preview,
            "",
            "更新现有目录不会新建消息，且以当前预览覆盖原目录内容。是否继续？"
            if updating else "发送后无法撤回。是否继续？",
        ])
        answer = QMessageBox.question(
            self, "确认更新目录消息" if updating else "确认发送目录消息", detail,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes or not self._toc_can_start("send"):
            return
        document = page.document
        dest, _names = page.effective_dest()
        if document is None or document.is_empty or dest is None:
            page.set_send_notice("目录内容或发送目标已变化，请重新核对后再发送。")
            return
        session = self.telegram_session
        target = dict(dest)

        def job(report, cancelled, token, ui):
            from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

            with session.acquire(
                ui, "TDLib Directory Message", config=config, factory=TDJsonClient,
            ) as client:
                if not session.wait_until_ready(token):
                    raise TocCancelled("已取消" + ("更新" if updating else "发送"))
                if updating:
                    return update_toc_document(
                        client, document, target=target, message_ids=update_ids,
                        cancelled=cancelled, progress=report,
                    )
                return send_toc_document(
                    client, document, target=target, cancelled=cancelled, progress=report,
                )

        self._toc_start("send", job, pause_queue=True)

    @Slot(object)
    def _toc_completed(self, result):
        operation = self._toc_operation
        self._toc_release()
        if operation == "extract":
            extraction = result
            self.toc_page.apply_extract_result(extraction)
            summary = f"已提取 {extraction.count} 组目录条目"
            if extraction.warnings:
                summary += f"（{extraction.warnings[0]}）"
            self.statusBar().showMessage(summary)
            write_app_log("INFO", summary, source="toc/extract")
            return
        if operation == "fetch_existing":
            messages = result if isinstance(result, list) else []
            if not messages:
                self.statusBar().showMessage("目标聊天中未找到已有目录消息")
                self.toc_page.set_send_notice("未在该目标中找到可更新的目录消息。")
                QMessageBox.information(
                    self, "获取已有目录", "未在该目标中找到可更新的目录消息。"
                )
                return
            document = self.toc_page.document
            need = len(document.pages) if document is not None else 1
            dialog = ExistingTocDialog(messages, required=need, parent=self)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            selected = dialog.selected_ids() if accepted else []
            dialog.deleteLater()
            if selected:
                self.toc_page.update_ids_edit.setText(", ".join(str(value) for value in selected))
                self.toc_page.set_send_notice(f"已选择 {len(selected)} 条已有目录消息用于更新")
                self.statusBar().showMessage(f"已选择 {len(selected)} 条已有目录消息用于更新")
            return
        if not isinstance(result, dict):
            return
        self.toc_page.apply_send_result(result)
        links = [str(link) for link in (result.get("links") or []) if link]
        count = len(result.get("message_ids") or ())
        updated = bool(result.get("updated"))
        summary = f"{'已更新' if updated else '已发送'} {count} 条目录消息"
        self.statusBar().showMessage(summary + (f" · {links[0]}" if links else ""))
        write_app_log("INFO", summary, source="toc/update" if updated else "toc/send")
        if isinstance(result.get("target"), dict):
            self.nav_sidebar.preferences.remember_target(result["target"])
        if updated:
            self.toc_page.save_update_message_ids(result.get("message_ids") or [])
        lines = [summary + "。"]
        if links:
            lines.extend(["", "消息链接：", *dict.fromkeys(links)])
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("目录消息已更新" if updated else "目录消息已发送")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("\n".join(lines))
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.exec()

    @Slot(str)
    def _toc_failed(self, message):
        operation = self._toc_operation
        self._toc_release()
        title = (
            "提取目录失败" if operation == "extract"
            else "获取已有目录失败" if operation == "fetch_existing"
            else "发送目录消息失败"
        )
        if operation == "extract":
            self.toc_page.set_extract_notice(f"提取失败：{message}")
        else:
            self.toc_page.set_send_notice(f"{'获取' if operation == 'fetch_existing' else '发送'}失败：{message}")
        self.statusBar().showMessage(f"{title}：{message}")
        write_app_log("ERROR", f"{title}：{message}", source="toc")
        if operation != "fetch_existing":
            QMessageBox.warning(self, title, _source_error_message(message))

    @Slot(object)
    def _toc_cancelled(self, info):
        operation = self._toc_operation
        self._toc_release()
        info = info if isinstance(info, dict) else {}
        sent = info.get("sent") if isinstance(info.get("sent"), list) else []
        message = str(info.get("message") or "已取消")
        if operation == "send":
            if sent:
                links = [
                    str(item.get("link") or "") for item in sent if isinstance(item, dict)
                ]
                links = [link for link in links if link]
                self.toc_page.set_send_notice(f"已停止发送：已确认 {len(sent)} 条，其余未发送。")
                body = f"已停止发送：已确认 {len(sent)} 条目录消息，其余未发送。"
                if links:
                    body += "\n\n已确认的消息链接：\n" + "\n".join(dict.fromkeys(links))
                body += "\n\n未确认的消息请先到目标聊天核对，避免重复发送。"
                QMessageBox.information(self, "已停止发送目录消息", body)
            else:
                self.toc_page.set_send_notice("已停止发送：请先到目标聊天核对是否有消息发出。")
        else:
            self.toc_page.set_extract_notice("已取消提取目录。")
        self.statusBar().showMessage(message)

    # -- online title editing (editMessageCaption) ----------------------
    def _refresh_title_sources(self):
        if self._title_worker is not None:
            return
        self.title_page.set_source_choices(self._toc_source_choices())

    def _title_pick_source(self, mode: str = "all"):
        if self._title_worker is not None or self._toc_worker is not None:
            self.statusBar().showMessage("目录消息或标题编辑任务正在处理中，请稍候或先停止")
            return
        if mode not in {"all", "channel", "forum_topic"}:
            return
        selection = self._pick_target(source_mode=True)
        if not selection:
            return
        target, names = selection
        self._remember_picked_target(self.nav_sidebar.preferences, target, names)
        self.title_page.set_source_target(target, names)
        self.statusBar().showMessage("已选择标题编辑来源：" + self.title_page._source_label())

    # -- media download -------------------------------------------------
    def _download_can_start(self) -> bool:
        if self._download_worker is not None:
            self.statusBar().showMessage("媒体下载任务正在运行，请稍候或先停止")
            return False
        if self._toc_worker is not None or self._title_worker is not None:
            self.statusBar().showMessage("目录消息或标题编辑任务正在处理中，请稍候或先停止")
            return False
        if self._forward_worker is not None:
            self.statusBar().showMessage("消息转发任务正在运行，请稍候或先停止")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束后再下载媒体")
            return False
        return True

    def _download_pause_queue(self) -> bool:
        if self.queue.store.paused:
            self._download_resume_queue = False
            return True
        if not self.queue.set_paused(True):
            self.statusBar().showMessage("无法暂停上传队列，请稍后再下载媒体")
            return False
        self._download_resume_queue = True
        return True

    def _download_start(self, operation: str, job, *, pause_queue: bool = True):
        if pause_queue and not self._download_pause_queue():
            return
        bridge = AuthBridge()
        ui = GuiConsoleUI(bridge, "download")
        worker = DownloadWorker(job, ui=ui, parent=self)
        worker.bridge = bridge
        bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_download_auth(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        self._bind_qr_signals(bridge, ui)
        worker.progress.connect(
            lambda text, w=worker: self.download_page.set_worker_progress(text) if self._download_worker is w else None,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.item_progress.connect(
            lambda info, w=worker: self.download_page.set_item_progress(info) if self._download_worker is w else None,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.completed.connect(self._download_completed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._download_failed, Qt.ConnectionType.QueuedConnection)
        worker.cancelled.connect(self._download_cancelled, Qt.ConnectionType.QueuedConnection)
        worker.paused.connect(self._download_paused, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        self._download_worker = worker
        self._download_operation = operation
        self.download_page.set_busy(True, operation)
        self.download_page.set_status(
            "正在读取媒体列表…" if operation == "scan" else "正在下载所选媒体…"
        )
        bind = getattr(job, "bind_worker", None)
        if callable(bind):
            bind(worker)
        worker.start()
        return worker

    def _download_pause(self):
        worker = self._download_worker
        if worker is None:
            return
        worker.request_pause()
        self.download_page.set_worker_progress("正在暂停并保存进度…")

    def _download_stop(self):
        worker = self._download_worker
        if worker is None:
            return
        worker.request_stop()
        self.download_page.set_worker_progress("正在停止…")

    def _download_release(self):
        self._download_worker = None
        self._download_operation = ""
        self.download_page.set_busy(False)
        if self._download_resume_queue:
            self._download_resume_queue = False
            self.queue.set_paused(False)
        if self._close_after_download:
            self._close_after_download = False
            QTimer.singleShot(0, self.close)

    def _show_download_auth(self, worker, prompt: str, password: bool):
        if worker not in (self._download_worker, self._forward_worker) or worker.bridge is None:
            return
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, "Telegram 登录", prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.bridge.answer(value)
        else:
            worker.bridge.answer("")
            worker.request_stop()

    def _download_scan(self):
        if not self._download_can_start():
            return
        target = self.message_manager.source_combo.currentData()
        if not isinstance(target, dict) or not target.get("chat_id"):
            self.download_page.set_status("请先选择来源频道或超级群。")
            return
        types = self.download_page.selected_types()
        if not types:
            self.download_page.set_status("请至少选择一种媒体类型。")
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "读取媒体列表前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        from ..telegram.media_download import (
            download_items, fetch_raw_media_messages, is_protected_chat,
            prune_stale_checkpoints, prune_stale_temp_files, source_folder_name,
        )
        from ..telegram.tdlib_common import TDJsonClient

        stale_count, stale_bytes = prune_stale_temp_files(DATA_DIR / "telegram" / "files")
        if stale_count:
            self.download_page.set_status(
                f"已清理 {stale_count} 个过期下载临时文件，释放 {_fmt_size(stale_bytes)}。"
            )
        checkpoint_count, checkpoint_bytes = prune_stale_checkpoints(DATA_DIR / "telegram" / "files")
        if checkpoint_count:
            self.download_page.set_status(
                f"已清理 {checkpoint_count} 个过期断点文件，释放 {_fmt_size(checkpoint_bytes)}。"
            )
        session = self.telegram_session
        target = dict(target)
        topic_id = int(target.get("forum_topic_id") or 0) if target.get("target_mode") == "forum_topic" else 0
        scope = self.message_manager.scan_bar.scope()
        rate_opts = _rate_limit_options(config)

        def job(report, cancelled, token, ui):
            with session.acquire(ui, "TDLib Media Download", config=config, factory=TDJsonClient) as client:
                if not session.wait_until_ready(token):
                    raise DownloadCancelled("已取消读取")
                chat, names = _prepare_history_source(client, target)
                protected = is_protected_chat(chat)
                source_label = source_folder_name(target, names)
                report(
                    f"来源：{source_label}，正在读取媒体列表…（受保护内容：优先复用本地缓存）"
                    if protected else f"来源：{source_label}，正在读取媒体列表…"
                )
                raw, scanned = fetch_raw_media_messages(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    int(target["chat_id"]), topic_id=topic_id, scope=scope, content_types=types,
                    cancelled=cancelled, progress=report,
                    scan_interval=rate_opts["scan_interval"], max_rate_wait=rate_opts["max_rate_wait"],
                )
                return {
                    "items": download_items(raw, content_types=types), "scanned": scanned,
                    "protected": protected, "source_label": source_label,
                }

        self._download_start("scan", job)

    def _download_start_job(self):
        if not self._download_can_start():
            return
        items = self.download_page.selected_items()
        if not items:
            self.download_page.set_status("请先读取媒体列表并勾选要下载的文件。")
            return
        options = self.download_page.download_options()
        directory = Path(str(options.directory))
        if not directory.is_absolute():
            directory = DATA_DIR / directory
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建保存目录", f"{directory}\n{exc}")
            return
        options = DownloadOptions(
            directory=directory, by_album=options.by_album, by_source=options.by_source,
            source_label=options.source_label, protected_content=options.protected_content,
            cache_dir=options.cache_dir, resume_dir=options.resume_dir,
            skip_existing=options.skip_existing,
            max_concurrent=options.max_concurrent, content_types=options.content_types,
            max_rate_wait=options.max_rate_wait,
        )
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(self, "需要 Telegram 配置", "下载媒体前，请先登录 Telegram。")
            return
        from ..telegram.media_download import download_media
        from ..telegram.tdlib_common import TDJsonClient

        session = self.telegram_session
        worker_ref: list[Any] = []

        def job(report, cancelled, token, ui):
            with session.acquire(ui, "TDLib Media Download", config=config, factory=TDJsonClient) as client:
                if not session.wait_until_ready(token):
                    raise DownloadCancelled("已取消下载")
                worker = worker_ref[0] if worker_ref else None
                return download_media(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    items, options=options, cancelled=cancelled, progress=report,
                    paused=(lambda: bool(worker is not None and worker.pause_event.is_set()))
                    if worker is not None else None,
                    item_progress=(lambda info: worker.item_progress.emit(info))
                    if worker is not None else None,
                    update_registry=client,
                )

        job.bind_worker = lambda worker: worker_ref.append(worker)
        self._download_start("download", job)

    @Slot(object)
    def _download_completed(self, result):
        operation = self._download_operation
        self._download_release()
        if operation == "scan":
            items = result.get("items", []) if isinstance(result, dict) else []
            scanned = result.get("scanned", 0) if isinstance(result, dict) else 0
            self.download_page.set_source_info(
                protected=bool(result.get("protected")) if isinstance(result, dict) else False,
                source_label=str(result.get("source_label") or "") if isinstance(result, dict) else "",
            )
            self.download_page.set_items(items, scanned=scanned)
            summary = f"已读取 {len(items)} 个可下载媒体文件"
            self.download_page.set_status(summary)
            return
        summary = self.download_page.set_result(result)
        failed = getattr(result, "failed", []) or []
        if failed and not self._close_after_download:
            details = "\n".join(
                f"消息 {item.get('message_id')} · {item.get('name') or '（无文件名）'}：{item.get('error')}"
                for item in failed
            )
            dialog = TitleApplyResultDialog(
                self, title="媒体下载结果", summary=summary, details=details,
                hint="失败文件可在列表中重新勾选后再次下载；已存在且大小一致的文件会自动跳过。",
            )
            dialog.exec()
            dialog.deleteLater()

    @Slot(str)
    def _download_failed(self, message: str):
        closing = self._close_after_download
        self._download_release()
        self.download_page.set_status(f"下载失败：{_source_error_message(message)}")
        if not closing:
            QMessageBox.warning(self, "媒体下载失败", _source_error_message(message))

    @Slot(object)
    def _download_cancelled(self, result):
        self._download_release()
        message = str((result or {}).get("message") or "已取消")
        self.download_page.set_status(message)

    @Slot(object)
    def _download_paused(self, result):
        self._download_release()
        message = "已暂停下载，进度已保留；点击「开始下载」可从断点继续。"
        self.download_page.set_paused(message)

    # -- message forward ------------------------------------------------
    def _forward_can_start(self) -> bool:
        if self._forward_worker is not None:
            self.statusBar().showMessage("消息转发任务正在运行，请稍候或先停止")
            return False
        if self._download_worker is not None:
            self.statusBar().showMessage("媒体下载任务正在运行，请稍候或先停止")
            return False
        if self._toc_worker is not None or self._title_worker is not None:
            self.statusBar().showMessage("目录消息或标题编辑任务正在处理中，请稍候或先停止")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束后再转发消息")
            return False
        return True

    def _forward_pause_queue(self) -> bool:
        if self.queue.store.paused:
            self._forward_resume_queue = False
            return True
        if not self.queue.set_paused(True):
            self.statusBar().showMessage("无法暂停上传队列，请稍后再转发消息")
            return False
        self._forward_resume_queue = True
        return True

    def _forward_start(self, operation: str, job, *, pause_queue: bool = True):
        if pause_queue and not self._forward_pause_queue():
            return
        bridge = AuthBridge()
        ui = GuiConsoleUI(bridge, "forward")
        worker = ForwardWorker(job, ui=ui, parent=self)
        worker.bridge = bridge
        bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_download_auth(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        self._bind_qr_signals(bridge, ui)
        worker.progress.connect(
            lambda text, w=worker: self.forward_page.set_worker_progress(text) if self._forward_worker is w else None,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.completed.connect(self._forward_completed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._forward_failed, Qt.ConnectionType.QueuedConnection)
        worker.cancelled.connect(self._forward_cancelled, Qt.ConnectionType.QueuedConnection)
        worker.paused.connect(self._forward_paused, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        self._forward_worker = worker
        self._forward_operation = operation
        self.forward_page.set_busy(True, operation)
        self.statusBar().showMessage(
            "正在读取消息列表…" if operation == "scan"
            else "正在合并转发…" if operation == "merge"
            else "正在转发所选消息…"
        )
        worker.start()

    def _forward_pause(self):
        worker = self._forward_worker
        if worker is None:
            return
        worker.request_pause()
        self.forward_page.set_worker_progress("当前批次完成后暂停…")
        self.statusBar().showMessage("正在当前批次完成后暂停，已转发进度会保留…")

    def _forward_stop(self):
        worker = self._forward_worker
        if worker is None:
            return
        worker.request_stop()
        self.forward_page.set_worker_progress("正在停止…")
        self.statusBar().showMessage("正在停止消息转发任务…")

    @Slot(object)
    def _forward_paused(self, result):
        hint = self._forward_progress_hint()
        self._forward_release()
        message = str((result or {}).get("message") or "已暂停转发")
        full = f"{message}。{hint}" if hint else message
        self.forward_page.set_paused(full)
        self.statusBar().showMessage(full)

    def _forward_progress_hint(self) -> str:
        key = getattr(self, "_forward_progress_key", None)
        if not key:
            return ""
        from ..telegram.forward_progress import ForwardProgressStore  # noqa: PLC0415

        progress = ForwardProgressStore().load(key)
        if progress is None or not progress.forwarded:
            return ""
        sent = len(progress.forwarded)
        left = progress.remaining
        return (
            f"已保存转发进度：已送达 {sent} 条，剩余 {left} 条；"
            "点击「继续转发」将从断点接着发（右键「开始转发」可放弃进度）"
        )

    def _forward_reset_progress(self):
        from ..telegram.forward_progress import ForwardProgressStore  # noqa: PLC0415

        if self._forward_worker is not None:
            QMessageBox.warning(self, "任务运行中", "请先停止转发任务再放弃进度。")
            return
        store = ForwardProgressStore()
        progress = store.latest()
        reply = QMessageBox.question(
            self, "放弃转发进度",
            "将清除未完成的转发进度，下次转发会重新发送全部勾选消息（可能造成重复）。确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        store.clear_all()
        self.forward_page.set_busy(False)
        self.forward_page.set_status("已放弃转发进度，下次转发将全部重新发送。")
        self.statusBar().showMessage("已放弃转发进度。")

    def _forward_release(self):
        self._forward_worker = None
        self._forward_operation = ""
        self._forward_progress_key = ""
        self.forward_page.set_busy(False)
        if self._forward_resume_queue:
            self._forward_resume_queue = False
            self.queue.set_paused(False)
        if self._close_after_forward:
            self._close_after_forward = False
            QTimer.singleShot(0, self.close)

    def _forward_scan(self):
        if not self._forward_can_start():
            return
        target = self.message_manager.source_combo.currentData()
        if not isinstance(target, dict) or not target.get("chat_id"):
            self.forward_page.set_status("请先选择来源频道或超级群。")
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "读取消息列表前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        from ..telegram.forward_checkpoint import ForwardCheckpointStore
        from ..telegram.media_download import is_protected_chat, source_folder_name
        from ..telegram.message_forward import fetch_raw_messages, forward_items
        from ..telegram.tdlib_common import TDJsonClient

        session = self.telegram_session
        target = dict(target)
        topic_id = int(target.get("forum_topic_id") or 0) if target.get("target_mode") == "forum_topic" else 0
        scope = self.message_manager.scan_bar.scope()
        rate_opts = _rate_limit_options(config)
        checkpoint_store = ForwardCheckpointStore()
        checkpoint = checkpoint_store.load(
            chat_id=int(target["chat_id"]), topic_id=topic_id, scope=scope,
        )
        if checkpoint is None:
            if checkpoint_store.load() is not None:
                checkpoint_store.clear()
            self.message_manager.set_forward_checkpoint_seen(0)
        else:
            self.message_manager.set_forward_checkpoint_seen(checkpoint.raw_seen)

        def _persist_checkpoint(snapshot):
            try:
                if snapshot is None:
                    checkpoint_store.clear()
                else:
                    checkpoint_store.save(snapshot)
            except OSError:
                # Checkpoints are a resume convenience; never fail a scan for them.
                pass

        def job(report, cancelled, token, ui):
            with session.acquire(ui, "TDLib Message Forward", config=config, factory=TDJsonClient) as client:
                if not session.wait_until_ready(token):
                    raise ForwardCancelled("已取消读取")
                chat, names = _prepare_history_source(client, target)
                source_label = source_folder_name(target, names)
                protected = is_protected_chat(chat)
                head = (
                    f"来源：{source_label}，从断点继续读取（已扫描 {checkpoint.raw_seen} 条）…"
                    if checkpoint is not None else f"来源：{source_label}，正在读取消息列表…"
                )
                report(head + ("（受保护内容：可能禁止转发或复制）" if protected else ""))
                raw, scanned = fetch_raw_messages(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    int(target["chat_id"]), topic_id=topic_id, scope=scope,
                    cancelled=cancelled, progress=report,
                    scan_interval=rate_opts["scan_interval"], max_rate_wait=rate_opts["max_rate_wait"],
                    checkpoint=checkpoint, on_checkpoint=_persist_checkpoint,
                )
                return {
                    "items": forward_items(raw, protected=protected),
                    "scanned": scanned, "raw": raw,
                    "protected": protected or any(
                        isinstance(entry, Mapping) and entry.get("has_protected_content") is True
                        for entry in raw
                    ),
                    "source_label": source_label,
                }

        self._forward_start("scan", job)

    def _forward_start_job(self):
        if not self._forward_can_start():
            return
        items = self.forward_page.selected_items()
        if not items:
            self.forward_page.set_status("请先读取消息列表并勾选要转发的消息。")
            return
        dest = self.forward_page.target()
        if not dest or not dest.get("chat_id"):
            self.forward_page.set_status("请先点击「选择目标…」设置转发目标。")
            return
        source = self.message_manager.source_combo.currentData()
        if not isinstance(source, dict) or not source.get("chat_id"):
            self.forward_page.set_status("请先选择来源频道或超级群。")
            return
        options = self.forward_page.forward_options()
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(self, "需要 Telegram 配置", "转发消息前，请先登录 Telegram。")
            return
        from ..telegram.forward_progress import ForwardProgress, ForwardProgressStore, progress_key
        from ..telegram.message_forward import forward_messages
        from ..telegram.tdlib_common import TDJsonClient

        session = self.telegram_session
        from_chat_id = int(source["chat_id"])
        from_topic_id = int(source.get("forum_topic_id") or 0) if source.get("target_mode") == "forum_topic" else 0
        to_chat_id = int(dest["chat_id"])
        to_topic_id = int(dest.get("forum_topic_id") or 0) if dest.get("target_mode") == "forum_topic" else 0
        dest = dict(dest)
        source = dict(source)
        message_ids = [int(item.message_id) for item in items]
        key = progress_key(
            from_chat_id, from_topic_id, to_chat_id, to_topic_id,
            message_ids, options.mode,
        )
        store = ForwardProgressStore()
        progress = store.load(key)
        if progress is None:
            progress = ForwardProgress(
                key=key, from_chat_id=from_chat_id, from_topic_id=from_topic_id,
                to_chat_id=to_chat_id, to_topic_id=to_topic_id,
                message_ids=message_ids, mode=options.mode,
            )
        elif progress.remaining == 0:
            store.clear(key)
            progress = None
        self._forward_progress_key = key

        def _paused():
            worker = getattr(self, "_forward_worker", None)
            return bool(worker is not None and worker.pause_event.is_set())

        def _save_delivered(ids):
            progress.forwarded.update(int(mid) for mid in ids)
            try:
                store.save(progress)
            except OSError:
                pass

        def job(report, cancelled, token, ui):
            with session.acquire(ui, "TDLib Message Forward", config=config, factory=TDJsonClient) as client:
                if not session.wait_until_ready(token):
                    raise ForwardCancelled("已取消转发")
                _prepare_history_source(client, source)
                _prepare_history_source(client, dest)
                return forward_messages(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    items, from_chat_id=from_chat_id, to_chat_id=to_chat_id,
                    to_topic_id=to_topic_id, options=options,
                    cancelled=cancelled, progress=report,
                    already_forwarded=progress.forwarded if progress is not None else (),
                    on_batch_done=_save_delivered,
                    pause=_paused,
                )

        self._forward_start("forward", job)

    def _merge_start_job(self):
        if not self._forward_can_start():
            return
        items = self.forward_page.selected_items()
        mergeable, batches = self.forward_page.merge_stats()
        if mergeable < 2:
            self.forward_page.set_status("请至少勾选 2 条单条照片/视频再合并为 Album。")
            return
        dest = self.forward_page.target()
        if not dest or not dest.get("chat_id"):
            self.forward_page.set_status("请先点击「选择目标…」设置发送目标。")
            return
        source = self.message_manager.source_combo.currentData()
        if not isinstance(source, dict) or not source.get("chat_id"):
            self.forward_page.set_status("请先选择来源频道或超级群。")
            return
        raw_messages = self.forward_page.raw_messages_for(items)
        if len(raw_messages) < mergeable:
            self.forward_page.set_status("缺少原始消息数据，请重新读取消息列表后再合并。")
            return
        options = self.forward_page.merge_options()
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(self, "需要 Telegram 配置", "合并发送前，请先登录 Telegram。")
            return
        delete_text = (
            f"\n\n注意：将删除这 {mergeable} 条原消息，删除后不可恢复（需管理员删除权限）。"
            if options.delete_source else "\n\n原消息将保留。"
        )
        reply = QMessageBox.question(
            self, "合并转发",
            f"将把勾选的 {mergeable} 条照片/视频按每条 {options.album_size} 个媒体合并为 {batches} 个相册发送到：\n"
            f"{self.forward_page.target_label.text()}{delete_text}\n\n确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        from ..telegram.album_merge import MergeCancelled, merge_to_albums
        from ..telegram.tdlib_common import TDJsonClient

        session = self.telegram_session
        source = dict(source)
        dest = dict(dest)
        to_chat_id = int(dest["chat_id"])
        to_topic_id = (
            int(dest.get("forum_topic_id") or 0)
            if dest.get("target_mode") == "forum_topic" else 0
        )

        def job(report, cancelled, token, ui):
            with session.acquire(ui, "TDLib Album Merge", config=config, factory=TDJsonClient) as client:
                if not session.wait_until_ready(token):
                    raise MergeCancelled("已取消合并发送")
                _prepare_history_source(client, source)
                _prepare_history_source(client, dest)
                return merge_to_albums(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    raw_messages, chat_id=to_chat_id, topic_id=to_topic_id,
                    options=options, cancelled=cancelled, progress=report,
                )

        self._forward_start("merge", job)

    @Slot(object)
    def _forward_completed(self, result):
        operation = self._forward_operation
        progress_key_value = getattr(self, "_forward_progress_key", "") if operation == "forward" else ""
        progress_hint = self._forward_progress_hint() if progress_key_value else ""
        self._forward_release()
        if operation == "scan":
            items = result.get("items", []) if isinstance(result, dict) else []
            scanned = result.get("scanned", 0) if isinstance(result, dict) else 0
            raw = result.get("raw", []) if isinstance(result, dict) else []
            protected = bool(result.get("protected")) if isinstance(result, dict) else False
            self._forward_sync_checkpoint_button()
            self.forward_page.set_source_info(
                protected=protected,
                source_label=str(result.get("source_label") or "") if isinstance(result, dict) else "",
            )
            self.forward_page.set_raw_messages(raw)
            self.forward_page.set_items(items, scanned=scanned)
            hint = "（受保护内容：可能禁止转发或复制）" if protected else ""
            self.forward_page.set_status(f"已扫描 {scanned} 条消息，{len(items)} 条可转发消息{hint}")
            self.statusBar().showMessage(f"已读取 {len(items)} 条可转发消息{hint}。")
            return
        if operation == "merge":
            summary = self.forward_page.set_merge_result(result)
            self.statusBar().showMessage(summary)
            failed = (
                list(getattr(result, "failed", []) or [])
                + list(getattr(result, "delete_failed", []) or [])
                + list(getattr(result, "skipped", []) or [])
            )
            if failed and not self._close_after_forward:
                details = "\n".join(
                    f"消息 {item.get('message_id')} · {item.get('summary') or '（无摘要）'}：{item.get('error')}"
                    for item in failed
                )
                dialog = TitleApplyResultDialog(
                    self, title="合并转发结果", summary=summary, details=details,
                    hint="仅照片/视频可合并；受保护内容可能无法通过 file_id 复用。"
                         "删除原消息失败时新相册已发送，可在 Telegram 中手动检查后处理。",
                )
                dialog.exec()
                dialog.deleteLater()
            return
        summary = self.forward_page.set_result(result)
        failed = getattr(result, "failed", []) or []
        uncertain = getattr(result, "uncertain", []) or []
        partial_albums = getattr(result, "partial_albums", []) or []
        has_delivery_risk = bool(uncertain or partial_albums)
        if has_delivery_risk:
            # Never silently auto-close when messages may have arrived only in part.
            self._close_after_forward = False
        if progress_key_value:
            from ..telegram.forward_progress import ForwardProgressStore  # noqa: PLC0415

            if failed:
                if progress_hint:
                    summary += f"。{progress_hint}"
            else:
                ForwardProgressStore().clear(progress_key_value)
        self.statusBar().showMessage(summary)
        if failed and not self._close_after_forward:
            details = "\n".join(
                f"消息 {item.get('message_id')} · {item.get('summary') or '（无摘要）'}：{item.get('error')}"
                for item in failed
            )
            hint = (
                "受保护或不允许转发的消息无法发送；其余消息已正常处理，"
                "再次点击「继续转发」会跳过已送达项，只重试失败项。"
            )
            if has_delivery_risk:
                hint = (
                    "注意：存在「结果未确认」或「Album 部分送达」项。这些消息可能已部分或全部到达目标群，"
                    "已加入防重复保护——直接点「继续转发」不会重发它们。请先到目标聊天核对实际收到的内容；"
                    "确认需要整体重发时，再右键「开始转发」放弃进度（会重新发送全部勾选消息）。"
                )
            dialog = TitleApplyResultDialog(
                self, title="消息转发结果", summary=summary, details=details,
                hint=hint,
            )
            dialog.exec()
            dialog.deleteLater()

    def _forward_sync_checkpoint_button(self):
        from ..telegram.forward_checkpoint import ForwardCheckpointStore  # noqa: PLC0415

        checkpoint = ForwardCheckpointStore().load()
        self.message_manager.set_forward_checkpoint_seen(
            checkpoint.raw_seen if checkpoint is not None else 0
        )
        return checkpoint

    @Slot()
    def _forward_reset_checkpoint(self):
        from ..telegram.forward_checkpoint import ForwardCheckpointStore  # noqa: PLC0415

        ForwardCheckpointStore().clear()
        self._forward_sync_checkpoint_button()
        self.forward_page.set_status("已放弃扫描断点，下次读取将从最新消息开始。")
        self.statusBar().showMessage("已放弃转发扫描断点。")

    @Slot(str)
    def _forward_failed(self, message: str):
        closing = self._close_after_forward
        operation = self._forward_operation
        progress_hint = self._forward_progress_hint() if operation == "forward" else ""
        self._forward_release()
        if operation == "scan":
            prefix = "读取消息列表失败"
            title = "读取消息列表失败"
        elif operation == "merge":
            prefix = "合并发送失败"
            title = "合并发送失败"
        else:
            prefix = "转发失败"
            title = "消息转发失败"
        text = _source_error_message(message)
        checkpoint = self._forward_sync_checkpoint_button() if operation == "scan" else None
        if checkpoint is not None:
            text += (
                f"\n\n已保存扫描断点（已扫描 {checkpoint.raw_seen} 条）。"
                "稍后点击「从断点继续读取」即可从中断处续扫，无需从头重扫；"
                "也可右键该按钮放弃断点。"
            )
        if progress_hint:
            text += f"\n\n{progress_hint}"
        self.forward_page.set_status(f"{prefix}：{text}")
        if not closing:
            QMessageBox.warning(self, title, text)

    @Slot(object)
    def _forward_cancelled(self, result):
        operation = self._forward_operation
        progress_hint = self._forward_progress_hint() if operation == "forward" else ""
        self._forward_release()
        message = str((result or {}).get("message") or "已取消")
        checkpoint = self._forward_sync_checkpoint_button() if operation == "scan" else None
        if checkpoint is not None:
            message += f"（已保存扫描断点，已扫描 {checkpoint.raw_seen} 条，可从断点继续读取）"
        elif progress_hint:
            message += f"（{progress_hint}）"
        self.forward_page.set_status(message)
        self.statusBar().showMessage(message)

    def _title_can_start(self, action: str) -> bool:
        if self._title_worker is not None:
            self.statusBar().showMessage("标题编辑任务正在运行，请稍候或先停止")
            return False
        if self._toc_worker is not None:
            self.statusBar().showMessage("目录消息任务正在运行，请稍候或先停止")
            return False
        if self._download_worker is not None:
            self.statusBar().showMessage("媒体下载任务正在运行，请稍候或先停止")
            return False
        if self._forward_worker is not None:
            self.statusBar().showMessage("消息转发任务正在运行，请稍候或先停止")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束后再编辑标题")
            return False
        if self._target_check_worker is not None:
            self.statusBar().showMessage("正在验证目标，请稍候再编辑标题")
            return False
        if self.worker is not None:
            QMessageBox.warning(
                self, "上传任务运行中",
                "请等待上传任务完成或安全停止后，再读取或写回消息标题。",
            )
            return False
        if action == "apply" and self.queue.recovery_busy:
            self.statusBar().showMessage("请等待当前队列检查结束后再写回标题")
            return False
        return True

    def _title_pause_queue(self) -> bool:
        if self.queue.store.paused:
            self._title_resume_queue = False
            return True
        if not self.queue.set_paused(True):
            self.statusBar().showMessage("无法暂停上传队列，请稍后再编辑标题")
            return False
        self._title_resume_queue = True
        return True

    def _title_start(self, operation: str, job, *, pause_queue: bool):
        if pause_queue and not self._title_pause_queue():
            return
        bridge = AuthBridge()
        ui = GuiConsoleUI(bridge, "title")
        worker = TitleWorker(job, ui=ui, parent=self)
        worker.bridge = bridge
        bridge.requested.connect(
            lambda prompt, password, w=worker: self._show_title_auth(w, prompt, password),
            Qt.ConnectionType.QueuedConnection,
        )
        self._bind_qr_signals(bridge, ui)
        worker.progress.connect(
            lambda text, w=worker: self.title_page.set_worker_progress(text) if self._title_worker is w else None,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.completed.connect(self._title_completed, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(self._title_failed, Qt.ConnectionType.QueuedConnection)
        worker.cancelled.connect(self._title_cancelled, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        self._title_worker = worker
        self._title_operation = operation
        self.title_page.set_busy(True, operation)
        self.statusBar().showMessage(
            "正在读取媒体消息并生成标题…" if operation == "extract" else "正在写回 Telegram 标题…"
        )
        worker.start()

    def _title_stop(self):
        worker = self._title_worker
        if worker is None:
            return
        worker.request_stop()
        self.title_page.set_worker_progress("正在停止…")
        self.statusBar().showMessage("正在停止标题编辑任务…")

    def _title_release(self):
        self._title_worker = None
        self._title_operation = ""
        self._title_revert_ids: list[str] | None = None
        self.title_page.set_busy(False)
        if self._title_resume_queue:
            self._title_resume_queue = False
            self.queue.set_paused(False)
        if self._close_after_title:
            self._close_after_title = False
            QTimer.singleShot(0, self.close)

    def _show_title_auth(self, worker, prompt: str, password: bool):
        if self._title_worker is not worker or worker.bridge is None:
            return
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, "Telegram 登录", prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.bridge.answer(value)
        else:
            worker.bridge.answer("")
            worker.request_stop()

    def _title_extract(self):
        if not self._title_can_start("extract"):
            return
        page = self.title_page
        target = page.source_selected()
        if target is None:
            page.set_extract_notice("请先选择来源频道或超级群。")
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "读取频道/话题媒体标题前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        session = self.telegram_session
        topic_id = int(target.get("forum_topic_id") or 0) if target.get("target_mode") == "forum_topic" else 0
        limit = page.current_limit()
        scope = page.scan_scope()
        options = page.title_options()
        chat_id = int(target["chat_id"])

        def job(report, cancelled, token, ui):
            from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

            with session.acquire(
                ui, "TDLib Title Editor", config=config, factory=TDJsonClient,
            ) as client:
                if not session.wait_until_ready(token):
                    raise TitleCancelled("已取消读取")
                _prepare_history_source(client, target)
                report("已连接 Telegram，正在读取媒体消息…")
                rate_opts = _rate_limit_options(config)
                return extract_title_history(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    chat_id, target=target, topic_id=topic_id, limit=limit,
                    scope=scope, options=options, cancelled=cancelled, progress=report,
                    scan_interval=rate_opts["scan_interval"],
                    max_rate_wait=rate_opts["max_rate_wait"],
                )

        self._title_start("extract", job, pause_queue=True)

    def _title_apply(self):
        if not self._title_can_start("apply"):
            return
        page = self.title_page
        target = page.source_selected()
        if target is None:
            page.set_apply_notice("请先选择来源频道或超级群。")
            return
        groups = page.selected_groups()
        if not groups:
            page.set_apply_notice("请先勾选至少一个标题有变化的媒体组。")
            return
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "写回消息标题前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        options = page.title_options()
        dialog = TitleApplyDialog(
            self, groups=groups, prefix=options.prefix, caption_limit=page.caption_limit,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            page.set_apply_notice("已取消写回，可在预览窗口修改标题后重试。")
            return
        groups = dialog.checked_groups()
        target = page.source_selected()
        if not groups or target is None:
            page.set_apply_notice("预览后没有需要写回的标题，已取消。")
            return
        if not self._title_can_start("apply"):
            return
        self._title_start_apply_job(target, groups, config)

    def _title_start_apply_job(self, target, groups, config=None):
        config = config if config is not None else config_service.get_config()
        chat_id = int(target["chat_id"])
        session = self.telegram_session

        def job(report, cancelled, token, ui):
            from ..telegram.tdlib_common import TDJsonClient  # noqa: PLC0415

            with session.acquire(
                ui, "TDLib Title Editor", config=config, factory=TDJsonClient,
            ) as client:
                if not session.wait_until_ready(token):
                    raise TitleCancelled("已取消写回")
                options = self.title_page.title_options()
                rate_opts = _rate_limit_options(config)
                return apply_title_edits(
                    lambda query: client.request_target_info(query, cancelled=cancelled),
                    chat_id, groups, cancelled=cancelled, progress=report,
                    heading_styles=self.title_page.group_style_row.styles(),
                    filename_styles=self.title_page.filename_style_row.styles(),
                    include_filenames=options.include_filenames,
                    numbered=options.numbered,
                    keep_original_caption=options.keep_original_caption,
                    edit_interval=rate_opts["edit_interval"],
                    max_rate_wait=rate_opts["max_rate_wait"],
                )

        self._title_start("apply", job, pause_queue=True)

    def _open_metadata_dialog(self):
        """Open the on-demand EXIF / container metadata inspector."""
        dialog = MetadataDialog(self)
        dialog.exec()

    def _title_history(self):
        """Open local caption edit history and allow rolling back selected entries."""
        store = TitleHistoryStore()
        entries = store.load()
        dialog = TitleHistoryDialog(self, entries=entries)
        dialog.revert_requested.connect(self._title_revert)
        dialog.exec()

    def _title_revert(self, entries):
        groups = revert_groups(entries)
        if not groups:
            return
        chat_ids = {int(entry.chat_id) for entry in entries if entry.chat_id < 0}
        if len(chat_ids) != 1:
            QMessageBox.warning(self, "无法回退", "所选历史记录来自不同目标，请逐条回退。")
            return
        chat_id = chat_ids.pop()
        target = next((dict(entry.target) for entry in entries if entry.target), {"chat_id": chat_id})
        config = config_service.get_config()
        if not has_telegram_credentials(config):
            QMessageBox.warning(
                self, "需要 Telegram 配置",
                "回退标题前，请先在设置中填写 Telegram API ID 和 API Hash 并登录。",
            )
            return
        if not self._title_can_start("apply"):
            return
        ids = [entry.id for entry in entries]
        self._title_revert_ids = ids
        self._title_start_apply_job({"chat_id": chat_id, **target}, groups, config)

    @Slot(object)
    def _title_completed(self, result):
        operation = self._title_operation
        self._title_release()
        if operation == "extract":
            extraction = result
            self.title_page.apply_extraction(extraction)
            summary = f"已读取 {extraction.scanned} 条媒体消息，生成 {extraction.count} 个媒体组标题"
            if extraction.warnings:
                summary += f"（{extraction.warnings[0]}）"
            self.statusBar().showMessage(summary)
            write_app_log("INFO", summary, source="titles/extract")
            return
        if not isinstance(result, dict):
            return
        self.title_page.apply_result(result)
        summary = summarize_edit_result(result)
        self.statusBar().showMessage(summary)
        write_app_log("INFO", summary, source="titles/apply")
        lines = [summary + "。"]
        edited = [item for item in (result.get("edited") or ()) if isinstance(item, dict)]
        if edited:
            history = TitleHistoryStore()
            revert_ids = getattr(self, "_title_revert_ids", None)
            if revert_ids:
                done_ids = {int(item.get("message_id") or 0) for item in edited}
                matched = [
                    entry.id for entry in history.load()
                    if entry.id in revert_ids and entry.message_id in done_ids
                ]
                history.mark_reverted(matched)
                self._title_revert_ids = None
            else:
                history.record_result(result, target=self.title_page.source_selected())
            lines.append("")
            lines.append("已更新：")
            for record in edited:
                lines.append(
                    f"· Album {record.get('number')}（消息 {record.get('message_id')}）："
                    f"{_brief_caption(record.get('caption'), 70)}"
                )
        skipped = [item for item in (result.get("skipped") or ()) if isinstance(item, dict)]
        if skipped:
            lines.append("")
            lines.append("已跳过：")
            for record in skipped:
                reason = SKIP_REASON_LABELS.get(str(record.get("reason") or ""), "已跳过")
                detail = f"（{record.get('detail')}）" if record.get("detail") else ""
                lines.append(f"· Album {record.get('number')}：{reason}{detail}")
        failed = [item for item in (result.get("failed") or ()) if isinstance(item, dict)]
        if failed:
            lines.append("")
            lines.append("失败（可重新核对后再次写回）：")
            for record in failed:
                lines.append(f"· Album {record.get('number')}：{record.get('detail') or '未知错误'}")
        limited = sum(
            1 for record in failed
            if isinstance(record, dict) and record.get("reason") == "rate_limited"
        )
        hint = (
            "部分组触发 Telegram 限流，可点「仅重试失败组」；"
            "程序会自动等待要求的时长并从断点继续，可随时停止。"
            if limited else ""
        )
        retry_groups = self.title_page.groups_for_results(failed) if failed else []
        box = TitleApplyResultDialog(
            self,
            title="标题写回结果" if edited else "标题写回完成（没有标题被修改）",
            summary=summary + "。",
            details="\n".join(lines[1:]) if len(lines) > 1 else "",
            can_retry=bool(retry_groups),
            hint=hint,
        )
        box.exec()
        if box.retry and retry_groups:
            target = self.title_page.source_selected() or {"chat_id": result.get("chat_id")}
            if self._title_can_start("apply"):
                self._title_start_apply_job(target, retry_groups, config_service.get_config())

    @Slot(str)
    def _title_failed(self, message):
        operation = self._title_operation
        self._title_release()
        title = "读取媒体标题失败" if operation == "extract" else "写回标题失败"
        if operation == "extract":
            self.title_page.set_extract_notice(f"读取失败：{message}")
        else:
            self.title_page.set_apply_notice(f"写回失败：{message}")
        self.statusBar().showMessage(f"{title}：{message}")
        write_app_log("ERROR", f"{title}：{message}", source="titles")
        QMessageBox.warning(self, title, _source_error_message(message))

    @Slot(object)
    def _title_cancelled(self, info):
        operation = self._title_operation
        self._title_release()
        info = info if isinstance(info, dict) else {}
        message = str(info.get("message") or "已取消")
        result = info.get("result") if isinstance(info.get("result"), dict) else None
        if operation != "apply":
            self.title_page.set_extract_notice("已取消读取媒体标题。")
            self.statusBar().showMessage(message)
            return
        if result is None:
            self.title_page.set_apply_notice("已停止写回标题，尚未处理任何消息。")
            self.statusBar().showMessage(message)
            return
        self.title_page.apply_result(result)
        summary = summarize_edit_result(result)
        self.title_page.set_apply_notice(f"已停止写回：{summary}。")
        self.statusBar().showMessage(f"已停止写回标题：{summary}")
        write_app_log("WARNING", f"已停止写回标题：{summary}", source="titles")
        QMessageBox.information(
            self, "已停止写回标题",
            f"写回已停止：{summary}。\n未处理的媒体组保持原样，可再次核对后继续写回。",
        )

    def _open_messages_tab(self, tab: str):
        def _show():
            self.sidebar.setCurrentRow(self.sidebar_rows["messages"])
            self.message_manager.set_current_tab(tab)
            self._sync_header_page_title()
        return _show

    def _message_manager_history(self):
        """Load local title write-back history into the inline operation table."""
        self.message_manager.set_history_entries(TitleHistoryStore().load())

    def _open_directory_title_settings(self, tab: str = "title"):
        self.sidebar.setCurrentRow(self.sidebar_rows["settings"])
        self.settings_page.open_directory_title_settings(tab)

    def _refresh_upload_profiles(self):
        for page in self.upload_pages.values():
            page._refresh_profile_combo()

    def _on_upload_options_saved(self, kind: str, dirty: dict):
        if not dirty:
            return
        if not self._can_change_configuration():
            return
        error = _write_config_values(dirty)
        if error:
            QMessageBox.warning(self, "保存失败", error)
            return
        self.settings_page.saved_fields = tuple(dirty)
        self.settings_page.upload_panel.load()
        self.settings_page.upload_panel.mark_clean()
        self._on_settings_saved()

    def _open_upload_parameters(self, kind: str = "video"):
        kind = _require_kind(kind)
        if not self._can_change_configuration():
            return
        self.sidebar.setCurrentRow(self.sidebar_rows["settings"])
        self.settings_page.open_upload_parameters(kind)

    def _can_change_configuration(self):
        if self._download_worker is not None:
            self.statusBar().showMessage("媒体下载任务正在运行，请稍候或先停止")
            return False
        if self._forward_worker is not None:
            self.statusBar().showMessage("消息转发任务正在运行，请稍候或先停止")
            return False
        if self._cache_clear_worker is not None:
            self.statusBar().showMessage("请等待缓存清理结束，或先取消清理")
            return False
        if self.scanners:
            QMessageBox.information(self, "正在扫描", "请等待扫描完成或先取消扫描，再修改配置。")
            return False
        return True

    def _invalidate_previews(self):
        for upload_page in self.upload_pages.values():
            upload_page.clear_scan_result()
        self.home.clear_scan()

    def _show_auth_dialog(self, worker, prompt: str, password: bool):
        if self.worker is not worker or worker.ui.safe_stop_requested:
            return
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, "Telegram 登录", prompt, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.ui.auth_bridge.answer(value)
        else:
            worker.ui.auth_bridge.answer("")
            if self.worker is worker:
                worker.request_stop()

    def closeEvent(self, event):
        prefs = getattr(self.nav_sidebar, "preferences", None)
        shell = prefs.get_shell_options() if prefs is not None and hasattr(prefs, "get_shell_options") else {}
        if (
            bool(shell.get("minimize_to_tray", False))
            and not getattr(self, "_tray_quit", False)
            and self.tray is not None
            and self.tray.isVisible()
        ):
            self.hide()
            event.ignore()
            return
        if self._close_after_download:
            event.ignore()
            return
        if self._download_worker is not None:
            self._close_after_download = True
            self._download_worker.request_stop()
            self.statusBar().showMessage("正在停止媒体下载任务后关闭窗口")
            event.ignore()
            return
        if self._close_after_forward:
            event.ignore()
            return
        if self._forward_worker is not None:
            self._close_after_forward = True
            self._forward_worker.request_stop()
            self.statusBar().showMessage("正在停止消息转发任务后关闭窗口")
            event.ignore()
            return
        if self._close_after_title:
            event.ignore()
            return
        if self._title_worker is not None:
            self._close_after_title = True
            self._title_worker.request_stop()
            self.statusBar().showMessage("正在停止标题编辑任务后关闭窗口")
            event.ignore()
            return
        if self._close_after_toc:
            event.ignore()
            return
        if self._toc_worker is not None:
            self._close_after_toc = True
            self._toc_worker.request_stop()
            self.statusBar().showMessage("正在停止目录消息任务后关闭窗口")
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
            self.statusBar().showMessage("正在等待队列检查安全结束后关闭窗口")
            event.ignore()
            return
        cleanup = self._cache_clear_worker
        if cleanup is not None and cleanup.isRunning():
            cleanup.request_stop()
            if not cleanup.wait(1000):
                self.statusBar().showMessage("正在停止缓存清理，请稍后再关闭窗口")
                event.ignore()
                return
        worker = self.worker
        self.queue.closing = True
        if worker is not None and worker.isRunning():
            answer = QMessageBox.question(
                self,
                "任务运行中",
                "上传任务仍在运行。是否等待当前 Album 完成后退出？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.queue.closing = False
                self.queue.schedule()
                event.ignore()
                return
            if self.worker is worker and worker.isRunning():
                self._close_after_upload = True
                self.queue.set_paused(True)
                worker.request_safe_stop()
                self.statusBar().showMessage("正在等待当前 Album 安全停止后退出")
                event.ignore()
                return
        monitor = getattr(self, "login_monitor", None)
        if monitor is not None and monitor.isRunning():
            monitor.stop_monitor()
            if not monitor.wait(3000):
                self.statusBar().showMessage("正在等待登录状态检查结束")
                event.ignore()
                return
        self._stop_login_monitor()
        self.queue.finish_after_wait()
        from ..telegram.tdlib_common import TDJsonClient
        closing_client = TDJsonClient.unclosed_instance()
        try:
            if closing_client is None or self.telegram_session.owns(closing_client):
                self.telegram_session.disconnect()
            else:
                closing_client.close(timeout=0)
        except TimeoutError:
            self.statusBar().showMessage("正在等待 Telegram 安全关闭数据库")
            if not self._close_after_session:
                self._close_after_session = True
                QTimer.singleShot(100, self._retry_close_session)
            event.ignore()
            return
        for scanner in list(self.scanners.values()):
            if scanner.isRunning():
                scanner.request_stop()
                if not scanner.wait(5000):
                    QMessageBox.warning(self, "仍在扫描", "扫描任务尚未结束，请稍候再关闭窗口。")
                    self.queue.closing = False
                    event.ignore()
                    return
        cache_worker = self.settings_page.storage_panel._cache_worker
        if cache_worker is not None and cache_worker.isRunning():
            cache_worker.request_stop()
            if not cache_worker.wait(1000):
                self.statusBar().showMessage("正在停止缓存统计，请稍后再关闭窗口")
                self.queue.closing = False
                event.ignore()
                return
        event.accept()
        # A hidden main window plus a parentless Tool monitor can prevent Qt's
        # automatic lastWindowClosed quit; make tray/monitor exits deterministic.
        self.floating_monitor.hide()
        if self.tray is not None:
            self.tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _retry_close_session(self):
        self._close_after_session = False
        self.close()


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
        write_app_log("WARNING", f"跳过启动清理：{exc}", source="startup")


class _AutoReconcileWorker(QThread):
    """Run read-only Telegram verification off the GUI thread."""

    completed = Signal(object, str)

    def __init__(self, client, records, parent=None):
        super().__init__(parent)
        self._client = client
        self._records = list(records or ())

    def run(self):
        try:
            from ..upload.auto_reconcile import auto_reconcile_all

            results = auto_reconcile_all(self._client, self._records)
            self.completed.emit(results, "")
        except Exception as exc:
            self.completed.emit([], f"{type(exc).__name__}: {exc}")


def main() -> int:
    global cfg, _CONFIG_CREATED
    if not getattr(sys, "frozen", False):
        print(
            "此应用仅支持从发布包运行，请从 GitHub Releases 下载对应平台的程序包。",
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
        error = f"无法初始化数据目录：{DATA_DIR}\n{type(exc).__name__}: {exc}"
        print(error, file=sys.stderr)
        write_app_log("ERROR", error, source="startup")
        QMessageBox.critical(app.activeWindow(), "启动失败", error)
        return 1
    error = config_service.initialize_config()
    if error:
        print(error, file=sys.stderr)
        write_app_log("ERROR", error, source="startup")
        QMessageBox.critical(app.activeWindow(), "配置初始化失败", error)
        return 1
    cfg = config_service.get_config()
    _CONFIG_CREATED = config_service._CONFIG_CREATED
    instance_lock = InstanceLock(DATA_DIR / "app.lock")
    if not instance_lock.acquire():
        QMessageBox.warning(app.activeWindow(), "程序已在运行", "TDLib Media Uploader 已在运行。")
        app.quit()
        return 1
    try:
        write_app_log("INFO", f"启动 TDLib Media Uploader V{APP_VERSION}", source="startup")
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
