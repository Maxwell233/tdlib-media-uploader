# -*- coding: utf-8 -*-
"""Regression tests for the v2.5.63 four-point UI feedback fixes."""

from pathlib import Path

from PySide6.QtWidgets import QWidget

from tdlib_media_uploader.gui.components.scan_scope import ScanScopeBar
from tdlib_media_uploader.gui.components.telegram_target_editor import TelegramTargetEditor
from tdlib_media_uploader.gui.pages.history import HistoryPage
from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences


def test_target_editor_compact_widths_and_mode_switch(qt_app):
    editor = TelegramTargetEditor("video")
    editor.resize(1080, 180)
    editor.show()
    qt_app.processEvents()
    try:
        assert editor.target_mode.maximumWidth() <= 220
        assert editor.target_mode.width() <= 220 and editor.target_mode.width() >= 120
        for field in (editor.chat_id, editor.channel_chat_id, editor.topic_id):
            assert field.maximumWidth() <= 300
        forum = editor.target_mode.findData("forum_topic")
        editor.target_mode.setCurrentIndex(forum)
        qt_app.processEvents()
        assert editor.chat_id.isVisibleTo(editor) and editor.topic_id.isVisibleTo(editor)
        assert not editor.channel_chat_id.isVisibleTo(editor)
        assert editor.target_mode.y() == editor.topic_id.y()
        assert editor.chat_id.x() == editor.target_mode.x()
        assert 160 <= editor.chat_id.width() <= 300
        assert editor.chat_id.width() < editor.width() / 2

        channel = editor.target_mode.findData("channel")
        editor.target_mode.setCurrentIndex(channel)
        qt_app.processEvents()
        assert editor.channel_chat_id.isVisibleTo(editor)
        assert not editor.chat_id.isVisibleTo(editor) and not editor.topic_id.isVisibleTo(editor)
        assert editor.channel_id_label.isVisibleTo(editor)
    finally:
        editor.close()


def test_history_stat_cards_compact_height(qt_app):
    page = HistoryPage()
    page.resize(1100, 600)
    page.show()
    qt_app.processEvents()
    try:
        for card in (page.total_runs_card, page.total_files_card, page.total_bytes_card):
            assert card.compact
            assert card.height() < 100
            assert card.value_label.property("compact") == "true"
    finally:
        page.close()


def test_sidebar_keeps_text_labels_at_minimum_window_width(qt_app, tmp_path, runtime_paths):
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    win = MainWindow(queue_store=store, preferences=preferences)
    try:
        win.resize(win.minimumSize())
        win.show()
        qt_app.processEvents()
        assert not win.nav_sidebar.is_collapsed()
        assert win.nav_sidebar.width() >= 180
        assert win.nav_sidebar.app_title.isVisibleTo(win)
        assert win.nav_sidebar._brand_text.isVisibleTo(win)
        # Resizing narrower again must never switch to the icon-only rail.
        win._sync_sidebar_density(880)
        assert not win.nav_sidebar.is_collapsed()
        for row in range(win.sidebar.count()):
            win.sidebar.setCurrentRow(row)
            qt_app.processEvents()
            assert not win.nav_sidebar.is_collapsed()
            assert win.workspace_scroll.horizontalScrollBar().value() == 0
    finally:
        win.close()


def test_scan_scope_combo_fits_text_and_source_label_uses_free_space(qt_app, tmp_path):
    bar = ScanScopeBar()
    bar.show()
    qt_app.processEvents()
    try:
        for combo, labels in (
            (bar.mode_combo, ("全部扫描", "按时间范围", "按数量")),
            (bar.unit_combo, ("按单条消息", "按组")),
        ):
            combo.ensurePolished()
            widest = max(combo.fontMetrics().horizontalAdvance(text) for text in labels)
            chrome = combo.sizeHint().width() - widest
            # Full option text plus the style's padding/drop-down chrome must fit.
            assert combo.width() >= widest + chrome
    finally:
        bar.close()

    prefs = UiPreferences(tmp_path / "ui.json")
    title = TitlePage(preferences=prefs)
    toc = TocPage(preferences=prefs)
    manager = MessageManagerPage(
        title_page=title, toc_page=toc, preferences=prefs,
        resolve_names=lambda _t: {"chat_title": "库存整理", "topic_name": "窗口天使"},
    )
    manager.resize(688, 760)
    manager.show()
    qt_app.processEvents()
    try:
        title.set_source_target(
            {"target_mode": "forum_topic", "chat_id": -1003495638417,
             "channel_chat_id": 0, "forum_topic_id": 115431},
            {"chat_title": "库存整理", "topic_name": "窗口天使"},
        )
        qt_app.processEvents()
        # Full resolved name must fit without middle elision.
        assert manager.source_name_label.width() >= manager.source_name_label.fontMetrics().horizontalAdvance(
            manager.source_name_label.text()
        )
        scope_label = manager.scan_bar.scope_label
        assert scope_label.geometry().left() >= 0
        assert manager.source_name_label.geometry().left() > scope_label.geometry().right()
        assert manager.pick_source_button.geometry().right() <= manager.width()
        assert manager.options_toggle.geometry().right() <= manager.width()
        assert manager.extract_button.geometry().right() <= manager.width()
    finally:
        manager.close()
