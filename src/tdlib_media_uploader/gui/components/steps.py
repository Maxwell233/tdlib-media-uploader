# -*- coding: utf-8 -*-
"""Three-step progress rail used by the upload workbench.

Painted directly so it follows :data:`theme.THEME` on every repaint and stays
crisp at fractional device pixel ratios.  States are ``done``, ``active`` and
``todo``; each step can update its secondary hint without rebuilding widgets.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..theme import FONT_MONO, RADIUS, THEME, TYPE


class StepRail(QWidget):
    """Horizontal ``1 → 2 → 3`` progress rail with per-step state and hints."""

    def __init__(self, steps: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self._titles = [str(title) for title, _ in steps]
        self._hints = [str(hint) for _, hint in steps]
        self._states = ["todo"] * len(steps)
        self.setAccessibleName("上传步骤")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Two-tier layout: circles and the connector occupy the top row,
        # while title and hint sit below their own circle.  The connector can
        # never cross the text at any column width or font scale.
        self.setFixedHeight(self.sizeHint().height())

    def sizeHint(self) -> QSize:
        return QSize(360, 86)

    def set_current(self, active_index: int, hints: list[str] | None = None):
        """Mark steps before ``active_index`` as done and the rest as todo."""
        states = ["todo"] * len(self._titles)
        for index in range(len(states)):
            if index < active_index:
                states[index] = "done"
            elif index == active_index:
                states[index] = "active"
        self.set_states(states, hints)

    def set_states(self, states: list[str], hints: list[str] | None = None):
        new_hints = list(self._hints)
        if hints is not None:
            for index, hint in enumerate(hints[: len(new_hints)]):
                new_hints[index] = str(hint)
        changed = states != self._states or new_hints != self._hints
        self._states = list(states[: len(self._titles)])
        self._hints = new_hints
        if changed:
            self.update()

    def state_text(self, index: int) -> str:
        return self._states[index] if 0 <= index < len(self._states) else "todo"

    @staticmethod
    def _layout(rect: QRectF, count: int):
        """Return circle centers, title/hint rectangles and circle radius."""

        column = rect.width() / count
        radius = 11.0
        circle_top = 8.0
        centers = [
            QPointF(rect.left() + column * index + 22, rect.top() + circle_top + radius)
            for index in range(count)
        ]
        title_rects = [
            QRectF(rect.left() + column * index + 14, rect.top() + 38, max(0.0, column - 28), 22)
            for index in range(count)
        ]
        hint_rects = [
            QRectF(rect.left() + column * index + 14, rect.top() + 61, max(0.0, column - 28), 20)
            for index in range(count)
        ]
        return centers, title_rects, hint_rects, radius

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            count = len(self._titles)
            if count == 0:
                return
            rect = QRectF(self.rect())
            centers, title_rects, hint_rects, radius = self._layout(rect, count)
            title_font = QFont()
            title_font.setPixelSize(TYPE["body-lg"])
            hint_font = QFont()
            hint_font.setPixelSize(TYPE["micro"])
            mono_font = QFont()
            mono_font.setFamily(FONT_MONO.split(",")[0].strip().strip('"'))
            mono_font.setPixelSize(TYPE["caption"])
            mono_font.setBold(True)

            # Connector track between consecutive steps (top row only).
            for index in range(count - 1):
                start = centers[index]
                end = centers[index + 1]
                done = self._states[index] == "done"
                pen = QPen(QColor(THEME.accent if done else THEME.border_subtle), 2.0)
                painter.setPen(pen)
                painter.drawLine(QPointF(start.x() + radius + 6, start.y()), QPointF(end.x() - radius - 6, end.y()))

            for index in range(count):
                center = centers[index]
                state = self._states[index] if index < len(self._states) else "todo"
                circle = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
                painter.setPen(Qt.PenStyle.NoPen)
                if state == "done":
                    fill = QColor(THEME.success_fill)
                    ring = QColor(THEME.success_text)
                    numeral = "#ffffff"
                    title_color = QColor(THEME.text_secondary)
                elif state == "active":
                    fill = QColor(THEME.accent_fill)
                    ring = QColor(THEME.border_focus)
                    numeral = QColor(THEME.accent_text).name()
                    title_color = QColor(THEME.text_primary)
                else:
                    fill = QColor(THEME.bg_inset)
                    ring = QColor(THEME.border_card)
                    numeral = QColor(THEME.text_muted).name()
                    title_color = QColor(THEME.text_muted)
                painter.setBrush(fill)
                if state == "todo":
                    painter.setPen(QPen(ring, 1.2))
                else:
                    painter.setPen(QPen(ring, 1.4))
                painter.drawEllipse(circle)

                painter.setPen(QColor(numeral))
                painter.setFont(mono_font)
                painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, str(index + 1))

                title_rect = title_rects[index]
                title_width = int(title_rect.width())
                title_font.setBold(state == "active")
                painter.setFont(title_font)
                painter.setPen(title_color)
                title = QFontMetrics(title_font).elidedText(
                    self._titles[index], Qt.TextElideMode.ElideRight, title_width
                )
                painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)

                hint_rect = hint_rects[index]
                hint_font.setBold(False)
                painter.setFont(hint_font)
                hint_colour = QColor(
                    THEME.success_text if state == "done" else THEME.accent_on_surface
                    if state == "active" else THEME.text_muted
                )
                painter.setPen(hint_colour)
                hint = QFontMetrics(hint_font).elidedText(
                    self._hints[index], Qt.TextElideMode.ElideRight, int(hint_rect.width())
                )
                painter.drawText(hint_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, hint)

            painter.setPen(QPen(QColor(THEME.border_subtle), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS["lg"], RADIUS["lg"])
        finally:
            painter.end()


class StepPill(QWidget):
    """One-line, zero-extra-row step indicator for compact page headers.

    Unlike :class:`StepRail`, this lives inside the existing ``PageHeader``
    action row so it consumes no vertical space of its own.  The active step is
    highlighted; the per-step hints are exposed as tooltips.
    """

    def __init__(self, steps: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self._titles = [str(title) for title, _ in steps]
        self._hints = [str(hint) for _, hint in steps]
        self._active = 0
        self.setFixedHeight(24)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("当前步骤")
        self.setToolTip(" → ".join(self._titles))

    def set_current(self, active_index: int, hints: list[str] | None = None):
        if hints is not None:
            for index, hint in enumerate(hints[: len(self._hints)]):
                self._hints[index] = str(hint)
        active = max(0, min(max(0, len(self._titles) - 1), int(active_index)))
        if active != self._active:
            self._active = active
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            font = QFont()
            font.setPixelSize(TYPE["micro"])
            metrics = QFontMetrics(font)
            parts = [f"{index + 1}. {title}" for index, title in enumerate(self._titles)]
            widths = [metrics.horizontalAdvance(part) + 14 for part in parts]
            sep = " › "
            sep_width = metrics.horizontalAdvance(sep)
            total = sum(widths) + sep_width * max(0, len(parts) - 1)
            x = 0.0
            for index, (part, width) in enumerate(zip(parts, widths)):
                rect = QRectF(x, 1.0, width, 22.0)
                active = index == self._active
                done = index < self._active
                if active:
                    painter.setPen(QPen(QColor(THEME.border_focus), 1.0))
                    painter.setBrush(QColor(THEME.accent_fill))
                elif done:
                    painter.setPen(QPen(QColor(THEME.border_subtle), 1.0))
                    painter.setBrush(QColor(THEME.success_bg))
                else:
                    painter.setPen(QPen(QColor(THEME.border_card), 1.0))
                    painter.setBrush(QColor(THEME.bg_inset))
                painter.drawRoundedRect(rect, 11.0, 11.0)
                font.setBold(active)
                painter.setFont(font)
                painter.setPen(QColor(
                    THEME.accent_text if active else
                    THEME.success_text if done else THEME.text_muted
                ))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, part)
                x += width
                if index < len(parts) - 1:
                    font.setBold(False)
                    painter.setFont(font)
                    painter.setPen(QColor(THEME.text_muted))
                    painter.drawText(QRectF(x, 1.0, sep_width, 22.0),
                                     Qt.AlignmentFlag.AlignCenter, sep)
                    x += sep_width
            self.setToolTip("\n".join(
                f"{index + 1}. {title}：{hint}"
                for index, (title, hint) in enumerate(zip(self._titles, self._hints))
            ))
        finally:
            painter.end()

    def sizeHint(self) -> QSize:
        font = QFont()
        font.setPixelSize(TYPE["micro"])
        metrics = QFontMetrics(font)
        widths = [metrics.horizontalAdvance(f"{i + 1}. {t}") + 14
                  for i, t in enumerate(self._titles)]
        sep = metrics.horizontalAdvance(" › ")
        return QSize(int(sum(widths) + sep * max(0, len(widths) - 1)), 24)


__all__ = ["StepPill", "StepRail"]
