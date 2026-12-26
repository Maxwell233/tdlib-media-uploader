# -*- coding: utf-8 -*-
"""Compact status bar with a keyboard-accessible view of the full message."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QPushButton, QStatusBar

from ..theme import THEME
from .primitives import show_text_details

_DANGER_WORDS = ("失败", "错误", "无法", "不可用", "拒绝", "损坏")
_WARNING_WORDS = ("请", "等待", "正在", "暂停", "尚未")


def _tone_for(message: str) -> str:
    if any(word in message for word in _DANGER_WORDS):
        return "danger"
    if any(word in message for word in _WARNING_WORDS):
        return "warning"
    return "neutral"


class AppStatusBar(QStatusBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self._tone = ""
        self._detail = QPushButton("状态详情")
        self._detail.setObjectName("statusDetailButton")
        self._detail.setEnabled(False)
        self._detail.clicked.connect(self._show_details)
        self._sync_detail_width()
        self.addPermanentWidget(self._detail)
        self.messageChanged.connect(self._message_changed)

    def _sync_detail_width(self):
        """Reserve enough room for the full label so CJK glyphs never clip."""
        text = self._detail.text()
        metrics = self._detail.fontMetrics()
        width = max(metrics.horizontalAdvance(text), metrics.boundingRect(text).width())
        self._detail.setMinimumWidth(width + 30)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_detail_width()

    def showMessage(self, text: str, timeout: int = 0):
        self.show_message(text, timeout=timeout)

    def show_message(self, text: str, tone: str = "", timeout: int = 0):
        changed_tone = tone != self._tone
        self._tone = tone
        super().showMessage(text, timeout)
        if changed_tone:
            self.update()

    def _message_changed(self, message):
        self.setAccessibleName(message or "状态栏")
        self._detail.setEnabled(bool(message))

    def _show_details(self):
        message = self.currentMessage()
        if message:
            show_text_details(self, "状态详情", message)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor(THEME.bg_sidebar))
        painter.setPen(QColor(THEME.border_subtle))
        painter.drawLine(rect.topLeft(), rect.topRight())

        message = self.currentMessage()
        if message:
            tone = self._tone or _tone_for(message)
            color = {
                "danger": THEME.danger_text,
                "warning": THEME.warning_text,
                "success": THEME.success_text,
            }.get(tone, THEME.text_muted)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(16, rect.center().y() - 3, 6, 6))
            painter.setPen(QColor(color))
            painter.setFont(self.font())
            text_rect = rect.adjusted(30, 0, self._detail.x() - rect.width() - 8, 0)
            text = self.fontMetrics().elidedText(
                " ".join(message.splitlines()), Qt.TextElideMode.ElideMiddle, text_rect.width()
            )
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.end()


__all__ = ["AppStatusBar"]
