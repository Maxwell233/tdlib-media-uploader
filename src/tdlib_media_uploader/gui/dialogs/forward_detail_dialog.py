# -*- coding: utf-8 -*-
"""Scrollable detail dialog for inspecting or selecting messages in a group."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)


def _date_text(timestamp: int) -> str:
    if timestamp <= 0:
        return "-"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "-"


class ForwardDetailDialog(QDialog):
    """Show every message of a group; allow whole-group read-only or per-item selection."""

    def __init__(
        self,
        parent=None,
        *,
        title: str,
        subtitle: str = "",
        items: Iterable[Any] = (),
        checked_ids: Iterable[int] = (),
        readonly: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        selected = set(int(mid) for mid in checked_ids)
        self._boxes: dict[int, QCheckBox] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setWordWrap(True)
            self.subtitle_label.setObjectName("mutedLabel")
            layout.addWidget(self.subtitle_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        for item in items:
            mid = int(getattr(item, "message_id", 0))
            box = QCheckBox(f"{_date_text(int(getattr(item, 'date', 0)))} · {item.label} · {item.summary}")
            box.setChecked(True if readonly else mid in selected)
            if readonly:
                box.setEnabled(False)
                box.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                box.setCursor(Qt.CursorShape.PointingHandCursor)
            self._boxes[mid] = box
            body.addWidget(box)

            lines = [f"消息 ID：{mid}"]
            album_id = int(getattr(item, "album_id", 0))
            if album_id:
                lines.append(f"Album ID：{album_id}")
            text = str(getattr(item, "text", "") or "").strip()
            if text:
                lines.append(f"内容：{text}")
            detail = QLabel("\n".join(lines))
            detail.setWordWrap(True)
            detail.setObjectName("mutedLabel")
            detail.setContentsMargins(22, 0, 0, 0)
            body.addWidget(detail)

        body.addStretch(1)
        scroll.setWidget(content)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height() if screen is not None else 800
        scroll.setMaximumHeight(max(180, min(int(available * 0.6), 520)))
        layout.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addStretch(1)
        if not readonly:
            all_btn = QPushButton("全选")
            all_btn.setObjectName("compactButton")
            all_btn.clicked.connect(lambda: self._set_all(True))
            none_btn = QPushButton("全不选")
            none_btn.setObjectName("compactButton")
            none_btn.clicked.connect(lambda: self._set_all(False))
            buttons.addWidget(all_btn)
            buttons.addWidget(none_btn)
        ok_btn = QPushButton("确定")
        ok_btn.setObjectName("primaryButton")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("secondaryButton")
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

        self.resize(600, min(560, max(240, self.sizeHint().height())))

    def _set_all(self, checked: bool):
        for box in self._boxes.values():
            box.setChecked(checked)

    def selected_ids(self) -> set[int]:
        return {mid for mid, box in self._boxes.items() if box.isChecked()}


__all__ = ["ForwardDetailDialog"]
