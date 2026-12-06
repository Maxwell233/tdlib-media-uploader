import os
from itertools import product
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QDir, QPoint, QRect, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPlainTextEdit, QPushButton

from conftest import task_for
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.gui import assets, history_service, icons, theme
from tdlib_media_uploader.gui.components.sidebar import NavigationSidebar
from tdlib_media_uploader.gui.main_window import MainWindow
from tdlib_media_uploader.gui.models import plan_dict
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.pages.task import TaskPage
from tdlib_media_uploader.gui.pages.upload import ImagePage
from tdlib_media_uploader.gui.preferences import UiPreferences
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


def test_rendered_theme_at_minimum_size(window, qt_app):
    capture = os.environ.get("TDLIB_UI_CAPTURE_DIR")
    if capture:
        capture_dir = Path(capture)
        capture_dir.mkdir(parents=True, exist_ok=True)
        assert qt_app.platformName() in {"windows", "cocoa"}
    message = "错误：路径/" * 300
    bar = window.statusBar()
    bar.showMessage(message)
    window.video_page.status_label.setText(message)
    browse = window.video_page.browse_button
    original = browse.icon().pixmap(14).toImage()

    for mode in ("dark", "light"):
        if mode == "light":
            window.nav_sidebar.theme_btn.click()
            assert browse.icon().pixmap(14).toImage() != original
        for row in range(window.sidebar.count()):
            window.sidebar.setCurrentRow(row)
            qt_app.processEvents()
            assert window.size() == window.minimumSize()
            assert window.nav_sidebar.is_collapsed()
            rendered = window.grab()
            assert not rendered.isNull() and rendered.deviceIndependentSize().toSize() == window.size()
            if capture:
                assert rendered.save(str(capture_dir / f"{mode}-{row}.png"))
        window.sidebar.setCurrentRow(window.sidebar_rows["video"])
        qt_app.processEvents()
        button = window.video_page.start_button
        assert button.isVisibleTo(window)
        assert window.rect().contains(button.mapTo(window, QPoint(button.width() - 1, button.height() - 1)))
        assert button.mapTo(window, QPoint()).y() < bar.y()
        active = window.upload_hub.buttons["video"].icon().pixmap(16).toImage()
        expected = icons.get_svg_icon("video", color=theme.THEME.text_primary, size=16).pixmap(16).toImage()
        assert active == expected
        assert bar.currentMessage() == message
