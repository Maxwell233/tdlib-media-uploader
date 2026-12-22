"""Catalog and caption plans. All template values are literal text."""

from dataclasses import dataclass
from itertools import groupby
from string import Formatter

from .rich_text import entity, formatted, units


def expand(template, fields):
    parts = []
    for literal, name, spec, conversion in Formatter().parse(template):
        parts.append(literal)
        if name is not None:
            if name not in fields or spec or conversion:
                raise ValueError(f"不支持的模板变量或格式 {{{name}}}")
            parts.append(str(fields[name]))
    return "".join(parts).strip()


def fields(group):
    videos = sum(item.kind == "messageVideo" for item in group.items)
    seconds = sum(item.duration for item in group.items)
    return dict(title=group.title, date=group.date.isoformat(), filename=next(iter(group.names), ""),
                video_count=videos, photo_count=len(group.items) - videos,
                duration=f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}",
                link=group.link, topic=group.topic_name or "未分话题")


def entry(group, title, single=False):
    if not group.link or not title.strip():
        raise ValueError("目录条目缺少标题或链接")
    key = f"{group.first.chat}:m{group.first.id}" if single else group.key
    return dict(fields(group), title=title.strip(), key=key, mid=group.first.id,
                public=group.public, tid=group.first.topic)


def pages_for(entries, settings, limit):
    """Split only at whole entries. Each page has its own UTF-16 offsets."""
    mode = settings["group"]
    rows = sorted(entries, key=lambda row: row["mid"], reverse=settings["descending"])
    if mode == "话题":
        rows.sort(key=lambda row: row["tid"])

    def section(row):
        if mode == "日期":
            return row["date"]
        if mode == "月份":
            return row["date"][:7]
        if mode == "话题":
            return row["topic"]
        return ""

    heading = settings["heading"].strip()
    pages = []
    text = heading
    entities = []
    index = 0
    for label, items in groupby(rows, section):
        for i, row in enumerate(items):
            index += 1
            line = expand(settings["template"], dict(row, index=index))
            if not line:
                raise ValueError("目录模板生成了空条目")
            while True:
                subtitle = label if not i or not entities else ""
                prefix = "\n".join(filter(None, (text, subtitle)))
                if prefix:
                    prefix += "\n"
                if len(prefix) + len(line) <= limit and len(entities) < 100:
                    break
                if not entities:
                    raise ValueError(f"第 {index} 条和标题合计超过 {limit} 字符，请缩短")
                pages.append(formatted(text, entities))
                text, entities = heading, []
            entities.append(entity("TextUrl", units(prefix), units(line), url=row["link"]))
            text = prefix + line
    if entities:
        pages.append(formatted(text, entities))
    return pages


@dataclass(frozen=True)
class Change:
    group: object
    item: object
    new: dict


def caption_change(group, options, limit):
    """Return a change or an explicit reason not to offer one."""
    if group.media_kind != "视频":
        return None, "仅处理全视频组"
    if len(group.names) != len(group.items):
        return None, "缺少原始文件名"
    titled = [m for m in group.items if m.caption.get("text")]
    if len(titled) > 1:
        return None, "组内有多条标题"
    if titled and options["policy"] == "仅补空标题":
        return None, "已有标题"
    item = titled[0] if titled else group.first
    names = group.names
    numbered = "\n".join(f"{i}. {name}" for i, name in enumerate(names, 1))
    values = dict(fields(group), first_filename=names[0], filenames="\n".join(names),
                  numbered_filenames=numbered)
    text = expand(options["template"], values)
    if not text:
        return None, "模板结果为空"
    entities = []
    original = item.caption["text"]
    if original and options["policy"] == "追加":
        if original == text or original.endswith("\n" + text):
            return None, "已追加过"
        text = original + "\n\n" + text
        entities = item.caption.get("entities", [])
    if text == original:
        return None, "无变化"
    if len(text) > limit:
        return None, f"超过 {limit} 字符"
    return Change(group, item, formatted(text, entities)), ""
