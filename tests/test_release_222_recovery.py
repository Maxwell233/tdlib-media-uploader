"""PR 55 scenarios on the v2.2.2 engine, with TDLib-shaped responses only."""

from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace
import errno

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QTreeWidget

from test_release_222 import running, video
from test_release_222_transfers import Fake, SOURCE, job, run
from test_ui_refresh_regressions import window as window
from tdlib_media_uploader.core import archive, logging
from tdlib_media_uploader.telegram import (
    download_recovery,
    media_download as dl,
    message_forward as fw,
    transfers,
)
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    monkeypatch.setattr(dl, "wait", Mock())
    client = Fake(tmp_path)
    client.messages = [video(1)]
    journal = transfers.Journal(tmp_path / "jobs.db")
    folder = tmp_path / "out"
    folder.mkdir()
    task = job(client, journal, mode="download", directory=str(folder))
    return client, journal, task


def file_state(path, *, fid=1, uid="u1", amount=4, completed=True):
    return dict(
        id=fid,
        size=4,
        remote=dict(unique_id=uid),
        local=dict(
            is_downloading_completed=completed,
            path=str(path),
            downloaded_size=amount,
            can_be_downloaded=True,
        ),
    )


def intercept(c, handler):
    original = c.request_target_info
    calls = []

    def dispatch(q, cancelled=None):
        calls.append(q)
        if q["@type"] in ("downloadFile", "getFile"):
            return handler(q)
        return original(q, cancelled)

    c.request_target_info = dispatch
    return calls


def test_stall_reconnects_without_trusting_file_length(case, monkeypatch):
    c, j, t = case
    p = c.tmp / "partial"
    p.write_bytes(b"a00d")
    clock = [0]
    monkeypatch.setattr(dl, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(dl, "wait", lambda *a: clock.__setitem__(0, clock[0] + 121))
    requests = []

    def simulate(q):
        if q["@type"] == "downloadFile":
            requests.append(q)
            if len(requests) == 2:
                p.write_bytes(b"abcd")
                return file_state(p)
        partial = file_state(p, amount=2, completed=False)
        partial["local"].update(
            download_offset=0, downloaded_prefix_size=1, is_done=True
        )
        return partial

    calls = intercept(c, simulate)
    assert run(c, j, t) == {"done": 1}
    assert [q["offset"] for q in requests] == [0, 0]
    ops = [q["@type"] for q in calls]
    assert ops.index("cancelDownloadFile") < ops.index(
        "downloadFile", ops.index("downloadFile") + 1
    )
    assert (Path(t["directory"]) / "clip.mp4").read_bytes() == b"abcd"
    assert not list(Path(t["directory"]).glob("*.part"))


def test_exhaustion_bounded_logged_and_manual_resume(case):
    c, j, t = case
    error = ConnectionResetError("sensitive path and caption")
    original = c.request_target_info
    calls = intercept(c, Mock(side_effect=error))
    changes = []
    assert transfers.run(
        c, j, t, running, print, on_status=lambda *args: changes.append(args)
    ) == {"failed": 1}
    assert [q["@type"] for q in calls].count("downloadFile") == 3
    assert [q["@type"] for q in calls].count("cancelDownloadFile") == 3
    assert [(s, n) for _, s, _, n in changes] == [
        ("retry", 1),
        ("retry", 2),
        ("failed", 2),
    ]
    log = logging.APP_LOG_PATH.read_text(encoding="utf-8")
    assert (
        "retries=2" in log and "ConnectionResetError" in log and str(error) not in log
    )
    c.request_target_info = original
    assert run(c, transfers.Journal(j.path), t) == {"done": 1}


@pytest.mark.parametrize(
    "exc",
    [
        PermissionError(),
        FileNotFoundError(),
        OSError(errno.ENOSPC, "full"),
        TDLibError(403, "DENIED"),
        ValueError("changed"),
    ],
)
def test_permanent_failure_never_reconnects(case, exc):
    c, j, t = case
    calls = intercept(c, Mock(side_effect=exc))
    assert run(c, j, t) == {"failed": 1}
    assert sum(q["@type"] == "downloadFile" for q in calls) == 1


def test_cancel_during_retry_keeps_pending(case, monkeypatch):
    c, j, t = case
    stopped = []
    calls = intercept(c, Mock(side_effect=TimeoutError()))
    monkeypatch.setattr(dl, "wait", lambda *a: stopped.append(True))
    assert transfers.run(c, j, t, lambda: bool(stopped), print) == {"pending": 1}
    assert sum(q["@type"] == "downloadFile" for q in calls) == 1


@pytest.mark.parametrize(
    "problem", ["none", "uid", "missing", "size", "source", "account", "id"]
)
def test_changed_file_id_requires_fresh_message_and_uid(case, problem):
    c, j, t = case
    p = c.tmp / "file"
    p.write_bytes(b"abcd")

    def get(q):
        raw = c.messages[0]
        payload = raw["content"]["video"]["video"]
        if problem != "id":
            payload["id"] = 20
        if problem == "uid":
            payload["remote"]["unique_id"] = "other"
        if problem == "size":
            payload["size"] = 8
        if problem == "account":
            c.account = 8
        if problem == "source":
            raw["chat_id"] = -55
        return file_state(p, fid=20, uid="" if problem == "missing" else "u1")

    calls = intercept(c, get)
    ok = problem == "none"
    assert run(c, j, t) == {"done" if ok else "failed": 1}
    assert len(list(Path(t["directory"]).iterdir())) == int(ok)
    if ok:
        assert sum(q["@type"] == "getMessage" for q in calls) == 2


@pytest.mark.parametrize(
    "cache", ["valid", "partial", "missing", "wrong-size", "no-uid"]
)
def test_cache_exact_path_only(case, cache):
    c, j, t = case
    folder = Path(t["directory"])
    (folder / "clip.mp4").write_bytes(b"keep")
    (c.tmp / "clip.mp4").write_bytes(b"fake")
    p = c.tmp / "exact"
    if cache != "missing":
        p.write_bytes(b"real" if cache != "wrong-size" else b"x")
    payload = c.messages[0]["content"]["video"]["video"]
    payload["local"] = dict(
        path=str(p), is_downloading_completed=cache != "partial", is_done=True
    )
    if cache == "no-uid":
        payload["remote"] = {}
        t = job(c, j, mode="download", directory=str(folder))
    assert run(c, j, t) == {"done": 1}
    assert (folder / "clip.mp4").read_bytes() == b"keep"
    assert (folder / "clip_2.mp4").read_bytes() == (
        b"real" if cache == "valid" else bytes([1]) * 4
    )
    assert sum(q["@type"] == "downloadFile" for q in c.calls) == int(cache != "valid")


def test_no_checkpoint_alias_across_chat_account_or_uid(case):
    _, j, t = case
    item = j.rows(t)[0][0]
    assert (
        len(
            {
                transfers.identity(t, item),
                transfers.identity(dict(t, account=99), item),
                transfers.identity(dict(t, source=dict(chat_id=-6)), item),
                transfers.identity(t, dict(item, uid="different")),
            }
        )
        == 4
    )


@pytest.mark.parametrize("scenario", ["event", "quiet", "cancel", "failure"])
def test_update_file_subscription_lifetime(case, scenario, monkeypatch):
    c, j, t = case
    callbacks = []
    c.add_update_callback = callbacks.append
    c.remove_update_callback = callbacks.remove
    path = c.tmp / "event"
    path.write_bytes(b"abcd")
    stop = []
    if scenario == "quiet":
        monkeypatch.setattr(download_recovery.FileUpdates, "next", lambda *a: None)

    def simulate(q):
        if q["@type"] == "getFile":
            return file_state(path)
        assert len(callbacks) == 1
        if scenario == "failure":
            raise PermissionError
        if scenario == "cancel":
            stop.append(True)
        callbacks[0](
            {"@type": "updateFile", "file": file_state(path, fid=25, uid="other")}
        )
        if scenario == "event":
            callbacks[0]({"@type": "updateFile", "file": file_state(path)})
        return file_state(path, amount=1, completed=False)

    calls = intercept(c, simulate)
    result = transfers.run(c, j, t, lambda: bool(stop), print)
    expected = {"failure": "failed", "cancel": "pending"}.get(scenario, "done")
    assert result == {expected: 1}
    assert not callbacks
    assert sum(q["@type"] == "getFile" for q in calls) == int(scenario == "quiet")


def test_fallback_retries_only_download_and_preserves_unknown_send(case):
    c, j, _ = case
    c.restrict()
    c.messages[0]["content"]["video"]["video"]["local"] = dict(can_be_downloaded=True)
    p = c.tmp / "temp"
    p.write_bytes(b"test")
    calls = intercept(
        c, Mock(side_effect=[TDLibError(503, "unavailable"), file_state(p)])
    )
    c.responses = [TimeoutError("no response")]
    t = job(c, j)
    with pytest.raises(TimeoutError):
        run(c, j, t)
    with pytest.raises(ValueError):
        run(c, j, t)
    assert sum(q["@type"] == "downloadFile" for q in calls) == 2
    assert len(c.sends) == 1 and j.rows(t)[0][1] == "unknown"


def test_pending_positive_id_requires_receipt(case):
    c, j, _ = case
    t = job(c, j)
    c.responses = [
        dict(
            messages=[
                dict(
                    id=20,
                    chat_id=-2,
                    sending_state={"@type": "messageSendingStatePending"},
                )
            ]
        )
    ]
    fw.forward(c, j, t, running, print, timeout=0)
    assert j.rows(t)[0][1] == "unknown"
    with pytest.raises(ValueError):
        run(c, j, t)
    c.send_events[-2, 20] = dict(
        old_message_id=20,
        message=dict(chat_id=-2, id=90),
        **{"@type": "updateMessageSendSucceeded"},
    )
    assert run(c, j, t) == {"done": 1}
    assert len(c.sends) == 1


def test_flood_pace_recovers_without_replaying_successes(case, monkeypatch):
    c, j, _ = case
    c.messages = [video(i) for i in range(1, 7)]
    delays = []
    monkeypatch.setattr(fw, "wait", lambda seconds, *a: delays.append(seconds))
    c.responses = [TDLibError(429, "retry after 7", response_received=True)]
    assert run(c, j, job(c, j, interval=0.6)) == {"done": 6}
    assert delays == [7, 1.2, 1.2, 1.2, 0.6, 0.6]
    assert [q["message_ids"] for q in c.sends] == [[1], [1], [2], [3], [4], [5], [6]]


def test_status_by_task_and_message_and_album_dialog(window, tmp_path, monkeypatch):
    owner = window.messages_page
    owner.tabs.setCurrentIndex(3)
    owner.source = SOURCE
    c = Fake(tmp_path)
    monkeypatch.setattr(owner, "_run", lambda fn, done: done(fn(c, running, print)))
    page = owner.downloads
    page.scan(SOURCE, dict(maximum=1))
    assert page.protection.text() and not hasattr(page, "authorized")
    page.select("all")
    page.directory.setText(str(tmp_path))
    page.group.setChecked(False)
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    monkeypatch.setattr(page, "confirm", lambda *a: True)
    base = c.request_target_info

    def dispatch(q, cancelled=None):
        if q["@type"] == "downloadFile" and q["file_id"] == 1:
            raise PermissionError("offline denial")
        return base(q, cancelled)

    c.request_target_info = dispatch
    page.submit()
    token = page.active_task
    QApplication.processEvents()
    assert page.active_task is None
    assert "offline denial" in page.shown[1].toolTip(5)
    assert "offline denial" in page.shown[1].text(5)
    assert "offline denial" not in page.shown[2].toolTip(5)
    assert "1 / 2" in page.shown[2].parent().text(5)
    page.show_progress((token, "status", (2, "failed", "late", 0)))
    assert page.outcomes[2][0] == "done"
    page.groups.extend([[dict(page.results[0], mid=1000 + i)] for i in range(200)])
    page.page.setMaximum(2)
    page.page.setValue(2)
    page.page.setValue(1)
    assert "offline denial" in page.shown[1].toolTip(5)
    page.tree.setCurrentItem(page.shown[1].parent())
    captured = []

    def inspect():
        dialog = QApplication.activeModalWidget()
        table = dialog.findChild(QTreeWidget)
        captured.append(table.topLevelItemCount())
        for n in range(table.topLevelItemCount()):
            row = table.topLevelItem(n)
            if row.text(0) == "1":
                table.setCurrentItem(row)
                captured.append(dialog.findChild(QPlainTextEdit).toPlainText())
                row.setCheckState(0, Qt.Unchecked)
        dialog.accept()

    QTimer.singleShot(0, inspect)
    page.show_details()
    assert captured[0] == 2 and "offline denial" in captured[1]
    assert page.checked == {2}
    page.invalidate()
    page.show_progress((token, "finished", [(2, "done", "old")]))
    assert not page.outcomes and not page.protection.text()


def test_resume_old_rows_and_serialize_shared_media(case):
    c, j, t = case
    c.messages = [video(1), video(2)]
    c.messages[1]["content"]["video"]["video"] = c.messages[0]["content"]["video"][
        "video"
    ].copy()
    old = []
    for message in c.messages:
        item = transfers.describe(message)
        for key in ("sender", "topic", "entities"):
            item.pop(key)
        old.append(item)
    task = j.add(dict(t, authorized_protected=False, concurrent=2), old)
    j.update(task, old[0], "failed", "network interrupted")
    reopened = transfers.Journal(j.path)
    saved = reopened.list("download")[0][0]
    callbacks = []

    def register(callback):
        assert not callbacks
        callbacks.append(callback)

    c.add_update_callback = register
    c.remove_update_callback = callbacks.remove
    p = c.tmp / "shared"
    p.write_bytes(b"abcd")

    def handler(q):
        assert q["@type"] == "downloadFile"
        callbacks[0]({"@type": "updateFile", "file": file_state(p)})
        stale = file_state(p, amount=1, completed=False)
        callbacks[0]({"@type": "updateFile", "file": stale})
        return stale

    intercept(c, handler)
    assert run(c, reopened, saved) == {"done": 2}
    assert not callbacks
    assert [f.read_bytes() for f in Path(t["directory"]).iterdir()] == [
        b"abcd",
        b"abcd",
    ]
    assert run(c, reopened, saved) == {"done": 2}


def test_stall_and_transient_errors_share_one_retry_budget(case, monkeypatch):
    c, j, t = case
    clock = [0]
    monkeypatch.setattr(dl, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(dl, "wait", lambda *a: clock.__setitem__(0, clock[0] + 121))

    def response(q):
        if q["@type"] == "downloadFile" and clock[0]:
            raise TimeoutError("network timeout")
        return file_state(c.tmp / "part", amount=1, completed=False)

    calls = intercept(c, response)
    assert run(c, j, t) == {"failed": 1}
    assert sum(q["@type"] == "downloadFile" for q in calls) == 3


def test_partial_flood_response_slows_next_batch_only(case, monkeypatch):
    c, j, _ = case
    c.messages = [video(1, 77), video(2, 77), video(3)]
    fail = {
        "@type": "messageSendingStateFailed",
        "error": {"code": 429, "message": "retry after 9"},
    }
    c.responses = [
        dict(
            messages=[
                dict(id=201, chat_id=-2),
                dict(id=202, chat_id=-2, sending_state=fail),
            ]
        )
    ]
    waits = []
    monkeypatch.setattr(fw, "wait", lambda seconds, *a: waits.append(seconds))
    assert run(c, j, job(c, j, interval=0.6)) == {"done": 2, "failed": 1}
    assert waits == [9]
    assert [q["message_ids"] for q in c.sends] == [[1, 2], [3]]


@pytest.mark.parametrize(
    "timeout", [TimeoutError(), TDLibError(408, "timeout", response_received=True)]
)
def test_ambiguous_album_timeout_never_replayed(case, timeout):
    c, j, _ = case
    c.messages = [video(1, 77), video(2, 77)]
    task = job(c, j)
    c.responses = [timeout]
    with pytest.raises(type(timeout)):
        run(c, j, task)
    with pytest.raises(ValueError):
        run(c, transfers.Journal(j.path), task)
    assert [q["message_ids"] for q in c.sends] == [[1, 2]]
    assert [s for _, s, _ in j.results(task)] == ["unknown", "unknown"]


def test_retry_refresh_with_new_id_does_not_consume_a_send(case):
    c, j, t = case
    path = c.tmp / "resumed"
    path.write_bytes(b"abcd")

    def handler(q):
        if q["file_id"] == 1:
            c.messages[0]["content"]["video"]["video"]["id"] = 21
            raise ConnectionError
        return file_state(path, fid=21)

    calls = intercept(c, handler)
    assert run(c, j, t) == {"done": 1}
    assert [q["file_id"] for q in calls if q["@type"] == "downloadFile"] == [1, 21]
    assert not c.sends
