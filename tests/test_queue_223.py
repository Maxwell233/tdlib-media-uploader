import os
from types import SimpleNamespace as N

import pytest
from conftest import AlbumPlan, UploadTask, media, task_for
from test_gui_queue_theme import window as window

from tdlib_media_uploader.config import paths
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.models import BatchStatus as S
from tdlib_media_uploader.core.models import UploadBatchResult as Batch
from tdlib_media_uploader.core.models import UploadRunResult
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.media import video_pipeline
from tdlib_media_uploader.upload.queue_store import UploadQueue
from tdlib_media_uploader.upload.reconciliation import ReconciliationService


@pytest.mark.parametrize("scenario", ["legacy", "legacy_manual", "current", "missing"])
def test_review_with_receipts(tmp_path, monkeypatch, scenario):
    legacy = scenario.startswith("legacy")
    if legacy and os.name != "nt":
        pytest.skip("Case normalization is Windows specific")
    b = tmp_path
    root = b / "test"
    root.mkdir()
    target = dict(
        target_mode="forum_topic",
        chat_id=-1001234567890,
        forum_topic_id=55,
        channel_chat_id=0,
    )
    monkeypatch.setattr(video_pipeline, "STATE_DIR", paths.VIDEO_STATE_DIR)
    plans = []
    for n in range(5):
        items = []
        for i in range(4):
            path = root / (str(4 * n + i) + "-Sample.mp4")
            path.write_bytes(b"1234")
            items.append(media(path, root, "video"))
        plans.append(
            AlbumPlan(
                "key" + str(n),
                "video",
                root,
                "group",
                n + 1,
                tuple(items),
                tuple(items),
                "caption",
                target,
            )
        )
    preview = dict(
        source_dir=str(root),
        target=target,
        plans=tuple(plans),
        groups=(),
        caption_overrides={},
    )
    task = UploadTask.from_preview("video", preview, N(VIDEO_ALBUM_SIZE=4))

    def reopen():
        q = UploadQueue(b / "queue.json", runtime_paths=paths, database=db)
        assert not q.error, q.error
        return q

    from tdlib_media_uploader.core.uploader_database import database_for

    db = database_for(b / "uploader.db")
    q = reopen()
    q.enqueue(task)
    task = q.start(q.prepare(task), account=88)
    state = UploadState(
        kind="video",
        source_root=root,
        target=target,
        state_dir=paths.VIDEO_STATE_DIR,
        database=db,
    )
    j = InflightJournal(paths.UPLOAD_INFLIGHT_DIR, database=db)
    j.delivery_context = {"task_id": task.task_id, "account_id": 88}
    batches = []
    for idx, plan in enumerate(task.plans[:4]):
        entries = [
            dict(
                path=i.path,
                source_root=root,
                scan_size=i.snapshot.size,
                scan_mtime_ns=i.snapshot.mtime_ns,
            )
            for i in plan.items
        ]
        key = plan.key
        if legacy and idx == 3:
            entries = [dict(i, path=stable_path(i["path"])) for i in entries]
        j.prepare("video", key, entries, target=target, attempt_id="run-" + key)
        ids = list(range(100 + idx * 4, 104 + idx * 4))
        if idx < 3:
            j.mark_confirmed("video", key, ids, target=target)
            assert j.complete_album(
                state, entries, ids, kind="video", album_key=key, target=target
            )
            batches.append(Batch(key, S.CONFIRMED, tuple(ids), plan.items))
        else:
            rec = j.unknown("video", key, "cancel", target=target)
            batches.append(
                Batch(key, S.UNKNOWN, error="cancel", failure_stage="unknown")
            )
    q.finish(task, UploadRunResult("UNKNOWN", batches=tuple(batches), error="cancel"))
    assert len(q.tasks[0].known_confirmed) == 12
    ReconciliationService(j).reconcile_inflight(
        key, sent=True, kind="video", target=target
    )
    assert not j.list_unresolved()
    if scenario == "missing":
        with db.write() as conn:
            conn.execute(
                "DELETE FROM checkpoint_items WHERE signature=?",
                (state.signature(entries[0]),),
            )
        with pytest.raises(ValueError, match="1/16"):
            q.recheck(task.task_id)
        q = reopen()
        assert q.tasks[0].status.value == "NEEDS_REVIEW" and q.blocked_reason
        return
    if scenario != "legacy":
        q.refresh_reviews(rec)
        assert not q.error and q.tasks[0].status.value == "INTERRUPTED"
    for _ in range(2):
        q = reopen()
        current = q.tasks[0]
        assert q.paused and current.status.value == "INTERRUPTED"
        assert len(current.known_confirmed) == 16 and len(current.pending_paths) == 4
        assert current.album_state(current.plans[3]).status.value == "COMPLETED"
    q.restore(current.task_id)
    assert len(q.tasks[0].pending_paths) == 4


def test_isolated_review_keeps_protection(tmp_path, runtime_paths):
    from test_queue_recovery import prepare_review

    q = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    a = task_for(tmp_path / "a")
    b = task_for(tmp_path / "b")
    _, j = prepare_review(q, a, runtime_paths)
    q.enqueue(b)
    q.recover("isolate", a.task_id)
    q = UploadQueue(q.path, runtime_paths=runtime_paths)
    assert not q.error and j.list_unresolved()
    with pytest.raises(ValueError):
        q.enqueue(task_for(tmp_path / "a"))
    q.set_paused(False)
    assert q.next_pending() == b
    q.start(q.prepare(b))
    assert j.list_unresolved()


def test_isolation_button(window, tmp_path, pump, runtime_paths):
    from test_queue_recovery import prepare_review

    win, _, _ = window
    store = win.queue.store
    _, journal = prepare_review(store, task_for(tmp_path / "source"), runtime_paths)
    win._refresh_queue()
    page = win.task_page
    page.queue_list.setCurrentItem(page.queue_list.topLevelItem(0))
    assert page.queue_skip.isHidden() and not page.queue_isolate.isHidden()
    page.queue_isolate.click()
    pump(lambda: not win.queue.recovery_busy)
    assert store.tasks[0].outcome == "ISOLATED" and journal.list_unresolved()
    assert "已隔离" in page.queue_notice.text() and page.queue_isolate.isHidden()
