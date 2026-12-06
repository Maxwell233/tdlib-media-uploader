# -*- coding: utf-8 -*-
"""Status bar that elides long messages instead of stretching the window."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QStatusBar

from ..theme import THEME, TYPE

_DANGER_WORDS = ("失败", "错误", "无法", "不可用", "拒绝", "损坏")
_WARNING_WORDS = ("请", "等待", "正在", "暂停", "尚未")


def _tone_for(message: str) -> str:
    text = str(message or "")
    if any(word in text for word in _DANGER_WORDS):
        return "danger"
    if any(word in text for word in _WARNING_WORDS):
        return "warning"
    return "neutral"


class AppStatusBar(QStatusBar):
    """Paints the current message itself so it can be elided and toned.

    ``currentMessage()`` keeps returning the full text, so existing callers and
    assertions are unaffected -- only the rendering is clipped.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setContentsMargins(0, 0, 0, 0)
        self._tone = ""

    def showMessage(self, text: str, timeout: int = 0):
        self._tone = ""
        super().showMessage(text, timeout)
        self.update()

    def show_message(self, text: str, tone: str = "", timeout: int = 0):
        """Show a message with an explicit tone (``danger`` / ``warning`` / ``success``)."""
        self._tone = tone
        super().showMessage(text, timeout)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor(THEME.bg_sidebar))
        painter.setPen(QPen(QColor(THEME.border_subtle), 1.0))
        painter.drawLine(rect.left(), rect.top(), rect.right(), rect.top())

        message = self.currentMessage()
        if not message:
            painter.end()
            return

        tone = self._tone or _tone_for(message)
        dot_colour = QColor({
            "danger": THEME.danger,
            "warning": THEME.warning,
            "success": THEME.success,
        }.get(tone, THEME.text_dim))
        font = QFont()
        font.setPixelSize(TYPE["caption"])
        painter.setFont(font)
        metrics = QFontMetrics(font)

        left = 16
        available = max(40, rect.width() - left - 16)
        elided = metrics.elidedText(message, Qt.TextElideMode.ElideMiddle, available)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_colour)
        painter.drawEllipse(QRectF(left, rect.center().y() - 3, 6, 6))
        painter.setPen(QColor(THEME.text_muted if tone == "neutral" else THEME.text_secondary))
        painter.drawText(
            QRectF(left + 14, rect.top(), available - 14, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )
        painter.end()


__all__ = ["AppStatusBar"]
