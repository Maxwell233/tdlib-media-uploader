# -*- coding: utf-8 -*-
"""Regression tests for shared source directory, title profiles, title preview/edit, history and floating monitor."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from tdlib_media_uploader.gui.floating_monitor import FloatingMonitor, format_speed
from tdlib_media_uploader.gui.tray import TrayController
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.settings.directory_title_panel import DirectoryTitlePanel
from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel
from tdlib_media_uploader.gui.dialogs.title_apply_dialog import TitleApplyDialog
from tdlib_media_uploader.gui.dialogs.title_history_dialog import TitleHistoryDialog
from tdlib_media_uploader.telegram.title_history import (
    TitleHistoryEntry, TitleHistoryStore, revert_groups,
)
from tdlib_media_uploader.telegram.titles import (
    TitleGroup, TitleItem, TitleOptions, format_title_caption,
)


def _sample_group(number: int = 1, caption: str = "Album 1\n1. 图片") -> TitleGroup:
    return TitleGroup(
        key=f"album:{number}", number=number, album_id=number, leader_id=100 + number,
        kind="image", items=(TitleItem(message_id=100 + number, content_type="messagePhoto"),),
        original_caption="", base_title=f"Album {number}", caption=caption,
    )


def test_preferences_persist_shared_source_profiles_and_shell_options(tmp_path):
    path = tmp_path / "prefs.json"
    prefs = UiPreferences(path)
    assert prefs.save_shared_source(True, "D:/Media/Shared")
    assert prefs.set_page_profile("title", "默认相册", TitleOptions(prefix="相册").to_dict())
    assert prefs.set_page_profile("toc", "每日目录", {"mode": "history", "limit": 500})
    assert prefs.save_shell_options({"tray_enabled": True, "monitor_enabled": False})

    reloaded = UiPreferences(path)
    assert reloaded.shared_source_dir is True
    assert reloaded.shared_source_path == "D:/Media/Shared"
    assert reloaded.page_profiles["title"]["默认相册"]["prefix"] == "相册"
    assert reloaded.page_profiles["toc"]["每日目录"]["limit"] == 500
    assert reloaded.get_shell_options() == {"tray_enabled": True, "monitor_enabled": False}

    assert reloaded.set_page_profile("title", "默认相册", None)
    assert "默认相册" not in UiPreferences(path).page_profiles["title"]


def test_title_numbering_and_all_filenames_kept():
    items = (
        TitleItem(message_id=1, content_type="messagePhoto", file_name="@image#1:Clipboard_Screenshot.png"),
        TitleItem(message_id=2, content_type="messageVideo", file_name="ABP-001.mp4"),
    )
    assert format_title_caption(1, items) == (
        "Album 1\n1. @image#1:Clipboard_Screenshot.png\n2. ABP-001.mp4"
    )
    options = TitleOptions(numbering_enabled=False)
    assert options.to_dict()["numbering_enabled"] is False
    assert TitleOptions.from_dict(options.to_dict()) == options
    assert format_title_caption(3, items, numbering_enabled=False) == (
        "Album\n1. @image#1:Clipboard_Screenshot.png\n2. ABP-001.mp4"
    )
    assert TitleOptions.from_dict({"omit_noise": False}) == TitleOptions()


def test_title_page_numbering_keeps_all_filenames(qt_app, tmp_path):
    page = TitlePage(preferences=UiPreferences(tmp_path / "ui.json"))
    page.numbering_enabled_check.setChecked(False)
    assert page.title_options().numbering_enabled is False
    assert "标题编号已关闭" in page.options_summary.text()
    assert "省略无意义文件名" not in page.options_summary.text()

    group = TitleGroup(
        key="album:1", number=1, album_id=1, leader_id=11, kind="mixed",
        items=(
            TitleItem(message_id=11, content_type="messagePhoto", file_name="@image#1:Clipboard_Screenshot.png"),
            TitleItem(message_id=12, content_type="messageVideo", file_name="clip.mp4"),
        ),
        original_caption="旧标题", caption="旧标题",
    )
    from tdlib_media_uploader.telegram.titles import TitleExtraction
    page.apply_extraction(TitleExtraction(groups=(group,), scanned=2))
    assert "Album\n" in page.display_groups()[0].caption
    assert "Clipboard_Screenshot" in page.display_groups()[0].caption
    assert page.titles_tree.topLevelItem(0).text(0) == "Album"
    assert page.preview_splitter.count() == 2
    page.reset_title_options()
    assert page.title_options().numbering_enabled is True


def test_apply_preview_dialog_allows_editing_and_ticking(qt_app):
    groups = [_sample_group(1, "Album 1\n1. a.mp4"), _sample_group(2, "Album 2\n1. b.mp4")]
    dialog = TitleApplyDialog(None, groups=groups, caption_limit=1024)
    assert len(dialog.checked_groups()) == 2
    dialog.new_edit.setPlainText("自定义标题")
    assert dialog.checked_groups()[0].caption == "自定义标题"
    dialog.select_none.click()
    assert dialog.checked_groups() == []
    dialog.select_all.click()
    assert len(dialog.checked_groups()) == 2
    dialog.new_edit.setPlainText("超" * 1025)
    assert not dialog.ok_button.isEnabled()
    assert dialog.checked_groups()[0].caption == "自定义标题"
    dialog.accept()
    assert dialog.result() != TitleApplyDialog.DialogCode.Accepted


def test_title_history_store_and_rollback(qt_app, tmp_path):
    store = TitleHistoryStore(tmp_path / "title_history.json")
    result = {
        "chat_id": -1001234567890,
        "edited": [{
            "key": "album:1", "number": 1, "message_id": 4242,
            "old_caption": "旧标题", "caption": "新标题",
        }],
        "skipped": [], "failed": [],
    }
    entries = store.record_result(result, target={"chat_id": -1001234567890})
    assert len(entries) == 1
    loaded = store.load()
    assert len(loaded) == 1 and loaded[0].new_caption == "新标题"
    groups = revert_groups(loaded)
    assert len(groups) == 1 and groups[0].caption == "旧标题"
    assert groups[0].original_caption == "新标题"
    assert store.mark_reverted([entries[0].id])
    assert store.load()[0].reverted is True
    assert revert_groups(store.load()) == []

    dialog = TitleHistoryDialog(None, entries=loaded)
    assert dialog.table.rowCount() == 1


def test_floating_monitor_reports_progress_and_speed(qt_app):
    assert format_speed(0) == "0 KB/s"
    assert format_speed(1536) == "1.5 KB/s"
    assert format_speed(2 * 1024 ** 2) == "2.0 MB/s"
    monitor = FloatingMonitor()
    monitor.update_progress({
        "ratio": 0.42, "speed": 1_572_864, "done_files": 3, "total_files": 10,
        "files": [{"name": "a.mp4", "state": "uploading"}],
    })
    assert monitor.percent_label.text() == "42%"
    assert monitor.progress.value() == 42
    assert monitor.speed_label.text() == "1.5 MB/s"
    assert monitor.file_label.text() == "a.mp4"
    monitor.reset()
    assert monitor.percent_label.text() == "0%"


def test_settings_panels_expose_new_options(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    upload = UploadPanel(None, preferences=prefs)
    assert not upload.shared_dir_check.isChecked()
    upload.shared_dir_check.setChecked(True)
    upload.shared_dir_edit.setText("D:/Media/Shared")
    assert prefs.shared_source_dir is True
    assert prefs.shared_source_path == "D:/Media/Shared"

    panel = DirectoryTitlePanel(None, preferences=prefs)
    assert panel.title_numbering_enabled_check.isChecked()
    assert prefs.set_page_profile("title", "相册方案", panel.title_payload())
    panel._refresh_profiles("title", "相册方案")
    panel.title_prefix_edit.setText("其他")
    panel._apply_profile("title", panel.title_profile_combo.findText("相册方案"))
    assert panel.title_prefix_edit.text() == "Album"
    assert panel.title_numbering_enabled_check.isChecked()
    panel.title_numbering_enabled_check.setChecked(False)
    assert panel.title_payload()["numbering_enabled"] is False


def test_tray_quit_bypasses_minimize_to_tray_and_pause_reuses_window(qt_app):
    class FakeWindow:
        def __init__(self):
            self._tray_quit = False
            self.closed = False
            self.toggles = 0

        def windowIcon(self):
            return QIcon()

        def _toggle_queue_pause(self):
            self.toggles += 1

        def close(self):
            self.closed = True

    window = FakeWindow()
    tray = TrayController(window)
    tray.pause_action.trigger()
    assert window.toggles == 1
    tray.quit_action.trigger()
    assert window._tray_quit is True
    qt_app.processEvents()
    assert window.closed is True


def test_floating_monitor_survives_main_window_hide(qt_app):
    from tdlib_media_uploader.gui.floating_monitor import FloatingMonitor

    host = QWidget()
    monitor = FloatingMonitor(None)
    host.show()
    monitor.show()
    qt_app.processEvents()
    host.hide()
    qt_app.processEvents()
    assert monitor.isVisible() is True
    monitor.hide()
    monitor.close()


def test_upload_panel_uses_compact_tabs_without_nested_scroll(qt_app, tmp_path):
    from PySide6.QtWidgets import QScrollArea
    from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel

    panel = UploadPanel(None, preferences=UiPreferences(tmp_path / "ui.json"))
    panel.show()
    qt_app.processEvents()
    assert panel.btn_video.objectName() == "segmentedButton"
    assert 80 <= panel.btn_video.width() <= 160
    assert abs(panel.btn_video.width() - panel.btn_image.width()) <= 2
    assert abs(panel.btn_video.width() - panel.btn_mixed.width()) <= 2
    assert panel.segment_card.width() <= 420
    assert panel.profiles_row.width() <= 650
    assert len(panel.findChildren(QScrollArea)) == 1  # only the outer scroll area
    assert abs(panel.prefetch_slots.y() - panel.prefetch_budget.y()) <= 8
    panel.btn_mixed.click()
    assert panel.stack.currentIndex() == 2
    panel.close()


def test_floating_monitor_context_menu_holds_all_actions(qt_app):
    monitor = FloatingMonitor()
    assert not hasattr(monitor, "pause_button")
    assert not hasattr(monitor, "close_button")
    assert not hasattr(monitor, "pause_toggle_requested")
    shows, quits = [], []
    monitor.show_main_requested.connect(lambda: shows.append(1))
    monitor.quit_requested.connect(lambda: quits.append(1))

    monitor.show()
    actions = {action.text(): action for action in monitor._build_context_menu().actions()}
    assert set(actions) == {"显示主窗口", "隐藏悬浮窗", "退出程序"}
    assert "暂停上传" not in actions and "继续上传" not in actions
    actions["显示主窗口"].trigger()
    actions["退出程序"].trigger()
    assert shows == [1] and quits == [1]
    actions["隐藏悬浮窗"].trigger()
    assert not monitor.isVisible()
    monitor.close()


def test_floating_monitor_positions_near_bottom_right_once(qt_app):
    monitor = FloatingMonitor()
    monitor.show()
    qt_app.processEvents()
    assert monitor._positioned is True
    area = qt_app.primaryScreen().availableGeometry()
    if area.width() > 0 and area.height() > 0:
        assert monitor.x() >= area.right() - monitor.width() - 40
        assert monitor.y() >= area.bottom() - monitor.height() - 40
    monitor.move(77, 99)
    monitor.hide()
    monitor.show()
    qt_app.processEvents()
    assert monitor.pos().x() == 77
    monitor.close()
