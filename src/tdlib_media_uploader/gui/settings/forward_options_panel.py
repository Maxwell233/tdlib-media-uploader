# -*- coding: utf-8 -*-
"""Settings panel for message forwarding target and mode."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from ...telegram.album_merge import (
    CAPTION_FIRST, CAPTION_LABELS, DEFAULT_ALBUM_SIZE, MAX_ALBUM_SIZE, MIN_ALBUM_SIZE,
)
from ...telegram.message_forward import (
    COPY_MODE, CUSTOM_BATCH_MIN, CUSTOM_INTERVAL_MAX, CUSTOM_PACING,
    DEFAULT_PACING, FORWARD_MODE, MAX_BATCH_SIZE, PACING_LABELS, pacing_values,
)
from ..components.primitives import ElidedLabel
from ..icons import get_svg_icon
from ..theme import SPACE
from .base import SettingsPanel

_NO_TARGET = "尚未选择转发目标"
_SEND_MODE_LABELS = {
    FORWARD_MODE: "普通转发（含来源）",
    COPY_MODE: "普通转发（去引用）",
    "merge": "合并转发",
}


class ForwardOptionsPanel(SettingsPanel):
    """Persist forwarding preferences while mode selection lives on the forward page."""

    options_changed = Signal()
    pick_target_requested = Signal()
    save_failed = Signal(str)

    def __init__(self, parent=None, *, preferences=None, can_save=None):
        super().__init__(parent)
        self.preferences = preferences
        self.can_save = can_save or (lambda: True)
        self._loading = False
        self._target: dict[str, Any] | None = None
        self._build_ui()
        self.load()

    def _persist(self) -> bool:
        if self._loading or self.preferences is None:
            return False
        if not self.can_save():
            self.save_failed.emit("任务运行中，暂时不能修改界面偏好")
            self.load()
            return False
        saved = self.preferences.get_forward_options()
        payload: dict[str, Any] = {
            "mode": str(saved.get("mode") or FORWARD_MODE),
            "send_mode": str(saved.get("send_mode") or FORWARD_MODE),
            "remove_caption": self.remove_caption_check.isChecked(),
            "pacing": self.pacing(),
            "custom_batch_size": int(self.custom_batch_spin.value()),
            "custom_interval": float(self.custom_interval_spin.value()),
            "merge_album_size": int(self.merge_size_combo.currentData() or DEFAULT_ALBUM_SIZE),
            "merge_caption_policy": str(self.merge_caption_combo.currentData() or CAPTION_FIRST),
            "merge_delete_source": self.merge_delete_check.isChecked(),
        }
        if self._target is not None:
            payload["target"] = json.dumps(self._target, ensure_ascii=False, sort_keys=True)
            payload["target_label"] = self.target_label.text()
        ok = bool(self.preferences.save_forward_options(payload))
        if not ok:
            self.save_failed.emit("无法写入转发偏好（ui_preferences.json），请检查文件权限")
        else:
            self.options_changed.emit()
        self._sync_custom_visibility()
        return ok

    def _build_ui(self):
        card, body = self.create_card("转发目标与方式")
        merge_card, merge_body = self.create_card("合并转发")
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        content = QWidget()
        content.setMinimumSize(0, 0)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(card)
        content_layout.addWidget(merge_card)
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
        self.mode_display_label = ElidedLabel(_SEND_MODE_LABELS[FORWARD_MODE])
        self.mode_display_label.setObjectName("monoLabel")
        self.mode_display_label.setToolTip("发送模式统一在「消息管理 → 消息转发」页的「发送模式」菜单中切换")
        mode_row.addWidget(self.mode_display_label)
        self.remove_caption_check = QCheckBox("副本去掉媒体说明")
        self.remove_caption_check.setEnabled(False)
        self.remove_caption_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_caption_check.toggled.connect(self._persist)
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
            "控制单条消息每批条数与批次间隔；遇 Telegram 限流会自动退避并逐步恢复。"
            "Album 按组原样整组独占一个批次（最多 10 条），不套用单条消息的每批条数上限，"
            "但会按组内条数比例自动补足本次等待，避免风控强度被削弱。"
            "快速：10 条/0.2 秒；均衡：5 条/0.6 秒；保守：2 条/1.2 秒；"
            f"自定义：手动设定每批 1~{MAX_BATCH_SIZE} 条与间隔 0~{CUSTOM_INTERVAL_MAX:g} 秒。"
        )
        self.pacing_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pacing_combo.currentIndexChanged.connect(self._on_pacing_changed)
        pacing_row.addWidget(self.pacing_combo)
        pacing_row.addStretch(1)
        body.addLayout(pacing_row)

        custom_row = QHBoxLayout()
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(SPACE["xs"])
        self.custom_label = QLabel("自定义速度")
        self.custom_label.setObjectName("mutedLabel")
        self.custom_label.setFixedWidth(64)
        self.custom_batch_spin = QSpinBox()
        self.custom_batch_spin.setRange(CUSTOM_BATCH_MIN, MAX_BATCH_SIZE)
        self.custom_batch_spin.setSuffix(" 条/批")
        self.custom_batch_spin.setFixedWidth(108)
        self.custom_batch_spin.setAccessibleName("自定义每批转发条数")
        self.custom_batch_spin.setToolTip(
            f"仅约束单条消息每次最多 {MAX_BATCH_SIZE} 条；同一 Album 按实际条数整组独占一次转发，"
            "绝不拆分、不与其他消息混批，并按组内条数比例补足等待，确保组消息完全不变。"
        )
        self.custom_interval_spin = QDoubleSpinBox()
        self.custom_interval_spin.setRange(0.0, CUSTOM_INTERVAL_MAX)
        self.custom_interval_spin.setSingleStep(0.5)
        self.custom_interval_spin.setDecimals(1)
        self.custom_interval_spin.setSuffix(" 秒/批")
        self.custom_interval_spin.setFixedWidth(108)
        self.custom_interval_spin.setAccessibleName("自定义转发批次间隔")
        self.custom_interval_spin.setToolTip(
            "每批之间的最小间隔，调大可降低触发 Telegram 风控的概率；"
            "Album 批次会按组内条数比例在此间隔上额外补足等待。"
        )
        self.custom_effective_label = QLabel()
        self.custom_effective_label.setObjectName("mutedLabel")
        self.custom_batch_spin.valueChanged.connect(self._persist)
        self.custom_interval_spin.valueChanged.connect(self._persist)
        custom_row.addWidget(self.custom_label)
        custom_row.addWidget(self.custom_batch_spin)
        custom_row.addWidget(self.custom_interval_spin)
        custom_row.addWidget(self.custom_effective_label)
        custom_row.addStretch(1)
        body.addLayout(custom_row)

        merge_body.setSpacing(SPACE["xs"])
        hint = QLabel("把勾选的单条照片/视频用云端文件 ID 重发为相册，无需下载重传；原消息默认保留。每条消息媒体数量也可在转发页直接设置。")
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        merge_body.addWidget(hint)

        merge_size_row = QHBoxLayout()
        merge_size_row.setContentsMargins(0, 0, 0, 0)
        merge_size_row.setSpacing(SPACE["xs"])
        size_label = QLabel("每条媒体数")
        size_label.setObjectName("mutedLabel")
        size_label.setFixedWidth(64)
        self.merge_size_combo = QComboBox()
        for size in range(MIN_ALBUM_SIZE, MAX_ALBUM_SIZE + 1):
            self.merge_size_combo.addItem(f"{size} 条", size)
        self.merge_size_combo.setCurrentIndex(DEFAULT_ALBUM_SIZE - MIN_ALBUM_SIZE)
        self.merge_size_combo.setToolTip("每条合并转发消息包含 2–10 个媒体；超过时按勾选顺序自动分批")
        self.merge_size_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.merge_size_combo.currentIndexChanged.connect(self._persist)
        merge_size_row.addWidget(size_label)
        merge_size_row.addWidget(self.merge_size_combo)
        merge_size_row.addStretch(1)
        merge_body.addLayout(merge_size_row)

        merge_caption_row = QHBoxLayout()
        merge_caption_row.setContentsMargins(0, 0, 0, 0)
        merge_caption_row.setSpacing(SPACE["xs"])
        caption_label = QLabel("说明文字")
        caption_label.setObjectName("mutedLabel")
        caption_label.setFixedWidth(64)
        self.merge_caption_combo = QComboBox()
        for key, label in CAPTION_LABELS.items():
            self.merge_caption_combo.addItem(label, key)
        self.merge_caption_combo.setCurrentIndex(list(CAPTION_LABELS).index(CAPTION_FIRST))
        self.merge_caption_combo.setToolTip(
            "只有整组恰好 1 条带文字时，客户端才会在相册气泡下方显示说明"
        )
        self.merge_caption_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.merge_caption_combo.currentIndexChanged.connect(self._persist)
        merge_caption_row.addWidget(caption_label)
        merge_caption_row.addWidget(self.merge_caption_combo)
        merge_caption_row.addStretch(1)
        merge_body.addLayout(merge_caption_row)

        self.merge_delete_check = QCheckBox("发送成功后删除原消息")
        self.merge_delete_check.setToolTip(
            "默认关闭；开启后需登录账号具备删除消息权限（频道管理员），删除不可恢复。"
            "程序会先确认新相册发送成功，再删除原消息。"
        )
        self.merge_delete_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.merge_delete_check.toggled.connect(self._persist)
        merge_body.addWidget(self.merge_delete_check)

    def _on_pacing_changed(self, *_args):
        self._sync_custom_visibility()
        self._persist()

    def _sync_custom_visibility(self):
        """Show editable inputs only for custom pacing; otherwise show the effective pace."""
        key = self.pacing()
        is_custom = key == CUSTOM_PACING
        self.custom_label.setVisible(is_custom)
        self.custom_batch_spin.setVisible(is_custom)
        self.custom_interval_spin.setVisible(is_custom)
        self.custom_batch_spin.setEnabled(is_custom)
        self.custom_interval_spin.setEnabled(is_custom)
        self.custom_effective_label.setVisible(not is_custom)
        if not is_custom:
            batch, interval = pacing_values(key)
            self.custom_effective_label.setText(
                f"当前生效：{PACING_LABELS.get(key, DEFAULT_PACING)} · "
                f"{batch} 条/批 · {interval:g} 秒/批"
            )

    def mode(self) -> str:
        saved = self.preferences.get_forward_options() if self.preferences is not None else {}
        return str(saved.get("mode") or FORWARD_MODE)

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

    def set_merge_size(self, size: int, *, save: bool = False):
        try:
            size = max(MIN_ALBUM_SIZE, min(MAX_ALBUM_SIZE, int(size)))
        except (TypeError, ValueError):
            return
        self._loading = True
        try:
            self.merge_size_combo.setCurrentIndex(size - MIN_ALBUM_SIZE)
        finally:
            self._loading = False
        if save:
            self._persist()

    def load(self):
        saved = self.preferences.get_forward_options() if self.preferences is not None else {}
        self._loading = True
        try:
            send_mode = str(saved.get("send_mode") or saved.get("mode") or FORWARD_MODE)
            if send_mode not in _SEND_MODE_LABELS:
                send_mode = FORWARD_MODE
            self.mode_display_label.setText(_SEND_MODE_LABELS[send_mode])
            self.remove_caption_check.setChecked(bool(saved.get("remove_caption", False)))
            self.remove_caption_check.setEnabled(send_mode == COPY_MODE)
            pacing = str(saved.get("pacing") or DEFAULT_PACING)
            if pacing not in PACING_LABELS:
                pacing = DEFAULT_PACING
            self.pacing_combo.setCurrentIndex(list(PACING_LABELS).index(pacing))
            try:
                custom_batch = max(CUSTOM_BATCH_MIN, min(MAX_BATCH_SIZE, int(saved.get("custom_batch_size", 1))))
            except (TypeError, ValueError):
                custom_batch = 1
            try:
                custom_interval = max(0.0, min(CUSTOM_INTERVAL_MAX, float(saved.get("custom_interval", 1.0))))
            except (TypeError, ValueError):
                custom_interval = 1.0
            self.custom_batch_spin.setValue(custom_batch)
            self.custom_interval_spin.setValue(custom_interval)
            self._sync_custom_visibility()
            try:
                size = max(MIN_ALBUM_SIZE, min(MAX_ALBUM_SIZE, int(saved.get("merge_album_size", DEFAULT_ALBUM_SIZE))))
            except (TypeError, ValueError):
                size = DEFAULT_ALBUM_SIZE
            self.merge_size_combo.setCurrentIndex(size - MIN_ALBUM_SIZE)
            policy = str(saved.get("merge_caption_policy") or CAPTION_FIRST)
            if policy not in CAPTION_LABELS:
                policy = CAPTION_FIRST
            self.merge_caption_combo.setCurrentIndex(list(CAPTION_LABELS).index(policy))
            self.merge_delete_check.setChecked(bool(saved.get("merge_delete_source", False)))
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
        return self._persist()


__all__ = ["ForwardOptionsPanel"]
