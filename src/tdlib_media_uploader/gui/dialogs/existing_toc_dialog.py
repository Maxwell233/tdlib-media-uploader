# -*- coding: utf-8 -*-
"""Dialog for choosing existing directory messages to update in place."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


def _format_when(value: object) -> str:
    try:
        stamp = int(value or 0)
    except (TypeError, ValueError):
        stamp = 0
    if stamp <= 0:
        return "未知时间"
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S")


class ExistingTocDialog(QDialog):
    """Pick one or more already sent directory messages for in-place replacement."""

    def __init__(self, messages: list[dict], *, required: int = 1, parent=None):
        super().__init__(parent)
        self.setWindowTitle("替换目录")
        self.resize(560, 300)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        hint = QLabel("将用本次勾选内容替换所选目录")
        hint.setObjectName("mutedLabel")
        layout.addWidget(hint)

        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        for entry in messages or ():
            try:
                message_id = int(entry["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if message_id <= 0:
                continue
            title = str(entry.get("title") or "媒体目录").strip() or "媒体目录"
            label = f"{_format_when(entry.get('date'))} · {title} · {message_id}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, message_id)
            self.list.addItem(item)
        need = max(1, int(required or 1))
        for index in range(min(need, self.list.count())):
            self.list.item(index).setSelected(True)
        layout.addWidget(self.list, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_ids(self) -> list[int]:
        return [
            int(item.data(Qt.ItemDataRole.UserRole))
            for item in self.list.selectedItems()
            if int(item.data(Qt.ItemDataRole.UserRole) or 0) > 0
        ]


__all__ = ["ExistingTocDialog"]
