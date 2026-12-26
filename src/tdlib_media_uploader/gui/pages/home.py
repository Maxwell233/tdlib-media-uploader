# -*- coding: utf-8 -*-
"""Overview page: media shortcuts, live transfer status and upload history."""

from __future__ import annotations

from ...i18n import tr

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
    Hairline,
    Panel,
    ProgressRail,
    StatusPill,
)
from ..icons import get_svg_icon
from ..theme import SPACE
from ..tools import format_size, kind_label

#: Connection labels that mean "working on it" rather than "idle".
_BUSY_WORDS = (tr("等待"), tr("正在"), tr("需要登录"), tr("连接"), tr("同步"), tr("关闭"))
#: Checked first, because "未连接" also contains "连接".
_IDLE_WORDS = (tr("未连接"), tr("已断开"), tr("已关闭"), tr("离线"))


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
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["md"])

        header = PageHeader(tr("工作区"), tr("工作概览"), tr("选择媒体类型，开始新的上传。"))
        self.task_open_button = QPushButton(tr("查看任务中心"))
        self.task_open_button.setObjectName("secondaryButton")
        self.task_open_button.setIcon(get_svg_icon("task", size=16))
        self.task_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.task_open_button.clicked.connect(self.open_task_center)
        from ...i18n import label
        self.automation = QPushButton(label("自动上传", "Automation"))
        self.metadata_button = QPushButton(label("媒体元数据", "Metadata"))
        header.actions.addWidget(self.metadata_button)
        header.actions.addWidget(self.automation)
        header.actions.addWidget(self.task_open_button)
        layout.addWidget(header)
        layout.addWidget(self._build_launch_section())
        layout.addWidget(self._build_status_row())
        self.trends = QLabel()
        self.trends.setWordWrap(True)
        layout.addWidget(self.trends)
        layout.addWidget(self._build_recent_panel(), 1)

        self.set_connection(tr("未连接"), False)
        self.set_task_idle()
        self.set_recent(None)

    # -- construction --------------------------------------------------
    def _build_launch_section(self) -> QWidget:
        container = QWidget()
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(SPACE["md"])
        self.video_card = ActionCard(tr("视频上传"), tr("按月份或数量分组"), icon_name="video")
        self.image_card = ActionCard(tr("图片上传"), tr("按名称或时间排序"), icon_name="image")
        self.mixed_card = ActionCard(tr("混合上传"), tr("按文件夹混合编组"), icon_name="mixed")
        self.video_card.clicked.connect(lambda: self.start_upload.emit("video"))
        self.image_card.clicked.connect(lambda: self.start_upload.emit("image"))
        self.mixed_card.clicked.connect(lambda: self.start_upload.emit("mixed"))

        for column, card in enumerate((self.video_card, self.image_card, self.mixed_card)):
            grid.addWidget(card, 0, column)
            grid.setColumnStretch(column, 1)
        return container

    def _build_status_row(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("surfaceCard")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(0)
        layout.addLayout(row)
        self.task_card = StatCard(tr("当前任务"), icon_name="task", value_object_name="statusValue")
        self.task_value = self.task_card.value_label
        self.connection_card = StatCard(
            tr("Telegram 连接状态"), tr("未连接"), tr("前往设置检查连接"),
            clickable=True, icon_name="telegram", value_object_name="statusValue",
        )
        self.connection_value = self.connection_card.value_label
        self.connection_card.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self.connection_card.clicked.connect(self.open_settings)
        self.today_card = StatCard(
            tr("最近扫描"), tr("尚未扫描"), tr("扫描后显示文件数和大小"), icon_name="search",
            value_object_name="statusValue",
        )
        self.today_value = self.today_card.value_label
        for index, card in enumerate((self.task_card, self.connection_card, self.today_card)):
            if index:
                row.addWidget(Hairline(vertical=True))
            card.setObjectName("summaryColumn")
            row.addWidget(card, 1)

        self.progress_row = QWidget()
        self.progress_row.setObjectName("cardContent")
        progress = QHBoxLayout(self.progress_row)
        progress.setContentsMargins(16, 0, 16, 14)
        progress.setSpacing(16)
        self.task_progress = ProgressRail()
        self.task_progress.setAccessibleName(tr("当前上传进度"))
        self.task_progress.setRange(0, 1000)
        self.task_progress.setValue(0)
        self.task_metrics = QLabel()
        self.task_metrics.setTextFormat(Qt.TextFormat.PlainText)
        self.task_metrics.setObjectName("monoLabel")
        progress.addWidget(self.task_progress, 1)
        progress.addWidget(self.task_metrics)
        layout.addWidget(self.progress_row)
        return panel

    def _build_recent_panel(self) -> Panel:
        panel = Panel(tr("最近上传"))
        self.recent_open_button = QPushButton(tr("全部记录"))
        self.recent_open_button.setObjectName("ghostButton")
        self.recent_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_open_button.clicked.connect(self.open_history)
        panel.add_header_widget(self.recent_open_button)

        self.recent_empty = EmptyState(
            "history", tr("还没有上传记录"), tr("上传完成后，最近的任务会显示在这里。")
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
            self.recent_empty.set_text(tr("上传记录不可用"), tr("可在历史记录页刷新并查看读取状态。"))
        else:
            self.recent_empty.set_text(tr("还没有上传记录"), tr("上传完成后，最近的任务会显示在这里。"))
        from datetime import date, timedelta
        from ...core.archive import stats
        from ...i18n import label
        try:
            rows = stats() if records else []
            parts = []
            for days in (1, 7, 30):
                counts = [(n, size or 0) for d,n,size in rows if d >= str(date.today() - timedelta(days=days-1))]
                parts.append(f"{days}d · {sum(n for n,_ in counts)} / {sum(s for _,s in counts)/2**30:.2f} GiB")
            self.trends.setText(label("已确认文件   ", "Confirmed files   ") + "    ".join(parts) if rows else "")
        except (OSError, RuntimeError):
            self.trends.clear()
        self.trends.setVisible(bool(self.trends.text()))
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
        label = tr("已跳过") if skipped else (tr("成功") if success else tr("未完成"))

        if record.get("outcome") == "WINDOW_CLOSED":
            from ...i18n import label as text
            label, tone = text("等待下一时段", "Next window"), "neutral"
        row = QFrame()
        row.setObjectName("recentEntry")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 11, 0, 11)
        layout.setSpacing(SPACE["sm"])

        kind = QLabel(kind_label(record.get("kind", "")))
        kind.setObjectName("valueLabel")
        kind.setFixedWidth(40)
        layout.addWidget(kind)

        source = ElidedLabel(str(record.get("source_dir", "") or "—"))
        source.setObjectName("monoLabel")
        layout.addWidget(source, 1)

        detail = QLabel(
            tr('{0} 个 · {1}').format(record.get('total_files', 0), self._size_formatter(record.get('total_bytes', 0)))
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
        self.today_card.set_subtitle(tr("最近扫描的文件总量"))
        self.today_value.setText(
            tr('{0} 个文件 · {1}').format(result['total_files'], self._size_formatter(result['total_bytes']))
        )

    def clear_scan(self):
        self.today_value.setText(tr("尚未扫描"))
        self.today_card.set_subtitle(tr("扫描后显示文件数和大小"))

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
            account or (tr("可以发送到 Telegram") if good else tr("前往设置检查连接"))
        )

    def _set_task_state(self, tone: str, title: str, hint: str):
        self.task_card.icon.set_glyph("inflight" if tone == "warning" else "task", tone)
        self.task_card.set_value(title)
        self.task_card.set_subtitle(hint)

    def set_task_running(self, kind: str, summary: str = ""):
        self._set_task_state(
            "accent",
            tr('{0}上传中').format(kind_label(kind)),
            summary or tr("正在向 Telegram 发送媒体"),
        )
        self.task_progress.setValue(0)
        self.progress_row.show()
        self.task_metrics.setText(tr("等待首个进度回报…"))

    def set_task_progress(self, current: int, total: int, speed: str = "", eta: str = ""):
        parts = [tr('{0} / {1} 个文件').format(current, total)]
        if speed:
            parts.append(speed)
        if eta:
            parts.append(tr('剩余 {0}').format(eta))
        self.task_metrics.setText("   ·   ".join(parts))
        self.task_card.set_subtitle(tr("正在向 Telegram 发送媒体"))
        if total > 0:
            self.task_progress.setValue(int(round(max(0.0, min(1.0, current / total)) * 1000)))
        self.progress_row.show()

    def set_task_idle(self, *, queued_count: int = 0, blocked: bool = False):
        self.progress_row.hide()
        self.task_progress.setValue(0)
        if blocked:
            self._set_task_state(
                "warning", tr("队列需要处理"), tr("前往任务中心处理待核对任务")
            )
        elif queued_count > 0:
            self._set_task_state(
                "accent", tr('{0} 个任务等待上传').format(queued_count), tr("前往任务中心查看队列")
            )
        else:
            self._set_task_state("neutral", tr("队列空闲"), tr("暂无正在上传的文件"))

    def refresh_theme(self):
        """Re-polish connection and dynamic values on theme change."""
        self.connection_value.style().unpolish(self.connection_value)
        self.connection_value.style().polish(self.connection_value)
        for card in (self.video_card, self.image_card, self.mixed_card,
                     self.connection_card, self.today_card):
            card.refresh_theme()
        self.recent_empty.refresh_theme()
        self.task_card.refresh_theme()
        self.task_open_button.setIcon(get_svg_icon("task", size=16))
        self.task_progress.update()


__all__ = ["HomePage", "format_size"]
