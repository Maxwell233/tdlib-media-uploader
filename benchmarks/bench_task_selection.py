"""Time first render and hot selection on the real task model, using synthetic paths."""

from argparse import ArgumentParser
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from bench_large_preview_queue import preview, UploadTask, QApplication
from tdlib_media_uploader.gui.pages.task import TaskPage


def measure(app, count):
    draft = preview(Path.cwd() / "simulated", count)
    start = perf_counter()
    task = UploadTask.from_preview("image", draft, SimpleNamespace())
    built = perf_counter()
    page = TaskPage()
    page.resize(1100, 750)
    start_render = perf_counter()
    page.show_queue(SimpleNamespace(tasks=(task,), paused=True, error=None, blocked_reason=None))
    page.show()
    app.processEvents()
    shown = perf_counter()
    samples = []
    for i in range(20):
        row = (len(task.plans) - 1) * i // 19
        then = perf_counter()
        page.albums.setCurrentItem(page.albums.topLevelItem(row))
        task.album_retry_policy(task.plans[row].key)
        app.processEvents()
        samples.append(1000 * (perf_counter() - then))
    print(
        f"{count} files | build {built - start:.2f}s | render {1000 * (shown - start_render):.1f}ms | "
        f"selection {median(samples):.2f}ms | materialized {len(page._album_rows)}/{len(task.plans)}",
        flush=True,
    )
    assert len(page._album_rows) < len(task.plans) or count <= 1000
    page.close()
    page.deleteLater()


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--files", type=int, nargs="+", default=[1000, 10000, 50000, 100000])
    app = QApplication([])
    for n in parser.parse_args().files:
        measure(app, n)
