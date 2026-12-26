"""Poll an explicit account, destination and source. Never infer delivery from an empty scan."""

from dataclasses import replace
from pathlib import Path
from threading import Event
from time import time
import json
from ..core.archive import database, duplicates
from ..core.filesystem import stable_path
from ..core.identity import validate_send_target
from ..upload.queue import UploadTask
from ..upload.schedule import Schedule
from ..i18n import label as L


def rules():
    with database().read() as db:
        return [
            (key, json.loads(raw), due, result)
            for key, raw, due, result in db.execute(
                "SELECT id,settings,due,result FROM watch_rules ORDER BY due"
            )
        ]


def freeze_settings(config):
    from ..upload.queue import _encode, _runtime_setting
    from ..config.snapshot import snapshot_config
    return _encode({k: v for k,v in vars(snapshot_config(config)).items()
                    if k.isupper() and not _runtime_setting(k)})


def save(key, rule):
    validate_send_target(rule["target"])
    if not rule["account"] or not Path(rule["root"]).is_absolute():
        raise ValueError(L("请确认账号及来源", "Confirm account and source"))
    with database().write() as db:
        db.execute(
            "INSERT INTO watch_rules VALUES(?,?,0,'') ON CONFLICT(id) DO UPDATE SET "
            "settings=excluded.settings,due=0",
            (key, json.dumps(rule)),
        )


def scan(key, rule, config, cancel: Event, *, clock=time, scanner=None):
    from ..gui.scanner import scan_result
    from ..config.snapshot import snapshot_config

    root = Path(rule["root"])
    if not root.is_dir():
        raise OSError(L("来源离线", "Source offline"))
    kind, target = rule["kind"], rule["target"]
    from ..upload.queue import _decode, _runtime_setting
    overrides = {k:v for k,v in _decode(rule.get("snapshot") or {}).items()
                 if k.isupper() and not _runtime_setting(k) and hasattr(config,k)}
    for k,v in target.items():
        overrides.pop(k.upper(), None)
    overrides.pop("GROUP_CHAT_ID",None)
    overrides[kind.upper()+"_DIR"] = root
    frozen = snapshot_config(config, kind, target, immutable=True, overrides=overrides)
    preview = (scanner or scan_result)(
        kind, config=frozen, target=target, source_root=root, cancel_event=cancel
    )
    if cancel.is_set() or preview.get("cancelled"):
        raise InterruptedError
    if preview.get("scan_errors") or preview.get("missing"):
        raise OSError(L("扫描不完整，延迟入队", "Incomplete scan, deferring"))
    now = clock()
    plans = []
    remaining = rule["limit"]
    changed = 0
    with database().write() as db:
        previous = {
            r[0]: r[1:]
            for r in db.execute(
                "SELECT path,size,mtime,first_seen,state FROM watch_file_snapshots WHERE rule=?", (key,)
            )
        }
        first = not rule.get("initialized")
        observations = []
        absent = {path for path, data in previous.items() if data[3] == "waiting"}
        for plan in preview["plans"]:
            selected = []
            for item in plan.pending_items:
                if cancel.is_set():
                    raise InterruptedError
                path = stable_path(item.path)
                snapshot = item.snapshot.size, item.snapshot.mtime_ns
                absent.discard(path)
                old = previous.get(path)
                if old and old[:2] == snapshot:
                    if old[3] == "changed":
                        if rule.get("allow_changes"):
                            observations.append((key, path, *snapshot, now, "waiting"))
                        else:
                            changed += 1
                    if old[3] == "waiting" and now - old[2] >= rule["stable"]:
                        selected.append(item)
                    continue
                state = (
                    "baseline"
                    if first and rule["new_only"]
                    else "changed"
                    if old and old[3] != "waiting" and not rule.get("allow_changes")
                    else "waiting"
                )
                changed += state == "changed"
                observations.append((key, path, *snapshot, now, state))
            if selected:
                plans.append(replace(plan, items=tuple(selected), pending_items=tuple(selected)))
        db.executemany("DELETE FROM watch_file_snapshots WHERE rule=? AND path=?",
                       ((key, path) for path in absent))
        db.executemany("INSERT OR REPLACE INTO watch_file_snapshots VALUES (?,?,?,?,?,?)", observations)
        if first:
            db.execute(
                "UPDATE watch_rules SET settings=? WHERE id=? AND settings=?",
                (json.dumps(dict(rule, initialized=True)), key, json.dumps(rule)),
            )
    if not plans:
        return None, changed
    task = UploadTask.from_preview(kind, dict(preview, plans=plans), frozen, cancelled=cancel.is_set)
    task = replace(task, account_id=rule["account"], schedule=Schedule(**rule["schedule"]))
    conflicts = duplicates(task, fingerprints=rule.get("sample", False), cancelled=cancel.is_set)
    allowed = []
    for plan in plans:
        if any(stable_path(i.path) in conflicts for i in plan.items):
            changed += len(plan.items)
        elif len(plan.items) <= remaining:
            allowed.append(plan)
            remaining -= len(plan.items)
    if not allowed:
        return None, changed
    if len(allowed) != len(plans):
        task = UploadTask.from_preview(kind, dict(preview, plans=allowed), frozen, cancelled=cancel.is_set)
        task = replace(task, account_id=rule["account"], schedule=Schedule(**rule["schedule"]))
    from ..upload.queue_recovery import protection_for
    from ..config import paths

    if protection_for(task, paths, database=database()):
        raise ValueError(L("存在受保护的发送，请核对", "Protected send requires review"))
    return task, changed


def acknowledge(key, task):
    with database().write() as db:
        acknowledge_in(db, key, task)


def acknowledge_in(db, key, task):
        db.executemany("INSERT OR IGNORE INTO watch_tasks VALUES(?,?,?)",
                       ((task.task_id, key, stable_path(i.path)) for i in task.items))
        db.executemany(
            "UPDATE watch_file_snapshots SET state='queued' WHERE rule=? AND path=? AND size=? AND mtime=?",
            ((key, stable_path(i.path), i.snapshot.size, i.snapshot.mtime_ns) for i in task.items),
        )


def outcome(key, detail, delay):
    with database().write() as db:
        db.execute("UPDATE watch_rules SET result=?,due=? WHERE id=?", (detail, time() + delay, key))
