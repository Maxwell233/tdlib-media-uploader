"""Optional HTTPS delivery. Resolve secret endpoints only at send time."""

import json
import os
import time
from urllib.parse import urlsplit, urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request
from ..core.archive import database
from ..core.filesystem import stable_path


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def recipient(settings):
    from hashlib import sha256
    identity = [settings.get("provider"), os.getenv("TDLIB_UPLOADER_WEBHOOK", "")]
    if settings.get("provider") == "Telegram Bot":
        identity.append(os.getenv("TDLIB_UPLOADER_NOTIFY_CHAT", ""))
    return sha256(json.dumps(identity).encode()).hexdigest()


def retry(settings):
    with database().write() as db:
        db.execute("UPDATE notification_events SET due=0, attempts=0 "
                   "WHERE attempts>0 AND json_extract(payload,'$._recipient')=?", (recipient(settings),))



def enqueue(task, sent, settings, *, drained=False, elapsed=0):
    mode = settings.get("notify")
    if not mode or task.outcome in ("WINDOW_CLOSED", "CANCELLED"):
        return
    if mode == "errors" and task.status.value == "COMPLETED" or mode == "drained" and not drained:
        return
    # Deliberately omit titles, paths, account, destination and raw exception text.
    body = dict(
        status=task.outcome,
        files=len(set(task.known_confirmed).union(sent)),
        newly_confirmed=len(sent),
        _recipient=recipient(settings),
        total=len(task.items),
        media=task.kind,
        bytes=sum(i.snapshot.size for i in task.items if stable_path(i.path) in sent),
        drained=drained,
    )
    if elapsed > 0:
        body.update(seconds=round(elapsed, 2), bytes_per_second=int(body["bytes"] / elapsed))
    with database().write() as db:
        db.execute(
            "INSERT INTO notification_events(kind,payload) VALUES (?,?)",
            (settings["provider"], json.dumps(body)),
        )


def deliver(settings):
    with database().read() as db:
        row = db.execute(
            "SELECT id,kind,payload,attempts FROM notification_events WHERE due<=? AND kind=? AND attempts<5 "
            "ORDER BY id LIMIT 1",
            (time.time(), settings.get("provider")),
        ).fetchone()
    if not row:
        return
    key, provider, payload, attempts = row
    if settings.get("provider") != provider or not settings.get("notify"):
        return
    body = json.loads(payload)
    mode = settings.get("notify")
    if (body.pop("_recipient", None) != recipient(settings)
            or mode == "errors" and body["status"] in ("COMPLETED", "SKIPPED")
            or mode == "drained" and not body.get("drained")):
        with database().write() as db:
            db.execute("UPDATE notification_events SET attempts=5 WHERE id=?", (key,))
        return
    try:
        url = os.environ.get("TDLIB_UPLOADER_WEBHOOK", "")
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise ValueError
        title = "TDLib Media Uploader"
        text = (
            f"{title} · {body['status']} · {body['files']}/{body['total']} · {body['bytes'] / 2**20:.1f} MiB"
        )
        if "seconds" in body:
            text += f" · {body['seconds']:.1f}s · {body['bytes_per_second'] / 2**20:.2f} MiB/s"
        content_type = "application/json"
        if provider == "Synology Chat":
            data = urlencode({"payload": json.dumps({"text": text})}).encode()
            content_type = "application/x-www-form-urlencoded"
        elif provider == "Telegram Bot":
            data = json.dumps({"chat_id": os.environ["TDLIB_UPLOADER_NOTIFY_CHAT"], "text": text}).encode()
        elif provider == "Bark":
            data = json.dumps({"title": title, "body": text}).encode()
        else:
            data = json.dumps(body).encode()
        request = Request(url, data, {"Content-Type": content_type})
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            if not 200 <= response.status < 300:
                raise ValueError
            if provider in ("Telegram Bot", "Synology Chat", "Bark"):
                result = json.loads(response.read(65536))
                if not (result.get("ok") or result.get("success") or result.get("code") == 200):
                    raise ValueError
    except Exception:
        with database().write() as db:
            db.execute(
                "UPDATE notification_events SET attempts=attempts+1,due=? WHERE id=?",
                (time.time() + 30 * 2**attempts, key),
            )
        return False
    with database().write() as db:
        db.execute("DELETE FROM notification_events WHERE id=?", (key,))
    return True
