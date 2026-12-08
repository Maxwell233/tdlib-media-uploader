# -*- coding: utf-8 -*-
"""Target configuration dialog for TDLib Media Uploader."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ...config.paths import read_version
from ...core.identity import canonical_target
from ..components.telegram_target_editor import TelegramTargetEditor
from ..config_service import write_config_values as _write_config_values
from .target_picker import TargetPicker
from ..tools import kind_label as _kind_label, require_kind as _require_kind


class TargetDialog(QDialog):
    """Lightweight dialog editing ONLY the Telegram destination target for the selected media kind."""

    def __init__(self, kind="video", parent=None, *, session=None, config=None, preferences=None, can_login=None):
        kind = _require_kind(kind)
        super().__init__(parent)
        self.kind = kind
        self.session = session
        self.config = config
        self.preferences = preferences
        self.can_login = can_login if can_login is not None else lambda: True
        self._selected = None
        accent = _kind_label(self.kind)
        version = read_version()
        self.setWindowTitle(f"修改{accent}上传目标 · V{version}")
        self.setMinimumWidth(480)
        self.resize(520, 280)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        # 1. Target editor component
        self.target_editor = TelegramTargetEditor(self.kind, self)
        layout.addWidget(self.target_editor)
        if session is not None and preferences is not None:
            pick = QPushButton()
            pick.setAutoDefault(False)
            pick.clicked.connect(self._pick)
            layout.addWidget(pick)

            def update_lookup_label():
                pick.setText("查找频道…" if self.target_mode.currentData() == "channel" else "查找群组和话题…")

            self.target_mode.currentIndexChanged.connect(update_lookup_label)
            update_lookup_label()

        # 2. Informative hint
        hint = QLabel(
            "频道使用频道 Chat ID。超级群组话题使用群组 Chat ID 和 Forum Topic ID。\n"
            "相册大小、排序方式与文件名格式等媒体参数请前往“设置 -> 上传参数”中调整。"
        )
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        layout.addStretch(1)

        # 3. Action buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def target_mode(self):
        return self.target_editor.target_mode

    @property
    def chat_id(self):
        return self.target_editor.chat_id

    @property
    def channel_chat_id(self):
        return self.target_editor.channel_chat_id

    @property
    def topic_id(self):
        return self.target_editor.topic_id

    def _pick(self):
        mode = self.target_mode.currentData()
        picker = TargetPicker(self.session, self.config, self.preferences, self.can_login, self, target_mode=mode)
        if picker.exec() == QDialog.DialogCode.Accepted:
            target, _ = picker.selection
            if target["target_mode"] == mode:
                self._selected = picker.selection
                if mode == "channel":
                    self.channel_chat_id.setText(str(target["chat_id"]))
                else:
                    self.chat_id.setText(str(target["chat_id"]))
                    self.topic_id.setText(str(target["forum_topic_id"]))
        picker.deleteLater()

    def _save(self):
        valid, msg = self.target_editor.validate()
        if not valid:
            QMessageBox.critical(self, "保存失败", msg)
            return

        values = self.target_editor.collect_values(self.kind)
        error = _write_config_values(values)
        if error:
            QMessageBox.critical(self, "保存失败", error)
            return
        if self.preferences is not None:
            target = canonical_target({key: value for (_, key), value in values.items()})
            if self._selected is not None and target == self._selected[0]:
                self.preferences.save_target_label(target, **self._selected[1])
            self.preferences.remember_target(target)
        self.accept()


__all__ = ["TargetDialog"]
