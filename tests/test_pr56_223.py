"""Selective integration of PR 56, including compatibility and interruption tests."""

from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from conftest import task_for
from test_release_222 import video
from test_release_222_transfers import Fake, job, run
from test_ui_refresh_regressions import window as window  # noqa: PLC0414 - pytest fixture

from tdlib_media_uploader.core.filesystem import iter_files, selected_paths, stable_path
from tdlib_media_uploader.gui.dialogs.file_selection import filtered
from tdlib_media_uploader.telegram import forward_plan, transfers
from tdlib_media_uploader.telegram.tdlib_common import TDJsonClient, TDLibError
from tdlib_media_uploader.upload.queue import UploadTask


def test_reversible_file_filter(tmp_path):
    files = [tmp_path / f"{n}.jpg" for n in range(3)]
    for f in files:
        f.write_bytes(b"test")
    token = selected_paths.set((files[0], files[1], files[1]))
    try:
        assert iter_files(tmp_path, [".jpg"]).paths == files[:2]
    finally:
        selected_paths.reset(token)
    assert len(iter_files(tmp_path, [".jpg"]).paths) == 3
    task = task_for(tmp_path, paths=files)
    plan = task.plans[0]
    group = {
        "items": files,
        "album_plans": [
            {
                "key": plan.key,
                "items": files,
                "pending_items": files,
                "caption": {"text": "draft"},
            }
        ],
    }
    result = {
        "plans": (plan,),
        "groups": [group],
        "items": files,
        "source_dir": tmp_path,
        "target": task.target,
    }
    filtered_result = filtered(
        result, {stable_path(files[1])}, lambda x: x, lambda _: 4
    )
    restored = filtered(filtered_result, set(), lambda x: x, lambda _: 4)
    assert restored["groups"][0]["album_plans"][0]["caption"]["text"] == "draft"
    assert restored["plans"] == task.plans
    queued = UploadTask.from_preview("image", filtered_result, SimpleNamespace())
    assert [i.path for i in queued.items] == files[::2]
    assert queued.plans[0].items == queued.plans[0].pending_items


def test_resume_scan(tmp_path):
    path = tmp_path / "jobs.db"
    client = Mock()
    client.request.return_value = {"id": 7}
    service = video(4)
    service["content"] = {"@type": "messageForumTopicCreated"}
    client.request_target_info.side_effect = [
        {"messages": [service, video(3), video(2)]},
        InterruptedError(),
        {"messages": []},
        {"messages": [video(2), video(1)]},
        {"messages": []},
    ]

    def scan():
        return transfers.scan(
            client,
            {"chat_id": -1},
            lambda: False,
            lambda _: None,
            download=False,
            journal=transfers.Journal(path),
            interval=0,
        )

    with pytest.raises(InterruptedError):
        scan()
    client.request.return_value = {"id": 8}
    assert scan() == (8, [])
    client.request.return_value = {"id": 7}
    assert [i["mid"] for i in scan()[1]] == [3, 2, 1]
    assert [
        a.args[0]["from_message_id"] for a in client.request_target_info.call_args_list
    ] == [0, 2, 0, 2, 1]
    with transfers.Journal(path).db() as db:
        assert db.execute("SELECT COUNT(*) FROM scan_items").fetchone()[0] == 0


@pytest.mark.parametrize("partial", [False, True])
def test_regroup(tmp_path, partial):
    client, journal = Fake(tmp_path), transfers.Journal(tmp_path / "jobs.db")
    client.messages = [video(2), video(1)]
    items = [transfers.describe(m) for m in client.messages]
    bundle = forward_plan.regroup(items, 2)
    assert bundle[0]["bundle"] == [1, 2] and "bundle" not in items[0]
    assert all(
        "bundle" not in i
        for i in forward_plan.regroup(
            [dict(i, destination={"chat_id": i["mid"]}) for i in items], 2
        )
    )
    task = job(client, journal, bundle)
    if partial:
        client.responses.append(
            {"messages": [{"chat_id": task["target"]["chat_id"], "id": 201}, None]}
        )
    run(client, journal, task)
    assert [q["@type"] for q in client.sends] == ["sendMessageAlbum"]
    if partial:
        with pytest.raises(ValueError):
            run(client, journal, task)
        assert len(client.sends) == 1


def test_limit_and_qr():
    assert TDLibError(400, "Too Many Requests: retry after 27").retry_after == 27
    assert TDLibError(400, "Invalid recipient").retry_after is None
    fake = Mock()
    fake._safe_stop_before_retry.return_value = False
    fake.ui.auth_bridge.supports_qr = True
    fake.auth_queue = Queue()
    fake._prompt.side_effect = ["qr", "password"]
    for state in [
        "WaitPhoneNumber",
        "WaitOtherDeviceConfirmation",
        "WaitOtherDeviceConfirmation",
        "WaitPassword",
        "Ready",
    ]:
        fake.auth_queue.put(
            {
                "@type": "authorizationState" + state,
                "link": "tg://login?token=" + str(fake.auth_queue.qsize()),
            }
        )
    TDJsonClient.login(fake)
    assert "requestQrCodeAuthentication" in [
        q.args[0]["@type"] for q in fake.request.call_args_list
    ]
    assert fake.ui.auth_bridge.qr_changed.emit.call_args_list == [
        call(""),
        call("tg://login?token=1"),
        call("tg://login?token=2"),
        call(""),
        call(""),
    ]
    assert "tg://login" not in str(fake.ui.warning.call_args_list)


def test_prepend_entities():
    from tdlib_media_uploader.telegram.catalog import caption_change
    from tdlib_media_uploader.telegram.message_history import Group, Media

    raw = video(1)
    raw["content"]["caption"] = {
        "text": "old",
        "entities": [
            {"offset": 0, "length": 3, "type": {"@type": "textEntityTypeBold"}}
        ],
    }
    change, reason = caption_change(
        Group((Media.read(raw),)), {"template": "📺", "policy": "前置"}, 1024
    )
    assert not reason and change.new["text"] == "📺\n\nold"
    assert change.new["entities"][0]["offset"] == 4


def test_qr_cancel_and_mode_switch():
    from PySide6.QtWidgets import QApplication

    from tdlib_media_uploader.gui.dialogs.qr_login import LoginChoice
    from tdlib_media_uploader.gui.dialogs.target_picker import TargetPicker
    from tdlib_media_uploader.gui.events import AuthBridge

    app = QApplication.instance() or QApplication([])
    worker = Mock()
    choice = LoginChoice(None, AuthBridge(), worker)
    choice.show_link("tg://login?token=sample")
    assert not choice.image.pixmap().isNull()
    choice.reject()
    worker.request_stop.assert_called_once()
    session = Mock()
    session.target_client.return_value = None
    picker = TargetPicker(
        session,
        SimpleNamespace(),
        SimpleNamespace(recent_targets=[], pinned_groups=[]),
        lambda: True,
        target_mode="channel",
        allow_switch=True,
    )
    picker.mode_box.setCurrentIndex(picker.mode_box.findData("chat"))
    picker._show_chats([(123, "Test")])
    picker._select(picker.results.item(0))
    assert picker.selection[0] == {
        "target_mode": "chat",
        "chat_id": 123,
        "forum_topic_id": 0,
    }
    picker.deleteLater()
    choice.dispose()
    app.processEvents()


def test_pick_and_restore_in_real_preview(qt_app, tmp_path):
    from conftest import TARGET
    from PIL import Image
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QListWidget

    from tdlib_media_uploader.config import loader
    from tdlib_media_uploader.config.snapshot import snapshot_config
    from tdlib_media_uploader.gui import scanner
    from tdlib_media_uploader.gui.pages.upload import ImagePage, _item_path

    config = snapshot_config(loader)
    config.IMAGE_GROUP_MODE = "month"
    config.IMAGE_ALBUM_SIZE = 3
    root = tmp_path / "source"
    root.mkdir()
    files = [root / f"{i}.jpg" for i in range(3)]
    for path in files:
        Image.new("RGB", (20, 20)).save(path)
    token = selected_paths.set(files[:2])
    try:
        result = scanner.scan_result(
            "image", config=config, source_root=root, target=TARGET
        )
    finally:
        selected_paths.reset(token)
    page = ImagePage()
    page.set_result(result)
    assert page.result["pending_files"] == 2

    def select(check):
        dialog = qt_app.activeModalWidget()
        box = dialog.findChild(QListWidget)
        box.item(0).setCheckState(check)
        dialog.accept()

    for check, count in [(Qt.Unchecked, 1), (Qt.Checked, 2)]:
        QTimer.singleShot(0, lambda value=check: select(value))
        page._select_files()
        task = UploadTask.from_preview("image", page.result, config)
        assert page.result["pending_files"] == len(task.items) == count
        assert len(page.result["items"]) == count
        assert files[2] not in [_item_path(i) for i in page.result["items"]]
    page.deleteLater()


def test_auto_review_only_suggests(qt_app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableWidgetItem

    from tdlib_media_uploader.gui import review
    from tdlib_media_uploader.gui.pages.inflight import InflightPage

    page = InflightPage(load_on_init=False)
    host = Mock(inflight_page=page, _target_editor_open=False)
    host.telegram_session.account_id = 7
    review.install(host)
    page.table.setRowCount(1)
    item = QTableWidgetItem("x")
    item.setData(Qt.UserRole, {"account_id": 7, "album_key": "test"})
    page.table.setItem(0, 0, item)
    page.show()
    review.auto_check(host)
    host.messages_page._run.assert_not_called()
    page.auto_check.setChecked(True)
    review.auto_check(host)
    review.auto_check(host)
    host.messages_page._run.assert_called_once()
    # A failed request never invokes success. Try again after backoff.
    assert page.checked_records is None
    page.retry_at = 0
    review.auto_check(host)
    assert host.messages_page._run.call_count == 2
    callback = host.messages_page._run.call_args.args[1]
    callback([])
    assert page.matches.isVisible()
    review.auto_check(host)
    assert host.messages_page._run.call_count == 2
    host.queue.refresh_reviews.assert_not_called()
    page.close()
    page.deleteLater()


def test_custom_transfer_preview(window, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from test_release_222_transfers import DEFAULT, SOURCE

    owner = window.messages_page
    owner.tabs.setCurrentIndex(4)
    owner.source = SOURCE
    client = Fake(tmp_path)
    monkeypatch.setattr(
        owner, "_run", lambda fn, done: done(fn(client, lambda: False, lambda _: None))
    )
    page = owner.forwards
    page.scan(SOURCE, {"maximum": 1, "interval": 0})
    page.shown[1].setCheckState(0, Qt.Checked)
    assert len(page.selected_items()) == 1
    page.whole.setChecked(True)
    assert len(page.selected_items()) == 2
    page.pace.setCurrentIndex(3)
    page.custom_batch.setValue(7)
    page.custom_delay.setValue(2.5)
    page.bundle.setChecked(True)
    page.target = DEFAULT
    confirm = Mock(return_value=False)
    monkeypatch.setattr(page, "confirm", confirm)
    page.submit()
    opts, items = confirm.call_args.args
    assert opts["batch"] == 7 and opts["interval"] == 2.5
    assert items[0]["bundle"] == [1, 2]
    assert not page.journal.list("forward")


def test_interleaved_destinations(tmp_path):
    c = Fake(tmp_path)
    j = transfers.Journal(tmp_path / "jobs.db")
    c.messages = [video(i) for i in range(1, 5)]
    items = [
        dict(transfers.describe(m), destination={"chat_id": -2 - m["id"] % 2})
        for m in c.messages
    ]
    grouped = forward_plan.regroup(items, 2)
    assert [i["bundle"] for i in grouped] == [[1, 3], [2, 4], [1, 3], [2, 4]]
    assert run(c, j, job(c, j, grouped)) == {"done": 4}
    assert [q["chat_id"] for q in c.sends] == [-3, -2]
    assert all(q["@type"] == "sendMessageAlbum" for q in c.sends)


def test_partial_isolation_and_explicit_retry(tmp_path):
    c = Fake(tmp_path)
    j = transfers.Journal(tmp_path / "jobs.db")
    c.messages = [video(i) for i in range(1, 4)]
    grouped = forward_plan.regroup([transfers.describe(m) for m in c.messages], 2)
    task = job(c, j, grouped)
    c.responses = [{"messages": [{"chat_id": -2, "id": 201}, None]}]
    assert run(c, j, task) == {"done": 2, "failed": 1}
    assert c.sends[1]["message_ids"] == [3]
    retry, count = forward_plan.resume_items(j.rows(task), True)
    assert count == 1 and retry[0]["bundle"] == [2]
    assert run(c, j, dict(task, retry_partial={2})) == {"done": 3}
    assert len(c.sends) == 3 and c.sends[-1]["@type"] == "sendMessage"


def test_late_flood_persists(tmp_path, monkeypatch):
    from tdlib_media_uploader.telegram import message_forward as fw

    c = Fake(tmp_path)
    j = transfers.Journal(tmp_path / "jobs.db")
    c.messages = [video(1), video(2)]
    task = job(c, j)
    c.responses = [
        {
            "messages": [
                {
                    "chat_id": -2,
                    "id": -77,
                    "sending_state": {"@type": "messageSendingStatePending"},
                }
            ]
        }
    ]
    fw.forward(c, j, task, lambda: False, print, timeout=0)
    c.send_events[-2, -77] = {
        "@type": "updateMessageSendFailed",
        "old_message_id": -77,
        "error": {"code": 429, "message": "retry after 60"},
    }
    wait = Mock(side_effect=InterruptedError)
    monkeypatch.setattr(fw, "wait", wait)
    with pytest.raises(InterruptedError):
        run(c, j, task)
    assert wait.call_args.args[0] == 60 and len(c.sends) == 1
    reopened = transfers.Journal(j.path)
    assert 0 < reopened.forward_delay(7) <= 60 and reopened.forward_delay(8) == 0


def test_scan_cancel_on_final_page(tmp_path):
    j = transfers.Journal(tmp_path / "jobs.db")
    c = Fake(tmp_path)
    cancelled = False

    def progress(_):
        nonlocal cancelled
        cancelled = True

    with pytest.raises(InterruptedError):
        transfers.scan(
            c,
            {"chat_id": -1},
            lambda: cancelled,
            progress,
            download=False,
            journal=j,
            interval=1,
        )
    cancelled = False
    transfers.scan(
        c,
        {"chat_id": -1},
        lambda: cancelled,
        progress,
        download=False,
        journal=j,
        interval=0,
    )
    with j.db() as db:
        assert db.execute("SELECT COUNT(*) FROM scan_items").fetchone()[0] == 2
    keys = []
    transfers.scan(
        c,
        {"chat_id": -1},
        lambda: False,
        print,
        download=False,
        journal=j,
        completed_scans=keys,
    )
    assert len(keys) == 1 and len(j.load_scan(keys[0])[1]) == 2


def test_mixed_selection_and_review_after_filter(qt_app, tmp_path, monkeypatch):
    from dataclasses import replace

    from conftest import TARGET
    from PIL import Image

    from tdlib_media_uploader.config import loader
    from tdlib_media_uploader.gui import scanner
    from tdlib_media_uploader.gui.dialogs import file_selection
    from tdlib_media_uploader.gui.pages.upload import MixedPage, _item_path
    from tdlib_media_uploader.i18n import tr
    from tdlib_media_uploader.upload.queue import AlbumOutcome, AlbumStatus, TaskStatus

    root = tmp_path / "mixed"
    (root / "child").mkdir(parents=True)
    files = [root / f"{i}.jpg" for i in range(3)]
    for f in files:
        Image.new("RGB", (20, 20)).save(f)
    token = selected_paths.set(files[:2])
    try:
        result = scanner.scan_result(
            "mixed", config=loader, source_root=root, target=TARGET
        )
    finally:
        selected_paths.reset(token)
    page = MixedPage()
    page.set_result(result)
    page.set_running(True)
    assert not page.filter_button.isEnabled()
    page.set_running(False)
    assert page.filter_button.isEnabled()
    task = UploadTask.from_preview("mixed", page.result, loader)
    assert len(task.items) == 2
    key = task.plans[0].key
    page.sync_task_outcomes(
        replace(
            task,
            status=TaskStatus.NEEDS_REVIEW,
            album_outcomes=(AlbumOutcome(key, AlbumStatus.UNKNOWN, "check"),),
        )
    )
    for omit in ({stable_path(files[1])}, set()):
        monkeypatch.setattr(
            file_selection,
            "select_files",
            lambda p, r, path, omit=omit: filtered(r, omit, _item_path, p._size),
        )
        page._select_files()
        assert page._album_delivery[key] == tr("待核对")
        assert page._file_delivery[stable_path(files[0])] == tr("待核对")
    page.deleteLater()


def test_two_receipts_one_poll(qt_app, tmp_path, pump, monkeypatch):
    from dataclasses import replace
    from threading import Condition

    from test_queue_recovery import payload

    from tdlib_media_uploader.config import paths
    from tdlib_media_uploader.core.models import UploadRunResult
    from tdlib_media_uploader.core.upload_journal import InflightJournal
    from tdlib_media_uploader.gui import review
    from tdlib_media_uploader.gui.queue_controller import QueueController
    from tdlib_media_uploader.media import image_pipeline
    from tdlib_media_uploader.upload.queue import TaskStatus
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    monkeypatch.setattr(image_pipeline, "STATE_DIR", paths.IMAGE_STATE_DIR)
    root = tmp_path
    store = UploadQueue(paths.DATA_DIR / "upload_queue.json")
    journal = InflightJournal()
    client = SimpleNamespace(
        receipt_session="s", send_events={}, send_condition=Condition()
    )
    for i in [1, 2]:
        task = task_for(root / f"job{i}")
        key = f"album{i}"
        task = UploadTask.from_preview(
            "image",
            dict(task.preview(), plans=(replace(task.plans[0], key=key),), groups=[]),
            SimpleNamespace(),
        )
        store.enqueue(task)
        store.set_paused(False)
        task = store.start(store.prepare(task), account=4)
        journal.delivery_context = {
            "account_id": 4,
            "session_id": "s",
            "task_id": task.task_id,
        }
        journal.prepare(
            "image",
            key,
            [payload(task.items[0])],
            attempt_id=f"try{i}",
            target=dict(task.target),
        )
        journal.update(
            "image",
            key,
            "UNKNOWN",
            target=dict(task.target),
            item_results=[
                {
                    "index": 0,
                    "old_message_id": -i,
                    "status": "pending",
                    "message_id": None,
                }
            ],
        )
        store.finish(task, UploadRunResult("UNKNOWN"))
        if i == 1:
            store.recover("isolate", task.task_id)
        chat = task.target["chat_id"]
        client.send_events[chat, -i] = {
            "@type": "updateMessageSendSucceeded",
            "old_message_id": -i,
            "message": {"chat_id": chat, "id": 100 + i},
        }
    queue = QueueController(store, None, lambda: False)

    page = Mock(record_count=2)
    page.isVisible.return_value = False
    session = Mock(account_id=4)
    session.target_client.return_value = client
    h = Mock(
        queue=queue,
        worker=None,
        telegram_session=session,
        inflight_page=page,
        _cache_clear_worker=None,
        messages_page=Mock(worker=None),
    )
    monkeypatch.setattr(review.config_service, "get_config", lambda: None)
    review.poll(h)
    pump(lambda: not queue.recovery_busy)
    assert not client.send_events and not journal.list_unresolved()
    assert [(t.status, len(t.known_confirmed)) for t in store.tasks] == [
        (TaskStatus.INTERRUPTED, 1)
    ] * 2
    queue.timer.stop()
