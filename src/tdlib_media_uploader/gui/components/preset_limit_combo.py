# -*- coding: utf-8 -*-
"""Editable combo box with convenient presets for history message limits."""

from __future__ import annotations

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QComboBox

DEFAULT_LIMIT_PRESETS = (50, 100, 200, 300, 500, 1000, 2000)


class PresetLimitCombo(QComboBox):
    """Pick a common read limit from a dropdown or type a custom value."""

    valueChanged = Signal(int)

    def __init__(self, minimum=20, maximum=2000, presets=DEFAULT_LIMIT_PRESETS, parent=None,
                 *, suffix: str = "条"):
        super().__init__(parent)
        self._minimum = int(minimum)
        self._maximum = int(maximum)
        self._suffix = str(suffix)
        self._value = self._minimum
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._populate(presets, select_value=False)
        self.lineEdit().setValidator(QIntValidator(self._minimum, self._maximum, self))
        self.lineEdit().setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.setFixedWidth(128)
        self.currentIndexChanged.connect(self._on_index_changed)
        self.lineEdit().editingFinished.connect(self._on_editing_finished)

    def _populate(self, presets, *, select_value: bool = True):
        current = self._value if select_value else None
        self.blockSignals(True)
        self.clear()
        for item in presets:
            number = int(item)
            if self._minimum <= number <= self._maximum:
                self.addItem(f"{number} {self._suffix}", number)
        if current is not None:
            index = self.findData(current)
            if index >= 0:
                self.setCurrentIndex(index)
            else:
                self.setEditText(f"{current} {self._suffix}")
        self.blockSignals(False)

    def set_suffix(self, suffix: str):
        """Change the unit shown after the number (e.g. 条 / 组)."""
        suffix = str(suffix)
        if suffix == self._suffix:
            return
        self._suffix = suffix
        self._populate(DEFAULT_LIMIT_PRESETS, select_value=True)

    def value(self) -> int:
        text = self.currentText().strip()
        digits = text.split(" ", 1)[0]
        try:
            number = int(digits)
        except ValueError:
            return self._value
        return max(self._minimum, min(self._maximum, number))

    def setValue(self, value: int):
        number = max(self._minimum, min(self._maximum, int(value)))
        self._value = number
        index = self.findData(number)
        with QSignalBlocker(self):
            if index >= 0:
                self.setCurrentIndex(index)
            else:
                self.setEditText(f"{number} {self._suffix}")
        self.valueChanged.emit(number)

    def _on_index_changed(self, index: int):
        if index >= 0 and self.itemData(index) is not None:
            self._commit(int(self.itemData(index)))

    def _on_editing_finished(self):
        self._commit(self.value())

    def _commit(self, number: int):
        number = max(self._minimum, min(self._maximum, int(number)))
        text = f"{number} {self._suffix}"
        if self.currentText().strip() != text:
            with QSignalBlocker(self):
                self.setEditText(text)
        if number != self._value:
            self._value = number
            self.valueChanged.emit(number)


__all__ = ["DEFAULT_LIMIT_PRESETS", "PresetLimitCombo"]
