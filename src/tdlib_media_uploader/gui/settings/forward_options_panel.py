# -*- coding: utf-8 -*-
"""Settings panel for message forwarding target and mode."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QRadioButton, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ...telegram.message_forward import (
    COPY_MODE, DEFAULT_PACING, FORWARD_MODE, MODE_LABELS, PACING_LABELS,
)
from ..components.primitives import ElidedLabel
from ..icons import get_svg_icon
from ..theme import SPACE
from .base import SettingsPanel

_NO_TARGET = "尚未选择转发目标"


class ForwardOptionsPanel(SettingsPanel):
    """Persist forwarding mode, caption option and chosen destination."""

    options_changed = Signal()
    pick_target_requested = Signal()

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.preferences = preferences
        self._loading = False
        self._target: dict[str, Any] | None = None
        self._build_ui()
        self.load()

    def _persist(self):
        if self._loading or self.preferences is None:
            return
        payload: dict[str, Any] = {
            "mode": self.mode(),
            "remove_caption": self.remove_caption_check.isChecked(),
            "pacing": self.pacing(),
        }
        if self._target is not None:
            payload["target"] = json.dumps(self._target, ensure_ascii=False, sort_keys=True)
            payload["target_label"] = self.target_label.text()
        self.preferences.save_forward_options(payload)
        self.options_changed.emit()

    def _build_ui(self):
        card, body = self.create_card("转发目标与方式")
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content = QWidget()
        content.setMinimumSize(0, 0)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(card)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll, 1)
        body.setSpacing(SPACE["xs"])

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(SPACE["xs"])
        label = QLabel("转发目标")
        label.setObjectName("mutedLabel")
        label.setFixedWidth(64)
        target_row.addWidget(label)
        self.target_label = ElidedLabel(_NO_TARGET)
        self.target_label.setObjectName("monoLabel")
        self.target_label.setToolTip(_NO_TARGET)
        target_row.addWidget(self.target_label, 1)
        self.pick_target_button = QPushButton("选择目标…")
        self.pick_target_button.setObjectName("secondaryButton")
        self.pick_target_button.setIcon(get_svg_icon("folder", 12, 12))
        self.pick_target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_target_button.clicked.connect(self.pick_target_requested.emit)
        target_row.addWidget(self.pick_target_button)
        body.addLayout(target_row)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(SPACE["xs"])
        mode_label = QLabel("转发方式")
        mode_label.setObjectName("mutedLabel")
        mode_label.setFixedWidth(64)
        mode_row.addWidget(mode_label)
        self.forward_radio = QRadioButton(MODE_LABELS[FORWARD_MODE])
        self.forward_radio.setChecked(True)
        self.forward_radio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.forward_radio.toggled.connect(self._mode_changed)
        self.copy_radio = QRadioButton(MODE_LABELS[COPY_MODE])
        self.copy_radio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_radio.toggled.connect(self._mode_changed)
        self.remove_caption_check = QCheckBox("副本去掉媒体说明")
        self.remove_caption_check.setEnabled(False)
        self.remove_caption_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_caption_check.toggled.connect(self._persist)
        mode_row.addWidget(self.forward_radio)
        mode_row.addWidget(self.copy_radio)
        mode_row.addWidget(self.remove_caption_check)
        mode_row.addStretch(1)
        body.addLayout(mode_row)

        pacing_row = QHBoxLayout()
        pacing_row.setContentsMargins(0, 0, 0, 0)
        pacing_row.setSpacing(SPACE["xs"])
        pacing_label = QLabel("转发节奏")
        pacing_label.setObjectName("mutedLabel")
        pacing_label.setFixedWidth(64)
        pacing_row.addWidget(pacing_label)
        self.pacing_combo = QComboBox()
        for key, label in PACING_LABELS.items():
            self.pacing_combo.addItem(label, key)
        self.pacing_combo.setCurrentIndex(
            max(0, list(PACING_LABELS).index(DEFAULT_PACING))
        )
        self.pacing_combo.setToolTip(
            "控制每批转发条数与批次间隔；遇 Telegram 限流会自动退避并逐步恢复。"
            "快速：10 条/0.2 秒；均衡：5 条/0.6 秒；保守：2 条/1.2 秒。"
        )
        self.pacing_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pacing_combo.currentIndexChanged.connect(self._persist)
        pacing_row.addWidget(self.pacing_combo)
        pacing_row.addStretch(1)
        body.addLayout(pacing_row)

    def _mode_changed(self, *_args):
        self.remove_caption_check.setEnabled(self.copy_radio.isChecked())
        self._persist()

    def mode(self) -> str:
        return COPY_MODE if self.copy_radio.isChecked() else FORWARD_MODE

    def pacing(self) -> str:
        return str(self.pacing_combo.currentData() or DEFAULT_PACING)

    def target(self) -> dict[str, Any] | None:
        return dict(self._target) if self._target else None

    def set_target(self, target: dict[str, Any] | None, label: str = "", *, save: bool = True):
        self._target = dict(target) if isinstance(target, dict) and target.get("chat_id") else None
        text = str(label or "").strip() or (
            _NO_TARGET if self._target is None else str(self._target["chat_id"])
        )
        self.target_label.setText(text)
        self.target_label.setToolTip(text)
        if save:
            self._persist()

    def load(self):
        saved = self.preferences.get_forward_options() if self.preferences is not None else {}
        self._loading = True
        try:
            mode = str(saved.get("mode") or FORWARD_MODE)
            self.copy_radio.setChecked(mode == COPY_MODE)
            self.forward_radio.setChecked(mode != COPY_MODE)
            self.remove_caption_check.setChecked(bool(saved.get("remove_caption", False)))
            self.remove_caption_check.setEnabled(self.copy_radio.isChecked())
            pacing = str(saved.get("pacing") or DEFAULT_PACING)
            if pacing not in PACING_LABELS:
                pacing = DEFAULT_PACING
            self.pacing_combo.setCurrentIndex(list(PACING_LABELS).index(pacing))
            target = saved.get("target")
            decoded = None
            if isinstance(target, str) and target:
                try:
                    decoded = json.loads(target)
                except ValueError:
                    decoded = None
            self.set_target(
                decoded if isinstance(decoded, dict) else None,
                str(saved.get("target_label") or ""),
                save=False,
            )
        finally:
            self._loading = False

    def collect_values(self) -> dict:
        return {}

    def save_preferences(self) -> bool:
        self._persist()
        return True


__all__ = ["ForwardOptionsPanel"]
