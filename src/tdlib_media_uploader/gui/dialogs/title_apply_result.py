# -*- coding: utf-8 -*-
"""Compact, scrollable result dialog for caption write-back."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)


class TitleApplyResultDialog(QDialog):
    """Show a short summary plus scrollable details with fixed bottom buttons.

    Replaces a single oversized ``QMessageBox`` so hundreds of failed groups
    never push the close button off-screen or cover the whole window.
    """

    def __init__(
        self,
        parent=None,
        *,
        title: str,
        summary: str,
        details: str,
        can_retry: bool = False,
        hint: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        self._retry = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self.summary_label = QLabel(summary)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        if hint:
            self.hint_label = QLabel(hint)
            self.hint_label.setWordWrap(True)
            self.hint_label.setObjectName("mutedLabel")
            layout.addWidget(self.hint_label)

        self.details_edit = QPlainTextEdit()
        self.details_edit.setObjectName("titleApplyResultDetails")
        self.details_edit.setReadOnly(True)
        self.details_edit.setPlainText(details)
        self.details_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height() if screen is not None else 800
        self.details_edit.setMaximumHeight(max(180, min(int(available * 0.55), 480)))
        layout.addWidget(self.details_edit, 1)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addStretch(1)
        self.retry_button = QPushButton("仅重试失败组")
        self.retry_button.setObjectName("titleApplyRetryButton")
        self.retry_button.setVisible(bool(can_retry))
        self.retry_button.clicked.connect(self._on_retry)
        buttons.addWidget(self.retry_button)
        self.close_button = QPushButton("关闭")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        self.resize(640, min(520, max(260, self.sizeHint().height())))

    def _on_retry(self):
        self._retry = True
        self.accept()

    @property
    def retry(self) -> bool:
        return self._retry


__all__ = ["TitleApplyResultDialog"]
