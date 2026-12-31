# -*- coding: utf-8 -*-
"""Two-column inflight review layout and green/yellow processing states."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QPushButton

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
    assert page.manual_mode_check in panel.findChildren(QCheckBox)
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
