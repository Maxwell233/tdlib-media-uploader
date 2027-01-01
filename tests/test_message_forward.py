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
    ForwardResult, fetch_raw_messages, forward_batches, forward_items, forward_messages,
    pacing_values,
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

    def test_forward_items_excludes_service_messages(self):
        raw = [
            _raw_msg(4112, content_type="messageForumTopicCreated"),
            _raw_msg(4113, content_type="messageChatChangeTitle"),
            _raw_msg(4114, content_type="messageInvoice"),
            _raw_msg(4115, content_type="messagePhoto", text="keep"),
        ]
        items = forward_items(raw)
        self.assertEqual([item.message_id for item in items], [4115])
        self.assertEqual(forward_items([_raw_msg(1, content_type="messageForumTopicCreated")]), [])

    def test_forward_batches_keeps_album_intact_and_never_splits_or_mixes(self):
        album = [ForwardItem(message_id=10 + i, album_id=77) for i in range(6)]
        singles = [ForwardItem(message_id=100 + i) for i in range(48)]
        batches = forward_batches(album + singles[:2] + singles[2:], 50)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0], album)
        self.assertEqual(batches[1], singles)
        self.assertTrue(all(len(batch) <= 50 for batch in batches))
        self.assertEqual(sum(len(batch) for batch in batches), 54)
        # Even conservative pacing (2 条/批) must never split an Album.
        self.assertEqual(forward_batches(album, 2), [album])
        before = ForwardItem(message_id=1)
        after = ForwardItem(message_id=20)
        self.assertEqual(forward_batches([before, *album, after], 2), [[before], album, [after]])
        self.assertEqual(forward_batches(singles, 2), [singles[i:i + 2] for i in range(0, 48, 2)])

    def test_forward_items_drops_album_with_non_copyable_member(self):
        raw = [
            _raw_msg(1, content_type="messagePhoto", album=77),
            _raw_msg(2, content_type="messagePhoto", album=77),
            {"@type": "message", "id": 3, "media_album_id": 77,
             "content": {"@type": "messageService"}},
            _raw_msg(4, content_type="messagePhoto", album=78),
            _raw_msg(5, content_type="messagePhoto", album=78),
        ]
        items = forward_items(raw)
        self.assertEqual([item.message_id for item in items], [4, 5])

    def test_fetch_raw_messages_does_not_cut_album_by_count(self):
        def request(_query):
            return {"messages": [
                _raw_msg(6, album=77), _raw_msg(5, album=77),
                _raw_msg(4, album=77), _raw_msg(3),
            ]}

        raw, _scanned = fetch_raw_messages(
            request, -100123,
            scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=2),
        )
        self.assertEqual([m["id"] for m in raw], [4, 5, 6])

    def test_forward_messages_album_batch_never_retries_itemwise(self):
        queries = []

        def request(query):
            queries.append(query["message_ids"])
            raise RuntimeError("ALBUM_REJECTED")

        items = [ForwardItem(message_id=10 + i, album_id=77) for i in range(5)]
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=2),
        )
        self.assertEqual(queries, [[10, 11, 12, 13, 14]])
        self.assertEqual(result.forwarded, [])
        self.assertEqual([f["message_id"] for f in result.failed], [10, 11, 12, 13, 14])

    def test_forward_messages_album_protected_member_skips_whole_group(self):
        queries = []
        items = [
            ForwardItem(message_id=10, album_id=77),
            ForwardItem(message_id=11, album_id=77, protected=True),
            ForwardItem(message_id=12, album_id=77),
            ForwardItem(message_id=20),
        ]

        def request(query):
            queries.append(query["message_ids"])
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900 + idx} for idx in range(len(query["message_ids"]))
            ]}

        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=2),
        )
        self.assertEqual(queries, [[20]])
        self.assertEqual(result.forwarded, [20])
        self.assertEqual([f["message_id"] for f in result.failed], [10, 11, 12])
        self.assertIn("整组", result.failed[0]["error"])

    def test_forward_messages_album_partial_response_fails_whole_group(self):
        saved = []

        def request(query):
            ids = query["message_ids"]
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900 + idx} if mid != ids[1] else None
                for idx, mid in enumerate(ids)
            ]}

        items = [ForwardItem(message_id=10 + i, album_id=77) for i in range(4)]
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=2),
            on_batch_done=saved.append,
        )
        self.assertEqual(result.forwarded, [])
        self.assertEqual([f["message_id"] for f in result.failed], [10, 11, 12, 13])
        self.assertIn("整组未完整转发", result.failed[0]["error"])
        # Delivered members are persisted so resume never duplicates them, and
        # missing members are never piecemeal-sent either.
        self.assertEqual(saved, [[10, 12, 13]])
        self.assertEqual(len(result.partial_albums), 1)

    def test_forward_messages_album_partial_never_duplicates_or_pieces_on_resume(self):
        sent_queries = []
        saved = []

        def request(query):
            sent_queries.append(list(query["message_ids"]))
            ids = query["message_ids"]
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900 + idx} if mid != ids[1] else None
                for idx, mid in enumerate(ids)
            ]}

        items = [ForwardItem(message_id=10 + i, album_id=77) for i in range(4)]
        first = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=10), on_batch_done=saved.append,
        )
        self.assertEqual(sent_queries, [[10, 11, 12, 13]])
        self.assertEqual(first.forwarded, [])
        self.assertEqual(len(first.partial_albums), 1)
        self.assertEqual(first.partial_albums[0]["delivered_source_ids"], [10, 12, 13])
        self.assertEqual(first.partial_albums[0]["missing_source_ids"], [11])
        delivered = [mid for batch in saved for mid in batch]

        sent_queries.clear()
        second = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(batch_size=10), already_forwarded=delivered,
        )
        self.assertEqual(sent_queries, [])
        self.assertEqual(second.forwarded, [])
        self.assertEqual(second.failed, [])

    def test_forward_messages_album_copy_keeps_caption(self):
        queries = []

        def request(query):
            queries.append(query)
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 900 + idx} for idx, _ in enumerate(query["message_ids"])
            ]}

        items = [ForwardItem(message_id=10 + i, album_id=77) for i in range(4)]
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            options=ForwardOptions(mode=COPY_MODE, remove_caption=True, batch_size=2),
        )
        self.assertEqual(len(queries), 1)
        self.assertEqual(queries[0]["message_ids"], [10, 11, 12, 13])
        self.assertTrue(queries[0]["send_copy"])
        self.assertFalse(queries[0]["remove_caption"])
        self.assertEqual(result.forwarded, [10, 11, 12, 13])

    def test_options_normalized(self):
        opts = ForwardOptions(mode="unknown", remove_caption=True, batch_size=999, interval=-1).normalized()
        self.assertEqual(opts.mode, FORWARD_MODE)
        self.assertFalse(opts.remove_caption)
        self.assertEqual(opts.batch_size, 50)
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

    def test_forward_messages_timeout_batch_never_retries_itemwise(self):
        calls = []

        def request(query):
            calls.append(query)
            if len(query["message_ids"]) > 1:
                raise TimeoutError("TDLib 请求超时：forwardMessages")
            raise AssertionError("超时后绝不逐条重发，避免重复消息")

        saved = []
        result = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002, options=ForwardOptions(batch_size=3),
            on_batch_done=saved.append,
        )
        self.assertEqual(result.forwarded, [])
        self.assertEqual([f["message_id"] for f in result.failed], [1, 2, 3])
        self.assertEqual(len(result.uncertain), 3)
        self.assertEqual(len(calls), 1)
        self.assertEqual(saved, [[1, 2, 3]])

        # Resume must skip uncertain items instead of sending them again.
        calls.clear()
        resumed = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002, options=ForwardOptions(batch_size=3),
            already_forwarded=[1, 2, 3],
        )
        self.assertEqual(calls, [])
        self.assertEqual(resumed.forwarded, [])

    def test_forward_messages_album_timeout_protected_on_resume(self):
        calls = []

        def request(query):
            calls.append(list(query["message_ids"]))
            raise TimeoutError("TDLib 请求超时：forwardMessages")

        saved = []
        items = [ForwardItem(message_id=10 + i, album_id=77) for i in range(3)]
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            on_batch_done=saved.append,
        )
        self.assertEqual(calls, [[10, 11, 12]])
        self.assertEqual(len(result.uncertain), 3)
        self.assertEqual(saved, [[10, 11, 12]])

        calls.clear()
        forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002,
            already_forwarded=[mid for row in saved for mid in row],
        )
        self.assertEqual(calls, [])

    def test_forward_messages_does_not_retry_definitive_batch_error(self):
        calls = []

        def request(query):
            calls.append(query)
            raise RuntimeError("CHAT_FORWARDS_RESTRICTED")

        result = forward_messages(
            request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
            from_chat_id=-1001, to_chat_id=-1002, options=ForwardOptions(batch_size=3),
        )
        self.assertEqual(result.forwarded, [])
        self.assertEqual([f["message_id"] for f in result.failed], [1, 2, 3])
        self.assertEqual(len(calls), 1)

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

    def test_forward_messages_custom_pacing_and_50_cap(self):
        queries = []

        def request(query):
            queries.append(query)
            return {"@type": "messages", "messages": [
                {"@type": "message", "id": 6000 + idx}
                for idx in range(len(query["message_ids"]))
            ]}

        opts = ForwardOptions(
            mode=COPY_MODE, pacing="custom", custom_batch_size=80, custom_interval=0.0,
            batch_size=500,
        ).normalized()
        self.assertEqual(opts.batch_size, 50)
        self.assertEqual(opts.pacing, "custom")
        items = [ForwardItem(message_id=i, album_id=7 if i <= 6 else 0) for i in range(1, 56)]
        result = forward_messages(
            request, items, from_chat_id=-1001, to_chat_id=-1002, options=opts,
        )
        self.assertEqual(len(result.forwarded), 55)
        self.assertEqual(len(queries), 2)
        self.assertEqual(queries[0]["message_ids"][:6], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(len(query["message_ids"]) <= 50 for query in queries))
        self.assertTrue(all(query["send_copy"] for query in queries))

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

    def test_forward_items_detects_chat_and_message_protection(self):
        raw = [
            _raw_msg(1, text="source protected"),
            {**_raw_msg(2, text="message protected"), "has_protected_content": True},
        ]
        items = forward_items(raw, protected=True)
        self.assertTrue(all(item.protected for item in items))
        plain = forward_items(raw)
        self.assertFalse(plain[0].protected)
        self.assertTrue(plain[1].protected)

    def test_protected_rejection_error_is_explicit(self):
        def request(_query):
            return {"@type": "messages", "messages": [None]}

        result = forward_messages(
            request, [ForwardItem(message_id=7, protected=True)],
            from_chat_id=-1001, to_chat_id=-1002,
        )
        self.assertEqual(result.forwarded, [])
        self.assertEqual(len(result.failed), 1)
        self.assertIn("受保护内容", result.failed[0]["error"])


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
        self.assertEqual(options.pacing_combo.count(), 4)
        self.assertFalse(options.custom_batch_spin.isEnabled())
        self.assertFalse(options.custom_interval_spin.isEnabled())
        self.assertTrue(options.custom_batch_spin.isHidden())
        self.assertFalse(options.custom_effective_label.isHidden())
        self.assertIn("5 条/批", options.custom_effective_label.text())
        options.pacing_combo.setCurrentIndex(3)
        self.assertEqual(options.pacing(), "custom")
        self.assertTrue(options.custom_batch_spin.isEnabled())
        self.assertTrue(options.custom_interval_spin.isEnabled())
        self.assertFalse(options.custom_batch_spin.isHidden())
        options.custom_batch_spin.setValue(25)
        options.custom_interval_spin.setValue(2.5)
        self.assertEqual(
            (page.forward_options().batch_size, page.forward_options().interval),
            (25, 2.5),
        )
        reloaded_custom = MessageForwardPage(preferences=UiPreferences(self.root / "prefs.json"))
        self.assertEqual(reloaded_custom.forward_options().pacing, "custom")
        self.assertEqual(
            (reloaded_custom.forward_options().batch_size, reloaded_custom.forward_options().interval),
            (25, 2.5),
        )
        options.pacing_combo.setCurrentIndex(1)

        page.set_send_mode("copy")
        options.load()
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
        self.assertEqual(reloaded.selected_items(), [])
        self.assertFalse(reloaded.forward_button.isEnabled())
        reloaded._set_all_checked(True)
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
        self.assertFalse(group.isExpanded())
        self.assertTrue(group.text(2).startswith("▸ "))
        self.assertEqual(page.selected_items(), [])
        self.assertEqual(page.chip_selected.value.text(), "0")
        page._expand_all_groups()
        self.assertTrue(group.isExpanded())
        self.assertTrue(group.text(2).startswith("▾ "))
        page._collapse_all_groups()
        self.assertFalse(group.isExpanded())
        self.assertTrue(group.text(2).startswith("▸ "))
        page._set_all_checked(True)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        # Album children are not individually checkable: the group is atomic.
        self.assertFalse(bool(group.child(0).flags() & Qt.ItemFlag.ItemIsUserCheckable))
        self.assertTrue(bool(page.tree.topLevelItem(1).flags() & Qt.ItemFlag.ItemIsUserCheckable))
        group.child(1).setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(group.checkState(0), Qt.CheckState.Checked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])
        group.setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual([item.message_id for item in page.selected_items()], [5, 8])
        group.setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        class TestDialog(ForwardDetailDialog):
            def exec(self):
                assert self._boxes[1].isEnabled() is False
                return ForwardDetailDialog.DialogCode.Accepted

        with patch("tdlib_media_uploader.gui.pages.message_forward.ForwardDetailDialog", TestDialog):
            page._on_double_clicked(group, 0)
        self.assertTrue(group.isExpanded())
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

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
        # The preview area is a single surfaceCard matching title management.
        self.assertIsInstance(page.info_splitter.widget(0), Panel)
        self.assertEqual(page.info_splitter.objectName(), "contentSplitter")
        self.assertIsInstance(page.info_bar, Panel)
        self.assertIs(page.info_bar.parent(), page.info_splitter.widget(1))
        from PySide6.QtCore import QPoint
        sel_y = page.select_all_button.mapTo(page, QPoint(0, 0)).y()
        bar_y = page.info_bar.mapTo(page, QPoint(0, 0)).y()
        self.assertLess(sel_y, bar_y)
        self.assertGreater(page.forward_button.mapTo(page, QPoint(0, 0)).y(), sel_y)
        self.assertGreater(page.select_none_button.mapTo(page, QPoint(0, 0)).x(), page.width() // 2)
        self.assertIn(page.step1_status, page.info_bar.findChildren(QLabel))
        self.assertGreater(
            page.step1_status.mapTo(page, QPoint(0, 0)).y(),
            page.forward_button.mapTo(page, QPoint(0, 0)).y(),
        )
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

    def test_target_row_segments_quick_menu_and_send_mode(self):
        import json
        from PySide6.QtWidgets import QApplication, QPushButton

        prefs = UiPreferences(self.root / "prefs_segments.json")
        target = {"chat_id": -1001234567003, "target_mode": "forum_topic", "forum_topic_id": 0}
        prefs.save_forward_options({
            "target": json.dumps(target),
            "target_label": "示例群组 · 群组 · 最近目标",
        })
        page = MessageForwardPage(preferences=prefs)
        page.resize(1080, 760)
        page.show()
        QApplication.processEvents()
        self.assertEqual(page.target_label.text(), "示例群组 · 群组")
        self.assertNotIn("最近目标", page.target_label.text())
        self.assertIn("请核对", page.target_label.toolTip())
        self.assertTrue(page.target_id_label.isVisible())
        self.assertIn("-1001234567003", page.target_id_label.text())
        buttons = page.info_bar.findChildren(QPushButton)
        self.assertIn(page.pick_target_button, buttons)
        self.assertIn(page.send_mode_button, buttons)
        self.assertNotIn("快捷", [b.text() for b in buttons])
        self.assertEqual(page.send_mode_button.text(), "普通转发（含来源） ▾")
        self.assertNotIn("发送方式", page.send_mode_button.text())
        self.assertEqual(page.forward_button.text(), "开始转发（含来源）")
        self.assertTrue(page.album_size_combo.isHidden())
        from PySide6.QtCore import QPoint
        xs = [
            page.target_label.mapTo(page, QPoint(0, 0)).x(),
            page.target_id_label.mapTo(page, QPoint(0, 0)).x(),
            page.pick_target_button.mapTo(page, QPoint(0, 0)).x(),
            page.send_mode_button.mapTo(page, QPoint(0, 0)).x(),
            page.forward_button.mapTo(page, QPoint(0, 0)).x(),
        ]
        self.assertEqual(xs, sorted(xs))

        raw = [
            _raw_msg(1, content_type="messagePhoto"),
            _raw_msg(2, content_type="messagePhoto"),
        ]
        for msg in raw:
            msg["content"]["photo"] = {"sizes": [{"@type": "photoSize", "photo": {"id": 10 + msg["id"]}}]}
        page.set_raw_messages(raw)
        page.set_items([ForwardItem(message_id=1, content_type="messagePhoto"),
                        ForwardItem(message_id=2, content_type="messagePhoto")], scanned=2)
        page._set_all_checked(True)
        page.set_send_mode("copy")
        self.assertEqual(page.send_mode(), "copy")
        self.assertEqual(page.mode(), COPY_MODE)
        self.assertIn("普通转发（去引用）", page.send_mode_button.text())
        self.assertEqual(page.forward_button.text(), "开始转发（去引用）")
        self.assertTrue(page.album_size_combo.isHidden())
        self.assertEqual(prefs.get_forward_options()["mode"], "copy")

        page.set_send_mode("merge")
        self.assertEqual(page.send_mode(), "merge")
        self.assertFalse(page.album_size_combo.isHidden())
        self.assertIn("合并转发", page.send_mode_button.text())
        self.assertEqual(page.forward_button.text(), "合并转发（每条 10 条）")
        sizes = []
        page.merge_size_changed.connect(sizes.append)
        page.album_size_combo.setCurrentIndex(0)  # 2 条
        self.assertEqual(sizes, [2])
        self.assertEqual(page.forward_button.text(), "合并转发（每条 2 条）")
        self.assertEqual(page.merge_options().album_size, 2)
        merges, forwards = [], []
        page.merge_requested.connect(lambda: merges.append(1))
        page.forward_requested.connect(lambda: forwards.append(1))
        page.forward_button.click()
        self.assertEqual(len(merges), 1)
        self.assertEqual(forwards, [])
        page.set_send_mode("forward")
        self.assertEqual(page.forward_button.text(), "开始转发（含来源）")
        self.assertTrue(page.album_size_combo.isHidden())
        page.forward_button.click()
        self.assertEqual(len(forwards), 1)
        page.set_target(None, "")
        self.assertIsNone(page.target())
        self.assertTrue(page.target_id_label.isHidden())
        self.assertFalse(page.forward_button.isEnabled())
        page.close()

    def test_protected_source_pill_and_row_flags(self):
        prefs = UiPreferences(self.root / "prefs_protected.json")
        page = MessageForwardPage(preferences=prefs)
        self.assertTrue(page.protected_hint.isHidden())
        page.set_source_info(protected=True, source_label="受保护频道")
        self.assertFalse(page.protected_hint.isHidden())
        self.assertEqual(page.protected_hint.property("status"), "warning")
        self.assertIn("受保护内容", page.protected_hint.text())
        page.set_items([ForwardItem(message_id=1, protected=True, text="secret")], scanned=1)
        self.assertEqual(page.tree.topLevelItem(0).text(4), "受保护")
        self.assertIn("受保护", page.tree.topLevelItem(0).toolTip(4))
        page.set_source_info(protected=False, source_label="普通频道")
        self.assertEqual(page.protected_hint.property("status"), "success")
        self.assertIn("普通内容", page.protected_hint.text())
        page.set_items([ForwardItem(message_id=2, protected=False, text="hello")], scanned=1)
        self.assertEqual(page.tree.topLevelItem(0).text(4), "待转发")
        page.reset_source_info()
        self.assertTrue(page.protected_hint.isHidden())
        self.assertFalse(page._protected)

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
