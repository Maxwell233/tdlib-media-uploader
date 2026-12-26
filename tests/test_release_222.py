"""Regression coverage for v2.2.2. All Telegram responses and user data are isolated."""

from dataclasses import asdict
from datetime import datetime
from threading import Condition, Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from conftest import TARGET, task_for
from test_ui_refresh_regressions import window as window
from tdlib_media_uploader.automation import rules
from tdlib_media_uploader.core import archive
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.gui import history_service
from tdlib_media_uploader.telegram import (
    catalog,
    local_catalog,
    media_download,
    message_forward,
    transfers,
)
from tdlib_media_uploader.telegram.message_history import Group, Media
from tdlib_media_uploader.telegram.tdlib_common import TDLibError
from tdlib_media_uploader.upload.schedule import Schedule


@pytest.mark.parametrize(
    "zone,month,hour",
    [("Asia/Shanghai", 1, 20), ("America/New_York", 1, 7), ("America/New_York", 7, 8)],
)
def test_quicktime_utc_target_zone(monkeypatch, zone, month, hour):
    from tdlib_media_uploader.media import video_pipeline

    cfg = SimpleNamespace(VIDEO_QUICKTIME_UTC_TARGET_ZONE=zone)
    monkeypatch.setattr(video_pipeline, "pipeline_config", lambda _: cfg)
    utc = datetime(2025, month, 1, 12)
    local = video_pipeline._normalize_media_timezone(utc, True)
    assert local.hour == hour
    assert local.tzinfo.key == zone
    assert video_pipeline._normalize_media_timezone(utc, False) == utc


def running():
    return False


def video(mid, album=0):
    return dict(
        id=mid,
        chat_id=-1,
        date=1710000000,
        media_album_id=album,
        content={
            "@type": "messageVideo",
            "video": dict(
                file_name="clip.mp4",
                video=dict(id=mid, size=4, remote=dict(unique_id=f"u{mid}")),
            ),
        },
    )


class Client:
    account = 7
    receipt_session = "session"

    def __init__(self, tmp):
        self.tmp = tmp
        self.props = dict(
            can_be_saved=True,
            can_be_forwarded=True,
            can_be_copied=True,
            can_get_link=True,
        )
        self.messages = [video(2, 77), video(1, 77)]
        self.calls = []
        self.send_events = {}
        self.send_condition = Condition()
        self.reply = Mock(
            return_value=dict(
                messages=[dict(id=101, chat_id=-2), dict(id=102, chat_id=-2)]
            )
        )

    def request_target_info(self, q, cancelled=None):
        self.calls.append(q)
        kind = q["@type"]
        if kind == "getMe":
            return dict(id=self.account)
        if kind == "getChat":
            return dict(id=q["chat_id"], has_protected_content=False)
        if kind == "getMessage":
            return next(m for m in self.messages if m["id"] == q["message_id"])
        if kind == "getMessageLink":
            return dict(link="https://t.me/c/1/1")
        if kind == "getMessageProperties":
            return self.props
        if kind == "getChatHistory":
            return dict(messages=self.messages)
        if kind == "cancelDownloadFile":
            return {}
        if kind == "downloadFile":
            f = q["file_id"]
            p = self.tmp / f"cache{f}"
            p.write_bytes(bytes([f]) * 4)
            return dict(
                id=f,
                remote=dict(unique_id=f"u{f}"),
                local=dict(
                    path=str(p), is_downloading_completed=True, downloaded_size=4
                ),
            )
        if kind == "forwardMessages":
            return self.reply(q)
        raise AssertionError(q)

    request = request_target_info


def setup_job(tmp_path, mode="download"):
    c = Client(tmp_path)
    j = transfers.Journal(tmp_path / "transfers.db")
    options = dict(account=7, source=dict(chat_id=-1), mode=mode, interval=0)
    if mode == "download":
        options["directory"] = str(tmp_path / "out")
    else:
        options.update(target=dict(chat_id=-2), remove_caption=True)
    job = j.add(options, [transfers.describe(m) for m in c.messages])
    return c, j, job


def test_parallel_collision_and_verified_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    c, j, job = setup_job(tmp_path)
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "clip.mp4").write_bytes(b"keep")
    tick = Mock()
    assert transfers.run(c, j, job, running, print, on_progress=tick) == {"done": 2}
    assert tick.call_args.args[:2] == (8, 8)
    assert {p.read_bytes() for p in folder.iterdir()} == {
        b"keep",
        bytes([1]) * 4,
        bytes([2]) * 4,
    }
    c.calls.clear()
    rows = [row[0] for row in j.rows(job)]
    assert transfers.run(c, j, j.add(job, rows), running, print) == {"done": 2}
    assert not any(q["@type"] == "downloadFile" for q in c.calls)
    (folder / "clip_2.mp4").write_bytes(b"diff")
    assert transfers.run(c, j, j.add(job, rows), running, print) == {"done": 2}
    assert len(list(folder.iterdir())) == 4


def test_restricted_and_disk_full_then_resume(tmp_path, monkeypatch):
    c, j, job = setup_job(tmp_path)
    c.props["can_be_saved"] = False
    assert transfers.run(c, j, job, running, print) == {"failed": 2}
    c.props["can_be_saved"] = True
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=10**10))
    assert transfers.run(c, j, job, running, print) == {"failed": 2}
    assert not any(q["@type"] == "downloadFile" for q in c.calls)
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    assert transfers.run(c, transfers.Journal(j.path), job, running, print) == {
        "done": 2
    }


def test_download_cancel_and_stale_identity(tmp_path):
    c, j, job = setup_job(tmp_path)
    assert transfers.run(c, j, job, lambda: True, print) == {"pending": 2}
    info = dict(file_id=1, uid="different", size=4)
    with pytest.raises(ValueError):
        media_download.fetch(c, info, running, print, print)
    assert c.calls[-1]["@type"] == "cancelDownloadFile"


def test_album_boundaries(tmp_path):
    c = Client(tmp_path)
    c.messages = [video(3, 77), video(2, 77), video(1)]
    for single, size in [(False, 2), (True, 1)]:
        account, rows = transfers.scan(
            c,
            dict(chat_id=-1),
            running,
            print,
            download=True,
            maximum=1,
            single=single,
            interval=0,
        )
        assert account == 7 and len(rows) == size


def test_forward_order_permission_copy_and_duplicate(tmp_path):
    c, j, job = setup_job(tmp_path, "auto")
    c.props["can_be_forwarded"] = False
    assert transfers.run(c, j, job, running, print) == {"done": 2}
    query = c.reply.call_args.args[0]
    assert (
        query["message_ids"] == [1, 2]
        and query["send_copy"]
        and query["remove_caption"]
    )
    second = j.add(job, [r[0] for r in j.rows(job)])
    assert transfers.run(c, j, second, running, print) == {"failed": 2}
    c.reply.assert_called_once()


def test_forward_unknown_restart(tmp_path):
    c, j, job = setup_job(tmp_path, "forward")
    c.reply.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        transfers.run(c, j, job, running, print)
    j = transfers.Journal(j.path)
    assert {r[1] for r in j.rows(job)} == {"unknown"}
    with pytest.raises(ValueError):
        transfers.run(c, j, job, running, print)
    c.reply.assert_called_once()


def test_forward_late_and_partial(tmp_path):
    c, j, job = setup_job(tmp_path, "forward")
    c.reply.return_value = dict(
        messages=[
            dict(
                id=-55,
                chat_id=-2,
                sending_state={"@type": "messageSendingStatePending"},
            ),
            None,
        ]
    )
    message_forward.forward(c, j, job, running, print, timeout=0)
    assert [r[1] for r in j.rows(job)] == ["unknown", "failed"]
    c.send_events[-2, -55] = {
        "@type": "updateMessageSendSucceeded",
        "old_message_id": -55,
        "message": dict(id=110, chat_id=-2),
    }
    c.reply.return_value = dict(messages=[dict(id=111, chat_id=-2)])
    assert transfers.run(c, j, job, running, print) == {"done": 2}
    assert c.reply.call_args.args[0]["message_ids"] == [2]
    assert [r[3] for r in j.rows(job)] == [110, 111]


def test_flood_retry_is_bounded(tmp_path, monkeypatch):
    c, j, job = setup_job(tmp_path, "forward")
    c.reply.side_effect = TDLibError(429, "retry after 5", response_received=True)
    waits = []
    monkeypatch.setattr(message_forward, "wait", lambda s, *a: waits.append(s))
    with pytest.raises(TDLibError):
        transfers.run(c, j, job, running, print)
    assert len(waits) == 3 and min(waits) >= 5
    assert {r[1] for r in j.rows(job)} == {"failed"}


def test_forward_account_and_chat_change(tmp_path):
    c, j, job = setup_job(tmp_path, "forward")
    c.account = 55
    with pytest.raises(ValueError):
        transfers.run(c, j, job, running, print)
    c.account = 7
    c.messages[0]["chat_id"] = -55
    assert transfers.run(c, j, job, running, print) == {"failed": 2}
    c.reply.assert_not_called()


def test_local_catalog_and_offsets(tmp_path):
    with archive.database().write() as db:
        for i in [1, 2, 3]:
            db.execute(
                "INSERT INTO upload_file_history VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(i),
                    0,
                    7 if i < 3 else 8,
                    -1,
                    0,
                    f"A/B/{i}.mp4",
                    4,
                    1,
                    i,
                    "2026-03-01T12:00:00+00:00",
                    "task",
                    "album",
                ),
            )
    assert len(local_catalog.sources()) == 2
    assert len(local_catalog.groups((7, -1, 0), "folder")) == 1
    groups = local_catalog.groups((7, -1, 0), "album")
    rows = local_catalog.resolve(
        Client(tmp_path),
        dict(account=7),
        [(g, "🎬" + g.title) for g in groups],
        running,
        print,
    )
    opts = dict(
        group="单条消息",
        descending=False,
        heading="📽",
        template="{title}",
        columns=2,
        show_count=True,
    )
    (page,) = catalog.pages_for(rows, opts, 100)
    assert page["text"] == "📽\n🎬1 ×1 ｜ 🎬2 ×1"
    assert (
        page["entities"][1]["offset"] == len("📽\n🎬1 ×1 ｜ ".encode("utf-16-le")) // 2
    )
    assert len(catalog.pages_for(rows, opts, 12)) == 2


def test_prefix_style_append():
    raw = video(1)
    raw["content"]["caption"] = dict(text="原标题", entities=[])
    change, reason = catalog.caption_change(
        Group((Media.read(raw),)),
        dict(
            template="{first_filename}",
            policy="追加",
            prefix="📺",
            start=7,
            CAPTION_GROUP_TITLE_STYLES=["bold"],
        ),
        1024,
        3,
    )
    assert not reason and change.new["text"] == "原标题\n\n📺 10\nclip"
    assert change.new["entities"][0]["offset"] == 5


def test_history_clear_releases_completed_checkpoints(tmp_path):
    task = task_for(tmp_path / "input")

    def reopen():
        return UploadState(
            kind="image",
            source_root=task.source_root,
            target=TARGET,
            state_dir=tmp_path / "state",
            database=archive.database(),
        )

    item = dict(path=task.items[0].path)
    reopen().mark_album_completed([item], [123])
    archive.index_legacy_checkpoints(archive.database())
    assert reopen().is_completed(item) and archive.duplicates(task)
    history_service.save_history([])
    assert not reopen().is_completed(item) and not archive.duplicates(task)


def test_damaged_history_mirror(tmp_path):
    history_service.save_history([dict(title="one")])
    history_service.HISTORY_PATH.write_text("{", encoding="utf-8")
    history_service.save_history([dict(title="two")])
    assert len(history_service.load_history()) == 2
    assert history_service.HISTORY_PATH.read_text() == "{"


def test_schedule_equal_times_do_not_expand_window():
    assert not Schedule(begin=90, end=120, extra=((0, 0),)).ready(
        datetime(2026, 1, 1, 13)
    )
    assert not Schedule(days=1, extra=((1320, 180),)).ready(datetime(2026, 1, 6, 1))


def test_watch_disappears(tmp_path):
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
        new_only=False,
        schedule=asdict(Schedule()),
    )
    rules.save("new", rule)
    for t, present in [(0, True), (5, False), (8, True)]:
        preview = task.preview()
        if not present:
            preview["plans"] = []
        assert not rules.scan(
            "new",
            rules.rules()[0][1],
            SimpleNamespace(),
            Event(),
            clock=lambda t=t: t,
            scanner=lambda *a, preview=preview, **k: preview,
        )[0]


def test_transfer_ui_invalidates_old_scan(window, monkeypatch, tmp_path):
    page = window.messages_page
    page.tabs.setCurrentIndex(4)
    page.source = dict(chat_id=-1)
    c = Client(tmp_path)
    monkeypatch.setattr(page, "_run", lambda fn, done: done(fn(c, running, print)))
    page.forwards.scan(page.source, dict(maximum=1))
    page.forwards.select("all")
    assert page.forwards.go.isEnabled() and len(page.forwards.checked) == 2
    page._clear_source()
    assert not page.forwards.go.isEnabled() and not page.forwards.checked
    page._save_settings()
    page._load_settings(page.records.get("settings"))


def test_metadata_dialog_async(qt_app, pump):
    from tdlib_media_uploader.gui.dialogs.metadata_dialog import MetadataDialog

    dlg = MetadataDialog(
        path="sample",
        reader=lambda path: dict(path=path, summary=[], entries=[], error=None),
    )
    pump(lambda: dlg._worker is None)
    assert dlg._result["path"] == "sample"
    dlg.reject()


def test_partial_receipt_cross_mode(tmp_path):
    from tdlib_media_uploader.core.upload_journal import InflightJournal
    from tdlib_media_uploader.upload.reconciliation import ReconciliationService
    from tdlib_media_uploader.upload.operations import _item_payload

    folder = tmp_path / "pictures"
    folder.mkdir()
    images = [folder / "1.jpg", folder / "2.jpg"]
    for path in images:
        path.write_bytes(b"123")
    task = task_for(folder, paths=images)
    journal = InflightJournal()
    journal.delivery_context = dict(
        account_id=88, session_id="ABC", task_id=task.task_id
    )
    journal.prepare(
        "image",
        "k",
        [_item_payload(i) for i in task.items],
        attempt_id="X",
        target=TARGET,
    )
    journal.update(
        "image",
        "k",
        "UNKNOWN",
        target=TARGET,
        succeeded_ids=[110],
        pending_ids=[-5],
        item_results=[
            dict(index=0, old_message_id=-4, status="succeeded", message_id=110),
            dict(index=1, old_message_id=-5, status="pending", message_id=None),
        ],
    )
    ReconciliationService(journal).reconcile_inflight(
        "k", kind="image", sent=False, target=TARGET
    )
    assert archive.duplicates(task_for(folder, kind="mixed", paths=images[:1]))
    with archive.database().read() as db:
        assert db.execute("SELECT member,mid FROM upload_file_history").fetchall() == [
            (0, 110)
        ]


def test_watch_enqueue_atomic_and_removed(tmp_path, monkeypatch):
    from tdlib_media_uploader.upload.queue_store import UploadQueue
    from tdlib_media_uploader.core.filesystem import stable_path

    db = archive.database()
    store = UploadQueue(tmp_path / "queue.json", database=db)
    task = task_for(tmp_path / "source")
    item = task.items[0]
    rules.save("rule", dict(root=str(task.source_root), account=88, target=TARGET))
    with db.write() as conn:
        conn.execute(
            "INSERT INTO watch_file_snapshots VALUES(?,?,?,?,?,?)",
            (
                "rule",
                stable_path(item.path),
                item.snapshot.size,
                item.snapshot.mtime_ns,
                0,
                "waiting",
            ),
        )
    with monkeypatch.context() as m:
        m.setattr(rules, "acknowledge_in", Mock(side_effect=RuntimeError("busy")))
        with pytest.raises(RuntimeError):
            store.enqueue(task, watch_rule="rule")
        assert not store.tasks
    store.enqueue(task, watch_rule="rule")
    store.remove(task.task_id)
    with db.read() as conn:
        assert conn.execute("SELECT state FROM watch_file_snapshots").fetchone() == (
            "removed",
        )


def test_freeze_filters_credentials():
    from tdlib_media_uploader.config import loader

    snapshot = rules.freeze_settings(loader)
    assert "API_ID" not in snapshot and "API_HASH" not in snapshot
    assert "VIDEO_GENERATE_THUMBNAIL" in snapshot


def test_export_cancel_keeps_old_file(tmp_path):
    from tdlib_media_uploader.gui.archive_dialog import export_rows

    file = tmp_path / "history.csv"
    file.write_text("before")
    export_rows(file, ("SELECT 1", ()), ["n"], lambda: True)
    assert file.read_text() == "before"
    export_rows(file, ("SELECT '=A1'", ()), ["n"], running)
    assert "'=A1" in file.read_text(encoding="utf-8-sig")


def test_offline_after_last_retry(tmp_path):
    from tdlib_media_uploader.upload.availability import wait_for_volume

    with pytest.raises(FileNotFoundError):
        wait_for_volume(tmp_path / "offline", 1, running, print, pause=lambda _: None)


def test_discovery_uses_outgoing_text_url_only(tmp_path):
    from tdlib_media_uploader.telegram.rich_text import formatted, entity

    c = Client(tmp_path)
    c.messages = [
        dict(
            id=i,
            chat_id=-1,
            is_outgoing=i != 2,
            content={
                "@type": "messageText",
                "text": formatted(
                    "索引",
                    [entity("TextUrl", 0, 2, url="https://t.me/c/1/1")]
                    if i != 1
                    else [],
                ),
            },
        )
        for i in (3, 2, 1)
    ]
    assert [
        r["id"] for r in local_catalog.discover(c, dict(chat_id=-1), running, print)
    ] == [3]


def test_slow_download_continues_while_moving(tmp_path, monkeypatch):
    clock = [0]
    monkeypatch.setattr(
        media_download, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(
        media_download, "wait", lambda *a: clock.__setitem__(0, clock[0] + 90)
    )
    path = tmp_path / "file"
    path.write_bytes(b"abcdefgh")

    def response(*a, **kw):
        n = clock[0] // 90
        return dict(
            id=1,
            local=dict(
                downloaded_size=n, is_downloading_completed=n >= 8, path=str(path)
            ),
        )

    c = SimpleNamespace(request_target_info=response)
    assert (
        media_download.fetch(c, dict(file_id=1, size=8, uid=""), running, print, print)
        == path
    )
    assert clock[0] > 600


def test_single_frame_thumbnail_cache(tmp_path, monkeypatch):
    from pathlib import Path
    from tdlib_media_uploader.media import video_pipeline as video
    from tdlib_media_uploader.processes.media_tools import find_ffmpeg

    monkeypatch.setattr(video, "THUMB_CACHE_DIR", tmp_path)
    monkeypatch.setattr(video, "_FFMPEG_OVERRIDE", find_ffmpeg())
    path = Path(__file__).parent / "fixtures" / "remux_h264_aac.mp4"
    jpg, w, h = video.build_thumbnail(path, timestamp_seconds=0, duration=1)
    assert jpg.is_file() and w > 0 and h > 0
    monkeypatch.setattr(video, "run_cancellable_process", Mock(side_effect=AssertionError))
    assert video.build_thumbnail(path, timestamp_seconds=0, duration=1) == (jpg, w, h)


def test_bounded_row_cache():
    from tdlib_media_uploader.gui.album_view import Rows

    rows = Rows()
    rows.reset(
        [SimpleNamespace(key=str(i)) for i in range(5000)], lambda plan: plan.key
    )
    for i in range(5000):
        assert rows[str(i)] == str(i)
    assert len(rows) <= 1024 and rows["0"] == "0"
