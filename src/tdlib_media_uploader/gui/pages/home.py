# -*- coding: utf-8 -*-
"""Overview page: launch shortcuts, live status cards, quick actions and recent history."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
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
    StatusPill,
)
from ..icons import get_svg_icon
from ..theme import SPACE
from ..tools import format_size, kind_label

#: Connection labels that mean "working on it" rather than "idle".
_BUSY_WORDS = ("等待", "正在", "需要登录", "连接", "同步", "关闭")
#: Checked first, because "未连接" also contains "连接".
_IDLE_WORDS = ("未连接", "已断开", "已关闭", "离线")


class HomePage(QWidget):
    """Dashboard rendering application state with immediate upload entrypoints."""

    start_upload = Signal(str)
    open_upload = Signal()
    open_settings = Signal()
    open_task_center = Signal()
    open_history = Signal()
    open_inflight = Signal()
    open_toc = Signal()
    open_title = Signal()
    open_messages = Signal()
    open_metadata = Signal()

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
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["md"])

        header = PageHeader("概览", "工作概览", "选择媒体类型开始上传，或查看实时状态与最近记录。")
        self.upload_button = QPushButton("媒体上传")
        self.upload_button.setObjectName("primaryButton")
        self.upload_button.setIcon(get_svg_icon("upload", size=13))
        self.upload_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.upload_button.clicked.connect(self.open_upload)
        self.task_open_button = QPushButton("任务中心")
        self.task_open_button.setObjectName("secondaryButton")
        self.task_open_button.setIcon(get_svg_icon("task", size=13))
        self.task_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.task_open_button.clicked.connect(self.open_task_center)
        header.actions.addWidget(self.upload_button)
        header.actions.addWidget(self.task_open_button)
        layout.addWidget(header)
        layout.addWidget(self._build_launch_section())
        layout.addWidget(self._build_status_section())
        layout.addWidget(self._build_recent_panel(), 1)

        self.set_connection("未连接", False)
        self.set_task_idle()
        self.set_recent(None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        columns = 3 if width >= 820 else (2 if width >= 560 else 1)
        if columns == self._cards_columns:
            return
        self._cards_columns = columns
        for index, card in enumerate(self._launch_cards):
            self._launch_grid.removeWidget(card)
        for index, card in enumerate(self._status_cards):
            self._status_grid.removeWidget(card)
        for index, card in enumerate(self._launch_cards):
            self._launch_grid.addWidget(card, index // columns, index % columns)
        for index, card in enumerate(self._status_cards):
            self._status_grid.addWidget(card, index // columns, index % columns)
        for col in range(3):
            self._launch_grid.setColumnStretch(col, 1 if col < columns else 0)
            self._status_grid.setColumnStretch(col, 1 if col < columns else 0)

    # -- construction --------------------------------------------------
    def _build_launch_section(self) -> QWidget:
        container = QWidget()
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE["sm"])

        heading = QHBoxLayout()
        heading.setContentsMargins(2, 0, 0, 0)
        heading.setSpacing(SPACE["xs"])
        title = QLabel("开始上传")
        title.setObjectName("sectionTitle")
        hint = QLabel("选择媒体类型，自动扫描分组并生成标题")
        hint.setObjectName("mutedLabel")
        heading.addWidget(title)
        heading.addWidget(hint)
        heading.addStretch(1)
        column.addLayout(heading)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(SPACE["sm"])
        self.video_card = ActionCard("视频上传", "按月份或数量分组", icon_name="video")
        self.image_card = ActionCard("图片上传", "按名称或时间排序", icon_name="image")
        self.mixed_card = ActionCard("混合上传", "按文件夹混合编组", icon_name="mixed")
        self.video_card.clicked.connect(lambda: self.start_upload.emit("video"))
        self.image_card.clicked.connect(lambda: self.start_upload.emit("image"))
        self.mixed_card.clicked.connect(lambda: self.start_upload.emit("mixed"))

        self._launch_grid = grid
        self._launch_cards = (self.video_card, self.image_card, self.mixed_card)
        for column_index, card in enumerate(self._launch_cards):
            grid.addWidget(card, 0, column_index)
            grid.setColumnStretch(column_index, 1)
        column.addLayout(grid)
        return container

    def _build_status_section(self) -> QWidget:
        container = QWidget()
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE["sm"])

        cards_row = QGridLayout()
        cards_row.setContentsMargins(0, 0, 0, 0)
        cards_row.setHorizontalSpacing(SPACE["sm"])
        cards_row.setVerticalSpacing(SPACE["sm"])
        self.task_card = StatCard("当前任务", icon_name="task", value_object_name="statusValue")
        self.task_value = self.task_card.value_label
        self.connection_card = StatCard(
            "Telegram 连接状态", "未连接", "前往设置检查连接",
            clickable=True, icon_name="telegram", value_object_name="statusValue",
        )
        self.connection_value = self.connection_card.value_label
        self.connection_card.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self.connection_card.clicked.connect(self.open_settings)
        self.today_card = StatCard(
            "最近扫描", "尚未扫描", "扫描后显示文件数和大小", icon_name="search",
            value_object_name="statusValue",
        )
        self.today_value = self.today_card.value_label
        self._status_cards = (self.task_card, self.connection_card, self.today_card)
        self._status_grid = cards_row
        self._cards_columns = 3
        for index, card in enumerate(self._status_cards):
            cards_row.addWidget(card, 0, index)
            cards_row.setColumnStretch(index, 1)
        column.addLayout(cards_row)

        self.progress_row = QFrame()
        self.progress_row.setObjectName("progressBox")
        progress = QHBoxLayout(self.progress_row)
        progress.setContentsMargins(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"])
        progress.setSpacing(SPACE["sm"])
        self.task_progress = ProgressRail(thickness=8)
        self.task_progress.setAccessibleName("当前上传进度")
        self.task_progress.setRange(0, 1000)
        self.task_progress.setValue(0)
        self.task_metrics = QLabel()
        self.task_metrics.setTextFormat(Qt.TextFormat.PlainText)
        self.task_metrics.setObjectName("monoLabel")
        progress.addWidget(self.task_progress, 1)
        progress.addWidget(self.task_metrics)
        column.addWidget(self.progress_row)

        quick = QHBoxLayout()
        quick.setContentsMargins(2, 0, 2, 0)
        quick.setSpacing(SPACE["xs"])
        quick_label = QLabel("快捷操作")
        quick_label.setObjectName("mutedLabel")
        quick.addWidget(quick_label)
        quick.addStretch(1)
        self.inflight_button = QPushButton("未确认上传")
        self.inflight_button.setObjectName("compactButton")
        self.inflight_button.setIcon(get_svg_icon("inflight", size=12))
        self.inflight_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inflight_button.clicked.connect(self.open_inflight)
        self.history_button = QPushButton("历史记录")
        self.history_button.setObjectName("compactButton")
        self.history_button.setIcon(get_svg_icon("history", size=12))
        self.history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_button.clicked.connect(self.open_history)
        self.messages_button = QPushButton("消息管理")
        self.messages_button.setObjectName("compactButton")
        self.messages_button.setIcon(get_svg_icon("telegram", size=12))
        self.messages_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.messages_button.setToolTip("视频标题编辑与目录生成：编辑 Album 标题、生成并更新目录消息")
        self.messages_button.clicked.connect(self.open_messages)
        self.metadata_button = QPushButton("媒体元数据")
        self.metadata_button.setObjectName("compactButton")
        self.metadata_button.setIcon(get_svg_icon("info", size=12))
        self.metadata_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.metadata_button.setToolTip("使用内置 ExifTool 查看并导出视频/图片的完整 EXIF 元数据")
        self.metadata_button.clicked.connect(self.open_metadata)
        self.settings_button = QPushButton("设置与诊断")
        self.settings_button.setObjectName("compactButton")
        self.settings_button.setIcon(get_svg_icon("settings", size=12))
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(self.open_settings)
        for button in (
            self.inflight_button, self.history_button, self.messages_button,
            self.metadata_button, self.settings_button,
        ):
            quick.addWidget(button)
        column.addLayout(quick)
        return container

    def _build_recent_panel(self) -> Panel:
        panel = Panel("最近上传")
        self.recent_open_button = QPushButton("全部记录")
        self.recent_open_button.setObjectName("ghostButton")
        self.recent_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_open_button.clicked.connect(self.open_history)
        panel.add_header_widget(self.recent_open_button)

        self.recent_empty = EmptyState(
            "history", "还没有上传记录", "上传完成后，最近的任务会显示在这里。"
        )
        panel.body.addWidget(self.recent_empty, 1)

        self.recent_rows = QWidget()
        self.recent_rows.setObjectName("cardContent")
        rows_layout = QVBoxLayout(self.recent_rows)
        rows_layout.setContentsMargins(0, 0, 0, 0)
        rows_layout.setSpacing(0)
        self._recent_layout = rows_layout
        panel.body.addWidget(self.recent_rows)
        rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        return panel

    # -- recent history ------------------------------------------------
    def set_recent(self, records: list[dict] | None):
        """Show the recent part of the same snapshot used by HistoryPage."""
        if records is None:
            self.recent_empty.set_text("上传记录不可用", "可在历史记录页刷新并查看读取状态。")
        else:
            self.recent_empty.set_text("还没有上传记录", "上传完成后，最近的任务会显示在这里。")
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
        tone = "neutral" if skipped else ("success" if success else "warning")
        label = "已跳过" if skipped else ("成功" if success else "未完成")

        row = QFrame()
        row.setObjectName("recentEntry")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 11, 0, 11)
        layout.setSpacing(SPACE["sm"])

        kind = QLabel(kind_label(record.get("kind", "")))
        kind.setObjectName("recordKindChip")
        kind.setAlignment(Qt.AlignmentFlag.AlignCenter)
        kind.setMinimumWidth(46)
        layout.addWidget(kind)

        source = ElidedLabel(str(record.get("source_dir", "") or "—"))
        source.setObjectName("monoLabel")
        layout.addWidget(source, 1)

        detail = QLabel(
            f"{record.get('total_files', 0)} 个 · {self._size_formatter(record.get('total_bytes', 0))}"
        )
        detail.setObjectName("mutedLabel")
        layout.addWidget(detail)

        when = record.get("finished_at") or record.get("started_at")
        if when:
            try:
                local = datetime.fromisoformat(str(when)).astimezone()
                display = local.strftime("%Y-%m-%d %H:%M")
            except (ValueError, OverflowError, OSError):
                display = "—"
            timestamp = QLabel(display)
            timestamp.setToolTip(str(when))
            timestamp.setObjectName("mutedLabel")
            timestamp.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(timestamp)
        result = StatusPill(label, tone)
        result.setFixedWidth(72)
        layout.addWidget(result)
        return row

    # -- state ---------------------------------------------------------
    def update_scan(self, result: dict):
        self.today_card.set_subtitle("最近扫描的文件总量")
        self.today_value.setText(
            f"{result['total_files']} 个文件 · {self._size_formatter(result['total_bytes'])}"
        )

    def clear_scan(self):
        self.today_value.setText("尚未扫描")
        self.today_card.set_subtitle("扫描后显示文件数和大小")

    def set_connection(self, text: str, good: bool = False, *, account: str = ""):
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
            account or ("可以发送到 Telegram" if good else "前往设置检查连接")
        )

    def _set_task_state(self, tone: str, title: str, hint: str):
        self.task_card.icon.set_glyph("inflight" if tone == "warning" else "task", tone)
        self.task_card.set_value(title)
        self.task_card.set_subtitle(hint)

    def set_task_running(self, kind: str, summary: str = ""):
        self._set_task_state(
            "accent",
            f"{kind_label(kind)}上传中",
            summary or "正在向 Telegram 发送媒体",
        )
        self.task_progress.setValue(0)
        self.progress_row.show()
        self.task_metrics.setText("等待首个进度回报…")

    def set_task_progress(self, current: int, total: int, speed: str = "", eta: str = ""):
        parts = [f"{current} / {total} 个文件"]
        if speed:
            parts.append(speed)
        if eta:
            parts.append(f"剩余 {eta}")
        self.task_metrics.setText("   ·   ".join(parts))
        self.task_card.set_subtitle("正在向 Telegram 发送媒体")
        if total > 0:
            self.task_progress.setValue(int(round(max(0.0, min(1.0, current / total)) * 1000)))
        self.progress_row.show()

    def set_task_idle(self, *, queued_count: int = 0, blocked: bool = False):
        self.progress_row.hide()
        self.task_progress.setValue(0)
        if blocked:
            self._set_task_state(
                "warning", "队列需要处理", "前往任务中心处理待核对任务"
            )
        elif queued_count > 0:
            self._set_task_state(
                "accent", f"{queued_count} 个任务等待上传", "前往任务中心查看队列"
            )
        else:
            self._set_task_state("neutral", "队列空闲", "暂无正在上传的文件")

    def refresh_theme(self):
        """Re-polish connection and dynamic values on theme change."""
        self.connection_value.style().unpolish(self.connection_value)
        self.connection_value.style().polish(self.connection_value)
        for card in (self.video_card, self.image_card, self.mixed_card,
                     self.connection_card, self.today_card):
            card.refresh_theme()
        self.recent_empty.refresh_theme()
        self.task_card.refresh_theme()
        self.upload_button.setIcon(get_svg_icon("upload", size=13))
        self.task_open_button.setIcon(get_svg_icon("task", size=13))
        self.inflight_button.setIcon(get_svg_icon("inflight", size=12))
        self.history_button.setIcon(get_svg_icon("history", size=12))
        self.messages_button.setIcon(get_svg_icon("telegram", size=12))
        self.settings_button.setIcon(get_svg_icon("settings", size=12))
        self.task_progress.update()


__all__ = ["HomePage", "format_size"]
