# -*- coding: utf-8 -*-
"""Silent auto-resend policy, history and on-page option."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tdlib_media_uploader.gui.main_window import MainWindow
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.upload import auto_resend as ar


@pytest.fixture
def isolated_state(tmp_path, monkeypatch):
    path = tmp_path / "state" / ar._STATE_NAME
    monkeypatch.setattr(ar, "state_path", lambda: path)
    return path


def test_resend_key_is_stable_and_distinguishes_targets():
    target = {"target_mode": "channel", "chat_id": -1001234567001}
    a = ar.resend_key("video", target, r"D:\Media\A")
    b = ar.resend_key("video", dict(target), r"D:\Media\A")
    c = ar.resend_key("video", target, r"D:\Media\B")
    d = ar.resend_key("image", target, r"D:\Media\A")
    assert a == b
    assert a != c and a != d


def test_attempt_limit_and_reset(isolated_state):
    key = ar.resend_key("video", {"target_mode": "channel", "chat_id": -1001234567001}, "D:\\A")
    assert ar.record_attempt(key) == (True, 1)
    assert ar.record_attempt(key) == (True, 2)
    assert ar.record_attempt(key) == (False, 2)
    ar.reset_key(key)
    assert ar.record_attempt(key) == (True, 1)


def test_history_keeps_newest_entries(isolated_state):
    for i in range(ar.HISTORY_LIMIT + 5):
        ar.append_history({"album": f"album-{i}", "action": "按未发送自动重发", "attempt": 1})
    rows = ar.load_history()
    assert len(rows) == ar.HISTORY_LIMIT
    assert rows[0]["album"] == "album-5"
    assert rows[-1]["album"] == f"album-{ar.HISTORY_LIMIT + 4}"
    assert rows[-1]["time"]


def test_inflight_option_lives_on_page_and_persists(qt_app, tmp_path):
    prefs = UiPreferences(path=tmp_path / "ui_preferences.json")
    page = InflightPage(load_on_init=False, preferences=prefs)
    assert page.is_auto_resend() is False
    seen = []
    page.resend_policy_changed.connect(seen.append)
    page.auto_resend_check.setChecked(True)
    assert page.is_auto_resend() is True
    assert seen == [True]
    assert prefs.get_inflight_options()["auto_resend"] is True
    assert "自动重发" in page.banner_text.text()
    assert not page.auto_button.isEnabled()
    assert not page.auto_all_button.isEnabled()
    reloaded = UiPreferences(path=tmp_path / "ui_preferences.json")
    assert reloaded.get_inflight_options()["auto_resend"] is True


def test_auto_resend_unresolved_settles_and_resumes_silently(isolated_state, monkeypatch):
    record = {
        "album_key": "album-1",
        "kind": "video",
        "status": "UNKNOWN",
        "target_mode": "channel",
        "chat_id": -1001234567001,
        "items": [{"path": r"D:\Media\A\clip.mp4"}],
    }
    import tdlib_media_uploader.upload.reconciliation as rec

    calls = []

    class _Service:
        def reconcile_inflight(self, album_key, *, sent=False, kind=None, target=None):
            calls.append((album_key, sent, kind, target))
            return rec.ReconciledAlbum(source_root=None, target={}, kind=kind or "video", album_key=album_key, sent=False)

    monkeypatch.setattr(rec, "ReconciliationService", _Service)

    refreshed = []
    synced = []
    messages = []
    fake = SimpleNamespace(
        _auto_resend_enabled=lambda: True,
        _queue_recovery_allowed=lambda: True,
        worker=None,
        scanners={},
        _auto_reconcile_worker=None,
        inflight_page=SimpleNamespace(
            _summary=lambda r: "clip.mp4",
            reload_records=lambda: None,
        ),
        queue=SimpleNamespace(refresh_reviews=refreshed.append),
        _upload_page=lambda kind: SimpleNamespace(sync_reconciled_album=synced.append),
        statusBar=lambda: SimpleNamespace(showMessage=messages.append),
    )
    MainWindow._auto_resend_unresolved(fake, [record])
    assert calls and calls[0][1] is False
    assert refreshed == [record]
    assert len(synced) == 1
    assert getattr(fake, "_auto_resend_resume", False) is True
    assert "自动重发 1 条" in messages[-1]
    history = ar.load_history()
    assert len(history) == 1
    assert history[0]["action"] == "按未发送自动重发"


def test_auto_resend_stops_after_limit_and_logs(isolated_state, monkeypatch):
    import tdlib_media_uploader.upload.reconciliation as rec

    calls = []

    class _Service:
        def reconcile_inflight(self, *args, **kwargs):
            calls.append(1)
            return rec.ReconciledAlbum(source_root=None, target={}, kind="video", album_key="album-1", sent=False)

    monkeypatch.setattr(rec, "ReconciliationService", _Service)
    record = {
        "album_key": "album-1",
        "kind": "video",
        "status": "UNKNOWN",
        "target_mode": "channel",
        "chat_id": -1001234567001,
        "items": [{"path": r"D:\Media\A\clip.mp4"}],
    }
    fake = SimpleNamespace(
        _auto_resend_enabled=lambda: True,
        _queue_recovery_allowed=lambda: True,
        worker=None,
        scanners={},
        _auto_reconcile_worker=None,
        inflight_page=SimpleNamespace(_summary=lambda r: "clip.mp4", reload_records=lambda: None),
        queue=SimpleNamespace(refresh_reviews=lambda r: None),
        _upload_page=lambda kind: SimpleNamespace(sync_reconciled_album=lambda c: None),
        statusBar=lambda: SimpleNamespace(showMessage=lambda m: None),
    )
    for _ in range(ar.AUTO_RESEND_LIMIT + 2):
        MainWindow._auto_resend_unresolved(fake, [record])
    assert len(calls) == ar.AUTO_RESEND_LIMIT
    actions = [row["action"] for row in ar.load_history()]
    assert actions.count("按未发送自动重发") == ar.AUTO_RESEND_LIMIT
    assert actions.count("达到上限，保留保护") == 2
