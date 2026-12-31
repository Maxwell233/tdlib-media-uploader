# -*- coding: utf-8 -*-
"""Regression tests for v1.2.15 UI refinements, grid thumbnails and directory update."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QSpinBox

from tdlib_media_uploader.gui.components.primitives import RoundedSpinBox
from tdlib_media_uploader.gui.pages.settings import SettingsPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.settings.directory_title_panel import DirectoryTitlePanel
from tdlib_media_uploader.gui.settings.upload_panel import UploadPanel
from tdlib_media_uploader.gui.theme import build_stylesheet
from tdlib_media_uploader.media.video_pipeline import _normalize_thumbnail_style
from tdlib_media_uploader.telegram.toc import (
    TocDocument, TocGroup, TocPage as TocPageModel, edit_toc_message_query,
    parse_toc_message_ids, update_toc_document,
)


def test_start_number_spin_matches_rounded_input_style(qt_app):
    panel = DirectoryTitlePanel()
    spin = panel.title_start_spin
    assert spin.objectName() == "titleStartSpin"
    assert isinstance(spin, RoundedSpinBox)
    assert spin.buttonSymbols() == QSpinBox.ButtonSymbols.NoButtons
    assert spin.width() == 118
    assert spin.lineEdit().width() >= 50
    title_page = TitlePage()
    assert isinstance(title_page.start_spin, RoundedSpinBox)
    assert title_page.start_spin.objectName() == "startSpin"
    assert "QAbstractSpinBox" in build_stylesheet("light")
    assert "QAbstractSpinBox" in build_stylesheet("dark")
    panel.close()
    title_page.close()


def test_toc_default_option_combos_do_not_clip_and_explain_settings(qt_app):
    panel = DirectoryTitlePanel()
    for combo, minimum in (
        (panel.toc_mode_combo, 220),
        (panel.toc_grouping_combo, 250),
        (panel.toc_layout_combo, 200),
        (panel.toc_time_combo, 130),
    ):
        assert combo.width() >= minimum
        widest = max(
            combo.fontMetrics().horizontalAdvance(combo.itemText(index))
            for index in range(combo.count())
        )
        assert widest + 32 <= combo.width()
    help_text = "\n".join(
        child.text() for child in panel.findChildren(QLabel)
        if "怎么设置" in child.text()
    )
    assert "来源方式与分组方式" in help_text
    assert "扫描范围" in help_text
    assert "消息管理页顶部" in help_text
    assert "条目内容与排版" in help_text
    assert panel.toc_grouping_combo.toolTip()
    assert not hasattr(panel, "toc_limit_combo")
    panel.close()


def test_floating_monitor_hint_has_no_pause_option(qt_app):
    settings = SettingsPage()
    hints = [label.text() for label in settings.general_panel.findChildren(QLabel)]
    hint = next(text for text in hints if "悬浮窗仅展示" in text)
    assert "右键可暂停" not in hint
    assert "右键可显示主窗口" in hint
    settings.close()


def test_thumbnail_style_only_single_frame(qt_app):
    panel = UploadPanel()
    for combo in (panel.video_thumbnail_style, panel.mixed_thumbnail_style):
        assert [combo.itemData(index) for index in range(combo.count())] == ["single"]
    values = panel.collect_values()
    assert values[("video", "thumbnail_style")] == "single"
    assert values[("mixed", "thumbnail_style")] == "single"
    assert _normalize_thumbnail_style("GRID4") == "single"
    assert _normalize_thumbnail_style("grid9") == "single"
    assert _normalize_thumbnail_style("unknown") == "single"
    panel.close()


def test_parse_toc_message_ids_supports_ids_and_links():
    assert parse_toc_message_ids("123, 456 789") == [123, 456, 789]
    assert parse_toc_message_ids("https://t.me/c/123456789/42/555", chat_id=-1000123456789, topic_id=42) == [555]
    assert parse_toc_message_ids("https://t.me/mychannel/888") == [888]
    assert parse_toc_message_ids("123,123") == [123]
    try:
        parse_toc_message_ids("https://t.me/c/999/123", chat_id=-1000123456789)
    except ValueError as exc:
        assert "不一致" in str(exc)
    else:
        raise AssertionError("mismatched chat link should fail")
    try:
        parse_toc_message_ids("  ")
    except ValueError:
        pass
    else:
        raise AssertionError("empty ids should fail")


def test_update_toc_document_uses_edit_message_text():
    document = TocDocument(title="📑 目录", total_entries=1, pages=(
        TocPageModel(text="📑 目录\n1. 示例", entities=(), entry_count=1),
    ))
    queries = []

    class FakeClient:
        def request_target_info(self, query, cancelled=None):
            queries.append(query)
            if query["@type"] == "getMessageLink":
                return {"@type": "messageLink", "link": "https://t.me/c/123456789/555"}
            return {"@type": "message", "id": query["message_id"]}

    result = update_toc_document(
        FakeClient(), document,
        target={"chat_id": -100123456789, "target_mode": "channel", "forum_topic_id": 0},
        message_ids=[555],
    )
    assert result["updated"] is True
    assert result["message_ids"] == [555]
    assert result["links"] == ["https://t.me/c/123456789/555"]
    edit = next(query for query in queries if query["@type"] == "editMessageText")
    assert edit["chat_id"] == -100123456789 and edit["message_id"] == 555
    assert edit["input_message_content"]["text"]["text"] == document.pages[0].text
    assert edit_toc_message_query(-100123456789, 555, document.pages[0].input_content())["message_id"] == 555


def test_toc_page_update_mode_ui_and_preferences(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    page = TocPage(preferences=prefs)
    target = {"chat_id": -100123456789, "target_mode": "channel", "forum_topic_id": 0}
    page.set_dest_target(target)
    assert page.publish_mode() == "new"
    assert page.update_ids_edit.isHidden()

    page.publish_mode_combo.setCurrentIndex(page.publish_mode_combo.findData("update"))
    assert not page.update_ids_edit.isHidden()
    page.update_ids_edit.setText("555")
    assert page.update_message_ids() == [555]
    assert page.send_button.text() == "更新现有目录"

    page.save_update_message_ids([555])
    assert "555" in UiPreferences(tmp_path / "prefs.json").toc_update_ids.values()
    page.update_ids_edit.clear()
    page.set_dest_target(target)
    assert page.update_ids_edit.text() == "555"
    page.close()


def test_toc_publish_mode_switch_keeps_footer_height_and_does_not_auto_fetch(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    target = {"chat_id": -100123456789, "target_mode": "channel", "forum_topic_id": 0}
    page = TocPage(preferences=prefs)
    page.resize(1080, 900)
    page.set_dest_target(target)
    page.show()
    qt_app.processEvents()
    fetches = []
    page.fetch_existing_requested.connect(lambda: fetches.append(1))
    height_new = page._send_footer.height()
    page.publish_mode_combo.setCurrentIndex(page.publish_mode_combo.findData("update"))
    qt_app.processEvents()
    assert page._send_footer.height() == height_new
    assert fetches == []
    assert not page.update_ids_edit.isHidden()
    assert "获取已有目录" in page.update_status_label.text()
    page.set_send_notice("已选择 2 条已有目录消息用于更新")
    assert page.update_status_label.text() == "已选择 2 条已有目录消息用于更新"
    page.fetch_existing_button.click()
    assert fetches == [1]
    page.publish_mode_combo.setCurrentIndex(page.publish_mode_combo.findData("new"))
    qt_app.processEvents()
    assert page._send_footer.height() == height_new
    assert fetches == [1]
    assert page.update_ids_edit.isHidden()
    page.close()
