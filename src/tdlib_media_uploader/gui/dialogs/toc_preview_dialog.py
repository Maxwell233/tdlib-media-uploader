# -*- coding: utf-8 -*-
"""Double-click preview dialog for the generated directory message."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QDialog,
)

from ..theme import SPACE


class TocPreviewDialog(QDialog):
    """Show the full directory message text on demand with a copy action."""

    def __init__(self, parent=None, *, text: str = "", info: str = ""):
        super().__init__(parent)
        self.setWindowTitle("目录消息预览")
        self.resize(680, 500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        head = QHBoxLayout()
        head.setSpacing(SPACE["xs"])
        title = QLabel("目录消息预览")
        title.setObjectName("sectionTitle")
        self.info = QLabel(info)
        self.info.setObjectName("mutedLabel")
        head.addWidget(title)
        head.addWidget(self.info, 1)
        layout.addLayout(head)

        self.preview_edit = QPlainTextEdit(text)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.preview_edit.setPlaceholderText("提取分组后，这里会显示带超链接的目录消息。")
        layout.addWidget(self.preview_edit, 1)

        hint = QLabel("实际发送时标题文字会变成可点击链接；可在发送前调整目录标题与选项。")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_button = QPushButton("复制全文")
        self.copy_button.setObjectName("secondaryButton")
        self.copy_button.clicked.connect(self._copy)
        self.close_button = QPushButton("关闭")
        self.close_button.setObjectName("primaryButton")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def _copy(self):
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.preview_edit.toPlainText())
            self.copy_button.setText("已复制")


__all__ = ["TocPreviewDialog"]
