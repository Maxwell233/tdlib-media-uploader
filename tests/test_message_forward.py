# -*- coding: utf-8 -*-
"""Tests for message forwarding backend and workbench page."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt

from tdlib_media_uploader.gui.pages.message_forward import MessageForwardPage
from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.message_forward import (
    COPY_MODE, DEFAULT_PACING, FORWARD_MODE, ForwardCancelled, ForwardItem, ForwardOptions,
    ForwardResult, fetch_raw_messages, forward_items, forward_messages, pacing_values,
)
from tdlib_media_uploader.telegram.scan_scope import COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, ScanScope
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


def _raw_msg(mid, *, date=0, content_type="messageText", text="", album=0, thread=0):
    content = {"@type": content_type}
    if text:
        content["caption" if content_type != "messageText" else "text"] = {"@type": "formattedText", "text": text}
    return {
        "@type": "message", "id": mid, "date": date or 1700000000 + mid,
        "media_album_id": album, "content": content,
        "message_thread_id": thread,
    }


class ForwardBackendTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="wb_forward_"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_forward_items_skips_service_and_sorts_oldest_first(self):
        raw = [
            _raw_msg(9, text="newest"),
            {"@type": "message", "id": 10, "content": {"@type": "messageService"}},
            _raw_msg(2, content_type="messagePhoto", text="  a  photo  "),
            _raw_msg(5, text="middle"),
        ]
        items = forward_items(raw)
        self.assertEqual([item.message_id for item in items], [2, 5, 9])
        self.assertEqual(items[0].label, "图片")
        self.assertEqual(items[0].summary, "a photo")
        self.assertEqual(items[1].label, "文字")

    def test_options_normalized(self):
        opts = ForwardOptions(mode="unknown", remove_caption=True, batch_size=999, interval=-1).normalized()
        self.assertEqual(opts.mode, FORWARD_MODE)
        self.assertFalse(opts.remove_caption)
        self.assertEqual(opts.batch_size, 100)
        self.assertEqual(opts.interval, 0.0)
        copy = ForwardOptions(mode=COPY_MODE, remove_caption=True, batch_size=3).normalized()
        self.assertEqual(copy.mode, COPY_MODE)
        self.assertTrue(copy.remove_caption)

    def test_fetch_raw_messages_count_scope_and_topic(self):
        queries = []

        def request(query):
            queries.append(query)
            if query["@type"] == "getForumTopicHistory":
                return {"messages": [_raw_msg(8), _raw_msg(7), _raw_msg(6), _raw_msg(5)]}
            return {"messages": []}

        raw, scanned = fetch_raw_messages(
            request, -100123, topic_id=42,
            scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=2),
        )
        self.assertEqual([m["id"] for m in raw], [7, 8])
        self.assertEqual(scanned, 2)
        self.assertEqual(queries[0]["forum_topic_id"], 42)

    def test_fetch_raw_messages_group_unit_keeps_album(self):
        def request(_query):
            return {"messages": [
                _raw_msg(5, album=77), _raw_msg(4, album=77), _raw_msg(3, album=78),
            ]}

        raw, _scanned = fetch_raw_messages(
            request, -100123,
            scope=ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=1),
        )
        self.assertEqual([m["id"] for m in raw], [4, 5])

    def test_forward_messages_original_mode_batches_and_topic(self):
        queries = []

        def request(query):
            queries.append(query)
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 1000 + idx} for idx in range(len(query["message_ids"]))
            ]}

        items = [ForwardItem(message_id=mid) for mid in (1, 2, 3, 4, 5)]
        notes = []
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002, to_topic_id=9,
            options=ForwardOptions(batch_size=2), progress=notes.append,
        )
        self.assertEqual(result.forwarded, [1, 2, 3, 4, 5])
        self.assertEqual(result.failed, [])
        self.assertEqual(len(queries), 3)
        self.assertFalse(queries[0]["send_copy"])
        self.assertFalse(queries[0]["remove_caption"])
        self.assertEqual(queries[0]["from_chat_id"], -1001)
        self.assertEqual(queries[0]["chat_id"], -1002)
        self.assertEqual(queries[0]["topic_id"], {"@type": "messageTopicForum", "forum_topic_id": 9})
        self.assertEqual(queries[0]["message_ids"], [1, 2])
        self.assertTrue(any("4/5" in note for note in notes))

    def test_forward_messages_copy_mode_remove_caption(self):
        queries = []

        def request(query):
            queries.append(query)
            return {"@type": "messages", "messages": [{"@type": "message", "id": 500}]}

        result = forward_messages(
            request, [ForwardItem(message_id=42)], from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(mode=COPY_MODE, remove_caption=True),
        )
        self.assertEqual(result.forwarded, [42])
        self.assertTrue(queries[0]["send_copy"])
        self.assertTrue(queries[0]["remove_caption"])

    def test_forward_messages_isolates_protected_items(self):
        def request(query):
            ids = query["message_ids"]
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900 + idx} if mid != 2 else None
                for idx, mid in enumerate(ids)
            ]}

        result = forward_messages(
            request, [ForwardItem(message_id=i, text=f"msg {i}") for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002,
        )
        self.assertEqual(result.forwarded, [1, 3])
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(result.failed[0]["message_id"], 2)
        self.assertIn("受保护", result.failed[0]["error"])

    def test_forward_messages_isolates_batch_error(self):
        def request(query):
            if set(query["message_ids"]) & {1, 2}:
                raise RuntimeError("CHAT_FORWARDS_RESTRICTED")
            return {"@type": "messages", "messages": [{"@type": "message", "id": 800}]}

        result = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002, options=ForwardOptions(batch_size=2),
        )
        self.assertEqual(result.forwarded, [3])
        self.assertEqual([f["message_id"] for f in result.failed], [1, 2])

    def test_forward_messages_retries_failed_batch_itemwise(self):
        def request(query):
            ids = query["message_ids"]
            if len(ids) > 1:
                raise RuntimeError("BATCH_REJECTED")
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900} if ids[0] != 2 else None
            ]}

        result = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002, options=ForwardOptions(batch_size=3),
        )
        self.assertEqual(result.forwarded, [1, 3])
        self.assertEqual([f["message_id"] for f in result.failed], [2])

    def test_forward_messages_backs_off_after_flood_wait(self):
        notes = []

        def request(query):
            if len(notes) == 0:
                raise TDLibError(429, "Too Many Requests: retry after 0")
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 700 + idx}
                for idx, _ in enumerate(query["message_ids"])
            ]}

        result = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3, 4)],
            from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=1, interval=0.0, pacing=DEFAULT_PACING),
            progress=notes.append,
        )
        self.assertEqual(result.forwarded, [1, 2, 3, 4])
        self.assertTrue(any("自动放缓转发节奏" in text for text in notes))

    def test_forward_messages_retries_flood_wait(self):
        calls = []

        def request(query):
            calls.append(query)
            if len(calls) == 1:
                raise TDLibError(429, "Too Many Requests: retry after 0")
            return {"@type": "messages", "messages": [{"@type": "message", "id": 700}]}

        result = forward_messages(
            request, [ForwardItem(message_id=1)], from_chat_id=-1001, to_chat_id=-1002,
        )
        self.assertEqual(result.forwarded, [1])
        self.assertEqual(len(calls), 2)

    def test_forward_messages_cancellation(self):
        def request(_query):
            return {"@type": "messages", "messages": []}

        with self.assertRaises(ForwardCancelled):
            forward_messages(
                request, [ForwardItem(message_id=1)], from_chat_id=-1001, to_chat_id=-1002,
                cancelled=lambda: True,
            )


class ForwardPageTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(tempfile.mkdtemp(prefix="wb_forward_ui_"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_page_options_and_items(self):
        from tdlib_media_uploader.gui.settings import ForwardOptionsPanel

        prefs = UiPreferences(self.root / "prefs.json")
        options = ForwardOptionsPanel(preferences=prefs)
        page = MessageForwardPage(preferences=prefs)
        self.assertEqual(page.mode(), FORWARD_MODE)
        self.assertFalse(options.remove_caption_check.isEnabled())
        self.assertFalse(page.forward_button.isEnabled())

        target = {"target_mode": "channel", "chat_id": -100555, "channel_chat_id": -100555, "forum_topic_id": 0}
        options.set_target(target, "Archive Channel")
        self.assertIn("Archive", options.target_label.text())
        self.assertEqual(page.target(), target)
        self.assertEqual(options.pacing(), DEFAULT_PACING)
        self.assertEqual(
            (page.forward_options().batch_size, page.forward_options().interval),
            pacing_values(DEFAULT_PACING),
        )
        options.pacing_combo.setCurrentIndex(0)
        self.assertEqual(options.pacing(), "fast")
        self.assertEqual(
            (page.forward_options().batch_size, page.forward_options().interval),
            pacing_values("fast"),
        )
        options.pacing_combo.setCurrentIndex(2)
        self.assertEqual(options.pacing(), "conservative")
        self.assertEqual(
            (page.forward_options().batch_size, page.forward_options().interval),
            pacing_values("conservative"),
        )
        options.pacing_combo.setCurrentIndex(1)

        options.copy_radio.setChecked(True)
        self.assertTrue(options.remove_caption_check.isEnabled())
        options.remove_caption_check.setChecked(True)
        self.assertEqual(page.mode(), COPY_MODE)
        self.assertTrue(page.forward_options().remove_caption)

        reloaded = MessageForwardPage(preferences=UiPreferences(self.root / "prefs.json"))
        self.assertEqual(reloaded.mode(), COPY_MODE)
        self.assertTrue(reloaded.forward_options().remove_caption)
        self.assertEqual(reloaded.target(), target)

        items = [ForwardItem(message_id=1, content_type="messageText", text="hello",
                             date=1700000000)]
        reloaded.set_items(items, scanned=3)
        self.assertEqual(reloaded.selected_items(), items)
        self.assertTrue(reloaded.forward_button.isEnabled())
        self.assertEqual(reloaded.tree.topLevelItem(0).text(3), "hello")
        result = forward_messages(
            lambda _q: {"@type": "messages", "messages": [{"@type": "message", "id": 11}]},
            items, from_chat_id=-1001, to_chat_id=-100555,
        )
        reloaded.set_result(result)
        self.assertEqual(reloaded.tree.topLevelItem(0).text(4), "已转发")
        reloaded.set_busy(True, "forward")
        self.assertFalse(reloaded.stop_button.isHidden())
        self.assertFalse(reloaded.forward_button.isEnabled())
        self.assertTrue(reloaded.tree.isEnabled())
        reloaded.set_busy(False)
        self.assertTrue(reloaded.forward_button.isEnabled())

    def test_page_groups_albums_and_detail_selection(self):
        from unittest.mock import patch
        from tdlib_media_uploader.gui.dialogs.forward_detail_dialog import ForwardDetailDialog

        prefs = UiPreferences(self.root / "prefs.json")
        page = MessageForwardPage(preferences=prefs)
        items = [
            ForwardItem(message_id=1, content_type="messagePhoto", text="a", album_id=55),
            ForwardItem(message_id=2, content_type="messageVideo", text="b", album_id=55),
            ForwardItem(message_id=5, content_type="messageText", text="c"),
            ForwardItem(message_id=8, content_type="messagePhoto", text="d", album_id=66),
        ]
        page.set_items(items, scanned=4)
        self.assertEqual(page.tree.topLevelItemCount(), 3)
        group = page.tree.topLevelItem(0)
        self.assertEqual(group.childCount(), 2)
        self.assertIn("Album 1", group.text(2))
        self.assertIn("Album 2", page.tree.topLevelItem(2).text(2))
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        group.child(1).setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(group.checkState(0), Qt.CheckState.PartiallyChecked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 5, 8])
        group.setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        class TestDialog(ForwardDetailDialog):
            def exec(self):
                self._boxes[2].setChecked(False)
                return ForwardDetailDialog.DialogCode.Accepted

        with patch("tdlib_media_uploader.gui.pages.message_forward.ForwardDetailDialog", TestDialog):
            page._on_double_clicked(group, 0)
        self.assertTrue(group.isExpanded())
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 5, 8])

        result = ForwardResult(total=4, forwarded=[1, 2, 5, 8], failed=[])
        page.set_result(result)
        self.assertEqual(group.child(0).text(4), "已转发")
        self.assertEqual(page.tree.topLevelItem(1).text(4), "已转发")
        page._set_all_checked(False)
        self.assertEqual(page.selected_items(), [])
        self.assertFalse(page.forward_button.isEnabled())

    def test_selection_controls_top_right_and_forward_bottom_right(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        prefs = UiPreferences(self.root / "prefs_bottom.json")
        page = MessageForwardPage(preferences=prefs)
        page.resize(1080, 760)
        page.show()
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        buttons = page.info_bar.findChildren(QPushButton)
        self.assertIn(page.forward_button, buttons)
        self.assertNotIn(page.select_all_button, buttons)
        self.assertNotIn(page.select_none_button, buttons)
        list_host = page.info_splitter.widget(0)
        self.assertIn(page.select_all_button, list_host.findChildren(QPushButton))
        self.assertIn(page.select_none_button, list_host.findChildren(QPushButton))
        from tdlib_media_uploader.gui.components.primitives import Panel
        self.assertNotIsInstance(page.info_splitter.widget(0), Panel)
        self.assertEqual(page.info_splitter.objectName(), "contentSplitter")
        self.assertIsInstance(page.info_bar, Panel)
        self.assertIs(page.info_bar.parent(), page.info_splitter.widget(1))
        from PySide6.QtCore import QPoint
        sel_y = page.select_all_button.mapTo(page, QPoint(0, 0)).y()
        bar_y = page.info_bar.mapTo(page, QPoint(0, 0)).y()
        self.assertLess(sel_y, bar_y)
        self.assertGreater(page.forward_button.mapTo(page, QPoint(0, 0)).y(), sel_y)
        self.assertGreater(page.select_none_button.mapTo(page, QPoint(0, 0)).x(), page.width() // 2)
        self.assertLess(
            page.step1_status.mapTo(page, QPoint(0, 0)).y(),
            page.forward_button.mapTo(page, QPoint(0, 0)).y(),
        )
        self.assertIn(page.step1_status, page.info_splitter.widget(0).findChildren(QLabel))
        self.assertGreater(page.forward_button.mapTo(page, QPoint(0, 0)).x(), page.width() // 2)
        # Inline forward-target shortcut stays ahead of the primary button.
        self.assertIn(page.target_label, page.info_bar.findChildren(QLabel))
        self.assertIn(page.pick_target_button, buttons)
        for widget in (page.target_label, page.pick_target_button):
            self.assertLess(widget.mapTo(page, QPoint(0, 0)).x(), page.forward_button.mapTo(page, QPoint(0, 0)).x())
        page.set_target({"chat_id": -1001234567890}, "目标频道")
        self.assertEqual(page.target_label.text(), "目标频道")
        self.assertEqual(page.target_label.toolTip(), "目标频道")
        self.assertEqual(page.target(), {"chat_id": -1001234567890})
        page.set_status("已扫描 823 条消息，823 条可转发消息")
        self.assertNotIn("按组排列", page.step1_status.text())
        page.close()

    def test_message_manager_forward_tab(self):
        prefs = UiPreferences(self.root / "prefs.json")
        manager = MessageManagerPage(
            title_page=TitlePage(preferences=prefs), toc_page=TocPage(preferences=prefs),
            preferences=prefs,
        )
        manager.set_current_tab("forward")
        self.assertEqual(manager.extract_button.text(), "读取消息列表")
        self.assertFalse(manager.options_toggle.isHidden())
        self.assertGreater(
            manager.scan_row.indexOf(manager.options_toggle),
            manager.scan_row.indexOf(manager.extract_button),
        )
        emitted = []
        manager.forward_page.extract_requested.connect(lambda: emitted.append("extract"))
        manager.forward_page.forward_requested.connect(lambda: emitted.append("forward"))
        manager.extract_button.click()
        self.assertEqual(emitted, ["extract"])
        manager.forward_page.forward_requested.emit()
        self.assertEqual(emitted, ["extract", "forward"])


if __name__ == "__main__":
    unittest.main()
