"""Build large immutable manifests off the GUI thread."""

from time import monotonic
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QProgressDialog, QMessageBox
from ..config.snapshot import snapshot_config
from ..core.archive import duplicates, options
from ..i18n import label as L
from ..upload.queue import UploadTask
from .target_lookup import TargetLookupWorker


def freeze(draft):
    return {
        **draft,
        "target": dict(draft["target"]),
        "plans": tuple(draft["plans"]),
        "skipped_album_keys": tuple(draft.get("skipped_album_keys", ())),
        "caption_overrides": dict(draft.get("caption_overrides", {})),
        "groups": [
            {"album_plans": [{"key": a["key"], "caption": dict(a["caption"])} for a in g["album_plans"]]}
            for g in draft["groups"]
        ],
    }


def background(host, title, action, done, *, committing=False):
    worker = TargetLookupWorker(action, host)
    host._target_check_worker = worker
    progress = QProgressDialog(title, L("取消", "Cancel"), 0, 0, host)
    progress.setWindowModality(Qt.WindowModal if committing else Qt.NonModal)
    progress.setMinimumDuration(0)
    if committing:
        progress.setCancelButton(None)
        host.queue.committing = True
    else:
        progress.canceled.connect(worker.request_stop)

    def finish():
        host._target_check_worker = None
        progress.blockSignals(True)
        progress.close()
        progress.deleteLater()
        worker.deleteLater()
        if committing:
            host.queue.committing = False
            host.queue.changed.emit()
        if host._close_after_target_check:
            host._close_after_target_check = False
            host.request_exit()
        elif worker.error and not worker.cancelled.is_set():
            QMessageBox.warning(host, title, str(worker.error))
        elif not worker.cancelled.is_set() or committing and worker.result:
            done(worker.result)
        if committing:
            host.queue.schedule()

    worker.finished.connect(finish, Qt.QueuedConnection)
    progress.show()
    worker.start()


def build(host, page, draft, kind, cfg, revision):
    frozen, config = freeze(draft), snapshot_config(cfg, immutable=True)
    records = tuple(host.history_page._all_records)
    limit, account = page.caption_limit, host.telegram_session.account_id

    def work(cancelled):
        task = UploadTask.from_preview(kind, frozen, config, caption_limit=limit, cancelled=cancelled)
        task = task.with_runtime(account_id=account or 0)
        task._index["estimate"] = estimates(task, frozen.get("pending_bytes", 0), records, config)
        task._index["warnings"] = duplicates(
            task, fingerprints=options().get("sample", False), cancelled=cancelled
        )
        return task

    def ready(task):
        if (
            page.result is draft
            and revision == page.draft_revision
            and (host.telegram_session.account_id or 0) == task.account_id
        ):
            host._validate_draft(page, draft, revision, task)
        else:
            host.statusBar().showMessage(
                L("预览或账号已变化，请重新入队", "Draft or account changed. Queue again.")
            )

    background(host, L("正在构建任务并核对历史…", "Building task and checking history…"), work, ready)


def commit(host, task, done, *, watch_rule=None):
    def save(cancelled):
        if cancelled():
            return False
        if watch_rule:
            host.queue.store.enqueue(task, watch_rule=watch_rule)
        else:
            host.queue.store.enqueue(task)
        return True

    background(
        host,
        L("正在保存任务…", "Saving task…"),
        save,
        lambda saved: done() if saved else None,
        committing=True,
    )


def estimates(task, size, records, config=None):
    from .tools import format_size, format_eta
    from ..upload.disk_budget import estimate
    from ..upload.staging import LocalStager
    from ..config import paths
    from .config_service import get_config
    from shutil import disk_usage

    stager = LocalStager(config or get_config())
    peak = max((sum(estimate(p, stager, paths.CACHE_DIR).values()) for p in task.plans), default=0)
    text = L("单组临时空间估算 ", "Estimated per-Album temp ") + format_size(peak)
    try:
        text += L(" · 数据盘可用 ", " · Free on data volume ") + format_size(disk_usage(paths.DATA_DIR).free)
    except OSError:
        pass
    history = [r for r in records if r.get("kind") == task.kind]
    rates = [
        r["bytes_per_second"]
        for r in history
        if type(r.get("bytes_per_second")) is int and r["bytes_per_second"] > 0
    ]
    samples = [
        r
        for r in history
        if all(type(r.get(k)) is int and r[k] > 0 for k in ("transfer_bytes", "confirmed_bytes"))
    ]
    ratio = (
        (sum(r["transfer_bytes"] for r in samples) / sum(r["confirmed_bytes"] for r in samples))
        if samples
        else 1.0
    )
    text += L("\n预计传输量 ", "\nEstimated transfer ") + format_size(round(size * ratio))
    if not samples:
        text += L("（按源文件）", " (source size)")
    if rates:
        rate = sum(rates) / len(rates)
        task._index["seconds"] = size / rate
        text += L(" · 历史处理速度 ", " · Historical throughput ") + format_size(int(rate)) + "/s"
        text += L(" · 预计用时 ", " · ETA ") + format_eta(size / rate)
    video = sum(
        i.media_kind == "video" and i.path.suffix.lower() not in {".mp4", ".mov", ".m4v"} for i in task.items
    )
    photos = sum(
        i.media_kind == "image" and i.path.suffix.lower() not in {".jpg", ".jpeg"} for i in task.items
    )
    text += L(" · 可能封装 / 图片转换 ", " · Potential remux / photo conversion ") + f"{video} / {photos}"
    return text


def mark_start(host):
    host.transfer_started = monotonic()
    host.transfer_elapsed = host.observed_transfer = 0
