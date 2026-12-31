"""Freeze routing and edits before queueing. Rules always see the original messages."""

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import math
from string import Formatter

from ..i18n import label as L
from .media_download import CONTENT_TYPE_LABELS
from .rich_text import formatted, units, validate_entities

EDITABLE = (set(CONTENT_TYPE_LABELS) - {"messageVideoNote"}) | {"messageText"}


def matches(rule, item):
    key, value = rule["field"], str(rule["value"]).strip()
    if not value:
        raise ValueError(L("请填写路由条件", "Empty route condition"))
    if key in ("text", "name"):
        return value.casefold() in item[key].casefold()
    if key == "kind":
        return item["kind"] == value
    if key in ("sender", "topic"):
        return item.get(key, 0) == int(value)
    if key in ("min", "max"):
        threshold = float(value)
        if not math.isfinite(threshold) or threshold < 0:
            raise ValueError(L("无效的文件大小", "Invalid file size"))
        size = item["size"] / 2**20
        return bool(size) and (size >= threshold if key == "min" else size < threshold)
    raise ValueError(L("未知的路由条件", "Unknown routing condition"))


def expand(template, item, text):
    fields = dict(
        text=text,
        filename=item["name"],
        id=str(item["mid"]),
        sender=str(item.get("sender", 0)),
        date=datetime.fromtimestamp(item["date"]).date().isoformat(),
    )
    parts = []
    for literal, key, spec, conversion in Formatter().parse(template):
        parts.append(literal)
        if key is not None:
            if key not in fields or spec or conversion:
                raise ValueError(
                    L("模板只支持列出的变量", "Unsupported template field")
                )
            parts.append(fields[key])
    return "".join(parts)


def edit(item, settings, overrides, primary, remove):
    original = item["text"]
    old_entities = item.get("entities", [])
    text = "" if remove and item["kind"] != "messageText" else original
    override = overrides.get(str(item["mid"]))
    if override is not None:
        text = override
    elif settings and (text or primary):
        if settings.get("find"):
            text = text.replace(settings["find"], settings.get("replace", ""))
        text = expand(settings.get("template") or "{text}", item, text)
    if text == original and not (remove and original and item["kind"] != "messageText"):
        return None
    if item["kind"] not in EDITABLE:
        raise ValueError(
            L("此消息不支持编辑", "Cannot edit this message") + f" #{item['mid']}"
        )
    if item["kind"] == "messageText" and not text.strip():
        raise ValueError(L("消息正文不能为空", "Empty text message"))
    entities = []
    if original and text.count(original) == 1:
        shift = units(text[: text.index(original)])
        entities = [dict(e, offset=e["offset"] + shift) for e in old_entities]
    validate_entities(text, entities)
    return formatted(text, entities)


def plan(
    items,
    default,
    rules,
    settings,
    overrides,
    *,
    remove=False,
    skip_unmatched=False,
    caption_limit=1024,
    text_limit=4096,
):
    groups = defaultdict(list)
    for item in sorted(items, key=lambda i: i["mid"]):
        groups[("a", item["album"]) if item["album"] else ("m", item["mid"])].append(
            item
        )
    prepared = []
    for group in groups.values():
        index = next(
            (
                i
                for i, rule in enumerate(rules, 1)
                if any(matches(rule, m) for m in group)
            ),
            0,
        )
        if index:
            target = rules[index - 1].get("target")
            if rules[index - 1].get("skip"):
                continue
        elif skip_unmatched:
            continue
        else:
            target = default
        if not target or not target.get("chat_id"):
            raise ValueError(
                L(
                    "请给未匹配的消息选择默认目标",
                    "Choose a default destination for unmatched messages",
                )
            )
        primary = next((m for m in group if m["text"]), group[0])
        for item in group:
            row = dict(item, destination=deepcopy(target), rule=index)
            edited = edit(item, settings, overrides, item is primary, remove)
            if edited is not None:
                limit = text_limit if item["kind"] == "messageText" else caption_limit
                if units(edited["text"]) > limit:
                    raise ValueError(
                        f"#{item['mid']} · "
                        + L("编辑后超过长度限制", "Edited text exceeds limit")
                        + f" ({limit})"
                    )
                row["out"] = edited
            prepared.append(row)
    if not prepared:
        raise ValueError(
            L("规则已跳过全部选中消息", "Rules skipped all selected messages")
        )
    return prepared


def regroup(items, size):
    """Preserve source order within each destination after routing."""
    if not 2 <= size <= 10:
        raise ValueError("Invalid album size")
    destinations = defaultdict(list)
    result = []
    for item in sorted(items, key=lambda x: x["mid"]):
        if item["kind"] not in ("messagePhoto", "messageVideo"):
            raise ValueError(L("重组仅支持照片和视频", "Only photos and videos can be regrouped"))
        target = item.get("destination") or {}
        row = dict(item)
        destinations[target.get("chat_id"), target.get("forum_topic_id") or 0].append(row)
        result.append(row)
    for group in destinations.values():
        for start in range(0, len(group), size):
            block = group[start:start + size]
            if len(block) > 1:
                ids = [row["mid"] for row in block]
                for row in block:
                    row["bundle"] = ids
    return result


def resume_items(rows, retry_partial=False):
    """Never include delivered members or split a bundle with unresolved receipts."""
    done = {i["mid"] for i, state, *_ in rows if state == "done"}
    unknown = {i["mid"] for i, state, *_ in rows if state == "unknown"}
    items = []
    partial = 0
    for item, state, *_ in rows:
        if state in ("done", "unknown"):
            continue
        bundle = item.get("bundle")
        if bundle:
            if not unknown.isdisjoint(bundle):
                continue
            if not done.isdisjoint(bundle):
                partial += 1
                if not retry_partial or (retry_partial is not True and item["mid"] not in retry_partial):
                    continue
                item = dict(item, bundle=[item["mid"]])
        items.append(item)
    return items, partial
