# -*- coding: utf-8 -*-
"""Tests for resumable forwarding progress and between-batch pause."""

from __future__ import annotations

import pytest

from tdlib_media_uploader.telegram.forward_progress import (
    ForwardProgress, ForwardProgressStore, progress_key,
)
from tdlib_media_uploader.telegram.message_forward import (
    FORWARD_MODE, ForwardItem, ForwardOptions, ForwardPaused, forward_messages,
)


def _make_request(recorded):
    counter = [1000]

    def request(query):
        ids = list(query.get("message_ids") or [])
        recorded.append(ids)
        counter[0] += len(ids)
        return {
            "@type": "messages",
            "messages": [{"@type": "message", "id": counter[0] - len(ids) + i + 1} for i in range(len(ids))],
        }

    return request


def _options(batch_size=2):
    return ForwardOptions(
        mode=FORWARD_MODE, batch_size=batch_size, interval=0.0, max_rate_wait=1.0,
    )


class _ProgressStore(ForwardProgressStore):
    pass


def test_progress_key_is_stable_and_sensitive_to_job_identity():
    base = progress_key(-1001, 0, -2002, 5, [3, 1, 2], FORWARD_MODE)
    assert base == progress_key(-1001, 0, -2002, 5, [2, 3, 1], FORWARD_MODE)
    assert base != progress_key(-1001, 0, -2003, 5, [3, 1, 2], FORWARD_MODE)
    assert base != progress_key(-1001, 7, -2002, 5, [3, 1, 2], FORWARD_MODE)
    assert base != progress_key(-1001, 0, -2002, 5, [3, 1], FORWARD_MODE)
    assert base != progress_key(-1001, 0, -2002, 5, [3, 1, 2], "copy")


def test_store_save_load_clear_and_latest(tmp_path):
    store = ForwardProgressStore(tmp_path / "forward_progress.json")
    assert store.load("missing") is None
    assert store.latest() is None

    key = progress_key(-1001, 0, -2002, 0, [1, 2, 3, 4], FORWARD_MODE)
    progress = ForwardProgress(
        key=key, from_chat_id=-1001, from_topic_id=0,
        to_chat_id=-2002, to_topic_id=0, message_ids=[1, 2, 3, 4],
    )
    progress.forwarded.update([1, 2])
    store.save(progress)
    loaded = store.load(key)
    assert loaded is not None
    assert loaded.forwarded == {1, 2}
    assert loaded.remaining == 2
    assert store.latest() == loaded

    loaded.forwarded.add(3)
    store.save(loaded)
    assert store.load(key).forwarded == {1, 2, 3}

    store.clear(key)
    assert store.load(key) is None
    assert not store.path.exists()

    corrupt = tmp_path / "forward_progress.json"
    corrupt.write_text("not-json", encoding="utf-8")
    assert store.load(key) is None
    assert store.latest() is None


def test_forward_messages_skips_delivered_ids_and_callback_per_batch(tmp_path):
    items = [ForwardItem(message_id=i) for i in range(1, 7)]
    recorded = []
    done = []
    result = forward_messages(
        _make_request(recorded), items,
        from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
        already_forwarded=[1, 2, 5],
        on_batch_done=done.append,
    )
    assert recorded == [[3, 4], [6]]
    assert result.forwarded == [3, 4, 6]
    assert result.skipped_done == 3
    assert result.total == 6
    assert done == [[3, 4], [6]]

    store = ForwardProgressStore(tmp_path / "p.json")
    key = progress_key(-1001, 0, -2002, 0, [i.message_id for i in items], FORWARD_MODE)
    progress = ForwardProgress(
        key=key, from_chat_id=-1001, from_topic_id=0,
        to_chat_id=-2002, to_topic_id=0, message_ids=[i.message_id for i in items],
    )

    def persist(ids):
        progress.forwarded.update(ids)
        store.save(progress)

    forward_messages(
        _make_request(recorded), items,
        from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
        already_forwarded=progress.forwarded, on_batch_done=persist,
    )
    assert store.load(key).forwarded == {1, 2, 5, 3, 4, 6}
    assert store.latest() is None  # nothing remaining


def test_album_progress_is_atomic_even_on_partial_record(tmp_path):
    album = [ForwardItem(message_id=10 + i, album_id=77) for i in range(5)]
    single = ForwardItem(message_id=30)
    recorded = []
    done = []
    result = forward_messages(
        _make_request(recorded), album + [single],
        from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
        already_forwarded=[12],
        on_batch_done=done.append,
    )
    assert recorded == [[30]]
    assert result.skipped_done == 5
    assert result.forwarded == [30]
    assert done == [[30]]


def test_pause_finishes_current_batch_and_resumes_without_duplicates(tmp_path):
    items = [ForwardItem(message_id=i) for i in range(1, 9)]
    recorded = []
    paused = [False]

    def pause():
        return paused[0]

    done = []

    def persist(ids):
        done.extend(ids)

    paused[0] = True
    with pytest.raises(ForwardPaused):
        forward_messages(
            _make_request(recorded), items,
            from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
            on_batch_done=persist, pause=pause,
        )
    # Pause requested from the start: no batch is dispatched.
    assert recorded == []
    assert done == []

    # Allow two batches, then pause before the third.
    paused[0] = False
    requests = []

    def pause_after_two():
        return len(requests) >= 2

    with pytest.raises(ForwardPaused):
        forward_messages(
            _make_request(requests), items,
            from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
            on_batch_done=persist, pause=pause_after_two,
        )
    assert requests == [[1, 2], [3, 4]]
    assert done == [1, 2, 3, 4]

    paused[0] = False
    resumed = []
    result = forward_messages(
        _make_request(resumed), items,
        from_chat_id=-1001, to_chat_id=-2002, options=_options(2),
        already_forwarded=done, on_batch_done=persist, pause=pause,
    )
    assert resumed == [[5, 6], [7, 8]]
    assert result.forwarded == [5, 6, 7, 8]
    assert result.skipped_done == 4
    assert done == [1, 2, 3, 4, 5, 6, 7, 8]
