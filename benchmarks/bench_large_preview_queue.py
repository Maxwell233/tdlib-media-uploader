"""Measure offscreen preview and durable queue operations on synthetic media."""

import argparse
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tdlib_media_uploader.core.models import AlbumPlan, FileSnapshot, MediaItem, ScanResult
from tdlib_media_uploader.core.uploader_database import UploaderDatabase
from tdlib_media_uploader.gui.integration import V2ScanBundle
from tdlib_media_uploader.gui.models import scan_result
from tdlib_media_uploader.gui.pages.upload import UploadPage
from tdlib_media_uploader.upload.queue import UploadTask
from tdlib_media_uploader.upload.queue_store import UploadQueue

TARGET = {"target_mode": "channel", "chat_id": -100123}


def preview(root, count):
    paths = [root / f"photo-{index:06d}.jpg" for index in range(count)]
    items = tuple(
        MediaItem(path, root, "image", FileSnapshot(str(path), 8192, index))
        for index, path in enumerate(paths)
    )
    plans = []
    for offset in range(0, count, 10):
        members = items[offset:offset + 10]
        number = offset // 10 + 1
        plans.append(AlbumPlan(str(number), "image", root, "", number, members, members, "", TARGET))
    bundle = V2ScanBundle("image", root, TARGET, None, None, None, ScanResult(items), tuple(plans))
    return scan_result(bundle, caption_store_factory=lambda _kind: SimpleNamespace(get=lambda *_args: {}))


def elapsed_ms(operation):
    start = perf_counter()
    operation()
    return (perf_counter() - start) * 1000


def measure(app, count):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        result = preview(root / "media", count)
        page = UploadPage("image")
        page.show()

        def first_preview():
            page.set_result(result)
            app.processEvents()

        def search():
            page._filter_preview()
            app.processEvents()

        first_ms = elapsed_ms(first_preview)
        initial_file_rows = len(page._file_rows)
        page.search_edit.setText(f"photo-{count - 1:06d}")
        search_ms = elapsed_ms(search)
        page.search_timer.stop()
        assert page.tree.model().rowCount() == 1
        page.close()
        page.deleteLater()

        database = UploaderDatabase(root / "uploader.db")
        queue_file = root / "upload_queue.json"
        store = UploadQueue(queue_file, database=database)
        for draft in (result, preview(root / "other", 1)):
            store.enqueue(UploadTask.from_preview("image", draft, SimpleNamespace()))
        pause_ms = elapsed_ms(lambda: store.set_paused(True))
        sort_ms = elapsed_ms(lambda: store.move_to_top(store.tasks[-1].task_id))
        reopen_ms = elapsed_ms(lambda: UploadQueue(queue_file, database=database))
        return first_ms, search_ms, pause_ms, sort_ms, reopen_ms, initial_file_rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, nargs="+", default=[1000, 10000])
    parser.add_argument("--repeat", type=int, default=5)
    options = parser.parse_args()
    if options.repeat < 1 or min(options.files) < 1:
        parser.error("file and repeat counts must be positive")
    app = QApplication([])
    for count in options.files:
        first, search, pause, sort, reopen, rows = map(median, zip(*(
            measure(app, count) for _ in range(options.repeat)
        )))
        print(f"{count:,} files: preview {first:.1f} ms, search {search:.1f} ms, "
              f"pause {pause:.1f} ms, sort {sort:.1f} ms, reopen {reopen:.1f} ms, "
              f"initial file rows {int(rows)}")
