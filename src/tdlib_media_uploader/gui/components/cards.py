# -*- coding: utf-8 -*-
"""Metric and launch cards used by the overview and history pages."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedLayout, QVBoxLayout, QWidget,
)

from .primitives import ElidedLabel, GlyphLabel
from ..theme import SPACE


class _CardButton(QPushButton):
    """Expose the complete card as one native button without changing its layout."""

    def __init__(self, card, content, title):
        super().__init__(card)
        self.setObjectName("cardAction")
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(card.clicked.emit)

        stack = QStackedLayout(card)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        stack.addWidget(content)
        stack.addWidget(self)
        stack.setCurrentWidget(self)
        card.setFocusProxy(self)
        card.setProperty("clickable", "true")

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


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
        compact: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("statCard")
        self.compact = bool(compact)
        content = QWidget() if clickable else self
        if clickable:
            content.setObjectName("cardContent")

        layout = QVBoxLayout(content)
        if compact:
            layout.setContentsMargins(SPACE["sm"] + 2, 9, SPACE["sm"] + 2, 9)
            layout.setSpacing(3)
        else:
            layout.setContentsMargins(SPACE["md"], 14, SPACE["md"], 14)
            layout.setSpacing(5)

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

        self.value_label = ElidedLabel(value) if value_object_name == "statusValue" else QLabel(value)
        self.value_label.setObjectName(value_object_name)
        if compact:
            self.value_label.setProperty("compact", "true")
        layout.addWidget(self.value_label)

        self.subtitle_label = QLabel(subtitle, content)
        self.subtitle_label.setObjectName("mutedLabel")
        self.subtitle_label.setWordWrap(not compact)
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)
        self._button = _CardButton(self, content, title) if clickable else None
        self._update_accessible_description()

    def _update_accessible_description(self):
        if self._button is not None:
            self._button.setAccessibleDescription(
                "。".join(filter(None, (self.value_label.text(), self.subtitle_label.text())))
            )

    def set_value(self, value: str, good: bool | None = None):
        self.value_label.setText(str(value))
        self._update_accessible_description()
        if good is not None:
            self.value_label.setProperty("good", good)
            self.value_label.style().unpolish(self.value_label)
            self.value_label.style().polish(self.value_label)

    def set_subtitle(self, text: str):
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))
        self._update_accessible_description()

    def refresh_theme(self):
        if self.icon is not None:
            self.icon.refresh_theme()


class ActionCard(QFrame):
    """Compact upload shortcut with native keyboard and screen-reader support."""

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
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        content = QWidget()
        content.setObjectName("cardContent")
        layout = QHBoxLayout(content)
        layout.setContentsMargins(16, 17, 14, 17)
        layout.setSpacing(12)
        tone = {"video": "accent", "image": "success", "mixed": "info"}.get(icon_name, "accent")
        if icon_name:
            self.icon_label = GlyphLabel(icon_name, 21, tone=tone)
            self.icon_label.setFixedSize(40, 40)
            self.icon_label.setObjectName("launchIcon")
            self.icon_label.setProperty("tone", tone)
        else:
            self.icon_label = QLabel(icon_text)
        layout.addWidget(self.icon_label)
        body = QVBoxLayout()
        body.setSpacing(4)
        header = QHBoxLayout()
        self.title_label = QLabel(title)
        self.title_label.setObjectName("launchTitle")
        header.addWidget(self.title_label)
        header.addStretch(1)
        if badge_text:
            badge = QLabel(badge_text)
            badge.setObjectName("actionCardBadge")
            header.addWidget(badge)
        self.arrow = GlyphLabel("chevron_right", 17, tone="neutral")
        body.addLayout(header)
        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("mutedLabel")
        self.desc_label.setWordWrap(False)
        body.addWidget(self.desc_label)
        layout.addLayout(body, 1)
        layout.addWidget(self.arrow)
        self._button = _CardButton(self, content, title)
        self._button.setAccessibleDescription("。".join(filter(None, (description, badge_text))))

    def refresh_theme(self):
        """Update glyph colours on theme change."""
        if isinstance(self.icon_label, GlyphLabel):
            self.icon_label.refresh_theme()
        self.arrow.refresh_theme()


__all__ = ["ActionCard", "StatCard"]
