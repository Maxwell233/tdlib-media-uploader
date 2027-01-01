# -*- coding: utf-8 -*-
"""Two-column inflight review layout and green/yellow processing states."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QRadioButton, QStackedWidget,
)

from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.gui.pages.inflight import InflightPage
from tdlib_media_uploader.gui.theme import THEME
from tdlib_media_uploader.upload import auto_resend as ar
from tdlib_media_uploader.upload import manual_review as mr


def test_manual_review_history_keeps_newest_entries(tmp_path, monkeypatch):
    path = tmp_path / "state" / mr._STATE_NAME
    monkeypatch.setattr(mr, "state_path", lambda: path)
    for i in range(mr.HISTORY_LIMIT + 5):
        mr.append_history({"album": f"album-{i}", "action": "标记为已发送"})
    rows = mr.load_history()
    assert len(rows) == mr.HISTORY_LIMIT
    assert rows[0]["album"] == "album-5"
    assert rows[-1]["album"] == f"album-{mr.HISTORY_LIMIT + 4}"
    assert rows[0]["status"] == "已处理"
    assert rows[-1]["time"]


def test_inflight_two_columns_with_processed_and_pending_pills(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(ar, "state_path", lambda: tmp_path / "auto.json")
    monkeypatch.setattr(mr, "state_path", lambda: tmp_path / "manual.json")
    monkeypatch.setattr(InflightJournal, "list_unresolved", lambda self, **_kw: [
        {
            "kind": "video", "status": "UNKNOWN", "album_key": "demo-1",
            "target_mode": "channel", "chat_id": -1001234567001,
            "items": [{"path": r"D:\Media\A\001.mp4"}],
        },
    ])
    mr.append_history({
        "kind": "video", "album": "001.mp4 等 2 个文件", "action": "标记为已发送",
        "target": "频道 · Chat ID -1001234567001", "detail": r"D:\Media\A",
    })
    ar.append_history({
        "kind": "video", "album": "001.mp4 等 2 个文件", "action": "按未发送自动重发", "attempt": 1,
    })
    ar.append_history({
        "kind": "image", "album": "002.jpg", "action": "达到上限，保留保护", "attempt": 2,
    })

    page = InflightPage(load_on_init=False)
    page.reload_records()
    titles = {label.text() for label in page.findChildren(QLabel) if label.objectName() == "sectionTitle"}
    assert {"手动处理记录", "自动处理记录"} <= titles
    assert "未处理 1 · 已处理 1" in page.manual_summary.text()

    assert page.table.rowCount() == 1
    assert page.table.item(0, 0).text() == "未处理"
    assert page.table.item(0, 0).background().color() == QColor(THEME.warning_bg)
    assert page.table.item(0, 0).data(Qt.ItemDataRole.UserRole)["album_key"] == "demo-1"

    assert page.manual_history_table.rowCount() == 1
    assert page.manual_history_table.item(0, 0).text() == "已处理"
    assert page.manual_history_table.item(0, 0).background().color() == QColor(THEME.success_bg)

    assert page.auto_history_table.rowCount() == 2
    assert page.auto_history_table.item(0, 0).text() == "未处理"
    assert page.auto_history_table.item(0, 0).background().color() == QColor(THEME.warning_bg)
    assert page.auto_history_table.item(1, 0).text() == "已处理"
    assert page.auto_history_table.item(1, 0).background().color() == QColor(THEME.success_bg)

    page.refresh_theme()
    assert page.auto_history_table.item(0, 0).text() == "未处理"
    assert page.auto_history_table.item(1, 0).background().color() == QColor(THEME.success_bg)


def test_two_cards_are_mutually_exclusive_and_actions_live_in_manual_card(qt_app):
    page = InflightPage(load_on_init=False)
    panel = next(
        frame for frame in page.findChildren(QFrame)
        if frame.objectName() == "surfaceCard"
        and any(label.text() == "手动处理记录" for label in frame.findChildren(QLabel))
    )
    assert page.manual_mode_check in panel.findChildren(QRadioButton)
    for button in (
        page.refresh_button, page.detail_button, page.auto_button,
        page.auto_all_button, page.sent_button, page.not_sent_button,
    ):
        assert button in panel.findChildren(QPushButton)

    assert page.manual_mode_check.isChecked() and not page.auto_resend_check.isChecked()
    page.manual_mode_check.setChecked(False)
    assert page.manual_mode_check.isChecked()
    page.auto_resend_check.setChecked(True)
    assert page.is_auto_resend() and not page.manual_mode_check.isChecked()
    page.auto_resend_check.setChecked(False)
    assert page.auto_resend_check.isChecked()
    page.manual_mode_check.setChecked(True)
    assert not page.is_auto_resend() and not page.auto_resend_check.isChecked()


def test_auto_left_manual_right_equal_width_with_top_refresh(qt_app):
    page = InflightPage(load_on_init=False)
    body = next(
        page.layout().itemAt(i).layout()
        for i in range(page.layout().count())
        if isinstance(page.layout().itemAt(i).layout(), QHBoxLayout)
    )
    auto_panel = body.itemAt(0).widget()
    manual_panel = body.itemAt(1).widget()
    assert auto_panel.title_label.text() == "自动处理记录"
    assert manual_panel.title_label.text() == "手动处理记录"
    assert body.stretch(0) == body.stretch(1) == 1

    assert page.history_button in auto_panel.findChildren(QPushButton)
    assert page.refresh_button in manual_panel.findChildren(QPushButton)
    assert page.history_button.text() == "刷新列表"
    assert page.refresh_button.text() == "刷新列表"

    for panel, check in ((auto_panel, page.auto_resend_check), (manual_panel, page.manual_mode_check)):
        assert panel.body.itemAt(0).widget() is check
        assert isinstance(panel.body.itemAt(1).widget(), QStackedWidget)


def test_auto_history_double_click_shows_details(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(ar, "state_path", lambda: tmp_path / "auto.json")
    monkeypatch.setattr(mr, "state_path", lambda: tmp_path / "manual.json")
    ar.append_history({
        "kind": "video", "album": "001.mp4 等 4 个文件",
        "action": "按未发送自动重发", "attempt": 1,
        "target": "频道 · Chat ID -1001234567001",
    })
    page = InflightPage(load_on_init=False)
    page.reload_records()
    assert page.auto_history_table.rowCount() == 1

    captured = {}

    def fake_exec(dialog):
        captured["title"] = dialog.windowTitle()
        captured["text"] = "\n".join(
            box.toPlainText() for box in dialog.findChildren(QPlainTextEdit)
        )
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    page.auto_history_table.cellDoubleClicked.emit(0, 0)
    assert captured["title"] == "系统自动处理记录详情"
    assert "已处理" in captured["text"]
    assert "001.mp4 等 4 个文件" in captured["text"]
    assert "第 1 次" in captured["text"]


def test_history_status_prefers_resolved_flag_over_hardcoded_or_legacy(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(ar, "state_path", lambda: tmp_path / "auto.json")
    monkeypatch.setattr(mr, "state_path", lambda: tmp_path / "manual.json")
    monkeypatch.setattr(InflightJournal, "list_unresolved", lambda self, **_kw: [])
    mr.append_history({
        "kind": "video", "album": "a.mp4", "action": "允许重新上传", "resolved": False,
    })
    mr.append_history({
        "kind": "video", "album": "b.mp4", "action": "标记为已发送", "resolved": True,
    })
    ar.append_history({
        "kind": "video", "album": "c.mp4", "action": "已结案，需重新扫描后重传", "resolved": False,
    })

    page = InflightPage(load_on_init=False)
    page.reload_records()
    assert page.manual_history_table.rowCount() == 2
    assert page.manual_history_table.item(0, 0).text() == "已处理"
    assert page.manual_history_table.item(1, 0).text() == "未处理"
    assert page.manual_history_table.item(1, 0).background().color() == QColor(THEME.warning_bg)
    assert "未处理 1 · 已处理 1" in page.manual_summary.text()

    assert page.auto_history_table.rowCount() == 1
    assert page.auto_history_table.item(0, 0).text() == "未处理"
    assert page.auto_history_table.item(0, 0).background().color() == QColor(THEME.warning_bg)


def test_version_label_and_window_title_share_one_formatter(qt_app):
    from tdlib_media_uploader.config.paths import (
        format_version_label, format_window_title, read_version,
    )
    from tdlib_media_uploader.gui.components.sidebar import NavigationSidebar
    from tdlib_media_uploader.gui.main_window import MainWindow

    assert format_version_label("2.5.61-workbuddy") == "WorkBuddy版 v2.5.61"
    assert format_version_label("2.5.0-enhanced") == "增强版 v2.5"
    assert format_version_label("2.1.2-enhanced") == "增强版 v2.1.2"
    assert format_window_title("2.5.61-workbuddy") == "TDLib Media Uploader · WorkBuddy版 v2.5.61"
    assert format_window_title("2.5.0-enhanced") == "TDLib Media Uploader · 增强版 v2.5"

    nav = NavigationSidebar(version=read_version())
    assert nav.version_label.text() == format_version_label(read_version())
