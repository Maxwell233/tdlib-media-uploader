"""TDLib text parsing and entity coordinates. No session or network needed."""

from ..i18n import tr

from ..core.album import CaptionLimitError


def units(text):
    return len(text.encode("utf-16-le")) // 2


def entity(kind, offset, length, **fields):
    return {"@type": "textEntity", "offset": offset, "length": length,
            "type": {"@type": "textEntityType" + kind, **fields}}


def formatted(text, entities=()):
    return {"@type": "formattedText", "text": text,
            "entities": [{**e, "type": dict(e["type"])} for e in entities]}


def validate_entities(text, entities):
    if not isinstance(entities, (list, tuple)):
        raise ValueError(tr("标题实体列表无效"))
    if not entities:
        return
    boundaries = {0}
    offset = 0
    for char in text:
        offset += 2 if ord(char) > 65535 else 1
        boundaries.add(offset)
    for e in entities:
        if not isinstance(e, dict) or not isinstance(e.get("type"), dict):
            raise ValueError(tr("标题实体无效"))
        start, length = e.get("offset"), e.get("length")
        if (type(start) is not int or type(length) is not int or length <= 0
                or start not in boundaries or start + length not in boundaries
                or not str(e["type"].get("@type")).startswith("textEntityType")):
            raise ValueError(tr("标题实体类型或 UTF-16 范围无效"))


def parse_caption(raw, custom, mode="plain"):
    """Only parse the authored suffix, never a generated folder name or file list."""
    if mode == "plain" or not custom.strip():
        return formatted(raw)
    from .tdlib_common import TDJsonClient

    custom = custom.strip()
    if not raw.endswith(custom):
        raise CaptionLimitError(tr("自定义标题已变更，请重新编辑该组"))
    prefix = raw[:-len(custom)]
    if mode == "markdown":
        query = {"@type": "parseMarkdown", "text": formatted(custom)}
    elif mode == "markdown_v2":
        query = {"@type": "parseTextEntities", "text": custom,
                 "parse_mode": {"@type": "textParseModeMarkdown", "version": 2}}
    else:
        raise CaptionLimitError(tr("标题格式无效"))
    result = TDJsonClient.execute(query) or {}
    if result.get("@type") != "formattedText":
        raise CaptionLimitError(tr("Markdown 解析失败，检查标记或转义符号。 ") + result.get("message", ""))
    entities = result.get("entities", [])
    if prefix and any(e["offset"] == 0 and e["type"]["@type"].endswith("BlockQuote") for e in entities):
        prefix = prefix.rstrip() + "\n"
    shift = units(prefix)
    return formatted(prefix + result["text"], [{**e, "offset": shift + e["offset"]} for e in entities])
