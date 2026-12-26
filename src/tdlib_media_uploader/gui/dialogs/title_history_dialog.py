# -*- coding: utf-8 -*-
"""Browse local title write-back history and select entries to roll back."""

from __future__ import annotations

from datetime import datetime
from typing import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QDialog,
)

from ...telegram.title_history import TitleHistoryEntry
from ..components.history_table import stretch_history_columns, style_history_table
from ..theme import SPACE

_ENTRY_ROLE = int(Qt.ItemDataRole.UserRole)


def _one_line(text: str, limit: int = 60) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


class TitleHistoryDialog(QDialog):
    """Show previous caption edits and let the user roll selected ones back."""

    revert_requested = Signal(list)

    def __init__(self, parent=None, *, entries: Sequence[TitleHistoryEntry]):
        super().__init__(parent)
        self.setWindowTitle("标题操作历史与回退")
        self.resize(980, 520)
        self._entries = list(entries)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        intro = QLabel(
            f"本地共记录 {len(self._entries)} 条标题写回操作。勾选未回退的记录，点击“回退所选”"
            "即可把消息标题恢复为写回前的内容。"
        )
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["选择", "日期", "原始标题", "新标题", "目标 / 消息 ID", "状态"])
        style_history_table(self.table)
        stretch_history_columns(self.table, fixed={0: 42, 1: 96, 4: 180, 5: 76})
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_button = QPushButton("关闭")
        self.close_button.setObjectName("secondaryButton")
        self.close_button.clicked.connect(self.reject)
        self.revert_button = QPushButton("回退所选")
        self.revert_button.setObjectName("primaryButton")
        self.revert_button.clicked.connect(self._revert)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.revert_button)
        layout.addLayout(buttons)

        self._populate()
        self.revert_button.setEnabled(bool(self.selected_entries()))

    def _populate(self):
        self.table.setRowCount(0)
        for entry in reversed(self._entries):
            row = self.table.rowCount()
            self.table.insertRow(row)
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsEnabled if entry.reverted
                else Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
            )
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, check)
            when = datetime.fromtimestamp(entry.timestamp).strftime("%Y-%m-%d") if entry.timestamp else "-"
            self.table.setItem(row, 1, QTableWidgetItem(when))
            self.table.setItem(row, 2, QTableWidgetItem(_one_line(entry.old_caption) or "（无标题）"))
            self.table.setItem(row, 3, QTableWidgetItem(_one_line(entry.new_caption) or "（无标题）"))
            target_text = f"{entry.chat_label or entry.chat_id} · #{entry.number} · {entry.message_id or '-'}"
            self.table.setItem(row, 4, QTableWidgetItem(target_text))
            self.table.setItem(row, 5, QTableWidgetItem("已回退" if entry.reverted else "可回退"))
            for col in range(6):
                item = self.table.item(row, col)
                if item is not None:
                    item.setData(_ENTRY_ROLE, entry.id)
        self.table.itemChanged.connect(self._on_item_changed)

    def _on_item_changed(self, *_args):
        self.revert_button.setEnabled(bool(self.selected_entries()))

    def selected_entries(self) -> list[TitleHistoryEntry]:
        selected_ids = {
            str(self.table.item(row, 0).data(_ENTRY_ROLE) or "")
            for row in range(self.table.rowCount())
            if self.table.item(row, 0) is not None
            and self.table.item(row, 0).checkState() == Qt.CheckState.Checked
        }
        by_id = {entry.id: entry for entry in self._entries}
        return [
            by_id[entry_id] for entry_id in selected_ids
            if entry_id in by_id and not by_id[entry_id].reverted and by_id[entry_id].message_id
        ]

    def _revert(self):
        selected = self.selected_entries()
        if not selected:
            return
        self.revert_requested.emit(selected)
        self.accept()


__all__ = ["TitleHistoryDialog"]
