# -*- coding: utf-8 -*-
"""Resume checkpoints for large Telegram history scans."""

from __future__ import annotations

from pathlib import Path

import pytest

from tdlib_media_uploader.telegram.forward_checkpoint import (
    ForwardCheckpointStore, ForwardScanCheckpoint, checkpoint_key,
)
from tdlib_media_uploader.telegram.message_forward import (
    ForwardCancelled, fetch_raw_messages,
)
from tdlib_media_uploader.telegram.rate_limit import RateLimitWaitExceeded
from tdlib_media_uploader.telegram.scan_scope import COUNT_MODE, MESSAGE_UNIT, ScanScope
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


def _raw_msg(mid, *, album=0, content_type="messagePhoto"):
    return {
        "@type": "message", "id": mid, "date": 1700000000 + mid,
        "media_album_id": album, "content": {"@type": content_type},
    }


def _history(messages, *, fail_at=None, cancel_at=None, page_size=20):
    """Serve fixed-size pages newest-first, optionally failing at a cursor."""
    by_id = {msg["id"]: msg for msg in messages}
    ordered = sorted(by_id, reverse=True)
    calls = []

    def request(query):
        from_id = int(query.get("from_message_id") or 0)
        calls.append(from_id)
        if fail_at is not None and from_id == fail_at:
            raise TDLibError(400, "FLOOD_WAIT_3600: too many requests")
        if cancel_at is not None and from_id == cancel_at:
            raise ForwardCancelled("已取消读取")
        candidates = [mid for mid in ordered if mid < from_id] if from_id > 0 else ordered
        page = [by_id[mid] for mid in candidates[:page_size]]
        return {"@type": "messages", "messages": page}

    return request, calls


def test_checkpoint_key_includes_source_and_normalized_scope():
    a = checkpoint_key(-1001, 0, ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300))
    b = checkpoint_key(-1001, 0, ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300, start_ts=0))
    c = checkpoint_key(-1001, 7, ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300))
    d = checkpoint_key(-1002, 0, ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300))
    e = checkpoint_key(-1001, 0, ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=500))
    assert a == b
    assert len({a, c, d, e}) == 4


def test_store_save_load_clear_and_corrupt_file(tmp_path: Path):
    store = ForwardCheckpointStore(tmp_path / "state" / "forward_scan_checkpoint.json")
    assert store.load() is None
    cp = ForwardScanCheckpoint(
        chat_id=-1001, topic_id=0,
        scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=500).to_dict(),
        from_message_id=42, raw_seen=10, collected=[_raw_msg(50)],
    )
    store.save(cp)
    loaded = store.load(chat_id=-1001, topic_id=0, scope=ScanScope(mode=COUNT_MODE, count=500))
    assert loaded is not None
    assert loaded.from_message_id == 42
    assert loaded.raw_seen == 10
    assert [row["id"] for row in loaded.collected] == [50]
    assert store.load(chat_id=-1002, topic_id=0, scope=ScanScope(mode=COUNT_MODE, count=500)) is None
    store.path.write_text("{broken json", encoding="utf-8")
    assert store.load() is None
    store.clear()
    assert not store.path.exists()


def test_rate_limit_interruption_saves_checkpoint_and_resume_matches_full_scan():
    scope = ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=35)
    messages = [_raw_msg(mid, album=(700 if mid in (21, 22, 23) else 0)) for mid in range(1, 101)]
    full_request, _ = _history(messages)
    full, full_seen = fetch_raw_messages(full_request, -1001, scope=scope)
    assert len(full) == 35
    assert [row["id"] for row in full] == list(range(66, 101))

    saved = []
    failing_request, _ = _history(messages, fail_at=81)
    with pytest.raises(RateLimitWaitExceeded):
        fetch_raw_messages(
            failing_request, -1001, scope=scope,
            max_rate_wait=5.0, on_checkpoint=saved.append,
        )
    assert len(saved) == 1
    cp = saved[0]
    assert cp.from_message_id == 81
    assert cp.chat_id == -1001
    assert cp.matches(-1001, 0, scope.normalized())
    assert [row["id"] for row in cp.collected] == list(range(100, 80, -1))

    resumed_request, calls = _history(messages)
    resumed, seen = fetch_raw_messages(
        resumed_request, -1001, scope=scope,
        checkpoint=cp, on_checkpoint=saved.append,
    )
    assert saved[-1] is None  # completion clears the checkpoint
    assert calls[0] == 81  # resumes from the saved cursor, never from 0
    assert [row["id"] for row in resumed] == [row["id"] for row in full]
    assert seen == full_seen


def test_cancellation_saves_checkpoint_and_mismatched_checkpoint_is_ignored():
    scope = ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=30)
    messages = [_raw_msg(mid) for mid in range(1, 81)]
    saved = []
    cancel_request, _ = _history(messages, cancel_at=61)
    with pytest.raises(ForwardCancelled):
        fetch_raw_messages(
            cancel_request, -1001, scope=scope, on_checkpoint=saved.append,
        )
    assert len(saved) == 1
    cp = saved[0]
    assert cp.from_message_id == 61
    assert [row["id"] for row in cp.collected] == list(range(80, 60, -1))

    # A checkpoint from another scope/source must not be reused.
    other_scope = ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=100)
    other_request, calls = _history(messages)
    raw, _ = fetch_raw_messages(
        other_request, -1001, scope=other_scope, checkpoint=cp, on_checkpoint=saved.append,
    )
    assert calls[0] == 0
    assert [row["id"] for row in raw] == list(range(1, 81))
    assert saved[-1] is None


def test_resume_preserves_incomplete_album_across_page_boundary():
    scope = ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=100)
    messages = [
        _raw_msg(mid, album=(900 if 6 <= mid <= 16 else 0))
        for mid in range(1, 26)
    ]
    full_request, _ = _history(messages, page_size=10)
    full, _ = fetch_raw_messages(full_request, -1001, scope=scope)
    assert [row["id"] for row in full] == list(range(1, 26))

    saved = []
    failing_request, _ = _history(messages, fail_at=16, page_size=10)
    with pytest.raises(RateLimitWaitExceeded):
        fetch_raw_messages(
            failing_request, -1001, scope=scope,
            max_rate_wait=5.0, on_checkpoint=saved.append,
        )
    cp = saved[0]
    assert cp.active_album == 900
    assert cp.from_message_id == 16
    resumed_request, calls = _history(messages, page_size=10)
    resumed, _ = fetch_raw_messages(
        resumed_request, -1001, scope=scope,
        checkpoint=cp, on_checkpoint=saved.append,
    )
    assert calls[0] == 16
    assert [row["id"] for row in resumed] == [row["id"] for row in full]
