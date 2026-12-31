"""Upload-style source selection and chat materialization for history scans."""

from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from tdlib_media_uploader.gui import config_service, main_window
from tdlib_media_uploader.gui.dialogs import target_dialog
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.targets import TargetDirectory, TargetRejected
from tdlib_media_uploader.telegram.tdlib_common import TDLibError

CHANNEL = -1001234567006
CHANNEL_TARGET = {
    "target_mode": "channel", "chat_id": CHANNEL,
    "channel_chat_id": CHANNEL, "forum_topic_id": 0,
}
FORUM_TARGET = {
    "target_mode": "forum_topic", "chat_id": -1001234567002,
    "channel_chat_id": 0, "forum_topic_id": 109218,
}
PLAIN_GROUP_TARGET = {
    "target_mode": "forum_topic", "chat_id": -1001234567003,
    "channel_chat_id": 0, "forum_topic_id": 0,
}


class SourceChatTests(unittest.TestCase):
    def test_ensure_chat_materializes_unknown_channel(self):
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "getChat":
                raise TDLibError(400, "Chat not found")
            return {"@type": "chat", "id": CHANNEL, "title": "示例频道"}

        chat = TargetDirectory(request).ensure_chat(CHANNEL)
        self.assertEqual(chat["id"], CHANNEL)
        self.assertEqual(calls, ["getChat", "createSupergroupChat"])

    def test_verify_source_channel_returns_names(self):
        def request(query):
            if query["@type"] == "getChat":
                return {"@type": "chat", "id": CHANNEL, "title": "示例频道",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567006,
                                 "is_channel": True}}
            raise AssertionError(query)

        chat, names = TargetDirectory(request).verify_source(CHANNEL_TARGET)
        self.assertEqual(chat["id"], CHANNEL)
        self.assertEqual(names, {"chat_title": "示例频道", "topic_name": ""})

    def test_verify_source_forum_topic_checks_topic(self):
        def request(query):
            if query["@type"] == "getChat":
                return {"@type": "chat", "id": FORUM_TARGET["chat_id"], "title": "群组",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567002,
                                 "is_channel": False}}
            if query["@type"] == "getSupergroup":
                return {"@type": "supergroup", "is_forum": True}
            if query["@type"] == "getForumTopic":
                return {"@type": "forumTopic", "info": {"name": "test"}}
            raise AssertionError(query)

        _chat, names = TargetDirectory(request).verify_source(FORUM_TARGET)
        self.assertEqual(names, {"chat_title": "群组", "topic_name": "test"})

    def test_verify_source_rejects_inaccessible_chat(self):
        def request(_query):
            raise TDLibError(400, "Chat not found")

        with self.assertRaises(TargetRejected):
            TargetDirectory(request).verify_source(CHANNEL_TARGET)

    def test_source_error_message_adds_actionable_hint(self):
        text = main_window._source_error_message("TDLib error 400: Chat not found")
        self.assertIn("查找频道 / 查找群组和话题", text)
        self.assertIn("最近目标", text)
        self.assertEqual(main_window._source_error_message("其他错误"), "其他错误")

    def test_download_and_forward_failure_handlers_use_module_helper(self):
        statuses = []
        warnings = []
        stub = SimpleNamespace(
            _close_after_download=False,
            _close_after_forward=False,
            _forward_operation="forward",
            _forward_progress_hint=lambda: "",
            _download_release=lambda: None,
            _forward_release=lambda: None,
            download_page=SimpleNamespace(set_status=statuses.append),
            forward_page=SimpleNamespace(set_status=statuses.append),
        )
        with patch.object(main_window.QMessageBox, "warning", lambda *_a: warnings.append(_a)):
            main_window.MainWindow._download_failed(stub, "TDLib error 400: Chat not found")
            main_window.MainWindow._forward_failed(stub, "TDLib error 400: Chat not found")
        self.assertEqual(len(warnings), 2)
        for text in statuses + [w[2] for w in warnings]:
            self.assertIn("查找频道 / 查找群组和话题", text)


class SourceTargetDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_source_mode_verifies_online_and_does_not_rewrite_config(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道")
        client = SimpleNamespace(request_target_info=lambda query, cancelled=None: {
            "@type": "chat", "id": CHANNEL, "title": "示例频道 [Demo]",
            "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567006,
                     "is_channel": True},
        } if query["@type"] == "getChat" else None)
        session = SimpleNamespace(target_client=lambda _config: client)
        writes = []
        with patch.object(target_dialog, "_write_config_values", writes.append):
            dialog = target_dialog.TargetDialog(
                "video", session=session, config=config_service.get_config(),
                preferences=prefs, source_mode=True, initial_mode="channel",
            )
            self.assertEqual(dialog.target_mode.currentData(), "channel")
            self.assertEqual(dialog.save_button.text(), "使用此来源")
            dialog.recent.setCurrentRow(0)
            dialog._save()
            self._pump_until(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(writes, [])
        self.assertEqual(dialog.selection[0], CHANNEL_TARGET)
        self.assertEqual(dialog.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_mode_allows_offline_recent_selection(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道 [Demo]")
        session = SimpleNamespace(target_client=lambda _config: None)
        dialog = target_dialog.TargetDialog(
            "video", session=session, config=config_service.get_config(),
            preferences=prefs, source_mode=True, initial_mode="channel",
        )
        dialog.recent.setCurrentRow(0)
        self.assertIn("未连接时可直接选择", dialog.hint.text())
        with patch.object(target_dialog.QMessageBox, "warning") as warning:
            dialog._save()
        warning.assert_not_called()
        self.assertEqual(dialog.selection[0], CHANNEL_TARGET)
        self.assertEqual(dialog.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_mode_rejects_stale_chat_with_warning(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        client = SimpleNamespace(request_target_info=lambda _query, cancelled=None: (_ for _ in ()).throw(
            TDLibError(400, "Chat not found"),
        ))
        session = SimpleNamespace(target_client=lambda _config: client)
        dialog = target_dialog.TargetDialog(
            "video", session=session, config=config_service.get_config(),
            preferences=prefs, source_mode=True, initial_mode="channel",
        )
        dialog.recent.setCurrentRow(0)
        with patch.object(target_dialog.QMessageBox, "warning") as warning:
            dialog._save()
            self._pump_until(lambda: warning.called)
        self.assertIsNone(dialog.selection)
        warning.assert_called_once()
        self.assertIn("查找频道 / 查找群组和话题", warning.call_args.args[2])

    def test_source_verification_runs_off_gui_thread(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道")
        gate = threading.Event()

        def request(query, cancelled=None):
            if not gate.wait(3):
                raise TimeoutError("TDLib 请求超时：getChat")
            return {"@type": "chat", "id": CHANNEL, "title": "示例频道 [Demo]",
                    "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567006,
                             "is_channel": True}}

        client = SimpleNamespace(request_target_info=request)
        session = SimpleNamespace(target_client=lambda _config: client)
        dialog = target_dialog.TargetDialog(
            "video", session=session, config=config_service.get_config(),
            preferences=prefs, source_mode=True, initial_mode="channel",
        )
        dialog.recent.setCurrentRow(0)
        try:
            dialog._save()
            self.assertFalse(gate.is_set())
            self.assertIsNotNone(dialog._verify_worker)
            self.assertFalse(dialog.save_button.isEnabled())
            self.assertIn("正在在线核对", dialog.hint.text())
            gate.set()
            self._pump_until(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        finally:
            gate.set()
            if dialog._verify_worker is not None:
                dialog._verify_worker.wait(3000)
        self.assertEqual(dialog.selection[0], CHANNEL_TARGET)
        self.assertEqual(dialog.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_timeout_falls_back_to_cached_names(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道 [Demo]")
        client = SimpleNamespace(request_target_info=lambda _query, cancelled=None: (_ for _ in ()).throw(
            TimeoutError("TDLib 请求超时：getChat"),
        ))
        session = SimpleNamespace(target_client=lambda _config: client)
        dialog = target_dialog.TargetDialog(
            "video", session=session, config=config_service.get_config(),
            preferences=prefs, source_mode=True, initial_mode="channel",
        )
        dialog.recent.setCurrentRow(0)
        with patch.object(target_dialog.QMessageBox, "warning") as warning:
            dialog._save()
            self._pump_until(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        warning.assert_not_called()
        self.assertEqual(dialog.selection[0], CHANNEL_TARGET)
        self.assertEqual(dialog.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_plain_group_source_is_remembered_and_reloaded(self):
        path = self._tmp()
        prefs = UiPreferences(path)
        prefs.remember_target(PLAIN_GROUP_TARGET)
        prefs.save_target_label(PLAIN_GROUP_TARGET, chat_title="示例群组")
        self.assertTrue(prefs.save_shared_message_source(PLAIN_GROUP_TARGET))
        reloaded = UiPreferences(path)
        self.assertIn(PLAIN_GROUP_TARGET, reloaded.recent_targets)
        self.assertEqual(reloaded.get_shared_message_source(), PLAIN_GROUP_TARGET)
        self.assertEqual(reloaded.get_target_label(PLAIN_GROUP_TARGET), {"chat_title": "示例群组", "topic_name": ""})

    def test_plain_group_source_accepts_and_upload_dialog_hides_it(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(PLAIN_GROUP_TARGET)
        prefs.save_target_label(PLAIN_GROUP_TARGET, chat_title="示例群组")
        client = SimpleNamespace(request_target_info=lambda _query, cancelled=None: {
            "@type": "chat", "id": PLAIN_GROUP_TARGET["chat_id"], "title": "示例群组",
            "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567003,
                     "is_channel": False},
        })
        session = SimpleNamespace(target_client=lambda _config: client)
        source_dialog = target_dialog.TargetDialog(
            "video", session=session, config=config_service.get_config(),
            preferences=prefs, source_mode=True, initial_mode="forum_topic",
        )
        source_dialog.recent.setCurrentRow(0)
        with patch.object(target_dialog.QMessageBox, "warning") as warning:
            source_dialog._save()
            self._pump_until(lambda: source_dialog.result() == QDialog.DialogCode.Accepted)
        warning.assert_not_called()
        self.assertEqual(source_dialog.selection[0], PLAIN_GROUP_TARGET)
        self.assertEqual(source_dialog.selection[1]["chat_title"], "示例群组")
        upload_dialog = target_dialog.TargetDialog(
            "video", preferences=prefs, source_mode=False, initial_mode="forum_topic",
        )
        self.assertEqual(upload_dialog.recent.count(), 0)
        from tdlib_media_uploader.gui.pages.title_editor import TitlePage
        self.assertEqual(
            TitlePage._format_choice(PLAIN_GROUP_TARGET, {"chat_title": "示例群组"}),
            "示例群组 · 群组",
        )
        self.assertIn(
            "群组话题",
            TitlePage._format_choice(FORUM_TARGET, {"chat_title": "库存整理", "topic_name": "test"}),
        )

    @staticmethod
    def _pump_until(condition, timeout=6.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.02)
        QApplication.processEvents()
        assert condition(), "等待来源核对完成超时"

    @staticmethod
    def _tmp():
        import tempfile
        from pathlib import Path

        return Path(tempfile.mkdtemp(prefix="wb_source_")) / "ui.json"


if __name__ == "__main__":
    unittest.main()
