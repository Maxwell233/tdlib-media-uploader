import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pytest

from conftest import task_for
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.models import BatchStatus, UploadBatchResult, UploadRunResult
from tdlib_media_uploader.core.upload_journal import CONFIRMED, CORRUPT, InflightJournal
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.core.uploader_database import UploaderDatabase, encode_record
from tdlib_media_uploader.gui import cache_service
from tdlib_media_uploader.upload.queue import TaskStatus, UploadTask
from tdlib_media_uploader.upload.queue_store import UploadQueue


class DatabaseStorageTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.state_dir = self.root / "state" / "image"
        self.journal_dir = self.root / "upload_inflight"
        self.item = {"path": self.source / "example.jpg", "size": 11, "mtime_ns": 1234}
        self.target = {"target_mode": "channel", "channel_chat_id": -1001}

    def checkpoint(self, **kwargs):
        return UploadState(kind="image", source_root=self.source, state_dir=self.state_dir, target=self.target, **kwargs)

    def test_import_paths_once_and_preserve_the_old_files(self):
        state = self.checkpoint()
        state.mark_album_completed([self.item], [456])
        legacy_file = state.path.parent.parent / state.path.name
        state.path.rename(legacy_file)
        legacy_state = legacy_file.read_bytes()
        journal = InflightJournal(self.journal_dir)
        journal.prepare("image", "album", [self.item], target=self.target)
        journal.submitted("image", "album", [123], target=self.target)
        journal.unknown("image", "album", "connection lost", target=self.target)
        old_journal = journal.path_for("image", "album", self.target)
        old_journal_bytes = old_journal.read_bytes()
        (self.journal_dir / "corrupt.json").write_text("invalid", encoding="utf-8")
        queue_path = self.root / "upload_queue.json"
        queue_path.write_text(json.dumps({"schema_version": 1, "tasks": [], "paused": False}), encoding="utf-8")

        database = UploaderDatabase(self.root / "uploader.db")
        self.assertTrue(self.checkpoint(database=database).is_completed(self.item))
        migrated = InflightJournal(self.journal_dir, database=database)
        self.assertEqual(migrated.unresolved("image", "album", self.target)["status"], "UNKNOWN")
        self.assertEqual(migrated.unresolved("image", "other", self.target)["status"], CORRUPT)
        migrated.mark_not_sent("image", "album", target=self.target)
        self.assertTrue(UploadQueue(queue_path, database=database).paused)

        reopened = UploaderDatabase(self.root / "uploader.db")
        self.assertTrue(self.checkpoint(database=reopened).is_completed(self.item))
        self.assertEqual([rec["status"] for rec in
                          InflightJournal(self.journal_dir, database=reopened).list_unresolved()], [CORRUPT])
        self.assertEqual(legacy_file.read_bytes(), legacy_state)
        self.assertEqual(old_journal.read_bytes(), old_journal_bytes)
        self.assertFalse(json.loads(queue_path.read_text(encoding="utf-8"))["paused"])
        with reopened.read() as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_migrate_old_sqlite_queue_and_write_only_changed_state(self):
        path = self.root / "upload_queue.json"
        database = UploaderDatabase(self.root / "uploader.db")
        queue_key = database.key(path)
        first = task_for(self.root / "first", caption="保存的标题")
        second = task_for(self.root / "second")
        old_header = encode_record(UploadQueue._record((first, second), paused=True))
        confirmed = stable_path(first.items[0].path)
        with database.write() as connection:
            connection.execute("INSERT INTO upload_queues VALUES (?, ?)", (queue_key, old_header))
            connection.execute("INSERT INTO queue_album_receipts VALUES (?, ?, ?)",
                               (first.task_id, first.plans[0].key, encode_record([confirmed])))
            connection.execute(
                "CREATE TRIGGER fail_queue_migration BEFORE INSERT ON upload_queue_task_states "
                "BEGIN SELECT RAISE(ABORT, 'disk write failed'); END"
            )
        failed = UploadQueue(path, database=database)
        self.assertIn("disk write failed", failed.error)
        with database.write() as connection:
            self.assertEqual(connection.execute("SELECT metadata FROM upload_queues").fetchone()[0], old_header)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM upload_queue_tasks").fetchone()[0], 0)
            connection.execute("DROP TRIGGER fail_queue_migration")

        store = UploadQueue(path, database=database)
        self.assertIsNone(store.error)
        self.assertEqual(store.tasks, (replace(first, confirmed_paths=(confirmed,)), second))
        with patch.object(UploadTask, "manifest_record", side_effect=AssertionError("rewrote manifest")):
            with patch.object(UploadTask, "state_record", side_effect=AssertionError("rewrote task state")):
                store.move_to_top(second.task_id)
                store.set_paused(False)
            running = store.start(store.prepare(store.tasks[0]))
        reopened = UploadQueue(path, recover=lambda task: replace(task, status=TaskStatus.INTERRUPTED),
                               database=database)
        self.assertIsNone(reopened.error)
        self.assertTrue(reopened.paused)
        self.assertEqual(reopened.tasks, (replace(running, status=TaskStatus.INTERRUPTED), store.tasks[1]))

    def test_failed_receipt_rolls_back_checkpoint_and_keeps_confirmed_protection(self):
        database = UploaderDatabase(self.root / "uploader.db")
        state = self.checkpoint(database=database)
        journal = InflightJournal(self.journal_dir, database=database)
        journal.prepare("image", "album", [self.item], target=self.target)
        journal.submitted("image", "album", [123], target=self.target)
        journal.mark_confirmed("image", "album", [456], target=self.target)

        def finalize():
            return journal.complete_album(state, [self.item], [456], kind="image", album_key="album",
                                          target=self.target, queue_task_id="task")

        with patch.object(journal, "_save_queue_receipt", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                finalize()
        self.assertFalse(state.is_completed(self.item))
        self.assertFalse(self.checkpoint(database=database).is_completed(self.item))
        self.assertEqual(journal.unresolved("image", "album", self.target)["status"], CONFIRMED)
        self.assertTrue(finalize())
        self.assertTrue(state.is_completed(self.item))
        self.assertTrue(self.checkpoint(database=database).is_completed(self.item))
        self.assertIsNone(journal.unresolved("image", "album", self.target))
        with database.read() as connection:
            receipt = connection.execute("SELECT paths FROM queue_album_receipts").fetchone()
        self.assertEqual(json.loads(receipt[0]), [stable_path(self.item["path"])])

    def test_cache_reset_clears_checkpoint_rows_without_reviving_backup_or_losing_unknown(self):
        database = UploaderDatabase(self.root / "uploader.db")
        legacy = self.checkpoint()
        legacy.mark_album_completed([self.item], [12])
        backup = legacy.path.read_bytes()
        self.assertTrue(self.checkpoint(database=database).is_completed(self.item))
        journal = InflightJournal(self.journal_dir, database=database)
        journal.prepare("image", "album", [self.item], target=self.target)
        journal.unknown("image", "album", "timeout", target=self.target)
        with database.write() as connection:
            connection.execute("INSERT INTO media_metadata_cache VALUES ('test', 1, 2, 'probe', '{}')")
        targets = {
            "image_state": ("Images", self.state_dir),
            "media_metadata": ("Metadata", database.path),
            "upload_inflight": ("Journal", self.journal_dir),
        }
        with patch.object(cache_service, "DATA_DIR", self.root), patch.object(cache_service, "CACHE_TARGETS", targets):
            removed, errors = cache_service.clear_cache(tuple(targets), targets)
        self.assertEqual((removed, errors), (["Images", "Metadata"], []))
        self.assertEqual(journal.unresolved("image", "album", self.target)["status"], "UNKNOWN")
        self.assertFalse(self.checkpoint(database=database).is_completed(self.item))
        self.assertEqual(legacy.path.read_bytes(), backup)
        with database.read() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM media_metadata_cache").fetchone()[0], 0)

    def test_restarted_queue_observes_unknown_and_rechecks_the_same_sqlite_transfer(self):
        task = task_for(self.root / "media")
        database = UploaderDatabase(self.root / "uploader.db")
        paths = SimpleNamespace(IMAGE_STATE_DIR=self.state_dir, UPLOAD_INFLIGHT_DIR=self.journal_dir)
        store_path = self.root / "upload_queue.json"
        store = UploadQueue(store_path, runtime_paths=paths, database=database)
        store.enqueue(task)
        store.start(store.prepare(task))
        journal = InflightJournal(self.journal_dir, database=database)
        plan = task.plans[0]
        target = dict(task.target)
        items = [{"path": item.path, "size": item.snapshot.size, "mtime_ns": item.snapshot.mtime_ns}
                 for item in plan.items]
        journal.prepare(task.kind, plan.key, items, target=target)
        journal.unknown(task.kind, plan.key, "timeout", target=target)

        store = UploadQueue(store_path, runtime_paths=paths, database=database)
        self.assertEqual(store.tasks[0].status, TaskStatus.NEEDS_REVIEW)
        with self.assertRaisesRegex(ValueError, "未解决"):
            store.restore(task.task_id)
        journal.mark_not_sent(task.kind, plan.key, target=target)
        self.assertEqual(store.recheck(task.task_id).status, TaskStatus.INTERRUPTED)
        self.assertEqual(store.restore(task.task_id).status, TaskStatus.PENDING)


@pytest.mark.parametrize("confirmed_count,legacy_review", [(1, False), (2, False), (2, True)])
def test_restart_selected_retry_after_delivery_receipt(tmp_path, runtime_paths, confirmed_count, legacy_review):
    source = tmp_path / "source"
    source.mkdir()
    files = [source / f"{number}.jpg" for number in range(3)]
    for path in files:
        path.write_bytes(b"snapshot")
    task = task_for(source, paths=files)
    plan, = task.plans
    database = UploaderDatabase(tmp_path / "uploader.db")
    queue_path = tmp_path / "queue.json"

    def reopen():
        return UploadQueue(queue_path, runtime_paths=runtime_paths, database=database)

    store = reopen()
    store.enqueue(task)
    run = store.start(store.prepare(task))
    failed, deferred = plan.items[:2], plan.items[2:]
    store.finish(run, UploadRunResult(
        "PARTIAL", batches=(UploadBatchResult(plan.key, BatchStatus.FAILED, error="delivery failed",
                                              failure_stage="partial_delivery"),),
        failed_items=failed, deferred_items=deferred,
    ))
    retry = store.retry_album(task.task_id, plan.key)
    store.set_paused(False)
    running = store.start(store.prepare(retry))

    target = dict(task.target)
    state = UploadState(kind=task.kind, source_root=source, target=target,
                        state_dir=runtime_paths.IMAGE_STATE_DIR, database=database)
    journal = InflightJournal(runtime_paths.UPLOAD_INFLIGHT_DIR, database=database)
    rows = [{"path": item.path, "size": item.snapshot.size, "mtime_ns": item.snapshot.mtime_ns}
            for item in failed[:confirmed_count]]
    ids = list(range(101, 101 + confirmed_count))
    journal.prepare(task.kind, plan.key, rows, target=target)
    journal.submitted(task.kind, plan.key, ids, target=target)
    journal.mark_confirmed(task.kind, plan.key, ids, target=target)
    assert journal.complete_album(state, rows, ids, kind=task.kind, album_key=plan.key,
                                  target=target, queue_task_id=task.task_id)
    confirmed = tuple(sorted(stable_path(row["path"]) for row in rows))
    if legacy_review:
        # A previous release persisted this combination on its first restart.
        old = replace(running, status=TaskStatus.NEEDS_REVIEW, confirmed_paths=confirmed)
        with database.write() as connection:
            connection.execute("UPDATE upload_queue_task_states SET state=? WHERE queue_key=? AND task_id=?",
                               (encode_record(old.state_record()), database.key(queue_path), task.task_id))

    store = reopen()
    assert store.error is None
    if legacy_review:
        store.recheck(task.task_id)
    restored = store.tasks[0]
    assert restored.status is TaskStatus.INTERRUPTED
    assert restored.confirmed_paths == confirmed
    assert store.paused and store.next_pending() is None
    if confirmed_count == len(failed):
        assert restored.retry_album_key is None
    else:
        assert restored.retry_album_key == plan.key
        assert restored.execution_plans()[0].pending_items == failed[confirmed_count:]
    assert reopen().tasks == (restored,)


@pytest.mark.parametrize("storage", ["json", "fresh_sqlite", "existing_sqlite"])
def test_regrouped_legacy_path_only_items_remain_protected(tmp_path, storage):
    from tdlib_media_uploader.upload.queue_recovery import review_matches_task

    task = task_for(tmp_path / "source")
    item = task.items[0]
    target = dict(task.target)
    record = {"kind": "image", "album_key": "old-key", "status": "UNKNOWN",
              "items": [str(item.path)], "target": target}
    root = tmp_path / "journal"
    root.mkdir()
    original = encode_record(record)
    path = root / "legacy.json"
    path.write_text(original, encoding="utf-8")
    database = None if storage == "json" else UploaderDatabase(tmp_path / "uploader.db")
    if storage == "existing_sqlite":
        # Earlier versions imported the record but never indexed string paths.
        key = database.key(root)
        with database.write() as conn:
            conn.execute("INSERT INTO legacy_imports VALUES ('inflight', ?)", (key,))
            conn.execute("INSERT INTO inflight VALUES (?, ?, 'image', 'old-key', 'UNKNOWN', ?)",
                         (key, path.name, original))

    journal = InflightJournal(root, database=database)
    snapshot = {"path": item.path, "size": item.snapshot.size, "mtime_ns": item.snapshot.mtime_ns}
    assert journal.unresolved_for_items("image", [snapshot], target=target) == record
    assert review_matches_task(record, task)
    assert journal.unresolved_for_items("image", [snapshot], target={"target_mode": "channel", "chat_id": 123}) is None
    with pytest.raises(RuntimeError, match="未确认"):
        journal.prepare("image", "regrouped", [snapshot], target=target)
    journal.mark_not_sent("image", "old-key", target=target)
    if database:
        assert path.read_text(encoding="utf-8") == original
    reopened = InflightJournal(root, database=database)
    assert reopened.unresolved_for_items("image", [snapshot], target=target) is None
