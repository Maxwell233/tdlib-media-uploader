# -*- coding: utf-8 -*-
"""Overview page: live transfer first, then launch tiles, then ambient status."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...config.paths import read_version
from ..components.cards import ActionCard, StatCard
from ..components.primitives import (
    ElidedLabel,
    EmptyState,
    PageHeader,
    Panel,
    ProgressRail,
    StatusDot,
)
from ..theme import SPACE
from ..tools import format_size, kind_label

#: Connection labels that mean "working on it" rather than "idle".
_BUSY_WORDS = ("等待", "正在", "需要登录", "连接", "同步", "关闭")
#: Checked first, because "未连接" also contains "连接".
_IDLE_WORDS = ("未连接", "已断开", "已关闭", "离线")


class HomePage(QWidget):
    """Dashboard rendering application state with immediate upload entrypoints."""

    start_upload = Signal(str)
    open_settings = Signal()
    open_task_center = Signal()
    open_history = Signal()

    def __init__(
        self,
        *,
        app_version: str | None = None,
        size_formatter: Callable[[float | int | None], str] | None = None,
    ):
        super().__init__()
        self._size_formatter = size_formatter or format_size
        self.app_version = app_version or read_version()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Short windows scroll rather than squeezing the launch tiles.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        layout.setSpacing(SPACE["md"])

        layout.addWidget(self._build_header())
        layout.addWidget(self._build_task_panel())
        layout.addWidget(self._build_launch_section())
        layout.addWidget(self._build_status_row())
        layout.addWidget(self._build_recent_panel(), 1)

        self.set_connection("未连接", False)
        self.set_task_idle()
        self.set_recent(None)

    # -- construction --------------------------------------------------
    def _build_header(self) -> PageHeader:
        return PageHeader(
            "工作区",
            "概览",
            "本地媒体文件自动化编排 → Telegram 超级群组 Topic / Channel 频道",
        )

    def _build_task_panel(self) -> Panel:
        panel = Panel("当前任务")
        self.task_open_button = QPushButton("查看任务中心")
        self.task_open_button.setObjectName("secondaryButton")
        self.task_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.task_open_button.clicked.connect(self.open_task_center)
        panel.add_header_widget(self.task_open_button)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE["sm"])
        self.task_dot = StatusDot("neutral", 9)
        row.addWidget(self.task_dot, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        self.task_value = QLabel("无正在运行的上传任务")
        self.task_value.setObjectName("valueLabel")
        self.task_hint = QLabel("在下方选择媒体类型即可进入上传工作台")
        self.task_hint.setObjectName("mutedLabel")
        self.task_hint.setWordWrap(True)
        text.addWidget(self.task_value)
        text.addWidget(self.task_hint)
        row.addLayout(text, 1)
        panel.body.addLayout(row)

        self.task_progress = ProgressRail()
        self.task_progress.setRange(0, 1000)
        self.task_progress.setValue(0)
        self.task_progress.setVisible(False)
        panel.body.addWidget(self.task_progress)

        self.task_metrics = QLabel()
        self.task_metrics.setObjectName("monoLabel")
        self.task_metrics.setVisible(False)
        panel.body.addWidget(self.task_metrics)
        return panel

    def _build_launch_section(self) -> QWidget:
        container = QWidget()
        section = QVBoxLayout(container)
        section.setContentsMargins(0, 0, 0, 0)
        section.setSpacing(SPACE["xs"])

        title = QLabel("开始上传")
        title.setObjectName("sectionTitle")
        section.addWidget(title)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(SPACE["sm"])

        self.video_card = ActionCard(
            "视频上传",
            "按拍摄月份或固定数量智能分批为 Album，支持 EXIF 日期解析与缩略图提取。",
            icon_name="video",
            badge_text="最大 4 GB",
        )
        self.video_card.clicked.connect(lambda: self.start_upload.emit("video"))

        self.image_card = ActionCard(
            "图片上传",
            "按自然顺序或修改时间分批打包，超限自动高质量压缩，保持原生画质。",
            icon_name="image",
            badge_text="最大 10 MB",
        )
        self.image_card.clicked.connect(lambda: self.start_upload.emit("image"))

        self.mixed_card = ActionCard(
            "混合上传",
            "以同级文件夹为单元，同组内照片与视频严格保序混编发送为 Album。",
            icon_name="mixed",
            badge_text="图片 + 视频",
        )
        self.mixed_card.clicked.connect(lambda: self.start_upload.emit("mixed"))

        for column, card in enumerate((self.video_card, self.image_card, self.mixed_card)):
            grid.addWidget(card, 0, column)
            grid.setColumnStretch(column, 1)
        section.addLayout(grid)
        return container

    def _build_status_row(self) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE["sm"])

        self.connection_card = StatCard(
            "Telegram 连接状态", "未连接", "TDLib 原生会话 · 点击前往设置",
            clickable=True, icon_name="telegram", value_object_name="statusValue",
        )
        self.connection_value = self.connection_card.value_label
        self.connection_card.clicked.connect(self.open_settings)

        self.today_card = StatCard(
            "本次扫描统计", "—", "最近一次媒体扫描", icon_name="search",
        )
        self.today_value = self.today_card.value_label

        row.addWidget(self.connection_card, 1)
        row.addWidget(self.today_card, 1)
        return container

    def _build_recent_panel(self) -> Panel:
        panel = Panel("最近上传")
        self.recent_open_button = QPushButton("全部记录")
        self.recent_open_button.setObjectName("ghostButton")
        self.recent_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_open_button.clicked.connect(self.open_history)
        panel.add_header_widget(self.recent_open_button)

        self.recent_empty = EmptyState(
            "history", "还没有上传记录", "完成一次上传后，这里会显示最近几次任务的结果。"
        )
        panel.body.addWidget(self.recent_empty)

        self.recent_rows = QWidget()
        rows_layout = QVBoxLayout(self.recent_rows)
        rows_layout.setContentsMargins(0, 0, 0, 0)
        rows_layout.setSpacing(0)
        self._recent_layout = rows_layout
        panel.body.addWidget(self.recent_rows)
        panel.body.addStretch(1)
        return panel

    # -- recent history ------------------------------------------------
    def set_recent(self, records: list[dict] | None):
        """Show the recent part of the same snapshot used by HistoryPage."""
        if records is None:
            self.recent_empty.set_text("上传记录不可用", "可在历史记录页刷新并查看读取状态。")
        else:
            self.recent_empty.set_text("还没有上传记录", "完成一次上传后，这里会显示最近几次任务的结果。")
        recent = list(reversed(records or []))[:4]

        while self._recent_layout.count():
            item = self._recent_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

        self.recent_empty.setVisible(not recent)
        self.recent_rows.setVisible(bool(recent))
        for record in recent:
            self._recent_layout.addWidget(self._recent_row(record))

    def _recent_row(self, record: dict) -> QWidget:
        success = bool(record.get("success"))
        skipped = str(record.get("status", "")) == "SKIPPED"
        tone = "muted" if skipped else ("success" if success else "warning")
        label = "已跳过" if skipped else ("成功" if success else "未完成")

        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 7, 0, 7)
        layout.setSpacing(SPACE["sm"])

        dot = StatusDot(tone, 7)
        layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)

        kind = QLabel(kind_label(record.get("kind", "")))
        kind.setObjectName("valueLabel")
        kind.setFixedWidth(40)
        layout.addWidget(kind)

        source = ElidedLabel(str(record.get("source_dir", "") or "—"))
        source.setObjectName("monoLabel")
        layout.addWidget(source, 1)

        detail = QLabel(
            f"{record.get('total_files', 0)} 个 · {self._size_formatter(record.get('total_bytes', 0))}"
        )
        detail.setObjectName("mutedLabel")
        layout.addWidget(detail)

        state = QLabel(label)
        state.setObjectName("mutedLabel")
        state.setFixedWidth(52)
        state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(state)
        return row

    # -- state ---------------------------------------------------------
    def update_scan(self, result: dict):
        self.today_value.setText(
            f"{result['total_files']} 个文件 · {self._size_formatter(result['total_bytes'])}"
        )

    def clear_scan(self):
        self.today_value.setText("—")

    def set_connection(self, text: str, good: bool = False):
        self.connection_card.set_value(text)
        label = str(text or "")
        busy = not any(word in label for word in _IDLE_WORDS) and any(
            word in label for word in _BUSY_WORDS
        )
        if good:
            self.connection_value.setProperty("good", True)
            self.connection_value.setProperty("state", "")
        elif busy:
            self.connection_value.setProperty("good", False)
            self.connection_value.setProperty("state", "")
        else:
            self.connection_value.setProperty("good", "")
            self.connection_value.setProperty("state", "neutral")
        self.connection_value.style().unpolish(self.connection_value)
        self.connection_value.style().polish(self.connection_value)
        self.connection_card.set_subtitle(
            "TDLib 原生会话已就绪" if good else "TDLib 原生会话 · 点击前往设置"
        )

    def _set_task_state(self, tone: str, title: str, hint: str):
        self.task_dot.set_tone(tone)
        self.task_value.setText(title)
        self.task_hint.setText(hint)

    def set_task_running(self, kind: str, summary: str = ""):
        self._set_task_state(
            "accent",
            f"{kind_label(kind)}上传中",
            summary or "正在向 Telegram 发送媒体，请在任务中心查看详情",
        )
        self.task_progress.setValue(0)
        self.task_progress.setVisible(True)
        self.task_metrics.setVisible(True)
        self.task_metrics.setText("等待首个进度回报…")

    def set_task_progress(self, current: int, total: int, speed: str = "", eta: str = ""):
        parts = [f"{current} / {total} 个文件"]
        if speed:
            parts.append(speed)
        if eta:
            parts.append(f"剩余 {eta}")
        self.task_metrics.setText("  ·  ".join(parts))
        self.task_hint.setText("正在向 Telegram 发送媒体，请在任务中心查看详情")
        if total > 0:
            self.task_progress.setValue(int(round(max(0.0, min(1.0, current / total)) * 1000)))
        self.task_progress.setVisible(True)
        self.task_metrics.setVisible(True)

    def set_task_idle(self, *, queued_count: int = 0, blocked: bool = False):
        self.task_progress.setVisible(False)
        self.task_metrics.setVisible(False)
        self.task_progress.setValue(0)
        if blocked:
            self._set_task_state(
                "warning", "队列需要人工确认或恢复", "存在待核对或中断任务，点击前往任务中心处理"
            )
        elif queued_count > 0:
            self._set_task_state(
                "accent", f"队列中有 {queued_count} 个待上传任务", "队列当前已暂停或待调度，点击查看队列并继续"
            )
        else:
            self._set_task_state("neutral", "无正在运行的上传任务", "在下方选择媒体类型即可进入上传工作台")

    def refresh_theme(self):
        """Re-polish connection and dynamic values on theme change."""
        self.connection_value.style().unpolish(self.connection_value)
        self.connection_value.style().polish(self.connection_value)
        for card in (self.video_card, self.image_card, self.mixed_card,
                     self.connection_card, self.today_card):
            card.refresh_theme()
        self.recent_empty.refresh_theme()
        self.task_progress.update()


__all__ = ["HomePage", "format_size"]
