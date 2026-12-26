# -*- coding: utf-8 -*-
"""Regression tests for optional average upload-speed limiting."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tdlib_media_uploader.core.concurrency import CancellationRequested
from tdlib_media_uploader.core.rate_limiter import UploadRateLimiter, estimated_seconds
from tdlib_media_uploader.gui.integration import TDLibSender
from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel
from tdlib_media_uploader.gui.preferences import UiPreferences


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds: float):
        self.now += seconds
        return True


def test_rate_limiter_unlimited_does_not_wait():
    clock = FakeClock()
    limiter = UploadRateLimiter(0, clock=clock, sleep=clock.sleep)
    assert limiter.wait_for(1024 ** 4) == 0.0
    assert clock.now == 1000.0
    assert limiter.kbps == 0


def test_rate_limiter_paces_submissions_by_byte_budget():
    clock = FakeClock()
    limiter = UploadRateLimiter(100, clock=clock, sleep=clock.sleep)  # 100 KiB/s
    assert limiter.wait_for(100 * 1024) == 0.0
    assert clock.now == 1000.0
    # Next 100 KiB must wait one second before submission.
    assert limiter.wait_for(100 * 1024) == pytest.approx(1.0)
    assert clock.now == pytest.approx(1001.0)
    # The second 100 KiB submission reserves until 1002; the next gap follows it.
    assert limiter.wait_for(50 * 1024) == pytest.approx(1.0)
    assert clock.now == pytest.approx(1002.0)
    assert limiter.wait_for(50 * 1024) == pytest.approx(0.5)
    assert clock.now == pytest.approx(1002.5)


def test_rate_limiter_honors_cancellation():
    clock = FakeClock()
    limiter = UploadRateLimiter(100, clock=clock, sleep=lambda _seconds: False)
    limiter.wait_for(100 * 1024)
    with pytest.raises(CancellationRequested):
        limiter.wait_for(200 * 1024, cancel_token=object())


def test_rate_limiter_can_be_disabled_at_runtime():
    clock = FakeClock()
    limiter = UploadRateLimiter(100, clock=clock, sleep=clock.sleep)
    limiter.wait_for(100 * 1024)
    limiter.set_limit(0)
    assert limiter.wait_for(100 * 1024) == 0.0
    assert estimated_seconds(200 * 1024, 100) == pytest.approx(2.0)
    assert estimated_seconds(200 * 1024, 0) == 0.0


def _fake_item(size: int):
    return SimpleNamespace(
        path=Path("D:/media/a.mp4"),
        source_root=Path("D:/media"),
        media_kind="video",
        metadata={},
        snapshot=SimpleNamespace(size=size, mtime_ns=1),
        capture_time=None,
        group_name="",
        month_key=None,
        date_tag="",
        fallback=False,
    )


def test_sender_applies_rate_limit_before_submission():
    events = []
    clock = FakeClock()

    def fake_send(contents, **kwargs):
        events.append(clock.now)
        return (101,)

    sender = TDLibSender(
        client=SimpleNamespace(
            config=SimpleNamespace(
                UPLOAD_SPEED_LIMIT_KBPS=100,
                TDLIB_ENABLE_PRELIMINARY_UPLOAD=False,
            ),
            send_contents=fake_send,
        ),
        progress=SimpleNamespace(begin_album=lambda *args, **kwargs: None),
        ui=SimpleNamespace(),
        total_albums=2,
    )
    sender.rate_limiter._clock = clock
    sender.rate_limiter._sleep = clock.sleep

    plan = SimpleNamespace(kind="video", key="album-1", pending_items=(_fake_item(100 * 1024),))
    context = SimpleNamespace(metadata={}, cancel_token=None)
    sender.send_contents(("payload",), plan=plan, context=context)
    sender.send_contents(("payload",), plan=plan, context=context)
    assert len(events) == 2
    assert events[1] - events[0] == pytest.approx(1.0)


def test_upload_panel_exposes_speed_limit_option(qt_app, monkeypatch, tmp_path):
    values = {"UPLOAD_SPEED_LIMIT_KBPS": 500}
    monkeypatch.setattr(
        "tdlib_media_uploader.gui.settings.upload_panel._cfg",
        lambda key, default=None: values.get(key, default),
    )
    panel = UploadPanel(None, preferences=UiPreferences(tmp_path / "ui.json"))
    assert panel.speed_limit_check.isChecked()
    assert panel.speed_limit_spin.value() == 500
    assert panel.collect_values()[("upload", "speed_limit_kbps")] == 500

    panel.speed_limit_check.setChecked(False)
    assert panel.collect_values()[("upload", "speed_limit_kbps")] == 0
    panel.speed_limit_check.setChecked(True)
    panel._apply_speed_preset(panel.speed_limit_preset.findData(1024))
    assert panel.speed_limit_spin.value() == 1024
    assert panel.speed_limit_preset.currentIndex() == 0
