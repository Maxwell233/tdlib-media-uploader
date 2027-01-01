# -*- coding: utf-8 -*-
"""Regression tests for unified forwarding pacing and rate-limit handling."""

from __future__ import annotations

import pytest

from tdlib_media_uploader.telegram import rate_limit
from tdlib_media_uploader.telegram.message_forward import (
    DEFAULT_PACING,
    ForwardItem,
    ForwardOptions,
    forward_messages,
)
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


def _ok_response(ids: list[int]) -> dict:
    return {"@type": "messages", "messages": [
        {"@type": "message", "id": 90000 + idx} for idx, _ in enumerate(ids)
    ]}


def test_album_batch_adds_proportional_one_off_wait(monkeypatch):
    observed: list[tuple[float, float]] = []

    def fake_wait(self, *, cancelled=None, extra=0.0):
        observed.append((float(self.interval), float(extra)))

    monkeypatch.setattr(rate_limit.RequestPacer, "wait", fake_wait)
    items = [ForwardItem(message_id=i, album_id=7) for i in range(1, 11)]
    items.append(ForwardItem(message_id=11))
    opts = ForwardOptions(batch_size=2, interval=1.2, pacing=DEFAULT_PACING)

    result = forward_messages(
        lambda query: _ok_response(query["message_ids"]), items,
        from_chat_id=-1001, to_chat_id=-1002, options=opts,
    )

    assert result.forwarded == list(range(1, 12))
    assert len(observed) == 2
    # 10-message Album with 2-message preset: one-off 4x interval, persistent pace unchanged.
    assert observed[0] == (1.2, pytest.approx(4.8))
    assert observed[1] == (1.2, 0.0)


def test_rate_limit_wait_exceeded_stops_remaining_batches():
    calls: list[dict] = []

    def request(query):
        calls.append(query)
        if len(calls) == 1:
            raise TDLibError(429, "Too Many Requests: retry after 9999")
        return _ok_response(query["message_ids"])

    result = forward_messages(
        request, [ForwardItem(message_id=i) for i in (1, 2, 3)],
        from_chat_id=-1001, to_chat_id=-1002,
        options=ForwardOptions(batch_size=1, interval=0.0, max_rate_wait=10.0),
    )

    assert len(calls) == 1
    assert result.forwarded == []
    assert [row["message_id"] for row in result.failed] == [1]
    assert "超过当前等待上限" in result.failed[0]["error"]


def test_backoff_single_owner_and_forward_progress_wording(monkeypatch):
    intervals: list[float] = []
    notes: list[str] = []
    calls: list[dict] = []

    def fake_wait(self, *, cancelled=None, extra=0.0):
        intervals.append(float(self.interval))

    def fake_sleep(wait, **kwargs):
        return True

    monkeypatch.setattr(rate_limit.RequestPacer, "wait", fake_wait)
    monkeypatch.setattr(rate_limit, "wait_for_rate_limit", fake_sleep)

    def request(query):
        calls.append(query)
        if len(calls) == 1:
            raise TDLibError(429, "Too Many Requests: retry after 30")
        return _ok_response(query["message_ids"])

    result = forward_messages(
        request, [ForwardItem(message_id=i) for i in (1, 2, 3, 4)],
        from_chat_id=-1001, to_chat_id=-1002,
        options=ForwardOptions(batch_size=1, interval=0.5, max_rate_wait=100.0),
        progress=notes.append,
    )

    assert result.forwarded == [1, 2, 3, 4]
    assert len(calls) == 5  # first rate-limited + automatic retry + 3 later batches
    assert any("自动继续转发" in text for text in notes)
    assert any("自动放缓转发节奏" in text for text in notes)
    # Only call_paced raises the interval (capped at 5s); no outer doubling to 10s.
    assert max(intervals) <= 5.0
    assert intervals[0] == pytest.approx(0.5)
    assert intervals[1] > 0.5


def test_scan_progress_wording_stays_scan_oriented(monkeypatch):
    notes: list[str] = []
    calls: list[dict] = []

    def request(query):
        calls.append(query)
        if len(calls) == 1:
            raise TDLibError(429, "Too Many Requests: retry after 0")
        return {"@type": "messages", "messages": [{"@type": "message", "id": 1}]}

    rate_limit.call_paced(
        request, {"@type": "getChatHistory", "chat_id": -1001},
        pacer=rate_limit.RequestPacer(0.2), progress=notes.append, max_wait=60.0,
    )
    assert any("自动续扫" in text for text in notes)
    assert any("自动放缓请求节奏" in text for text in notes)


def test_request_pacer_extra_wait_works_with_zero_interval(monkeypatch):
    slept: list[float] = []
    clock = [100.0]

    def fake_sleep(seconds):
        slept.append(float(seconds))
        clock[0] += float(seconds)

    monkeypatch.setattr(rate_limit._time, "sleep", fake_sleep)
    monkeypatch.setattr(rate_limit._time, "monotonic", lambda: clock[0])
    pacer = rate_limit.RequestPacer(0.0)
    pacer.wait(extra=0.12)
    assert slept and sum(slept) == pytest.approx(0.12, abs=0.001)


def test_edit_message_rate_limit_does_not_say_auto_rescan(monkeypatch):
    notes: list[str] = []
    calls: list[dict] = []

    def request(query):
        calls.append(query)
        if len(calls) == 1:
            raise TDLibError(429, "Too Many Requests: retry after 0")
        return {"@type": "message", "id": 5}

    monkeypatch.setattr(rate_limit, "wait_for_rate_limit", lambda *a, **k: True)
    rate_limit.call_paced(
        request, {"@type": "editMessageCaption", "chat_id": -1001},
        pacer=rate_limit.RequestPacer(0.1), progress=notes.append, max_wait=60.0,
    )
    assert any("自动继续操作" in text for text in notes)
    assert not any("自动续扫" in text for text in notes)


def test_call_paced_extra_wait_not_reapplied_on_rate_limit_retry(monkeypatch):
    extras: list[float] = []

    def fake_wait(self, *, cancelled=None, extra=0.0):
        extras.append(float(extra))

    monkeypatch.setattr(rate_limit.RequestPacer, "wait", fake_wait)
    monkeypatch.setattr(rate_limit, "wait_for_rate_limit", lambda *a, **k: True)
    calls = []

    def request(query):
        calls.append(query)
        if len(calls) == 1:
            raise TDLibError(429, "Too Many Requests: retry after 2")
        return {"@type": "ok"}

    rate_limit.call_paced(
        request, {"@type": "forwardMessages"},
        pacer=rate_limit.RequestPacer(0.5), extra_wait=1.25, max_wait=60.0,
    )
    assert len(calls) == 2
    assert extras == [1.25, 0.0]
