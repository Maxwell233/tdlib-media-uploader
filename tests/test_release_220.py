from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from conftest import task_for
from test_message_tools import (
    Client,
    SOURCE,
    OPTIONS,
    active,
    read_groups,
    entry,
    pages_for,
    publish,
    Records,
)
from tdlib_media_uploader.telegram.message_actions import reconcile_page
from tdlib_media_uploader.upload.queue_store import UploadQueue
from tdlib_media_uploader.upload.schedule import Schedule, choose
from tdlib_media_uploader.upload.engine import UploadEngine


def test_window_priority_and_restart(tmp_path):
    now = datetime(2026, 1, 1, 23)
    overnight = Schedule(begin=1320, end=120, priority=1)
    assert overnight.ready(now)
    assert not overnight.ready(now.replace(hour=2))
    assert overnight.ready(now.replace(hour=0))
    assert not Schedule(start=int(now.timestamp()) + 1).ready(now)
    a = task_for(tmp_path / "a")
    b = replace(task_for(tmp_path / "b"), schedule=overnight, account_id=405)
    assert choose([a, b], now) == b
    store = UploadQueue(tmp_path / "q.json")
    store.enqueue(a)
    store.enqueue(b)
    store.reschedule(a.task_id, Schedule(start=3000000000))
    reopened = UploadQueue(store.path)
    assert reopened.paused and reopened.tasks[1] == b
    assert reopened.tasks[0].schedule.start == 3000000000


def test_retry_caption_only_lists_remaining(tmp_path):
    paths = [tmp_path / "a.jpg", tmp_path / "b.jpg"]
    for path in paths:
        path.write_bytes(b"photo")
    task = task_for(
        tmp_path,
        paths=paths,
        caption="title",
        config=SimpleNamespace(IMAGE_CAPTION_INCLUDE_FILENAMES=True),
    )
    plan = task.plans[0]
    single = replace(plan, pending_items=plan.pending_items[-1:])
    result = UploadEngine._send(
        lambda contents, **_: contents,
        [{}],
        single,
        SimpleNamespace(metadata={}, target={}),
    )
    assert result[0]["caption"]["text"] == "title\n1. b"


def setup_catalog(tmp_path):
    client = Client()
    records = Records(tmp_path / "records")
    groups = read_groups(client, SOURCE, active, links=False)
    assert groups and all(not g.link for g in groups)
    assert not any(q["@type"] == "getMessageLink" for q in client.calls)
    rows = [entry(g, g.label("filename")) for g in read_groups(client, SOURCE, active)]
    plan = dict(
        account=12,
        cursor=3,
        source=SOURCE,
        target=SOURCE,
        entries=rows,
        settings=OPTIONS,
    )
    return client, records, plan, pages_for(rows, OPTIONS, 35)


def test_resume_between_pages(tmp_path):
    client, records, plan, pages = setup_catalog(tmp_path)
    with pytest.raises(InterruptedError):
        publish(client, records, plan, pages, lambda: bool(client.texts))
    (saved,) = records.list("catalog")
    assert not saved["pending"] and len(saved["sent"]) == 1
    publish(client, records, saved, saved["pages"], active)
    assert len(client.texts) == len(pages)
    assert len([q for q in client.calls if q["@type"] == "sendMessage"]) == len(pages)


def test_missing_entities_requires_review(tmp_path):
    client, records, plan, pages = setup_catalog(tmp_path)

    def receipt(messages, **kwargs):
        messages[0]["content"]["text"] = dict(
            messages[0]["content"]["text"], entities=[]
        )
        return dict(succeeded=[100])

    client.wait_for_send_results = receipt
    with pytest.raises(RuntimeError):
        publish(client, records, plan, pages, active)
    (saved,) = records.list("catalog")
    assert saved["pending"] == 1
    with pytest.raises(ValueError):
        reconcile_page(client, records, saved, 100)
    client.texts[100].update(
        content={"text": pages[0]}, topic_id={"forum_topic_id": 42}
    )
    restored = reconcile_page(client, records, saved, 100)
    assert not restored["pending"] and restored["sent"][0]["id"] == 100


def test_recovery_archived(tmp_path, runtime_paths):
    from test_queue_recovery import checkpoint, payload
    from tdlib_media_uploader.upload.queue_recovery import verify_task

    task = task_for(tmp_path / "src")
    item = task.items[0]
    checkpoint(task, runtime_paths).mark_album_completed([payload(item)], [91])
    item.path.rename(tmp_path / "archived.jpg")
    assert len(verify_task(task, runtime_paths)) == 1


def test_account_mismatch(tmp_path, runtime_paths):
    from contextlib import nullcontext
    from tdlib_media_uploader.gui.integration import run_v2_upload

    task = replace(task_for(tmp_path / "src"), account_id=777)
    client = Client()
    session = SimpleNamespace(
        acquire=lambda *a, **k: nullcontext(client), wait_until_ready=lambda token: True
    )
    result = run_v2_upload(
        task.kind,
        ui=None,
        source_root=task.source_root,
        target=dict(task.target),
        preview_result=task.preview(),
        queue_task_id=task.task_id,
        config=task.execution_config(SimpleNamespace()),
        runtime_paths=runtime_paths,
        session_manager=session,
    )
    assert result.status == "FAILED" and "账号" in result.error
    assert client.calls == [{"@type": "getMe"}]


def test_history_jump(qt_app, monkeypatch):
    from PySide6.QtWidgets import QDialog, QPushButton
    from tdlib_media_uploader.gui.pages.history import HistoryPage

    page = HistoryPage()
    mid = 2**45
    page._all_records = [
        dict(target=dict(chat_id=-1001234567890), receipts=[["a.mov", mid]])
    ]
    page._apply_filter()
    page.table.selectRow(0)

    def click(dialog):
        next(
            b for b in dialog.findChildren(QPushButton) if "复制消息链接" in b.text()
        ).click()

    monkeypatch.setattr(QDialog, "exec", click)
    seen = []
    page.message_requested.connect(
        lambda record, message, copy: seen.append((message, copy))
    )
    page._show_selected_details()
    assert seen == [(mid, True)]


def test_task_order_with_future_head(tmp_path):
    store = UploadQueue(tmp_path / "queue.json")
    future = replace(task_for(tmp_path / "later"), schedule=Schedule(start=3000000000))
    now = task_for(tmp_path / "now")
    store.enqueue(future)
    store.enqueue(now)
    assert store.next_pending() == now
    store.set_paused(True)
    assert store.next_pending() is None


@pytest.mark.parametrize(
    "status,expected",
    [("CANCELLED", "PENDING"), ("UNKNOWN", "NEEDS_REVIEW"), ("FAILED", "FAILED")],
)
def test_window_close_preserves_safety(tmp_path, status, expected):
    from tdlib_media_uploader.core.models import UploadRunResult

    store = UploadQueue(tmp_path / "queue.json")
    task = task_for(tmp_path / "src")
    store.enqueue(task)
    running = store.start(store.prepare(task), account=42)
    outcome = store.finish(
        running, UploadRunResult(status, cancelled=status == "CANCELLED"), timed=True
    )
    assert outcome.status.value == expected
    assert store.paused == (status != "CANCELLED")
    restored = UploadQueue(store.path).tasks[0]
    assert restored.account_id == 42 and restored.status == outcome.status


def test_profile_argument():
    from tdlib_media_uploader.config.paths import account_profile

    assert account_profile([]) == 0
    assert account_profile(["--account-id=123"]) == 123
    for args in (
        ["--account-id"],
        ["--account-id=1"] * 2,
        ["--account-id=../5"],
        ["--account-id=0"],
        ["--account-id=１２"],
    ):
        with pytest.raises(ValueError):
            account_profile(args)


def test_old_and_new_operation_history(tmp_path):
    import json
    import sqlite3

    client, records, plan, pages = setup_catalog(tmp_path)
    old = dict(plan, id="old", sent=[], pending=1, auto=False)
    with sqlite3.connect(records.path) as db:
        db.execute("CREATE TABLE records (id TEXT PRIMARY KEY,kind TEXT,payload TEXT)")
        db.execute(
            "INSERT INTO records VALUES (?,?,?)", ("old", "catalog", json.dumps(old))
        )
    db.close()
    with pytest.raises(ValueError):
        publish(client, records, records.get("old"), pages, active)
    current = publish(client, records, dict(plan, auto=True), pages, active)
    count, summary = records.summaries(0, 1)
    assert count == 2 and "entries" not in summary[0]
    assert records.get(summary[0]["id"]) == current
    assert records.summaries(1, 1)[1][0]["id"] == "old"
    assert records.auto_catalogs(SOURCE) == [current]


def test_cached_photo_date(tmp_path, monkeypatch):
    from PIL import Image
    from conftest import TARGET
    from tdlib_media_uploader.config import loader
    from tdlib_media_uploader.config.snapshot import snapshot_config
    from tdlib_media_uploader.gui import scanner
    from tdlib_media_uploader.media import image_pipeline

    config = snapshot_config(loader)
    config.IMAGE_SORT_MODE = "taken"
    photos = tmp_path / "photos"
    photos.mkdir()
    path = photos / "a.jpg"
    Image.new("RGB", (20, 20)).save(path)
    reads = []
    original = image_pipeline._taken_time

    def track(*args, **kwargs):
        reads.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(image_pipeline, "_taken_time", track)
    for _ in range(2):
        assert scanner.scan_result(
            "image", config=config, source_root=photos, target=TARGET
        )["plans"]
    assert reads == [path]
    Image.new("RGB", (128, 128)).save(path)
    scanner.scan_result("image", config=config, source_root=photos, target=TARGET)
    assert reads == [path, path]


def test_message_link_lookup_checks_account_and_topic(qt_app, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from tdlib_media_uploader.gui.main_window import MainWindow

    client = Client()
    opened = []

    def lookup(work, success):
        success(work(client, active, None))

    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True
    )
    host = SimpleNamespace(messages_page=SimpleNamespace(_run=lookup, worker=True))
    record = dict(account_id=12, target=SOURCE)
    mid = 2**44
    MainWindow._history_link(host, record, mid, False)
    assert opened == [f"https://t.me/c/1/{mid}"]
    assert client.calls[-1]["in_message_thread"] and not client.calls[-1]["for_album"]
    with pytest.raises(ValueError):
        MainWindow._history_link(host, dict(record, account_id=13), mid, False)
    assert len(opened) == 1


def test_timer_stops_once_at_boundary(qt_app, tmp_path):
    from threading import Event
    from unittest.mock import Mock
    from tdlib_media_uploader.gui.queue_controller import QueueController

    controller = QueueController(
        UploadQueue(tmp_path / "queue.json"), None, lambda: False
    )
    controller.timer.stop()
    schedule = SimpleNamespace(begin=500, end=600, ready=lambda now: False)
    controller.task = SimpleNamespace(schedule=schedule)
    stop = Mock()
    controller.worker = SimpleNamespace(
        request_safe_stop=stop,
        ui=SimpleNamespace(safe_stop_requested=False, cancel_event=Event()),
    )
    controller._tick()
    controller._tick()
    stop.assert_called_once_with()


def test_schedule_dialog_roundtrip(qt_app, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from tdlib_media_uploader.gui.dialogs.schedule import edit_schedule

    monkeypatch.setattr(QDialog, "exec", lambda self: 1)
    value = Schedule(start=1893456000, begin=1320, end=90, priority=-1)
    assert edit_schedule(None, value) == value
