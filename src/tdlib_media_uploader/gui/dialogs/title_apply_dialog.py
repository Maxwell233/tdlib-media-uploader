# -*- coding: utf-8 -*-
"""Preview and edit captions before writing them back to Telegram."""

from __future__ import annotations

from dataclasses import replace
from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QDialog,
)

from ...core.album import DEFAULT_CAPTION_LIMIT
from ...telegram.titles import TitleGroup, TitleOptions, title_base_label
from ..theme import SPACE

_GROUP_ROLE = int(Qt.ItemDataRole.UserRole)


def _brief(text: str, limit: int = 80) -> str:
    first = " ".join(str(text or "").split())
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


class TitleApplyDialog(QDialog):
    """Let the user review, tick and edit every caption before write-back."""

    def __init__(
        self,
        parent=None,
        *,
        groups: Sequence[TitleGroup],
        prefix: str = "Album",
        caption_limit: int = DEFAULT_CAPTION_LIMIT,
    ):
        super().__init__(parent)
        self.setWindowTitle("写回预览与修改")
        self.resize(900, 560)
        self.caption_limit = max(8, int(caption_limit or DEFAULT_CAPTION_LIMIT))
        self.prefix = prefix
        self._groups = [replace(group) for group in groups if isinstance(group, TitleGroup)]
        self._overrides: dict[str, str] = {}
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        intro = QLabel(
            f"共 {len(self._groups)} 组待写回。左侧勾选要修改的组，右侧可逐组编辑新标题；"
            "确认后将写入每组首条媒体消息。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("mutedLabel")
        layout.addWidget(intro)

        body = QHBoxLayout()
        body.setSpacing(SPACE["md"])

        left = QVBoxLayout()
        left.setSpacing(SPACE["xs"])
        left_head = QHBoxLayout()
        left_head.addWidget(QLabel("待写回媒体组"))
        left_head.addStretch(1)
        self.select_all = QPushButton("全选")
        self.select_none = QPushButton("全不选")
        self.select_all.setObjectName("compactButton")
        self.select_none.setObjectName("compactButton")
        self.select_all.clicked.connect(lambda: self._set_all(True))
        self.select_none.clicked.connect(lambda: self._set_all(False))
        left_head.addWidget(self.select_all)
        left_head.addWidget(self.select_none)
        left.addLayout(left_head)

        self.group_list = QListWidget()
        self.group_list.setAccessibleName("待写回媒体组列表")
        self.group_list.currentRowChanged.connect(self._load_current)
        self.group_list.itemChanged.connect(self._item_changed)
        left.addWidget(self.group_list, 1)
        body.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(SPACE["xs"])
        self.group_heading = QLabel("")
        self.group_heading.setObjectName("sectionTitle")
        right.addWidget(self.group_heading)

        right.addWidget(QLabel("当前标题"))
        self.old_edit = QPlainTextEdit()
        self.old_edit.setReadOnly(True)
        self.old_edit.setMaximumHeight(120)
        right.addWidget(self.old_edit)

        editor_head = QHBoxLayout()
        editor_head.addWidget(QLabel("新标题（可修改）"))
        editor_head.addStretch(1)
        self.counter = QLabel("")
        self.counter.setObjectName("captionCount")
        editor_head.addWidget(self.counter)
        self.reset_one = QPushButton("恢复自动标题")
        self.reset_one.setObjectName("compactButton")
        self.reset_one.clicked.connect(self._reset_current)
        editor_head.addWidget(self.reset_one)
        right.addLayout(editor_head)

        self.new_edit = QPlainTextEdit()
        self.new_edit.setAccessibleName("写回前的新标题")
        self.new_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.new_edit.textChanged.connect(self._new_text_changed)
        right.addWidget(self.new_edit, 1)

        self.include_check = QCheckBox("写回此组")
        self.include_check.toggled.connect(self._include_toggled)
        right.addWidget(self.include_check)
        body.addLayout(right, 4)
        layout.addLayout(body, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("secondaryButton")
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button = QPushButton("确认写回")
        self.ok_button.setObjectName("primaryButton")
        self.ok_button.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)

        self._populate()
        if self.group_list.count():
            self.group_list.setCurrentRow(0)

    def _populate(self):
        self._loading = True
        try:
            for group in self._groups:
                label = title_base_label(TitleOptions(prefix=self.prefix), group.number)
                caption = self._overrides.get(group.key, group.caption)
                text = f"{label or 'Album ' + str(group.number)} · {_brief(caption, 60)}"
                item = QListWidgetItem(text)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if group.changed else Qt.CheckState.Unchecked)
                item.setData(_GROUP_ROLE, group.key)
                self.group_list.addItem(item)
        finally:
            self._loading = False

    def _current_group(self) -> TitleGroup | None:
        row = self.group_list.currentRow()
        return self._groups[row] if 0 <= row < len(self._groups) else None

    def _load_current(self, row: int):
        group = self._current_group()
        self._loading = True
        try:
            if group is None:
                self.group_heading.setText("")
                self.old_edit.clear()
                self.new_edit.clear()
                self.counter.setText("")
                self.include_check.setChecked(False)
                self.include_check.setEnabled(False)
                self.reset_one.setEnabled(False)
                return
            caption = self._overrides.get(group.key, group.caption)
            self.group_heading.setText(f"Album {group.number} · 消息 {group.leader_id}")
            self.old_edit.setPlainText(group.original_caption or "（当前没有标题）")
            self.new_edit.setPlainText(caption)
            self.include_check.setEnabled(True)
            self.include_check.setChecked(
                self.group_list.item(row).checkState() == Qt.CheckState.Checked
            )
            self.reset_one.setEnabled(group.key in self._overrides)
            self._update_counter(caption)
        finally:
            self._loading = False

    def _update_counter(self, text: str):
        length = len(text)
        over = length > self.caption_limit
        self.counter.setText(
            f"{length}/{self.caption_limit} 字符" + (f" · 超出 {length - self.caption_limit}" if over else "")
        )
        self.counter.setProperty("over_limit", "true" if over else "false")
        self.counter.style().unpolish(self.counter)
        self.counter.style().polish(self.counter)
        self.ok_button.setEnabled(not over and bool(self.checked_groups()))

    def _new_text_changed(self):
        if self._loading:
            return
        group = self._current_group()
        if group is None:
            return
        text = self.new_edit.toPlainText()
        self._update_counter(text)
        if len(text) > self.caption_limit:
            return
        if text == group.caption:
            self._overrides.pop(group.key, None)
        else:
            self._overrides[group.key] = text
        row = self.group_list.currentRow()
        item = self.group_list.item(row)
        if item is not None:
            label = f"Album {group.number} · {_brief(text, 60)}"
            item.setText(label)
        self.reset_one.setEnabled(group.key in self._overrides)

    def _reset_current(self):
        group = self._current_group()
        if group is None:
            return
        self._overrides.pop(group.key, None)
        self._loading = True
        try:
            self.new_edit.setPlainText(group.caption)
        finally:
            self._loading = False
        row = self.group_list.currentRow()
        item = self.group_list.item(row)
        if item is not None:
            item.setText(f"Album {group.number} · {_brief(group.caption, 60)}")
        self.reset_one.setEnabled(False)
        self._update_counter(group.caption)

    def _include_toggled(self, checked: bool):
        if self._loading:
            return
        row = self.group_list.currentRow()
        item = self.group_list.item(row)
        if item is not None and not self._loading:
            self._loading = True
            try:
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            finally:
                self._loading = False
        self.ok_button.setEnabled(
            bool(self.checked_groups()) and len(self.new_edit.toPlainText()) <= self.caption_limit
        )

    def _item_changed(self, *_args):
        if self._loading:
            return
        row = self.group_list.currentRow()
        if row >= 0:
            item = self.group_list.item(row)
            self.include_check.setChecked(item.checkState() == Qt.CheckState.Checked)
        self.ok_button.setEnabled(
            bool(self.checked_groups()) and len(self.new_edit.toPlainText()) <= self.caption_limit
        )

    def _set_all(self, checked: bool):
        self._loading = True
        try:
            for row in range(self.group_list.count()):
                self.group_list.item(row).setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
        finally:
            self._loading = False
        current = self.group_list.currentRow()
        if current >= 0:
            self.include_check.setChecked(checked)
        self.ok_button.setEnabled(checked and len(self.new_edit.toPlainText()) <= self.caption_limit)

    def checked_groups(self) -> list[TitleGroup]:
        result: list[TitleGroup] = []
        for row in range(self.group_list.count()):
            item = self.group_list.item(row)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            group = self._groups[row]
            caption = self._overrides.get(group.key, group.caption)
            if caption == group.original_caption:
                continue
            result.append(replace(group, caption=caption))
        return result

    def accept(self):
        if len(self.new_edit.toPlainText()) > self.caption_limit:
            return
        if not self.checked_groups():
            return
        super().accept()


class TitlePreviewDialog(QDialog):
    """Double-click preview/edit dialog for a single media group's caption."""

    def __init__(
        self,
        parent=None,
        *,
        number: int = 0,
        leader_id: int = 0,
        current: str = "",
        auto: str = "",
        original: str = "",
        caption_limit: int = DEFAULT_CAPTION_LIMIT,
    ):
        super().__init__(parent)
        self.setWindowTitle("预览与编辑标题")
        self.resize(620, 440)
        self.caption_limit = max(8, int(caption_limit or DEFAULT_CAPTION_LIMIT))
        self.auto_caption = auto
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        heading = QLabel(f"Album {number} · 消息 {leader_id}")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)

        layout.addWidget(QLabel("当前标题"))
        self.old_edit = QPlainTextEdit(original or "（当前没有标题）")
        self.old_edit.setReadOnly(True)
        self.old_edit.setMaximumHeight(90)
        layout.addWidget(self.old_edit)

        editor_head = QHBoxLayout()
        editor_head.setSpacing(SPACE["xs"])
        editor_head.addWidget(QLabel("新标题（可修改）"))
        editor_head.addStretch(1)
        self.counter = QLabel("")
        self.counter.setObjectName("captionCount")
        editor_head.addWidget(self.counter)
        self.reset_one = QPushButton("恢复自动标题")
        self.reset_one.setObjectName("compactButton")
        self.reset_one.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_one.clicked.connect(self._reset)
        editor_head.addWidget(self.reset_one)
        layout.addLayout(editor_head)

        self.new_edit = QPlainTextEdit(current)
        self.new_edit.setAccessibleName("写回前的新标题")
        self.new_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.new_edit.textChanged.connect(self._text_changed)
        layout.addWidget(self.new_edit, 1)

        hint = QLabel("保存后仅更新本页标题预览，点击“预览并修改标题”确认后才会写回 Telegram。")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("secondaryButton")
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button = QPushButton("保存标题")
        self.ok_button.setObjectName("primaryButton")
        self.ok_button.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)

        self._loading = True
        try:
            self.new_edit.setPlainText(current)
        finally:
            self._loading = False
        self._update_counter(current)
        self.reset_one.setEnabled(current != auto)

    @property
    def caption(self) -> str:
        return self.new_edit.toPlainText()

    def _update_counter(self, text: str):
        length = len(text)
        over = length > self.caption_limit
        self.counter.setText(
            f"{length}/{self.caption_limit} 字符" + (f" · 超出 {length - self.caption_limit}" if over else "")
        )
        self.counter.setProperty("over_limit", "true" if over else "false")
        self.counter.style().unpolish(self.counter)
        self.counter.style().polish(self.counter)
        self.ok_button.setEnabled(not over)

    def _text_changed(self):
        if self._loading:
            return
        text = self.new_edit.toPlainText()
        self._update_counter(text)
        self.reset_one.setEnabled(text != self.auto_caption)

    def _reset(self):
        self._loading = True
        try:
            self.new_edit.setPlainText(self.auto_caption)
        finally:
            self._loading = False
        self._update_counter(self.auto_caption)
        self.reset_one.setEnabled(False)

    def accept(self):
        if len(self.new_edit.toPlainText()) > self.caption_limit:
            return
        super().accept()


__all__ = ["TitleApplyDialog", "TitlePreviewDialog"]
