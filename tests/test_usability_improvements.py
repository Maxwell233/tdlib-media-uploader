# -*- coding: utf-8 -*-
"""Usability and layout refinements for the desktop workspace."""

from __future__ import annotations

import tomllib
from datetime import datetime

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHeaderView

from conftest import task_for
from tdlib_media_uploader.config import loader
from tdlib_media_uploader.config.snapshot import snapshot_config
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.gui import config_service, history_service, theme
from tdlib_media_uploader.gui.models import plan_dict
from tdlib_media_uploader.gui.pages import settings
from tdlib_media_uploader.gui.pages.history import HistoryPage
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.pages.upload import ImagePage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.tools import format_local_datetime


def test_format_local_datetime_handles_iso_empty_and_invalid():
    assert format_local_datetime("") == "—"
    assert format_local_datetime(None) == "—"
    assert format_local_datetime("not-a-time") == "not-a-time"
    aware = "2026-12-22T12:00:00+00:00"
    assert format_local_datetime(aware) == (
        datetime.fromisoformat(aware).astimezone().strftime("%Y-%m-%d %H:%M")
    )


def test_upload_preview_actions_share_one_toolbar_and_follow_result_state(qt_app, tmp_path):
    page = ImagePage()
    page.resize(960, 700)
    page.show()
    qt_app.processEvents()
    assert not page.expand_button.isEnabled()
    assert not page.collapse_button.isEnabled()
    assert page.expand_button.objectName() == "compactButton"

    task = task_for(tmp_path / "source")
    plan = plan_dict(task.plans[0], "image")
    page.set_result({
        "source_dir": str(task.source_root),
        "total_files": 1,
        "groups": [{"label": "sample", "items": plan["items"], "album_plans": [plan]}],
    })
    qt_app.processEvents()
    assert page.expand_button.isEnabled() and page.collapse_button.isEnabled()

    # Both utility buttons sit in the same toolbar row as the search field.
    offset = page.expand_button.mapTo(page, QPoint(0, 0)).y() - page.search_edit.mapTo(page, QPoint(0, 0)).y()
    assert abs(offset) <= 8

    page.expand_button.click()
    qt_app.processEvents()
    model = page.tree.model()
    assert page.tree.isExpanded(model.index(0, 0))
    page.collapse_button.click()
    qt_app.processEvents()
    assert not page.tree.isExpanded(model.index(0, 0))

    page.clear_scan_result()
    assert not page.expand_button.isEnabled() and not page.collapse_button.isEnabled()


def test_history_shows_local_time_skip_filter_and_stretches_explanation(qt_app, tmp_path):
    history_service.save_history([
        {
            "finished_at": "2026-12-11T12:15:00+00:00",
            "started_at": "2026-12-11T12:00:00+00:00",
            "kind": "image",
            "source_dir": str(tmp_path / "photos"),
            "total_files": 3,
            "total_bytes": 2048,
            "success": True,
            "message": "完成",
        },
        {
            "finished_at": "2026-12-12T01:30:00+00:00",
            "kind": "video",
            "source_dir": str(tmp_path / "clips"),
            "total_files": 1,
            "total_bytes": 4096,
            "success": False,
            "status": "SKIPPED",
            "message": "用户跳过",
        },
    ])
    page = HistoryPage()
    page.resize(960, 640)
    page.show()
    qt_app.processEvents()

    assert page.table.rowCount() == 2
    newest = page.table.item(0, 0)
    assert newest.text() == format_local_datetime("2026-12-12T01:30:00+00:00")
    assert newest.toolTip() == "2026-12-12T01:30:00+00:00"
    assert page.table.item(0, 5).text() == "已跳过"
    state = page.table.horizontalHeader().sectionResizeMode(6)
    assert state == QHeaderView.ResizeMode.Stretch

    skipped_index = page.status_filter.findData("skipped")
    assert skipped_index >= 0
    page.status_filter.setCurrentIndex(skipped_index)
    qt_app.processEvents()
    assert page.table.rowCount() == 1
    assert page.table.item(0, 2).text() == str(tmp_path / "clips")

    page.status_filter.setCurrentIndex(page.status_filter.findData("all"))
    qt_app.processEvents()
    assert page.table.rowCount() == 2
    assert page.table.horizontalScrollBar().maximum() == 0


def test_inflight_banner_is_hidden_without_records(qt_app, monkeypatch):
    records = [
        {"kind": "image", "status": "UNKNOWN", "album_key": "test", "items": [{"path": "C:/a.jpg"}]}
    ]
    monkeypatch.setattr(InflightJournal, "list_unresolved", lambda self, **_kw: records[:1])
    page = InflightPage()
    page.resize(900, 640)
    page.show()
    qt_app.processEvents()
    assert page.table.rowCount() == 1
    assert page.banner.isVisible()

    records.clear()
    page.reload_records()
    qt_app.processEvents()
    assert page.table.rowCount() == 0
    assert not page.banner.isVisible()


def _config_ready(monkeypatch, tmp_path):
    config = snapshot_config(loader)
    config.API_HASH = "YOUR_API_HASH"
    config.target_for = lambda _kind: {"target_mode": "forum_topic"}
    config_path = tmp_path / "config.toml"
    config_path.write_text("[image]\nalbum_size = 2\n", encoding="utf-8")
    config.IMAGE_ALBUM_SIZE = 2
    monkeypatch.setattr(config_service, "cfg", config)
    monkeypatch.setattr(
        settings,
        "_write_config_values",
        lambda values: config_service.write_config_values(
            values, config_path=config_path, reloader=lambda: "",
        ),
    )
    return config_path


def test_settings_shows_unsaved_hint_and_ctrl_s_saves(qt_app, tmp_path, monkeypatch):
    config_path = _config_ready(monkeypatch, tmp_path)
    theme.initialize_theme(qt_app, UiPreferences(tmp_path / "theme.json"))
    page = settings.SettingsPage()
    page.resize(1080, 780)
    page.show()
    page.open_upload_parameters("image")
    qt_app.processEvents()
    spin = page.upload_panel.image_album
    assert not page.btn_save.isEnabled()
    assert "Ctrl+S" in page.btn_save.toolTip()

    spin.setValue(4)
    qt_app.processEvents()
    assert page.btn_save.isEnabled()
    assert page.save_status_label.property("status") == "warning"
    assert "未保存" in page.save_status_label.text()

    page.activateWindow()
    QApplication.setActiveWindow(page)
    spin.setFocus()
    qt_app.processEvents()
    QTest.keyClick(spin, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    qt_app.processEvents()
    saved = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert saved["image"]["album_size"] == 4, page.save_status_label.text()
    assert "已保存" in page.save_status_label.text()
    assert not page.btn_save.isEnabled()
