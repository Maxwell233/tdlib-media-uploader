# -*- coding: utf-8 -*-
"""Regression tests for keeping original captions and custom upload numbering/styles."""

from __future__ import annotations

from types import SimpleNamespace

from tdlib_media_uploader.config import loader as loader_module
from tdlib_media_uploader.config.snapshot import snapshot_config
from tdlib_media_uploader.core import album as album_module
from tdlib_media_uploader.core.caption_style import (
    caption_entities, caption_html, utf16_units,
)
from tdlib_media_uploader.media import image_pipeline, mixed_pipeline, video_pipeline
from tdlib_media_uploader.telegram.titles import (
    TitleGroup, TitleItem, TitleOptions, build_title_groups, edit_caption_query,
    format_title_caption, new_title_groups,
)


def _items():
    return (
        TitleItem(1, "messageVideo", "旅行01.mp4", caption="旅行实拍 · 原说明"),
        TitleItem(2, "messageVideo", "旅行02.mp4"),
    )


def test_keep_original_caption_places_it_between_heading_and_filenames():
    items = _items()
    caption = format_title_caption(
        3, items, keep_original_caption=True, original_caption=items[0].caption,
        prefix="合集",
    )
    assert caption == "合集 3\n旅行实拍 · 原说明\n1. 旅行01.mp4\n2. 旅行02.mp4"
    assert format_title_caption(
        3, items, keep_original_caption=False, original_caption=items[0].caption,
        prefix="合集",
    ) == "合集 3\n1. 旅行01.mp4\n2. 旅行02.mp4"
    assert format_title_caption(
        3, items, keep_original_caption=True, original_caption="  \n ",
    ) == "Album 3\n1. 旅行01.mp4\n2. 旅行02.mp4"


def test_keep_original_caption_respects_limit_and_options_round_trip():
    items = _items()
    caption = format_title_caption(
        1, items, keep_original_caption=True,
        original_caption="这是一段很长的原始说明文字" * 5,
        limit=40,
    )
    assert len(caption) <= 40
    assert caption.startswith("Album 1\n")
    assert "…" in caption
    options = TitleOptions(keep_original_caption=True, prefix="合集", start=5)
    assert TitleOptions.from_dict(options.to_dict()) == options
    assert TitleOptions.from_dict({"include_title": True}).keep_original_caption is False


def test_build_and_retitle_groups_keep_original_caption():
    messages = [
        {
            "id": 10, "media_album_id": 7, "date": 1,
            "content": {
                "@type": "messageVideo", "video": {"file_name": "a.mp4"},
                "caption": {"@type": "formattedText", "text": "原说明", "entities": []},
            },
        },
        {
            "id": 11, "media_album_id": 7, "date": 1,
            "content": {"@type": "messageVideo", "video": {"file_name": "b.mp4"}},
        },
    ]
    options = TitleOptions(keep_original_caption=True, prefix="合集", start=2)
    groups = build_title_groups(messages, options=options)
    assert len(groups) == 1
    assert groups[0].caption == "合集 2\n原说明\n1. a.mp4\n2. b.mp4"
    assert groups[0].original_caption == "原说明"
    updated = new_title_groups(groups, TitleOptions(keep_original_caption=True, prefix="相册", start=9))
    assert updated[0].caption == "相册 9\n原说明\n1. a.mp4\n2. b.mp4"


def test_edit_caption_query_leaves_original_caption_unstyled():
    caption = "合集 1\n原说明\n1. a.mp4\n2. b.mp4"
    query = edit_caption_query(
        -100, 42, caption, heading_styles=("bold",), filename_styles=("italic",),
        middle_text="原说明",
    )
    entities = query["caption"]["entities"]
    assert [e["type"]["@type"] for e in entities] == [
        "textEntityTypeBold", "textEntityTypeItalic",
    ]
    heading_len = utf16_units("合集 1")
    files_offset = utf16_units("合集 1\n原说明\n")
    assert entities[0]["offset"] == 0 and entities[0]["length"] == heading_len
    assert entities[1]["offset"] == files_offset
    assert entities[1]["length"] == utf16_units("1. a.mp4\n2. b.mp4")
    html = caption_html(caption, ("bold",), ("italic",), middle_text="原说明", line_separator=" ／ ")
    assert "<b>合集 1</b>" in html and "原说明" in html and "<i>1. a.mp4" in html
    assert "<b>原说明</b>" not in html and "<i>原说明" not in html


def test_default_caption_entities_unchanged_without_middle_text():
    text = "Album 1\n1. a.mp4"
    entities = caption_entities(text, ("bold",), ("code",), split_mode="first_line")
    assert [e["type"]["@type"] for e in entities] == [
        "textEntityTypeBold", "textEntityTypeCode",
    ]
    assert entities[1]["offset"] == utf16_units("Album 1\n")


def test_settings_and_title_page_keep_original_checkbox(qt_app, tmp_path):
    from tdlib_media_uploader.gui.pages.title_editor import TitlePage
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.gui.settings.directory_title_panel import DirectoryTitlePanel

    prefs = UiPreferences(tmp_path / "prefs.json")
    panel = DirectoryTitlePanel(preferences=prefs)
    page = TitlePage(preferences=prefs)
    for target, check, preview, getter in (
        (panel, panel.title_keep_original_check, panel.title_preview_label,
         lambda t: t.title_payload()["keep_original_caption"]),
        (page, page.keep_original_check, page.options_preview_label,
         lambda t: t.title_options().keep_original_caption),
    ):
        check.setChecked(True)
        assert getter(target)
        text = preview.text()
        assert "旅行实拍 · 原说明" in text
        assert text.index("Album 1") < text.index("旅行实拍 · 原说明") < text.index("1. 旅行01.mp4")
        check.setChecked(False)
        assert "旅行实拍 · 原说明" not in preview.text()
    panel.title_keep_original_check.setChecked(True)
    assert panel.title_payload()["keep_original_caption"] is True
    panel.reset_title_defaults()
    assert panel.title_payload()["keep_original_caption"] is False
    panel.close()
    page.close()


def _upload_config(**overrides):
    cfg = snapshot_config(loader_module)
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_video_pipeline_custom_group_numbering(monkeypatch, tmp_path):
    monkeypatch.setattr(album_module, "CAPTIONS_DIR", tmp_path / "captions")
    cfg = _upload_config(
        VIDEO_READ_DATES=False,
        VIDEO_GROUP_MODE="fixed",
        VIDEO_ALBUM_SIZE=1,
        VIDEO_CAPTION_NUMBERING_ENABLED=True,
        VIDEO_CAPTION_PREFIX="合集",
        VIDEO_CAPTION_NUMBER_START=5,
    )
    monkeypatch.setattr(video_pipeline, "cfg", cfg)
    items = [{"path": str(tmp_path / f"v{i}.mp4"), "size": 1, "mtime_ns": i} for i in range(3)]
    plans = video_pipeline.build_album_plans(items)
    assert [p["caption"]["base_label"] for p in plans] == ["合集 5", "合集 6", "合集 7"]
    # Opt-in keeps the legacy date / Album N labels by default.
    cfg.VIDEO_CAPTION_NUMBERING_ENABLED = False
    legacy = video_pipeline.build_album_plans(items)
    assert [p["caption"]["base_label"] for p in legacy] == ["Album 1", "Album 2", "Album 3"]
    cfg.VIDEO_CAPTION_INCLUDE_GROUP_TITLE = False
    assert [p["caption"]["base_label"] for p in video_pipeline.build_album_plans(items)] == ["", "", ""]


def test_image_and_mixed_pipeline_custom_group_numbering(monkeypatch, tmp_path):
    monkeypatch.setattr(album_module, "CAPTIONS_DIR", tmp_path / "captions")
    cfg = _upload_config(
        IMAGE_ALBUM_SIZE=1,
        IMAGE_CAPTION_NUMBERING_ENABLED=True,
        IMAGE_CAPTION_PREFIX="图集",
        IMAGE_ALBUM_NUMBER_START=3,
        MIXED_CAPTION_NUMBERING_ENABLED=True,
        MIXED_CAPTION_PREFIX="联动",
        MIXED_CAPTION_NUMBER_START=8,
    )
    monkeypatch.setattr(image_pipeline, "cfg", cfg)
    monkeypatch.setattr(mixed_pipeline, "cfg", cfg)
    images = [tmp_path / f"i{i}.jpg" for i in range(2)]
    for path in images:
        path.write_bytes(b"x")
    image_plans = image_pipeline.build_album_plans(images)
    assert [p["caption"]["base_label"] for p in image_plans] == ["图集 3", "图集 4"]
    mixed_groups = [
        {"group_name": "A", "group_path": str(tmp_path / "A"),
         "items": [{"path": str(tmp_path / "a1.mp4"), "scan_size": 1, "scan_mtime_ns": 1}]},
        {"group_name": "B", "group_path": str(tmp_path / "B"),
         "items": [{"path": str(tmp_path / "b1.mp4"), "scan_size": 1, "scan_mtime_ns": 2}]},
    ]
    mixed_plans = mixed_pipeline.build_album_plans(mixed_groups)
    assert [p["caption"]["base_label"] for p in mixed_plans] == ["联动 8", "联动 9"]


def test_upload_panel_custom_numbering_and_style_rows(qt_app, tmp_path):
    from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel

    panel = UploadPanel(preferences=None)
    assert panel.video_caption_numbering_enabled.isChecked() is False
    assert panel.video_caption_prefix.text() == "Album"
    assert panel.video_caption_number_start.value() == 1
    panel.video_caption_numbering_enabled.setChecked(True)
    panel.video_caption_prefix.setText("合集")
    panel.video_caption_number_start.setValue(7)
    panel.video_group_style_row.checks["bold"].setChecked(True)
    assert panel.is_dirty()
    values = panel.collect_values()
    assert values[("video", "caption_numbering_enabled")] is True
    assert values[("video", "caption_prefix")] == "合集"
    assert values[("video", "caption_number_start")] == 7
    assert values[("caption", "group_title_styles")] == ["bold"]
    assert panel.image_group_style_row.styles() == ("bold",)
    assert panel.mixed_group_style_row.styles() == ("bold",)
    # Legacy profiles without the new fields remain applicable.
    fields = panel._profile_fields()
    assert "video_caption_prefix" in fields
    panel.close()
