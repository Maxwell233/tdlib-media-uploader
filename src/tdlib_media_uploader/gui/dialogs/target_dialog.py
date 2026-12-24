# -*- coding: utf-8 -*-
"""Select and confirm a Telegram destination for one media kind."""

from __future__ import annotations

from ...i18n import tr

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidgetItem,
    QMessageBox, QPushButton, QStackedWidget,
)

from ...config.paths import read_version
from ...core.identity import canonical_target
from ..components.primitives import ElidedLabel, Panel
from ..components.telegram_target_editor import TelegramTargetEditor
from ..config_service import write_config_values as _write_config_values
from ..tools import kind_label as _kind_label, require_kind as _require_kind
from ..theme import SPACE
from .target_picker import TargetPicker
from .target_ui import target_buttons, target_ids, target_layout, target_list, target_row, target_title


class TargetDialog(QDialog):
    def __init__(self, kind="video", parent=None, *, session=None, config=None, preferences=None, can_login=None):
        super().__init__(parent)
        self.kind = _require_kind(kind)
        self.session = session
        self.config = config
        self.preferences = preferences
        self.can_login = can_login if can_login is not None else lambda: True
        self._selected = None
        accent = _kind_label(self.kind)
        self.setWindowTitle(tr('修改{0}上传目标 · V{1}').format(accent, read_version()))
        layout = target_layout(self, tr('{0}上传目标').format(accent))
        if session is not None and preferences is not None:
            actions = QHBoxLayout()
            actions.setSpacing(SPACE["xs"])
            for mode, text in (("channel", tr("查找频道…")), ("forum_topic", tr("查找群组和话题…"))):
                button = QPushButton(text)
                button.setObjectName("secondaryButton")
                button.setAutoDefault(False)
                button.clicked.connect(lambda _, mode=mode: self._pick(mode))
                actions.addWidget(button, 1)
            layout.addLayout(actions)

        self.target_editor = TelegramTargetEditor(self.kind, self)
        self._original = self._candidate()
        self.recent = target_list(tr("最近目标"))
        if preferences is not None:
            for target in preferences.recent_targets:
                item = QListWidgetItem(target_row(target, preferences.get_target_label(target)))
                item.setData(Qt.ItemDataRole.UserRole, target)
                self.recent.addItem(item)
                if target == self._original:
                    self.recent.setCurrentItem(item)
        self.recent.itemSelectionChanged.connect(self._use_recent)

        row = QHBoxLayout()
        self.source_label = QLabel(tr("最近目标"))
        self.source_label.setObjectName("sectionTitle")
        row.addWidget(self.source_label)
        row.addStretch()
        self.manual = QPushButton(tr("手动填写 ID"))
        self.manual.setObjectName("secondaryButton")
        self.manual.setCheckable(True)
        self.manual.setAutoDefault(False)
        self.manual.toggled.connect(self._toggle_manual)
        row.addWidget(self.manual)
        layout.addLayout(row)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.recent)
        self.pages.addWidget(self.target_editor)
        layout.addWidget(self.pages, 1)
        if not self.recent.count():
            self.manual.setChecked(True)
            self.manual.hide()

        preview = Panel()
        self.preview_name = ElidedLabel()
        self.preview_name.setObjectName("sectionTitle")
        self.preview_ids = QLabel()
        self.preview_ids.setObjectName("monoLabel")
        self.preview_ids.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hint = QLabel()
        self.hint.setObjectName("mutedLabel")
        preview.body.addWidget(self.preview_name)
        preview.body.addWidget(self.preview_ids)
        preview.body.addWidget(self.hint)
        layout.addWidget(preview)

        buttons, self.save_button, _ = target_buttons(self, tr("保存目标"), self._save)
        layout.addWidget(buttons)
        self.recent.itemDoubleClicked.connect(lambda _item: self.save_button.click())
        self.target_editor.changed.connect(self._refresh_preview)
        self._refresh_preview()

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

    def _toggle_manual(self, manual):
        self.pages.setCurrentWidget(self.target_editor if manual else self.recent)
        self.source_label.setText(tr("手动填写 ID") if manual else tr("最近目标"))
        self.manual.setText(tr("返回最近目标") if manual else tr("手动填写 ID"))

    def _use_recent(self):
        items = self.recent.selectedItems()
        if items:
            self._apply_target(items[0].data(Qt.ItemDataRole.UserRole))

    def _pick(self, mode):
        picker = TargetPicker(self.session, self.config, self.preferences, self.can_login, self, target_mode=mode)
        if picker.exec() == QDialog.DialogCode.Accepted and picker.selection[0]["target_mode"] == mode:
            self._selected = picker.selection
            self._apply_target(picker.selection[0])
        picker.deleteLater()

    def _apply_target(self, target):
        mode = target["target_mode"]
        with QSignalBlocker(self.target_editor):
            self.target_mode.setCurrentIndex(self.target_mode.findData(mode))
            if mode == "channel":
                self.channel_chat_id.setText(str(target["chat_id"]))
            else:
                self.chat_id.setText(str(target["chat_id"]))
                self.topic_id.setText(str(target["forum_topic_id"]))
        self._refresh_preview()

    def _active_values(self):
        keys = {"channel_chat_id"} if self.target_mode.currentData() == "channel" else {"chat_id", "forum_topic_id"}
        keys.add("target_mode")
        return {key: value for key, value in self.target_editor.collect_values().items() if key[1] in keys}

    def _candidate(self):
        return canonical_target({key: value for (_, key), value in self._active_values().items()})

    def _refresh_preview(self):
        valid, message = self.target_editor.validate(active_only=True)
        self.save_button.setEnabled(valid)
        target = self._candidate() if valid else {}
        with QSignalBlocker(self.recent):
            row = next((i for i in range(self.recent.count())
                        if self.recent.item(i).data(Qt.ItemDataRole.UserRole) == target), -1)
            self.recent.setCurrentRow(row)
        self.preview_ids.setVisible(valid)
        if not valid:
            self.preview_name.setText(tr("请选择目标或填写有效 ID"))
            self.hint.setText(message)
            return
        names = self.preferences.get_target_label(target) if self.preferences else {}
        if self._selected and self._selected[0] == target:
            names = self._selected[1]
        self.preview_name.setText(target_title(target, names))
        self.preview_ids.setText(target_ids(target))
        self.hint.setText(tr("当前目标未变，保留扫描结果。") if target == self._original
                          else tr("保存后需重新扫描目录，已入队任务不受影响。"))

    def _save(self):
        valid, msg = self.target_editor.validate(active_only=True)
        if not valid:
            QMessageBox.critical(self, tr("保存失败"), msg)
            return
        target = self._candidate()
        if target != self._original:
            error = _write_config_values(self._active_values())
            if error:
                QMessageBox.critical(self, tr("保存失败"), error)
                return
        if self.preferences is not None:
            if self._selected is not None and target == self._selected[0]:
                self.preferences.save_target_label(target, **self._selected[1])
            self.preferences.remember_target(target)
        self.accept()


__all__ = ["TargetDialog"]
