"""Display Telegram entities as Qt formats without interpreting user HTML."""

from ..i18n import tr

from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor


def show_formatted(edit, value):
    edit.setPlainText(value["text"])
    cursor = QTextCursor(edit.document())
    for item in value["entities"]:
        start = item["offset"]
        cursor.setPosition(start)
        cursor.setPosition(start + item["length"], QTextCursor.MoveMode.KeepAnchor)
        fmt = QTextCharFormat()
        spec = item["type"]
        kind = spec["@type"].removeprefix("textEntityType")
        if kind == "Bold":
            fmt.setFontWeight(QFont.Weight.Bold)
        elif kind == "Italic":
            fmt.setFontItalic(True)
        elif kind == "Underline":
            fmt.setFontUnderline(True)
        elif kind == "Strikethrough":
            fmt.setFontStrikeOut(True)
        elif kind == "TextUrl":
            fmt.setForeground(QColor("#2884d1"))
            fmt.setFontUnderline(True)
            fmt.setToolTip(spec["url"])
        elif kind == "Spoiler":
            fmt.setForeground(QColor("#687384"))
            fmt.setBackground(QColor("#687384"))
        elif kind in {"Code", "Pre", "PreCode"}:
            fmt.setFontFixedPitch(True)
            fmt.setFontFamilies(["Consolas", "Menlo", "monospace"])
        elif kind.endswith("BlockQuote"):
            fmt.setForeground(QColor("#169579"))
            fmt.setFontItalic(True)
        elif kind == "CustomEmoji":
            fmt.setToolTip(tr('自定义表情 {0} · 预览显示静态占位符').format(spec['custom_emoji_id']))
        cursor.mergeCharFormat(fmt)
