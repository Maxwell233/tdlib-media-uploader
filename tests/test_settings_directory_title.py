# -*- coding: utf-8 -*-
"""Tests for shared directory/title settings, remembered defaults and presets."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog

from tdlib_media_uploader.gui.components.preset_limit_combo import PresetLimitCombo
from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.pages.settings import SettingsPage
from tdlib_media_uploader.gui.settings import DirectoryTitlePanel
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.titles import TitleOptions
from tdlib_media_uploader.telegram.toc import TocFormatOptions


def test_preset_limit_combo_has_presets_and_clamps_custom_values(qt_app):
    combo = PresetLimitCombo(20, 2000)
    assert [combo.itemData(i) for i in range(combo.count())] == [50, 100, 200, 300, 500, 1000, 2000]
    assert combo.value() == 50
    combo.setValue(380)
    assert combo.value() == 380 and combo.count() == 7
    combo.setValue(99999)
    assert combo.value() == 2000
    combo.setValue(5)
    assert combo.value() == 20
    seen = []
    combo.valueChanged.connect(seen.append)
    combo.setValue(100)
    assert seen == [100]


def test_settings_directory_title_panel_persists_and_applies_defaults(qt_app, tmp_path):
    path = tmp_path / "ui.json"
    prefs = UiPreferences(path)
    settings = SettingsPage(preferences=prefs)
    assert settings.nav_list.count() == 10
    categories = [
        settings.nav_list.item(i).text() for i in range(settings.nav_list.count())
    ]
    assert "目录" in categories and "标题" in categories
    assert "下载" in categories and "转发" in categories
    toc_page = TocPage(preferences=prefs)
    title_page = TitlePage(preferences=prefs)
    manager = MessageManagerPage(title_page=title_page, toc_page=toc_page, preferences=prefs)
    settings.config_saved.connect(manager.apply_preferences)
    panel = settings.directory_panel
    title_panel = settings.title_panel
    assert not panel.toc_card.isHidden()
    assert not title_panel.title_card.isHidden()
    assert not hasattr(panel, "toc_limit_combo")
    assert not hasattr(title_panel, "title_limit_combo")

    panel.toc_mode_combo.setCurrentIndex(panel.toc_mode_combo.findData("history"))
    panel.toc_grouping_combo.setCurrentIndex(panel.toc_grouping_combo.findData("month"))
    panel.toc_time_combo.setCurrentIndex(panel.toc_time_combo.findData("date"))
    panel.toc_count_check.setChecked(False)
    panel.toc_layout_combo.setCurrentIndex(panel.toc_layout_combo.findData("three"))
    title_panel.title_prefix_edit.setText("相册")
    title_panel.title_start_spin.setValue(7)
    title_panel.title_keep_original_check.setChecked(True)
    title_panel.title_filenames_check.setChecked(False)
    assert settings.btn_save.isEnabled()
    settings.save_changes()

    stored = UiPreferences(path)
    assert stored.get_page_options("toc") == {
        "mode": "history", "grouping": "month",
        "include_index": True, "include_count": False, "include_albums": True,
        "time_mode": "date", "layout": "three",
    }
    assert stored.get_page_options("title") == {
        "include_title": True, "include_filenames": False, "numbered": True,
        "numbering_enabled": True, "keep_original_caption": True,
        "prefix": "相册", "start": 7,
    }
    assert not settings.btn_save.isEnabled()

    # Settings no longer touch scan scopes; pages own them exclusively.
    assert stored.get_page_scan_scope("toc") == {}
    assert stored.get_page_scan_scope("title") == {}
    assert toc_page.current_mode() == "history"
    assert toc_page.current_grouping() == "month"
    assert toc_page.history_limit() == 300
    assert toc_page.format_options() == TocFormatOptions(
        include_index=True, include_count=False, include_albums=True,
        time_mode="date", layout="three",
    )
    assert title_page.title_options() == TitleOptions(
        include_title=True, include_filenames=False, numbered=True,
        keep_original_caption=True, prefix="相册", start=7,
    )
    assert title_page.current_limit() == 300

    toc_page.limit_spin.setValue(500)
    title_page.limit_spin.setValue(200)
    settings.save_changes()
    assert TocPage(preferences=UiPreferences(path)).history_limit() == 500
    assert TitlePage(preferences=UiPreferences(path)).current_limit() == 200

    # Legacy "limit" preference migrates once when no scan scope exists yet.
    stored.save_page_options("toc", {"mode": "history", "limit": 700})
    stored.save_page_scan_scope("toc", None)
    assert TocPage(preferences=stored).history_limit() == 700

    panel.reset_toc_defaults()
    title_panel.reset_title_defaults()
    assert panel.toc_payload() == {
        "mode": "local", "grouping": "album", **TocFormatOptions().to_dict(),
    }
    assert title_panel.title_payload() == TitleOptions().to_dict()
    settings.save_changes()
    reopened = DirectoryTitlePanel(preferences=UiPreferences(path))
    assert reopened.toc_payload() == panel.toc_payload()
    assert reopened.title_payload() == title_panel.title_payload()


def test_pages_hide_step_rails_and_offer_settings_shortcut(qt_app, tmp_path, pump):
    from types import SimpleNamespace

    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    prefs = UiPreferences(tmp_path / "ui.json")
    runtime_paths = SimpleNamespace(
        IMAGE_STATE_DIR=tmp_path / "image", VIDEO_STATE_DIR=tmp_path / "video",
        MIXED_STATE_DIR=tmp_path / "mixed", UPLOAD_INFLIGHT_DIR=tmp_path / "inflight",
    )
    window = MainWindow(queue_store=UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths),
                        preferences=prefs)
    try:
        window.show()
        qt_app.processEvents()
        assert not window.toc_page.step_rail.isVisible()
        assert not window.title_page.step_rail.isVisible()
        assert not window.upload_hub.video_page.step_rail.isVisible()
        assert window.toc_page.options_box.isHidden()
        assert window.title_page.options_box.isHidden()
        assert "来源：" in window.toc_page.options_summary.text()
        assert "标题规则：" in window.title_page.options_summary.text()

        window.sidebar.setCurrentRow(window.sidebar_rows["messages"])
        qt_app.processEvents()
        window.toc_page.options_button.click()
        assert window.stack.currentWidget() is window.settings_page
        assert window.settings_page.nav_list.currentRow() == 3
        assert not window.settings_page.directory_panel.toc_card.isHidden()

        window.title_page.options_button.click()
        assert window.stack.currentWidget() is window.settings_page
        assert window.settings_page.nav_list.currentRow() == 4
        assert not window.settings_page.title_panel.title_card.isHidden()
    finally:
        window.close()


def test_title_options_grouped_into_heading_and_files_with_live_preview(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    panel = DirectoryTitlePanel(preferences=prefs)
    page = TitlePage(preferences=prefs)
    assert panel.title_group_check.text() == "显示组标题"
    assert page.group_title_check.text() == "显示组标题"

    for target, numbering, prefix, start, numbered, preview in (
        (panel, panel.title_numbering_enabled_check, panel.title_prefix_edit,
         panel.title_start_spin, panel.title_numbered_check, panel.title_preview_label),
        (page, page.numbering_enabled_check, page.prefix_edit,
         page.start_spin, page.numbered_check, page.options_preview_label),
    ):
        assert "Album 1" in preview.text() and "1. 旅行01.mp4" in preview.text()
        assert "Clipboard_Screenshot" in preview.text()
        heading_check = target.title_group_check if target is panel else target.group_title_check
        filenames_check = target.title_filenames_check if target is panel else target.filenames_check

        heading_check.setChecked(False)
        assert not numbering.isEnabled() and not prefix.isEnabled() and not start.isEnabled()
        assert "Album 1" not in preview.text() and "1. 旅行01.mp4" in preview.text()
        heading_check.setChecked(True)
        numbering.setChecked(False)
        assert prefix.isEnabled() and not start.isEnabled()
        assert "实时预览：Album ／" in preview.text()
        numbering.setChecked(True)

        filenames_check.setChecked(False)
        assert not numbered.isEnabled()
        assert "1. 旅行01.mp4" not in preview.text()
        filenames_check.setChecked(True)
        assert numbered.isEnabled()
