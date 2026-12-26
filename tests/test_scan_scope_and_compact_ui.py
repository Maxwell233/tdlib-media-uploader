# -*- coding: utf-8 -*-
"""Tests for scan scopes (time / message / group / all) and compact title/TOC layout."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDate, QLocale, Qt
from PySide6.QtWidgets import QLabel

from tdlib_media_uploader.gui import theme
from tdlib_media_uploader.gui.components.date_picker import DatePicker
from tdlib_media_uploader.gui.components.scan_scope import ScanScopeBar
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.scan_scope import (
    ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope,
)
from tdlib_media_uploader.telegram.titles import (
    TitleExtraction, TitleGroup, TitleItem, extract_title_history, fetch_media_messages,
)
from tdlib_media_uploader.telegram.toc import (
    extract_history_groups, fetch_chat_history,
)


def _media_message(message_id: int, date: int, album_id: int = 0, *, text: str = "",
                   media: bool = True) -> dict:
    content = (
        {"@type": "messageVideo", "video": {"file_name": f"{message_id}.mp4"},
         "caption": {"@type": "formattedText", "text": text, "entities": []}}
        if media else
        {"@type": "messageText", "text": {"@type": "formattedText", "text": text, "entities": []}}
    )
    return {
        "@type": "message", "id": message_id, "date": date,
        "media_album_id": album_id, "content": content,
    }


def _paged_request(messages: list[dict], batch: int = 3):
    calls: list[dict] = []

    def request(query: dict) -> dict:
        calls.append(query)
        from_id = int(query.get("from_message_id") or 0)
        size = min(batch, max(1, int(query.get("limit") or batch)))
        ordered = sorted(messages, key=lambda m: m["id"], reverse=True)
        if from_id:
            ordered = [m for m in ordered if m["id"] < from_id]
        return {"@type": "messages", "messages": ordered[:size]}

    request.calls = calls  # type: ignore[attr-defined]
    return request


def _history_messages() -> list[dict]:
    base = int(datetime(2026, 12, 20, 12, 0, 0).timestamp())
    day = 86400
    return [
        # id, date, album_id, media
        _media_message(10, base + 0 * day, 0, media=False),
        _media_message(11, base + 1 * day, 100, text="Album A"),
        _media_message(12, base + 1 * day, 100, text="Album A"),
        _media_message(13, base + 2 * day, 0, text="Album B"),
        _media_message(14, base + 3 * day, 200, text="Album C"),
        _media_message(15, base + 3 * day, 200, text="Album C"),
        _media_message(16, base + 4 * day, 0, text="Album D"),
        _media_message(17, base + 5 * day, 0, media=False),
    ]


def test_scan_scope_normalization_and_date_matching():
    scope = ScanScope.from_dict({
        "mode": "time", "start_ts": 2000, "end_ts": 1000,
        "unit": "bogus", "count": -5,
    })
    assert scope.start_ts == 1000 and scope.end_ts == 2000
    assert scope.unit == MESSAGE_UNIT and scope.count == 1
    assert scope.matches_date(1500) and not scope.matches_date(500)
    assert "按时间" in scope.describe()
    assert ScanScope(mode=ALL_MODE).describe() == "全部扫描"
    assert "组" in ScanScope(count=12, unit=GROUP_UNIT).describe()
    assert ScanScope.from_dict(scope.to_dict()) == scope


def test_fetch_media_messages_all_time_and_count_scopes():
    raw = _history_messages()
    request = _paged_request(raw, batch=3)
    chat = -1001234567890

    all_scope = ScanScope(mode=ALL_MODE)
    assert [m["id"] for m in fetch_media_messages(request, chat, scope=all_scope)] == [11, 12, 13, 14, 15, 16]

    start = raw[1]["date"]  # first media message
    end = raw[4]["date"]    # first message of album C
    time_scope = ScanScope(mode=TIME_MODE, start_ts=start, end_ts=end)
    assert [m["id"] for m in fetch_media_messages(request, chat, scope=time_scope)] == [11, 12, 13, 14, 15]

    by_msg = fetch_media_messages(
        request, chat, scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=3),
    )
    assert [m["id"] for m in by_msg] == [14, 15, 16]

    by_group = fetch_media_messages(
        request, chat, scope=ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=2),
    )
    assert [m["id"] for m in by_group] == [14, 15, 16]  # album C + single D, intact


def test_extract_title_history_respects_scope():
    raw = _history_messages()
    request = _paged_request(raw, batch=2)
    extraction = extract_title_history(
        request, -1001234567890,
        scope=ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=2),
    )
    assert extraction.scanned == 3
    assert [group.leader_id for group in extraction.groups] == [14, 16]


def test_fetch_chat_history_all_time_and_group_scopes():
    raw = _history_messages()
    request = _paged_request(raw, batch=3)
    chat = -1001234567890

    assert sorted(m.message_id for m in fetch_chat_history(
        request, chat, scope=ScanScope(mode=ALL_MODE),
    )) == [10, 11, 12, 13, 14, 15, 16, 17]

    start = raw[1]["date"]
    end = raw[3]["date"]
    assert sorted(m.message_id for m in fetch_chat_history(
        request, chat, scope=ScanScope(mode=TIME_MODE, start_ts=start, end_ts=end),
    )) == [11, 12, 13]

    assert sorted(m.message_id for m in fetch_chat_history(
        request, chat, grouping="album",
        scope=ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=3),
    )) == [14, 15, 16, 17]  # 3 newest groups: single 17, single 16, album 200

    extraction = extract_history_groups(
        _paged_request(raw, batch=100), chat, grouping="album",
        scope=ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=4),
    )
    assert extraction.scanned == 4


def test_scan_scope_bar_mode_switching_and_persistence(qt_app):
    bar = ScanScopeBar()
    bar.mode_combo.setCurrentIndex(bar.mode_combo.findData(ALL_MODE))
    assert bar.scope().mode == ALL_MODE
    assert not bar.unit_combo.isVisibleTo(bar) and not bar.count_spin.isVisibleTo(bar)
    assert not bar.start_date.isVisibleTo(bar)

    bar.mode_combo.setCurrentIndex(bar.mode_combo.findData(TIME_MODE))
    assert bar.start_date.isVisibleTo(bar) and bar.end_date.isVisibleTo(bar)
    assert not bar.count_spin.isVisibleTo(bar)
    assert bar.scope().mode == TIME_MODE and bar.scope().end_ts >= bar.scope().start_ts

    bar.mode_combo.setCurrentIndex(bar.mode_combo.findData(COUNT_MODE))
    bar.unit_combo.setCurrentIndex(bar.unit_combo.findData(GROUP_UNIT))
    bar.set_count(45)
    assert bar.count_spin.currentText().startswith("45 组")
    assert bar.scope() == ScanScope(mode=COUNT_MODE, unit=GROUP_UNIT, count=45)

    bar.apply_scope(ScanScope(mode=ALL_MODE))
    assert bar.scope().mode == ALL_MODE
    bar.apply_scope(ScanScope(mode=COUNT_MODE, unit=MESSAGE_UNIT, count=120,
                              start_ts=bar.scope().start_ts, end_ts=bar.scope().end_ts))
    assert bar.scope().count == 120 and bar.scope().unit == MESSAGE_UNIT


def test_scan_scope_controls_fit_labels_and_date_picker_uses_active_theme(qt_app):
    from PySide6.QtWidgets import QApplication

    bar = ScanScopeBar()
    bar.show()
    qt_app.processEvents()
    metrics = bar.mode_combo.fontMetrics()
    for combo, texts in (
        (bar.mode_combo, ("全部扫描", "按时间范围", "按数量")),
        (bar.unit_combo, ("按单条消息", "按组")),
    ):
        widest = max(metrics.horizontalAdvance(text) for text in texts)
        assert combo.width() >= widest + 34  # 30px drop-down padding + 4px margin

    assert isinstance(bar.start_date, DatePicker) and isinstance(bar.end_date, DatePicker)
    font_metrics = bar.start_date.edit.fontMetrics()
    assert bar.start_date.width() >= font_metrics.horizontalAdvance("2026-11-23") + 34

    bar.mode_combo.setCurrentIndex(bar.mode_combo.findData(TIME_MODE))
    bar.start_date.setDate(QDate(2026, 11, 23))
    bar.end_date.setDate(QDate(2026, 12, 23))
    start = datetime.fromtimestamp(bar.scope().start_ts)
    end = datetime.fromtimestamp(bar.scope().end_ts)
    assert (start.year, start.month, start.day, start.hour, start.minute, start.second) == (
        2026, 11, 23, 0, 0, 0
    )
    assert (end.year, end.month, end.day, end.hour, end.minute, end.second) == (
        2026, 12, 23, 23, 59, 59
    )

    for mode, color in (("light", theme.LIGHT_PALETTE.bg_raised),
                        ("dark", theme.DARK_PALETTE.bg_raised)):
        theme.set_theme_mode(mode)
        theme.apply_theme(QApplication.instance())
        bar.start_date._toggle_popup()
        popup = bar.start_date._popup
        assert popup is not None and popup.isVisible()
        assert "QCalendarWidget#datePickerCalendar" in popup.styleSheet()
        assert color in popup.styleSheet()
        assert popup.calendar.locale().language() == QLocale.Language.Chinese
        popup.calendar.setSelectedDate(QDate(2026, 12, 1))
        popup.calendar.clicked.emit(QDate(2026, 12, 1))
        assert bar.start_date.date() == QDate(2026, 12, 1)
        popup.close()
        qt_app.processEvents()
    theme.set_theme_mode("dark")
    bar.close()


def test_compact_title_and_toc_pages_have_no_step_headers_and_no_vertical_scroll(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    for page in (TitlePage(preferences=prefs), TocPage(preferences=prefs)):
        assert page.step_pill is not None and not page.step_rail.isVisible()
        assert page.scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert page.chip_groups.compact
        # Numbered step cards follow the media upload page style; the old
        # StepRail headers remain hidden.
        assert any(label.text().startswith("第 1 步 · ") for label in page.findChildren(QLabel))
        page.resize(1280, 860)
        page.show()
        qt_app.processEvents()
        assert not page.scroll.verticalScrollBar().isVisible()
        assert page.scroll.widget().height() <= page.scroll.height() + 2
        page.close()

    title = TitlePage(preferences=prefs)
    assert title.scan_scope().mode == COUNT_MODE
    title.scan_bar.mode_combo.setCurrentIndex(title.scan_bar.mode_combo.findData(ALL_MODE))
    title.step1_status.setText("已保存")
    assert title.scan_scope().mode == ALL_MODE
    assert prefs.get_page_scan_scope("title")["mode"] == ALL_MODE

    toc = TocPage(preferences=prefs)
    assert not toc.scan_bar.isVisible()
    toc.mode_combo.setCurrentIndex(toc.mode_combo.findData("history"))
    qt_app.processEvents()
    assert toc.scan_bar.isVisibleTo(toc)
    toc.scan_bar.mode_combo.setCurrentIndex(toc.scan_bar.mode_combo.findData(TIME_MODE))
    assert toc.scan_scope().mode == TIME_MODE
    assert prefs.get_page_scan_scope("toc")["mode"] == TIME_MODE


def test_compact_pages_switch_from_empty_banner_to_split_preview(qt_app):
    title = TitlePage()
    title.resize(1280, 860)
    title.show()
    qt_app.processEvents()
    assert title.entries_stack.currentWidget() is title.empty_state
    assert title.preview_splitter.count() == 2

    group = TitleGroup(
        key="album:1", number=1, album_id=1, leader_id=101, kind="video",
        items=(TitleItem(message_id=101, content_type="messageVideo", file_name="a.mp4"),),
        original_caption="", caption="Album 1\n1. a.mp4",
    )
    title.apply_extraction(TitleExtraction(groups=(group,), scanned=1))
    assert title.entries_stack.currentWidget() is title.preview_splitter
    assert title.chip_groups.value.text() == "1"
    assert not title.scroll.verticalScrollBar().isVisible()

    toc = TocPage()
    toc.resize(1280, 860)
    toc.show()
    qt_app.processEvents()
    assert toc.entries_stack.currentWidget() is toc.empty_state
    assert toc.preview_splitter.count() == 2
    from tdlib_media_uploader.telegram.toc import TocExtraction, TocGroup
    toc.apply_extract_result(TocExtraction(
        mode="history", grouping="album", groups=(TocGroup(
            key="album:1", title="Album 1", message_id=101, count=1,
            subtitle="1 条消息", date_text="2026-12-23 12:00", kind="video",
            size=0, for_album=False, source="m101", unit="条消息", albums=0,
            when_iso="", when_has_time=False, when_prefix="", meta_ready=True,
        ),), scanned=1,
    ))
    assert toc.entries_stack.currentWidget() is toc.preview_splitter
    assert not toc.scroll.verticalScrollBar().isVisible()


def test_scan_row_merges_extract_button_and_status(qt_app, tmp_path):
    from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage

    prefs = UiPreferences(tmp_path / "ui.json")
    title = TitlePage(preferences=prefs)
    toc = TocPage(preferences=prefs)
    manager = MessageManagerPage(preferences=prefs, title_page=title, toc_page=toc)
    for page in (title, toc, manager):
        page.resize(1280, 760)
        page.show()
    qt_app.processEvents()

    assert not hasattr(title, "history_button")
    for page, status, options in (
        (title, title.step1_status, title.options_button),
        (toc, toc.step1_status, toc.options_button),
    ):
        ys = [page.scan_bar.y(), page.extract_button.y(), status.y(), options.y()]
        assert max(ys) - min(ys) <= 8, f"{type(page).__name__} scan row not aligned: {ys}"
        assert page.extract_button.y() < status.y() + 40
    scan_ys = [manager.extract_button.y(), manager.options_toggle.y()]
    assert max(scan_ys) - min(scan_ys) <= 8, f"scan row not aligned: {scan_ys}"
    assert manager.options_toggle.x() > manager.extract_button.x()
    assert manager.options_toggle.text() == "参数设置"
    assert manager.options_toggle.parent() is manager.extract_button.parent()
    for page in (title, toc, manager):
        page.close()
