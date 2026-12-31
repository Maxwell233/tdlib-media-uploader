"""Account-bound transfer journal. Never replay a possibly accepted send."""

from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4


from ..i18n import label as L


def request(client, query, stop, progress, *, timeout=600):
    from .tdlib_common import TDLibError

    deadline = time.monotonic() + timeout
    backoff = 1
    while True:
        if stop():
            raise InterruptedError
        try:
            return client.request_target_info(query, cancelled=stop)
        except TDLibError as exc:
            if exc.code not in (420, 429) and exc.retry_after is None:
                raise
            delay = max(1, exc.retry_after or backoff)
            if time.monotonic() + delay > deadline:
                raise
            backoff = min(backoff * 2, 60)
        wait(delay, stop, progress)


def wait(delay, stop, progress):
    until = time.monotonic() + delay
    last = -1
    while (left := until - time.monotonic()) > 0:
        if stop():
            raise InterruptedError
        if int(left) != last and left >= 1:
            last = int(left)
            progress(L("等待 ", "Waiting ") + f"{last + 1}s")
        time.sleep(min(left, 0.15))


def describe(raw):
    from .media_download import media_file_info

    media = media_file_info(raw) or {}
    content = raw["content"]
    text = content.get("text") or content.get("caption") or {}
    sender = raw.get("sender_id") or {}
    return dict(
        sender=sender.get("user_id") or sender.get("chat_id") or 0,
        topic=(raw.get("topic_id") or {}).get("forum_topic_id", 0),
        entities=text.get("entities", []) if isinstance(text, dict) else [],
        mid=raw["id"],
        album=int(raw.get("media_album_id") or 0),
        date=raw["date"],
        edit=raw.get("edit_date", 0),
        kind=content["@type"],
        name=media.get("file_name", ""),
        size=media.get("size", 0),
        uid=media.get("uid", ""),
        text=text.get("text", "") if isinstance(text, dict) else "",
    )


def visible(raw, source):
    return (
        raw.get("chat_id") == source["chat_id"]
        and raw.get("id", 0) > 0
        and not raw.get("sending_state")
        and not raw.get("scheduling_state")
        and (
            not source.get("forum_topic_id")
            or (raw.get("topic_id") or {}).get("forum_topic_id")
            == source["forum_topic_id"]
        )
    )


def forwardable(raw):
    kind = raw["content"]["@type"]
    return kind not in {
        "messagePaidMedia", "messageInvoice", "messageUnsupported", "messageExpiredPhoto", "messageExpiredVideo",
        "messageExpiredVideoNote", "messageExpiredVoiceNote", "messagePinMessage",
        "messageScreenshotTaken", "messageCall", "messageContactRegistered",
        "messageBasicGroupChatCreate", "messageSupergroupChatCreate",
    } and not kind.startswith(("messageForumTopic", "messageChat", "messageVideoChat"))


def scan(
    client,
    source,
    stop,
    progress,
    *,
    download,
    maximum=0,
    single=False,
    since=None,
    until=None,
    kinds=(),
    interval=0.2, journal=None, restart=False, completed_scans=None,
):
    from .media_download import media_file_info

    account = client.request({"@type": "getMe"})["id"]
    topic = source.get("forum_topic_id")
    query = dict(chat_id=source["chat_id"], limit=100, offset=0)
    if topic:
        query.update({"@type": "getForumTopicHistory", "forum_topic_id": topic})
    else:
        query.update({"@type": "getChatHistory", "only_local": False})
    cursor = 0
    results: list[dict] = []
    key = hashlib.sha256(json.dumps([
        account, source["chat_id"], topic, download, maximum, single,
        str(since), str(until), sorted(kinds),
    ]).encode()).hexdigest()

    def finish():
        if journal and not stop():
            if completed_scans is None:
                journal.clear_scan(key)
            else:
                completed_scans.append(key)
        return account, results

    if journal:
        if restart:
            journal.clear_scan(key)
        cursor, results = journal.load_scan(key)
        if cursor:
            progress(L("恢复扫描，已有 ", "Resuming scan from ") + str(len(results)))
    seen = {("album", i["album"]) if i["album"] and not single
            else ("message", i["mid"]) for i in results}
    while not stop():
        page = request(client, dict(query, from_message_id=cursor), stop, progress)[
            "messages"
        ]
        start = len(results)
        before = cursor
        for raw in page:
            if cursor and raw["id"] >= cursor:
                continue
            cursor = raw["id"]
            if not visible(raw, source):
                continue
            day = datetime.fromtimestamp(raw["date"]).date()
            if since and day < since:
                return finish()
            if until and day > until:
                continue
            if not download and not forwardable(raw):
                continue
            item = describe(raw)
            if download and (
                not media_file_info(raw) or kinds and item["kind"] not in kinds
            ):
                continue
            group = (
                ("album", item["album"])
                if item["album"] and not single
                else ("message", cursor)
            )
            if maximum and len(seen) >= maximum and group not in seen:
                return finish()
            seen.add(group)
            results.append(item)
        progress(len(results))
        if before == cursor:
            return finish()
        if journal:
            journal.save_scan(key, cursor, results[start:])
        wait(interval, stop, progress)
    return account, results


def read_item(client, job, item, stop, progress):
    ref = dict(chat_id=job["source"]["chat_id"], message_id=item["mid"])
    raw = request(client, {"@type": "getMessage", **ref}, stop, progress)
    current = describe(raw)
    if not item["size"] and item["uid"] and item["uid"] == current["uid"]:
        current["size"] = 0
    # Jobs saved by earlier builds lack sender, topic and formatting metadata.
    if not visible(raw, job["source"]) or any(
        item[k] != v for k, v in current.items() if k in item
    ):
        raise ValueError(L("来源消息已变更，请重新扫描", "Source changed. Scan again."))
    content = raw["content"]
    if (
        raw.get("ephemeral_content")
        or raw.get("self_destruct_type")
        or raw.get("self_destruct_in")
        or content.get("is_secret")
        or content["@type"]
        in (
            "messagePaidMedia",
            "messageInvoice",
            "messageExpiredPhoto",
            "messageExpiredVideo",
        )
    ):
        raise PermissionError(
            L(
                "不支持阅后即焚、过期或付费消息",
                "Ephemeral, expired or paid content is unsupported",
            )
        )
    props = request(client, {"@type": "getMessageProperties", **ref}, stop, progress)
    return raw, props


def accessible(job, raw, props):
    if props.get("can_be_saved") is True:
        return True
    if props.get("can_be_saved") is not False or not (
        job.get("protected_source")
        or props.get("has_protected_content_by_current_user")
        or props.get("has_protected_content_by_other_user")
    ):
        return False
    from .media_download import media_file_info

    if raw["content"]["@type"] == "messageText":
        return True
    info = media_file_info(raw)
    return bool(info and info["file_id"] and info["uid"] and info["can_download"])


def check_item(client, job, item, stop, progress):
    raw, props = read_item(client, job, item, stop, progress)
    if not accessible(job, raw, props):
        raise PermissionError(
            L(
                "无法保存此消息，请检查账号访问权限和文件状态",
                "Cannot save this message. Check account access and file availability.",
            )
        )
    return raw, "download"


def linked(client, source, links, stop, report, *, download, kinds=()):
    from .media_download import media_file_info

    account = client.request({"@type": "getMe"})["id"]
    found = {}
    for link in links:
        result = request(
            client, {"@type": "getMessageLinkInfo", "url": link}, stop, report
        )
        raw = result.get("message")
        if not raw or not visible(raw, source):
            raise ValueError(
                L(
                    "链接不可访问或不属于所选来源与话题",
                    "Unavailable link or different source/topic",
                )
            )
        if download and (
            not media_file_info(raw) or kinds and raw["content"]["@type"] not in kinds
        ):
            continue
        if download or forwardable(raw):
            found[raw["id"]] = describe(raw)
        report(len(found))
    return account, list(found.values())


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS forward_limits(account INTEGER PRIMARY KEY, deadline REAL);
            CREATE TABLE IF NOT EXISTS scans(key TEXT PRIMARY KEY, cursor INTEGER, stamp INTEGER);
            CREATE TABLE IF NOT EXISTS scan_items(key TEXT, mid INTEGER, data TEXT, PRIMARY KEY(key,mid));
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, created INTEGER, options TEXT);
            CREATE TABLE IF NOT EXISTS members(
                job TEXT, mid INTEGER, item TEXT, status TEXT, detail TEXT DEFAULT '',
                remote INTEGER, session TEXT, PRIMARY KEY(job,mid));
            CREATE TABLE IF NOT EXISTS deliveries(
                identity TEXT PRIMARY KEY, job TEXT, mid INTEGER, status TEXT);
            CREATE TABLE IF NOT EXISTS downloads(
                identity TEXT PRIMARY KEY, path TEXT, checksum TEXT);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            yield db

    def limit_forwarding(self, account, delay):
        with self.db() as db:
            db.execute("INSERT INTO forward_limits VALUES (?,?) ON CONFLICT(account) "
                       "DO UPDATE SET deadline=max(deadline,excluded.deadline)",
                       (account, time.time() + delay))

    def forward_delay(self, account):
        with self.db() as db:
            row = db.execute("SELECT deadline FROM forward_limits WHERE account=?", (account,)).fetchone()
        return max(0, row[0] - time.time()) if row else 0

    def clear_scan(self, key):
        with self.db() as db:
            db.execute("DELETE FROM scan_items WHERE key=?", (key,))
            db.execute("DELETE FROM scans WHERE key=?", (key,))

    def load_scan(self, key):
        with self.db() as db:
            cutoff = int(time.time()) - 7 * 86400
            db.execute("DELETE FROM scan_items WHERE key IN (SELECT key FROM scans WHERE stamp<?)", (cutoff,))
            db.execute("DELETE FROM scans WHERE stamp<?", (cutoff,))
            row = db.execute("SELECT cursor FROM scans WHERE key=?", (key,)).fetchone()
            if not row:
                return 0, []
            return row[0], [json.loads(data) for data, in db.execute(
                "SELECT data FROM scan_items WHERE key=? ORDER BY mid DESC", (key,)
            )]

    def save_scan(self, key, cursor, items):
        with self.db() as db:
            db.executemany("INSERT OR REPLACE INTO scan_items VALUES (?,?,?)",
                           ((key, i["mid"], json.dumps(i)) for i in items))
            db.execute("INSERT OR REPLACE INTO scans VALUES (?,?,?)", (key, cursor, int(time.time())))

    def add(self, options, items):
        job: dict = dict(options, id=uuid4().hex)
        if not items or not job["account"] or not job["source"]["chat_id"]:
            raise ValueError("Empty task")
        with self.db() as db:
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?)",
                (job["id"], int(time.time()), json.dumps(job)),
            )
            db.executemany(
                "INSERT INTO members(job,mid,item,status) VALUES (?,?,?,'pending')",
                ((job["id"], i["mid"], json.dumps(i)) for i in items),
            )
        return job

    def list(self, mode):
        with self.db() as db:
            rows = db.execute(
                "SELECT options,created FROM jobs WHERE (json_extract(options,'$.mode')='download')=? "
                "ORDER BY rowid DESC",
                (mode == "download",),
            ).fetchall()
            return [(json.loads(raw), created) for raw, created in rows]

    def rows(self, job):
        with self.db() as db:
            return [
                (json.loads(raw), status, detail, remote, session)
                for raw, status, detail, remote, session in db.execute(
                    "SELECT item,status,detail,remote,session FROM members WHERE job=? ORDER BY mid",
                    (job["id"],),
                )
            ]

    def results(self, job):
        """Read only the fields needed for the final status, without deserializing captions."""
        with self.db() as db:
            return db.execute(
                "SELECT mid,status,detail FROM members WHERE job=?", (job["id"],)
            ).fetchall()

    def update(self, job, item, status, detail="", remote=None, session=None):
        with self.db() as db:
            db.execute(
                "UPDATE members SET status=?,detail=?,remote=?,session=? WHERE job=? AND mid=?",
                (status, str(detail)[:1024], remote, session, job["id"], item["mid"]),
            )
            if job["mode"] != "download":
                if status in ("failed", "pending"):
                    db.execute(
                        "DELETE FROM deliveries WHERE job=? AND mid=? AND status='unknown'",
                        (job["id"], item["mid"]),
                    )
                elif status == "done":
                    db.execute(
                        "UPDATE deliveries SET status='done' WHERE job=? AND mid=?",
                        (job["id"], item["mid"]),
                    )

        if job["mode"] != "download" and status != "unknown":
            from .forward_content import discard

            discard(job, item)

    def protect(self, job, batch):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for item in batch:
                key = identity(job, item)
                if db.execute(
                    "SELECT 1 FROM deliveries WHERE identity=?", (key,)
                ).fetchone():
                    raise ValueError(
                        L("已转发或等待核对", "Already forwarded or awaiting review")
                    )
                db.execute(
                    "INSERT INTO deliveries VALUES(?,?,?,'unknown')",
                    (key, job["id"], item["mid"]),
                )
                db.execute(
                    "UPDATE members SET status='unknown',detail='' WHERE job=? AND mid=?",
                    (job["id"], item["mid"]),
                )


def identity(job, item):
    dest = item.get("destination") or job.get("target", {})
    data = [
        job["account"],
        job["source"]["chat_id"],
        item["mid"],
        dest.get("chat_id"),
        dest.get("forum_topic_id") or 0,
    ]
    if job["mode"] == "download":
        data.extend([job["directory"], item["uid"], item["edit"], item["size"]])
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def source_protection(client, source, stop, progress):
    chat = request(client, {"@type": "getChat", "chat_id": source}, stop, progress)
    if (
        chat.get("id") != source
        or chat.get("type", {}).get("@type") == "chatTypeSecret"
    ):
        raise ValueError(
            L("来源会话不匹配或不支持", "Source mismatch or unsupported chat")
        )
    return chat.get("has_protected_content") is True


def run(client, journal, job, stop, progress, *, on_progress=None, on_status=None):
    if client.request({"@type": "getMe"})["id"] != job["account"]:
        raise ValueError(
            L("请切换到创建任务的账号", "Switch to the account that created the job")
        )
    job = dict(job, protected_source=False)
    if job["mode"] in ("download", "auto"):
        source = job["source"]["chat_id"]
        try:
            job["protected_source"] = source_protection(client, source, stop, progress)
        except InterruptedError:
            return dict(Counter(row[1] for row in journal.results(job)))
    if job["mode"] == "download":
        from .media_download import download

        download(
            client,
            journal,
            job,
            stop,
            progress,
            on_progress=on_progress,
            on_status=on_status,
        )
    else:
        from .message_forward import forward

        forward(client, journal, job, stop, progress)
    return dict(Counter(row[1] for row in journal.results(job)))
