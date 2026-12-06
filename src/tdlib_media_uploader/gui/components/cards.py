# -*- coding: utf-8 -*-
"""Metric and launch cards used by the overview and history pages."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from .primitives import GlyphLabel
from ..theme import SPACE


class StatCard(QFrame):
    """A single metric: quiet label, tabular figure, optional footnote."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        value: str = "—",
        subtitle: str = "",
        *,
        clickable: bool = False,
        icon_name: str = "",
        value_object_name: str = "statValue",
        parent=None,
    ):
        super().__init__(parent)
        self._clickable = bool(clickable)
        self.setObjectName("statCard")
        if self._clickable:
            self.setProperty("clickable", "true")
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["md"], SPACE["md"], SPACE["md"], SPACE["md"])
        layout.setSpacing(SPACE["2xs"])

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(SPACE["xs"])
        self.title_label = QLabel(title)
        self.title_label.setObjectName("metricChipLabel")
        top_row.addWidget(self.title_label)
        top_row.addStretch(1)
        self.icon = GlyphLabel(icon_name, 16, tone="neutral") if icon_name else None
        if self.icon is not None:
            top_row.addWidget(self.icon)
        layout.addLayout(top_row)

        self.value_label = QLabel(value)
        self.value_label.setObjectName(value_object_name)
        layout.addWidget(self.value_label)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("mutedLabel")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)

    def set_value(self, value: str, good: bool | None = None):
        self.value_label.setText(str(value))
        if good is not None:
            self.value_label.setProperty("good", good)
            self.value_label.style().unpolish(self.value_label)
            self.value_label.style().polish(self.value_label)

    def set_subtitle(self, text: str):
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))

    def refresh_theme(self):
        if self.icon is not None:
            self.icon.refresh_theme()

    def mousePressEvent(self, event):
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class ActionCard(QFrame):
    """A launch tile: tinted glyph, title, description, badge and an arrow cue."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        description: str,
        icon_text: str = "",
        badge_text: str = "",
        icon_name: str = "",
        *,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("statCard")
        self.setProperty("clickable", "true")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_name = icon_name
        self.icon_text = icon_text
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["md"], SPACE["md"], SPACE["md"], SPACE["md"])
        layout.setSpacing(SPACE["xs"])

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(SPACE["xs"])
        if icon_name:
            self.icon_label = GlyphLabel(icon_name, 20, tone="accent")
        elif icon_text:
            self.icon_label = QLabel(icon_text)
            self.icon_label.setObjectName("actionCardIcon")
        else:
            self.icon_label = None
        if self.icon_label is not None:
            header.addWidget(self.icon_label)
        header.addStretch(1)
        if badge_text:
            badge = QLabel(badge_text)
            badge.setObjectName("actionCardBadge")
            header.addWidget(badge)
        self.arrow = GlyphLabel("chevron_right", 16, tone="neutral")
        header.addWidget(self.arrow)
        layout.addLayout(header)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("sectionTitle")
        layout.addWidget(self.title_label)

        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("mutedLabel")
        self.desc_label.setWordWrap(True)
        layout.addWidget(self.desc_label)
        layout.addStretch(1)

    def refresh_theme(self):
        """Update glyph colours on theme change."""
        if isinstance(self.icon_label, GlyphLabel):
            self.icon_label.refresh_theme()
        self.arrow.refresh_theme()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


__all__ = ["ActionCard", "StatCard"]
