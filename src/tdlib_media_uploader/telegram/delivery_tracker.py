"""Join only exact, same-session TDLib receipts. History lookups are advisory."""

from datetime import datetime
from pathlib import Path
from ..core.upload_journal import InflightJournal, UNKNOWN, _record_target
from ..upload.reconciliation import ReconciliationService, _item_delivery
from .message_history import read_groups


def settle_one(client, account, journal=None):
    if not account or not getattr(client, "receipt_session", None):
        return
    with client.send_condition:
        events = dict(client.send_events)
    if not events:
        return
    journal = journal or InflightJournal()
    records = journal.list_unresolved()
    for rec in records:
        if (
            rec.get("status") != UNKNOWN
            or rec.get("account_id") != account
            or rec.get("session_id") != client.receipt_session
            or not rec.get("attempt_id")
            or not rec.get("item_results")
            or not _record_target(rec)
        ):
            continue
        target = _record_target(rec)
        try:
            rows = _item_delivery(rec)
        except (ValueError, KeyError, IndexError, TypeError, RuntimeError):
            continue
        if len(rows) != len(rec.get("items", ())):
            continue
        matched = {}
        for row in rows:
            key = target["chat_id"], row.get("old_message_id")
            event = events.get(key)
            if (
                not key[1]
                or row["status"] != "pending"
                or not event
                or event.get("@type") != "updateMessageSendSucceeded"
                or event.get("old_message_id") != key[1]
            ):
                continue
            msg = event.get("message") or {}
            mid = msg.get("id")
            if (
                type(mid) is not int
                or mid <= 0
                or msg.get("chat_id") != key[0]
                or msg.get("sending_state")
                or (msg.get("topic_id") or {}).get("forum_topic_id", 0) != (target.get("forum_topic_id") or 0)
            ):
                continue
            if any(
                other is not rec
                and other.get("session_id") == client.receipt_session
                and (_record_target(other) or {}).get("chat_id") in (None, key[0])
                and any(r.get("old_message_id") == key[1] for r in other.get("item_results") or () if isinstance(r, dict))
                for other in records
            ):
                continue
            matched[key] = event
            row.update(status="succeeded", message_id=mid)
        if not matched:
            continue
        ids = [r["message_id"] for r in rows if r["status"] == "succeeded"]
        if len(set(ids)) != len(ids) or not set(rec.get("succeeded_ids", ())).issubset(ids):
            continue
        kind, album = rec["kind"], rec["album_key"]
        current = journal.get_entry(kind, album, target)[1]
        if current != rec:
            continue
        if len(rows) == len(ids):
            ReconciliationService(journal).reconcile_inflight(
                album, sent=True, kind=kind, target=target, message_ids=ids
            )
        else:
            journal.update(
                kind,
                album,
                UNKNOWN,
                target=target,
                succeeded_ids=ids,
                item_results=rows,
                pending_ids=[r["old_message_id"] for r in rows if r["status"] == "pending"],
            )
        with client.send_condition:
            for key, event in matched.items():
                if client.send_events.get(key) is event:
                    client.send_events.pop(key)
        return rec, len(rows) == len(ids)


def match_reasons(rec, group):
    from ..i18n import label
    reasons = []
    if rec.get("succeeded_ids"):
        reasons.append(label("已知消息 ID","Known ID"))
    if rec.get("caption") and rec["caption"] == group.title:
        reasons.append(label("标题","Title"))
    names = {Path(i["path"]).stem.casefold() for i in rec["items"]}
    if names.intersection(n.casefold() for n in group.names):
        reasons.append(label("文件名","Filename"))
    return reasons or [label("类型、数量及时间接近","Type, count and time")]


def candidates(client, records, stop, progress):
    account = client.request({"@type": "getMe"})["id"]
    groups, results = {}, []
    for rec in records:
        target = _record_target(rec)
        if not target or rec.get("account_id") not in (None, 0, account) or stop():
            continue
        if not rec.get("items") or not all(isinstance(i,dict) and i.get("path") for i in rec["items"]):
            continue
        key = target["chat_id"], target.get("forum_topic_id") or 0
        if key not in groups:
            groups[key] = read_groups(client, target, stop, maximum=100, links=False, progress=progress)
        names = {
            Path(item["path"]).stem.casefold() for item in rec.get("items", ()) if isinstance(item, dict)
        }
        try:
            created = datetime.fromisoformat(rec["created_at"]).timestamp() if rec.get("created_at") else 0
        except (ValueError, TypeError, OverflowError, OSError):
            created = 0
        known = set(rec.get("succeeded_ids", ()))
        for group in groups[key]:
            if (
                group.first.topic != key[1]
                or len(group.items) != len(rec.get("items", ()))
                or not known.issubset({i.id for i in group.items})
            ):
                continue
            kinds = {"video": "messageVideo", "image": "messagePhoto"}
            expected = [kinds.get(i.get("media_kind") or i.get("kind") or rec.get("kind"))
                        for i in rec["items"]]
            if any(k and k != m.kind for k, m in zip(expected, group.items)):
                continue
            if (
                names.intersection(name.casefold() for name in group.names)
                or abs(created - group.first.date) < 1800
                or known
            ):
                results.append((rec, group, account))
    results.sort(key=lambda result: (bool(result[0].get("succeeded_ids")),len(match_reasons(*result[:2]))),reverse=True)
    return results
