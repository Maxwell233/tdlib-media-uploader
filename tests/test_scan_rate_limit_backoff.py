# -*- coding: utf-8 -*-
"""Risk-control auto backoff while scanning Telegram history."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from tdlib_media_uploader.telegram.rate_limit import (
    RateLimitWaitExceeded, RequestPacer, call_paced, is_rate_limit_error, rate_limit_seconds,
)
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


class ScanRateLimitBackoffTests(unittest.TestCase):
    def test_flood_wait_backs_off_pacer_and_relaxes_after_stable_requests(self):
        pacer = RequestPacer(0.0)
        pacer.wait = lambda *, cancelled=None: None  # keep the test instant
        notes: list[str] = []
        calls = 0

        def request(query):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TDLibError(429, "Too Many Requests: retry after 0")
            return {"@type": "ok"}

        for _ in range(22):
            self.assertEqual(call_paced(request, {}, pacer=pacer, progress=notes.append)["@type"], "ok")
        self.assertTrue(any("自动续扫" in text for text in notes))
        self.assertTrue(any("自动放缓请求节奏" in text for text in notes))
        self.assertGreaterEqual(pacer.interval, 0.4)
        self.assertLessEqual(pacer.interval, 5.0)

    def test_excessive_wait_raises_explicit_rate_limit_error(self):
        pacer = RequestPacer(0.0)

        def request(_query):
            raise TDLibError(429, "Too Many Requests: retry after 9999")

        with patch("tdlib_media_uploader.telegram.rate_limit._time.sleep"):
            with self.assertRaises(RateLimitWaitExceeded) as ctx:
                call_paced(request, {}, pacer=pacer, max_wait=30.0)
        self.assertIn("超过当前等待上限", str(ctx.exception))
        self.assertTrue(is_rate_limit_error(ctx.exception))

    def test_timeout_retries_readonly_query_only(self):
        calls = []

        def request(query):
            calls.append(query)
            if len(calls) < 3:
                raise TimeoutError(f"TDLib 请求超时：{query['@type']}")
            return {"@type": "messages", "messages": []}

        with patch("tdlib_media_uploader.telegram.rate_limit._time.sleep"):
            result = call_paced(request, {"@type": "getChatHistory"}, timeout_retries=2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result["@type"], "messages")

    def test_timeout_never_replays_write_or_submitted_request(self):
        class SubmittedTimeout(TimeoutError):
            submitted = True

        for exc, query_type in (
            (TimeoutError("TDLib 请求超时：forwardMessages"), "forwardMessages"),
            (SubmittedTimeout("已提交但结果未确认"), "getFile"),
        ):
            calls = []

            def request(_query, error=exc):
                calls.append(_query)
                raise error

            with patch("tdlib_media_uploader.telegram.rate_limit._time.sleep"):
                with self.assertRaises(TimeoutError):
                    call_paced(request, {"@type": query_type}, timeout_retries=2)
            self.assertEqual(len(calls), 1)

    def test_flood_wait_without_seconds_uses_fixed_backoff(self):
        self.assertEqual(rate_limit_seconds(TDLibError(429, "Too Many Requests")), 5.0)
        self.assertIsNone(rate_limit_seconds(RuntimeError("unrelated error")))


__all__ = ["ScanRateLimitBackoffTests"]
