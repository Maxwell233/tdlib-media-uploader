"""Upload-style source selection and chat materialization for history scans."""

from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from tdlib_media_uploader.gui import main_window
from tdlib_media_uploader.gui.dialogs import target_picker as target_picker_module
from tdlib_media_uploader.gui.dialogs.target_picker import TargetPicker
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
        self.assertIn("查找目标", text)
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
            self.assertIn("查找目标", text)


class SourceTargetPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _picker(self, prefs, session, **kwargs):
        picker = TargetPicker(
            session, None, prefs, lambda: False,
            target_mode="all", source_mode=True, **kwargs,
        )
        self._pump_until(lambda: picker._worker is None)
        picker._show_recent()
        return picker

    def test_source_mode_verifies_online_and_does_not_rewrite_config(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道")
        client = SimpleNamespace(request_target_info=lambda query, cancelled=None: {
            "@type": "chat", "id": CHANNEL, "title": "示例频道 [Demo]",
            "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567006,
                     "is_channel": True},
        } if query["@type"] == "getChat" else None)
        picker = self._picker(prefs, SimpleNamespace(target_client=lambda _config: client))
        with patch.object(main_window, "_write_config_values") as writes:
            picker.results.setCurrentRow(0)
            picker.choose.click()
            self._pump_until(lambda: picker.result() == QDialog.DialogCode.Accepted)
        writes.assert_not_called()
        self.assertEqual(picker.selection[0], CHANNEL_TARGET)
        self.assertEqual(picker.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_mode_allows_offline_recent_selection(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道 [Demo]")
        picker = self._picker(prefs, SimpleNamespace(target_client=lambda _config: None))
        picker.results.setCurrentRow(0)
        with patch.object(target_picker_module.QMessageBox, "warning") as warning:
            picker.choose.click()
        warning.assert_not_called()
        self.assertEqual(picker.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(picker.selection[0], CHANNEL_TARGET)
        self.assertEqual(picker.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_mode_rejects_stale_chat_with_warning(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        client = SimpleNamespace(request_target_info=lambda _query, cancelled=None: (_ for _ in ()).throw(
            TDLibError(400, "Chat not found"),
        ))
        picker = self._picker(prefs, SimpleNamespace(target_client=lambda _config: client))
        picker.results.setCurrentRow(0)
        with patch.object(target_picker_module.QMessageBox, "warning") as warning:
            picker.choose.click()
            self._pump_until(lambda: warning.called)
        self.assertIsNone(picker.selection)
        warning.assert_called_once()
        self.assertIn("来源不可用", warning.call_args.args[1])
        self.assertIn("重新在线选择来源", warning.call_args.args[2])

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
        picker = self._picker(prefs, SimpleNamespace(target_client=lambda _config: client))
        picker.results.setCurrentRow(0)
        try:
            picker.choose.click()
            self.assertFalse(gate.is_set())
            self.assertIsNotNone(picker._worker)
            self.assertFalse(picker.choose.isEnabled())
            self.assertIn("正在在线核对", picker.status.text())
            gate.set()
            self._pump_until(lambda: picker.result() == QDialog.DialogCode.Accepted)
        finally:
            gate.set()
            if picker._worker is not None:
                picker._worker.wait(3000)
        self.assertEqual(picker.selection[0], CHANNEL_TARGET)
        self.assertEqual(picker.selection[1]["chat_title"], "示例频道 [Demo]")

    def test_source_timeout_falls_back_to_cached_names(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(CHANNEL_TARGET)
        prefs.save_target_label(CHANNEL_TARGET, chat_title="示例频道 [Demo]")
        client = SimpleNamespace(request_target_info=lambda _query, cancelled=None: (_ for _ in ()).throw(
            TimeoutError("TDLib 请求超时：getChat"),
        ))
        picker = self._picker(prefs, SimpleNamespace(target_client=lambda _config: client))
        picker.results.setCurrentRow(0)
        with patch.object(target_picker_module.QMessageBox, "warning") as warning:
            picker.choose.click()
            self._pump_until(lambda: picker.result() == QDialog.DialogCode.Accepted)
        warning.assert_not_called()
        self.assertEqual(picker.selection[0], CHANNEL_TARGET)
        self.assertEqual(picker.selection[1]["chat_title"], "示例频道 [Demo]")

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

    def test_plain_group_source_accepts_and_merged_picker_shows_it(self):
        prefs = UiPreferences(self._tmp())
        prefs.remember_target(PLAIN_GROUP_TARGET)
        prefs.save_target_label(PLAIN_GROUP_TARGET, chat_title="示例群组")

        def request(query, cancelled=None):
            if query["@type"] == "getChat":
                return {"@type": "chat", "id": PLAIN_GROUP_TARGET["chat_id"], "title": "示例群组",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567003,
                                 "is_channel": False}}
            if query["@type"] == "getSupergroup":
                return {"@type": "supergroup", "is_forum": False}
            return None

        session = SimpleNamespace(target_client=lambda _config: SimpleNamespace(request_target_info=request))
        picker = self._picker(prefs, session)
        picker.results.setCurrentRow(0)
        with patch.object(target_picker_module.QMessageBox, "warning") as warning:
            picker.choose.click()
            self._pump_until(lambda: picker.result() == QDialog.DialogCode.Accepted)
        warning.assert_not_called()
        self.assertEqual(picker.selection[0], PLAIN_GROUP_TARGET)
        self.assertEqual(picker.selection[1]["chat_title"], "示例群组")
        merged = TargetPicker(SimpleNamespace(target_client=lambda _config: None), None, prefs,
                              lambda: False, target_mode="all")
        self.assertIn("示例群组", merged.results.item(0).text())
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
