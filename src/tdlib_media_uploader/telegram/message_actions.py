"""Confirmed catalog writes and reversible caption edits, separate from upload checkpoints."""

from ..i18n import tr

import json
from .message_records import Records as Records
from uuid import uuid4

from .message_history import Media, reference, read_groups
from .catalog import entry, pages_for
from .targets import check_media_permissions


def check_account(client, account):
    if not account or client.request({"@type": "getMe"})["id"] != account:
        raise ValueError(tr("登录账号已改变，请重新扫描"))


def check_target(client, target):
    chat_id = target["chat_id"]
    chat = client.request({"@type": "getChat", "chat_id": chat_id})
    kind = chat["type"]
    if kind["@type"] == "chatTypeSupergroup":
        group = client.request({"@type": "getSupergroup", "supergroup_id": kind["supergroup_id"]})
        check_media_permissions(chat, group, {"text"}, channel=kind["is_channel"])
    elif kind["@type"] == "chatTypeBasicGroup" and not chat.get("permissions", {}).get("can_send_basic_messages", True):
        raise ValueError(tr("群组禁止发送文字"))
    topic = target.get("forum_topic_id")
    if topic:
        info = client.request({"@type": "getForumTopic", "chat_id": chat_id, "forum_topic_id": topic})["info"]
        if info.get("is_closed") or info.get("forum_topic_id") != topic:
            raise ValueError(tr("目标话题已关闭或不可用"))


def editable(client, ref):
    if not client.request({"@type": "getMessageProperties", **ref}).get("can_be_edited"):
        raise ValueError(tr('消息 {0} 不可编辑').format(ref['message_id']))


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
            raise ValueError(tr("等待限流期间原消息已变化，未覆盖")) from exc
        return client.request(query, retry_rate_limit=False)


def same_text(actual, expected):
    def entities(value):
        return sorted(json.dumps(e, sort_keys=True) for e in value.get("entities", []))
    return actual.get("text") == expected["text"] and entities(actual) == entities(expected)


def reconcile_page(client, records, plan, mid):
    """Call only after explicit user review. Zero means confirmed not sent."""
    check_account(client, plan["account"])
    i = plan["pending"] - 1
    if i < 0 or "pages" not in plan:
        raise ValueError(tr("没有可核对的页面"))
    sent = list(plan["sent"])
    if mid:
        if i < len(sent) and sent[i]["id"] != mid:
            raise ValueError(tr("编辑的消息 ID 不匹配"))
        if any(s["id"] == mid for j,s in enumerate(sent) if j != i):
            raise ValueError(tr("消息已经用于其他页面"))
        msg = current(client, {"chat_id": plan["target"]["chat_id"], "message_id": mid})
        if (msg.get("id") != mid or msg.get("chat_id", plan["target"]["chat_id"]) != plan["target"]["chat_id"]
                or (msg.get("topic_id") or {}).get("forum_topic_id", 0) != (plan["target"].get("forum_topic_id") or 0)
                or msg.get("sending_state") or msg.get("scheduling_state")
                or not same_text(msg["content"].get("text", {}), plan["pages"][i])):
            raise ValueError(tr("目标或内容不匹配"))
        sent[i:i+1] = [dict(id=mid, text=msg["content"]["text"])]
    updated = dict(plan, pending=0, sent=sent, operation=uuid4().hex)
    records.save("catalog", updated)
    records.discard_pages(plan.get("operation"))
    return updated


def edit_caption(client, ref, caption, above, original):
    result = write(client, {"@type": "editMessageCaption", **ref, "caption": caption,
                            "show_caption_above_media": above, "reply_markup": None},
                   lambda: all(Media.read(current(client, reference(m))) == m for m in original))
    if (result.get("id") != ref["message_id"] or not same_text(result["content"]["caption"], caption)
            or result["content"].get("show_caption_above_media", False) != above):
        raise RuntimeError(tr("未确认新标题，请回读核对"))
    return Media.read(result)


def apply_changes(client, records, account, changes, cancelled, progress, *, interval=0):
    check_account(client, account)
    done = 0
    skipped = []
    for index,change in enumerate(changes):
        if index and interval:
            from .transfers import wait
            wait(interval, cancelled, progress)
        if cancelled():
            break
        item = change.item
        ref = reference(item)
        try:
            if any(Media.read(current(client, reference(m))) != m for m in change.group.items):
                raise ValueError(tr("媒体或标题已变更"))
            editable(client, ref)
        except ValueError as exc:
            skipped.append(f"{item.id} · {exc}")
            continue
        if cancelled():
            break
        record = dict(account=account, ref=ref, before=item.caption, after=change.new, above=item.above,
                      state="待核对", filename=item.filename, album=item.album, unique_id=item.unique_id)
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
                raise RuntimeError(tr('已完成 {0} 组，消息 {1} 请核对，未自动重试。{2}').format(done, item.id, exc)) from exc
        record.update(state="已修改", after=updated.caption, edited=updated.edited)
        records.save("caption", record)
        done += 1
        progress(tr('已修改 {0} / {1} 组').format(done, len(changes)))
    return tr('完成 {0} 组，跳过 {1} 组。').format(done, len(skipped)) + "\n".join(skipped)


def restore(client, records, record):
    check_account(client, record["account"])
    ref = record["ref"]
    item = Media.read(current(client, ref))
    if (item.kind != "messageVideo" or item.caption != record["after"] or item.above != record["above"]
            or (record.get("unique_id") and record["unique_id"] != item.unique_id)
            or item.filename != record["filename"] or item.album != record["album"]
            or item.edited != record.get("edited", item.edited)):
        raise ValueError(tr("消息与本次写入的内容不符，未覆盖"))
    editable(client, ref)
    edit_caption(client, ref, record["before"], record["above"], (item,))
    records.save("caption", dict(record, state="已恢复"))
    return tr("原标题已恢复")


def restore_many(client, records, edits, cancelled, progress):
    from ..i18n import label as L
    done = 0
    failed = []
    for record in edits:
        if cancelled():
            break
        try:
            restore(client, records, record)
        except ValueError as exc:
            failed.append(f"{record['ref']['message_id']} · {exc}")
        else:
            done += 1
        progress(f"{done + len(failed)} / {len(edits)}")
    return L("已恢复 ", "Restored ") + str(done) + "  " + "\n".join(failed)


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
        raise ValueError(tr("目录为空或更新后页数减少，请另发新目录，手工核对旧页"))
    if plan.get("pending"):
        raise ValueError(tr("上次发布结果未确认，请先在 Telegram 核对"))
    for index, previous in enumerate(old):
        ref = {"chat_id": chat, "message_id": previous["id"]}
        if cancelled():
            raise InterruptedError(tr("已取消核对"))
        if current(client, ref)["content"].get("text") != previous["text"]:
            raise ValueError(tr("原目录已被修改，已停止更新"))
        if not same_text(previous["text"], pages[index]):
            editable(client, ref)
    sent = list(old)
    record = dict(plan, sent=sent, pages=pages, pending=0, operation=uuid4().hex,
                  resume_auto=plan.get("resume_auto", plan.get("auto", False)), auto=False)
    record.pop("rejected", None)
    records.save("catalog", record)
    records.discard_pages(plan.get("operation"))
    for i, page in enumerate(pages):
        if cancelled():
            raise InterruptedError(tr('已停止，前 {0} 页已处理').format(i))
        if i < len(old) and same_text(old[i]["text"], page):
            continue
        submitted = False
        query = {"chat_id": chat, "input_message_content": text_content(page)}
        try:
            if i < len(old):
                mid = old[i]["id"]
                if current(client, {"chat_id": chat, "message_id": mid})["content"].get("text") != old[i]["text"]:
                    raise ValueError(tr("原目录刚刚被修改"))
                records.checkpoint(record, i)
                result = write(client, {"@type": "editMessageText", **query, "message_id": mid},
                               lambda mid=mid, expected=old[i]["text"]: current(client, {"chat_id": chat, "message_id": mid})["content"].get("text")
                               == expected)
                if result["id"] != mid or not same_text(result["content"]["text"], page):
                    raise ValueError(tr("服务器返回的目录与预览不一致"))
                sent[i] = dict(id=mid, text=result["content"]["text"])
            else:
                records.checkpoint(record, i)
                result = client.request({"@type": "sendMessage", **query,
                                         "topic_id": {"@type": "messageTopicForum", "forum_topic_id": topic}
                                         if topic else None}, retry_rate_limit=True)
                submitted = True
                receipt = client.wait_for_send_results([result], chat_id=chat, resend_file_references=False)
                if len(receipt.get("succeeded", [])) != 1:
                    raise RuntimeError(tr("未收到发送成功回执"))
                mid = receipt["succeeded"][0]
                msg = current(client, {"chat_id": chat, "message_id": mid})
                if (msg.get("id") != mid or msg.get("chat_id", chat) != chat
                        or ("topic_id" in msg and (msg.get("topic_id") or {}).get("forum_topic_id",0) != (topic or 0))):
                    raise ValueError(tr("返回的目录目标不匹配"))
                actual = msg["content"]["text"]
                if not same_text(actual, page):
                    raise ValueError(tr("服务器返回的目录与预览不一致"))
                sent.append(dict(id=mid, text=actual))
        except Exception as exc:
            from .tdlib_common import TDLibError
            if isinstance(exc, TDLibError) and exc.response_received and not submitted:
                records.checkpoint(record, i, {"rejected": True})
                raise RuntimeError(tr('第 {0} 页已被拒绝，请在操作记录中续发。{1}').format(i + 1, exc)) from exc
            raise RuntimeError(tr('第 {0} 页未确认，请到 Telegram 核对，未自动重发。{1}').format(i + 1, exc)) from exc
        records.checkpoint(record, i, sent[i])
    operation = record.pop("operation")
    record.pop("pages")
    record.update(auto=record.pop("resume_auto"), pending=0)
    records.save("catalog", record)
    records.discard_pages(operation)
    return record


def matches(group, settings):
    return (settings["kind"] in {"全部媒体", group.media_kind}
            and settings["titles"] in {"全部标题", "有标题" if group.title else "无标题"})


def incremental(client, plan, cancelled, progress, *, cache=None):
    check_account(client, plan["account"])
    opts = plan["settings"]
    single = opts["group"] == "单条消息"
    from .message_history import with_link
    if cache is None:
        cache = {}
    key = (plan["source"]["chat_id"], plan["source"].get("forum_topic_id"), single, plan["cursor"])
    if key not in cache:
        cache[key] = read_groups(client, plan["source"], cancelled, after_id=plan["cursor"], links=False,
                                 single=single, progress=progress)
    groups = cache[key]
    rows = {r["key"]: r for r in plan["entries"]}
    for group in groups:
        label = group.label(opts["fallback"])
        if matches(group, opts) and label:
            if cancelled():
                raise InterruptedError(tr("增量更新已取消"))
            row = entry(with_link(client, group, single=single), label, single)
            rows.setdefault(row["key"], row)
    maximum = client.request({"@type": "getOption", "name": "message_text_length_max"})["value"]
    updated = dict(plan, entries=list(rows.values()), cursor=max([plan["cursor"], getattr(groups, "scanned_id", 0)] + [g.first.id for g in groups]))
    return updated, pages_for(updated["entries"], opts, int(maximum))
