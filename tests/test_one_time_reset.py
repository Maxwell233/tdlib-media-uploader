"""Scoped checkpoint resets preserve the other destinations and unresolved sends."""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMessageBox

from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.core.uploader_database import UploaderDatabase
from tdlib_media_uploader.gui import main_window as gui
from tdlib_media_uploader.gui.pages.upload import UploadPage
from tdlib_media_uploader.media import image_pipeline, mixed_pipeline, video_pipeline
from tdlib_media_uploader.upload.queue import TaskStatus


TARGET = {"target_mode": "channel", "chat_id": -1001, "channel_chat_id": -1001}


class OneTimeResetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.item = {"path": self.root / "photo.jpg", "size": 4, "mtime_ns": 1}
        self.pages = {kind: Mock() for kind in ("video", "image", "mixed")}
        self.status = Mock()
        self.runtime_paths = SimpleNamespace(**{
            f"{kind.upper()}_STATE_DIR": self.root / "state" / kind for kind in self.pages
        })
        store = SimpleNamespace(tasks=(), error=None, runtime_paths=self.runtime_paths, database=None)
        self.window = SimpleNamespace(
            _cache_clear_worker=None,
            worker=None,
            queue=SimpleNamespace(store=store, recovery_busy=False),
            scanners={},
            _upload_page=lambda kind: self.pages[kind],
            nav_sidebar=SimpleNamespace(preferences=SimpleNamespace(format_target_summary=lambda target: "测试目标")),
            home=Mock(),
            statusBar=lambda: self.status,
        )
        self.window._checkpoint_reset_allowed = gui.MainWindow._checkpoint_reset_allowed.__get__(self.window)
        self.enterContext(patch.object(gui, "_cfg", return_value=self.root))
        self.enterContext(patch.object(gui, "_source_root_for", return_value=self.root))
        self.enterContext(patch.object(gui, "_target_for", return_value=TARGET))

    def _state(self, kind, *, source=None, target=None, database=None):
        return UploadState(kind=kind, source_root=source or self.root,
                           target=target or TARGET, state_dir=getattr(self.runtime_paths, f"{kind.upper()}_STATE_DIR"),
                           database=database)

    def test_legacy_true_never_resets_state_when_scan_and_upload_reopen_it(self):
        for kind, pipeline in (("image", image_pipeline), ("video", video_pipeline),
                               ("mixed", mixed_pipeline)):
            with self.subTest(kind=kind):
                config = SimpleNamespace(**{
                    f"{kind.upper()}_DIR": self.root,
                    f"{kind.upper()}_RESET_STATE": True,
                    "target_for": lambda _kind: TARGET,
                })
                with patch.object(pipeline, "cfg", config), \
                        patch.object(pipeline, "STATE_DIR", getattr(self.runtime_paths, f"{kind.upper()}_STATE_DIR")):
                    state = pipeline.UploadState()
                    state.mark_album_completed([self.item], [10])
                    scan_state = pipeline.UploadState()
                    self.assertTrue(scan_state.is_completed(self.item))
                    next_item = {**self.item, "path": self.root / "next.jpg"}
                    scan_state.mark_album_completed([next_item], [11])
                    upload_state = pipeline.UploadState()
                    self.assertTrue(upload_state.is_completed(self.item))
                    self.assertTrue(upload_state.is_completed(next_item))

    def test_confirmed_reset_clears_only_the_current_scope_and_preserves_unknown_guard(self):
        topic = {"target_mode": "forum_topic", "chat_id": -1001, "forum_topic_id": 42}
        other_topic = {**topic, "forum_topic_id": 43}
        other_root = self.root / "other"
        other_item = {**self.item, "path": other_root / "photo.jpg"}
        legacy = self._state("image", target=topic)
        legacy.mark_album_completed([self.item], [10])
        backup = legacy.path.parent.parent / legacy.path.name
        legacy.path.rename(backup)
        backup_bytes = backup.read_bytes()
        database = UploaderDatabase(self.root / "uploader.db")
        self.window.queue.store.database = database
        scopes = (
            ("image", self.root, other_topic, self.item),
            ("image", other_root, topic, other_item),
            ("video", self.root, topic, self.item),
        )
        for kind, source, target, item in scopes:
            self._state(kind, source=source, target=target, database=database).mark_album_completed([item], [11])
        self.window.queue.store.tasks = (SimpleNamespace(
            kind="image", source_root=self.root, target=other_topic, status=TaskStatus.PENDING,
        ),)
        journal = InflightJournal(self.root / "upload_inflight", database=database)
        journal.prepare("image", "unknown-album", [self.item], target=topic)
        journal.unknown("image", "unknown-album", "timeout", target=topic)
        before = journal.unresolved("image", "unknown-album", topic)

        with patch.object(gui, "_target_for", return_value=topic), \
                patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes) as confirm:
            gui.MainWindow._reset_upload_state(self.window, "image")
        self.assertEqual(confirm.call_count, 1)
        details = confirm.call_args.args[2]
        for text in (str(self.root), "Topic ID 42", "1 条图片文件断点", "重复消息", "未确认上传"):
            self.assertIn(text, details)
        self.assertEqual(confirm.call_args.args[-1], QMessageBox.StandardButton.No)
        for kind, source, target, item in scopes:
            self.assertTrue(self._state(kind, source=source, target=target, database=database).is_completed(item))
        self.assertEqual(backup.read_bytes(), backup_bytes)
        self.assertIsNotNone(before)
        self.assertEqual(before, journal.unresolved("image", "unknown-album", topic))
        self.pages["image"].clear_scan_result.assert_called_once()
        self.pages["video"].clear_scan_result.assert_not_called()
        self.pages["mixed"].clear_scan_result.assert_not_called()

        # A newly saved checkpoint persists normally after the one-time reset.
        new_state = self._state("image", target=topic, database=database)
        self.assertFalse(new_state.is_completed(self.item))
        new_state.mark_album_completed([self.item], [20])
        self.assertTrue(self._state("image", target=topic, database=database).is_completed(self.item))

    def test_declining_reset_preserves_checkpoint(self):
        state = self._state("image")
        state.mark_album_completed([self.item], [10])
        original = state.path.read_bytes()
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No):
            gui.MainWindow._reset_upload_state(self.window, "image")
        self.assertEqual(state.path.read_bytes(), original)
        self.pages["image"].clear_scan_result.assert_not_called()

    def test_running_upload_scan_or_cleanup_prevents_reset(self):
        running = Mock()
        running.isRunning.return_value = True
        for worker, scanners, cleanup in ((running, {}, None), (None, {"video": running}, None),
                                           (None, {}, running)):
            with self.subTest(upload=worker is not None, scan=bool(scanners), cleanup=cleanup is not None):
                self.window.worker = worker
                self.window.scanners = scanners
                self.window._cache_clear_worker = cleanup
                with patch.object(gui, "UploadState") as state, \
                        patch.object(QMessageBox, "warning") as warning:
                    gui.MainWindow._reset_upload_state(self.window, "image")
                state.assert_not_called()
                self.assertTrue(warning.call_args is None or len(warning.call_args.args) == 3)

    def test_rechecks_the_current_scope_after_the_confirmation_dialog(self):
        state = self._state("image")
        state.mark_album_completed([self.item], [10])

        def confirm(*_args):
            self.window.queue.store.tasks = (SimpleNamespace(
                kind="image", source_root=self.root, target=state.target, status=TaskStatus.PENDING,
            ),)
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "warning", side_effect=confirm):
            gui.MainWindow._reset_upload_state(self.window, "image")
        self.assertTrue(self._state("image").is_completed(self.item))
        self.pages["image"].clear_scan_result.assert_not_called()

    def test_upload_page_routes_reset_to_its_kind_and_disables_it_while_busy(self):
        for kind in self.pages:
            with self.subTest(kind=kind):
                page = UploadPage(kind)
                self.addCleanup(page.deleteLater)
                requested = []
                page.reset_state_requested.connect(requested.append)
                page.reset_state_button.click()
                self.assertEqual(requested, [kind])
                page.set_scanning(True)
                self.assertFalse(page.reset_state_button.isEnabled())
                page.set_scanning(False)
                page.set_running(True)
                self.assertFalse(page.reset_state_button.isEnabled())
                page.set_running(False)
                self.assertTrue(page.reset_state_button.isEnabled())
