"""Offline release checks. No external chat, NAS or credentials required."""

from dataclasses import replace, asdict
from datetime import datetime
import json
from threading import Event, Condition
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import task_for, TARGET
from test_ui_refresh_regressions import window as window
from tdlib_media_uploader.automation import rules, notify
from tdlib_media_uploader.core import archive
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.gui import history_service
from tdlib_media_uploader.gui.queue_controller import QueueController
from tdlib_media_uploader.gui.workers import UploadWorker, AuthBridge
from tdlib_media_uploader.gui.pages.messages import MessagesPage, actions
from tdlib_media_uploader.gui.pages.history import HistoryPage
from tdlib_media_uploader.gui.archive_dialog import ArchiveDialog
from tdlib_media_uploader.telegram.delivery_tracker import settle_one
from tdlib_media_uploader.upload.queue import TaskStatus, UploadTask
from tdlib_media_uploader.upload.queue_store import UploadQueue
from tdlib_media_uploader.upload.schedule import Schedule
from tdlib_media_uploader.upload.disk_budget import DiskBudget
from tdlib_media_uploader.core.models import UploadRunResult


def test_cancel_exit_releases_real_ready_worker(qt_app, pump, tmp_path):
    store = UploadQueue(tmp_path / "queue.json")
    store.enqueue(task_for(tmp_path / "A"))
    signal = Event()

    def create(task):
        def run(*a, on_ready, **kwargs):
            signal.set()
            return on_ready() or UploadRunResult("COMPLETED")

        w = UploadWorker("image", AuthBridge(), upload_runner=run)
        w.wait_for_scheduler = True
        return w

    q = QueueController(store, create, lambda: True)
    q.timer.stop()
    q.schedule()
    w = q.worker
    try:
        assert signal.wait(3)
        q.confirming_exit = True
        pump(lambda: q.pending_ready is w)
        assert not w.prepared.is_set()
        q.resolve_exit(False)
        pump(lambda: q.worker is None)
        assert store.tasks[0].status == TaskStatus.COMPLETED
    finally:
        if q.worker:
            w.request_safe_stop()
            w.wait(3000)


def test_future_then_failed(tmp_path):
    store = UploadQueue(tmp_path / "queue.json")
    a, b, c = (task_for(tmp_path / k) for k in "ABC")
    store.enqueue(replace(a, schedule=Schedule(start=3000000000)))
    store.enqueue(b)
    store.enqueue(c)
    assert store.next_pending() == b
    store.finish(store.start(store.prepare(b)), UploadRunResult("FAILED"))
    assert store.blocked_reason and str(b.source_root) in store.blocked_reason
    with pytest.raises(ValueError):
        store.set_paused(False)


def test_legacy_and_multiple_windows(tmp_path):
    task = task_for(tmp_path / "media")
    old = task.to_record()
    old["schedule"] = dict(begin=0, end=0, priority=0, start=0)
    assert UploadTask.from_record(old) == task
    s = Schedule(begin=1320, end=120, days=1, extra=((720, 780),), gap=10)
    mon = datetime(2026, 1, 5, 12, 30)
    assert s.ready(mon) and s.ready(mon.replace(day=6, hour=1))
    assert not s.ready(mon.replace(day=6))
    assert s.next_time(mon.replace(hour=14)) == mon.replace(hour=22, minute=0)
    assert UploadTask.from_record(json.loads(json.dumps(replace(task, schedule=s).to_record()))).schedule == s


@pytest.mark.parametrize("sqlite", [False, True])
def test_mixed_guard(tmp_path, sqlite):
    task = task_for(tmp_path / "sub")
    mixed = task_for(tmp_path, kind="mixed", paths=[task.items[0].path])
    assert task.overlaps(mixed)
    assert not replace(task, account_id=1).overlaps(replace(mixed, account_id=2))
    j = InflightJournal(tmp_path / "inflight", database=archive.database() if sqlite else None)
    item = {"path": str(task.items[0].path)}
    j.prepare("image", "a", [item], target=TARGET)
    assert j.unresolved_for_items("mixed", [item], target=TARGET)
    with pytest.raises(RuntimeError):
        j.prepare("mixed", "b", [item], target=TARGET)


def test_history_import_pagination_clear(qt_app):
    path = history_service.HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [dict(kind="image", message=str(i), source_dir="x", account_id=9) for i in range(125)]
    path.write_text(json.dumps(records), encoding="utf-8")
    assert history_service.load_history() == records[-100:]
    assert history_service.load_history() == records[-100:]
    page = HistoryPage()
    dialog = ArchiveDialog(page)
    dialog.mode.setCurrentIndex(1)
    dialog.fields[1].setText("9")
    dialog.search()
    assert len(dialog.rows) == 125
    history_service.save_history([])
    dialog.search()
    assert not dialog.rows
    assert json.loads(path.with_name("history.pre-2.2.1.json").read_text(encoding="utf-8")) == records


def test_late_receipt_same_session_only(tmp_path):
    task = task_for(tmp_path / "images")
    item = task.items[0]
    journal = InflightJournal()
    journal.delivery_context = dict(account_id=4, session_id="s", task_id=task.task_id)
    journal.prepare(
        "image",
        "k",
        [
            dict(
                path=str(item.path),
                source_root=str(task.source_root),
                size=item.snapshot.size,
                mtime_ns=item.snapshot.mtime_ns,
            )
        ],
        attempt_id="try",
        target=TARGET,
    )
    journal.update(
        "image",
        "k",
        "UNKNOWN",
        target=TARGET,
        item_results=[dict(index=0, old_message_id=-7, status="pending", message_id=None)],
    )
    key = TARGET["chat_id"], -7
    event = {
        "@type": "updateMessageSendSucceeded",
        "old_message_id": -7,
        "message": {"chat_id": key[0], "id": 100},
    }
    client = SimpleNamespace(receipt_session="other", send_events={key: event}, send_condition=Condition())
    assert not settle_one(client, 4, journal)
    client.receipt_session = "s"
    assert not settle_one(client, 7, journal)
    assert settle_one(client, 4, journal)[1]
    assert not settle_one(client, 4, journal)
    assert not journal.list_unresolved()
    assert archive.duplicates(replace(task, account_id=4)) == {stable_path(item.path): "sent"}
    assert not archive.duplicates(replace(task, account_id=5))


def test_watch_stability_and_changes(tmp_path):
    task = task_for(tmp_path / "images")
    r = dict(
        kind="image",
        target=TARGET,
        root=str(task.source_root),
        account=88,
        enabled=True,
        minutes=1,
        stable=30,
        limit=500,
        new_only=False,
        schedule=asdict(Schedule()),
    )
    rules.save("one", r)

    def scan(now):
        return rules.scan(
            "one",
            rules.rules()[0][1],
            SimpleNamespace(),
            Event(),
            clock=lambda: now,
            scanner=lambda *a, **k: dict(task.preview(), groups=[]),
        )

    assert scan(100)[0] is None
    assert scan(105)[0] is None
    queued, held = scan(131)
    assert queued.account_id == 88 and not held
    rules.acknowledge("one", queued)
    assert scan(200)[0] is None
    task.items[0].path.write_bytes(b"changed")
    task = task_for(task.source_root, paths=[task.items[0].path])
    assert scan(300) == (None, 1)


def test_shared_disk_and_release(tmp_path, monkeypatch):
    usage = SimpleNamespace(free=1700000, total=1700000)
    monkeypatch.setattr("tdlib_media_uploader.upload.disk_budget.disk_usage", lambda _: usage)
    plan = task_for(tmp_path / "A").plans[0]

    def budget():
        return DiskBudget(None, tmp_path, dict(min_gb=0, min_percent=0), print)

    a, b = budget(), budget()
    assert a.reserve(1, plan)
    try:
        assert not b.reserve(1, plan)
    finally:
        a.release(1)
    assert b.reserve(1, plan)
    b.release(1)


def test_notification_is_private_and_optional(tmp_path, monkeypatch):
    t = replace(task_for(tmp_path / "secret"), status=TaskStatus.COMPLETED, outcome="COMPLETED")
    settings = dict(provider="JSON Webhook", notify="always")
    monkeypatch.delenv("TDLIB_UPLOADER_WEBHOOK", raising=False)
    notify.enqueue(t, set(), {})
    assert notify.deliver(settings) is None
    notify.enqueue(t, {stable_path(t.items[0].path)}, settings)
    assert notify.deliver(settings) is False
    with archive.database().read() as db:
        body, attempts = db.execute("SELECT payload,attempts FROM notification_events").fetchone()
        assert "secret" not in body and json.loads(body)["bytes"] == 8 and attempts == 1


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_catalog_isolation(monkeypatch, order):
    plans = [
        dict(id=k, source=TARGET, target=TARGET, account=7, entries=[], sent=[1], cursor=1) for k in order
    ]
    client = SimpleNamespace(request=lambda q: dict(id=7))
    records = SimpleNamespace(auto_catalogs=lambda t: plans)
    page = SimpleNamespace(
        records=records, status=Mock(), _run=lambda op, cb: cb(op(client, lambda: False, print))
    )
    monkeypatch.setattr(
        actions,
        "incremental",
        lambda c, p, *a, **k: (dict(p, entries=[1], cursor=2), [1, 2] if p["id"] == "A" else [1]),
    )
    published = []
    monkeypatch.setattr(actions, "publish", lambda c, r, p, *a: published.append(p["id"]))
    MessagesPage.after_upload(page, TARGET)
    assert published == ["B"]


def test_async_build_and_lazy_rows(qt_app, pump, tmp_path):
    from tdlib_media_uploader.gui.task_builder import freeze
    from tdlib_media_uploader.gui.pages.task import TaskPage

    original = task_for(tmp_path / "source")
    p = original.plans[0]
    draft = dict(
        original.preview(),
        groups=[],
        plans=tuple(
            replace(
                p,
                key=str(i),
                number=i + 1,
                items=(replace(p.items[0], path=tmp_path / "source" / f"{i}.jpg"),),
                pending_items=(replace(p.items[0], path=tmp_path / "source" / f"{i}.jpg"),),
            )
            for i in range(500)
        ),
    )
    task = UploadTask.from_preview("image", freeze(draft), SimpleNamespace())
    page = TaskPage()
    page.show_queue(SimpleNamespace(tasks=[task], paused=True, error=None, blocked_reason=None))
    assert page.albums.topLevelItemCount() == 500
    assert len(page._album_rows) < 50
    page.albums.setCurrentItem(page.albums.topLevelItem(499))
    assert page._selected_album() == "499"


def test_real_background_enqueue(window, tmp_path, pump, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from tdlib_media_uploader.gui.automation import AutomationDialog
    from tdlib_media_uploader.gui import config_service

    original = task_for(tmp_path / "sources")
    p = original.plans[0]
    draft = dict(
        original.preview(),
        groups=[],
        pending_files=500,
        plans=tuple(
            replace(
                p,
                key=str(i),
                number=i + 1,
                items=(replace(p.items[0], path=tmp_path / "sources" / f"{i}.jpg"),),
                pending_items=(replace(p.items[0], path=tmp_path / "sources" / f"{i}.jpg"),),
            )
            for i in range(500)
        ),
    )
    window.queue.set_paused(True)
    window.image_page.result = draft
    monkeypatch.setattr(config_service, "get_config", lambda: SimpleNamespace())
    monkeypatch.setattr(window.telegram_session, "target_client", lambda c: None)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(str(a[-1])))
    monkeypatch.setattr(QMessageBox, "exec", lambda box: box.defaultButton().click())
    window._start_upload("image")
    pump(lambda: window._target_check_worker is None)
    assert not errors
    assert len(window.queue.store.tasks) == 1
    assert len(window.queue.store.tasks[0].items) == 500
    dialog = AutomationDialog(window.automation)
    dialog.retries.setValue(2)
    dialog.save()
    assert archive.options()["offline_retries"] == 2


def test_history_prune_preserves_inflight(tmp_path):
    j = InflightJournal()
    j.prepare("image", "album", [{"path": "photo.jpg", "size": 1, "mtime_ns": 2}], target=TARGET)
    archive.save_options({"retention": 1})
    history_service.save_history([{"finished_at": "2000-01-01", "kind": "image"}])
    assert not history_service.load_history()
    assert j.unresolved("image", "album", TARGET)


def test_quiet_catalog_advances(monkeypatch):
    plan = dict(id="a", account=7, source=TARGET, target=TARGET, entries=[], sent=[1], cursor=1)
    records = SimpleNamespace(auto_catalogs=lambda t: [plan], save=Mock())
    client = SimpleNamespace(request=lambda q: dict(id=7))
    page = SimpleNamespace(
        records=records, status=Mock(), _run=lambda op, cb: cb(op(client, lambda: False, print))
    )
    monkeypatch.setattr(actions, "incremental", lambda c, p, *a, **k: (dict(p, cursor=9), []))
    MessagesPage.after_upload(page, TARGET)
    assert records.save.call_args.args[1]["cursor"] == 9


def test_old_checkpoints_backfill_once(tmp_path):
    from tdlib_media_uploader.core.upload_state import UploadState

    t = task_for(tmp_path / "library")
    db = archive.database()
    state = UploadState(
        kind="image", source_root=t.source_root, target=TARGET, state_dir=tmp_path / "old", database=db
    )
    state.mark_album_completed([dict(path=t.items[0].path)], [904])
    archive.index_legacy_checkpoints(db)
    archive.index_legacy_checkpoints(db)
    assert archive.duplicates(t) == {stable_path(t.items[0].path): "sent"}
    with db.read() as conn:
        assert conn.execute("SELECT count(*) FROM upload_file_history").fetchone() == (1,)


def test_volume_recovers_and_honors_cancel():
    from tdlib_media_uploader.upload.availability import wait_for_volume

    root = Mock()
    root.is_dir.side_effect = [False, True]
    warning = Mock()
    assert wait_for_volume(root, 3, lambda: False, warning, pause=lambda _: None)
    assert warning.call_count == 1
    assert not wait_for_volume(root, 3, lambda: True, warning, pause=lambda _: None)


def test_no_auto_send_for_baseline(tmp_path):
    task = task_for(tmp_path / "initial")
    rule = dict(
        root=str(task.source_root),
        account=88,
        target=TARGET,
        kind="image",
        enabled=True,
        minutes=1,
        stable=2,
        limit=500,
        new_only=True,
        schedule=asdict(Schedule()),
    )
    rules.save("new", rule)
    for instant in [0, 5, 20]:
        assert rules.scan(
            "new",
            rules.rules()[0][1],
            SimpleNamespace(),
            Event(),
            clock=lambda t=instant: t,
            scanner=lambda *a, **k: dict(task.preview(), groups=[]),
        ) == (None, 0)


def test_cross_account_notification_payload(tmp_path, monkeypatch):
    t = replace(task_for(tmp_path / "media"), status=TaskStatus.COMPLETED, outcome="COMPLETED")
    sent = {stable_path(t.items[0].path)}
    settings = dict(provider="Telegram Bot", notify="always")
    monkeypatch.setenv("TDLIB_UPLOADER_NOTIFY_CHAT", "100")
    monkeypatch.setenv("TDLIB_UPLOADER_WEBHOOK", "https://example.invalid/sendMessage")
    from unittest.mock import MagicMock

    opener = MagicMock()
    reply = opener.open.return_value.__enter__.return_value
    reply.status = 200
    reply.read.return_value = b'{"ok":true}'
    monkeypatch.setattr(notify, "build_opener", lambda *a: opener)
    notify.enqueue(t, sent, settings)
    assert notify.deliver(settings)
    request = opener.open.call_args.args[0]
    assert json.loads(request.data)["chat_id"] == "100"
    assert str(tmp_path).encode() not in request.data
    assert notify.deliver(settings) is None


def test_watch_rule_real_scanner(tmp_path):
    from PIL import Image
    from tdlib_media_uploader.config import loader
    from tdlib_media_uploader.config.snapshot import snapshot_config

    root = tmp_path / "input"
    root.mkdir()
    config = snapshot_config(loader)
    config.SCAN_STABILITY_INTERVAL_LOCAL_SECONDS = 0.0
    rule = dict(
        root=str(root),
        account=88,
        target=TARGET,
        kind="image",
        enabled=True,
        minutes=1,
        stable=5,
        limit=500,
        new_only=True,
        schedule=asdict(Schedule()),
    )
    rules.save("photos", rule)

    def scan(t):
        return rules.scan("photos", rules.rules()[0][1], config, Event(), clock=lambda: t)[0]

    Image.new("RGB", (32, 32), "red").save(root / "baseline.jpg")
    assert scan(0) is None
    Image.new("RGB", (32, 32), "blue").save(root / "later.jpg")
    assert scan(2) is None
    task = scan(8)
    assert [i.path.name for i in task.items] == ["later.jpg"]
    rules.acknowledge("photos", task)
    assert scan(60) is None


def test_window_estimate():
    first = datetime(2026, 1, 5, 9, 30)
    schedule = Schedule(begin=540, end=600, days=1, extra=((570, 660), (840, 900)))
    assert schedule.forecast(7200, first) == (first.replace(hour=14), 2)
    overnight = Schedule(begin=23 * 60, end=60, days=1)
    assert overnight.forecast(5400, first) == (datetime(2026, 1, 6, 0, 30), 1)


@pytest.mark.parametrize("paused", [True, False])
def test_pre221_paused_queue_respected(tmp_path, paused):
    t = task_for(tmp_path / "older")
    raw = t.to_record()
    raw["schedule"] = dict(start=0, begin=60, end=120, priority=1)
    path = tmp_path / "old_queue.json"
    path.write_text(json.dumps(dict(schema_version=1, paused=paused, tasks=[raw])), encoding="utf-8")
    queue = UploadQueue(path)
    assert not queue.error and queue.paused and queue.was_running is not paused
    assert queue.tasks[0].schedule == Schedule(begin=60, end=120, priority=1)
    assert queue.tasks[0].manifest_digest == t.manifest_digest
    assert not UploadQueue(path).was_running


def test_switch_notification_provider(tmp_path, monkeypatch):
    t = replace(task_for(tmp_path / "queue"), status=TaskStatus.COMPLETED, outcome="COMPLETED")
    monkeypatch.delenv("TDLIB_UPLOADER_WEBHOOK", raising=False)
    for service in ("Bark", "JSON Webhook"):
        settings = dict(provider=service, notify="always")
        notify.enqueue(t, set(), settings)
    assert notify.deliver(settings) is False
    with archive.database().read() as db:
        assert db.execute("SELECT kind,attempts FROM notification_events ORDER BY id").fetchall() == [
            ("Bark", 0),
            ("JSON Webhook", 1),
        ]


def test_backup_failure_prevents_partial_import(tmp_path, monkeypatch):
    path = history_service.HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    original = b'[{"kind":"image","account_id":3}]'
    path.write_bytes(original)
    with monkeypatch.context() as m:
        m.setattr(
            "tdlib_media_uploader.core.persistence.atomic_write_text", Mock(side_effect=OSError("disk full"))
        )
        with pytest.raises(OSError):
            history_service.save_history([dict(kind="video")])
        assert path.read_bytes() == original
    assert history_service.load_history() == json.loads(original)
    assert path.with_name("history.pre-2.2.1.json").read_bytes() == original
