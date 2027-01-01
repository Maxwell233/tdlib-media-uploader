# -*- coding: utf-8 -*-
"""v2.5.62 UI usability and layout polish regression tests."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QScrollArea, QSpinBox

from tdlib_media_uploader.gui import assets, theme
from tdlib_media_uploader.gui.floating_monitor import FloatingMonitor
from tdlib_media_uploader.gui.pages.home import HomePage
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.pages.settings import SettingsPage, _DIRTY_NAV_ROLE
from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel
from tdlib_media_uploader.gui.preferences import UiPreferences


def test_floating_monitor_clean_rows_compact_mode_and_actions(qt_app):
    fm = FloatingMonitor()
    fm.update_progress({
        "ratio": 0.42, "speed": 1_572_864, "done_files": 3, "total_files": 10,
        "album_number": 3, "album_total": 12,
        "files": [{"name": "clip-001.mp4", "state": "uploading"}],
    })
    # Speed is shown only once (speed_label), detail shows file count without duplicating speed.
    assert fm.speed_label.text() == "1.5 MB/s"
    assert "MB/s" not in fm.detail_label.text()
    assert "3" in fm.detail_label.text() and "10" in fm.detail_label.text()
    assert fm.file_label.text() == "clip-001.mp4"
    assert not fm.detail_label.text().startswith("60/648") or "60" in fm.detail_label.text()

    shows = []
    fm.show_main_requested.connect(lambda: shows.append(1))
    fm.open_main_button.click()
    assert shows == [1]
    fm.hide_button.clicked.connect(fm.hide)
    assert not hasattr(fm, "close_button")

    fm.set_compact(True)
    assert fm.file_label.isHidden() and not fm.percent_label.isHidden()
    assert fm.compact_button.text() == "展开"
    fm.set_compact(False)
    assert fm.compact_button.text() == "收起"
    fm.close()


def test_floating_monitor_vector_card_renders_non_empty_pixmap(qt_app):
    fm = FloatingMonitor()
    fm.resize(360, 136)
    pm = fm.grab()
    assert isinstance(pm, QPixmap) and not pm.isNull()
    img = pm.toImage()
    # Centre pixel of the rounded card must be opaque (not transparent background).
    assert img.pixelColor(180, 65).alpha() == 255


def test_settings_save_bar_counts_and_dirty_dots(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    sp = SettingsPage(preferences=prefs)
    sp.resize(1080, 780)
    sp.show()
    qt_app.processEvents()
    assert sp.nav_list.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert sp.btn_save.text() == "保存更改"

    title_panel = sp.panels[4]
    title_panel.title_prefix_edit.setText("合集")
    qt_app.processEvents()
    assert sp.btn_save.isEnabled()
    assert sp.btn_save.text() == "保存更改（1 类）"
    assert sp.nav_list.item(4).data(_DIRTY_NAV_ROLE) is True
    assert sp.nav_list.item(0).data(_DIRTY_NAV_ROLE) in (False, None)
    sp.btn_revert.click()
    assert sp.btn_save.text() == "保存更改"
    assert sp.nav_list.item(4).data(_DIRTY_NAV_ROLE) in (False, None)


def test_settings_panels_forbid_horizontal_scroll_and_no_clipped_buttons(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "ui.json")
    sp = SettingsPage(preferences=prefs)
    sp.resize(980, 780)
    sp.show()
    sp.move(-5000, -5000)
    qt_app.processEvents()
    from PySide6.QtCore import QPoint
    for index, panel in enumerate(sp.panels):
        sp.nav_list.setCurrentRow(index)
        qt_app.processEvents()
        scroll = panel.findChild(QScrollArea)
        assert scroll is not None
        assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        viewport = scroll.viewport()
        for button in scroll.findChildren(QPushButton):
            if button.isVisibleTo(scroll) and not button.isCheckable():
                right = button.mapTo(viewport, QPoint(button.width(), 0)).x()
                assert right <= viewport.width() + 2, f"{index} button {button.text()} clipped"


def test_upload_panel_spin_buttons_and_compact_top_toolbar(qt_app, tmp_path):
    panel = UploadPanel(None, preferences=UiPreferences(tmp_path / "ui.json"))
    assert panel.prefetch_slots.buttonSymbols() == QSpinBox.ButtonSymbols.UpDownArrows
    assert panel.prefetch_budget.buttonSymbols() == QSpinBox.ButtonSymbols.UpDownArrows
    assert panel.btn_video.text() == "视频参数"


def test_home_quick_actions_styled_and_cards_reflow(qt_app):
    home = HomePage()
    assert home.inflight_button.objectName() == "compactButton"
    home.resize(700, 700)
    home.show()
    qt_app.processEvents()
    assert home._cards_columns == 2
    assert home._status_grid.itemAtPosition(1, 0) is not None
    home.resize(1000, 700)
    qt_app.processEvents()
    assert home._cards_columns == 3
    home.close()


def test_radio_svg_assets_are_valid_pixmaps(qt_app):
    paths = assets.stylesheet_assets(theme.LIGHT_PALETTE)
    for key in ("radio-checked", "radio-unchecked"):
        assert key in paths
        assert not QPixmap(paths[key]).isNull()
