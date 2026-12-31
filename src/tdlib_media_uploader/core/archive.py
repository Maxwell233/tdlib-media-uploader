"""Additive uploader.db tables. Never reinterpret or rewrite v2.2.0 manifests."""

import json
from datetime import datetime, timezone
from pathlib import Path
from .filesystem import stable_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS upload_runs (
 id INTEGER PRIMARY KEY, run_key TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS delivery_attempts (
 id TEXT PRIMARY KEY, task TEXT, album TEXT, status TEXT, updated TEXT, evidence TEXT);
CREATE INDEX IF NOT EXISTS attempt_task ON delivery_attempts(task);
CREATE TABLE IF NOT EXISTS upload_file_history (
 attempt TEXT, member INTEGER, account INTEGER, chat INTEGER, topic INTEGER,
 path TEXT, size INTEGER, mtime INTEGER, mid INTEGER, sent TEXT, task TEXT, album TEXT,
 PRIMARY KEY(attempt,member));
CREATE INDEX IF NOT EXISTS destination_file ON upload_file_history(chat,topic,path);
CREATE INDEX IF NOT EXISTS sent_date ON upload_file_history(sent);
CREATE INDEX IF NOT EXISTS sent_task ON upload_file_history(task);
CREATE TABLE IF NOT EXISTS watch_rules (
 id TEXT PRIMARY KEY, settings TEXT, due REAL, result TEXT);
CREATE TABLE IF NOT EXISTS watch_file_snapshots (
 rule TEXT, path TEXT, size INTEGER, mtime INTEGER, first_seen REAL, state TEXT,
 PRIMARY KEY(rule,path), FOREIGN KEY(rule) REFERENCES watch_rules(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS watch_tasks (
 task TEXT, rule TEXT, path TEXT, PRIMARY KEY(task,rule,path),
 FOREIGN KEY(rule) REFERENCES watch_rules(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS notification_events (
 id INTEGER PRIMARY KEY, kind TEXT, payload TEXT, attempts INTEGER DEFAULT 0, due REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS automation_options (id TEXT PRIMARY KEY, settings TEXT);
CREATE TABLE IF NOT EXISTS catalog_jobs (
 id TEXT PRIMARY KEY, target TEXT, due REAL, error TEXT);
CREATE TABLE IF NOT EXISTS file_samples (
 path TEXT, size INTEGER, mtime INTEGER, digest TEXT, PRIMARY KEY(path,size,mtime));
CREATE INDEX IF NOT EXISTS sample_hash ON file_samples(size,digest);
"""


def database():
    from ..config import paths
    from .uploader_database import database_for

    return database_for(paths.DATA_DIR / "uploader.db")


def options():
    with database().read() as db:
        row = db.execute("SELECT settings FROM automation_options WHERE id='main'").fetchone()
        return json.loads(row[0]) if row else {}


def save_options(settings):
    with database().write() as db:
        db.execute("INSERT OR REPLACE INTO automation_options VALUES ('main',?)", (json.dumps(settings),))


def record_attempt(db, record):
    if not record.get("attempt_id"):
        return
    db.execute(
        "INSERT OR REPLACE INTO delivery_attempts VALUES (?,?,?,?,?,?)",
        (
            record["attempt_id"],
            record.get("task_id"),
            record["album_key"],
            record["status"],
            record["updated_at"],
            json.dumps(record, ensure_ascii=False),
        ),
    )


def record_delivery(db, record, items, ids, task, *, members=None):
    from uuid import uuid4

    target = record.get("target") or record
    attempt = record.get("attempt_id") or str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    for i, item in enumerate(items):
        mid = ids[i] if i < len(ids) else None
        db.execute(
            "INSERT OR REPLACE INTO upload_file_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                attempt,
                members[i] if members is not None else i,
                record.get("account_id", 0),
                target.get("chat_id"),
                target.get("forum_topic_id") or 0,
                stable_path(item["path"]),
                item.get("size", item.get("scan_size")),
                item.get("mtime_ns", item.get("scan_mtime_ns")),
                mid,
                now,
                task or record.get("task_id"),
                record["album_key"],
            ),
        )
    status = "PARTIAL" if members is not None else "COMPLETED"
    db.execute("UPDATE delivery_attempts SET status=? WHERE id=?", (status, attempt))


def sample(path):
    import hashlib

    with Path(path).open("rb") as stream:
        first = stream.read(65536)
        stream.seek(max(0, stream.seek(0, 2) - 65536))
        return hashlib.sha256(first + stream.read(65536)).hexdigest()


def index_legacy_checkpoints(db):
    """Include older checkpoints only as hints. Their sending account may be unknown."""

    def backfill(conn):
        for key, raw in conn.execute("SELECT source_key,metadata FROM checkpoint_sources"):
            source = json.loads(raw)
            target = source.get("target", {})
            root = source.get("source_root")
            if not root or not target.get("chat_id"):
                continue
            for signature, data in conn.execute(
                "SELECT signature,metadata FROM checkpoint_items WHERE source_key=?", (key,)
            ):
                item = json.loads(data)
                if not item.get("relative_path"):
                    continue
                path = stable_path(Path(root) / item["relative_path"])
                identity = (target["chat_id"], target.get("forum_topic_id") or 0, path)
                if not conn.execute(
                    "SELECT 1 FROM upload_file_history WHERE chat=? AND topic=? AND path=? "
                    "AND size=? AND mtime=?",
                    (*identity, item.get("size"), item.get("mtime_ns")),
                ).fetchone():
                    conn.execute(
                        "INSERT OR IGNORE INTO upload_file_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            f"legacy:{key}:{signature}",
                            0,
                            0,
                            *identity,
                            item.get("size"),
                            item.get("mtime_ns"),
                            item.get("message_id"),
                            item.get("sent_at"),
                            None,
                            None,
                        ),
                    )

    db.migrate("history-checkpoints-v221", "uploader.db", backfill)


def duplicates(task, *, fingerprints=False, cancelled=lambda: False):
    """Hints only. A matching sample never proves delivery."""
    results = {}
    samples = []
    dest = (task.target["chat_id"], task.target.get("forum_topic_id") or 0)
    with database().read() as db:
        for i in task.items:
            if cancelled():
                raise InterruptedError
            path = stable_path(i.path)
            if path not in task.pending_paths:
                continue
            size, mtime = i.snapshot.size, i.snapshot.mtime_ns
            row = db.execute(
                "SELECT size,mtime FROM upload_file_history WHERE chat=? AND topic=? AND path=? "
                "AND (account IN (0,?) OR ?=0) ORDER BY rowid DESC LIMIT 1",
                (*dest, path, task.account_id, task.account_id),
            ).fetchone()
            if row:
                results[path] = "sent" if row == (size, mtime) else "changed"
            if fingerprints:
                digest = sample(i.path)
                samples.append((path, size, mtime, digest))
                if db.execute(
                    "SELECT 1 FROM file_samples s JOIN upload_file_history h USING(path,size,mtime) "
                    "WHERE s.size=? AND digest=? AND chat=? AND topic=? AND s.path<>? "
                    "AND (account IN (0,?) OR ?=0) LIMIT 1",
                    (size, digest, *dest, path, task.account_id, task.account_id),
                ).fetchone():
                    results.setdefault(path, "similar")
    if samples:
        with database().write() as db:
            db.executemany("INSERT OR REPLACE INTO file_samples VALUES (?,?,?,?)", samples)
    return results


def prune(db, days):
    if not days:
        return
    cutoff = f"-{int(days)} days"
    db.execute(
        "DELETE FROM upload_runs WHERE datetime(json_extract(payload,'$.finished_at'))<datetime('now',?)",
        (cutoff,),
    )
    db.execute("DELETE FROM upload_file_history WHERE datetime(sent)<datetime('now',?)", (cutoff,))
    db.execute(
        "DELETE FROM delivery_attempts WHERE status IN ('COMPLETED','FAILED') AND datetime(updated)<datetime('now',?)",
        (cutoff,),
    )


def archive_runs(db, records):
    import hashlib

    counts: dict[str, int] = {}
    for record in records:
        raw = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        counts[key] = counts.get(key, 0) + 1
        db.execute(
            "INSERT OR IGNORE INTO upload_runs(run_key,payload) VALUES (?,?)", (f"{key}-{counts[key]}", raw)
        )


def clear(db):
    from ..i18n import label
    if db.execute("SELECT 1 FROM upload_queue_task_states WHERE json_extract(state,'$.status') "
                  "NOT IN ('COMPLETED','SKIPPED') LIMIT 1").fetchone():
        raise ValueError(label("请先处理未完成的任务，再清空上传断点。", "Resolve open tasks before clearing checkpoints."))
    for table in ("upload_runs", "upload_file_history", "file_samples", "checkpoint_items",
                  "queue_album_receipts", "watch_tasks"):
        db.execute(f"DELETE FROM {table}")
    db.execute("DELETE FROM delivery_attempts WHERE id NOT IN "
               "(SELECT json_extract(metadata,'$.attempt_id') FROM inflight "
               "WHERE json_valid(metadata) AND json_extract(metadata,'$.attempt_id') IS NOT NULL)")
    db.execute("DELETE FROM watch_file_snapshots WHERE state!='baseline'")
    db.execute("UPDATE watch_rules SET settings=json_set(settings,'$.enabled',json('false')),due=0")
    # Pending catalog updates belong to message management and survive history clearing.


def stats():
    with database().read() as db:
        return db.execute(
            "SELECT date(sent,'localtime'),count(*),sum(size) FROM upload_file_history "
            "WHERE sent >= datetime('now','-31 days') GROUP BY 1 ORDER BY 1 DESC"
        ).fetchall()
