"""Offline regressions: no Telegram login or network requests."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))


class ImprovementsTest(unittest.TestCase):
    def test_account_limits_are_cleared_when_a_later_refresh_cannot_read_them(self):
        from tdlib_media_uploader.telegram import tdlib_common

        client = tdlib_common.TDJsonClient.__new__(tdlib_common.TDJsonClient)
        options = {
            "is_premium": {"@type": "optionValueBoolean", "value": True},
            "message_caption_length_max": {"@type": "optionValueInteger", "value": "2048"},
        }

        def request(query, *, timeout):
            return options.get(query["name"], {"@type": "optionValueEmpty"})

        client.request = request
        self.assertEqual(client.refresh_account_limits(), (True, 2048))
        options.clear()
        self.assertEqual(client.refresh_account_limits(), (None, None))

        options.update({
            "is_premium": {"@type": "optionValueBoolean", "value": False},
            "message_caption_length_maximum": {"@type": "optionValueInteger", "value": "1024"},
        })
        self.assertEqual(client.refresh_account_limits(), (False, 1024))

    def test_immediate_tdlib_send_failure_is_recorded_as_failed(self):
        from tdlib_media_uploader.telegram import tdlib_common
        from tdlib_media_uploader.core.upload_journal import FAILED, InflightJournal

        class UI:
            def warning(self, _text):
                pass

        with tempfile.TemporaryDirectory() as directory:
            journal = InflightJournal(Path(directory))
            client = tdlib_common.TDJsonClient.__new__(tdlib_common.TDJsonClient)
            client.ui = UI()
            client.send_condition = threading.Condition()
            client.send_events = {}
            client.inflight_journal = journal
            client.cancel_event = threading.Event()
            client.request = lambda _query: {
                "id": 17,
                "sending_state": {"@type": "messageSendingStateFailed"},
            }
            with patch.object(client, "_safe_diagnose_upload_failure"):
                with self.assertRaises(RuntimeError):
                    client.send_contents(
                        [{
                            "@type": "inputMessagePhoto",
                            "photo": {"@type": "inputPhoto", "photo": {"@type": "inputFileId", "id": 1}},
                        }],
                        album_key="album-key",
                        kind="image",
                        target={"target_mode": "channel", "chat_id": -1001},
                    )
            record = journal.get("image", "album-key", {"target_mode": "channel", "chat_id": -1001})
            self.assertIsNotNone(record)
            self.assertEqual(record["status"], FAILED)


    def test_tdlib_send_failure_preserves_update_error(self):
        from tdlib_media_uploader.telegram import tdlib_common

        client = tdlib_common.TDJsonClient.__new__(tdlib_common.TDJsonClient)
        client.cancel_event = threading.Event()
        client._config = SimpleNamespace(TDLIB_MESSAGE_SEND_TIMEOUT=1)
        client.send_events = {
            (-1001, -17): {
                "@type": "updateMessageSendFailed",
                "old_message_id": -17,
                "error": {"code": 400, "message": "VIDEO_CONTENT_TYPE_INVALID"},
            }
        }
        client.send_condition = threading.Condition()

        result = client.wait_for_send_results(
            [{
                "chat_id": -1001, "id": -17,
                "sending_state": {"@type": "messageSendingStatePending"},
            }]
        )
        self.assertEqual(result["failed"], [-17])
        self.assertEqual(
            result["failed_errors"],
            [{"message_id": -17, "error": "TDLib error 400: VIDEO_CONTENT_TYPE_INVALID"}],
        )


    def test_forum_target_identity_ignores_irrelevant_channel_id(self):
        from tdlib_media_uploader.core.upload_journal import normalize_target

        first = normalize_target(
            {
                "target_mode": "forum_topic",
                "chat_id": 100,
                "forum_topic_id": 10,
                "channel_chat_id": 999,
            }
        )
        second = normalize_target(
            {
                "target_mode": "forum_topic",
                "chat_id": 100,
                "forum_topic_id": 10,
                "channel_chat_id": 888,
            }
        )
        self.assertEqual(first, second)
        self.assertEqual(
            first,
            {
                "target_mode": "forum_topic",
                "chat_id": 100,
                "forum_topic_id": 10,
                "channel_chat_id": 0,
            },
        )


    def test_channel_target_identity_ignores_irrelevant_forum_topic_id(self):
        from tdlib_media_uploader.core.upload_journal import normalize_target

        first = normalize_target(
            {
                "target_mode": "channel",
                "channel_chat_id": 200,
                "forum_topic_id": 10,
            }
        )
        second = normalize_target(
            {
                "target_mode": "channel",
                "channel_chat_id": 200,
                "forum_topic_id": 999,
            }
        )
        self.assertEqual(first, second)
        self.assertEqual(
            first,
            {
                "target_mode": "channel",
                "chat_id": 200,
                "forum_topic_id": 0,
                "channel_chat_id": 200,
            },
        )


    def test_target_normalization_parses_only_mode_relevant_fields(self):
        from tdlib_media_uploader.core.upload_journal import normalize_target

        self.assertEqual(
            normalize_target(
                {
                    "target_mode": "channel",
                    "channel_chat_id": 200,
                    "chat_id": "invalid",
                }
            ),
            {
                "target_mode": "channel",
                "chat_id": 200,
                "forum_topic_id": 0,
                "channel_chat_id": 200,
            },
        )
        self.assertEqual(
            normalize_target(
                {
                    "target_mode": "channel",
                    "channel_chat_id": 0,
                    "chat_id": 200,
                }
            )["chat_id"],
            200,
        )
        self.assertEqual(
            normalize_target(
                {
                    "target_mode": "forum_topic",
                    "chat_id": 100,
                    "forum_topic_id": 10,
                    "channel_chat_id": "invalid",
                }
            )["forum_topic_id"],
            10,
        )
        self.assertEqual(
            normalize_target(
                {
                    "target_mode": "channel",
                    "channel_chat_id": 200,
                    "forum_topic_id": "invalid",
                }
            )["channel_chat_id"],
            200,
        )


    def test_target_identity_changes_for_topic_channel_or_mode(self):
        from tdlib_media_uploader.core.upload_journal import normalize_target

        forum_topic_10 = normalize_target(
            {"target_mode": "forum_topic", "chat_id": 100, "forum_topic_id": 10}
        )
        forum_topic_11 = normalize_target(
            {"target_mode": "forum_topic", "chat_id": 100, "forum_topic_id": 11}
        )
        channel_200 = normalize_target(
            {"target_mode": "channel", "channel_chat_id": 200}
        )
        channel_201 = normalize_target(
            {"target_mode": "channel", "channel_chat_id": 201}
        )
        self.assertNotEqual(forum_topic_10, forum_topic_11)
        self.assertNotEqual(channel_200, channel_201)
        self.assertNotEqual(forum_topic_10, channel_200)


    def test_tdlib_upload_failure_logs_source_diagnosis(self):
        from tdlib_media_uploader.telegram import tdlib_common

        class UI:
            def __init__(self):
                self.messages = []

            def warning(self, text):
                self.messages.append(str(text))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            path.write_bytes(b"video")
            client = tdlib_common.TDJsonClient.__new__(tdlib_common.TDJsonClient)
            client.ui = UI()
            client.send_condition = threading.Condition()
            client.send_events = {}
            client.request = lambda _query: (_ for _ in ()).throw(
                tdlib_common.TDLibError(400, "FILE_READ")
            )
            with patch.object(tdlib_common, "write_app_log") as write:
                with self.assertRaises(tdlib_common.TDLibError):
                    client.send_contents(
                        [{
                            "@type": "inputMessageVideo",
                            "video": {
                                "@type": "inputVideo", "video": {"@type": "inputFileId", "id": 1},
                                "thumbnail": None, "cover": None,
                            },
                        }],
                        target={"target_mode": "channel", "chat_id": -1001},
                        items=[{"path": path, "scan_size": 5, "scan_mtime_ns": path.stat().st_mtime_ns}],
                    )
            self.assertTrue(write.called)
            self.assertIn("源文件可读取", write.call_args.args[1])
            self.assertTrue(client.ui.messages)

    def test_tdjson_client_cancel_unblocks_pending_request_promptly(self):
        from tdlib_media_uploader.telegram import tdlib_common

        client = tdlib_common.TDJsonClient.__new__(tdlib_common.TDJsonClient)
        client._config = SimpleNamespace(TDLIB_REQUEST_TIMEOUT=10)
        client.cancel_event = threading.Event()
        client.close_lock = threading.Lock()
        client.close_sent = False
        client.send_raw = lambda _q: None
        client.pending = {}
        client.pending_lock = threading.Lock()
        client.send_condition = threading.Condition()

        start = time.monotonic()
        timer = threading.Timer(0.02, client.cancel)
        timer.start()
        try:
            with self.assertRaises(tdlib_common.TDLibCancelled):
                client.request({"@type": "getMe"})
            elapsed = time.monotonic() - start
            self.assertLess(elapsed, 0.5)
        finally:
            timer.cancel()
