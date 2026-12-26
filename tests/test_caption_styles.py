# -*- coding: utf-8 -*-
"""Regression tests for Telegram-native caption styles and matching previews."""

from __future__ import annotations

from types import SimpleNamespace

from tdlib_media_uploader.core.caption_style import (
    caption_entities, caption_html, formatted_caption, formatted_caption_for_config,
    normalize_styles, split_caption_segments, utf16_units,
)
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.settings.directory_title_panel import DirectoryTitlePanel
from tdlib_media_uploader.telegram.titles import edit_caption_query


def test_normalize_styles_and_code_exclusivity():
    assert normalize_styles(["bold", "italic", "bold", "unknown"]) == ("bold", "italic")
    assert normalize_styles("bold, underline") == ("bold", "underline")
    assert normalize_styles(["underline", "code", "spoiler"]) == ("code",)
    assert normalize_styles(None) == ()


def test_caption_entities_use_utf16_offsets_and_exclude_newline():
    text = "📷 Album 1\n1. 旅行01.mp4\n2. 旅行02.mp4"
    entities = caption_entities(
        text, ("bold", "italic"), ("underline",),
        split_mode="first_line",
    )
    assert [e["type"]["@type"] for e in entities] == [
        "textEntityTypeBold", "textEntityTypeItalic", "textEntityTypeUnderline",
    ]
    first_len = utf16_units("📷 Album 1")
    assert entities[0]["offset"] == 0 and entities[0]["length"] == first_len
    assert entities[2]["offset"] == first_len + 1
    assert entities[2]["length"] == utf16_units("1. 旅行01.mp4\n2. 旅行02.mp4")
    assert text[entities[2]["offset"]:entities[2]["offset"] + entities[2]["length"]].endswith(
        "旅行02.mp4"
    )


def test_split_caption_segments_auto_detects_numbered_file_list():
    heading, files = split_caption_segments(
        "自定义第一行\n自定义第二行\n1. a.mp4\n2. b.mp4",
        numbered=True, split_mode="auto",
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
        "Album 1\n1. a.mp4", config, "video",
    )
    assert payload["@type"] == "formattedText"
    assert [e["type"]["@type"] for e in payload["entities"]] == [
        "textEntityTypeBold", "textEntityTypeCode",
    ]


def test_caption_html_escapes_input_and_matches_entities():
    html = caption_html(
        "A <B> & C\n1. x.mp4",
        ("bold",), ("code",),
        split_mode="first_line", line_separator=" ／ ",
    )
    assert "<b>A &lt;B&gt; &amp; C</b>" in html
    assert "monospace" in html
    assert "1. x.mp4" in html


def test_write_config_values_persists_style_arrays(tmp_path):
    import tomllib
    from tdlib_media_uploader.gui.config_service import write_config_values

    path = tmp_path / "config.toml"
    path.write_text("[telegram]\napi_id = 1\n", encoding="utf-8")
    assert write_config_values(
        {("caption", "group_title_styles"): ["bold", "italic"]},
        config_path=path, reloader=lambda: "",
    ) == ""
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["caption"]["group_title_styles"] == ["bold", "italic"]


def test_edit_caption_query_attaches_style_entities():
    query = edit_caption_query(
        -100, 42, "Album 1\n1. a.mp4",
        heading_styles=("bold",), filename_styles=("italic",),
        include_filenames=True, numbered=True,
    )
    assert query["@type"] == "editMessageCaption"
    assert [e["type"]["@type"] for e in query["caption"]["entities"]] == [
        "textEntityTypeBold", "textEntityTypeItalic",
    ]


def test_settings_and_title_page_style_rows_sync_and_preview(qt_app, tmp_path, monkeypatch):
    from tdlib_media_uploader.gui import config_service
    from tdlib_media_uploader.gui.settings import directory_title_panel as panel_module
    from tdlib_media_uploader.gui.pages import title_editor as page_module

    written = []
    monkeypatch.setattr(panel_module, "get_cfg", lambda name, default=(): default)
    monkeypatch.setattr(panel_module, "write_config_values", lambda values: written.append(values) or "")
    monkeypatch.setattr(page_module, "get_cfg", lambda name, default=(): default)
    monkeypatch.setattr(page_module, "write_config_values", lambda values: written.append(values) or "")
    monkeypatch.setattr(config_service, "write_config_values", lambda values: written.append(values) or "")

    prefs = UiPreferences(tmp_path / "prefs.json")
    panel = DirectoryTitlePanel(preferences=prefs)
    page = TitlePage(preferences=prefs)
    for target, group_row, files_row, preview in (
        (panel, panel.group_style_row, panel.filename_style_row, panel.title_preview_label),
        (page, page.group_style_row, page.filename_style_row, page.options_preview_label),
    ):
        group_row.checks["bold"].setChecked(True)
        assert "<b>Album 1</b>" in preview.text()
        files_row.checks["code"].setChecked(True)
        assert "monospace" in preview.text()
        group_row.checks["italic"].setChecked(True)
        assert group_row.styles() == ("bold", "italic")
        group_row.checks["code"].setChecked(True)
        assert group_row.styles() == ("code",)
        group_row.set_styles(("bold",))
        assert group_row.styles() == ("bold",)
        heading_check = target.title_group_check if target is panel else target.group_title_check
        files_check = target.title_filenames_check if target is panel else target.filenames_check
        heading_check.setChecked(False)
        assert not group_row.isEnabled()
        heading_check.setChecked(True)
        assert group_row.isEnabled()
        files_check.setChecked(False)
        assert not files_row.isEnabled()
        files_check.setChecked(True)
        assert files_row.isEnabled()

    assert panel.caption_style_values() == {
        ("caption", "group_title_styles"): ["bold"],
        ("caption", "filename_styles"): ["code"],
    }
    assert panel.save_preferences()
    assert any(("caption", "group_title_styles") in item for item in written)
