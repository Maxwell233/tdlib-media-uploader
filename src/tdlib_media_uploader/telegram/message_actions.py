"""Confirmed catalog writes and reversible caption edits, separate from upload checkpoints."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from uuid import uuid4

from .message_history import Media, reference, read_groups
from .catalog import entry, pages_for
from .targets import check_media_permissions


class Records:
    """Each write closes its transaction before any network call."""
    def __init__(self, path):
        self.path = path

    def _execute(self, sql, args):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, kind TEXT, payload TEXT)")
            return db.execute(sql, args).fetchall()

    def save(self, kind, data):
        data.setdefault("id", uuid4().hex)
        data["time"] = datetime.now().isoformat(" ", timespec="seconds")
        self._execute("INSERT OR REPLACE INTO records VALUES (?,?,?)",
                      (data["id"], kind, json.dumps(data, ensure_ascii=False)))

    def list(self, kind, limit=-1):
        if not self.path.exists():
            return []
        rows = self._execute("SELECT payload FROM records WHERE kind=? ORDER BY rowid DESC LIMIT ?", (kind, limit))
        return [json.loads(row[0]) for row in rows]


def check_account(client, account):
    if not account or client.request({"@type": "getMe"})["id"] != account:
        raise ValueError("登录账号已改变，请重新扫描")


def check_target(client, target):
    chat_id = target["chat_id"]
    chat = client.request({"@type": "getChat", "chat_id": chat_id})
    kind = chat["type"]
    if kind["@type"] == "chatTypeSupergroup":
        group = client.request({"@type": "getSupergroup", "supergroup_id": kind["supergroup_id"]})
        check_media_permissions(chat, group, {"text"}, channel=kind["is_channel"])
    elif kind["@type"] == "chatTypeBasicGroup" and not chat.get("permissions", {}).get("can_send_basic_messages", True):
        raise ValueError("群组禁止发送文字")
    topic = target.get("forum_topic_id")
    if topic:
        info = client.request({"@type": "getForumTopic", "chat_id": chat_id, "forum_topic_id": topic})["info"]
        if info.get("is_closed") or info.get("forum_topic_id") != topic:
            raise ValueError("目标话题已关闭或不可用")


def editable(client, ref):
    if not client.request({"@type": "getMessageProperties", **ref}).get("can_be_edited"):
        raise ValueError(f"消息 {ref['message_id']} 不可编辑")


def current(client, ref):
    return client.request({"@type": "getMessage", **ref})


def write(client, query, recheck):
    """Retry once only after an explicit flood rejection and a fresh conflict check."""
    from .tdlib_common import TDLibError

    try:
        return client.request(query, retry_rate_limit=False)
    except TDLibError as exc:
        if not exc.response_received or exc.retry_after is None or not client._wait_for_retry(exc.retry_after):
            raise
        if not recheck():
            raise ValueError("等待限流期间原消息已变化，未覆盖") from exc
        return client.request(query, retry_rate_limit=False)


def edit_caption(client, ref, caption, above, original):
    result = write(client, {"@type": "editMessageCaption", **ref, "caption": caption,
                            "show_caption_above_media": above, "reply_markup": None},
                   lambda: all(Media.read(current(client, reference(m))) == m for m in original))
    if result.get("id") != ref["message_id"] or result["content"]["caption"]["text"] != caption["text"]:
        raise RuntimeError("未确认新标题，请回读核对")
    return Media.read(result)


def apply_changes(client, records, account, changes, cancelled, progress):
    check_account(client, account)
    done = 0
    skipped = []
    for change in changes:
        if cancelled():
            break
        item = change.item
        ref = reference(item)
        try:
            if any(Media.read(current(client, reference(m))) != m for m in change.group.items):
                raise ValueError("媒体或标题已变更")
            editable(client, ref)
        except ValueError as exc:
            skipped.append(f"{item.id} · {exc}")
            continue
        if cancelled():
            break
        record = dict(account=account, ref=ref, before=item.caption, after=change.new, above=item.above,
                      state="待核对", filename=item.filename, album=item.album)
        records.save("caption", record)
        try:
            updated = edit_caption(client, ref, change.new, item.above, change.group.items)
        except Exception as exc:
            # Never repeat a possibly accepted mutation.
            try:
                updated = Media.read(current(client, ref))
                if updated.caption != change.new or updated.above != item.above:
                    raise ValueError
            except Exception:
                raise RuntimeError(f"已完成 {done} 组，消息 {item.id} 请核对，未自动重试。{exc}") from exc
        record.update(state="已修改", after=updated.caption, edited=updated.edited)
        records.save("caption", record)
        done += 1
        progress(f"已修改 {done} / {len(changes)} 组")
    return f"完成 {done} 组，跳过 {len(skipped)} 组。" + " ".join(skipped[:3])


def restore(client, records, record):
    check_account(client, record["account"])
    ref = record["ref"]
    item = Media.read(current(client, ref))
    if (item.kind != "messageVideo" or item.caption != record["after"] or item.above != record["above"]
            or item.filename != record["filename"] or item.album != record["album"]
            or item.edited != record.get("edited", item.edited)):
        raise ValueError("消息与本次写入的内容不符，未覆盖")
    editable(client, ref)
    edit_caption(client, ref, record["before"], record["above"], (item,))
    records.save("caption", dict(record, state="已恢复"))
    return "原标题已恢复"


def text_content(page):
    return {"@type": "inputMessageText", "text": page, "clear_draft": False,
            "link_preview_options": {"@type": "linkPreviewOptions", "is_disabled": True}}


def publish(client, records, plan, pages, cancelled):
    check_account(client, plan["account"])
    target = plan["target"]
    check_target(client, target)
    chat = target["chat_id"]
    topic = target.get("forum_topic_id")
    old = plan.get("sent", [])
    if not pages or len(pages) < len(old):
        raise ValueError("目录为空或更新后页数减少，请另发新目录，手工核对旧页")
    if plan.get("pending"):
        raise ValueError("上次发布结果未确认，请先在 Telegram 核对")
    for previous in old:
        ref = {"chat_id": chat, "message_id": previous["id"]}
        if current(client, ref)["content"].get("text") != previous["text"]:
            raise ValueError("原目录已被修改，已停止更新")
        editable(client, ref)
    sent = list(old)
    record = dict(plan, sent=sent)
    for i, page in enumerate(pages):
        if cancelled():
            raise InterruptedError(f"已停止，前 {i} 页已处理")
        if i < len(old) and old[i]["text"] == page:
            continue
        record.update(pending=i + 1, auto=False)
        records.save("catalog", record)
        query = {"chat_id": chat, "input_message_content": text_content(page)}
        try:
            if i < len(old):
                mid = old[i]["id"]
                if current(client, {"chat_id": chat, "message_id": mid})["content"].get("text") != old[i]["text"]:
                    raise ValueError("原目录刚刚被修改")
                result = write(client, {"@type": "editMessageText", **query, "message_id": mid},
                               lambda: current(client, {"chat_id": chat, "message_id": mid})["content"].get("text")
                               == old[i]["text"])
                if result["id"] != mid or result["content"]["text"]["text"] != page["text"]:
                    raise ValueError("服务器返回的目录与预览不一致")
                sent[i] = dict(id=mid, text=result["content"]["text"])
            else:
                result = client.request({"@type": "sendMessage", **query,
                                         "topic_id": {"@type": "messageTopicForum", "forum_topic_id": topic}
                                         if topic else None}, retry_rate_limit=True)
                receipt = client.wait_for_send_results([result], chat_id=chat, resend_file_references=False)
                if len(receipt.get("succeeded", [])) != 1:
                    raise RuntimeError("未收到发送成功回执")
                mid = receipt["succeeded"][0]
                actual = current(client, {"chat_id": chat, "message_id": mid})["content"]["text"]
                if actual["text"] != page["text"]:
                    raise ValueError("服务器返回的目录与预览不一致")
                sent.append(dict(id=mid, text=actual))
        except Exception as exc:
            raise RuntimeError(f"第 {i+1} 页未确认，请到 Telegram 核对，未自动重发。{exc}") from exc
        record.update(pending=0 if i + 1 == len(pages) else i + 2)
        records.save("catalog", record)
    record.update(auto=plan.get("auto", False), pending=0)
    records.save("catalog", record)
    return record


def matches(group, settings):
    return (settings["kind"] in {"全部媒体", group.media_kind}
            and settings["titles"] in {"全部标题", "有标题" if group.title else "无标题"})


def incremental(client, plan, cancelled, progress):
    check_account(client, plan["account"])
    opts = plan["settings"]
    single = opts["group"] == "单条消息"
    groups = read_groups(client, plan["source"], cancelled, after_id=plan["cursor"],
                         single=single, progress=progress)
    rows = {r["key"]: r for r in plan["entries"]}
    for group in groups:
        label = group.label(opts["fallback"])
        if matches(group, opts) and label:
            row = entry(group, label, single)
            rows.setdefault(row["key"], row)
    maximum = client.request({"@type": "getOption", "name": "message_text_length_max"})["value"]
    updated = dict(plan, entries=list(rows.values()), cursor=max([plan["cursor"]] + [g.first.id for g in groups]))
    return updated, pages_for(updated["entries"], opts, int(maximum))
