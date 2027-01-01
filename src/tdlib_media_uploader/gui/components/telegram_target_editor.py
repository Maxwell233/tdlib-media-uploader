# -*- coding: utf-8 -*-
"""Reusable Telegram Target Editor component."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QWidget,
)

from ..config_service import target_for as _target_for


class TelegramTargetEditor(QWidget):
    """Component for selecting Telegram target mode (Forum Topic / Channel) and IDs."""

    changed = Signal()

    def __init__(self, kind: str = "video", parent=None):
        super().__init__(parent)
        self.kind = kind
        self.allow_plain_group = False
        self._initial_state: dict[str, str | int] = {}
        self._dirty = False

        grid = QGridLayout(self)
        self.grid = grid
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        self.mode_label = QLabel("目标类型")
        self.group_id_label = QLabel("群组 Chat ID")
        self.channel_id_label = QLabel("频道 Chat ID")
        self.topic_label = QLabel("话题 Topic ID")
        self.mode_label.setContentsMargins(0, 0, 4, 0)
        self.group_id_label.setContentsMargins(0, 0, 4, 0)
        self.channel_id_label.setContentsMargins(0, 0, 4, 0)
        self.topic_label.setContentsMargins(20, 0, 4, 0)

        self.target_mode = QComboBox()
        self.target_mode.addItem("群组话题", "forum_topic")
        self.target_mode.addItem("频道", "channel")
        self.target_mode.setMinimumWidth(128)
        self.target_mode.setMaximumWidth(200)

        self.chat_id = QLineEdit()
        self.chat_id.setPlaceholderText("例如 -1001234567890")
        self.channel_chat_id = QLineEdit()
        self.channel_chat_id.setPlaceholderText("例如 -1001234567890")
        self.topic_id = QLineEdit()
        self.topic_id.setPlaceholderText("例如 1 或 42")

        for field in (self.chat_id, self.channel_chat_id, self.topic_id):
            field.setMinimumWidth(164)
            field.setMaximumWidth(280)
            field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        # Two compact side-by-side label/field pairs (4 columns, no spacer column).
        grid.addWidget(self.mode_label, 0, 0, Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.target_mode, 0, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.topic_label, 0, 2, Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.topic_id, 0, 3, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        grid.addWidget(self.group_id_label, 1, 0, Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.channel_id_label, 1, 0, Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.chat_id, 1, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(self.channel_chat_id, 1, 1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        self.target_mode.currentIndexChanged.connect(self._on_field_changed)
        self.chat_id.textChanged.connect(self._on_field_changed)
        self.chat_id.editingFinished.connect(self._normalize_pasted_ids)
        self.channel_chat_id.textChanged.connect(self._on_field_changed)
        self.topic_id.textChanged.connect(self._on_field_changed)

        self.load(self.kind)

    def load(self, kind: str | None = None):
        if kind:
            self.kind = kind
        target = _target_for(self.kind)
        mode = str(target.get("target_mode", "forum_topic") or "forum_topic")
        # chat_id aliases the active destination, never the other mode.
        active = target.get("chat_id", 0)
        group_id = str(target.get("group_chat_id", active if mode == "forum_topic" else 0) or "")
        channel_id = str(target.get("channel_chat_id", active if mode == "channel" else 0) or "")
        topic_id = str(target.get("forum_topic_id", 0) or "")

        self.blockSignals(True)
        idx = self.target_mode.findData(mode)
        self.target_mode.setCurrentIndex(idx if idx >= 0 else 0)
        self.chat_id.setText(group_id)
        self.channel_chat_id.setText(channel_id)
        self.topic_id.setText(topic_id)
        self.blockSignals(False)

        self._initial_state = {
            "mode": mode,
            "chat_id": group_id,
            "channel_chat_id": channel_id,
            "topic_id": topic_id,
        }
        self._dirty = False
        self._update_visibility()

    def _update_visibility(self):
        channel = self.target_mode.currentData() == "channel"
        for widget, visible in (
            (self.chat_id, not channel),
            (self.group_id_label, not channel),
            (self.topic_id, not channel),
            (self.topic_label, not channel),
            (self.channel_chat_id, channel),
            (self.channel_id_label, channel),
        ):
            widget.setVisible(visible)

    def _on_field_changed(self):
        self._update_visibility()
        current = {
            "mode": self.target_mode.currentData(),
            "chat_id": self.chat_id.text().strip(),
            "channel_chat_id": self.channel_chat_id.text().strip(),
            "topic_id": self.topic_id.text().strip(),
        }
        self._dirty = current != self._initial_state
        self.changed.emit()

    def is_dirty(self) -> bool:
        return self._dirty

    def mark_clean(self):
        self._initial_state = {
            "mode": self.target_mode.currentData(),
            "chat_id": self.chat_id.text().strip(),
            "channel_chat_id": self.channel_chat_id.text().strip(),
            "topic_id": self.topic_id.text().strip(),
        }
        self._dirty = False

    def reset(self):
        self.load(self.kind)

    def _normalize_pasted_ids(self):
        """Split a pasted ``-100...:topic`` into the group and topic fields."""
        text = self.chat_id.text().strip()
        match = re.fullmatch(r"(-?\d+)\s*[:：/]\s*(\d+)", text)
        if match is None:
            return
        self.blockSignals(True)
        self.chat_id.setText(match.group(1))
        self.topic_id.setText(match.group(2))
        self.blockSignals(False)
        self._on_field_changed()

    def validate(self, *, active_only=False) -> tuple[bool, str]:
        self._normalize_pasted_ids()
        mode = self.target_mode.currentData() or "forum_topic"
        try:
            if not active_only or mode == "forum_topic":
                group_id = int(self.chat_id.text().strip() or "0")
                topic_id = int(self.topic_id.text().strip() or "0")
            if not active_only or mode == "channel":
                channel_id = int(self.channel_chat_id.text().strip() or "0")
        except ValueError:
            return False, "Chat ID 和 Topic ID 都必须是整数。"

        if mode == "channel":
            if channel_id > 0 or channel_id < -(2**63):
                return False, "请输入完整的负数频道 Chat ID。"
            if channel_id == 0:
                return False, "频道 Chat ID 不能为 0。"
        else:
            if group_id > 0 or group_id < -(2**63) or topic_id >= 2**63:
                return False, "请输入完整的负数群组 Chat ID 和有效的话题 ID。"
            if group_id == 0:
                return False, "群组 Chat ID 不能为 0。"
            if topic_id < 0 or (topic_id == 0 and not self.allow_plain_group):
                return False, "Forum Topic ID 必须大于 0（普通群组来源可留空）。"
        return True, ""

    def collect_values(self, kind: str | None = None) -> dict:
        def integer_or_text(field):
            text = field.text().strip()
            try:
                return int(text or "0")
            except ValueError:
                return text

        k = kind or self.kind
        mode = self.target_mode.currentData() or "forum_topic"
        group_id = integer_or_text(self.chat_id)
        channel_id = integer_or_text(self.channel_chat_id)
        topic_id = integer_or_text(self.topic_id)
        return {
            (f"telegram.{k}", "target_mode"): mode,
            (f"telegram.{k}", "chat_id"): group_id,
            (f"telegram.{k}", "channel_chat_id"): channel_id,
            (f"telegram.{k}", "forum_topic_id"): topic_id,
        }


__all__ = ["TelegramTargetEditor"]
