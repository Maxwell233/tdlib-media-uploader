"""Atomic catalog snapshots and small per-page delivery records."""

from ..i18n import tr

from contextlib import closing
from datetime import datetime
import json
import sqlite3
from uuid import uuid4


class Records:
    """Each write closes its transaction before any network call."""

    def __init__(self, path):
        self.path = path

    def _execute(self, sql, args):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            self._schema(db)
            return db.execute(sql, args).fetchall()

    def save(self, kind, data):
        data.setdefault("id", uuid4().hex)
        data["time"] = datetime.now().isoformat(" ", timespec="seconds")
        header = dict(data)
        details = {
            key: header.pop(key)
            for key in ("entries", "sent", "pages")
            if key in header
        }
        if details:
            header["has_details"] = True
            if details.get("sent"):
                header["first_id"] = details["sent"][0]["id"]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            self._schema(db)
            db.execute(
                "INSERT OR REPLACE INTO records VALUES (?,?,?)",
                (data["id"], kind, json.dumps(header, ensure_ascii=False)),
            )
            if details:
                db.execute("DELETE FROM catalog_data WHERE id=?", (data["id"],))
                db.executemany(
                    "INSERT INTO catalog_data VALUES (?,?,?)",
                    (
                        (data["id"], key, json.dumps(part, ensure_ascii=False))
                        for key, part in details.items()
                    ),
                )

    @staticmethod
    def _schema(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, kind TEXT, payload TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS page_status (id TEXT, page INTEGER, receipt TEXT, PRIMARY KEY(id,page))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS catalog_data (id TEXT, section TEXT, payload TEXT, PRIMARY KEY(id,section))"
        )
        db.execute("CREATE INDEX IF NOT EXISTS records_kind ON records(kind)")

    def get(self, key):
        rows = self._execute("SELECT payload FROM records WHERE id=?", (key,))
        if not rows:
            raise ValueError(tr("记录不存在，请刷新"))
        return self.recover(json.loads(rows[0][0]))

    def summaries(self, offset, limit):
        if not self.path.exists():
            return 0, []
        with closing(sqlite3.connect(self.path)) as db:
            self._schema(db)
            where = " FROM records WHERE kind IN ('catalog','caption')"
            total = db.execute("SELECT COUNT(*)" + where).fetchone()[0]
            rows = db.execute(
                "SELECT payload" + where + " ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (limit, offset),
            )
            values = []
            for (raw,) in rows:
                record = json.loads(raw)
                if record.get("operation"):
                    record = self.recover(record)
                values.append(record)
            return total, values

    def auto_catalogs(self, target):
        if not self.path.exists():
            return []
        rows = self._execute(
            "SELECT payload FROM records WHERE kind='catalog' ORDER BY rowid DESC", ()
        )
        plans = []
        self.catalog_errors = []
        for (raw,) in rows:
            try:
                header = json.loads(raw)
                if (header.get("auto") and not header["pending"] and not header.get("operation")
                        and header["target"]["chat_id"] == target["chat_id"]):
                    plan = self.recover(header)
                    if not isinstance(plan.get("source"), dict) or not plan.get("account"):
                        raise ValueError(tr("记录不存在，请刷新"))
                    plans.append(plan)
            except (ValueError, KeyError, TypeError, RuntimeError, AttributeError) as exc:
                self.catalog_errors.append(str(exc))
        return plans

    def discard_pages(self, operation):
        if operation:
            self._execute("DELETE FROM page_status WHERE id=?", (operation,))

    def checkpoint(self, record, index, receipt=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO page_status VALUES (?,?,?)",
                (
                    record["operation"],
                    index,
                    json.dumps(receipt, ensure_ascii=False) if receipt else None,
                ),
            )

    def recover(self, record):
        if record.pop("has_details", False):
            record.pop("first_id", None)
            for name, payload in self._execute(
                "SELECT section,payload FROM catalog_data WHERE id=?", (record["id"],)
            ):
                record[name] = json.loads(payload)
            if (
                not {"entries", "sent"} <= record.keys()
                or record.get("operation")
                and "pages" not in record
            ):
                raise ValueError(tr("目录内容缺失，已停止以防重复发布"))
        if not record.get("operation"):
            return record
        with closing(sqlite3.connect(self.path)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='page_status'"
            ).fetchone():
                return record
            for index, raw in db.execute(
                "SELECT page,receipt FROM page_status WHERE id=? ORDER BY page",
                (record["operation"],),
            ):
                if raw is None:
                    record["pending"] = index + 1
                elif json.loads(raw).get("rejected"):
                    record["rejected"] = index + 1
                elif index == len(record["sent"]):
                    record["sent"].append(json.loads(raw))
                else:
                    record["sent"][index] = json.loads(raw)
        return record

    def list(self, kind, limit=-1):
        if not self.path.exists():
            return []
        rows = self._execute(
            "SELECT payload FROM records WHERE kind=? ORDER BY rowid DESC LIMIT ?",
            (kind, limit),
        )
        return [self.recover(json.loads(row[0])) for row in rows]
