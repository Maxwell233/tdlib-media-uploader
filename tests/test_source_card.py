"""Upload-style source card and online name resolution for message management."""

from types import SimpleNamespace
import unittest

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.source_names import (
    resolve_source_names, source_display_ids, source_display_name,
)
from tdlib_media_uploader.telegram.tdlib_common import TDLibError

CHANNEL = -1001234567006
CHANNEL_TARGET = {
    "target_mode": "channel", "chat_id": CHANNEL,
    "channel_chat_id": CHANNEL, "forum_topic_id": 0,
}
FORUM_TARGET = {
    "target_mode": "forum_topic", "chat_id": -1001234567002,
    "channel_chat_id": 0, "forum_topic_id": 12345,
}


def _tmp_prefs():
    import tempfile
    from pathlib import Path

    return UiPreferences(Path(tempfile.mkdtemp(prefix="wb_card_")) / "ui.json")


class SourceNameTests(unittest.TestCase):
    def test_display_prefers_names_and_keeps_ids_small(self):
        self.assertEqual(
            source_display_name(CHANNEL_TARGET, {"chat_title": "示例频道 [Demo]"}),
            "频道 · 示例频道 [Demo]",
        )
        self.assertEqual(
            source_display_name(FORUM_TARGET, {"chat_title": "群组A", "topic_name": "话题B"}),
            "群组 · 群组A / 话题B",
        )
        self.assertIn("Chat ID -1001234567002", source_display_name(FORUM_TARGET, {}))
        self.assertEqual(source_display_ids(FORUM_TARGET), "Chat ID -1001234567002 · Topic ID 12345")
        self.assertEqual(source_display_ids(CHANNEL_TARGET), "Chat ID -1001234567006")

    def test_resolve_uses_cache_without_online(self):
        prefs = _tmp_prefs()
        prefs.save_target_label(FORUM_TARGET, chat_title="群组A", topic_name="话题B")
        session = SimpleNamespace(target_client=lambda _c: (_ for _ in ()).throw(AssertionError("offline")))
        self.assertEqual(
            resolve_source_names(FORUM_TARGET, preferences=prefs, session=session, config={}),
            {"chat_title": "群组A", "topic_name": "话题B"},
        )

    def test_resolve_fetches_missing_names_and_caches(self):
        prefs = _tmp_prefs()
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query == {"@type": "getChat", "chat_id": FORUM_TARGET["chat_id"]}:
                return {"@type": "chat", "id": FORUM_TARGET["chat_id"], "title": "群组A",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1234567002,
                                 "is_channel": False}}
            if query["@type"] == "getSupergroup":
                return {"@type": "supergroup", "is_forum": True}
            if query["@type"] == "getForumTopic":
                return {"@type": "forumTopic", "info": {"name": "话题B"}}
            raise AssertionError(query)

        client = SimpleNamespace(request_target_info=request)
        session = SimpleNamespace(target_client=lambda _c: client)
        names = resolve_source_names(FORUM_TARGET, preferences=prefs, session=session, config={})
        self.assertEqual(names, {"chat_title": "群组A", "topic_name": "话题B"})
        self.assertEqual(prefs.get_target_label(FORUM_TARGET), names)
        self.assertIn("getForumTopic", calls)
        # Second call must be satisfied from cache only.
        calls.clear()
        self.assertEqual(resolve_source_names(FORUM_TARGET, preferences=prefs, session=session, config={}), names)
        self.assertEqual(calls, [])

    def test_resolve_fails_softly_on_inaccessible_chat(self):
        prefs = _tmp_prefs()
        client = SimpleNamespace(request_target_info=lambda _q: (_ for _ in ()).throw(
            TDLibError(400, "Chat not found"),
        ))
        session = SimpleNamespace(target_client=lambda _c: client)
        self.assertEqual(resolve_source_names(FORUM_TARGET, preferences=prefs, session=session, config={}), {})


class SourceCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_card_replaces_combo_and_shows_resolved_names(self):
        prefs = _tmp_prefs()
        title_page = TitlePage(preferences=prefs)
        toc_page = TocPage(preferences=prefs)
        calls = []

        def resolve(target):
            calls.append(target["chat_id"])
            return {"chat_title": "群组A", "topic_name": "话题B"}

        manager = MessageManagerPage(
            title_page=title_page, toc_page=toc_page, preferences=prefs, resolve_names=resolve,
        )
        try:
            self.assertTrue(manager.source_combo.isHidden())
            self.assertFalse(manager.pick_source_button.isHidden())
            self.assertEqual(manager.pick_source_button.text(), "选择来源…")
            title_page.set_source_target(FORUM_TARGET)
            self.assertEqual(manager.source_name_label.text(), "群组 · 群组A / 话题B")
            self.assertEqual(manager.source_ids_label.text(), "· -1001234567002")
            self.assertEqual(manager.source_ids_label.toolTip(), "Chat ID -1001234567002 · Topic ID 12345")
            self.assertEqual(
                manager.source_name_label.mapTo(manager, QPoint(0, 0)).y(),
                manager.source_ids_label.mapTo(manager, QPoint(0, 0)).y(),
            )
            self.assertEqual(calls, [FORUM_TARGET["chat_id"]])
            # Switching tab must keep the same card state without extra online calls.
            manager.set_current_tab("title")
            self.assertEqual(manager.source_name_label.text(), "群组 · 群组A / 话题B")
            self.assertEqual(calls, [FORUM_TARGET["chat_id"]])
            emitted = []
            manager.pick_source_requested.connect(emitted.append)
            manager.pick_source_button.click()
            self.assertEqual(emitted, ["forum_topic"])
            self.assertTrue(manager.source_combo.isHidden())
        finally:
            manager.close()

    def test_card_preserves_ids_when_names_unavailable(self):
        prefs = _tmp_prefs()
        manager = MessageManagerPage(
            title_page=TitlePage(preferences=prefs), toc_page=TocPage(preferences=prefs),
            preferences=prefs,
        )
        try:
            manager.toc_page.set_source_target(CHANNEL_TARGET)
            self.assertEqual(manager.source_name_label.text(), "频道 · Chat ID -1001234567006")
            self.assertEqual(manager.source_ids_label.text(), "· -1001234567006")
        finally:
            manager.close()


if __name__ == "__main__":
    unittest.main()
