# -*- coding: utf-8 -*-
"""Regression tests for Telegram-native caption styles and matching previews."""

from __future__ import annotations

from types import SimpleNamespace

from tdlib_media_uploader.core.caption_style import (
    caption_entities,
    caption_html,
    formatted_caption_for_config,
    normalize_styles,
    split_caption_segments,
    utf16_units,
)


def test_normalize_styles_and_code_exclusivity():
    assert normalize_styles(["bold", "italic", "bold", "unknown"]) == ("bold", "italic")
    assert normalize_styles("bold, underline") == ("bold", "underline")
    assert normalize_styles(["underline", "code", "spoiler"]) == ("code",)
    assert normalize_styles(None) == ()


def test_caption_entities_use_utf16_offsets_and_exclude_newline():
    text = "📷 Album 1\n1. 旅行01.mp4\n2. 旅行02.mp4"
    entities = caption_entities(
        text,
        ("bold", "italic"),
        ("underline",),
        split_mode="first_line",
    )
    assert [e["type"]["@type"] for e in entities] == [
        "textEntityTypeBold",
        "textEntityTypeItalic",
        "textEntityTypeUnderline",
    ]
    first_len = utf16_units("📷 Album 1")
    assert entities[0]["offset"] == 0 and entities[0]["length"] == first_len
    assert entities[2]["offset"] == first_len + 1
    assert entities[2]["length"] == utf16_units("1. 旅行01.mp4\n2. 旅行02.mp4")
    assert text[
        entities[2]["offset"] : entities[2]["offset"] + entities[2]["length"]
    ].endswith("旅行02.mp4")


def test_split_caption_segments_auto_detects_numbered_file_list():
    heading, files = split_caption_segments(
        "自定义第一行\n自定义第二行\n1. a.mp4\n2. b.mp4",
        numbered=True,
        split_mode="auto",
    )
    assert heading == "自定义第一行\n自定义第二行"
    assert files == "1. a.mp4\n2. b.mp4"
    assert split_caption_segments("Album 1", include_filenames=False)[1] == ""


def test_formatted_caption_for_config_respects_kind_settings():
    config = SimpleNamespace(
        CAPTION_GROUP_TITLE_STYLES=("bold",),
        CAPTION_FILENAME_STYLES=("code",),
        VIDEO_CAPTION_INCLUDE_FILENAMES=True,
        VIDEO_CAPTION_INCLUDE_FILENAME_NUMBERS=True,
    )
    payload = formatted_caption_for_config(
        "Album 1\n1. a.mp4",
        config,
        "video",
    )
    assert payload["@type"] == "formattedText"
    assert [e["type"]["@type"] for e in payload["entities"]] == [
        "textEntityTypeBold",
        "textEntityTypeCode",
    ]


def test_caption_html_escapes_input_and_matches_entities():
    html = caption_html(
        "A <B> & C\n1. x.mp4",
        ("bold",),
        ("code",),
        split_mode="first_line",
        line_separator=" ／ ",
    )
    assert "<b>A &lt;B&gt; &amp; C</b>" in html
    assert "monospace" in html
    assert "1. x.mp4" in html
