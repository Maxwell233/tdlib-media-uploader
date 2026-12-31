# -*- coding: utf-8 -*-
"""Advanced scan, stability, concurrency and process options panel."""

from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import tools
from ..config_service import get_cfg as _cfg
from ..icons import set_themed_icon
from .base import SettingsPanel


class AdvancedPanel(SettingsPanel):
    """Panel managing ExifTool path, I/O concurrency, timeouts and scan stability."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._initial_values = {}

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # Top Notice Banner
        banner = QFrame()
        banner.setObjectName("bannerFrame")
        b_layout = QVBoxLayout(banner)
        b_layout.setContentsMargins(14, 12, 14, 12)
        b_layout.setSpacing(4)
        b_title = QLabel("高级选项")
        b_title.setObjectName("sectionTitle")
        b_text = QLabel(
            "这些设置一般无需修改。仅在扫描异常、外部工具未被正确检测，或需要针对特殊存储设备（如慢速 NAS/SMB）进行性能调优时调整。"
        )
        b_text.setObjectName("mutedLabel")
        b_text.setWordWrap(True)
        b_layout.addWidget(b_title)
        b_layout.addWidget(b_text)
        layout.addWidget(banner)

        # 1. External Tools Card (Always Expanded)
        tool_card, tool_layout = self.create_card("外部工具路径")
        tool_form = QFormLayout()
        tool_form.setSpacing(10)

        self.exiftool_path = QLineEdit()
        tool_row = QHBoxLayout()
        tool_row.setSpacing(8)
        tool_row.addWidget(self.exiftool_path, 1)
        browse_tool_btn = QPushButton("选择")
        browse_tool_btn.setObjectName("secondaryButton")
        set_themed_icon(browse_tool_btn, "folder")
        browse_tool_btn.clicked.connect(self._browse_exiftool)
        tool_row.addWidget(browse_tool_btn)
        tool_form.addRow("ExifTool", tool_row)

        ffmpeg_status_str = "自动检测：可用" if tools.detect_ffmpeg() else "自动检测：未找到（可选）"
        self.ffmpeg_label = QLabel(ffmpeg_status_str)
        self.ffmpeg_label.setObjectName("valueLabel")
        tool_form.addRow("FFmpeg", self.ffmpeg_label)

        tool_hint = QLabel("ExifTool 用于提取照片与视频拍摄日期；FFmpeg 用于封面提取与媒体探测。")
        tool_hint.setObjectName("mutedLabel")
        tool_hint.setWordWrap(True)
        tool_layout.addLayout(tool_form)
        tool_layout.addWidget(tool_hint)
        layout.addWidget(tool_card)

        # 2. Concurrency Card (Always Expanded)
        io_card, io_layout = self.create_card("扫描 I/O 并发线程")
        io_form = QFormLayout()
        io_form.setSpacing(10)

        self.scan_workers_local = self._int_spin(1, 32, " 个")
        self.scan_workers_network = self._int_spin(1, 16, " 个")
        io_form.addRow("本地 I/O 并发", self.scan_workers_local)
        io_form.addRow("网络 I/O 并发", self.scan_workers_network)

        io_layout.addLayout(io_form)
        layout.addWidget(io_card)

        album_card, album_layout = self.create_card("Album 发送与错误处理")
        album_form = QFormLayout()
        self.album_retry_enabled = QCheckBox("启用整组重试")
        self.album_retry_count = self._int_spin(1, 10, " 次")
        self.album_retry_delay = self._dec_spin(0.0, 3600.0, 2, " 秒")
        self.queue_error_policy = QComboBox()
        self.queue_error_policy.addItem("遇错暂停，保持顺序", "pause_on_error")
        self.queue_error_policy.addItem("继续后续 Album，再重试失败项", "skip_and_retry")
        self.pause_on_unknown = QCheckBox("遇到待核对的 Album 时暂停")
        self.auto_reconcile = QCheckBox("上传待核对时自动只读核对")
        self.auto_reconcile.setToolTip(
            "开启后通过 Telegram 只读核实待核对记录是否送达；关闭后跳过核对，"
            "待核对记录默认按未送达结案并允许重发（可能产生重复消息）。"
        )
        self.min_send_interval = self._dec_spin(0.0, 3600.0, 3, " 秒")
        self.flood_jitter = self._dec_spin(0.0, 10.0, 3, " 秒")
        self.flood_max_retries = self._int_spin(0, 10, " 次")
        album_form.addRow(self.album_retry_enabled)
        album_form.addRow("额外重试次数", self.album_retry_count)
        album_form.addRow("重试间隔", self.album_retry_delay)
        album_form.addRow("队列错误策略", self.queue_error_policy)
        album_form.addRow(self.pause_on_unknown)
        album_form.addRow(self.auto_reconcile)
        album_form.addRow("发送最小间隔", self.min_send_interval)
        album_form.addRow("限流附加随机等待", self.flood_jitter)
        album_form.addRow("仅限流重试次数", self.flood_max_retries)
        album_layout.addLayout(album_form)
        retry_hint = QLabel("“仅限流重试次数”在关闭整组重试时生效。队列只会重试本次提交中明确全部失败的文件。")
        retry_hint.setWordWrap(True)
        retry_hint.setObjectName("mutedLabel")
        album_layout.addWidget(retry_hint)
        layout.addWidget(album_card)

        # Helper for collapsible section
        def build_collapsible(title: str):
            c_card = QFrame()
            c_card.setObjectName("surfaceCard")
            c_card_layout = QVBoxLayout(c_card)
            c_card_layout.setContentsMargins(16, 12, 16, 12)
            c_card_layout.setSpacing(10)

            header_row = QHBoxLayout()
            header_btn = QPushButton(f"▶ {title}")
            header_btn.setObjectName("ghostButton")
            header_btn.setCheckable(True)
            header_btn.setChecked(False)
            header_row.addWidget(header_btn, 0)
            header_row.addStretch(1)
            c_card_layout.addLayout(header_row)

            inner = QWidget()
            inner_layout = QFormLayout(inner)
            inner_layout.setContentsMargins(0, 4, 0, 4)
            inner_layout.setSpacing(10)
            inner.setVisible(False)
            c_card_layout.addWidget(inner)

            def on_toggled(checked):
                inner.setVisible(checked)
                header_btn.setText(f"{'▼' if checked else '▶'} {title}")

            header_btn.toggled.connect(on_toggled)
            return c_card, inner_layout

        # 3. Collapsible: File Stability
        stab_card, stab_form = build_collapsible("文件稳定性参数（本地 / 网络分开设置）")
        self.scan_stability_checks_local = self._int_spin(1, 8, " 次")
        self.scan_stability_interval_local = self._dec_spin(0.0, 30.0, 2, " 秒")
        self.scan_stability_checks_network = self._int_spin(1, 8, " 次")
        self.scan_stability_interval_network = self._dec_spin(0.0, 60.0, 2, " 秒")

        stab_form.addRow("本地稳定检查次数", self.scan_stability_checks_local)
        stab_form.addRow("本地稳定检查间隔", self.scan_stability_interval_local)
        stab_form.addRow("网络稳定检查次数", self.scan_stability_checks_network)
        stab_form.addRow("网络稳定检查间隔", self.scan_stability_interval_network)
        layout.addWidget(stab_card)

        # 4. Collapsible: Process Timeouts
        proc_card, proc_form = build_collapsible("外部进程超时控制")
        self.exiftool_timeout = self._int_spin(1, 3600, " 秒")
        self.ffmpeg_metadata_timeout = self._int_spin(1, 3600, " 秒")
        self.ffmpeg_thumbnail_timeout = self._int_spin(1, 3600, " 秒")

        proc_form.addRow("ExifTool 超时", self.exiftool_timeout)
        proc_form.addRow("FFmpeg 日期超时", self.ffmpeg_metadata_timeout)
        proc_form.addRow("FFmpeg 封面超时", self.ffmpeg_thumbnail_timeout)
        layout.addWidget(proc_card)

        # 4b. Collapsible: Telegram rate-limit pacing
        rate_card, rate_form = build_collapsible("Telegram 限流与写回节奏")
        self.rate_edit_interval = self._dec_spin(0.0, 10.0, 2, " 秒")
        self.rate_scan_interval = self._dec_spin(0.0, 10.0, 2, " 秒")
        self.rate_max_wait = self._int_spin(0, 3600, " 秒")
        rate_form.addRow("标题写回最小间隔", self.rate_edit_interval)
        rate_form.addRow("历史扫描最小间隔", self.rate_scan_interval)
        rate_form.addRow("限流最长等待", self.rate_max_wait)
        rate_hint = QLabel(
            "命中 Telegram 限流时会自动等待 retry after 并放慢请求后续扫或续写；"
            "「限流最长等待」设为 0 表示不等待，直接把本批记为失败。"
        )
        rate_hint.setWordWrap(True)
        rate_hint.setObjectName("mutedLabel")
        rate_form.addRow(rate_hint)
        layout.addWidget(rate_card)

        # 5. Collapsible: Retries & Batching
        retry_card, retry_form = build_collapsible("重试与批处理大小")
        self.scan_discovery_attempts = self._int_spin(1, 8, " 次")
        self.scan_discovery_initial_delay = self._dec_spin(0.0, 10.0, 2, " 秒")
        self.scan_discovery_max_delay = self._dec_spin(0.0, 60.0, 2, " 秒")
        self.scan_readiness_attempts = self._int_spin(1, 8, " 次")
        self.scan_probe_bytes = self._int_spin(1, 4 * 1024 * 1024, " 字节")
        self.exiftool_batch_size = self._int_spin(1, 512, " 个")
        self.exiftool_retries = self._int_spin(0, 5, " 次")

        retry_form.addRow("目录发现重试", self.scan_discovery_attempts)
        retry_form.addRow("发现首次等待", self.scan_discovery_initial_delay)
        retry_form.addRow("发现最大等待", self.scan_discovery_max_delay)
        retry_form.addRow("不可读重试次数", self.scan_readiness_attempts)
        retry_form.addRow("读探针字节", self.scan_probe_bytes)
        retry_form.addRow("ExifTool 批次大小", self.exiftool_batch_size)
        retry_form.addRow("ExifTool 重试次数", self.exiftool_retries)
        layout.addWidget(retry_card)

        layout.addStretch(1)
        scroll.setWidget(container)
        main_layout.addWidget(scroll)

        # Wire dirty tracking
        self.exiftool_path.textChanged.connect(self._check_dirty)
        self.album_retry_enabled.toggled.connect(self._check_dirty)
        self.album_retry_enabled.toggled.connect(self.album_retry_count.setEnabled)
        self.album_retry_enabled.toggled.connect(self.album_retry_delay.setEnabled)
        self.album_retry_enabled.toggled.connect(self.flood_max_retries.setDisabled)
        self.album_retry_count.valueChanged.connect(self._check_dirty)
        self.album_retry_delay.valueChanged.connect(self._check_dirty)
        self.queue_error_policy.currentIndexChanged.connect(self._sync_queue_policy_controls)
        self.queue_error_policy.currentIndexChanged.connect(self._check_dirty)
        self.pause_on_unknown.toggled.connect(self._check_dirty)
        self.auto_reconcile.toggled.connect(self._check_dirty)
        self.min_send_interval.valueChanged.connect(self._check_dirty)
        self.flood_jitter.valueChanged.connect(self._check_dirty)
        self.flood_max_retries.valueChanged.connect(self._check_dirty)
        for spin in (
            self.scan_workers_local, self.scan_workers_network,
            self.scan_stability_checks_local, self.scan_stability_checks_network,
            self.exiftool_timeout, self.ffmpeg_metadata_timeout, self.ffmpeg_thumbnail_timeout,
            self.scan_discovery_attempts, self.scan_readiness_attempts, self.scan_probe_bytes,
            self.exiftool_batch_size, self.exiftool_retries,
        ):
            spin.valueChanged.connect(self._check_dirty)

        for dspin in (
            self.scan_stability_interval_local, self.scan_stability_interval_network,
            self.scan_discovery_initial_delay, self.scan_discovery_max_delay,
            self.rate_edit_interval, self.rate_scan_interval,
        ):
            dspin.valueChanged.connect(self._check_dirty)
        self.rate_max_wait.valueChanged.connect(self._check_dirty)

        self.load()

    def _int_spin(self, minimum: int, maximum: int, suffix: str = "") -> QSpinBox:
        w = QSpinBox()
        w.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        w.setRange(minimum, maximum)
        if suffix:
            w.setSuffix(suffix)
        return w

    def _dec_spin(self, minimum: float, maximum: float, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
        w = QDoubleSpinBox()
        w.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        w.setRange(minimum, maximum)
        w.setDecimals(decimals)
        if suffix:
            w.setSuffix(suffix)
        return w

    def _browse_exiftool(self):
        chosen, _ = QFileDialog.getOpenFileName(
            self, "选择 ExifTool 执行程序", self.exiftool_path.text().strip() or ""
        )
        if chosen:
            self.exiftool_path.setText(chosen)

    def load(self):
        self.blockSignals(True)
        default_exif = "tools/exiftool.exe" if os.name == "nt" else "tools/exiftool"
        self.exiftool_path.setText(str(_cfg("EXIFTOOL_PATH", default_exif)))

        self.scan_workers_local.setValue(int(_cfg("IO_WORKERS_LOCAL", 4)))
        self.scan_workers_network.setValue(int(_cfg("IO_WORKERS_NETWORK", 2)))

        self.scan_stability_checks_local.setValue(int(_cfg("SCAN_STABILITY_CHECKS_LOCAL", 2)))
        self.scan_stability_interval_local.setValue(float(_cfg("SCAN_STABILITY_INTERVAL_LOCAL_SECONDS", 0.05)))
        self.scan_stability_checks_network.setValue(int(_cfg("SCAN_STABILITY_CHECKS_NETWORK", 3)))
        self.scan_stability_interval_network.setValue(float(_cfg("SCAN_STABILITY_INTERVAL_NETWORK_SECONDS", 0.5)))

        self.exiftool_timeout.setValue(int(_cfg("EXIFTOOL_TIMEOUT_SECONDS", 120)))
        self.ffmpeg_metadata_timeout.setValue(int(_cfg("FFMPEG_METADATA_TIMEOUT_SECONDS", 30)))
        self.ffmpeg_thumbnail_timeout.setValue(int(_cfg("FFMPEG_THUMBNAIL_TIMEOUT_SECONDS", 45)))

        self.scan_discovery_attempts.setValue(int(_cfg("SCAN_DISCOVERY_ATTEMPTS", 3)))
        self.scan_discovery_initial_delay.setValue(float(_cfg("SCAN_DISCOVERY_INITIAL_DELAY_SECONDS", 0.15)))
        self.scan_discovery_max_delay.setValue(float(_cfg("SCAN_DISCOVERY_MAX_DELAY_SECONDS", 1.0)))
        self.scan_readiness_attempts.setValue(int(_cfg("SCAN_READINESS_ATTEMPTS", 3)))
        self.scan_probe_bytes.setValue(int(_cfg("SCAN_READ_PROBE_BYTES", 65536)))
        self.exiftool_batch_size.setValue(int(_cfg("EXIFTOOL_BATCH_SIZE", 256)))
        self.exiftool_retries.setValue(int(_cfg("EXIFTOOL_RETRIES", 2)))

        self.album_retry_enabled.setChecked(bool(_cfg("UPLOAD_RETRY_ENABLED", False)))
        self.album_retry_count.setValue(int(_cfg("UPLOAD_RETRY_MAX_RETRIES", 2)))
        self.album_retry_delay.setValue(float(_cfg("UPLOAD_RETRY_DELAY_SECONDS", 1.0)))
        queue_policy = self.queue_error_policy.findData(_cfg("UPLOAD_QUEUE_ERROR_POLICY", "pause_on_error"))
        self.queue_error_policy.setCurrentIndex(max(0, queue_policy))
        self.pause_on_unknown.setChecked(bool(_cfg("UPLOAD_PAUSE_ON_UNKNOWN", True)))
        self.auto_reconcile.setChecked(bool(_cfg("UPLOAD_AUTO_RECONCILE", True)))
        self.min_send_interval.setValue(float(_cfg("UPLOAD_MIN_SEND_INTERVAL", 0)))
        self.flood_jitter.setValue(float(_cfg("UPLOAD_FLOOD_JITTER", 0.25)))
        self.flood_max_retries.setValue(int(_cfg("UPLOAD_FLOOD_MAX_RETRIES", 1)))
        self.album_retry_count.setEnabled(self.album_retry_enabled.isChecked())
        self.album_retry_delay.setEnabled(self.album_retry_enabled.isChecked())
        self.flood_max_retries.setDisabled(self.album_retry_enabled.isChecked())
        self.rate_edit_interval.setValue(float(_cfg("TITLE_EDIT_INTERVAL_SECONDS", 0.6)))
        self.rate_scan_interval.setValue(float(_cfg("HISTORY_SCAN_INTERVAL_SECONDS", 0.5)))
        self.rate_max_wait.setValue(int(_cfg("RATE_LIMIT_MAX_WAIT_SECONDS", 1800)))
        self._sync_queue_policy_controls()

        self.blockSignals(False)
        self._initial_values = self._current_values_dict()
        self.mark_clean()

    def _current_values_dict(self) -> dict:
        return {
            "retry_enabled": self.album_retry_enabled.isChecked(),
            "retry_count": self.album_retry_count.value(),
            "retry_delay": self.album_retry_delay.value(),
            "queue_error_policy": self.queue_error_policy.currentData(),
            "pause_on_unknown": self.pause_on_unknown.isChecked(),
            "auto_reconcile": self.auto_reconcile.isChecked(),
            "min_send_interval_seconds": self.min_send_interval.value(),
            "flood_jitter_seconds": self.flood_jitter.value(),
            "flood_max_retries": self.flood_max_retries.value(),
            "exiftool_path": self.exiftool_path.text().strip(),
            "scan_workers_local": self.scan_workers_local.value(),
            "scan_workers_network": self.scan_workers_network.value(),
            "scan_stability_checks_local": self.scan_stability_checks_local.value(),
            "scan_stability_interval_local": self.scan_stability_interval_local.value(),
            "scan_stability_checks_network": self.scan_stability_checks_network.value(),
            "scan_stability_interval_network": self.scan_stability_interval_network.value(),
            "exiftool_timeout": self.exiftool_timeout.value(),
            "ffmpeg_metadata_timeout": self.ffmpeg_metadata_timeout.value(),
            "ffmpeg_thumbnail_timeout": self.ffmpeg_thumbnail_timeout.value(),
            "scan_discovery_attempts": self.scan_discovery_attempts.value(),
            "scan_discovery_initial_delay": self.scan_discovery_initial_delay.value(),
            "scan_discovery_max_delay": self.scan_discovery_max_delay.value(),
            "scan_readiness_attempts": self.scan_readiness_attempts.value(),
            "scan_probe_bytes": self.scan_probe_bytes.value(),
            "exiftool_batch_size": self.exiftool_batch_size.value(),
            "exiftool_retries": self.exiftool_retries.value(),
            "title_edit_interval_seconds": self.rate_edit_interval.value(),
            "history_scan_interval_seconds": self.rate_scan_interval.value(),
            "rate_limit_max_wait_seconds": self.rate_max_wait.value(),
        }

    def _check_dirty(self):
        self.set_dirty(self._current_values_dict() != self._initial_values)

    def _sync_queue_policy_controls(self):
        self.pause_on_unknown.setEnabled(self.queue_error_policy.currentData() == "skip_and_retry")

    def validate(self) -> tuple[bool, str]:
        path = self.exiftool_path.text().strip()
        if path == self._initial_values["exiftool_path"]:
            # An optional tool may be absent on a clean installation.
            return True, ""
        if not path:
            return False, "ExifTool 路径不能为空。未安装时请保留默认路径。"
        err = tools.validate_exiftool_path(path)
        if err:
            return False, f"ExifTool 路径无效：{err}"
        return True, ""

    def collect_values(self) -> dict:
        c = self._current_values_dict()
        return {
            ("upload_retry", "enabled"): c["retry_enabled"],
            ("upload_retry", "max_retries"): c["retry_count"],
            ("upload_retry", "retry_delay_seconds"): c["retry_delay"],
            ("upload_retry", "queue_error_policy"): c["queue_error_policy"],
            ("upload_retry", "pause_on_unknown"): c["pause_on_unknown"],
            ("upload_retry", "auto_reconcile"): c["auto_reconcile"],
            ("upload_retry", "min_send_interval_seconds"): c["min_send_interval_seconds"],
            ("upload_retry", "flood_jitter_seconds"): c["flood_jitter_seconds"],
            ("upload_retry", "flood_max_retries"): c["flood_max_retries"],
            ("paths", "exiftool_path"): c["exiftool_path"],
            ("scan", "io_workers_local"): c["scan_workers_local"],
            ("scan", "io_workers_network"): c["scan_workers_network"],
            ("scan", "stability_checks_local"): c["scan_stability_checks_local"],
            ("scan", "stability_interval_local_seconds"): c["scan_stability_interval_local"],
            ("scan", "stability_checks_network"): c["scan_stability_checks_network"],
            ("scan", "stability_interval_network_seconds"): c["scan_stability_interval_network"],
            ("process", "exiftool_timeout_seconds"): c["exiftool_timeout"],
            ("process", "ffmpeg_metadata_timeout_seconds"): c["ffmpeg_metadata_timeout"],
            ("process", "ffmpeg_thumbnail_timeout_seconds"): c["ffmpeg_thumbnail_timeout"],
            ("scan", "discovery_attempts"): c["scan_discovery_attempts"],
            ("scan", "discovery_initial_delay_seconds"): c["scan_discovery_initial_delay"],
            ("scan", "discovery_max_delay_seconds"): c["scan_discovery_max_delay"],
            ("scan", "readiness_attempts"): c["scan_readiness_attempts"],
            ("scan", "read_probe_bytes"): c["scan_probe_bytes"],
            ("process", "exiftool_batch_size"): c["exiftool_batch_size"],
            ("process", "exiftool_retries"): c["exiftool_retries"],
            ("tdlib", "title_edit_interval_seconds"): c["title_edit_interval_seconds"],
            ("tdlib", "history_scan_interval_seconds"): c["history_scan_interval_seconds"],
            ("tdlib", "rate_limit_max_wait_seconds"): c["rate_limit_max_wait_seconds"],
        }


__all__ = ["AdvancedPanel"]
