# -*- coding: utf-8 -*-
"""Independent caption editing dialog with real-time character limit countdown."""

from __future__ import annotations

from ...i18n import tr

from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QInputDialog, QTextEdit, QToolButton,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from ...telegram.rich_text import parse_caption
from ..rich_preview import show_formatted
from ...core.album import (
    DEFAULT_CAPTION_LIMIT,
    OFFLINE_CAPTION_EDIT_LIMIT,
    CaptionLimitError,
    compose_caption,
    format_upload_caption,
)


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
        mode: str = "plain",
        caption_limit: int | None = None,
        include_filenames: bool = False,
        include_filename_numbers: bool = True,
        include_base: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("编辑媒体组标题"))
        self.setMinimumWidth(600)
        self.resize(680, 530)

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
        form.addRow(tr("基础组标题"), self.base_edit)
        form.setRowVisible(self.base_edit, include_base)

        self.custom_edit = QPlainTextEdit(custom_text)
        self.custom_edit.setPlaceholderText(tr("可输入多行追加文字；留空表示仅使用基础标题"))
        self.custom_edit.setMaximumHeight(90)
        form.addRow(tr("自定义追加"), self.custom_edit)

        self.format_mode = QComboBox()
        for label, key in ((tr("纯文本"), "plain"), (tr("简易 Markdown"), "markdown"), ("MarkdownV2", "markdown_v2")):
            self.format_mode.addItem(label, key)
        self.format_mode.setCurrentIndex(max(0, self.format_mode.findData(mode)))
        form.insertRow(1, tr("追加文字格式"), self.format_mode)
        self.tools = QHBoxLayout()
        self.buttons = {}
        for label in (tr("粗体"), tr("斜体"), tr("下划线"), tr("删除线"), tr("剧透"), tr("链接"), tr("引用"), tr("代码"), tr("代码块"), tr("表情"), tr("转义")):
            button = QToolButton()
            button.setText(label)
            button.clicked.connect(lambda _, key=label: self._insert(key))
            self.buttons[label] = button
            self.tools.addWidget(button)
        self.tools.addStretch()
        form.insertRow(2, self.tools)
        self.preview = QTextEdit()
        self.preview.setReadOnly(True)
        form.addRow(tr("最终发送预览"), self.preview)

        layout.addLayout(form)

        # Status & character counter
        self.caption_count = QLabel()
        self.caption_count.setObjectName("captionCount")
        layout.addWidget(self.caption_count)

        if caption_limit is None:
            hint = (
                tr('账号上限待确认。自动附加文件名按 {0} 字符计算，手写标题最多 {1} 字符，发送前按实际账号上限核对。').format(DEFAULT_CAPTION_LIMIT, OFFLINE_CAPTION_EDIT_LIMIT)
            )
        else:
            hint = tr('当前预览按已读取的 Telegram 账号上限 {0} 字符计算。').format(caption_limit)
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

        self.format_mode.currentIndexChanged.connect(self._update_preview)
        self.base_edit.textChanged.connect(self._update_preview)
        self.custom_edit.textChanged.connect(self._update_preview)
        self._update_preview()

    @property
    def mode(self):
        return self.format_mode.currentData()

    def _insert(self, key):
        cursor = self.custom_edit.textCursor()
        text = cursor.selectedText().replace("\u2029", "\n")
        strict = self.mode == "markdown_v2"
        if key in {tr("链接"), tr("表情")}:
            emoji = key == tr("表情")
            url, ok = QInputDialog.getText(self, key, tr("自定义表情 ID") if emoji else tr("链接地址"))
            if not ok or not url.strip():
                return
            if emoji:
                value = f"![{text or '👍'}](tg://emoji?id={url.strip()})"
            else:
                value = f"[{text or tr('链接')}]({url.strip()})"
        elif key == tr("引用"):
            value = ("" if cursor.selectionStart() == 0 else "\n") + ">" + (text or tr("引用")).replace("\n", "\n>")
        elif key == tr("转义"):
            value = "".join(("\\" if c in r"\_*[]()~`>#+-=|{}.!" else "") + c for c in text)
        else:
            marker = {tr("粗体"): "*", tr("斜体"): "_", tr("下划线"): "__", tr("删除线"): "~",
                      tr("剧透"): "||", tr("代码"): "`", tr("代码块"): "```"}[key]
            if not strict and key in {tr("粗体"), tr("斜体"), tr("删除线")}:
                marker *= 2
            value = marker + (text or key) + marker
        cursor.insertText(value)
        self.custom_edit.setFocus()

    def _update_preview(self):
        for label, button in self.buttons.items():
            button.setEnabled(self.mode == "markdown_v2" or (
                self.mode == "markdown" and label not in {tr("下划线"), tr("引用"), tr("表情"), tr("转义")}))
        caption = compose_caption(
            self.base_edit.text() if self.include_base else "",
            self.custom_edit.toPlainText(),
            self.separator,
        )
        try:
            parsed = parse_caption(caption, self.custom_text, self.mode)
            rendered = format_upload_caption(
                parsed["text"],
                self.items,
                self.include_filenames,
                self.include_filename_numbers,
                account_limit=self.caption_limit,
            )
        except CaptionLimitError as exc:
            valid = False
            preview = str(exc)
            count = tr("请修正标题后再保存")
        else:
            valid = True
            count = tr('手写标题 {0} 字符 · 发送预览 {1} 字符').format(len(parsed['text']), len(rendered))
        if valid:
            show_formatted(self.preview, {**parsed, "text": rendered})
        else:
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
