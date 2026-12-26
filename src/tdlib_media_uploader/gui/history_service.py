# -*- coding: utf-8 -*-
"""History persistence service for TDLib Media Uploader GUI."""

from __future__ import annotations

from ..i18n import tr

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from ..config.paths import HISTORY_PATH


def _read_legacy() -> list[dict[str, Any]]:
    """Read history. A missing file is the only implicit empty history."""
    try:
        value = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if HISTORY_PATH.is_symlink():
            raise
        return []
    if not isinstance(value, list) or not all(isinstance(record, dict) for record in value):
        raise ValueError(tr("历史记录格式无效"))
    for record in value:
        receipts = record.get("receipts", [])
        if (not isinstance(receipts, list) or any(
                not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                or type(pair[1]) is not int or not 0 < pair[1] < 2**63 for pair in receipts)
                or receipts and (not isinstance(record.get("target"), dict)
                                 or type(record["target"].get("chat_id")) is not int)):
            raise ValueError(tr("历史记录中的 Telegram 消息回执无效"))
        for field in ("total_files", "total_bytes", "confirmed_files", "confirmed_bytes"):
            try:
                float(int(record.get(field, 0) or 0))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(tr('历史记录中的 {0} 无效').format(field)) from exc
    return value


def _migrate_history(db, legacy):
    from ..core.archive import archive_runs
    from ..core.persistence import atomic_write_text

    def migrate(conn):
        backup = HISTORY_PATH.with_name("history.pre-2.2.1.json")
        if legacy and not backup.exists():
            atomic_write_text(backup, HISTORY_PATH.read_bytes().decode("utf-8"))
        archive_runs(conn, legacy)

    db.migrate("history-v221", db.key(HISTORY_PATH), migrate)


def has_completed():
    from ..core.archive import database
    try:
        with database().read() as db:
            return any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                       for table in ("checkpoint_items", "upload_file_history"))
    except RuntimeError:
        return False


def _mirror(db):
    try:
        legacy = _read_legacy()
    except (OSError, ValueError):
        with db.read() as conn:
            if conn.execute("SELECT 1 FROM upload_runs LIMIT 1").fetchone():
                return False
        raise
    _migrate_history(db, legacy)
    return True


def load_history() -> list[dict[str, Any]]:
    from ..core.archive import database
    try:
        db = database()
        _mirror(db)
        with db.read() as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT payload FROM upload_runs ORDER BY id DESC LIMIT 100")][::-1]
    except RuntimeError as error:
        raise OSError(str(error)) from error


def save_history(records: list[dict[str, Any]]) -> None:
    """Archive runs in SQLite and keep the last 100 readable by older versions."""
    from ..core.archive import database, archive_runs, clear
    try:
        db = database()
        writable = _mirror(db)
        if not writable and not records:
            _read_legacy()
        with db.write() as conn:
            if records:
                from ..core.archive import prune, options
                archive_runs(conn, records)
                prune(conn, options().get("retention",0))
            else:
                clear(conn)
            if writable:
                _write_legacy([json.loads(r[0]) for r in conn.execute(
                    "SELECT payload FROM upload_runs ORDER BY id DESC LIMIT 100")][::-1])
    except RuntimeError as error:
        raise OSError(str(error)) from error


def _write_legacy(records):
    """Replace history atomically and report a failed write to the caller."""
    temporary = None
    try:
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=HISTORY_PATH.parent,
            prefix=f".{HISTORY_PATH.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(records[-100:], stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, HISTORY_PATH)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


__all__ = [
    "HISTORY_PATH",
    "load_history",
    "save_history",
]
