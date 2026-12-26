"""Flood-wait aware, paced title write-back and compact result dialog."""

import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from tdlib_media_uploader.gui.dialogs.title_apply_result import TitleApplyResultDialog
from tdlib_media_uploader.telegram.rate_limit import (
    RequestPacer, call_paced, is_rate_limit_error, rate_limit_seconds,
    wait_for_rate_limit,
)
from tdlib_media_uploader.telegram.tdlib_common import TDLibError
from tdlib_media_uploader.telegram.titles import (
    TitleGroup, apply_title_edits, classify_edit_error, summarize_edit_result,
)


def group(number: int, caption: str = "新标题") -> TitleGroup:
    return TitleGroup(
        key=f"album:{number}", number=number, album_id=number,
        leader_id=1000 + number, kind="messagePhoto", items=(),
        original_caption="旧标题", caption=caption,
    )


class RateLimitHelpersTests(unittest.TestCase):
    def test_recognizes_telegram_flood_wait_text(self):
        exc = TDLibError(429, "Too Many Requests: retry after 198")
        self.assertEqual(rate_limit_seconds(exc), 198.0)
        self.assertTrue(is_rate_limit_error(exc))
        self.assertEqual(classify_edit_error(exc), "rate_limited")

    def test_other_errors_are_not_rate_limits(self):
        exc = TDLibError(403, "CHAT_WRITE_FORBIDDEN")
        self.assertIsNone(rate_limit_seconds(exc))
        self.assertFalse(is_rate_limit_error(exc))
        self.assertEqual(classify_edit_error(exc), "forbidden")

    def test_wait_respects_cancel_and_max_wait(self):
        self.assertFalse(wait_for_rate_limit(30, cancelled=lambda: True))
        self.assertFalse(wait_for_rate_limit(700, max_wait=600))
        self.assertTrue(wait_for_rate_limit(0, max_wait=600))

    def test_call_paced_retries_same_query_after_long_flood_wait(self):
        request = Mock(side_effect=[
            TDLibError(429, "Too Many Requests: retry after 198"),
            {"@type": "ok"},
        ])
        progress = []
        with patch("tdlib_media_uploader.telegram.rate_limit.wait_for_rate_limit",
                   return_value=True) as wait:
            result = call_paced(
                request, {"@type": "editMessageCaption"},
                progress=progress.append, max_wait=600,
                cancel_exc=lambda _msg: RuntimeError("cancelled"),
            )
        self.assertEqual(result, {"@type": "ok"})
        self.assertEqual(request.call_count, 2)
        wait.assert_called_once()
        self.assertEqual(wait.call_args.args, (198.0,))
        self.assertTrue(any("198" in text for text in progress))

    def test_pacer_enforces_minimum_interval(self):
        pacer = RequestPacer(0.02)
        pacer.wait()
        with patch("tdlib_media_uploader.telegram.rate_limit._time.sleep") as sleep:
            pacer.wait()
        sleep.assert_called()
        self.assertGreaterEqual(sleep.call_args.args[0], 0.0)


class TitleWriteBackRateLimitTests(unittest.TestCase):
    def test_flood_wait_pauses_and_continues_same_group(self):
        groups = [group(1), group(2), group(3)]
        queries = []
        edits = []

        def request(query):
            queries.append(query["@type"])
            if query["@type"] == "editMessageCaption":
                if not edits:
                    edits.append(query["message_id"])
                    raise TDLibError(429, "Too Many Requests: retry after 198")
                edits.append(query["message_id"])
            return {"@type": "ok"}

        with patch("tdlib_media_uploader.telegram.rate_limit.wait_for_rate_limit",
                   return_value=True) as wait:
            result = apply_title_edits(request, -1001, groups, max_rate_wait=600)
        self.assertEqual(wait.call_count, 1)
        self.assertEqual(wait.call_args.args, (198.0,))
        self.assertEqual(len(result["edited"]), 3)
        self.assertEqual(result["failed"], [])
        # First group's edit was attempted twice before moving to group 2.
        self.assertEqual(edits[:2], [1001, 1001])
        self.assertEqual(edits[2:], [1002, 1003])

    def test_pacing_interval_is_applied_per_request(self):
        groups = [group(1), group(2)]
        request = Mock(return_value={"@type": "ok"})
        with patch("tdlib_media_uploader.telegram.titles.RequestPacer") as pacer_cls:
            apply_title_edits(request, -1001, groups, edit_interval=0.6)
        pacer_cls.assert_called_once_with(0.6)
        self.assertGreaterEqual(pacer_cls.return_value.wait.call_count, 4)

    def test_long_rate_limit_over_wait_cap_is_reported_as_rate_limited(self):
        groups = [group(1), group(2)]
        request = Mock(side_effect=TDLibError(429, "Too Many Requests: retry after 900"))
        result = apply_title_edits(request, -1001, groups, max_rate_wait=600)
        self.assertEqual(len(result["failed"]), 2)
        self.assertTrue(all(row["reason"] == "rate_limited" for row in result["failed"]))
        self.assertIn("限流 2 组", summarize_edit_result(result))


class RateLimitOptionsTests(unittest.TestCase):
    def test_accepts_config_loader_module(self):
        from tdlib_media_uploader.config import loader as cfg
        from tdlib_media_uploader.gui.main_window import _rate_limit_options

        opts = _rate_limit_options(cfg)
        self.assertEqual(opts["edit_interval"], cfg.TITLE_EDIT_INTERVAL_SECONDS)
        self.assertEqual(opts["scan_interval"], cfg.HISTORY_SCAN_INTERVAL_SECONDS)
        self.assertEqual(opts["max_rate_wait"], cfg.RATE_LIMIT_MAX_WAIT_SECONDS)

    def test_accepts_mapping_config_and_clamps_values(self):
        from tdlib_media_uploader.gui.main_window import _rate_limit_options

        opts = _rate_limit_options({"tdlib": {
            "title_edit_interval_seconds": "1.5",
            "history_scan_interval_seconds": -2,
            "rate_limit_max_wait_seconds": 99999,
        }})
        self.assertEqual(opts["edit_interval"], 1.5)
        self.assertEqual(opts["scan_interval"], 0.0)
        self.assertEqual(opts["max_rate_wait"], 3600.0)


class TitleApplyResultDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_is_scrollable_bounded_and_retry_triggered(self):
        details = "\n".join(f"· Album {i}：Too Many Requests: retry after 198" for i in range(1, 100))
        dialog = TitleApplyResultDialog(
            title="标题写回结果", summary="已更新 0 组标题；失败 99 组。",
            details=details, can_retry=True, hint="可仅重试失败组",
        )
        self.assertLessEqual(dialog.details_edit.maximumHeight(), 480)
        self.assertFalse(dialog.retry_button.isHidden())
        self.assertEqual(dialog.details_edit.toPlainText().count("Album"), 99)
        dialog.retry_button.click()
        self.assertTrue(dialog.retry)


if __name__ == "__main__":
    unittest.main()
