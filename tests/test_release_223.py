"""Offline regressions for v2.2.3."""

from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from conftest import TARGET
from PySide6.QtWidgets import QLabel, QSpinBox
from test_release_222_transfers import DEFAULT, SOURCE, Fake, job, run, running, video

from tdlib_media_uploader.core import archive
from tdlib_media_uploader.gui import history_service
from tdlib_media_uploader.gui.automation import Automation
from tdlib_media_uploader.gui.pages.transfers import TransferPage
from tdlib_media_uploader.telegram import forward_plan as fp
from tdlib_media_uploader.telegram import message_forward as fw
from tdlib_media_uploader.telegram import transfers as tr
from tdlib_media_uploader.telegram.targets import TargetDirectory
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


def titled(mid):
    m = video(mid)
    m["content"]["caption"] = {"text": "original", "entities": []}
    return m


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    c = Fake(tmp_path)
    c.protected = False
    c.messages = [titled(2), video(1)]
    return c, tr.Journal(tmp_path / "jobs.db")


@pytest.mark.parametrize("mode", ["forward", "copy"])
def test_batch(setup, mode):
    c, j = setup
    first = job(c, j, [tr.describe(c.messages[1])], mode=mode, batch=5)
    assert run(c, j, first) == dict(done=1)
    second = job(c, j, mode=mode, batch=5)
    for _ in range(2):
        assert run(c, j, second) == dict(done=1, failed=1)
    assert [q["message_ids"] for q in c.sends] == [[1], [2]]


@pytest.mark.parametrize("case", ["direct", "returned", "receipt"])
def test_fallback(setup, case):
    c, j = setup
    c.messages = [titled(2)]
    items = fp.plan([tr.describe(c.messages[0])], DEFAULT, [], {}, {"2": "new"})
    error = {"code": 400, "message": "FILE_REFERENCE_EXPIRED"}
    pending = {"@type": "messageSendingStatePending"}
    failed = {"@type": "messageSendingStateFailed", "error": error}
    c.responses = [
        TDLibError(400, error["message"], response_received=True)
        if case == "direct"
        else dict(
            id=19, chat_id=-2, sending_state=failed if case == "returned" else pending
        )
    ]
    c.send_events[-2, 19] = {
        "@type": "updateMessageSendFailed",
        "old_message_id": 19,
        "error": error,
    }
    t = job(c, j, items)
    assert run(c, j, t) == dict(done=1) and len(c.sends) == 2


def test_caption(setup):
    c, j = setup
    items = fp.plan(
        [tr.describe(c.messages[0])], DEFAULT, [], {}, {"2": "original"}, remove=True
    )
    t = job(c, j, items, mode="copy", remove_caption=True)
    assert run(c, j, t) == dict(done=1)
    assert (
        c.sends[0]["input_message_content"]["copy_options"]["new_caption"]["text"]
        == "original"
    )


def test_download_resume(setup, tmp_path):
    c, j = setup
    folder = tmp_path / "out"
    t = job(c, j, mode="download", concurrent=1, directory=str(folder), skip=True)
    stop = lambda: any(r[1] == "done" for r in j.results(t))
    before = tr.run(c, j, t, stop, lambda _: None)
    files = list(folder.iterdir())
    assert len(files) == 1
    files[0].rename(tmp_path / "moved.mp4")
    after = run(c, j, t)
    assert (
        before == dict(done=1, pending=1)
        and after == dict(done=2)
        and len(list(folder.iterdir())) == 2
    )
    new = job(c, j, mode="download", concurrent=1, directory=str(folder), skip=True)
    assert run(c, j, new) == dict(done=2) and len(list(folder.iterdir())) == 2


@pytest.mark.parametrize("download", [True, False])
def test_select(qt_app, setup, download):
    c, j = setup
    owner = NS(
        records=Mock(get=lambda key: {}),
        status=QLabel(),
        page_number=QSpinBox(),
        source=SOURCE,
        _run=lambda fn, done: done(fn(c, running, lambda _: None)),
    )
    page = TransferPage(owner, download)
    page.scan(SOURCE, dict(maximum=2, interval=0))
    page.select("all")
    assert len(page.checked) == 2
    page.select("empty")
    assert page.checked == {1} and page.go.isEnabled()
    page.deleteLater()


def test_archive():
    ctx = NS(
        window=NS(messages_page=NS(records=Mock(auto_catalogs=lambda t: True))),
        settings={"catalog_delay": 10},
    )
    Automation.catalog(ctx, TARGET, 7)

    def count():
        with archive.database().read() as db:
            return db.execute("SELECT COUNT(*) FROM catalog_jobs").fetchone()[0]

    before = count()
    history_service.save_history([])
    assert (before, count()) == (1, 1)


def test_private():
    calls = []

    def request(q):
        calls.append(q["@type"])
        if q["@type"] == "getChat":
            return {
                "id": q["chat_id"],
                "title": "Demo",
                "type": {
                    "@type": "chatTypePrivate"
                    if q["chat_id"] > 0
                    else "chatTypeBasicGroup"
                },
            }
        return dict(chat_ids=[])

    d = TargetDirectory(request)
    for s in ["123456", "-123456"]:
        calls.clear()
        result = d.chats(s, target_mode="chat")
        assert result == [(int(s), "Demo")] and calls == ["getChat"]


def test_unknown_size(setup, tmp_path, qt_app):
    c, j = setup
    folder = tmp_path / "out"
    c.messages = [video(1)]
    media = c.messages[0]["content"]["video"]["video"]
    media["size"] = 0
    opts = dict(mode="download", concurrent=1, directory=str(folder), skip=True)
    t = job(c, j, **opts)
    assert run(c, j, t) == dict(done=1)
    media["size"] = 4
    t2 = job(c, j, **opts)
    assert run(c, j, t2) == dict(done=1)
    files = list(folder.iterdir())
    assert len(files) == 1
    assert run(c, j, job(c, j, **opts)) == dict(done=1)
    assert len(list(folder.iterdir())) == 1


def test_meter(qt_app):
    from tdlib_media_uploader.telegram.media_download import Progress

    page = TransferPage(NS(records=Mock(get=lambda key: {})), True)
    page.active_task = "active"
    page.matching_task = False
    item = dict(mid=1, size=0)
    meter = Progress(
        [(item, "pending")],
        lambda _: None,
        lambda *a: page.show_progress(("active", "progress", a)),
    )
    meter.last -= 1
    meter.update(item, 1048576, final=False)
    assert page.meter.maximum() == 0
    page.deleteLater()


def test_receipts(setup):
    c, j = setup
    c.messages = [video(i) for i in range(1, 33)]
    for i in range(1, 33):
        c.responses.append(
            dict(
                messages=[
                    dict(
                        id=-i,
                        chat_id=-2,
                        sending_state={"@type": "messageSendingStatePending"},
                    )
                ]
            )
        )
        c.send_events[-2, -i] = {
            "@type": "updateMessageSendSucceeded",
            "old_message_id": -i,
            "message": dict(id=100 + i, chat_id=-2),
        }
    t = job(c, j)
    result = run(c, j, t)
    assert result == dict(done=32) and not c.send_events


def test_late_failure(setup):
    c, j = setup
    c.messages = [video(1)]
    c.responses = [
        dict(
            messages=[
                dict(
                    id=-11,
                    chat_id=-2,
                    sending_state={"@type": "messageSendingStatePending"},
                )
            ]
        )
    ]
    t = job(c, j)
    fw.forward(c, j, t, running, lambda _: None, timeout=0)
    assert j.rows(t)[0][1] == "unknown"
    c.send_events[-2, -11] = {
        "@type": "updateMessageSendFailed",
        "old_message_id": -11,
        "error": dict(code=400, message="FILE_REFERENCE_EXPIRED"),
    }
    first = run(c, j, t)
    count = len(c.sends)
    second = run(c, j, t)
    assert first == dict(done=1) and count == 2 and second == dict(done=1)


def test_busy_history(qt_app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from tdlib_media_uploader.gui.pages.history import HistoryPage

    history_service.save_history([dict(kind="image", confirmed_files=1)])
    page = HistoryPage()
    page.queue = NS()
    page.worker = object()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    assert page.clear_btn.isEnabled()
    page._clear_history()
    assert page.clear_btn.isEnabled() and page._read_error is None
    page.reload_records()
    assert page.clear_btn.isEnabled()
    page.deleteLater()


def test_long_caption(setup, qt_app):
    from tdlib_media_uploader.gui.pages.messages import MessagesPage

    c, j = setup
    c.caption_length_limit = 2048
    owner = MessagesPage(NS())
    owner.source = SOURCE
    owner._run = lambda fn, done: done(fn(c, running, lambda _: None))
    page = owner.forwards
    owner.tabs.setCurrentWidget(page)
    page.scan(SOURCE, dict(maximum=2, interval=0))
    page.target = DEFAULT
    page.checked = {2}
    page.overrides = {"2": "a" * 1500}
    page.method.setCurrentIndex(page.method.findData("copy"))
    page.confirm = Mock(return_value=False)
    page.submit()
    assert page.confirm.called and owner.caption_limit == 2048
    owner.deleteLater()


def test_mixed_permissions(setup):
    c, j = setup
    original = c.request_target_info

    def request(q, cancelled=None):
        answer = original(q, cancelled)
        if q["@type"] == "getMessageProperties" and q["message_id"] == 1:
            return dict(answer, can_be_forwarded=False)
        return answer

    c.request_target_info = request
    t = job(c, j, mode="forward", batch=5)
    result = run(c, j, t)
    assert result == dict(failed=1, done=1) and c.sends[0]["message_ids"] == [2]
