"""Regression cases for persisted delivery, configuration and media boundaries."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from conftest import task_for
from tdlib_media_uploader.config import loader, paths
from tdlib_media_uploader.config.snapshot import snapshot_config
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.core.uploader_database import UploaderDatabase
from tdlib_media_uploader.gui import config_service
from tdlib_media_uploader.media import video_pipeline
from tdlib_media_uploader.media.runtime import media_scope
from tdlib_media_uploader.processes import run_cancellable_process
from tdlib_media_uploader.telegram.tdlib_common import TDJsonClient
from tdlib_media_uploader.telegram.targets import TargetRejected
from tdlib_media_uploader.upload.queue_store import UploadQueue
from tdlib_media_uploader.upload.queue_recovery import verify_delivery


def state_for(root):
    return UploadState(
        kind="image",
        source_root=root / "photos",
        target={"target_mode": "channel", "chat_id": -100123},
        state_dir=root / "state",
        database=UploaderDatabase(root / "db"),
    )


@pytest.mark.skipif(os.name == "nt", reason="Windows uses backslash as a separator")
def test_posix_names_do_not_share_completion(tmp_path):
    p = tmp_path / "photos" / "group" / "a.jpg"
    q = tmp_path / "photos" / r"group\a.jpg"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"one")
    q.write_bytes(b"two")
    for path in (p, q):
        os.utime(path, ns=(123456000000000, 123456000000000))
    state = state_for(tmp_path)
    state.mark_album_completed([p], [11])
    assert state.signature(p) != state.signature(q)
    assert not state_for(tmp_path).is_completed(q)


def test_damaged_checkpoint_is_blocked(tmp_path):
    task = task_for(tmp_path / "photos")
    state = state_for(tmp_path)
    state.mark_album_completed([task.items[0].path], [11])
    with state.database.write() as c:
        c.execute("UPDATE checkpoint_items SET metadata='{}'")
    with pytest.raises(RuntimeError, match="断点损坏"):
        state_for(tmp_path)


@pytest.mark.parametrize("wrong_album", [True, False])
def test_invalid_receipt_cannot_confirm(tmp_path, wrong_album):
    task = task_for(tmp_path / "photos")
    db = UploaderDatabase(tmp_path / "db")
    queue = tmp_path / "queue.json"
    UploadQueue(queue, database=db).enqueue(task)
    album = "unrelated" if wrong_album else task.plans[0].key
    path = task.items[0].path if wrong_album else tmp_path / "unrelated.jpg"
    with db.write() as c:
        c.execute(
            "INSERT INTO queue_album_receipts VALUES(?,?,?)", (task.task_id, album, json.dumps([str(path)]))
        )
    reopened = UploadQueue(queue, database=db)
    assert reopened.error and "回执" in reopened.error


def test_recovery_connection_count_independent_of_album_count(tmp_path, runtime_paths, monkeypatch):
    db = UploaderDatabase(tmp_path / "db")
    task = task_for(tmp_path / "photos")
    verify_delivery(task, runtime_paths, database=db)
    connect = Mock(wraps=db._connect)
    monkeypatch.setattr(db, "_connect", connect)
    verify_delivery(task, runtime_paths, database=db)
    baseline = connect.call_count
    connect.reset_mock()
    plans = tuple(replace(task.plans[0], key=str(i)) for i in range(500))
    verify_delivery(replace(task, plans=plans), runtime_paths, database=db)
    assert connect.call_count == baseline


def test_scan_diagnostics_never_become_retry_failures(tmp_path):
    task = replace(task_for(tmp_path / "photos"), scan_errors=("SMB offline",))
    scan = task.preview()["scan_result"]
    assert not scan.errors and scan.warnings == task.scan_errors


def test_config_does_not_rewrite_multiline_literals(tmp_path):
    path = tmp_path / "settings.toml"
    original = '[video]\nnote = """\n[image]\nsort_mode = "name"\n"""\n[image]\nsort_mode = "name"\n'
    path.write_text(original)
    error = config_service.write_config_values({("image", "sort_mode"): "mtime"}, path, lambda: "")
    assert error and path.read_text() == original


def test_reload_exception_restores_config(tmp_path):
    path = tmp_path / "settings.toml"
    original = "[video]\nread_dates = true\n"
    path.write_text(original)
    reload = Mock(side_effect=[RuntimeError("failed"), ""])
    assert config_service.write_config_values({("video", "read_dates"): False}, path, reload)
    assert path.read_text() == original and reload.call_count == 2


@pytest.mark.parametrize("value", [True, 12.3, 2**64])
def test_invalid_id_not_coerced(value):
    with pytest.raises(RuntimeError):
        loader._parse_target({"channel_chat_id": value})


def test_config_boolean_and_directory_guards(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="read_dates"):
        loader._boolean("video.read_dates", "false")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    assert paths.resolve_path("pics") == tmp_path / "pics"
    for path in (paths.CACHE_DIR, paths.CACHE_DIR / "video_processed", paths.CACHE_DIR.parent):
        with pytest.raises(RuntimeError, match="重叠"):
            paths.check_media_source(path)


@pytest.mark.parametrize("retries", [0, 1, 5])
def test_exif_retries_follow_snapshot(monkeypatch, tmp_path, retries):
    proc = Mock(side_effect=OSError("unavailable"))
    monkeypatch.setattr(video_pipeline, "run_cancellable_process", proc)
    monkeypatch.setattr(video_pipeline, "_exiftool_command", lambda: ["dummy"])
    monkeypatch.setattr(video_pipeline, "cancelable_sleep", Mock())
    with media_scope(snapshot_config(loader, overrides={"EXIFTOOL_RETRIES": retries})):
        video_pipeline._exiftool_rows_detailed([tmp_path / "a.mp4"])
    assert proc.call_count == retries + 1


def test_incomplete_json_is_never_used():
    with pytest.raises(subprocess.SubprocessError, match="不完整"):
        run_cancellable_process(
            [sys.executable, "-c", "print('[]'+' '*1000)"],
            capture_output=True,
            text=True,
            max_output_bytes=2,
            require_complete_stdout=True,
        )


def test_unknown_permissions_do_not_signal_success():
    client = SimpleNamespace(
        ui=Mock(),
        ensure_target_chat=lambda i: dict(
            id=i, title="Test", type={"@type": "chatTypeSupergroup", "supergroup_id": 123, "is_channel": True}
        ),
        request_target_info=lambda *a, **kw: {},
    )
    with pytest.raises(TargetRejected):
        TDJsonClient.validate_target(
            client, target={"target_mode": "channel", "chat_id": -1000000000123}, media_kinds=["image"]
        )
    client.ui.target.assert_not_called()


def test_release_requires_all_platforms_and_upstream_hashes(tmp_path):
    root = Path(__file__).resolve().parents[1]
    verify = runpy.run_path(str(root / "tools" / "verify_release.py"))["verify"]
    version = (root / "VERSION").read_text().strip()
    with pytest.raises(ValueError):
        verify(root, "vwrong")
    for suffix in ("windows-x64.zip", "macos-arm64.dmg", "linux-amd64.deb"):
        name = f"TDLib.Media.Uploader-v{version}-{suffix}"
        with pytest.raises(ValueError):
            verify(root, assets=tmp_path)
        (tmp_path / name).write_bytes(b"sample")
        (tmp_path / (name + ".sha256")).write_text(hashlib.sha256(b"sample").hexdigest() + "  " + name)
    (tmp_path / name).write_bytes(b"other")
    with pytest.raises(ValueError, match="校验失败"):
        verify(root, assets=tmp_path)
    (tmp_path / name).write_bytes(b"sample")
    verify(root, assets=tmp_path)
    assert len((tmp_path / "SHA256SUMS").read_text().splitlines()) == 3


def test_staging_startup_setting_and_unresolved_protection(tmp_path, monkeypatch):
    from tdlib_media_uploader.gui import main_window
    from tdlib_media_uploader.media import common, artifact_cache
    from tdlib_media_uploader.core.upload_journal import InflightJournal

    store = SimpleNamespace(tasks=(), error=None)
    config = snapshot_config(
        loader,
        overrides={
            "STAGING_DIR": tmp_path / "managed",
            "STAGING_CLEANUP_DAYS": 2,
            "STAGING_CLEANUP_ON_START": False,
        },
    )
    cleanup = Mock()
    monkeypatch.setattr(common, "cleanup_staging", cleanup)
    monkeypatch.setattr(artifact_cache, "prune_media_artifacts", Mock())
    monkeypatch.setattr(InflightJournal, "list_unresolved", lambda self: [])
    main_window._maintain_startup_cache(config, store)
    cleanup.assert_not_called()
    config.STAGING_CLEANUP_ON_START = True
    main_window._maintain_startup_cache(config, store)
    assert cleanup.call_args.kwargs["max_age_seconds"] == 172800
    monkeypatch.setattr(InflightJournal, "list_unresolved", lambda self: [{}])
    main_window._maintain_startup_cache(config, store)
    cleanup.assert_called_once()


def test_windows_reader_can_temporarily_block_cache_publish(tmp_path, monkeypatch):
    from tdlib_media_uploader.media.artifact_cache import atomic_artifact

    destination = tmp_path / "cache.jpg"
    destination.write_bytes(b"old")
    original = Path.replace
    calls = []

    def replace_once_locked(path, target):
        calls.append(path)
        if len(calls) == 1:
            error = PermissionError("open reader")
            error.winerror = 5
            raise error
        assert target.read_bytes() == b"old"
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace_once_locked)
    with atomic_artifact(destination, suffix=".jpg") as temp:
        temp.write_bytes(b"new")
    assert len(calls) == 2 and not temp.exists()
    assert destination.read_bytes() == b"new"


def test_debian_exiftool_fallback_respects_config_and_user_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(loader, "RESOURCE_DIR", tmp_path / "resources")
    monkeypatch.setattr(sys, "platform", "linux")
    system = Path("/usr/bin/exiftool")
    original = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: path == system or original(path))
    assert loader._resolve_resource_path("tools/exiftool") == system
    assert loader._resolve_resource_path("custom/exiftool") == loader.DATA_DIR / "custom/exiftool"
    assert loader._resolve_resource_path(tmp_path / "custom") == tmp_path / "custom"
    user_copy = loader.DATA_DIR / "tools/exiftool"
    user_copy.parent.mkdir(parents=True)
    user_copy.touch()
    assert loader._resolve_resource_path("tools/exiftool") == user_copy
