"""Media download backend and Message Manager download tab."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy

from tdlib_media_uploader.gui.pages.media_download import (
    MediaDownloadPage, _COL_DATE, _COL_FILE, _COL_SIZE, _COL_STATUS, _COL_TITLE, _size_text,
)
from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.settings import DownloadOptionsPanel
import tdlib_media_uploader.telegram.media_download as download_backend
from tdlib_media_uploader.telegram.media_download import (
    DownloadCancelled, DownloadItem, DownloadOptions, DownloadPaused, DownloadResult,
    download_items, download_media, download_target_directory, fallback_filename,
    fetch_raw_media_messages, is_protected_chat, load_download_checkpoint, media_file_info,
    prune_stale_checkpoints, prune_stale_temp_files, resolve_destination,
    sanitize_filename, save_download_checkpoint, source_folder_name,
)
from tdlib_media_uploader.telegram.scan_scope import COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, ScanScope
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


def _photo_message(message_id=1, album=0, date=1700000000):
    return {
        "id": message_id, "date": date, "media_album_id": album,
        "content": {"@type": "messagePhoto", "photo": {"sizes": [
            {"width": 100, "height": 100, "photo": {"id": 10 + message_id, "size": 100, "mime_type": "image/jpeg"}},
            {"width": 800, "height": 600, "photo": {"id": 20 + message_id, "size": 900, "mime_type": "image/jpeg"}},
        ]}},
    }


def _video_message(message_id=2, album=0, name="clip.mp4", size=4096):
    """Mirror TDLib's real shape: messageVideo.video (video) -> video (file)."""
    return {
        "id": message_id, "date": 1700000100, "media_album_id": album,
        "content": {"@type": "messageVideo", "video": {
            "@type": "video", "file_name": name, "mime_type": "video/mp4",
            "video": {"@type": "file", "id": 100 + message_id, "size": size},
        }},
    }


class MediaDownloadBackendTests(unittest.TestCase):
    def test_media_file_info_photo_picks_largest_size(self):
        info = media_file_info(_photo_message())
        self.assertEqual(info["file_id"], 21)
        self.assertEqual(info["size"], 900)
        self.assertEqual(info["content_type"], "messagePhoto")

    def test_media_file_info_nested_tdlib_payloads(self):
        """All non-photo media nest the file inside a media descriptor."""
        cases = [
            ("messageAnimation", "animation", "animation", "loop.gif", "image/gif"),
            ("messageDocument", "document", "document", "notes.pdf", "application/pdf"),
            ("messageAudio", "audio", "audio", "song.mp3", "audio/mpeg"),
            ("messageVoiceNote", "voice_note", "voice", "", "audio/ogg"),
            ("messageVideoNote", "video_note", "video", "", "video/mp4"),
        ]
        for content_type, wrapper_key, file_key, name, mime in cases:
            with self.subTest(content_type=content_type):
                descriptor = {"@type": wrapper_key, file_key: {"@type": "file", "id": 777, "size": 2048}}
                if name:
                    descriptor["file_name"] = name
                if content_type != "messageVideoNote":
                    descriptor["mime_type"] = mime
                raw = {"id": 12, "date": 1700000100, "content": {"@type": content_type, wrapper_key: descriptor}}
                info = media_file_info(raw)
                self.assertIsNotNone(info)
                self.assertEqual(info["file_id"], 777)
                self.assertEqual(info["size"], 2048)
                self.assertEqual(info["file_name"], name)
                expected_mime = "" if content_type == "messageVideoNote" else mime
                self.assertEqual(info["mime_type"], expected_mime)

    def test_media_file_info_and_download_items_filter_and_sort(self):
        messages = [_video_message(5), _photo_message(2), {"id": 9, "content": {"@type": "messageText"}}]
        items = download_items(messages)
        self.assertEqual([item.message_id for item in items], [2, 5])
        self.assertEqual(items[1].file_name, "clip.mp4")
        self.assertEqual([item.message_id for item in download_items(messages, content_types=["messageVideo"])], [5])

    def test_sanitize_and_fallback_filename(self):
        self.assertEqual(sanitize_filename("a/b:*.mp4"), "b__.mp4")
        self.assertEqual(sanitize_filename("CON.mp4"), "_CON.mp4")
        self.assertEqual(sanitize_filename("  ..  "), "media")
        from datetime import datetime

        item = DownloadItem(message_id=7, content_type="messageVideo", file_id=1, date=1700000000)
        when = datetime.fromtimestamp(1700000000).strftime("%Y%m%d_%H%M%S")
        self.assertEqual(fallback_filename(item), f"视频_{when}_7.mp4")

    def test_resolve_destination_source_skip_and_collision(self):
        root = Path(self._tmp())
        item = DownloadItem(
            message_id=3, content_type="messageVideo", file_id=7,
            file_name="clip.mp4", size=10, album_id=42,
        )
        dest, skip = resolve_destination(root, item, source_label="示例群组")
        self.assertEqual(dest, root / "示例群组" / "clip.mp4")
        self.assertFalse(skip)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"0123456789")
        again, skip = resolve_destination(root, item, source_label="示例群组")
        self.assertEqual(again, dest)
        self.assertTrue(skip)
        changed = DownloadItem(
            message_id=4, content_type="messageVideo", file_id=8,
            file_name="clip.mp4", size=999, album_id=42,
        )
        alt, skip = resolve_destination(root, changed, source_label="示例群组")
        self.assertFalse(skip)
        self.assertEqual(alt.name, "clip_2.mp4")

    def test_resolve_destination_recognizes_collision_suffix_complete_copy(self):
        root = Path(self._tmp())
        (root / "clip.mp4").write_bytes(b"x" * 400)
        (root / "clip_2.mp4").write_bytes(b"y" * 1000)
        (root / "clip_3.mp4").write_bytes(b"z" * 10)
        item = DownloadItem(
            message_id=99, content_type="messageVideo", file_id=123,
            file_name="clip.mp4", size=1000,
        )
        dest, skip = resolve_destination(root, item)
        self.assertEqual(dest, root / "clip_2.mp4")
        self.assertTrue(skip)

    def test_completed_collision_copy_clears_checkpoint_and_reports_done(self):
        root = Path(self._tmp())
        cache = root / "cache"
        resume = root / "resume"
        cache.mkdir()
        resume.mkdir()
        (root / "clip.mp4").write_bytes(b"x" * 400)
        (root / "clip_2.mp4").write_bytes(b"y" * 1000)
        temp = resume / "partial.bin"
        temp.write_bytes(b"z" * 990)
        self.assertTrue(save_download_checkpoint(
            cache, message_id=99, file_id=123, expected_size=1000,
            downloaded_size=990, temp_path=temp, file_name="clip.mp4", resume_dir=resume,
        ))
        item = DownloadItem(
            message_id=99, content_type="messageVideo", file_id=123,
            file_name="clip.mp4", size=1000,
        )
        reports = []
        result = download_media(
            lambda _query: {},
            [item],
            options=DownloadOptions(
                directory=root, cache_dir=cache, resume_dir=resume,
                skip_existing=True, max_concurrent=1,
            ),
            item_progress=reports.append,
        )
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(Path(result.skipped[0]).name, "clip_2.mp4")
        self.assertEqual([entry["state"] for entry in reports], ["done"])
        self.assertIsNone(load_download_checkpoint(
            cache, message_id=99, file_id=123, expected_size=1000, resume_dir=resume,
        ))

    def test_is_protected_chat_and_source_folder_name(self):
        self.assertTrue(is_protected_chat({"@type": "chat", "has_protected_content": True}))
        self.assertFalse(is_protected_chat({"@type": "chat", "has_protected_content": False}))
        self.assertFalse(is_protected_chat(None))

        channel = {"target_mode": "channel", "chat_id": -100123}
        self.assertEqual(source_folder_name(channel, {"chat_title": "My Channel"}), "My Channel")
        topic = {"target_mode": "forum_topic", "chat_id": -100456, "forum_topic_id": 9}
        self.assertEqual(
            source_folder_name(topic, {"chat_title": "库存群", "topic_name": "新片"}),
            "库存群-新片",
        )
        self.assertEqual(
            source_folder_name(topic, {"chat_title": "库存群"}),
            "库存群-话题 9",
        )
        plain = {"target_mode": "forum_topic", "chat_id": -1001234567003, "forum_topic_id": 0}
        self.assertEqual(source_folder_name(plain, {"chat_title": "示例群组"}), "示例群组")
        self.assertEqual(source_folder_name(plain, {}), "Chat -1001234567003")

    def test_download_target_directory_and_open_button(self):
        root = Path(self._tmp())
        self.assertEqual(download_target_directory(root, by_source=True, source_label=""), root)
        self.assertEqual(download_target_directory(root, by_source=False, source_label="示例群组"), root)
        expected = root / "库存群-新片"
        self.assertEqual(
            download_target_directory(root, by_source=True, source_label="库存群-新片"), expected,
        )
        app = QApplication.instance() or QApplication([])
        prefs = UiPreferences(root / "ui.json")
        panel = DownloadOptionsPanel(preferences=prefs)
        page = MediaDownloadPage(preferences=prefs)
        try:
            self.assertEqual(panel.by_album_check.text(), "按频道/群组名建子目录")
            self.assertEqual(panel.open_dir_button.text(), "打开目录")
            panel.set_directory(str(root))
            panel.open_directory_requested.connect(page.open_current_directory)
            page.set_source_info(source_label="库存群-新片")
            expected.mkdir(parents=True)
            (expected / "clip.mp4").write_bytes(b"x")
            opened = []
            import tdlib_media_uploader.gui.pages.media_download as mod
            original = mod.open_in_file_manager
            mod.open_in_file_manager = lambda path: opened.append(Path(path)) or True
            try:
                panel.open_directory_requested.emit()
                panel.by_album_check.setChecked(False)
                panel.open_directory_requested.emit()
            finally:
                mod.open_in_file_manager = original
            self.assertEqual(opened, [expected, root])
        finally:
            panel.deleteLater()
            page.deleteLater()
            app.processEvents()

    def test_media_file_info_keeps_local_cache_path(self):
        raw = _video_message(3)
        raw["content"]["video"]["video"]["local"] = {
            "path": "C:/cache/3.mp4", "is_done": False, "downloaded_size": 4096,
        }
        info = media_file_info(raw)
        self.assertEqual(info["local_path"], "C:/cache/3.mp4")
        self.assertFalse(info["local_done"])
        item = download_items([raw])[0]
        self.assertEqual(item.local_path, "C:/cache/3.mp4")
        self.assertFalse(item.local_done)

    def test_protected_content_copies_local_cache_without_server_requests(self):
        root = Path(self._tmp())
        cache = root / "cache" / "1223(2).mp4"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"x" * 1024)
        out = root / "out"

        def request(_query):
            raise AssertionError("受保护内容不应向服务器发送 downloadFile/getFile 请求")

        item = DownloadItem(
            message_id=1, content_type="messageVideo", file_id=7,
            file_name="1223(2).mp4", size=1024, local_path=str(cache), local_done=False,
        )
        result = download_media(
            request, [item],
            options=DownloadOptions(
                directory=out, by_source=True, source_label="示例群组",
                protected_content=True, cache_dir=root / "cache",
            ),
        )
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual(result.failed, [])
        self.assertEqual((out / "示例群组" / "1223(2).mp4").read_bytes(), b"x" * 1024)

    def test_protected_content_without_local_file_falls_back_to_download(self):
        root = Path(self._tmp())
        server_file = root / "server.mp4"
        server_file.write_bytes(b"y" * 1024)
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "downloadFile":
                return {"expected_size": 1024, "local": {"is_done": True, "path": str(server_file)}}
            raise AssertionError(query)

        item = DownloadItem(
            message_id=1, content_type="messageVideo", file_id=7,
            file_name="missing.mp4", size=1024,
        )
        result = download_media(
            request, [item],
            options=DownloadOptions(
                directory=root / "out", protected_content=True,
                cache_dir=root / "empty-cache",
            ),
        )
        self.assertEqual(calls, ["downloadFile"])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual(result.failed, [])
        self.assertEqual((root / "out" / "missing.mp4").read_bytes(), b"y" * 1024)

    def test_protected_content_fallback_failure_gives_actionable_hint(self):
        root = Path(self._tmp())
        item = DownloadItem(
            message_id=1, content_type="messageVideo", file_id=7,
            file_name="missing.mp4", size=1024,
        )
        result = download_media(
            lambda _query: (_ for _ in ()).throw(TDLibError(400, "File reference expired")),
            [item],
            options=DownloadOptions(
                directory=root / "out", protected_content=True,
                cache_dir=root / "empty-cache",
            ),
        )
        self.assertEqual(result.downloaded, [])
        self.assertEqual(len(result.failed), 1)
        self.assertIn("本地无可用缓存", result.failed[0]["error"])
        self.assertIn("Telegram 客户端打开", result.failed[0]["error"])

    def test_fetch_raw_media_messages_scope_and_topic(self):
        pages = [
            [_video_message(5), _photo_message(4), _video_message(3)],
            [_photo_message(2), _video_message(1)],
        ]
        seen = []

        def request(query):
            seen.append(query)
            if query["@type"] == "getForumTopicHistory":
                self.assertEqual(query["forum_topic_id"], 77)
            return {"messages": pages.pop(0) if pages else []}

        raw, scanned = fetch_raw_media_messages(
            request, -100123, topic_id=77,
            scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=3),
        )
        self.assertEqual([m["id"] for m in raw], [3, 4, 5])
        self.assertEqual(scanned, 3)
        self.assertEqual(seen[0]["@type"], "getForumTopicHistory")

    def test_fetch_raw_media_messages_group_scope_keeps_album_boundary(self):
        messages = [
            _video_message(4, album=20), _photo_message(3, album=20),
            _video_message(2, album=10), _photo_message(1, album=10),
        ]

        def request(_query):
            return {"messages": messages}

        raw, _scanned = fetch_raw_media_messages(
            request, -100123,
            scope=ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=1),
        )
        self.assertEqual([m["id"] for m in raw], [3, 4])

    def test_download_media_copies_cached_files_and_skips_existing(self):
        root = Path(self._tmp())
        cache_dir = root / "cache"
        cache_dir.mkdir()
        cache1 = cache_dir / "t1.bin"
        cache2 = cache_dir / "t2.bin"
        cache1.write_bytes(b"hello")
        cache2.write_bytes(b"video")
        out = root / "out"
        files = {7: cache1, 8: cache2, 9: None}

        def request(query):
            if query["@type"] == "downloadFile":
                file_id = query["file_id"]
                if file_id == 9:
                    raise TDLibError(400, "File reference expired")
                return {"expected_size": len(files[file_id].read_bytes()),
                        "local": {"is_done": True, "path": str(files[file_id])}}
            raise AssertionError(query)

        items = [
            DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="a.txt", size=5),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=8, file_name="b.mp4", size=5),
            DownloadItem(message_id=3, content_type="messageDocument", file_id=9, file_name="bad.txt", size=5),
        ]
        result = download_media(request, items, options=DownloadOptions(directory=out, by_album=False))
        self.assertEqual(len(result.downloaded), 2)
        self.assertEqual(len(result.failed), 1)
        self.assertEqual((out / "a.txt").read_bytes(), b"hello")
        self.assertEqual((out / "b.mp4").read_bytes(), b"video")
        again = download_media(request, items[:2], options=DownloadOptions(directory=out, by_album=False))
        self.assertEqual(len(again.skipped), 2)

    def test_download_media_polls_get_file_and_reports_update_progress(self):
        root = Path(self._tmp())
        cache = root / "cache.bin"
        cache.write_bytes(b"abcdef")
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "downloadFile":
                return {"expected_size": 6, "local": {"is_done": False, "path": "", "downloaded_size": 0}}
            if query["@type"] == "getFile":
                return {"expected_size": 6, "local": {"is_done": True, "path": str(cache), "downloaded_size": 6}}
            raise AssertionError(query)

        class Registry:
            def __init__(self):
                self.callbacks = []

            def add_update_callback(self, cb):
                self.callbacks.append(cb)
                cb({"@type": "updateFile", "file": {
                    "id": 7, "expected_size": 6, "local": {"is_done": False, "downloaded_size": 3},
                }})

            def remove_update_callback(self, cb):
                self.callbacks.remove(cb)

        registry = Registry()
        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="x.bin", size=6)
        notes = []

        def report(text):
            notes.append(text)

        result = download_media(
            request, [item],
            options=DownloadOptions(directory=root / "out", by_album=False, poll_interval=0.05),
            progress=report, update_registry=registry,
        )
        self.assertEqual(len(result.downloaded), 1)
        self.assertIn("getFile", calls)
        self.assertEqual(registry.callbacks, [])
        self.assertTrue(any("50%" in note for note in notes), notes)

    def test_download_media_cancellation(self):
        root = Path(self._tmp())
        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="x.bin")

        def request(query):
            if query["@type"] == "downloadFile":
                return {"expected_size": 100, "local": {"is_done": False, "path": ""}}
            raise AssertionError(query)

        with self.assertRaises(DownloadCancelled):
            download_media(
                request, [item], options=DownloadOptions(directory=root, poll_interval=0.05),
                cancelled=lambda: True,
            )

    def test_stalled_download_cancels_and_removes_temp(self):
        root = Path(self._tmp())
        temp_root = root / "cache" / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"a" * 100)
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] in {"downloadFile", "getFile"}:
                return {"expected_size": 1024 * 1024, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 100,
                }}
            return {}

        item = DownloadItem(
            message_id=1, content_type="messageDocument", file_id=7,
            file_name="big.bin", size=1024 * 1024,
        )
        original = (
            download_backend.STALL_WINDOW_SECONDS,
            download_backend.STALL_MIN_PROGRESS_BYTES,
            download_backend.DOWNLOAD_TIMEOUT_SECONDS,
            download_backend.STALL_RESTART_MAX,
            download_backend.STALL_RESTART_BACKOFF_SECONDS,
            download_backend.DOWNLOAD_RETRY_BACKOFF_SECONDS,
        )
        download_backend.STALL_WINDOW_SECONDS = 0.06
        download_backend.STALL_MIN_PROGRESS_BYTES = 1024
        download_backend.DOWNLOAD_TIMEOUT_SECONDS = 30.0
        download_backend.STALL_RESTART_MAX = 2
        download_backend.STALL_RESTART_BACKOFF_SECONDS = (0.01, 0.01, 0.01, 0.01)
        download_backend.DOWNLOAD_RETRY_BACKOFF_SECONDS = (0.01, 0.01, 0.01)
        try:
            result = download_media(
                request, [item],
                options=DownloadOptions(
                    directory=root / "out", cache_dir=root / "cache", poll_interval=0.01,
                ),
            )
        finally:
            (
                download_backend.STALL_WINDOW_SECONDS,
                download_backend.STALL_MIN_PROGRESS_BYTES,
                download_backend.DOWNLOAD_TIMEOUT_SECONDS,
                download_backend.STALL_RESTART_MAX,
                download_backend.STALL_RESTART_BACKOFF_SECONDS,
                download_backend.DOWNLOAD_RETRY_BACKOFF_SECONDS,
            ) = original
        self.assertEqual(result.downloaded, [])
        self.assertEqual(len(result.failed), 1)
        self.assertIn("无有效进展", result.failed[0]["error"])
        self.assertIn("cancelDownloadFile", calls)
        self.assertFalse(temp_file.exists())
        # IDM-like behavior: partial bytes are kept for the next resume attempt.
        checkpoint = load_download_checkpoint(
            root / "cache", message_id=1, file_id=7, expected_size=1024 * 1024,
        )
        self.assertIsNotNone(checkpoint)
        self.assertEqual(Path(checkpoint["part_path"]).read_bytes(), b"a" * 100)

    def test_prune_stale_temp_files_only_removes_old_numeric_files(self):
        import os
        root = Path(self._tmp())
        temp = root / "cache" / "temp"
        videos = root / "cache" / "videos"
        temp.mkdir(parents=True)
        videos.mkdir(parents=True)
        old = temp / "3"
        old.write_bytes(b"x" * 50)
        new = temp / "4"
        new.write_bytes(b"y" * 70)
        note = temp / "notes.txt"
        note.write_bytes(b"z" * 10)
        good = videos / "1214.mp4"
        good.write_bytes(b"v" * 90)
        now = 10_000_000.0
        for path in (old, note, good):
            os.utime(path, (now - 7200, now - 7200))
        os.utime(new, (now - 10, now - 10))
        count, freed = prune_stale_temp_files(root / "cache", max_age=3600, now=now)
        self.assertEqual((count, freed), (1, 50))
        self.assertFalse(old.exists())
        self.assertTrue(new.exists() and note.exists() and good.exists())

    def test_pause_keeps_checkpoint_and_resumes_with_offset(self):
        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        pause = {"requested": False}
        get_count = {"n": 0}
        download_queries = []

        def request(query):
            kind = query["@type"]
            if kind == "downloadFile":
                download_queries.append(dict(query))
                if query.get("offset", 0) == 0:
                    temp_file.write_bytes(b"abc")
                    return {"expected_size": 6, "local": {
                        "is_done": False, "path": str(temp_file), "downloaded_size": 3,
                    }}
                temp_file.write_bytes(b"abcdef")
                return {"expected_size": 6, "local": {
                    "is_done": True, "path": str(temp_file), "downloaded_size": 6,
                }}
            if kind == "getFile":
                if not pause["requested"]:
                    get_count["n"] += 1
                    if get_count["n"] >= 2:
                        pause["requested"] = True
                return {"expected_size": 6, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 3,
                }}
            return {}

        item = DownloadItem(
            message_id=1, content_type="messageDocument", file_id=7,
            file_name="x.bin", size=6,
        )
        opts = DownloadOptions(
            directory=root / "out", cache_dir=cache, poll_interval=0.01,
            resume_dir=root / "resume",
        )
        with self.assertRaises(DownloadPaused):
            download_media(request, [item], options=opts, paused=lambda: pause["requested"])
        self.assertTrue(temp_file.exists())
        self.assertEqual(temp_file.read_bytes(), b"abc")
        checkpoint = load_download_checkpoint(
            cache, message_id=1, file_id=7, expected_size=6, resume_dir=root / "resume",
        )
        self.assertIsNotNone(checkpoint)
        self.assertEqual(checkpoint["downloaded_size"], 3)
        self.assertEqual(Path(checkpoint["part_path"]).read_bytes(), b"abc")

        result = download_media(request, [item], options=opts)
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"abcdef")
        self.assertEqual(download_queries[-1].get("offset"), 3)
        self.assertIsNone(
            load_download_checkpoint(cache, message_id=1, file_id=7, expected_size=6,
                                    resume_dir=root / "resume")
        )

    def test_resume_failure_falls_back_to_full_download(self):
        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"abc")
        item = DownloadItem(
            message_id=1, content_type="messageDocument", file_id=7,
            file_name="x.bin", size=6,
        )
        opts = DownloadOptions(
            directory=root / "out", cache_dir=cache, poll_interval=0.01,
            resume_dir=root / "resume",
        )
        self.assertTrue(save_download_checkpoint(
            cache, message_id=1, file_id=7, expected_size=6, downloaded_size=3,
            temp_path=temp_file, resume_dir=root / "resume",
        ))
        queries = []

        def request(query):
            queries.append(dict(query))
            if query["@type"] == "downloadFile":
                if query.get("offset", 0) > 0:
                    raise TDLibError("无法续传")
                temp_file.write_bytes(b"abcdef")
                return {"expected_size": 6, "local": {
                    "is_done": True, "path": str(temp_file), "downloaded_size": 6,
                }}
            return {}

        result = download_media(request, [item], options=opts)
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"abcdef")
        self.assertEqual(next(q for q in queries if q["@type"] == "downloadFile").get("offset"), 3)
        self.assertEqual(
            [q for q in queries if q["@type"] == "downloadFile"][-1].get("offset", 0), 0,
        )
        self.assertIsNone(
            load_download_checkpoint(cache, message_id=1, file_id=7, expected_size=6,
                                    resume_dir=root / "resume")
        )

    def test_prune_stale_checkpoints_removes_old_and_invalid(self):
        import json

        root = Path(self._tmp())
        resume = root / "resume"
        resume.mkdir(parents=True)
        now = 10_000_000.0

        def write_checkpoint(key, *, age, size, expected=6, downloaded=3):
            meta = resume / f"{key}.json"
            part = resume / f"{key}.part"
            meta.write_text(json.dumps({
                "version": 1, "message_id": 1, "file_id": int(key),
                "expected_size": expected, "downloaded_size": downloaded,
                "temp_name": str(key), "updated_at": now - age,
            }), encoding="utf-8")
            part.write_bytes(b"x" * size)
            return meta, part

        old_meta, old_part = write_checkpoint("11", age=7200, size=3)
        bad_meta, bad_part = write_checkpoint("12", age=10, size=2)
        good_meta, good_part = write_checkpoint("13", age=10, size=3)
        count, freed = prune_stale_checkpoints(
            None, max_age=3600, now=now, resume_dir=resume,
        )
        self.assertEqual((count, freed), (2, 5))
        self.assertFalse(old_meta.exists() or old_part.exists())
        self.assertFalse(bad_meta.exists() or bad_part.exists())
        self.assertTrue(good_meta.exists() and good_part.exists())

    def test_protected_cache_ignores_temp_and_size_mismatch(self):
        root = Path(self._tmp())
        cache = root / "cache"
        (cache / "temp").mkdir(parents=True)
        (cache / "videos").mkdir(parents=True)
        (cache / "temp" / "clip.mp4").write_bytes(b"t" * 1024)
        (cache / "videos" / "clip.mp4").write_bytes(b"w" * 2048)
        server = root / "server.mp4"
        server.write_bytes(b"s" * 1024)
        item = DownloadItem(
            message_id=1, content_type="messageVideo", file_id=7,
            file_name="clip.mp4", size=1024,
        )
        options = DownloadOptions(
            directory=root / "out1", protected_content=True,
            cache_dir=cache, by_album=False,
        )

        def request(query):
            if query["@type"] == "downloadFile":
                return {"expected_size": 1024, "local": {"is_done": True, "path": str(server)}}
            raise AssertionError(query)

        result = download_media(request, [item], options=options)
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out1" / "clip.mp4").read_bytes(), b"s" * 1024)

        (cache / "videos" / "clip.mp4").write_bytes(b"g" * 1024)
        exact_options = DownloadOptions(
            directory=root / "out2", protected_content=True,
            cache_dir=cache, by_album=False,
        )
        result = download_media(
            lambda _query: (_ for _ in ()).throw(AssertionError("不应请求服务器")),
            [item], options=exact_options,
        )
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out2" / "clip.mp4").read_bytes(), b"g" * 1024)

    @staticmethod
    def _tmp():
        import tempfile
        return Path(tempfile.mkdtemp(prefix="wb_download_"))


class MediaDownloadPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_selection_and_options_persistence(self):
        from pathlib import Path
        import tempfile

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_prefs_")) / "ui.json")
        panel = DownloadOptionsPanel(preferences=prefs)
        page = MediaDownloadPage(preferences=prefs)
        panel.set_directory("D:/Downloads/Test")
        panel.by_album_check.setChecked(False)
        panel.skip_existing_check.setChecked(False)
        panel.type_checks["messageDocument"].setChecked(False)
        self.assertEqual(prefs.get_download_options()["directory"], "D:/Downloads/Test")
        self.assertNotIn("messageDocument", page.selected_types())

        items = download_items([_video_message(2), _photo_message(1)])
        page.set_items(items, scanned=10)
        self.assertEqual(len(page.selected_items()), 2)
        page._set_all_checked(False)
        self.assertEqual(page.selected_items(), [])
        page._set_all_checked(True)
        self.assertEqual(len(page.selected_items()), 2)
        self.assertEqual(page.download_options().directory, "D:/Downloads/Test")
        panel.close()
        page.close()

    def test_protected_source_hint_and_download_options(self):
        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_prot_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        self.assertTrue(page.protected_hint.isHidden())
        self.assertEqual(page.download_button.text(), "开始下载")

        page.set_source_info(protected=True, source_label="示例群组")
        self.assertFalse(page.protected_hint.isHidden())
        self.assertEqual(page.protected_hint.property("status"), "warning")
        self.assertIn("受保护内容", page.protected_hint.text())
        self.assertIn("优先缓存", page.protected_hint.text())
        self.assertIn("自动下载", page.protected_hint.text())
        self.assertIn("自动尝试正常下载", page.protected_hint.toolTip())
        self.assertIn("优先复用本地缓存", page.protected_hint.toolTip())
        self.assertEqual(
            page.protected_hint.sizePolicy().horizontalPolicy(),
            QSizePolicy.Policy.Fixed,
        )
        self.assertEqual(page.download_button.text(), "开始下载")
        opts = page.download_options()
        self.assertTrue(opts.protected_content)
        self.assertEqual(opts.source_label, "示例群组")
        self.assertTrue(opts.by_source)
        self.assertEqual(tuple(Path(opts.cache_dir).parts[-2:]), ("telegram", "files"))

        page.reset_source_info()
        self.assertTrue(page.protected_hint.isHidden())
        self.assertEqual(page.step1_status.text(), "选择来源与扫描范围后，读取媒体列表")
        self.assertTrue(page.info_progress.isHidden())
        self.assertEqual(page.info_speed.text(), "")
        self.assertEqual(page.download_button.text(), "开始下载")
        self.assertFalse(page.download_options().protected_content)
        page.close()

    def test_page_groups_albums_and_detail_selection(self):
        from unittest.mock import patch
        from tdlib_media_uploader.gui.dialogs.download_detail_dialog import DownloadDetailDialog

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_group_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        items = [
            DownloadItem(message_id=1, content_type="messagePhoto", file_id=11,
                         file_name="a.jpg", size=100, album_id=55),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="b.mp4", size=200, album_id=55),
            DownloadItem(message_id=5, content_type="messageDocument", file_id=15,
                         file_name="c.pdf", size=300),
            DownloadItem(message_id=8, content_type="messagePhoto", file_id=18,
                         file_name="d.jpg", size=400, album_id=66),
        ]
        page.set_items(items, scanned=4)
        self.assertEqual(page.tree.topLevelItemCount(), 3)
        group = page.tree.topLevelItem(0)
        self.assertEqual(group.childCount(), 2)
        self.assertIn("Album 1", group.text(_COL_FILE))
        self.assertIn("Album 2", page.tree.topLevelItem(2).text(_COL_FILE))
        self.assertEqual(_size_text(300), group.text(_COL_SIZE))
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        group.child(1).setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(group.checkState(0), Qt.CheckState.PartiallyChecked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 5, 8])
        group.setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 2, 5, 8])

        class TestDialog(DownloadDetailDialog):
            def exec(self):
                self._boxes[2].setChecked(False)
                return DownloadDetailDialog.DialogCode.Accepted

        with patch("tdlib_media_uploader.gui.pages.media_download.DownloadDetailDialog", TestDialog):
            page._on_double_clicked(group, 0)
        self.assertTrue(group.isExpanded())
        self.assertEqual([item.message_id for item in page.selected_items()], [1, 5, 8])

        result = DownloadResult(
            downloaded=[Path("a.jpg"), Path("b.mp4"), Path("c.pdf"), Path("d.jpg")],
            total=4,
        )
        page.set_result(result)
        self.assertEqual(group.child(0).text(_COL_STATUS), "已下载")
        self.assertEqual(page.tree.topLevelItem(1).text(_COL_STATUS), "已下载")
        page._set_all_checked(False)
        self.assertEqual(page.selected_items(), [])
        self.assertFalse(page.download_button.isEnabled())
        page.close()

    def test_existing_files_show_downloaded_after_rescan(self):
        import tempfile

        root = Path(tempfile.mkdtemp(prefix="wb_dl_existing_"))
        source_dir = root / "库存群-新片"
        source_dir.mkdir(parents=True)
        (source_dir / "a.jpg").write_bytes(b"x" * 100)
        (source_dir / "b.mp4").write_bytes(b"y" * 50)  # size mismatch -> not complete

        prefs = UiPreferences(root / "ui.json")
        prefs.save_download_options({
            "directory": str(root), "by_album": True, "skip_existing": True,
        })
        page = MediaDownloadPage(preferences=prefs)
        page.set_source_info(source_label="库存群-新片")
        items = [
            DownloadItem(message_id=1, content_type="messagePhoto", file_id=11,
                         file_name="a.jpg", size=100, album_id=55),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="b.mp4", size=200, album_id=55),
        ]
        page.set_items(items, scanned=2)
        group = page.tree.topLevelItem(0)
        self.assertEqual(group.child(0).text(_COL_STATUS), "已下载")
        self.assertEqual(group.child(1).text(_COL_STATUS), "待下载")
        self.assertEqual(group.text(_COL_STATUS), "已下载 1/2")
        # Rescanning should keep the same status instead of resetting to 待下载.
        page.set_items(items, scanned=2)
        self.assertEqual(page.tree.topLevelItem(0).child(0).text(_COL_STATUS), "已下载")
        prefs.save_download_options({**prefs.get_download_options(), "skip_existing": False})
        page._refresh_existing_status()
        self.assertEqual(page.tree.topLevelItem(0).child(0).text(_COL_STATUS), "已下载")
        page.close()

    def test_list_shows_date_and_caption(self):
        from tdlib_media_uploader.gui.pages.media_download import _date_text

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_meta_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        items = [
            DownloadItem(message_id=1, content_type="messageVideo", file_id=11,
                         file_name="1217 (2).mp4", size=100, date=1700000000, album_id=55,
                         caption="夏季新品合集\n第 2 集"),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="1214.mp4", size=200, date=1700086400, album_id=55,
                         caption=""),
        ]
        page.set_items(items, scanned=2)
        self.assertEqual(page.tree.header().count(), 7)
        self.assertEqual(
            [page.tree.headerItem().text(i) for i in range(page.tree.columnCount())],
            ["选择", "日期", "文件名", "标题名", "类型", "大小", "状态"],
        )
        self.assertEqual(_date_text(1700000000), datetime.fromtimestamp(1700000000).strftime("%Y-%m-%d"))
        group = page.tree.topLevelItem(0)
        self.assertEqual(group.child(0).text(_COL_DATE), _date_text(1700000000))
        self.assertEqual(group.child(0).text(_COL_FILE), "1217 (2).mp4")
        self.assertEqual(group.child(0).text(_COL_TITLE), "夏季新品合集 第 2 集")
        self.assertEqual(group.child(0).toolTip(_COL_TITLE), "夏季新品合集\n第 2 集")
        self.assertEqual(group.child(1).text(_COL_TITLE), "")
        self.assertEqual(group.toolTip(_COL_TITLE), "夏季新品合集\n第 2 集")
        self.assertEqual(
            group.text(_COL_DATE),
            f"{_date_text(1700000000)} ~ {_date_text(1700086400)}",
        )
        page.close()

    def test_message_manager_download_tab(self):
        from pathlib import Path
        import tempfile

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_mm_")) / "ui.json")
        manager = MessageManagerPage(
            title_page=__import__("tdlib_media_uploader.gui.pages.title_editor", fromlist=["TitlePage"]).TitlePage(preferences=prefs),
            toc_page=__import__("tdlib_media_uploader.gui.pages.toc", fromlist=["TocPage"]).TocPage(preferences=prefs),
            preferences=prefs,
        )
        manager.set_current_tab("download")
        self.assertEqual(manager.extract_button.text(), "读取媒体列表")
        self.assertFalse(manager.options_toggle.isHidden())
        self.assertGreater(
            manager.scan_row.indexOf(manager.options_toggle),
            manager.scan_row.indexOf(manager.extract_button),
        )
        self.assertIn("download", manager.tab_buttons)
        manager.set_current_tab("history")
        self.assertEqual(manager.extract_button.text(), "提取分组与链接")
        manager.close()

    def test_page_shows_per_file_progress_speed_and_pause_button(self):
        from unittest.mock import patch

        from tdlib_media_uploader.gui.pages import media_download as page_module
        from tdlib_media_uploader.gui.pages.media_download import _item_status_text, _speed_text

        self.assertEqual(_speed_text(2 * 1024 * 1024), "2.0 MB/s")
        self.assertEqual(
            _item_status_text({"state": "downloading", "downloaded": 50, "size": 100,
                               "speed_bps": 2 * 1024 * 1024}),
            "50% · 2.0 MB/s",
        )
        self.assertEqual(_item_status_text({"state": "paused", "downloaded": 50, "size": 100}), "暂停 50%")
        self.assertEqual(_item_status_text({"state": "done"}), "已下载")

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_progress_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        item = DownloadItem(
            message_id=1, content_type="messageDocument", file_id=7,
            file_name="x.bin", size=100,
        )
        with patch.object(page_module, "load_download_checkpoint", return_value=None):
            page.set_items([item])
        row = page.tree.topLevelItem(0)
        self.assertEqual(row.text(_COL_STATUS), "待下载")
        page.set_item_progress({
            "message_id": 1, "state": "downloading", "downloaded": 50,
            "size": 100, "speed_bps": 2 * 1024 * 1024,
        })
        self.assertEqual(row.text(_COL_STATUS), "50% · 2.0 MB/s")
        self.assertIsNotNone(row.data(_COL_STATUS, Qt.ItemDataRole.ForegroundRole))
        page.set_busy(True, "download")
        self.assertEqual(page.download_button.text(), "暂停")
        self.assertTrue(page.download_button.isEnabled())
        # The file list must stay enabled while downloading; greying out the
        # tree hides per-file status and prevents scrolling/detail inspection.
        self.assertTrue(page.tree.isEnabled())
        self.assertFalse(row.isDisabled())
        self.assertEqual(row.text(_COL_STATUS), "50% · 2.0 MB/s")
        page.set_paused("已暂停下载")
        self.assertEqual(page.download_button.text(), "开始下载")
        self.assertEqual(page.step1_status.text(), "已暂停下载")
        page.set_item_progress({"message_id": 1, "state": "paused", "downloaded": 50, "size": 100})
        self.assertEqual(row.text(_COL_STATUS), "暂停 50%")
        self.assertIsNone(row.data(_COL_STATUS, Qt.ItemDataRole.ForegroundRole))
        page.set_item_progress({"message_id": 1, "state": "done", "downloaded": 100, "size": 100})
        self.assertEqual(row.text(_COL_STATUS), "已下载")
        page.close()

    def test_selection_controls_top_right_and_download_bottom_right(self):
        from PySide6.QtWidgets import QPushButton

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_bottom_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        page.resize(1080, 760)
        page.show()
        QApplication.processEvents()
        bottom_buttons = page.info_bar.findChildren(QPushButton)
        for button in (page.download_button, page.stop_button):
            self.assertIn(button, bottom_buttons)
        for button in (page.select_all_button, page.select_none_button):
            self.assertNotIn(button, bottom_buttons)
            self.assertIn(button, page.info_splitter.widget(0).findChildren(QPushButton))
        self.assertNotIn(page.protected_hint, page.info_bar.findChildren(QLabel))
        self.assertIn(page.info_status, page.info_bar.findChildren(QLabel))
        from tdlib_media_uploader.gui.components.primitives import Panel
        # The preview area is a single surfaceCard matching title management.
        self.assertIsInstance(page.info_splitter.widget(0), Panel)
        self.assertEqual(page.info_splitter.objectName(), "contentSplitter")
        self.assertIsInstance(page.info_bar, Panel)
        self.assertIs(page.info_bar.parent(), page.info_splitter.widget(1))
        # Selection row sits above the list, right-aligned; primary action below it.
        from PySide6.QtCore import QPoint
        sel_y = page.select_all_button.mapTo(page, QPoint(0, 0)).y()
        bar_y = page.info_bar.mapTo(page, QPoint(0, 0)).y()
        self.assertLess(sel_y, bar_y)
        self.assertGreater(page.download_button.mapTo(page, QPoint(0, 0)).y(), sel_y)
        self.assertGreater(page.select_none_button.mapTo(page, QPoint(0, 0)).x(), page.width() // 2)
        # Status sits in the fixed-height lower row of the footer card, matching
        # the title/directory footers; toolbar chips stay aligned with them.
        self.assertIn(page.step1_status, page.info_bar.findChildren(QLabel))
        self.assertGreater(
            page.step1_status.mapTo(page, QPoint(0, 0)).y(),
            page.download_button.mapTo(page, QPoint(0, 0)).y(),
        )
        self.assertLessEqual(page.info_bar.height(), 100)
        self.assertGreater(page.download_button.mapTo(page, QPoint(0, 0)).x(), page.width() // 2)
        # Inline save-directory shortcut stays ahead of the primary button.
        self.assertIn(page.dir_label, page.info_bar.findChildren(QLabel))
        for widget in (page.choose_dir_button, page.open_dir_button):
            self.assertIn(widget, bottom_buttons)
        for widget in (page.dir_label, page.choose_dir_button, page.open_dir_button):
            self.assertLess(widget.mapTo(page, QPoint(0, 0)).x(), page.download_button.mapTo(page, QPoint(0, 0)).x())
        emitted = []
        page.directory_changed.connect(emitted.append)
        page.set_directory(r"D:\Downloads\Media")
        self.assertEqual(emitted, [r"D:\Downloads\Media"])
        self.assertEqual(page.dir_label.text(), "Media")
        self.assertEqual(page.dir_label.toolTip(), r"D:\Downloads\Media")
        self.assertEqual(page.preferences.get_download_options()["directory"], r"D:\Downloads\Media")
        # Status text is a concise count without duplicated protection wording.
        page.set_status("已扫描 78 条消息，78 个可下载文件")
        self.assertNotIn("按组排列", page.step1_status.text())
        self.assertNotIn("受保护内容", page.step1_status.text())
        self.assertEqual(page.info_status.text(), "已扫描 78 条消息，78 个可下载文件")
        page.close()

    def test_download_hint_stays_fixed_during_worker_progress(self):
        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_fixed_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        page.set_busy(True, "download")
        page.set_status("正在下载所选媒体…")
        page.set_worker_progress("已处理 1/10 条")
        page.set_worker_progress("已处理 9/10 条")
        self.assertEqual(page.step1_status.text(), "正在下载所选媒体…")
        page.set_worker_progress("正在暂停并保存进度…")
        self.assertEqual(page.step1_status.text(), "正在暂停并保存进度…")
        page.set_busy(False)
        page.close()

    def test_tree_columns_resizable_and_selection_aligned(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QHeaderView

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_cols_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        header = page.tree.header()
        self.assertEqual(page.tree.indentation(), 0)
        self.assertFalse(page.tree.rootIsDecorated())
        for column in range(7):
            self.assertEqual(header.sectionResizeMode(column), QHeaderView.ResizeMode.Interactive)
        items = [
            DownloadItem(message_id=1, content_type="messageVideo", file_id=11,
                         file_name="a.mp4", size=100, album_id=55),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="b.mp4", size=200, album_id=55),
        ]
        with patch("tdlib_media_uploader.gui.pages.media_download.load_download_checkpoint", return_value=None):
            page.set_items(items, scanned=2)
        parent = page.tree.topLevelItem(0)
        self.assertTrue(parent.isExpanded())
        self.assertTrue(parent.text(_COL_FILE).startswith("▾ "))
        self.assertEqual(parent.child(0).text(_COL_FILE), "a.mp4")
        page.close()

    def test_bottom_progress_aggregates_monotonically_and_ignores_late_signals(self):
        from unittest.mock import patch
        import tdlib_media_uploader.gui.pages.media_download as page_module

        prefs = UiPreferences(Path(tempfile.mkdtemp(prefix="wb_dl_agg_")) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        items = [
            DownloadItem(message_id=1, content_type="messageVideo", file_id=11,
                         file_name="a.mp4", size=1000),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="b.mp4", size=1000),
        ]
        with patch.object(page_module, "load_download_checkpoint", return_value=None):
            page.set_items(items, scanned=2)
        page.set_source_info(protected=True, source_label="Test")
        self.assertFalse(page.protected_hint.isHidden())
        with patch.object(page_module, "monotonic", return_value=10.0):
            page.set_busy(True, "download")
            self.assertFalse(page.info_progress.isHidden())
            self.assertEqual(page.info_progress.value(), 0)
            page.set_item_progress({"message_id": 1, "state": "downloading",
                                    "downloaded": 500, "size": 1000, "speed_bps": 2 * 1024 * 1024})
            self.assertEqual(page.info_progress.value(), 25)
            self.assertEqual(page.info_speed.text(), "")
            page.set_item_progress({"message_id": 2, "state": "downloading",
                                    "downloaded": 100, "size": 1000, "speed_bps": 1 * 1024 * 1024})
            self.assertEqual(page.info_progress.value(), 30)
            self.assertEqual(page.info_speed.text(), "")
        with patch.object(page_module, "monotonic", return_value=10.6):
            page.set_item_progress({"message_id": 1, "state": "downloading",
                                    "downloaded": 600, "size": 1000, "speed_bps": 2 * 1024 * 1024})
            self.assertGreaterEqual(page.info_progress.value(), 35)
            self.assertTrue(page.info_speed.text().endswith("MB/s"))
        before = page.info_progress.value()
        page.set_item_progress({"message_id": 2, "state": "downloading",
                                "downloaded": 100, "size": 1000, "speed_bps": 0})
        self.assertGreaterEqual(page.info_progress.value(), before)
        page.set_paused("已暂停下载")
        self.assertTrue(page.info_progress.isHidden())
        self.assertEqual(page.info_speed.text(), "")
        # A late queued signal from the worker must not resurrect a stale speed.
        page.set_item_progress({"message_id": 1, "state": "downloading",
                                "downloaded": 900, "size": 1000, "speed_bps": 3.3 * 1024 * 1024})
        self.assertTrue(page.info_progress.isHidden())
        self.assertEqual(page.info_speed.text(), "")
        # Reset back to the pre-scan state hides the hint and restores the hint text.
        page.step1_status.setText("已暂停下载，进度已保留")
        page.reset_source_info()
        self.assertTrue(page.protected_hint.isHidden())
        self.assertEqual(page.step1_status.text(), "选择来源与扫描范围后，读取媒体列表")
        page.close()


class DownloadRetryAndDiagnosticsTests(unittest.TestCase):
    """Coverage for transient-error retries, file_id drift, and failure diagnostics."""

    def _tmp(self):
        return tempfile.mkdtemp(prefix="wb_dl_retry_")

    def test_transient_connection_loss_retries_and_succeeds(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        server_file = root / "server.bin"
        server_file.write_bytes(b"abcdef")
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "downloadFile":
                if len([c for c in calls if c == "downloadFile"]) == 1:
                    raise ConnectionError("connection lost")
                return {"expected_size": 6, "local": {"is_done": True, "path": str(server_file), "downloaded_size": 6}}
            raise AssertionError(query)

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="x.bin", size=6)
        with patch.object(download_backend, "DOWNLOAD_RETRY_BACKOFF_SECONDS", (0.01, 0.01, 0.01)):
            result = download_media(request, [item], options=DownloadOptions(directory=root / "out"))
        self.assertEqual(result.failed, [])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual(calls.count("downloadFile"), 2)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"abcdef")

    def test_retry_exhaustion_keeps_checkpoint_for_resume(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"abc")

        def request(query):
            if query["@type"] == "downloadFile":
                raise TimeoutError("等待 TDLib 下载完成超时")
            return {"expected_size": 6, "local": {"is_done": False, "path": str(temp_file), "downloaded_size": 3}}

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="x.bin", size=6)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01,
                               resume_dir=root / "resume")
        with patch.object(download_backend, "DOWNLOAD_RETRY_BACKOFF_SECONDS", (0.01, 0.01, 0.01)):
            result = download_media(request, [item], options=opts)
        self.assertEqual(len(result.failed), 1)
        checkpoint = load_download_checkpoint(cache, message_id=1, file_id=7, expected_size=6,
                                              resume_dir=root / "resume")
        self.assertIsNotNone(checkpoint)
        self.assertEqual(Path(checkpoint["part_path"]).read_bytes(), b"abc")

    def test_file_id_drift_updates_registry_and_keeps_checkpoint(self):
        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"abc")
        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7, file_name="x.bin", size=6)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01,
                               resume_dir=root / "resume")
        self.assertTrue(save_download_checkpoint(
            cache, message_id=1, file_id=7, expected_size=6, downloaded_size=3,
            temp_path=temp_file, file_name="x.bin", resume_dir=root / "resume",
        ))

        queries = []
        registered = []

        def request(query):
            queries.append(dict(query))
            if query["@type"] == "downloadFile":
                return {"id": 99, "expected_size": 6, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 3,
                }}
            if query["@type"] == "getFile":
                return {"id": 99, "expected_size": 6, "local": {
                    "is_done": True, "path": str(temp_file), "downloaded_size": 6,
                }}
            raise AssertionError(query)

        class Registry:
            def __init__(self):
                self.callbacks = []
                self.removed = []

            def add_update_callback(self, cb):
                self.callbacks.append(cb)

            def remove_update_callback(self, cb):
                self.removed.append(cb)

        registry = Registry()
        result = download_media(request, [item], options=opts, update_registry=registry)
        self.assertEqual(result.failed, [])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual(next(q for q in queries if q["@type"] == "downloadFile").get("offset"), 3)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"abc")
        self.assertEqual(registry.removed, registry.callbacks)
        # A late updateFile carrying TDLib's reassigned id must still be accepted.
        registry.callbacks[0]({"@type": "updateFile", "file": {
            "id": 99, "expected_size": 6, "local": {"is_done": True, "path": str(temp_file), "downloaded_size": 6},
        }})

    def test_failed_file_writes_diagnostic_log(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        item = DownloadItem(message_id=42, content_type="messageDocument", file_id=7,
                            file_name="broken.mp4", size=1024)
        with patch.object(download_backend, "write_app_log") as log:
            result = download_media(
                lambda _query: (_ for _ in ()).throw(TDLibError(400, "File reference expired")),
                [item], options=DownloadOptions(directory=root / "out"),
            )
        self.assertEqual(len(result.failed), 1)
        self.assertTrue(log.called)
        level, message = log.call_args.args
        self.assertEqual(level, "ERROR")
        self.assertIn("broken.mp4", message)
        self.assertIn("File reference expired", message)

    def test_set_result_prefers_completed_file_and_shows_failure_tooltip(self):
        from PySide6.QtWidgets import QApplication
        from tdlib_media_uploader.gui.pages.media_download import _COL_STATUS

        QApplication.instance() or QApplication([])
        prefs = UiPreferences(Path(self._tmp()) / "ui.json")
        page = MediaDownloadPage(preferences=prefs)
        items = [
            DownloadItem(message_id=1, content_type="messageVideo", file_id=11,
                         file_name="ok.mp4", size=100),
            DownloadItem(message_id=2, content_type="messageVideo", file_id=12,
                         file_name="bad.mp4", size=200),
        ]
        page.set_items(items, scanned=2)
        result = DownloadResult(
            downloaded=[Path("ok.mp4")],
            failed=[{"message_id": 1, "name": "ok.mp4", "error": "stale error"},
                    {"message_id": 2, "name": "bad.mp4", "error": "connection lost"}],
            total=2,
        )
        page.set_result(result)
        rows = {page._item_of(page.tree.topLevelItem(i)).message_id: page.tree.topLevelItem(i)
                for i in range(page.tree.topLevelItemCount())}
        self.assertEqual(rows[1].text(_COL_STATUS), "已下载")
        self.assertEqual(rows[2].text(_COL_STATUS), "失败")
        self.assertIn("connection lost", rows[2].toolTip(_COL_STATUS))
        page.close()


class DownloadStallRecoveryTests(unittest.TestCase):
    """Coverage for cancelling wedged TDLib transfers and resuming from real bytes."""

    def _tmp(self):
        return tempfile.mkdtemp(prefix="wb_dl_recover_")

    def test_stalled_transfer_is_cancelled_and_rebuilt_from_checkpoint(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        temp_root = root / "cache" / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        calls = []
        state = {"downloaded": 0, "done": False, "downloads": 0}

        def request(query):
            calls.append(dict(query))
            kind = query["@type"]
            if kind == "downloadFile":
                state["downloads"] += 1
                if state["downloads"] >= 2:
                    temp_file.write_bytes(b"x" * 1000)
                    state["downloaded"] = 1000
                    state["done"] = True
                else:
                    temp_file.write_bytes(b"x" * 100)
                    state["downloaded"] = 100
            elif kind == "getFile":
                pass
            elif kind == "cancelDownloadFile":
                pass
            else:
                raise AssertionError(query)
            return {"expected_size": 1000, "local": {
                "is_done": state["done"], "path": str(temp_file),
                "downloaded_size": state["downloaded"],
            }}

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7,
                            file_name="x.bin", size=1000)
        opts = DownloadOptions(directory=root / "out", cache_dir=root / "cache",
                               poll_interval=0.01, resume_dir=root / "resume")
        with patch.object(download_backend, "STALL_WINDOW_SECONDS", 0.04), \
             patch.object(download_backend, "STALL_MIN_PROGRESS_BYTES", 10), \
             patch.object(download_backend, "STALL_RESTART_MAX", 3), \
             patch.object(download_backend, "STALL_RESTART_BACKOFF_SECONDS", (0.01, 0.01, 0.01, 0.01)), \
             patch.object(download_backend, "DOWNLOAD_TIMEOUT_SECONDS", 10.0):
            result = download_media(request, [item], options=opts)
        self.assertEqual(result.failed, [])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"x" * 1000)
        downloads = [q for q in calls if q["@type"] == "downloadFile"]
        self.assertGreaterEqual(len(downloads), 2)
        self.assertEqual(downloads[1].get("offset"), 100)
        self.assertIn("cancelDownloadFile", [q["@type"] for q in calls])
        self.assertIsNone(load_download_checkpoint(
            root / "cache", message_id=1, file_id=7, expected_size=1000,
            resume_dir=root / "resume",
        ))

    def test_resume_without_checkpoint_uses_existing_temp_size(self):
        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"a" * 300)
        queries = []

        def request(query):
            queries.append(dict(query))
            if query["@type"] == "downloadFile":
                temp_file.write_bytes(b"a" * 1000)
                return {"expected_size": 1000, "local": {
                    "is_done": True, "path": str(temp_file), "downloaded_size": 1000,
                }}
            if query["@type"] == "getFile":
                # TDLib database has no recorded progress, but the temp file does.
                return {"expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 0,
                }}
            raise AssertionError(query)

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7,
                            file_name="x.bin", size=1000)
        result = download_media(
            request, [item],
            options=DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01),
        )
        self.assertEqual(result.failed, [])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"a" * 1000)
        first_download = next(q for q in queries if q["@type"] == "downloadFile")
        self.assertEqual(first_download.get("offset"), 300)

    def test_slow_but_progressing_download_renews_hard_deadline(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        state = {"downloaded": 0}
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "downloadFile":
                return {"expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 0,
                }}
            if query["@type"] == "getFile":
                state["downloaded"] = min(1000, state["downloaded"] + 20)
                temp_file.write_bytes(b"z" * state["downloaded"])
                return {"expected_size": 1000, "local": {
                    "is_done": state["downloaded"] >= 1000,
                    "path": str(temp_file), "downloaded_size": state["downloaded"],
                }}
            raise AssertionError(query)

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7,
                            file_name="x.bin", size=1000)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01)
        with patch.object(download_backend, "DOWNLOAD_TIMEOUT_SECONDS", 0.15), \
             patch.object(download_backend, "STALL_WINDOW_SECONDS", 0.2), \
             patch.object(download_backend, "STALL_MIN_PROGRESS_BYTES", 10):
            result = download_media(request, [item], options=opts)
        self.assertEqual(result.failed, [])
        self.assertEqual(len(result.downloaded), 1)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"z" * 1000)
        self.assertNotIn("cancelDownloadFile", calls)

    def test_checkpoint_uses_actual_temp_size_when_reported_progress_lags(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"a" * 500)

        def request(query):
            if query["@type"] == "downloadFile":
                raise TimeoutError("stalled")
            if query["@type"] == "getFile":
                return {"expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 100,
                }}
            return {}

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7,
                            file_name="x.bin", size=1000)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01,
                               resume_dir=root / "resume")
        with patch.object(download_backend, "DOWNLOAD_RETRY_BACKOFF_SECONDS", (0.01, 0.01, 0.01)):
            result = download_media(request, [item], options=opts)
        self.assertEqual(len(result.failed), 1)
        checkpoint = load_download_checkpoint(cache, message_id=1, file_id=7,
                                              expected_size=1000, resume_dir=root / "resume")
        self.assertIsNotNone(checkpoint)
        self.assertEqual(checkpoint["downloaded_size"], 500)
        self.assertEqual(Path(checkpoint["part_path"]).read_bytes(), b"a" * 500)

    def test_completed_file_with_tdlib_suffix_is_reused(self):
        root = Path(self._tmp())
        cache = root / "cache"
        videos = cache / "videos"
        videos.mkdir(parents=True)
        final = videos / "1204 (2)_(0).mp4"
        final.write_bytes(b"v" * 1000)
        queries = []

        def request(query):
            queries.append(dict(query))
            raise AssertionError("already completed file should not be downloaded")

        item = DownloadItem(message_id=1, content_type="messageVideo", file_id=7,
                            file_name="1204 (2).mp4", size=1000)
        result = download_media(
            request, [item],
            options=DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01),
        )
        self.assertEqual(result.failed, [])
        self.assertEqual((root / "out" / "1204 (2).mp4").read_bytes(), b"v" * 1000)
        self.assertEqual(queries, [])

    def test_all_bytes_received_without_done_flag_finalizes_from_cache(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"a" * 900)
        videos = cache / "videos"
        videos.mkdir(parents=True)
        final = videos / "1204 (2)_(0).mp4"
        final.write_bytes(b"v" * 1000)
        calls = []

        def request(query):
            calls.append(query["@type"])
            if query["@type"] == "downloadFile":
                return {"id": 7, "expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 1000,
                }}
            if query["@type"] == "getFile":
                return {"id": 7, "expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 1000,
                }}
            return {}

        item = DownloadItem(message_id=1, content_type="messageVideo", file_id=7,
                            file_name="1204 (2).mp4", size=1000)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01)
        with patch.object(download_backend, "STALL_WINDOW_SECONDS", 0.05), \
             patch.object(download_backend, "STALL_MIN_PROGRESS_BYTES", 10), \
             patch.object(download_backend, "STALL_RESTART_BACKOFF_SECONDS", (0.01,)), \
             patch.object(download_backend, "DOWNLOAD_FINALIZE_TIMEOUT_SECONDS", 1.0):
            result = download_media(request, [item], options=opts)
        self.assertEqual(result.failed, [])
        self.assertEqual((root / "out" / "1204 (2).mp4").read_bytes(), b"v" * 1000)
        self.assertNotIn("cancelDownloadFile", calls)

    def test_stall_restart_syncs_new_file_id(self):
        from unittest.mock import patch

        root = Path(self._tmp())
        cache = root / "cache"
        temp_root = cache / "temp"
        temp_root.mkdir(parents=True)
        temp_file = temp_root / "7"
        temp_file.write_bytes(b"a" * 400)
        videos = cache / "videos"
        videos.mkdir(parents=True)
        final = videos / "x.bin"
        get_ids = []
        restart_count = {"n": 0}

        def request(query):
            qtype = query["@type"]
            if qtype == "downloadFile":
                restart_count["n"] += 1
                new_id = 8 if restart_count["n"] > 1 else 7
                return {"id": new_id, "expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 400,
                }}
            if qtype == "getFile":
                get_ids.append(query["file_id"])
                if query["file_id"] == 8:
                    final.write_bytes(b"x" * 1000)
                    return {"id": 8, "expected_size": 1000, "local": {
                        "is_done": True, "path": str(final), "downloaded_size": 1000,
                    }}
                return {"id": 7, "expected_size": 1000, "local": {
                    "is_done": False, "path": str(temp_file), "downloaded_size": 400,
                }}
            return {}

        item = DownloadItem(message_id=1, content_type="messageDocument", file_id=7,
                            file_name="x.bin", size=1000)
        opts = DownloadOptions(directory=root / "out", cache_dir=cache, poll_interval=0.01)
        with patch.object(download_backend, "STALL_WINDOW_SECONDS", 0.05), \
             patch.object(download_backend, "STALL_MIN_PROGRESS_BYTES", 10), \
             patch.object(download_backend, "STALL_RESTART_BACKOFF_SECONDS", (0.01,)):
            result = download_media(request, [item], options=opts)
        self.assertEqual(result.failed, [])
        self.assertIn(8, get_ids)
        self.assertEqual((root / "out" / "x.bin").read_bytes(), b"x" * 1000)


if __name__ == "__main__":
    unittest.main()
