# -*- coding: utf-8 -*-
"""Reusable multi-select row for Telegram-native caption text styles."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QPalette, QTextDocument
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QStyle, QStyledItemDelegate, QWidget,
)

from ...core.caption_style import STYLE_LABELS, STYLE_ORDER, caption_html, normalize_styles
from ..theme import SPACE


class CaptionStyleRow(QWidget):
    """Select Telegram text styles for one caption segment (heading or files)."""

    changed = Signal()

    def __init__(self, label: str = "样式", parent=None):
        super().__init__(parent)
        self._loading = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        caption = QLabel(label)
        caption.setObjectName("mutedLabel")
        caption.setFixedWidth(72)
        layout.addWidget(caption)

        self.checks: dict[str, QCheckBox] = {}
        for name in STYLE_ORDER:
            box = QCheckBox(STYLE_LABELS[name])
            box.setObjectName("captionStyleChip")
            box.setCursor(Qt.CursorShape.PointingHandCursor)
            box.setToolTip(
                "等宽代码不能与其余样式组合"
                if name == "code" else "可与其他样式组合，写回 Telegram 后按同样样式显示"
            )
            box.toggled.connect(self._on_toggle)
            self.checks[name] = box
            layout.addWidget(box)
        layout.addStretch(1)

    def _on_toggle(self, _checked: bool):
        if self._loading:
            return
        if self.checks["code"].isChecked():
            self._loading = True
            try:
                for name, box in self.checks.items():
                    if name != "code" and box.isChecked():
                        box.setChecked(False)
            finally:
                self._loading = False
        self.changed.emit()

    def styles(self) -> tuple[str, ...]:
        return normalize_styles(name for name, box in self.checks.items() if box.isChecked())

    def set_styles(self, values):
        selected = set(normalize_styles(values))
        self._loading = True
        try:
            for name, box in self.checks.items():
                box.setChecked(name in selected)
        finally:
            self._loading = False


class CaptionRichDelegate(QStyledItemDelegate):
    """Paint a caption column with the same styles Telegram will render."""

    def __init__(self, styles_getter, parent=None, middle_role=None):
        super().__init__(parent)
        self._styles_getter = styles_getter
        self._middle_role = middle_role

    def _document(self, option, index, width: int) -> QTextDocument:
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setDocumentMargin(0)
        doc.setTextWidth(max(10, width))
        heading, files = self._styles_getter()
        middle = (
            str(index.data(self._middle_role) or "")
            if self._middle_role is not None else ""
        )
        doc.setHtml(caption_html(
            str(index.data() or ""), heading, files,
            split_mode="first_line", line_separator=" ／ ", middle_text=middle,
        ))
        return doc

    def paint(self, painter, option, index):
        doc = self._document(option, index, option.rect.width())
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        context = QAbstractTextDocumentLayout.PaintContext()
        if option.state & QStyle.StateFlag.State_Selected:
            context.palette.setColor(
                QPalette.ColorRole.Text,
                option.palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.HighlightedText),
            )
        painter.save()
        painter.translate(option.rect.topLeft())
        doc.documentLayout().draw(painter, context)
        painter.restore()

    def sizeHint(self, option, index):
        doc = self._document(option, index, option.rect.width())
        return QSize(max(10, option.rect.width()), int(doc.size().height()) + 4)


__all__ = ["CaptionRichDelegate", "CaptionStyleRow"]
