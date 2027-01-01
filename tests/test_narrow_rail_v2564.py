# -*- coding: utf-8 -*-
"""Tests for the Telegram-style narrow sidebar rail (icon + badge + short label)."""

from PySide6.QtCore import QRectF
from PySide6.QtGui import QFontMetricsF

from tdlib_media_uploader.gui.components.sidebar import (
    COLLAPSED_WIDTH,
    EXPANDED_WIDTH,
    NavigationSidebar,
)
from tdlib_media_uploader.gui.preferences import UiPreferences


def test_narrow_rail_draws_full_labels_and_separate_badges(qt_app, tmp_path):
    sidebar = NavigationSidebar(preferences=UiPreferences(tmp_path / "prefs.json"))
    sidebar.set_collapsed(True)
    sidebar.resize(COLLAPSED_WIDTH, 720)
    sidebar.show()
    qt_app.processEvents()
    try:
        assert sidebar.width() == COLLAPSED_WIDTH
        for row in range(sidebar.list.count()):
            item = sidebar.list.item_at(row)
            assert item.shows_label()
            assert item.height() == item._compact_height
            font = item.compact_label_font()
            fm = QFontMetricsF(font)
            label_rect = item.compact_label_rect()
            advance = fm.horizontalAdvance(item.label_text)
            assert advance <= label_rect.width(), (item.label_text, advance, label_rect.width())
            # Badge sits on the icon's upper-right shoulder and never touches the label.
            pill = item._compact_badge_pill(QRectF(item.rect()), "99+", font)
            assert pill.bottom() <= label_rect.top()
            assert pill.right() <= item.rect().right()
            assert pill.left() >= item.rect().left()
            # Above the label band there is an icon (top region non-empty when rendered).
            assert label_rect.top() >= 28
        # Group headings hidden in narrow rail, shown again when expanded.
        assert all(label.isHidden() for label in sidebar.list._group_labels)
    finally:
        sidebar.close()


def test_narrow_rail_toggle_button_switches_width(qt_app, tmp_path):
    """Expanded mode retired: toggle button is hidden and rail stays 72px."""
    sidebar = NavigationSidebar(preferences=UiPreferences(tmp_path / "prefs.json"))
    sidebar.show()
    qt_app.processEvents()
    try:
        assert sidebar.width() == COLLAPSED_WIDTH and sidebar.collapse_btn.isHidden()
        assert sidebar.brand_mark.isVisibleTo(sidebar) and sidebar._brand_text.isHidden()
        assert sidebar.avatar_label.isVisibleTo(sidebar)
        assert sidebar.status_dot.isHidden()
        sidebar.collapse_btn.click()
        sidebar.set_collapsed(False)
        sidebar.resize(EXPANDED_WIDTH, 700)
        qt_app.processEvents()
        assert sidebar.width() == COLLAPSED_WIDTH and sidebar.is_collapsed()
    finally:
        sidebar.close()


def test_main_window_sidebar_density_auto_and_manual(qt_app, tmp_path, runtime_paths):
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    win = MainWindow(queue_store=store, preferences=preferences)
    try:
        for width in (1280, 1120, 880):
            win._sync_sidebar_density(width)
            assert win.nav_sidebar.is_collapsed()
            assert win.nav_sidebar.width() == COLLAPSED_WIDTH
        win._toggle_sidebar_collapsed()
        assert win.nav_sidebar.is_collapsed() and win.nav_sidebar.width() == COLLAPSED_WIDTH
        win.resize(1280, 800)
        qt_app.processEvents()
        assert win.nav_sidebar.width() == COLLAPSED_WIDTH
    finally:
        win.close()


def test_header_chip_keeps_username_visible_in_narrow_and_wide_modes(qt_app, tmp_path, runtime_paths):
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.login_status import LoginStatus
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    win = MainWindow(queue_store=store, preferences=preferences)
    status = LoginStatus(
        state="ready",
        label="已连接",
        connected=True,
        display_name="Peter",
        username="shelter150",
        user_id=123456,
    )
    try:
        win.resize(1280, 820)
        win.show()
        win._on_login_status(status)
        qt_app.processEvents()
        for collapsed in (False, True):
            win.nav_sidebar.set_collapsed(collapsed)
            qt_app.processEvents()
            assert win.header_account_chip.isVisibleTo(win)
            assert win.header_name_label.text() == "Peter"
            assert win.header_username_label.isVisibleTo(win)
            assert win.header_username_label.text() == "@shelter150"
            # Labels show the full text without eliding and fit inside the chip.
            assert win.header_name_label.width() >= win.header_name_label.fontMetrics().horizontalAdvance("Peter")
            assert win.header_username_label.width() >= win.header_username_label.fontMetrics().horizontalAdvance("@shelter150")
        win.resize(880, 580)
        win.sidebar.setCurrentRow(win.sidebar_rows["settings"])
        qt_app.processEvents()
        assert win.header_username_label.text() == "@shelter150"
        assert win.workspace_scroll.horizontalScrollBar().maximum() == 0
        view = win.workspace_scroll.viewport()
        save = win.settings_page.btn_save
        assert view.rect().contains(save.mapTo(view, save.rect().bottomRight()))
    finally:
        win.close()


def test_message_categories_live_in_sidebar_flyout_and_maximize_preview(qt_app, tmp_path, runtime_paths):
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    win = MainWindow(queue_store=store, preferences=preferences)
    try:
        win.resize(1280, 840)
        win.show()
        qt_app.processEvents()
        manager = win.message_manager
        fly = win._mm_flyout
        assert not fly.isVisible()
        for _key, _label, _icon in manager.TABS:
            assert manager.tab_buttons[_key].parent() is fly
        assert manager.seg_frame.isHidden()

        mm_row = win.sidebar_rows["messages"]
        mm_item = win.sidebar.item_at(mm_row)
        mm_item.click()
        qt_app.processEvents()
        assert fly.isVisible()
        assert win.sidebar.currentRow() == mm_row

        manager.tab_buttons["download"].click()
        qt_app.processEvents()
        assert manager.current_tab() == "download"
        assert not fly.isVisible()
        assert "媒体下载" in win.header_page_label.text()

        manager.tab_buttons["toc"].click()
        win.sidebar.setCurrentRow(mm_row)
        qt_app.processEvents()
        # Scan card stays compact (1 row wide, 2 rows narrow) and preview dominates.
        assert manager.scan_card.height() <= 105
        assert manager.content_stack.height() > manager.height() * 0.72
        assert manager.toc_page.preview_panel.width() >= manager.width() - 40
    finally:
        win.close()
