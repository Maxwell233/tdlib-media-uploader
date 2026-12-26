# -*- coding: utf-8 -*-
"""Reusable multi-select row for Telegram-native caption text styles."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QWidget,
)

from ...core.caption_style import STYLE_LABELS, STYLE_ORDER, normalize_styles
from ..theme import SPACE
from ...i18n import label as L


class CaptionStyleRow(QWidget):
    """Select Telegram text styles for one caption segment (heading or files)."""

    changed = Signal()

    def __init__(self, label: str = "样式", parent=None):
        super().__init__(parent)
        self._loading = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE["xs"])

        caption = QLabel(label)
        caption.setObjectName("mutedLabel")
        caption.setFixedWidth(68)
        layout.addWidget(caption)

        self.checks: dict[str, QCheckBox] = {}
        for name in STYLE_ORDER:
            box = QCheckBox(L(STYLE_LABELS[name], name.title()))
            box.setToolTip(L("等宽代码不能与其余样式组合", "Code is exclusive"))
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
        return normalize_styles(
            name for name, box in self.checks.items() if box.isChecked()
        )

    def set_styles(self, values):
        selected = set(normalize_styles(values))
        self._loading = True
        try:
            for name, box in self.checks.items():
                box.setChecked(name in selected)
        finally:
            self._loading = False
