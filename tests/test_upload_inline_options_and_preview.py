# -*- coding: utf-8 -*-
"""Regression tests for inline upload options, preview-time caption editing and group title font."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QSizePolicy

from tdlib_media_uploader.gui.pages.upload import VideoPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel


def test_upload_parameters_open_settings_and_direct_profile(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr("tdlib_media_uploader.gui.main_window._write_config_values", lambda values: "")
    prefs = UiPreferences(tmp_path / "prefs.json")
    page = VideoPage(preferences=prefs)
    assert not hasattr(page, "options_drawer")
    assert not page.edit_params_button.isCheckable()
    assert page.options_panel.isHidden()
    assert page.profile_combo.count() == 1

    requested = []
    page.edit_parameters_requested.connect(requested.append)
    page.edit_params_button.click()
    assert requested == ["video"]

    prefs.set_upload_profile("video", "方案 A", {"video_separator": " · 方案A "})
    page._refresh_profile_combo()
    assert page.profile_combo.findText("方案 A") >= 0

    saved = []
    page.options_saved.connect(lambda kind, changes: saved.append((kind, changes)))
    page.profile_combo.setCurrentIndex(page.profile_combo.findText("方案 A"))
    assert saved and saved[0][0] == "video"
    assert saved[0][1].get(("video", "album_caption_separator")) == " · 方案A "
    page.close()


def test_saved_profile_refreshes_upload_combo_and_applies(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr("tdlib_media_uploader.gui.main_window._write_config_values", lambda values: "")
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    prefs = UiPreferences(tmp_path / "ui.json")
    window = MainWindow(queue_store=UploadQueue(tmp_path / "q.json"), preferences=prefs)
    page = window.video_page
    assert page.profile_combo.count() == 1

    changed = []
    window.settings_page.upload_panel.profiles_changed.connect(changed.append)
    window.settings_page.upload_panel.save_named_profile("video", "方案 A")
    assert changed == ["video"]
    assert page.profile_combo.findText("方案 A") >= 0

    prefs.set_upload_profile("video", "方案 A", {"video_separator": " · 方案A "})
    page.profile_combo.setCurrentIndex(0)
    applied = []
    saved = []
    page.profile_applied.connect(applied.append)
    page.options_saved.connect(lambda kind, changes: saved.append((kind, changes)))
    page.profile_combo.setCurrentIndex(page.profile_combo.findText("方案 A"))
    assert applied == ["方案 A"]
    assert saved and saved[0][1].get(("video", "album_caption_separator")) == " · 方案A "
    window.close()


def test_telegram_heading_styles_apply_to_preview(qt_app, tmp_path):
    panel = UploadPanel(preferences=UiPreferences(tmp_path / "prefs.json"))
    assert not hasattr(panel, "video_group_title_font")
    assert ("video", "group_title_font") not in panel.collect_values()
    panel.close()

    page = VideoPage(preferences=UiPreferences(tmp_path / "prefs.json"))
    monkeypatched = {"CAPTION_GROUP_TITLE_STYLES": ("bold", "italic")}
    original = page._cfg

    def cfg(name, default=None):
        return monkeypatched.get(name, original(name, default))

    page._cfg = cfg
    page._apply_group_title_font()
    font = page._preview_model.group_title_font
    assert font is not None and font.bold() and font.italic()
    page.close()


def test_upload_preview_double_click_opens_caption_dialog(qt_app, tmp_path, monkeypatch):
    import tdlib_media_uploader.gui.pages.upload as upload_module

    page = VideoPage(preferences=UiPreferences(tmp_path / "prefs.json"))
    root = tmp_path / "src"
    root.mkdir()
    media = root / "clip.mp4"
    media.write_bytes(b"dummy")
    plan = {
        "key": "album-1",
        "number": 1,
        "caption": {"text": "Album 1", "base_label": "Album 1", "custom_text": ""},
        "items": [{"path": str(media)}],
        "pending_items": [{"path": str(media)}],
    }
    page.set_result({
        "source_dir": str(root),
        "total_files": 1,
        "groups": [{"label": "2026-12", "items": plan["items"], "album_plans": [plan]}],
    })
    index = page.tree.model().index(0, 0, page.tree.model().index(0, 0))
    page.tree.setCurrentIndex(index)

    captured = {}

    class FakeDialog:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.base_text = "Album 1"
            self.custom_text = "海边日落"

        def exec(self):
            return upload_module.QDialog.DialogCode.Accepted

    monkeypatch.setattr(upload_module, "CaptionEditDialog", FakeDialog)
    page.tree.doubleClicked.emit(index)
    assert captured["base_label"] == "Album 1"
    assert plan["caption"]["custom_text"] == "海边日落"
    assert "海边日落" in plan["caption"]["text"]
    page.close()


def test_upload_page_compact_layout(qt_app, tmp_path):
    from tdlib_media_uploader.gui.pages.upload import VideoPage
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.gui.components.primitives import MetricTile

    page = VideoPage(preferences=UiPreferences(tmp_path / "prefs.json"))
    assert page.profile_combo.maximumWidth() <= 220
    assert page.profile_combo.width() <= 220
    assert not page.edit_params_button.isCheckable()
    assert all(isinstance(w.parent(), MetricTile) and w.parent().compact for w in (
        page.chip_files, page.chip_bytes, page.chip_done, page.chip_pending, page.chip_albums,
    ))
    assert page.preview_stack.widget(1) is page.tree
    assert page.preview_stack.minimumHeight() >= 150
    assert page.preview_stack.maximumHeight() >= 1000
    assert page.preview_stack.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
    assert page.tree.minimumHeight() >= 130
    assert "双击" in page.edit_caption_button.toolTip()
    page.close()
