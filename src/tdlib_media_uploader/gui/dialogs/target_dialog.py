# -*- coding: utf-8 -*-
"""Select and confirm a Telegram destination for one media kind."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidgetItem,
    QMessageBox, QPushButton, QStackedWidget,
)

from ...config.paths import read_version
from ...core.identity import canonical_target
from ..components.primitives import ElidedLabel, Panel
from ..components.telegram_target_editor import TelegramTargetEditor
from ..config_service import write_config_values as _write_config_values
from ..source_names import resolve_source_names
from ..target_lookup import TargetLookupWorker
from ..tools import kind_label as _kind_label, require_kind as _require_kind
from ..theme import SPACE
from .target_picker import TargetPicker
from .target_ui import target_buttons, target_ids, target_layout, target_list, target_row, target_title


class TargetDialog(QDialog):
    def __init__(self, kind="video", parent=None, *, session=None, config=None,
                 preferences=None, can_login=None, source_mode=False, initial_mode=None):
        super().__init__(parent)
        self.kind = _require_kind(kind)
        self.session = session
        self.config = config
        self.preferences = preferences
        self.can_login = can_login if can_login is not None else lambda: True
        self.source_mode = bool(source_mode)
        self.selection = None
        self._selected = None
        self._verify_worker = None
        self._verify_target = None
        self._verify_names = {}
        self._closing = False
        accent = _kind_label(self.kind)
        self.setWindowTitle(
            f"选择来源频道/群组 · V{read_version()}" if self.source_mode
            else f"修改{accent}上传目标 · V{read_version()}"
        )
        layout = target_layout(self, "选择来源" if self.source_mode else f"{accent}上传目标")
        if session is not None and preferences is not None:
            actions = QHBoxLayout()
            actions.setSpacing(SPACE["xs"])
            for mode, text in (("channel", "查找频道…"), ("forum_topic", "查找群组和话题…")):
                button = QPushButton(text)
                button.setObjectName("secondaryButton")
                button.setAutoDefault(False)
                button.clicked.connect(lambda _, mode=mode: self._pick(mode))
                actions.addWidget(button, 1)
            layout.addLayout(actions)

        self.target_editor = TelegramTargetEditor(self.kind, self)
        if self.source_mode:
            self.target_editor.allow_plain_group = True
        if initial_mode in {"channel", "forum_topic"}:
            index = self.target_editor.target_mode.findData(initial_mode)
            if index >= 0:
                self.target_editor.target_mode.blockSignals(True)
                self.target_editor.target_mode.setCurrentIndex(index)
                self.target_editor.target_mode.blockSignals(False)
        self._original = self._candidate()
        self.recent = target_list("最近目标")
        if preferences is not None:
            for target in preferences.recent_targets:
                if not self.source_mode and target["target_mode"] == "forum_topic" and not target["forum_topic_id"]:
                    continue
                names = resolve_source_names(
                    target, preferences=preferences,
                    online=False,
                )
                item = QListWidgetItem(target_row(target, names))
                item.setData(Qt.ItemDataRole.UserRole, target)
                self.recent.addItem(item)
                if target == self._original:
                    self.recent.setCurrentItem(item)
        self.recent.itemSelectionChanged.connect(self._use_recent)

        row = QHBoxLayout()
        self.source_label = QLabel("最近目标")
        self.source_label.setObjectName("sectionTitle")
        row.addWidget(self.source_label)
        row.addStretch()
        self.manual = QPushButton("手动填写 ID")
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

        buttons, self.save_button, _ = target_buttons(
            self, "使用此来源" if self.source_mode else "保存目标", self._save,
        )
        layout.addWidget(buttons)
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
        self.source_label.setText("手动填写 ID" if manual else "最近目标")
        self.manual.setText("返回最近目标" if manual else "手动填写 ID")

    def _use_recent(self):
        items = self.recent.selectedItems()
        if items:
            self._apply_target(items[0].data(Qt.ItemDataRole.UserRole))

    def _pick(self, mode):
        kwargs = {"target_mode": mode}
        if self.source_mode and mode == "forum_topic":
            kwargs["allow_plain_group"] = True
        picker = TargetPicker(
            self.session, self.config, self.preferences, self.can_login, self, **kwargs,
        )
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

    def _client(self):
        """Return a ready read-only TDLib client, or None while offline."""
        return self.session.target_client(self.config) if self.session is not None else None

    def _active_values(self):
        keys = {"channel_chat_id"} if self.target_mode.currentData() == "channel" else {"chat_id", "forum_topic_id"}
        keys.add("target_mode")
        return {key: value for key, value in self.target_editor.collect_values().items() if key[1] in keys}

    def _candidate(self):
        return canonical_target({key: value for (_, key), value in self._active_values().items()})

    def _refresh_preview(self):
        valid, message = self.target_editor.validate(active_only=True)
        if self._verify_worker is not None:
            return
        self.save_button.setEnabled(valid)
        target = self._candidate() if valid else {}
        with QSignalBlocker(self.recent):
            row = next((i for i in range(self.recent.count())
                        if self.recent.item(i).data(Qt.ItemDataRole.UserRole) == target), -1)
            self.recent.setCurrentRow(row)
        self.preview_ids.setVisible(valid)
        if not valid:
            self.preview_name.setText("请选择目标或填写有效 ID")
            self.hint.setText(message)
            return
        names = resolve_source_names(
            target, preferences=self.preferences, online=False,
        ) if self.preferences else {}
        if self._selected and self._selected[0] == target:
            names = {**names, **{k: v for k, v in self._selected[1].items() if v}}
        self.preview_name.setText(target_title(target, names))
        self.preview_ids.setText(target_ids(target))
        self.hint.setText(
            ("将在线核对当前账号能否读取该来源。"
             if self._client() is not None else
             "未连接时可直接选择，读取历史时将自动在线核对来源。")
            if self.source_mode else
            ("当前目标未变，保留扫描结果。" if target == self._original
             else "保存后需重新扫描目录，已入队任务不受影响。")
        )

    def _save_source(self, target):
        names = dict(self._selected[1]) if self._selected and self._selected[0] == target else {}
        client = self._client()
        if client is None or self._verify_worker is not None:
            self._accept_source(target, names, None)
            return
        # Online verification must never freeze the Qt main thread: TDLib may
        # take up to 10s per request (getChat / createSupergroupChat /
        # getSupergroup) when a chat is not cached locally.
        self._verify_target = target
        self._verify_names = names
        self._verify_worker = TargetLookupWorker(
            lambda cancelled: TargetLookupWorker.directory(client, cancelled).verify_source(target),
            self,
        )
        self._verify_worker.finished.connect(self._source_verified)
        self.save_button.setEnabled(False)
        self.target_editor.setEnabled(False)
        self.hint.setText("正在在线核对当前账号能否读取该来源…")
        self._verify_worker.start()

    @Slot()
    def _source_verified(self):
        from ...telegram.targets import TargetRejected

        worker, self._verify_worker = self._verify_worker, None
        if worker is None:
            return
        worker.deleteLater()
        target = self._verify_target
        names = dict(self._verify_names)
        error, verified = worker.error, worker.result
        if self._closing:
            super().reject()
            return
        self.save_button.setEnabled(True)
        self.target_editor.setEnabled(True)
        if isinstance(error, TargetRejected):
            self._refresh_preview()
            QMessageBox.warning(
                self, "来源不可用",
                f"当前登录账号无法读取该来源：{error}\n\n"
                "可能原因：已退出该频道/群组、频道已删除，或最近目标来自其他账号。\n"
                "请点击「查找频道 / 查找群组和话题」重新在线选择，或手动填写 ID。",
            )
            return
        if error is not None and not isinstance(error, (TimeoutError, OSError, RuntimeError, ValueError)):
            self._refresh_preview()
            QMessageBox.warning(self, "来源核对失败", f"无法核对当前来源：{error}")
            return
        # Timeout / connection / session errors degrade to cached names, just
        # like offline selection; the history scan verifies the source again.
        verified_names = verified[1] if verified else None
        self._accept_source(target, names, verified_names)

    def _accept_source(self, target, names, verified_names):
        if verified_names:
            for key, value in verified_names.items():
                if value and not names.get(key):
                    names[key] = value
        elif self.preferences is not None:
            for key, value in resolve_source_names(target, preferences=self.preferences, online=False).items():
                if value and not names.get(key):
                    names[key] = value
        self.selection = target, names
        if self.preferences is not None:
            if names:
                self.preferences.save_target_label(target, **names)
            self.preferences.remember_target(target)
        self.accept()

    def reject(self):
        if self._verify_worker is not None:
            self._closing = True
            self._verify_worker.request_stop()
            self.save_button.setEnabled(False)
            self.hint.setText("正在结束来源核对…")
            return
        super().reject()

    def _save(self):
        valid, msg = self.target_editor.validate(active_only=True)
        if not valid:
            QMessageBox.critical(self, "保存失败" if not self.source_mode else "来源无效", msg)
            return
        target = self._candidate()
        if self.source_mode:
            self._save_source(target)
            return
        if target != self._original:
            error = _write_config_values(self._active_values())
            if error:
                QMessageBox.critical(self, "保存失败", error)
                return
        if self.preferences is not None:
            if self._selected is not None and target == self._selected[0]:
                self.preferences.save_target_label(target, **self._selected[1])
            self.preferences.remember_target(target)
        self.accept()


__all__ = ["TargetDialog"]
