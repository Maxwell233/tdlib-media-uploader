# -*- coding: utf-8 -*-
"""Independent caption editing dialog with real-time character limit countdown."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from ...core.album import (
    DEFAULT_CAPTION_LIMIT,
    OFFLINE_CAPTION_EDIT_LIMIT,
    CaptionLimitError,
    compose_caption,
    format_upload_caption,
)
from ..theme import THEME


class CaptionEditDialog(QDialog):
    """Modern modal for editing and previewing album caption templates."""

    def __init__(
        self,
        base_label: str,
        custom_text: str,
        separator: str = " · ",
        items: list | None = None,
        *,
        kind: str = "video",
        caption_limit: int | None = None,
        include_filenames: bool = False,
        include_filename_numbers: bool = True,
        include_base: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("编辑媒体组标题")
        self.setMinimumWidth(600)
        self.resize(640, 420)

        self.kind = kind
        self.separator = separator
        self.items = items or []
        self.caption_limit = caption_limit
        self.include_filenames = include_filenames
        self.include_filename_numbers = include_filename_numbers
        self.include_base = include_base

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self.base_edit = QLineEdit(base_label)
        self.base_edit.setReadOnly(kind == "image")
        form.addRow("基础组标题", self.base_edit)
        form.setRowVisible(self.base_edit, include_base)

        self.custom_edit = QPlainTextEdit(custom_text)
        self.custom_edit.setPlaceholderText("可输入多行追加文字；留空表示仅使用基础标题")
        self.custom_edit.setMaximumHeight(90)
        form.addRow("自定义追加", self.custom_edit)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        form.addRow("最终发送预览", self.preview)

        layout.addLayout(form)

        # Status & character counter
        self.caption_count = QLabel()
        self.caption_count.setObjectName("captionCount")
        layout.addWidget(self.caption_count)

        if caption_limit is None:
            hint = (
                f"账号上限待确认。自动附加文件名按 {DEFAULT_CAPTION_LIMIT} 字符计算，"
                f"手写标题最多 {OFFLINE_CAPTION_EDIT_LIMIT} 字符，发送前按实际账号上限核对。"
            )
        else:
            hint = f"当前预览按已读取的 Telegram 账号上限 {caption_limit} 字符计算。"
        caption_hint = QLabel(hint)
        caption_hint.setObjectName("mutedLabel")
        caption_hint.setWordWrap(True)
        layout.addWidget(caption_hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.base_edit.textChanged.connect(self._update_preview)
        self.custom_edit.textChanged.connect(self._update_preview)
        self._update_preview()

    def _update_preview(self):
        caption = compose_caption(
            self.base_edit.text() if self.include_base else "",
            self.custom_edit.toPlainText(),
            self.separator,
        )
        try:
            rendered = format_upload_caption(
                caption,
                self.items,
                self.include_filenames,
                self.include_filename_numbers,
                account_limit=self.caption_limit,
            )
        except CaptionLimitError as exc:
            valid = False
            preview = str(exc)
            count = "请缩短手写标题"
        else:
            valid = True
            preview = rendered
            count = f"手写标题 {len(caption)} 字符 · 发送预览 {len(rendered)} 字符"
        self.preview.setPlainText(preview)
        self.caption_count.setText(count)
        self.caption_count.setProperty("over_limit", "false" if valid else "true")
        self.caption_count.style().unpolish(self.caption_count)
        self.caption_count.style().polish(self.caption_count)
        self.save_button.setEnabled(valid)

    @property
    def custom_text(self) -> str:
        return self.custom_edit.toPlainText()

    @property
    def base_text(self) -> str:
        return self.base_edit.text()


__all__ = ["CaptionEditDialog"]
