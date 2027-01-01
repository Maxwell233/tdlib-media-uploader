import os
import tomllib
from datetime import datetime
from itertools import product
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

import pytest
from PySide6.QtCore import QDir, QEvent, QObject, QRect, Qt
from PySide6.QtGui import QAccessible, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QInputDialog, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QStyle, QStyleOptionSpinBox, QWidget,
)

from conftest import TARGET, task_for
from tdlib_media_uploader.config import loader
from tdlib_media_uploader.config.snapshot import snapshot_config
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.models import UploadRunResult
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.gui import assets, history_service, icons, scanner, theme
from tdlib_media_uploader.gui import config_service
from tdlib_media_uploader.gui.components.sidebar import NavigationSidebar
from tdlib_media_uploader.gui.main_window import MainWindow
from tdlib_media_uploader.gui.models import plan_dict
from tdlib_media_uploader.gui.pages.home import HomePage
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.pages import settings
from tdlib_media_uploader.gui.pages.task import TaskPage
from tdlib_media_uploader.gui.pages.upload import ImagePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.upload.queue import UploadTask
from tdlib_media_uploader.upload.queue_store import UploadQueue


@pytest.fixture
def window(qt_app, tmp_path, runtime_paths):
    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    win = MainWindow(queue_store=store, preferences=preferences)
    win.resize(win.minimumSize())
    win.show()
    qt_app.processEvents()
    return win


def test_startup_shows_only_the_main_window(qt_app, tmp_path, runtime_paths):
    class WindowShows(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                text = watched.text() if hasattr(watched, "text") else watched.windowTitle()
                shown.append((type(watched).__name__, text))
            return False

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    shown = []
    monitor = WindowShows()
    qt_app.installEventFilter(monitor)
    try:
        win = MainWindow(queue_store=store, preferences=preferences)
        qt_app.processEvents()
        assert shown == []
        win.show()
        qt_app.processEvents()
        assert shown == [("MainWindow", win.windowTitle())]
    finally:
        qt_app.removeEventFilter(monitor)


def test_album_sizes_can_be_typed_adjusted_and_saved(qt_app, tmp_path, monkeypatch):
    sizes = {"video": 1, "image": 3, "mixed": 10}
    config = snapshot_config(loader)
    config.API_HASH = "YOUR_API_HASH"
    config.target_for = lambda _kind: {"target_mode": "forum_topic"}
    config_path = tmp_path / "config.toml"
    config_path.write_text("".join(f"[{kind}]\nalbum_size = 2\n" for kind in sizes), encoding="utf-8")
    for kind in sizes:
        setattr(config, f"{kind.upper()}_ALBUM_SIZE", 2)
    monkeypatch.setattr(config_service, "cfg", config)
    theme.initialize_theme(qt_app, UiPreferences(tmp_path / "theme.json"))

    def reload_config():
        saved = tomllib.loads(config_path.read_text(encoding="utf-8"))
        for kind in sizes:
            setattr(config, f"{kind.upper()}_ALBUM_SIZE", saved[kind]["album_size"])
        return ""

    monkeypatch.setattr(settings, "_write_config_values", lambda values: config_service.write_config_values(
        values, config_path=config_path, reloader=reload_config,
    ))
    page = settings.SettingsPage()
    page.resize(1100, 850)
    page.show()
    for kind, size in sizes.items():
        page.open_upload_parameters(kind)
        spin = getattr(page.upload_panel, f"{kind}_album")
        scroll = page.upload_panel.findChild(QScrollArea)
        if scroll is not None:
            scroll.ensureWidgetVisible(spin)
        qt_app.processEvents()
        assert (spin.minimum(), spin.maximum()) == (1, 10)
        edit = spin.lineEdit()
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
        QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(edit, str(size))
        assert spin.value() == size

        option = QStyleOptionSpinBox()
        spin.initStyleOption(option)
        up = QStyle.SubControl.SC_SpinBoxUp
        down = QStyle.SubControl.SC_SpinBoxDown
        steps = ((down, size - 1), (up, size)) if size == spin.maximum() else ((up, size + 1), (down, size))
        for button, expected in steps:
            rect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, button, spin)
            assert rect.isValid()
            QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=rect.center())
            assert spin.value() == expected

    assert page.btn_save.isEnabled()
    QTest.mouseClick(page.btn_save, Qt.MouseButton.LeftButton)
    saved = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert {kind: saved[kind]["album_size"] for kind in sizes} == sizes, page.save_status_label.text()
    reopened = settings.SettingsPage()
    assert {kind: getattr(reopened.upload_panel, f"{kind}_album").value() for kind in sizes} == sizes


@pytest.mark.parametrize("kind", ["image", "video", "mixed"])
def test_upload_profiles_round_trip_without_retargeting(qt_app, tmp_path, monkeypatch, kind):
    path = tmp_path / "profiles.json"
    page = settings.SettingsPage(preferences=UiPreferences(path))
    page.open_upload_parameters(kind)
    panel = page.upload_panel
    names = iter(["小组", "大组"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: (next(names), True))
    for size in (2, 8):
        getattr(panel, f"{kind}_album").setValue(size)
        getattr(panel, f"{kind}_filenames").setChecked(size == 8)
        panel.save_profile.click()
    prefs = UiPreferences(path)
    assert set(prefs.upload_profiles[kind]) == {"小组", "大组"}
    assert "chat_id" not in path.read_text(encoding="utf-8")
    reopened = settings.SettingsPage(preferences=prefs)
    reopened.open_upload_parameters(kind)
    panel = reopened.upload_panel
    target = getattr(panel, f"{kind}_target_editor")
    target.chat_id.setText("-1009876543210")
    for name, size in (("大组", 8), ("小组", 2)):
        panel.profile.activated.emit(panel.profile.findText(name))
        assert panel.collect_values()[kind, "album_size"] == size
        assert getattr(panel, f"{kind}_filenames").isChecked() == (size == 8)
        assert target.chat_id.text() == "-1009876543210"
        assert reopened.btn_save.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    panel.delete_profile.click()
    assert set(UiPreferences(path).upload_profiles[kind]) == {"大组"}
    panel.set_current_kind("mixed" if kind != "mixed" else "image")
    assert panel.profile.count() == 0


def test_photo_dates_sort_group_and_survive_queue_round_trip(qt_app, tmp_path):
    root = tmp_path / "photos"
    root.mkdir()
    for name, taken, modified in (
        ("a.jpg", "2024:02:01 11:00:00", "2025-03-02"),
        ("b.jpg", "2024:01:31 14:30:00", "2025-03-03"),
        ("c.jpg", None, "2024-02-02"),
        ("d.jpg", "invalid", "2024-02-02"),
    ):
        exif = Image.Exif()
        if taken:
            exif[0x8769] = {0x9003: taken}
        path = root / name
        Image.new("RGB", (20, 20)).save(path, exif=exif)
        stamp = datetime.fromisoformat(modified).timestamp()
        os.utime(path, (stamp, stamp))
    config = snapshot_config(loader)
    config.IMAGE_GROUP_MODE = "month"
    config.IMAGE_SORT_MODE = "taken"
    config.IMAGE_ALBUM_SIZE = 2
    config.IMAGE_ALBUM_NUMBERING = True

    def scan():
        return scanner.scan_result("image", config=config, source_root=root, target=TARGET)

    result = scan()
    assert [group["label"] for group in result["groups"]] == ["2024-01", "2024-02"]
    assert [len(group["album_plans"]) for group in result["groups"]] == [1, 2]
    assert [[item.path.name for item in plan.items] for plan in result["plans"]] == [
        ["b.jpg"], ["a.jpg", "c.jpg"], ["d.jpg"],
    ]
    assert result["plans"][1].caption == "2024-02"
    assert result["plans"][1].items[0].date_tag == "EXIF 拍摄时间"
    assert result["plans"][1].items[1].fallback
    assert result["plans"][2].items[0].date_tag == "文件修改时间"
    page = ImagePage()
    page.set_result(result)
    assert page.tree.model().rowCount() == 2
    task = UploadTask.from_preview("image", result, config)
    assert UploadTask.from_record(task.to_record()).plans == task.plans
    config.IMAGE_GROUP_MODE = "day"
    config.IMAGE_SORT_MODE = "taken_desc"
    daily = scan()
    assert [group["label"] for group in daily["groups"]] == ["2024-02-02", "2024-02-01", "2024-01-31"]
    config.IMAGE_GROUP_MODE = "fixed"
    config.IMAGE_SORT_MODE = "mtime_desc"
    fixed = scan()
    assert [plan.items[0].path.name for plan in fixed["plans"]] == ["b.jpg", "c.jpg"]
    assert [plan.caption for plan in fixed["plans"]] == ["1", "2"]


def test_album_back_reaches_list_after_live_refresh(qt_app, tmp_path):
    page = TaskPage()
    page.show()
    task = task_for(tmp_path / "source")
    page._render_albums(task)
    album = page.albums.topLevelItem(0)
    page.albums.setCurrentItem(album)
    page.albums.itemActivated.emit(album, 0)
    assert page.album_views.currentWidget() is page.album_details
    page._render_albums(task)
    assert page.album_views.currentWidget() is page.album_details

    back = next(button for button in page.album_details.findChildren(QPushButton)
                if button.text() == "返回列表")
    QTest.mouseClick(back, Qt.MouseButton.LeftButton)
    assert page.album_views.currentWidget() is page.albums
    assert page.albums.currentItem() is album
    assert page.focusWidget() is page.albums
    page.albums.itemActivated.emit(album, 0)
    page._render_albums(None)
    assert page.album_views.currentWidget() is page.album_empty


def test_inflight_unknown_failure_and_verified_empty(qt_app, monkeypatch):
    read = Mock(side_effect=[
        [{"kind": "image", "status": "UNKNOWN", "album_key": "test"}],
        OSError("无法读取 SQLite"),
        [],
    ])
    monkeypatch.setattr(InflightJournal, "list_unresolved", read)
    page = InflightPage(load_on_init=False)
    page.show()
    counts = []
    page.records_changed.connect(counts.append)
    assert page.table_stack.currentWidget() is page.pending_read
    assert page.record_count is None
    assert not page.sent_button.isEnabled()

    page.refresh_button.click()
    assert page.table_stack.currentWidget() is page.table
    assert page.hint.isVisible() and "1 条" in page.hint.text()
    page.table.selectRow(0)
    page.refresh_theme()
    assert page.table.currentRow() == 0
    assert read.call_count == 1

    page.refresh_button.click()
    assert page.table_stack.currentWidget() is page.read_error
    assert page.hint.isVisible() and "无法确认" in page.hint.text()
    assert "SQLite" in page.read_error.hint_label.text()
    assert not page.sent_button.isEnabled() and not page.not_sent_button.isEnabled()

    page.read_error.action_button.click()
    assert page.table_stack.currentWidget() is page.empty_state
    assert page.hint.isVisible() and "没有未确认上传" in page.hint.text()
    assert counts == [1, None, 0]


def test_history_refresh_filter_and_clear_update_overview(window, monkeypatch):
    history_service.save_history([{"kind": "image", "total_files": 2, "message": "done"}])
    window.history_page.refresh_btn.click()
    assert window.history_page.table.rowCount() == 1
    assert window.home._recent_layout.count() == 1

    window.history_page.search_edit.setText("missing")
    assert "筛选条件" in window.history_page.empty_state.title_label.text()
    assert window.home._recent_layout.count() == 1

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.history_page.clear_btn.click()
    assert history_service.load_history() == []
    assert window.history_page.table.rowCount() == window.home._recent_layout.count() == 0
    assert window.history_page.empty_state.title_label.text() == window.home.recent_empty.title_label.text()

    history_service.HISTORY_PATH.write_text("{", encoding="utf-8")
    window.history_page.refresh_btn.click()
    assert "读取历史记录失败" in window.history_page.empty_state.title_label.text()
    assert "不可用" in window.home.recent_empty.title_label.text()
    assert window.history_page.total_runs_card.value_label.text() == "—"


@pytest.mark.parametrize("invalid", [
    b"{", b"\xff", b'{"records":[]}', b"[null]", b'[{"total_files":"invalid"}]',
])
def test_unreadable_history_is_never_replaced_on_append(window, tmp_path, invalid):
    path = history_service.HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(invalid)

    error = window._record_task_history(task_for(tmp_path / "source"), "上传任务完成")
    assert "读取失败" in error
    assert path.read_bytes() == invalid
    assert window.history_page.write_notice.text() == error
    assert "不可用" in window.home.recent_empty.title_label.text()


def test_history_write_failure_retains_snapshot_and_discards_temporary_file(window, tmp_path, monkeypatch):
    legacy = {"kind": "image", "total_files": "2", "source_dir": "legacy", "unknown_field": True}
    history_service.save_history([legacy])
    window.history_page.reload_records()
    before = history_service.HISTORY_PATH.read_bytes()
    task = task_for(tmp_path / "source")
    with monkeypatch.context() as scoped:
        scoped.setattr(history_service.os, "replace", Mock(side_effect=PermissionError("read only")))
        assert "写入失败" in window._record_task_history(task, "上传任务完成")
        scoped.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
        window.history_page.clear_btn.click()
        assert "无法清空历史" in window.history_page.write_notice.text()
        assert history_service.HISTORY_PATH.read_bytes() == before
        assert window.history_page.table.rowCount() == window.home._recent_layout.count() == 1
        assert not list(history_service.HISTORY_PATH.parent.glob(".history.json.*.tmp"))

    assert window._record_task_history(task, "上传任务完成") == ""
    assert history_service.load_history()[0] == legacy
    assert window.history_page.table.rowCount() == window.home._recent_layout.count() == 2


def test_history_clear_revalidates_file_after_confirmation(window, monkeypatch):
    history_service.save_history([{"kind": "image", "total_files": 2}])
    window.history_page.reload_records()

    def corrupt_during_confirmation(*_args):
        history_service.HISTORY_PATH.write_bytes(b"{")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", corrupt_during_confirmation)
    window.history_page.clear_btn.click()
    assert history_service.HISTORY_PATH.read_bytes() == b"{"
    assert "读取失败" in window.history_page.write_notice.text()
    assert not window.history_page.clear_btn.isEnabled()


def test_overview_cards_keyboard_focus_and_accessible_button_role(qt_app, tmp_path):
    theme.initialize_theme(qt_app, UiPreferences(tmp_path / "theme.json"))
    page = HomePage()
    page.resize(900, 620)
    page.show()
    page.activateWindow()
    if not QTest.qWaitForWindowActive(page, 500):
        QApplication.setActiveWindow(page)
    app_actions = []
    page.start_upload.connect(app_actions.append)
    page.open_settings.connect(lambda: app_actions.append("settings"))
    launch, settings = page.video_card.focusProxy(), page.connection_card.focusProxy()
    assert page.today_card.focusProxy() is None

    page.task_open_button.setFocus()
    qt_app.processEvents()
    unfocused = page.video_card.grab().toImage()
    QTest.keyClick(page.task_open_button, Qt.Key.Key_Tab)
    assert page.focusWidget() is launch and launch.hasFocus()
    assert page.video_card.grab().toImage() != unfocused
    QTest.keyClick(launch, Qt.Key.Key_Return)
    QTest.keyClick(launch, Qt.Key.Key_Space)
    for card in (page.image_card, page.mixed_card, page.connection_card):
        QTest.keyClick(page.focusWidget(), Qt.Key.Key_Tab)
        assert page.focusWidget() is card.focusProxy()
    QTest.keyClick(settings, Qt.Key.Key_Enter)
    QTest.mouseClick(launch, Qt.MouseButton.LeftButton)
    assert app_actions == ["video", "video", "settings", "video"]

    page.set_connection("等待网络恢复")
    interface = QAccessible.queryAccessibleInterface(settings)
    assert interface.role() == QAccessible.Role.Button
    assert interface.text(QAccessible.Text.Name) == "Telegram 连接状态"
    assert "等待网络恢复" in interface.text(QAccessible.Text.Description)


def test_preview_empty_copy_tracks_scan_and_filter_state(qt_app, tmp_path):
    page = ImagePage()
    title = page.preview_empty.title_label.text
    assert "尚未扫描" in title()
    page.set_scanning(True)
    assert "正在扫描" in title()
    page.set_scanning(False)
    page.set_cancelled({"cancelled": True})
    assert "扫描已取消" in title()
    page.set_scan_failed("读取来源失败")
    assert "读取目录失败" in title()
    assert page.preview_empty.hint_label.text() == "读取来源失败"
    page.set_result({"groups": [], "scan_errors": ["EACCES"], "warning": "无法读取文件"})
    assert "读取失败" in title()
    page.set_result({"groups": []})
    assert "扫描完成" in title() and "未找到" in title()

    task = task_for(tmp_path / "source")
    plan = plan_dict(task.plans[0], "image")
    page.set_result({
        "source_dir": str(task.source_root), "total_files": 1,
        "groups": [{"label": "sample", "items": plan["items"], "album_plans": [plan]}],
    })
    assert page.preview_stack.currentWidget() is page.tree
    page.search_edit.setText("absent")
    page._filter_preview()
    assert page.preview_stack.currentWidget() is page.preview_empty and "筛选条件" in title()
    page.search_edit.clear()
    page._filter_preview()
    assert page.preview_stack.currentWidget() is page.tree


def test_collapsed_sidebar_count_tooltip_and_keyboard(qt_app, tmp_path):
    sidebar = NavigationSidebar(preferences=UiPreferences(tmp_path / "theme.json"))
    sidebar.set_collapsed(True)
    sidebar.show()
    sidebar.setCurrentRow(0)
    nav = sidebar.list
    first = nav.item_at(0)
    item = nav.item_at(nav.row_for("inflight"))
    sidebar.set_badge("inflight", 123, "danger")
    assert "123 条" in item.toolTip() and "123 条" in item.accessibleDescription()
    assert item.accessibleName() == "未确认上传"
    sidebar.set_badge("inflight", 0)
    without_badge = item.grab().toImage()
    sidebar.set_badge("inflight", None)
    assert "数量未知" in item.accessibleDescription()
    assert item.grab().toImage() != without_badge

    first.setFocus()
    QTest.keyClick(first, Qt.Key.Key_Down)
    assert nav.currentRow() == 1 and sidebar.focusWidget() is nav.item_at(1)
    QTest.keyClick(nav.item_at(1), Qt.Key.Key_End)
    assert nav.currentRow() == nav.count() - 1
    QTest.keyClick(item, Qt.Key.Key_Return)
    assert nav.currentRow() == nav.row_for("inflight")
    QTest.keyClick(item, Qt.Key.Key_Space)
    assert item.isChecked()
    assert sidebar.theme_btn.accessibleName()


def test_long_status_details_include_entire_message_and_copy(window, qt_app, monkeypatch):
    message = "锚点\n" + "/超长路径/<token>/" * 400 + "\n结尾"
    bar = window.statusBar()
    bar.showMessage(message)
    assert bar.currentMessage() == message
    assert bar.width() == window.width()

    def check_dialog(dialog):
        assert dialog.findChild(QPlainTextEdit).toPlainText() == message
        next(button for button in dialog.findChildren(QPushButton)
             if button.text() == "复制全文").click()
        return 0

    monkeypatch.setattr(QDialog, "exec", check_dialog)
    QTest.mouseClick(bar._detail, Qt.MouseButton.LeftButton)
    assert QApplication.clipboard().text() == message
    bar.clearMessage()
    assert not bar._detail.isEnabled()


def _contrast(foreground, background):
    def luminance(color):
        channels = (channel / 255 for channel in theme.hex_to_rgb(color))
        linear = (channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
                  for channel in channels)
        return sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear))

    dark, light = sorted((luminance(foreground), luminance(background)))
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("palette", [theme.DARK_PALETTE, theme.LIGHT_PALETTE], ids=["dark", "light"])
def test_text_and_status_contrast_on_rendered_surfaces(palette):
    text = ("text_muted", "text_secondary", "text_primary", "success_text", "warning_text",
            "danger_text", "info_text", "accent_on_surface")
    surfaces = ("bg_base", "bg_sidebar", "bg_surface", "bg_card", "bg_card_hover", "bg_input",
                "bg_raised", "bg_inset", "bg_alt_row", "bg_selection")
    pairings = list(product(text, surfaces)) + [
        ("text_selection", "bg_selection"),
        ("accent_text", "accent_fill"), ("accent_text", "accent_active"),
        ("accent_text", "success_fill"), ("accent_text", "success_hover"),
        ("accent_text", "danger_fill"), ("accent_text", "danger_hover"),
        ("warning_on_fill", "warning_fill"), ("warning_on_fill", "warning_hover"),
        ("accent_on_surface", "accent_soft"), ("success_text", "success_bg"),
        ("danger_text", "danger_bg"), ("warning_text", "warning_bg"), ("info_text", "info_bg"),
        ("text_primary", "warning_bg"), ("text_primary", "danger_bg"),
        ("text_primary", "info_bg"), ("text_primary", "success_bg"),
    ]
    for fg, bg in pairings:
        contrast = _contrast(getattr(palette, fg), getattr(palette, bg))
        assert contrast >= 4.5, (fg, bg, contrast)
    assert _contrast(palette.border_focus, palette.accent_soft) >= 3


def test_stylesheet_svg_paths_content_and_recovery(qt_app, tmp_path, monkeypatch):
    with monkeypatch.context() as scoped:
        scoped.setattr(assets, "_asset_directory", None)
        special = tmp_path / "Qt 样式 (测试) #assets"
        special.mkdir()
        scoped.setattr(assets.tempfile, "tempdir", str(special))
        dark = assets.stylesheet_assets(theme.DARK_PALETTE)
        light = assets.stylesheet_assets(theme.LIGHT_PALETTE)
        assert dark["branch-closed"] != light["branch-closed"]
        for url in (*dark.values(), *light.values()):
            assert not QPixmap(url).isNull()
        root = Path(QDir.searchPaths("tdlibuistyle")[0])
        removed = root / light["branch-open"].split(":")[-1]
        removed.unlink()
        assert assets.stylesheet_assets(theme.LIGHT_PALETTE) == light
        assert removed.is_file()

        scoped.setattr(assets, "_asset_directory", None)
        scoped.setattr(assets.tempfile, "TemporaryDirectory", Mock(side_effect=PermissionError("read only")))
        fallback = theme.build_stylesheet(theme.DARK_PALETTE)
        assert "QCheckBox::indicator" not in fallback
        assert "QComboBox::down-arrow" not in fallback
        assert "QTreeView::branch" not in fallback


def test_svg_cache_reuses_parser_at_fractional_and_retina_scales(qt_app, monkeypatch):
    icons._svg_renderer.cache_clear()
    icons._glyph_pixmap.cache_clear()
    parse = Mock(wraps=icons.QSvgRenderer)
    monkeypatch.setattr(icons, "QSvgRenderer", parse)
    for dpr in (1, 1.25, 1.5, 2, 3):
        first = icons.get_svg_pixmap("video", color="#aabbcc", size=16, dpr=dpr)
        second = icons.get_svg_pixmap("video", color="#aabbcc", size=16, dpr=dpr)
        assert first.cacheKey() == second.cacheKey()
        assert first.width() == 16 * dpr
        assert first.devicePixelRatio() == dpr
    assert parse.call_count == 1
    assert icons._glyph_pixmap.cache_info().hits == 5


def test_window_fits_smaller_screen_and_recovers_normal_minimum(window, qt_app):
    window.resize(1100, 700)
    window._fit_available_geometry(QRect(-850, 0, 850, 575))
    qt_app.processEvents()
    assert window.frameGeometry().width() <= 850 and window.frameGeometry().height() <= 575
    assert window.minimumWidth() < 880
    window._fit_available_geometry(QRect(0, 0, 1536, 864))
    assert window.minimumSize().toTuple() == (880, 580)


@pytest.mark.parametrize("desktop", [QRect(-850, 10, 560, 360), QRect(10, -300, 320, 240)])
def test_extreme_desktop_bounds_and_workspace_scroll(window, qt_app, desktop):
    window.resize(1150, 800)
    window.move(780, 600)
    window._fit_available_geometry(desktop)
    window.sidebar.setCurrentRow(window.sidebar_rows["video"])
    qt_app.processEvents()
    assert desktop.contains(window.frameGeometry())
    # Workspace never scrolls horizontally (keeps text sidebar and left labels in place).
    assert window.workspace_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert window.workspace_scroll.horizontalScrollBar().maximum() == 0
    assert window.workspace_scroll.verticalScrollBar().maximum() > 0
    button = window.video_page.start_button
    window.workspace_scroll.ensureWidgetVisible(button, 0, 0)
    viewport = window.workspace_scroll.viewport()
    assert viewport.rect().contains(button.mapTo(viewport, button.rect().center()))


def test_rendered_theme_at_minimum_size(window, qt_app, tmp_path, runtime_paths, monkeypatch):
    capture = os.environ.get("TDLIB_UI_CAPTURE_DIR")
    if capture:
        capture_dir = Path(capture)
        capture_dir.mkdir(parents=True, exist_ok=True)
        assert qt_app.platformName() in {"windows", "cocoa", "xcb"}
        actual = window.devicePixelRatioF()
        expected = float(os.environ["TDLIB_UI_EXPECTED_DPR"])
        assert actual == pytest.approx(expected, abs=0.01)
        print(f"Native Qt {qt_app.platformName()}, window DPR {actual:g}")

    def verify_render(widget, name):
        qt_app.processEvents()
        rendered = widget.grab()
        assert not rendered.isNull()
        logical = rendered.deviceIndependentSize()
        assert logical.width() == pytest.approx(widget.width(), abs=1)
        assert logical.height() == pytest.approx(widget.height(), abs=1)
        if capture:
            assert rendered.save(str(capture_dir / f"{name}.png"))

    media_dir = tmp_path / "media" / ("source-with-long-path-" * 3)
    media_dir.mkdir(parents=True)
    files = [media_dir / f"{index:02d}-{'asset-name-' * 4}.jpg" for index in range(3)]
    for index, file in enumerate(files):
        Image.new("RGB", (36, 24), color=(index * 50, 90, 160)).save(file)

    config = snapshot_config(loader)
    config.IMAGE_ALBUM_SIZE = 2
    config.SCAN_STABILITY_INTERVAL_LOCAL_SECONDS = 0.0
    monkeypatch.setattr(scanner, "runtime_paths", runtime_paths)
    result = scanner.scan_result("image", config=config, source_root=media_dir, target=TARGET)
    assert result["total_files"] == 3 and result["album_count"] == 2
    page = window.image_page
    page.set_result(result)
    window.upload_hub.set_current_kind("image")
    window.home.update_scan(result)

    title = "模拟网络中断：Telegram 返回超时"
    message = f"{title}\n{files[0]}\n" + "完整诊断记录 · " * 90
    store = window.queue.store
    task = UploadTask.from_preview("image", result, config)
    store.enqueue(task)
    active = store.start(store.prepare(task))
    reviewed = store.finish(active, UploadRunResult("UNKNOWN", error=message))
    store.enqueue(task_for(tmp_path / "another-source"))
    window._refresh_queue()
    window._record_task_history(reviewed, message)
    journal = InflightJournal()
    album = reviewed.plans[0]
    journal.prepare("image", album.key, files[:2], target=TARGET)
    journal.unknown("image", album.key, message, target=TARGET)
    window.inflight_page.reload_records()
    assert window.inflight_page.table.rowCount() == window.history_page.table.rowCount() == 1
    assert window.task_page.queue_list.topLevelItemCount() == 2
    assert window.task_page._queue_rows[reviewed.task_id].toolTip(1) == message
    assert window.history_page.table.item(0, 2).text() == str(media_dir)

    bar = window.statusBar()
    bar.showMessage(message)
    page.status_label.setText(message)
    browse = page.browse_button
    original = browse.icon().pixmap(14).toImage()

    for mode in ("dark", "light"):
        if mode == "light":
            window.nav_sidebar.theme_btn.click()
            assert browse.icon().pixmap(14).toImage() != original
        for row in range(window.sidebar.count()):
            window.sidebar.setCurrentRow(row)
            qt_app.processEvents()
            # Fractional native DPI can round a logical edge by one pixel.
            assert window.width() == pytest.approx(window.minimumWidth(), abs=1)
            assert window.height() == pytest.approx(window.minimumHeight(), abs=1)
            assert window.nav_sidebar.is_collapsed()
            assert window.nav_sidebar.width() == 72
            assert window.sidebar.item_at(row).shows_label()
            if row == window.sidebar_rows["upload"]:
                button = page.start_button
                assert button.isEnabled() and button.isVisibleTo(window)
                window.workspace_scroll.ensureWidgetVisible(button, 0, 0)
                view = window.workspace_scroll.viewport()
                assert view.rect().contains(button.mapTo(view, button.rect().center()))
                image_tab = window.upload_hub.buttons["image"]
                assert image_tab.text() == "图片上传" and image_tab.isChecked()
                assert image_tab.icon().isNull()

                # At the smallest work area the preview starts below the fold.
                # Scroll to the actual Album row before capturing this page.
                index = page.tree.model().index(0, 0)
                assert index.isValid()
                page.tree.scrollTo(index)
                tree_view = page.tree.viewport()
                row_center = page.tree.visualRect(index).center()
                preview_point = tree_view.mapTo(page.scroll.widget(), row_center)
                page.scroll.ensureVisible(preview_point.x(), preview_point.y(), 0, 24)
                workspace_point = tree_view.mapTo(window.workspace_scroll.widget(), row_center)
                window.workspace_scroll.ensureVisible(workspace_point.x(), workspace_point.y(), 0, 24)
                assert view.rect().contains(tree_view.mapTo(view, row_center))
            verify_render(window, f"{mode}-{row}")
        assert bar.currentMessage() == message

        details_opened = False

        def verify_details(dialog):
            nonlocal details_opened
            details_opened = True
            assert dialog.findChild(QPlainTextEdit).toPlainText() == message
            paths = dialog.findChild(QListWidget)
            assert paths.item(0).text() == f"1. {stable_path(files[0])}"
            dialog.show()
            verify_render(dialog, f"{mode}-inflight-details")
            dialog.close()
            return 0

        window.sidebar.setCurrentRow(window.sidebar_rows["inflight"])
        window.inflight_page.table.setCurrentCell(0, 0)
        assert window.inflight_page.detail_button.isEnabled()
        with monkeypatch.context() as scoped:
            scoped.setattr(QDialog, "exec", verify_details)
            window.inflight_page.detail_button.click()
        assert details_opened


def test_task_navigation_keeps_settings_actions_in_view(window, qt_app):
    window.sidebar.setCurrentRow(window.sidebar_rows["task"])
    qt_app.processEvents()
    window.task_page.queue_empty.action_button.click()
    assert window.stack.currentWidget() is window.upload_hub
    window.sidebar.setCurrentRow(window.sidebar_rows["settings"])
    qt_app.processEvents()
    view = window.workspace_scroll.viewport()
    save = window.settings_page.btn_save
    assert view.rect().contains(save.mapTo(view, save.rect().bottomRight()))
    days = window.settings_page.general_panel.staging_cleanup_days
    assert days.lineEdit().width() >= days.fontMetrics().horizontalAdvance(days.text())


def test_overview_shortcuts_and_live_metrics_fit_at_minimum_size(window, qt_app):
    page = window.home
    page.set_task_running("video")
    page.set_task_progress(16, 32, "9.8 MB/s", "02:16")
    qt_app.processEvents()
    assert page.task_progress.isVisible() and page.task_progress.value() == 500
    assert page.task_metrics.width() >= page.task_metrics.fontMetrics().horizontalAdvance(page.task_metrics.text())
    for card in (page.video_card, page.image_card, page.mixed_card):
        label = card.desc_label
        assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
    page.set_task_idle()
    assert not page.task_progress.isVisible()
    page.mixed_card.focusProxy().click()
    assert window.upload_hub.current_kind() == "mixed"
    assert window.stack.currentWidget() is window.upload_hub


def test_scan_highlight_yields_to_available_upload(qt_app, tmp_path):
    page = ImagePage()
    assert page.scan_button.property("highlight")
    page.set_scanning(True)
    assert not page.scan_button.property("highlight")
    page.set_scanning(False)
    task = task_for(tmp_path / "source")
    plan = plan_dict(task.plans[0], "image")
    page.set_result({
        "source_dir": str(task.source_root), "total_files": 1,
        "groups": [{"label": "sample", "items": plan["items"], "album_plans": [plan]}],
    })
    assert page.start_button.isEnabled() and not page.scan_button.property("highlight")
    page.clear_scan_result()
    assert page.scan_button.property("highlight") and not page.start_button.isEnabled()


def test_recent_upload_keeps_time_and_result_separate(window, qt_app):
    page = window.home
    page.set_recent([{
        "finished_at": "2026-12-11T12:15:00+00:00", "kind": "video",
        "source_dir": "/Media" * 100, "success": True, "total_bytes": 2048, "total_files": 2,
    }])
    qt_app.processEvents()
    row = page._recent_layout.itemAt(0).widget()
    fields = [row.layout().itemAt(i).widget() for i in range(row.layout().count())]
    assert fields[-2].text().startswith("2026-12-")
    assert fields[-1].accessibleName() == "成功"
    assert all(a.geometry().right() < b.geometry().left() for a, b in zip(fields, fields[1:]))


def test_selecting_same_target_preserves_scan_but_switching_invalidates_it(window, monkeypatch):
    from tdlib_media_uploader.gui import main_window

    target = {"target_mode": "channel", "channel_chat_id": -10022, "chat_id": -10022}
    monkeypatch.setattr(main_window, "_target_for", lambda _: dict(target))
    page = window.video_page
    original = page.result = {"plans": [], "target": dict(target)}
    monkeypatch.setattr(main_window.MainWindow, "_pick_target", lambda *_a, **_kw: (dict(target), {}))
    window._edit_target("video")
    assert page.result is original

    def change(*_a, **_kw):
        target.update(channel_chat_id=-10033, chat_id=-10033)
        return dict(target), {}

    monkeypatch.setattr(main_window.MainWindow, "_pick_target", change)
    window._edit_target("video")
    assert page.result is None
    assert "重新扫描" in window.statusBar().currentMessage()


def test_inline_shortcuts_stay_synced_with_settings(window):
    download_panel = window.settings_page.download_options_panel
    forward_panel = window.settings_page.forward_options_panel
    download_page = window.download_page
    forward_page = window.forward_page

    # Settings → inline shortcut
    download_panel.set_directory(r"D:\Media\FromSettings")
    assert download_page.dir_label.toolTip() == r"D:\Media\FromSettings"
    assert download_page.dir_label.text() == "FromSettings"

    # Inline shortcut → Settings
    download_page.set_directory(r"D:\Media\FromInline")
    assert download_panel.directory() == r"D:\Media\FromInline"
    assert download_panel.dir_label.text() == r"D:\Media\FromInline"

    # Settings → inline target shortcut
    forward_panel.set_target({"chat_id": -100777}, "设置页目标", save=True)
    assert forward_page.target_label.text() == "设置页目标"
    assert forward_page.target() == {"chat_id": -100777}

    # Inline target shortcut → Settings
    forward_page.set_target({"chat_id": -100888}, "页面目标")
    assert forward_panel.target_label.text() == "页面目标"
    assert forward_panel.target() == {"chat_id": -100888}

