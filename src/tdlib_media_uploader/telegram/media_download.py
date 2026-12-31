"""Resume via the TDLib file database. Publish only verified files, never replace a user file."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import re
import hashlib
import os
import threading
import time
from typing import Any, Mapping
from ..i18n import label as L
from . import download_recovery as recovery
from .tdlib_common import TDLibError, TDLibCancelled
from .transfers import check_item, identity, request, wait

CONTENT_FILE_PATHS: dict[str, tuple[str, str]] = {
    "messageVideo": ("video", "video"),
    "messageAnimation": ("animation", "animation"),
    "messageDocument": ("document", "document"),
    "messageAudio": ("audio", "audio"),
    "messageVoiceNote": ("voice_note", "voice"),
    "messageVideoNote": ("video_note", "video"),
}
CONTENT_TYPE_LABELS: dict[str, str] = {
    "messagePhoto": "图片",
    "messageVideo": "视频",
    "messageAnimation": "动图",
    "messageDocument": "文件",
    "messageAudio": "音频",
    "messageVoiceNote": "语音",
    "messageVideoNote": "圆形视频",
}
CONTENT_EXTENSIONS: dict[str, str] = {
    "messagePhoto": ".jpg",
    "messageVideo": ".mp4",
    "messageAnimation": ".mp4",
    "messageDocument": ".bin",
    "messageAudio": ".mp3",
    "messageVoiceNote": ".ogg",
    "messageVideoNote": ".mp4",
}
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def media_file_info(message: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract the primary downloadable file from a TDLib ``message``."""
    if not isinstance(message, Mapping):
        return None
    content = message.get("content")
    if not isinstance(content, Mapping):
        return None
    content_type = str(content.get("@type") or "")
    caption_obj = content.get("caption")
    caption = caption_obj.get("text", "") if isinstance(caption_obj, Mapping) else ""
    base: dict[str, Any] = {
        "message_id": _int(message.get("id")),
        "content_type": content_type,
        "date": _int(message.get("date")),
        "album_id": _int(message.get("media_album_id")),
        "caption": str(caption or ""),
    }

    def local_info(payload: Mapping[str, Any]) -> dict[str, Any]:
        local = payload.get("local")
        if not isinstance(local, Mapping):
            local = {}
        return {
            "can_download": local.get("can_be_downloaded") is True
            or local.get("is_downloading_completed") is True,
            "local_path": str(local.get("path") or ""),
            "local_done": local.get("is_downloading_completed") is True,
            "uid": (payload.get("remote") or {}).get("unique_id") or "",
        }

    if content_type == "messagePhoto":
        photo = content.get("photo")
        if not isinstance(photo, Mapping):
            return None
        sizes = [s for s in (photo.get("sizes") or ()) if isinstance(s, Mapping)]
        if not sizes:
            return None
        largest = max(sizes, key=lambda s: _int(s.get("width")) * _int(s.get("height")))
        payload = (
            largest.get("photo") if isinstance(largest.get("photo"), Mapping) else None
        )
        if not isinstance(payload, Mapping):
            return None
        return {
            **base,
            **local_info(payload),
            "file_id": _int(payload.get("id")),
            "size": _int(payload.get("size")),
            "file_name": "",
            "mime_type": str(payload.get("mime_type") or "image/jpeg"),
        }
    path = CONTENT_FILE_PATHS.get(content_type)
    if path is None:
        return None
    wrapper = content.get(path[0])
    if not isinstance(wrapper, Mapping):
        return None
    payload = wrapper.get(path[1])
    if not isinstance(payload, Mapping):
        return None
    file_id = _int(payload.get("id"))
    if file_id <= 0:
        return None
    # file_name / mime_type live on the media descriptor (video, animation,
    # document, audio, voiceNote), not on the nested file object.
    raw_name = wrapper.get("file_name") or payload.get("file_name")
    mime_type = wrapper.get("mime_type") or payload.get("mime_type")
    return {
        **base,
        **local_info(payload),
        "file_id": file_id,
        "size": _int(payload.get("size")),
        "file_name": str(raw_name or "").strip(),
        "mime_type": str(mime_type or ""),
    }


def sanitize_filename(name: str) -> str:
    """Return a Windows-safe single file name component."""
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = _INVALID_CHARS.sub("_", text)
    text = "".join(" " if ch in "\r\n\t" else ch for ch in text).strip()
    text = text.rstrip(". ")
    stem, dot, suffix = text.rpartition(".")
    if dot and stem and len(suffix) <= 8 and suffix.isalnum():
        base, ext = stem, dot + suffix
    else:
        base, ext = text, ""
    base = base.strip().rstrip(". ")
    if base.upper() in _RESERVED_NAMES:
        base = "_" + base
    if not base:
        base = "media"
    return (base[:120] + ext)[:160]


def digest(path, stop):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024**2):
            if stop():
                raise InterruptedError
            value.update(chunk)
    return value.hexdigest()


def publish(part, folder, name, stop):
    # Exclusive creation also protects files written by another instance.
    path = folder / sanitize_filename(name)
    for n in range(1, 10001):
        dest = path if n == 1 else path.with_name(f"{path.stem}_{n}{path.suffix}")
        try:
            os.link(part, dest)
            return dest
        except FileExistsError:
            continue
        except OSError:
            try:
                handle = dest.open("xb")
            except FileExistsError:
                continue
            try:
                with handle, part.open("rb") as stream:
                    while block := stream.read(1024**2):
                        if stop():
                            raise InterruptedError
                        handle.write(block)
                    handle.flush()
                    os.fsync(handle.fileno())
                return dest
            except BaseException:
                dest.unlink(missing_ok=True)
                raise
    raise FileExistsError(name)


class Progress:
    def __init__(self, rows, report, on_progress=None):
        self.on_progress = on_progress
        self.dirty = {}
        self.report = report
        self.total = sum(i["size"] for i, *_ in rows) if all(i["size"] for i, *_ in rows) else 0
        self.counts = {i["mid"]: i["size"] if s == "done" else 0 for i, s, *_ in rows}
        self.lock = threading.Lock()
        self.last = time.monotonic()
        self.amount = sum(self.counts.values())
        self.amount_now = self.amount
        self.speed = 0.0

    def update(self, item, amount, *, final=False):
        with self.lock:
            mid = item["mid"]
            self.amount_now += max(0, amount - self.counts[mid])
            self.counts[mid] = max(self.counts[mid], amount)
            self.dirty[mid] = (self.counts[mid], item["size"], final)
            now = time.monotonic()
            elapsed = now - self.last
            if elapsed < 0.5 and not final:
                return
            size = self.amount_now
            if elapsed >= 0.5:
                self.speed = 0.6 * self.speed + 0.4 * (size - self.amount) / elapsed
                self.amount, self.last = size, now
            if self.on_progress:
                self.on_progress(size, self.total, self.speed, self.dirty)
                self.dirty = {}
            total = f"{self.total / 2**20:.1f}" if self.total else "?"
            expected = f"{item['size'] / 2**20:.1f}" if item["size"] else "?"
            self.report(
                f"{size / 2**20:.1f} / {total} MiB   ·   {self.speed / 2**20:.2f} MiB/s"
                f"   ·   #{item['mid']} {amount / 2**20:.1f} / {expected} MiB"
            )


def fetch(
    client, info, stop, progress, tick, *, stall=120, job=None, item=None, on_retry=None
):
    """Retry reads only. Offset zero requests the complete file, including holes.

    TDLib tracks verified download ranges itself. Neither a file's length nor
    downloaded_size tells us how many contiguous bytes it contains.
    """
    for attempt in range(len(recovery.BACKOFF) + 1):
        if stop():
            raise InterruptedError
        try:
            if attempt and job is not None:
                info = recovery.refresh(client, job, item, info, stop, progress)
            path = recovery.cached(info)
            if path:
                tick(info["size"])
                return path
            with recovery.FileUpdates(client, info["file_id"]) as updates:
                try:
                    return _receive(
                        client, job, item, info, stop, progress, tick, stall, updates
                    )
                except BaseException:
                    try:
                        client.request_target_info(
                            {
                                "@type": "cancelDownloadFile",
                                "file_id": updates.file_id,
                                "only_if_pending": False,
                            }
                        )
                    except (RuntimeError, OSError):
                        pass
                    raise
        except (OSError, TDLibError) as exc:
            if (
                stop()
                or attempt == len(recovery.BACKOFF)
                or not recovery.transient(exc)
            ):
                raise
            if on_retry:
                on_retry(attempt + 1, exc)
            if item:
                recovery.diagnostic(item, exc, attempt + 1, retrying=True)
            progress(
                L("下载重试", "Retry download")
                + f" {attempt + 1}/{len(recovery.BACKOFF)} · #{info.get('message_id', '')}"
            )
            wait(recovery.BACKOFF[attempt], stop, progress)
    raise AssertionError("unreachable")


def _receive(client, job, item, info, stop, progress, tick, stall, updates):
    state = request(
        client,
        {
            "@type": "downloadFile",
            "file_id": info["file_id"],
            "priority": 16,
            "offset": 0,
            "limit": 0,
            "synchronous": False,
        },
        stop,
        progress,
    )
    deadline = time.monotonic() + stall
    previous = -1
    poll_due = time.monotonic() + 2
    while True:
        if stop():
            raise InterruptedError
        if info["uid"] and (state.get("remote") or {}).get("unique_id") != info["uid"]:
            raise recovery.changed()
        if state.get("id") != info["file_id"]:
            if not info["uid"] or job is None or not state.get("id"):
                raise recovery.changed()
            info = recovery.refresh(client, job, item, info, stop, progress)
            if info["file_id"] != state["id"]:
                raise recovery.changed()
            updates.switch(state["id"])
        if info["size"] and state.get("size") and info["size"] != state["size"]:
            raise recovery.changed()
        local = state["local"]
        amount = local.get("downloaded_size", 0)
        if amount > previous:
            previous = amount
            deadline = time.monotonic() + stall
            poll_due = time.monotonic() + 2
            tick(amount)
        if local.get("is_downloading_completed") is True and local.get("path"):
            source = Path(local["path"])
            actual = source.stat().st_size
            expected = info["size"] or state.get("size") or amount
            if not source.is_file() or not actual or actual != expected:
                raise ValueError(L("下载大小不符", "Incomplete download"))
            return source
        if local.get("can_be_downloaded") is False and not local.get(
            "is_downloading_active"
        ):
            raise PermissionError(
                L("TDLib 无法下载此文件", "TDLib cannot download this file")
            )
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(
                L("下载停滞，可继续任务", "Download stalled. Resume the job.")
            )
        if updates.enabled:
            # Repeated stale events must not starve authoritative getFile checks.
            interval = min(poll_due - time.monotonic(), left)
            state = updates.next(stop, interval) if interval > 0 else None
            if state is not None:
                continue
        else:
            wait(min(0.5, left), stop, progress)
        state = request(
            client, {"@type": "getFile", "file_id": info["file_id"]}, stop, progress
        )
        poll_due = time.monotonic() + 2


def download(client, journal, job, stop, report, *, on_progress=None, on_status=None):
    folder = Path(job["directory"])
    if not folder.is_absolute():
        raise ValueError(str(folder))
    folder.mkdir(parents=True, exist_ok=True)
    rows = journal.rows(job)
    def lookup(item):
        keys = [identity(job, item)]
        if item["uid"] and item["size"]:
            keys.append(identity(job, dict(item, size=0)))
        with journal.db() as db:
            for key in keys:
                saved = db.execute("SELECT path,checksum FROM downloads WHERE identity=?", (key,)).fetchone()
                if saved:
                    return saved
        return None

    def verified(saved, size):
        if not saved:
            return False
        path = Path(saved[0])
        return (path.parent == folder and path.is_file() and not path.is_symlink()
                and (not size or path.stat().st_size == size) and digest(path, stop) == saved[1])

    for item, status, *_ in rows:
        if stop():
            return
        if status == "done":
            try:
                if verified(lookup(item), item["size"]):
                    continue
            except InterruptedError:
                return
            except OSError:
                pass
            journal.update(job, item, "pending")
    rows = journal.rows(job)
    meter = Progress(rows, report, on_progress)
    locks = [threading.Lock() for _ in range(32)]
    from ..config import paths
    from ..upload.disk_budget import DiskBudget
    from ..core.archive import options

    settings = options()

    def one(item):
        if stop():
            return
        retries = 0

        def retry(count, exc):
            nonlocal retries
            retries = count
            if on_status:
                on_status(item["mid"], "retry", str(exc), retries)

        key = identity(job, item)
        budget = DiskBudget(None, paths.DATA_DIR, settings, report)
        try:
            raw, _ = check_item(client, job, item, stop, report)
            info = media_file_info(raw)
            if not info or not info["file_id"]:
                raise ValueError("Missing media")
            saved = lookup(item)
            if saved and job.get("skip", True) and info["uid"]:
                prior = Path(saved[0])
                if verified(saved, info["size"]):
                    journal.update(job, item, "done", prior)
                    meter.update(item, prior.stat().st_size, final=True)
                    return
            size = info["size"] or 2**20
            if not budget.reserve_paths(
                key, [(folder, size), (paths.TDLIB_FILES_DIR, size)]
            ):
                raise OSError(L("磁盘空间不足", "Insufficient disk space"))
            # Stable IDs also serialize two messages whose TDLib IDs are being remapped.
            with locks[hash(info["uid"] or info["file_id"]) % len(locks)]:
                source = fetch(
                    client,
                    info,
                    stop,
                    report,
                    lambda n: meter.update(item, n),
                    job=job,
                    item=item,
                    on_retry=retry,
                )
                if stop():
                    raise InterruptedError
                suffix = CONTENT_EXTENSIONS.get(item["kind"], ".bin")
                stamp = datetime.fromtimestamp(item["date"]).strftime("%Y%m%d_%H%M%S")
                name = item["name"] or f"{stamp}_{item['mid']}{suffix}"
                from tempfile import NamedTemporaryFile

                with NamedTemporaryFile(
                    dir=folder, prefix=".tdlib-", suffix=".part", delete=False
                ) as temporary:
                    part = Path(temporary.name)
                try:
                    value = hashlib.sha256()
                    with source.open("rb") as stream, part.open("wb") as out:
                        while block := stream.read(2**20):
                            if stop():
                                raise InterruptedError
                            value.update(block)
                            out.write(block)
                        out.flush()
                        os.fsync(out.fileno())
                    if (
                        part.stat().st_size != (info["size"] or source.stat().st_size)
                        or digest(part, stop) != value.hexdigest()
                    ):
                        raise ValueError("Checksum mismatch")
                    dest = publish(part, folder, name, stop)
                    with journal.db() as db:
                        db.execute(
                            "INSERT OR REPLACE INTO downloads VALUES(?,?,?)",
                            (key, str(dest), value.hexdigest()),
                        )
                    journal.update(job, item, "done", dest)
                    meter.update(item, dest.stat().st_size, final=True)
                finally:
                    part.unlink(missing_ok=True)
        except Exception as exc:
            paused = stop() or isinstance(exc, (InterruptedError, TDLibCancelled))
            state = "pending" if paused else "failed"
            if not paused:
                recovery.diagnostic(item, exc, retries)
            detail = str(exc) or type(exc).__name__
            if retries:
                detail = L("已重试 ", "Retries ") + f"{retries} · {detail}"
            journal.update(job, item, state, detail)
            if on_status:
                on_status(item["mid"], state, detail, retries)
        finally:
            budget.release(key)

    with ThreadPoolExecutor(
        max_workers=max(1, min(8, job.get("concurrent", 2)))
    ) as pool:
        futures = [pool.submit(one, i) for i, status, *_ in rows if status != "done"]
        for future in as_completed(futures):
            if not future.cancelled():
                future.result()
            if stop():
                for other in futures:
                    other.cancel()
                break
