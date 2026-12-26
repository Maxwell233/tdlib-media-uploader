"""Only TDLib owns its partial files. All retries happen before sending anything."""

from __future__ import annotations

import errno
from pathlib import Path
import threading
import time

from ..core.logging import write_app_log
from ..i18n import label as L
from .tdlib_common import TDLibError, TDLibSessionClosed
from .transfers import check_item, request

BACKOFF = (1, 3)


def transient(exc):
    if isinstance(exc, (InterruptedError, TDLibSessionClosed, PermissionError)):
        return False
    if isinstance(exc, TDLibError):
        return exc.code in (408, 500, 502, 503, 504)
    return isinstance(exc, (TimeoutError, ConnectionError)) or (
        isinstance(exc, OSError)
        and exc.errno
        in (
            errno.ENETDOWN,
            errno.ENETUNREACH,
            errno.EHOSTUNREACH,
            errno.ETIMEDOUT,
        )
    )


def diagnostic(item, exc, retries, *, retrying=False):
    # Raw errors may include full paths, private captions or links.
    code = getattr(exc, "code", None) or getattr(exc, "errno", None)
    write_app_log(
        "WARNING" if retrying else "ERROR",
        f"mid={item['mid']} retries={retries} error={type(exc).__name__} code={code}",
        source="download",
    )


def cached(info):
    """Accept only the completed, exact path in a freshly read message."""
    if not (
        info.get("local_done")
        and info.get("uid")
        and info.get("local_path")
        and info.get("size", 0) > 0
    ):
        return None
    path = Path(info["local_path"])
    try:
        if (
            path.is_absolute()
            and not path.is_symlink()
            and path.is_file()
            and path.stat().st_size == info["size"]
        ):
            return path
    except OSError:
        pass
    return None


def changed():
    return ValueError(
        L("下载文件标识已改变，请重新扫描", "File identity changed. Scan again.")
    )


def refresh(client, job, item, prior, stop, progress):
    from .media_download import media_file_info

    if request(client, {"@type": "getMe"}, stop, progress)["id"] != job["account"]:
        raise changed()
    raw, _ = check_item(client, job, item, stop, progress)
    fresh = media_file_info(raw)
    if not fresh or not fresh["file_id"] or fresh["uid"] != prior["uid"]:
        raise changed()
    if fresh["file_id"] != prior["file_id"] and not fresh["uid"]:
        raise changed()
    if fresh["size"] and prior["size"] and fresh["size"] != prior["size"]:
        raise changed()
    return fresh


class FileUpdates:
    """Buffer just the latest file state. Never run disk or UI work on the receiver."""

    def __init__(self, client, file_id):
        self.client = client
        self.file_id = file_id
        self.condition = threading.Condition()
        self.latest = None
        self.enabled = callable(
            getattr(client, "add_update_callback", None)
        ) and callable(getattr(client, "remove_update_callback", None))

    def __enter__(self):
        if self.enabled:
            self.client.add_update_callback(self.receive)
        return self

    def __exit__(self, *args):
        if self.enabled:
            self.client.remove_update_callback(self.receive)

    def receive(self, update):
        if update.get("@type") != "updateFile":
            return
        state = update.get("file") or {}
        with self.condition:
            if state.get("id") == self.file_id:
                # A stale progress event must not overwrite an unread completion.
                if self.latest and self.latest.get("local", {}).get(
                    "is_downloading_completed"
                ):
                    return
                self.latest = state
                self.condition.notify()

    def switch(self, file_id):
        with self.condition:
            self.file_id = file_id
            self.latest = None

    def next(self, stop, timeout):
        end = time.monotonic() + timeout
        with self.condition:
            while self.latest is None:
                if stop():
                    raise InterruptedError
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return None
                self.condition.wait(min(remaining, 0.15))
            state, self.latest = self.latest, None
            return state
