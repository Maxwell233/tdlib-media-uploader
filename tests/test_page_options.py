# -*- coding: utf-8 -*-
"""Formatting options for directory messages and the title editor page."""

from __future__ import annotations

from datetime import datetime

from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram import toc, titles

CHANNEL = {
    "target_mode": "channel", "chat_id": -1001234567001,
    "forum_topic_id": 0, "channel_chat_id": -1001234567001,
}


def _record(message_id, when, name, group="片单", kind="video", root=r"D:\media\shows", size=10):
    return {
        "source_key": f"src-{root}", "kind": kind, "source_root": root,
        "chat_id": CHANNEL["chat_id"], "message_id": message_id, "size": size,
        "media_kind": kind, "group_name": group, "month_key": group,
        "sent_at": "2026-10-05T12:00:00+00:00", "capture_time": when,
        "relative_path": name,
    }


def _records():
    return [
        _record(10, "2026-10-03T09:00:00+08:00", "a.mp4", group="A"),
        _record(11, "2026-10-03T09:05:00+08:00", "b.mp4", group="A"),
        _record(20, "2026-10-06T08:00:00+08:00", "c.mp4", group="B"),
        _record(30, "2026-11-01T08:00:00+08:00", "d.jpg", group="C", kind="image", root=r"D:\media\pics"),
    ]


# ---------------------------------------------------------------------------
# Directory entry formatting
# ---------------------------------------------------------------------------

def test_default_format_matches_original_subtitles():
    for grouping in ("album", "day", "month", "folder", "kind"):
        for group in toc.group_local_records(_records(), grouping):
            assert group.meta_ready
            assert toc.format_entry_subtitle(group) == group.subtitle
    messages = [
        toc.HistoryMessage(1, int(datetime(2026, 10, 3, 9, 12).timestamp()), 7, "行程 A", "messagePhoto"),
        toc.HistoryMessage(2, int(datetime(2026, 10, 3, 9, 13).timestamp()), 7, "", "messagePhoto"),
        toc.HistoryMessage(3, int(datetime(2026, 10, 4, 10, 0).timestamp()), 0, "单条", "messagePhoto"),
    ]
    for grouping in ("album", "day", "month"):
        for group in toc.group_history_messages(messages, grouping):
            assert group.meta_ready
            assert toc.format_entry_subtitle(group) == group.subtitle


def test_entry_format_options_control_time_count_albums_and_index():
    albums = toc.group_local_records(_records(), "album")
    first = albums[0]
    assert first.count == 3 and first.when_iso.endswith("09:00")
    assert toc.format_entry_subtitle(first, toc.TocFormatOptions(time_mode="date")) == "3 个文件 · 2026-10-03"
    assert toc.format_entry_subtitle(first, toc.TocFormatOptions(time_mode="none")) == "3 个文件"
    assert toc.format_entry_subtitle(
        first, toc.TocFormatOptions(time_mode="none", include_count=False, include_albums=False)
    ) == ""

    folders = toc.group_local_records(_records(), "folder")
    shows = next(group for group in folders if group.title == "shows")
    assert toc.format_entry_subtitle(shows) == shows.subtitle
    assert "个相册" in toc.format_entry_subtitle(shows)
    assert "个相册" not in toc.format_entry_subtitle(shows, toc.TocFormatOptions(include_albums=False))
    assert toc.format_entry_subtitle(shows, toc.TocFormatOptions(time_mode="date")) == shows.subtitle

    days = toc.group_local_records(_records(), "day")
    # Day titles already are the date: no duplicate date is appended.
    assert toc.format_entry_subtitle(days[0], toc.TocFormatOptions(time_mode="none")) == "2 个文件"
    assert toc.format_entry_subtitle(days[0]) == days[0].subtitle

    full = toc.compose_toc(albums, title="目录", options=toc.TocFormatOptions())
    dated = [group for group in albums if group.when_iso]
    for group in dated:
        assert group.when_iso in full.text
    assert "1. " in full.text

    compact = toc.compose_toc(
        albums, title="目录",
        options=toc.TocFormatOptions(include_index=False, include_count=False,
                                     include_albums=False, time_mode="none"),
    )
    assert "1. " not in compact.text
    assert "个文件" not in compact.text
    assert "2026-" not in compact.text
    assert len(compact.text) < len(full.text)

    date_only = toc.compose_toc(albums, title="目录", options=toc.TocFormatOptions(time_mode="date"))
    assert "2026-10-03" in date_only.text
    assert "09:00" not in date_only.text

    history = toc.group_history_messages([
        toc.HistoryMessage(1, int(datetime(2026, 10, 3, 9, 12).timestamp()), 7, "行程", "messagePhoto"),
    ], "album")
    assert "2 条消息" not in "".join(toc.format_entry_subtitle(g) for g in history)
    assert toc.format_entry_subtitle(history[0], toc.TocFormatOptions(time_mode="none")) == "1 条消息"
    assert toc.format_entry_subtitle(history[0], toc.TocFormatOptions(time_mode="date")).endswith("2026-10-03")


def test_layout_options_pack_entries_instead_of_one_line_each():
    groups = [
        toc.TocGroup(key=f"k{i}", title=f"标题{i + 1}", message_id=i + 1, count=1,
                     subtitle="1 个文件", url=f"https://t.me/c/1/{i + 1}")
        for i in range(5)
    ]
    assert toc.TocFormatOptions().layout == "flow"
    flow = toc.compose_toc(groups, title="目录", options=toc.TocFormatOptions())
    lines = toc.compose_toc(groups, title="目录", options=toc.TocFormatOptions(layout="lines"))
    two = toc.compose_toc(groups, title="目录", options=toc.TocFormatOptions(layout="two"))
    three = toc.compose_toc(groups, title="目录", options=toc.TocFormatOptions(layout="three"))

    # Compact flow: all entries share one paragraph, separated by the bar.
    assert flow.text.splitlines()[2:] == [
        "1. 标题1 · 1 个文件 ｜ 2. 标题2 · 1 个文件 ｜ 3. 标题3 · 1 个文件"
        " ｜ 4. 标题4 · 1 个文件 ｜ 5. 标题5 · 1 个文件",
    ]
    # List layout keeps the legacy one-entry-per-line output (blank line after meta).
    assert lines.text.splitlines()[2:] == [
        "", "1. 标题1 · 1 个文件", "2. 标题2 · 1 个文件", "3. 标题3 · 1 个文件",
        "4. 标题4 · 1 个文件", "5. 标题5 · 1 个文件",
    ]
    assert len(flow.text.splitlines()) < len(lines.text.splitlines())

    assert two.text.splitlines()[2:] == [
        "1. 标题1 · 1 个文件 ｜ 2. 标题2 · 1 个文件",
        "3. 标题3 · 1 个文件 ｜ 4. 标题4 · 1 个文件",
        "5. 标题5 · 1 个文件",
    ]
    assert three.text.splitlines()[2:] == [
        "1. 标题1 · 1 个文件 ｜ 2. 标题2 · 1 个文件 ｜ 3. 标题3 · 1 个文件",
        "4. 标题4 · 1 个文件 ｜ 5. 标题5 · 1 个文件",
    ]
    for document in (flow, lines, two, three):
        page = document.pages[0]
        toc.validate_toc_content(page.input_content())
        links = [e for e in page.entities if e["type"]["@type"] == "textEntityTypeTextUrl"]
        assert len(links) == 5
    assert toc.TocFormatOptions(layout="bogus").normalized().layout == "flow"
    assert toc.TocFormatOptions.from_dict({"layout": "two"}).layout == "two"


def test_format_options_normalisation_and_serialisation():
    assert toc.TocFormatOptions.from_dict(None).to_dict() == {
        "include_index": True, "include_count": True, "include_albums": True,
        "time_mode": "datetime", "layout": "flow",
    }
    parsed = toc.TocFormatOptions.from_dict({
        "include_index": False, "include_count": 0, "include_albums": True,
        "time_mode": "bogus", "layout": "three",
    })
    assert parsed.include_index is False and parsed.include_count is False
    assert parsed.time_mode == "datetime" and parsed.layout == "three"
    assert toc.TocFormatOptions(time_mode="date").normalized().time_mode == "date"
    assert toc.format_entry_subtitle(
        toc.TocGroup(key="x", title="T", message_id=1, subtitle="旧副标题  空格"),
        toc.TocFormatOptions(include_count=False, time_mode="none"),
    ) == "旧副标题 空格"


# ---------------------------------------------------------------------------
# Title prefix / start number
# ---------------------------------------------------------------------------

def _messages():
    return [
        {"id": 10, "date": 100, "media_album_id": 0, "content": {
            "@type": "messagePhoto", "caption": {"@type": "formattedText", "text": ""},
            "show_caption_above_media": False}},
        {"id": 11, "date": 101, "media_album_id": 500, "content": {
            "@type": "messageDocument", "caption": {"@type": "formattedText", "text": "旧"},
            "document": {"file_name": "文.pdf"}}},
        {"id": 12, "date": 102, "media_album_id": 500, "content": {
            "@type": "messagePhoto", "caption": {"@type": "formattedText", "text": "旧"},
            "show_caption_above_media": False}},
    ]


def test_title_options_prefix_and_start_number():
    default = titles.TitleOptions()
    assert default.prefix == "Album" and default.start == 1
    assert titles.TitleOptions.from_dict(None) == default
    assert titles.TitleOptions(prefix="  ", start=0).normalized() == default
    assert titles.TitleOptions(prefix=" 相册  集 ", start=20000).normalized() == titles.TitleOptions(
        prefix="相册 集", start=9999,
    )

    groups = titles.build_title_groups(
        _messages(), options=titles.TitleOptions(prefix="相册", start=5),
    )
    assert [group.number for group in groups] == [5, 6]
    assert [group.base_title for group in groups] == ["相册 5", "相册 6"]
    assert groups[0].caption == "相册 5\n1. 图片"
    assert groups[1].caption == "相册 6\n1. 文.pdf\n2. 图片"
    assert groups[0].to_dict()["number"] == 5

    plain = titles.build_title_groups(_messages(), options=titles.TitleOptions(include_title=False, start=9))
    assert [group.number for group in plain] == [9, 10]
    assert [group.base_title for group in plain] == ["", ""]

    rerendered = titles.new_title_groups(groups, titles.TitleOptions(prefix="Album", start=1))
    assert [group.number for group in rerendered] == [1, 2]
    assert [group.base_title for group in rerendered] == ["Album 1", "Album 2"]
    assert rerendered[0].caption == "Album 1\n1. 图片"

    started = titles.new_title_groups(groups, titles.TitleOptions(prefix="集", start=20, numbered=False))
    assert [group.number for group in started] == [20, 21]
    assert started[1].caption == "集 21\n文.pdf\n图片"

    def request(query):
        assert query["@type"] == "getChatHistory"
        return {"@type": "messages", "total_count": 3, "messages": _messages()}

    extraction = titles.extract_title_history(
        request, CHANNEL["chat_id"], limit=10,
        options=titles.TitleOptions(prefix="相册", start=8),
    )
    assert [group.number for group in extraction.groups] == [8, 9]
    assert extraction.groups[1].caption.startswith("相册 9\n1. 文.pdf")


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def test_preferences_page_options_round_trip_and_tolerance(tmp_path):
    path = tmp_path / "ui.json"
    prefs = UiPreferences(path)
    assert prefs.page_options == {"toc": {}, "title": {}}
    assert prefs.get_page_options("toc") == {}
    assert prefs.save_page_options("toc", {"time_mode": "none", "include_index": False, "junk": [1]}) is True
    assert prefs.save_page_options("unknown", {"a": 1}) is False
    assert prefs.save_page_options("title", {"prefix": "相册", "start": 4, "include_title": True}) is True
    assert "page_options" in path.read_text(encoding="utf-8")

    reloaded = UiPreferences(path)
    assert reloaded.get_page_options("toc") == {"time_mode": "none", "include_index": False}
    assert reloaded.get_page_options("title") == {"prefix": "相册", "start": 4, "include_title": True}

    # Invalid entries in an old/new file are ignored instead of breaking load.
    path.write_text(
        '{"schema_version": 1, "page_options": {"toc": {"time_mode": "date", "bad": [1]}, '
        '"title": "oops"}}',
        encoding="utf-8",
    )
    tolerant = UiPreferences(path)
    assert tolerant.error is None
    assert tolerant.get_page_options("toc") == {"time_mode": "date"}
    assert tolerant.get_page_options("title") == {}


def test_preferences_save_failure_rolls_back(monkeypatch, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    prefs.page_options["toc"] = {"time_mode": "date"}

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("tdlib_media_uploader.gui.preferences.atomic_write_json", boom)
    assert prefs.save_page_options("toc", {"time_mode": "none"}) is False
    assert prefs.page_options["toc"] == {"time_mode": "date"}


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def _toc_extraction():
    groups = toc.group_local_records(_records(), "album")
    return toc.TocExtraction(
        mode="local", grouping="album", target=dict(CHANNEL),
        groups=tuple(groups), scanned=len(_records()),
    )


def test_toc_page_format_options_update_preview_and_persist(qt_app, tmp_path):
    path = tmp_path / "ui.json"
    page = TocPage(preferences=UiPreferences(path))
    page.resize(1100, 820)
    assert page.format_options() == toc.TocFormatOptions()
    assert page.time_combo.count() == 3
    assert page.layout_combo.count() == 4 and page.layout_combo.currentData() == "flow"
    page.set_source_choices([{"target": dict(CHANNEL), "names": {"chat_title": "频道"}, "records": 4}])
    page.apply_extract_result(_toc_extraction())
    full = page.preview_edit.toPlainText()
    assert "1. " in full and "个文件" in full and "2026-" in full
    assert " ｜ " in full
    assert "1/" in page.preview_info.text() or "共" in page.preview_info.text()

    # Switching the layout re-flows the preview without re-extracting.
    page.layout_combo.setCurrentIndex(page.layout_combo.findData("lines"))
    assert page.format_options().layout == "lines"
    listed = page.preview_edit.toPlainText()
    assert " ｜ " not in listed and listed.count("\n") > full.count("\n")
    page.layout_combo.setCurrentIndex(page.layout_combo.findData("flow"))
    assert page.format_options().layout == "flow" and " ｜ " in page.preview_edit.toPlainText()

    page.time_combo.setCurrentIndex(page.time_combo.findData("none"))
    assert page.format_options().time_mode == "none"
    no_time = page.preview_edit.toPlainText()
    assert "2026-" not in no_time
    assert "个文件" in no_time and "1. " in no_time

    page.index_check.setChecked(False)
    page.count_check.setChecked(False)
    compact = page.preview_edit.toPlainText()
    assert "1. " not in compact and "个文件" not in compact
    assert page.format_options().to_dict() == {
        "include_index": False, "include_count": False,
        "include_albums": True, "time_mode": "none", "layout": "flow",
    }

    saved = UiPreferences(path)
    stored_toc = saved.get_page_options("toc")
    assert {key: value for key, value in stored_toc.items() if key != "source"} == {
        "mode": "local", "grouping": "album",
        **page.format_options().to_dict(),
    }
    reopened = TocPage(preferences=saved)
    assert reopened.format_options() == page.format_options()
    assert reopened.time_combo.currentData() == "none"
    assert reopened.layout_combo.currentData() == "flow"

    page.reset_format_options()
    assert page.format_options() == toc.TocFormatOptions()
    restored = page.preview_edit.toPlainText()
    assert "1. " in restored and "个文件" in restored and "2026-" in restored
    assert " ｜ " in restored and page.layout_combo.currentData() == "flow"
    assert {key: value for key, value in UiPreferences(path).get_page_options("toc").items() if key != "source"} == {
        "mode": "local", "grouping": "album",
        **toc.TocFormatOptions().to_dict(),
    }

    # Busy disables the format controls just like the other inputs.
    page.set_busy(True, "extract")
    assert not page.time_combo.isEnabled() and not page.index_check.isEnabled()
    assert not page.layout_combo.isEnabled()
    assert not page.format_reset_button.isEnabled()
    page.set_busy(False)
    assert page.time_combo.isEnabled() and page.index_check.isEnabled()
    assert page.layout_combo.isEnabled()


def _title_extraction():
    messages = _messages()
    groups = titles.build_title_groups(messages, options=titles.TitleOptions())
    return titles.TitleExtraction(
        target=dict(CHANNEL), groups=tuple(groups), scanned=len(messages),
        options=titles.TitleOptions(),
    )


def test_title_page_prefix_start_controls_and_persist(qt_app, tmp_path):
    path = tmp_path / "ui.json"
    page = TitlePage(preferences=UiPreferences(path))
    page.resize(1100, 900)
    assert page.prefix_edit.text() == "Album" and page.start_spin.value() == 1
    assert page.title_options() == titles.TitleOptions()

    page.apply_extraction(_title_extraction())
    assert [group.caption for group in page.display_groups()] == ["Album 1\n1. 图片", "Album 2\n1. 文.pdf\n2. 图片"]
    assert page.titles_tree.topLevelItem(0).text(0) == "Album 1"

    page.prefix_edit.setText("相册")
    assert page.title_options().prefix == "相册"
    assert [group.caption for group in page.display_groups()] == [
        "相册 1\n1. 图片", "相册 2\n1. 文.pdf\n2. 图片",
    ]
    assert page.titles_tree.topLevelItem(1).text(0) == "相册 2"

    page.start_spin.setValue(5)
    assert page.title_options().start == 5
    assert [group.number for group in page.display_groups()] == [5, 6]
    assert page.display_groups()[1].caption == "相册 6\n1. 文.pdf\n2. 图片"
    assert page.titles_tree.topLevelItem(0).text(0) == "相册 5"
    assert page.titles_tree.topLevelItem(1).toolTip(0).startswith("相册 6")
    # Already-saved groups still match the current display and can be selected.
    assert [group.number for group in page.selected_groups()] == [5, 6]

    page.prefix_edit.setText("   ")
    assert page.title_options().prefix == "Album"
    assert page.display_groups()[0].caption == "Album 5\n1. 图片"
    assert page.titles_tree.topLevelItem(0).text(0) == "Album 5"

    page.prefix_edit.setText("相册")
    saved = UiPreferences(path)
    assert saved.get_page_options("title") == {
        "include_title": True, "include_filenames": True, "numbered": True,
        "numbering_enabled": True, "keep_original_caption": False,
        "prefix": "相册", "start": 5,
    }
    reopened = TitlePage(preferences=saved)
    assert reopened.prefix_edit.text() == "相册" and reopened.start_spin.value() == 5
    assert reopened.title_options() == titles.TitleOptions(prefix="相册", start=5)

    # Turning the heading off removes it but keeps the numbered display label.
    reopened.apply_extraction(_title_extraction())
    reopened.group_title_check.setChecked(False)
    assert reopened.display_groups()[0].caption == "1. 图片"
    assert reopened.titles_tree.topLevelItem(0).text(0) == "相册 5"

    reopened.reset_title_options()
    assert reopened.title_options() == titles.TitleOptions()
    assert reopened.prefix_edit.text() == "Album" and reopened.start_spin.value() == 1
    assert reopened.display_groups()[0].caption == "Album 1\n1. 图片"
    assert UiPreferences(path).get_page_options("title")["prefix"] == "Album"

    reopened.start_spin.setValue(3)
    reopened.set_busy(True, "apply")
    assert not reopened.prefix_edit.isEnabled() and not reopened.start_spin.isEnabled()
    assert not reopened.rules_reset_button.isEnabled()
    reopened.set_busy(False)
    assert reopened.prefix_edit.isEnabled() and reopened.start_spin.isEnabled()
