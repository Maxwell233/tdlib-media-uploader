from conftest import task_for
from test_ui_refresh_regressions import window  # noqa: F401
from test_audit_round2_regressions import (
    _item,
    _seed,
    _plan,
    _preview_for,
    _FakeSender,
    _StubStrategy,
    UploaderDatabase,
    UploadState,
    InflightJournal,
    UploadEngine,
)
from tdlib_media_uploader.gui import workers, cache_service
from unittest.mock import Mock
from tdlib_media_uploader.gui.pages import upload

from tdlib_media_uploader.gui.target_lookup import TargetLookupWorker
from PySide6.QtWidgets import QDialog, QMessageBox
from types import SimpleNamespace
import pytest
from threading import Event


@pytest.mark.parametrize("action", ["skip", "edit"])
def test_draft(window, qt_app, monkeypatch, tmp_path, pump, action):
    p = window._upload_page("image")
    items = tuple(_item(_seed(tmp_path / f"{i}.jpg"), tmp_path) for i in range(11))
    res = _preview_for(
        tmp_path,
        (
            _plan("first", tmp_path, items[:10]),
            _plan("last", tmp_path, items[10:], number=2),
        ),
    )
    p.set_result(res)
    res = p.result
    plan = res["plans"][0]
    idx = p._preview_filter.mapFromSource(p._preview_model.index_for_row(p._album_rows[plan.key]))
    assert idx.isValid()
    queued = []
    texts = []
    monkeypatch.setattr(window.queue, "enqueue", lambda t: queued.append(t))
    monkeypatch.setattr(window.telegram_session, "target_client", lambda c: object())
    freeze, unfreeze = Event(), Event()

    def check_worker(self):
        freeze.set()
        unfreeze.wait(2)

    monkeypatch.setattr(TargetLookupWorker, "run", check_worker)

    def accept(box):
        texts.append(box.text())
        box.defaultButton().click()

    monkeypatch.setattr(QMessageBox, "exec", accept)
    window._start_upload("image")
    assert freeze.wait(1)
    if action == "skip":
        p._toggle_album_skip(idx)
    else:
        monkeypatch.setattr(
            upload,
            "CaptionEditDialog",
            lambda **kw: SimpleNamespace(
                exec=lambda: QDialog.DialogCode.Accepted,
                base_text="edited",
                custom_text="fresh title",
            ),
        )
        p._edit_album(idx)
    unfreeze.set()
    pump(lambda: window._target_check_worker is None)
    assert not queued and not texts


@pytest.mark.parametrize("which", ["normal", "no_target", "no_root", "neither", "other_target"])
def test_scope(tmp_path, runtime_paths, which):
    root = tmp_path / "source" / "nested"
    item = _item(_seed(root / "a.jpg"), root)
    plan = _plan("regrouped", root, (item,))
    db = UploaderDatabase(tmp_path / "data/uploader.db")
    state = UploadState(
        kind="image",
        source_root=root,
        target=plan.target,
        state_dir=runtime_paths.IMAGE_STATE_DIR,
        database=db,
    )
    journal = InflightJournal(runtime_paths.UPLOAD_INFLIGHT_DIR, database=db)
    record = {
        "path": item.path,
        "size": item.snapshot.size,
        "mtime_ns": item.snapshot.mtime_ns,
    }
    if which not in ("no_root", "neither"):
        record["source_root"] = root
    recorded = plan.target if which not in ("no_target", "neither") else None
    if which == "other_target":
        recorded = {"target_mode": "channel", "chat_id": -1000000001234}
    journal.prepare("image", "old", [record], target=recorded)
    journal.mark_confirmed("image", "old", [10], target=recorded)
    sender = _FakeSender()
    result = UploadEngine(state=state, journal=journal, sender=sender).run(
        _StubStrategy((plan,)), source_root=root, target=plan.target
    )
    if which in ("normal", "other_target"):
        assert result.status == "COMPLETED"
        assert len(sender.calls) == int(which == "other_target")
    else:
        assert not sender.calls and not state.is_completed(item.path)
        assert journal.unresolved("image", "old", recorded)
        assert result.status == "UNKNOWN"


def test_unowned_media_preserved(tmp_path):
    original = tmp_path / "original.mp4"
    original.write_bytes(b"original")
    cache_service.clear_cache(("video_processed",), {"video_processed": ("video", tmp_path)})
    assert original.read_bytes() == b"original"


def test_clear_concurrency(window, tmp_path, monkeypatch):
    draft = task_for(tmp_path / "photos")
    fake = Mock()
    monkeypatch.setattr(workers, "CacheClearWorker", lambda *args: fake)

    def in_modal(*args):
        window.queue.store.enqueue(draft)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "warning", in_modal)
    window._clear_all_cache()
    window._cache_clear_worker = None
    fake.start.assert_not_called()


def test_queue_pause_only_stops_next_task(window):
    worker = Mock()
    window.queue.worker = worker
    try:
        window.queue.request_paused(True)
        assert window.queue.store.paused
        worker.request_safe_stop.assert_not_called()
        window.queue.request_paused(False)
        assert not window.queue.store.paused
    finally:
        window.queue.worker = None


def test_skip_not_counted_as_delivery(window, tmp_path):
    from dataclasses import replace
    from tdlib_media_uploader.upload.queue import TaskStatus

    task = task_for(tmp_path / "photos")
    window._record_skipped_task(replace(task, status=TaskStatus.SKIPPED))
    h = window.history_page
    assert h.total_files_card.value_label.text() == "0 个"
    from tdlib_media_uploader.core.filesystem import stable_path

    confirmed = (stable_path(task.items[0].path),)
    done = replace(task, status=TaskStatus.COMPLETED, confirmed_paths=confirmed)
    window._record_task_history(done, "ok", confirmed)
    window._record_task_history(done, "ok", confirmed)
    assert h.total_files_card.value_label.text() == "1 个"


def test_cleanup_status_finishes(window, monkeypatch):
    panel = window.settings_page.storage_panel
    panel.set_cleaning(True)
    window._cache_clear_worker = SimpleNamespace(
        deleteLater=lambda: None, cancel_event=Event(), result=(["video_processed"], [])
    )
    window._cache_reset_scan = False
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    window._cache_clear_done()
    assert panel.cache_status.text() == "缓存清理完成"
