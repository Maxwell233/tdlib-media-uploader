# -*- coding: utf-8 -*-
"""Storage paths, log paths, and cache maintenance panel."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...config.paths import (
    DATA_DIR,
    TDLIB_DATABASE_DIR,
    TDLIB_FILES_DIR,
)
from ...core.logging import APP_LOG_PATH, TDLIB_LOG_PATH
from ..components.primitives import RoundedSpinBox
from ..config_service import get_cfg as _cfg
from ..icons import set_themed_icon
from .base import SettingsPanel


class StoragePanel(SettingsPanel):
    """Panel managing storage directories, application logs, and cache maintenance."""

    cancel_cleanup_requested = Signal()
    clear_all_requested = Signal()
    clear_thumb_requested = Signal()
    clear_video_processed_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cache_worker = None
        self._cleaning = False
        self._initial_values = {}

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        # 1. Diagnostic Data & Logs Row (QHBoxLayout layout contract for test_regression_matrix)
        diag_widget = QWidget()
        diag_row = QHBoxLayout(diag_widget)
        diag_row.setContentsMargins(0, 0, 0, 0)
        diag_row.setSpacing(14)

        data_box = QGroupBox("用户数据目录")
        data_layout = QVBoxLayout(data_box)
        data_hint = QLabel(
            f"数据根目录：{DATA_DIR}\n"
            f"TDLib 登录数据库：{TDLIB_DATABASE_DIR}\n"
            f"TDLib 传输缓存：{TDLIB_FILES_DIR}"
        )
        data_hint.setObjectName("mutedLabel")
        data_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        data_hint.setWordWrap(True)
        data_layout.addWidget(data_hint)
        diag_row.addWidget(data_box, 1)

        log_box = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_box)
        log_hint = QLabel(
            f"应用日志：{APP_LOG_PATH}\n"
            f"TDLib 核心日志：{TDLIB_LOG_PATH}\n"
            "日志会跨应用重启保留；执行“清理所有缓存”时一并清空。"
        )
        log_hint.setObjectName("mutedLabel")
        log_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        log_hint.setWordWrap(True)
        log_layout.addWidget(log_hint)
        diag_row.addWidget(log_box, 1)

        layout.addWidget(diag_widget)

        # 2. Cache Management Card
        cache_card, cache_layout = self.create_card("存储与缓存维护")

        self.cache_status = QLabel("就绪，点击“重新统计”可统计缓存占用空间")
        self.cache_status.setObjectName("valueLabel")
        self.cache_status.setWordWrap(True)
        cache_layout.addWidget(self.cache_status)

        cache_hint = QLabel(
            "“清理所有”将清空上传断点、标题、封面、处理缓存、暂存副本、历史记录和日志。\n"
            "保留未确认记录、配置和 Telegram 登录会话。"
        )
        cache_hint.setObjectName("mutedLabel")
        cache_hint.setWordWrap(True)
        cache_layout.addWidget(cache_hint)

        limits = QFormLayout()
        self.thumbnail_cache_max = RoundedSpinBox()
        self.image_cache_max = RoundedSpinBox()
        self.metadata_cache_max = RoundedSpinBox()
        for spin in (self.thumbnail_cache_max, self.image_cache_max, self.metadata_cache_max):
            spin.setFixedWidth(200)
        for spin in (self.thumbnail_cache_max, self.image_cache_max):
            spin.setRange(0, 1024 ** 2)
            spin.setSuffix(" MiB")
        self.metadata_cache_max.setRange(0, 1_000_000)
        self.metadata_cache_max.setSuffix(" 条")
        limits.addRow("缩略图缓存上限", self.thumbnail_cache_max)
        limits.addRow("压缩图片缓存上限", self.image_cache_max)
        limits.addRow("媒体元数据缓存上限", self.metadata_cache_max)
        cache_layout.addLayout(limits)
        for spin in (self.thumbnail_cache_max, self.image_cache_max, self.metadata_cache_max):
            spin.valueChanged.connect(self._check_dirty)

        cache_buttons = QHBoxLayout()
        calc_cache = QPushButton("重新统计")
        calc_cache.setObjectName("secondaryButton")
        set_themed_icon(calc_cache, "refresh")
        calc_cache.clicked.connect(self.refresh_cache_stats)

        clear_thumb = QPushButton("仅清理视频封面缓存")
        clear_thumb.setObjectName("secondaryButton")
        set_themed_icon(clear_thumb, "delete")
        clear_thumb.clicked.connect(lambda: self.clear_thumb_requested.emit())

        clear_video_processed = QPushButton("仅清理已处理视频")
        clear_video_processed.setObjectName("secondaryButton")
        set_themed_icon(clear_video_processed, "delete")
        clear_video_processed.clicked.connect(lambda: self.clear_video_processed_requested.emit())

        clear_all = QPushButton("清理所有缓存与断点")
        clear_all.setObjectName("dangerButton")
        set_themed_icon(clear_all, "delete", color="#ffffff")
        clear_all.clicked.connect(lambda: self.clear_all_requested.emit())

        self._maintenance_buttons = (calc_cache, clear_thumb, clear_video_processed, clear_all)
        self.cancel_cleanup = QPushButton("取消清理")
        self.cancel_cleanup.setVisible(False)
        self.cancel_cleanup.clicked.connect(self.cancel_cleanup_requested.emit)
        cache_buttons.addWidget(self.cancel_cleanup)
        cache_buttons.addWidget(calc_cache)
        cache_buttons.addWidget(clear_thumb)
        cache_buttons.addWidget(clear_video_processed)
        cache_buttons.addWidget(clear_all)
        cache_buttons.addStretch(1)
        cache_layout.addLayout(cache_buttons)

        layout.addWidget(cache_card)
        layout.addStretch(1)

        scroll.setWidget(container)
        main_layout.addWidget(scroll)
        self.load()

    def set_cleaning(self, active):
        self._cleaning = active
        for button in self._maintenance_buttons:
            button.setEnabled(not active)
        self.cancel_cleanup.setVisible(active)
        if active:
            if self._cache_worker is not None:
                self._cache_worker.request_stop()
            self.cache_status.setText("正在清理缓存…")

    def refresh_cache_stats(self):
        """Asynchronously compute cache size on a worker thread to avoid freezing UI."""
        if self._cleaning or (self._cache_worker is not None and self._cache_worker.isRunning()):
            return
        self.cache_status.setText("正在计算缓存占用…")
        from ..workers import CacheStatsWorker  # noqa: PLC0415

        if self._cache_worker is not None:
            self._cache_worker.deleteLater()
        self._cache_worker = CacheStatsWorker(self)
        self._cache_worker.result_ready.connect(self._on_cache_stats_ready)
        self._cache_worker.start()

    def _on_cache_stats_ready(self, text: str):
        if (not self._cleaning and self._cache_worker is not None and self.sender() is self._cache_worker
                and not self._cache_worker.cancel_event.is_set()):
            self.cache_status.setText(text)

    def load(self):
        self.blockSignals(True)
        self.thumbnail_cache_max.setValue(int(_cfg("THUMBNAIL_CACHE_MAX_BYTES", 512 * 1024 ** 2)) // 1024 ** 2)
        self.image_cache_max.setValue(int(_cfg("IMAGE_COMPRESSION_CACHE_MAX_BYTES", 2048 * 1024 ** 2)) // 1024 ** 2)
        self.metadata_cache_max.setValue(int(_cfg("MEDIA_METADATA_CACHE_MAX_ENTRIES", 50_000)))
        self.blockSignals(False)
        self._initial_values = self.collect_values()
        self.mark_clean()

    def _check_dirty(self):
        self.set_dirty(self.collect_values() != self._initial_values)

    def collect_values(self) -> dict:
        return {
            ("cache", "thumbnail_max_mib"): self.thumbnail_cache_max.value(),
            ("cache", "image_compression_max_mib"): self.image_cache_max.value(),
            ("cache", "media_metadata_max_entries"): self.metadata_cache_max.value(),
        }


__all__ = ["StoragePanel"]
