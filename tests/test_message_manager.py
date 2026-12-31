# -*- coding: utf-8 -*-
"""Regression tests for the merged Message Manager prototype."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy

from tdlib_media_uploader.gui.components.primitives import Panel
from tdlib_media_uploader.gui.components.sidebar import NAV_GROUPS, NAV_ITEMS
from tdlib_media_uploader.gui.icons import get_svg_icon
from tdlib_media_uploader.gui.pages.home import HomePage
from tdlib_media_uploader.gui.pages.message_manager import MessageManagerPage
from tdlib_media_uploader.gui.pages.settings import SettingsPage
from tdlib_media_uploader.gui.pages.title_editor import TitlePage
from tdlib_media_uploader.gui.pages.toc import TocPage
from tdlib_media_uploader.gui.preferences import UiPreferences


def test_sidebar_merges_toc_and_title(qt_app):
    labels = [label for label, _, _ in NAV_ITEMS]
    assert labels.count("消息管理") == 1
    assert "目录消息" not in labels
    assert "编辑标题" not in labels
    workspace = NAV_GROUPS[0][1]
    keys = [key for key, _, _ in workspace]
    assert "messages" in keys
    assert "toc" not in keys
    assert "title" not in keys
    assert ("消息管理", "messages", "telegram") in NAV_ITEMS
    assert ("messages", "消息管理", "telegram") in workspace


def test_settings_page_has_directory_title_category(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    settings = SettingsPage(preferences=prefs)
    categories = [settings.nav_list.item(i).text() for i in range(settings.nav_list.count())]
    assert categories == [
        "常规", "Telegram", "上传参数", "目录", "标题", "下载", "转发",
        "高级选项", "存储与缓存", "环境与许可",
    ]
    assert not settings.directory_panel.toc_card.isHidden()
    assert not settings.title_panel.title_card.isHidden()
    assert not hasattr(settings.directory_panel, "toc_limit_combo")
    assert not hasattr(settings.title_panel, "title_limit_combo")
    assert settings.download_options_panel.type_checks
    assert settings.forward_options_panel.mode_display_label
    assert settings.open_directory_title_settings("toc") is settings.directory_panel
    assert settings.open_directory_title_settings("title") is settings.title_panel
    assert settings.open_directory_title_settings("download") is settings.download_options_panel
    assert settings.open_directory_title_settings("forward") is settings.forward_options_panel
    settings.close()


def test_home_quick_actions_merge_into_one_button(qt_app):
    home = HomePage()
    assert hasattr(home, "messages_button")
    assert home.messages_button.text() == "消息管理"
    assert not hasattr(home, "toc_button")
    assert not hasattr(home, "title_button")
    home.close()


def test_message_manager_tabs_and_settings_shortcut(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    title_page = TitlePage(preferences=prefs)
    toc_page = TocPage(preferences=prefs)
    manager = MessageManagerPage(
        title_page=title_page, toc_page=toc_page, preferences=prefs,
    )
    emitted = []
    manager.open_settings_requested.connect(emitted.append)
    assert manager.current_tab() == "toc"
    assert manager.tab_buttons["toc"].isChecked()
    assert not hasattr(manager, "options_drawer")
    assert not hasattr(manager, "options_panel")
    assert not manager.options_toggle.isHidden()
    assert manager.options_toggle.text() == "参数设置"

    title_page.options_button.click()
    assert emitted[-1] == "title"
    manager.set_current_tab("title")
    manager.options_toggle.click()
    assert emitted[-1] == "title"
    manager.set_current_tab("toc")
    toc_page.options_button.click()
    assert emitted[-1] == "toc"
    manager.options_toggle.click()
    assert emitted[-1] == "toc"
    for tab in ("download", "forward"):
        manager.set_current_tab(tab)
        assert not manager.options_toggle.isHidden()
        assert manager.scan_row.indexOf(manager.options_toggle) > manager.scan_row.indexOf(manager.extract_button)
        manager.options_toggle.click()
        assert emitted[-1] == tab
    manager.close()


def test_message_manager_matches_upload_styling(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    title_page = TitlePage(preferences=prefs)
    toc_page = TocPage(preferences=prefs)
    manager = MessageManagerPage(
        title_page=title_page, toc_page=toc_page, preferences=prefs,
    )
    assert manager.header.eyebrow.text() == "工作区"
    assert manager.header.title.text() == "消息管理"
    assert manager.tab_buttons["title"].objectName() == "segmentedButton"
    assert manager.tab_buttons["toc"].objectName() == "segmentedButton"
    assert title_page.options_button.isCheckable()
    assert toc_page.options_button.isCheckable()
    assert manager.options_toggle.text() == "参数设置"
    assert title_page.header.isHidden() and toc_page.header.isHidden()
    assert title_page.step_pill.isHidden() and toc_page.step_pill.isHidden()
    assert title_page.source_panel.isHidden() and toc_page.source_panel.isHidden()
    assert title_page.preview_panel.title_label.isHidden()
    assert toc_page.preview_panel.title_label.isHidden()
    assert not manager.stop_buttons["title"].isVisible()
    assert not manager.stop_buttons["toc"].isVisible()

    texts = [label.text() for label in manager.findChildren(QLabel)]
    assert any("第 1 步 · 选择来源与扫描范围" in text for text in texts)
    assert any("第 2 步 · 扫描后选择处理方式" in text for text in texts)

    target = {"target_mode": "channel", "chat_id": -1001234567890}
    title_page.set_source_target(target)
    assert "Chat ID -1001234567890" in title_page.target_ids_label.text()
    assert "-1001234567890" in manager.source_ids_label.text()
    assert "Chat ID -1001234567890" in manager.source_ids_label.toolTip()
    assert "Chat ID -1001234567890" in toc_page.target_ids_label.text()

    manager.set_current_tab("toc")
    assert manager.tab_buttons["toc"].isChecked()
    assert "目录" in manager.header.subtitle.text()
    manager.close()


def test_message_manager_remembers_last_source(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    title_page = TitlePage(preferences=prefs)
    toc_page = TocPage(preferences=prefs)
    target = {"target_mode": "channel", "chat_id": -1001234567004}
    other = {"target_mode": "channel", "chat_id": -1001234567890}
    choices = [
        {"target": other, "names": {"chat_title": "其他频道"}, "records": 3},
        {"target": target, "names": {"chat_title": "测试频道"}, "records": 8},
    ]
    title_page.set_source_choices(choices)
    toc_page.set_source_choices(choices)
    title_page.set_source_target(target)
    assert prefs.get_page_options("title").get("source")

    reopened_title = TitlePage(preferences=UiPreferences(tmp_path / "prefs.json"))
    reopened_toc = TocPage(preferences=UiPreferences(tmp_path / "prefs.json"))
    reopened_title.set_source_choices(choices)
    reopened_toc.set_source_choices(choices)
    assert reopened_title.source_selected()["chat_id"] == target["chat_id"]
    assert reopened_toc.source_selected()["chat_id"] == target["chat_id"]
    for page in (title_page, toc_page, reopened_title, reopened_toc):
        page.close()


def test_settings_wheel_never_changes_option_controls(qt_app):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox, QSpinBox

    from tdlib_media_uploader.gui.theme import install_wheel_guard

    install_wheel_guard(qt_app)
    combo = QComboBox()
    combo.addItems(["A", "B", "C"])
    spin = QSpinBox()
    spin.setRange(0, 100)
    spin.setValue(10)
    event = QWheelEvent(
        QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    qt_app.sendEvent(combo, event)
    qt_app.sendEvent(spin, event)
    assert combo.currentIndex() == 0
    assert spin.value() == 10
    combo.close()
    spin.close()


def test_fetch_existing_toc_messages_finds_directory_messages():
    from tdlib_media_uploader.telegram.toc import fetch_existing_toc_messages

    def request(query):
        if query["from_message_id"] == 0:
            return {"messages": [
                {"id": 11, "date": 1735000000, "content": {"@type": "messageText", "text": {"text": "普通消息"}}},
                {"id": 12, "date": 1735000060, "content": {"@type": "messageText", "text": {
                    "text": "📑 目录\n1. [第一组](https://t.me/c/1/9)\n共 1 组"}}},
            ]}
        return {"messages": []}

    found = fetch_existing_toc_messages(request, -1001234567890, topic_id=0)
    assert [item["id"] for item in found] == [12]
    assert "📑 目录" in found[0]["title"]


def test_message_manager_operation_history_table_and_revert(qt_app, tmp_path):
    from types import SimpleNamespace

    prefs = UiPreferences(tmp_path / "prefs.json")
    title_page = TitlePage(preferences=prefs)
    toc_page = TocPage(preferences=prefs)
    manager = MessageManagerPage(
        title_page=title_page, toc_page=toc_page, preferences=prefs,
    )
    assert [key for key, _label, _icon in manager.TABS] == ["title", "toc", "download", "forward", "history"]
    assert all(button.icon().isNull() for button in manager.tab_buttons.values())
    assert manager.history_table.objectName() == "historyTable"
    assert [
        manager.history_table.horizontalHeaderItem(col).text() for col in range(5)
    ] == ["选择", "日期", "原始标题", "新标题", "状态"]

    entries = [
        SimpleNamespace(
            id="e1", timestamp=1735689600, chat_id=-1001, chat_label="测试频道",
            target={"chat_id": -1001}, key="album:1", message_id=11, number=1,
            old_caption="#北戴河 补漏", new_caption="合集 1", reverted=False,
        ),
        SimpleNamespace(
            id="e2", timestamp=1735689600, chat_id=-1001, chat_label="测试频道",
            target={"chat_id": -1001}, key="album:2", message_id=12, number=2,
            old_caption="#北戴河 圈养计", new_caption="合集 2", reverted=True,
        ),
    ]
    manager.set_history_entries(entries)
    assert manager.history_table.rowCount() == 2
    assert manager.history_table.item(1, 2).text() == "#北戴河 补漏"
    assert manager.history_table.item(0, 4).text() == "已回退"

    reverted = []
    manager.revert_requested.connect(lambda selected: reverted.extend(selected))
    manager.set_current_tab("history")
    assert manager.current_tab() == "history"
    assert not manager.options_toggle.isVisible()
    assert manager.content_stack.currentWidget() is manager.history_widget

    manager.history_table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert manager.btn_history_revert.isEnabled()
    manager.btn_history_revert.click()
    assert [entry.id for entry in reverted] == ["e1"]
    manager.close()


def test_existing_toc_dialog_selects_message_ids(qt_app):
    from tdlib_media_uploader.gui.dialogs.existing_toc_dialog import ExistingTocDialog

    dialog = ExistingTocDialog([
        {"id": 14339276800, "date": 1735000000, "title": "媒体目录"},
        {"id": 14338228224, "date": 1734990000, "title": "媒体目录"},
    ], required=1)
    assert dialog.list.count() == 2
    assert dialog.selected_ids() == [14339276800]
    dialog.close()


def test_double_click_preview_dialogs_in_title_and_toc(qt_app, tmp_path, monkeypatch):
    import tdlib_media_uploader.gui.dialogs.title_apply_dialog as apply_module
    import tdlib_media_uploader.gui.dialogs.toc_preview_dialog as toc_dialog_module
    from tdlib_media_uploader.telegram.titles import TitleExtraction, TitleGroup, TitleItem
    from tdlib_media_uploader.telegram.toc import TocExtraction, TocGroup

    prefs = UiPreferences(tmp_path / "prefs.json")
    title = TitlePage(preferences=prefs)
    group = TitleGroup(
        key="album:1", number=1, album_id=1, leader_id=101, kind="video",
        items=(TitleItem(message_id=101, content_type="messageVideo", file_name="a.mp4"),),
        original_caption="旧标题", caption="Album 1\n1. a.mp4",
    )
    title.apply_extraction(TitleExtraction(groups=(group,), scanned=1))
    assert title.entries_stack.currentWidget() is title.preview_splitter
    assert title.preview_splitter.widget(1).isHidden()

    class FakeTitleDialog:
        def __init__(self, parent=None, **kwargs):
            self.caption = "海边日落"
            self.DialogCode = apply_module.QDialog.DialogCode

        def exec(self):
            return apply_module.QDialog.DialogCode.Accepted

    monkeypatch.setattr(apply_module, "TitlePreviewDialog", FakeTitleDialog)
    import tdlib_media_uploader.gui.pages.title_editor as title_module
    monkeypatch.setattr(title_module, "TitlePreviewDialog", FakeTitleDialog)
    title.titles_tree.itemDoubleClicked.emit(title.titles_tree.topLevelItem(0), 0)
    assert "海边日落" in title.display_groups()[0].caption
    assert title.display_groups()[0].changed

    toc = TocPage(preferences=prefs)
    toc.apply_extract_result(TocExtraction(
        mode="history", grouping="album", groups=(TocGroup(
            key="album:1", title="Album 1", message_id=101, count=1,
            subtitle="1 条消息", date_text="2026-12-23 12:00", kind="video",
            size=0, for_album=False, source="m101", unit="条消息", albums=0,
            when_iso="", when_has_time=False, when_prefix="", meta_ready=True,
        ),), scanned=1,
    ))
    assert toc.preview_splitter.widget(1).isHidden()
    assert "双击" in toc.entries_tree.toolTip()
    opened = []

    class FakeTocDialog:
        def __init__(self, parent=None, **kwargs):
            opened.append(kwargs.get("text", ""))

        def exec(self):
            return toc_dialog_module.QDialog.DialogCode.Accepted

    import tdlib_media_uploader.gui.pages.toc as toc_module
    monkeypatch.setattr(toc_module, "TocPreviewDialog", FakeTocDialog)
    toc.entries_tree.itemDoubleClicked.emit(toc.entries_tree.topLevelItem(0), 0)
    assert opened and "📑 目录" in opened[0]
    title.close()
    toc.close()


def test_message_manager_compact_tab_bar_and_expanding_preview(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    manager = MessageManagerPage(
        title_page=TitlePage(preferences=prefs),
        toc_page=TocPage(preferences=prefs),
        preferences=prefs,
    )
    manager.resize(1067, 709)
    manager.show()
    qt_app.processEvents()

    # The segmented tab bar hugs its text instead of spanning the full width.
    bar_width = manager.tab_buttons["toc"].parent().width()
    assert bar_width < 500
    assert manager.tab_buttons["toc"].sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Fixed
    assert manager.content_stack.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding

    for tab in ("toc", "title", "download", "forward", "history"):
        manager.set_current_tab(tab)
        qt_app.processEvents()
        assert manager.content_stack.height() >= 200
        assert manager.content_stack.geometry().bottom() <= manager.height() + 1
    manager.close()


def test_shared_source_follows_newly_picked_plain_group(qt_app, tmp_path):
    """Picking a plain group must update the shared selector used by download/forward scans."""
    prefs = UiPreferences(tmp_path / "prefs.json")
    old = {
        "target_mode": "forum_topic", "chat_id": -1001234567005,
        "forum_topic_id": 2, "channel_chat_id": 0,
    }
    plain = {
        "target_mode": "forum_topic", "chat_id": -1001234567003,
        "forum_topic_id": 0, "channel_chat_id": 0,
    }
    prefs.save_shared_message_source(old)
    toc = TocPage(preferences=prefs)
    title = TitlePage(preferences=prefs)
    toc.set_source_target(old, {"chat_title": "临时群", "topic_name": "阿里"})
    title.set_source_target(old, {"chat_title": "临时群", "topic_name": "阿里"})
    manager = MessageManagerPage(title_page=title, toc_page=toc, preferences=prefs)
    manager.set_current_tab("download")
    assert manager.source_combo.currentData()["chat_id"] == old["chat_id"]

    toc.set_source_target(plain, {"chat_title": "示例群组", "topic_name": ""})
    qt_app.processEvents()
    assert manager.source_combo.currentData()["chat_id"] == plain["chat_id"]
    assert manager.source_combo.currentData()["forum_topic_id"] == 0
    assert "示例群组" in manager.source_name_label.text()
    assert "群组话题" not in manager.source_name_label.text()
    assert title.source_selected()["chat_id"] == plain["chat_id"]
    assert prefs.get_shared_message_source()["chat_id"] == plain["chat_id"]
    manager.close()
    title.close()
    toc.close()


def test_preview_cards_match_title_style(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    title = TitlePage(preferences=prefs)
    toc = TocPage(preferences=prefs)
    manager = MessageManagerPage(title_page=title, toc_page=toc, preferences=prefs)
    manager.resize(1120, 900)
    manager.show()
    qt_app.processEvents()
    assert isinstance(title.preview_panel, Panel)
    assert isinstance(toc.preview_panel, Panel)
    assert isinstance(manager.download_page.info_splitter.widget(0), Panel)
    assert isinstance(manager.forward_page.info_splitter.widget(0), Panel)
    assert manager.history_stack.currentWidget() is manager.history_empty
    assert manager.history_empty.parent().parent() is not None
    card = manager.history_stack.parent()
    assert isinstance(card, Panel)
    manager.close()
    title.close()
    toc.close()


def test_all_tabs_share_unified_card_spacing_and_toolbar(qt_app, tmp_path):
    """Every message-management tab must share card geometry, band and chip style."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QFrame
    from tdlib_media_uploader.gui.components.primitives import MetricTile

    prefs = UiPreferences(tmp_path / "prefs.json")
    title = TitlePage(preferences=prefs)
    toc = TocPage(preferences=prefs)
    manager = MessageManagerPage(title_page=title, toc_page=toc, preferences=prefs)
    manager.resize(1120, 960)
    manager.show()
    qt_app.processEvents()

    def pos(widget):
        return widget.mapTo(manager, QPoint(0, 0))

    def preview_and_footer(tab):
        if tab == "title":
            return title.preview_panel, title.apply_button.parentWidget()
        if tab == "toc":
            return toc.preview_panel, toc.send_button.parentWidget()
        page = {"download": manager.download_page, "forward": manager.forward_page}[tab]
        return page.info_splitter.widget(0), page.info_bar

    cards = {}
    for tab in ("title", "toc", "download", "forward", "history"):
        manager.set_current_tab(tab)
        qt_app.processEvents()
        if tab == "history":
            panel = manager.history_stack.parent()
        else:
            panel, _ = preview_and_footer(tab)
        cards[tab] = (pos(panel), panel.size())
        host = panel.parentWidget()
        while host is not None and host is not manager:
            if isinstance(host, QFrame) and host.objectName() == "surfaceCard":
                break
            host = host.parentWidget()
        assert host is not None

    origins = {cards[tab][0].y() for tab in cards}
    assert len(origins) == 1, f"preview card top mismatch: {cards}"
    assert len({cards[tab][0].x() for tab in cards}) == 1
    assert len({cards[tab][1].width() for tab in cards}) == 1

    footers = {}
    for tab in ("title", "toc", "download", "forward"):
        _, footer = preview_and_footer(tab)
        footers[tab] = (pos(footer), footer.size())
    assert len({footers[tab][0].y() for tab in footers}) == 1, footers
    assert len({footers[tab][1].height() for tab in footers}) == 1, footers

    manager.set_current_tab("title")
    qt_app.processEvents()
    assert len(title.preview_panel.findChildren(MetricTile)) == 3
    manager.set_current_tab("toc")
    qt_app.processEvents()
    assert len(toc.preview_panel.findChildren(MetricTile)) == 3
    for tab in ("download", "forward"):
        manager.set_current_tab(tab)
        qt_app.processEvents()
        page = getattr(manager, f"{tab}_page")
        assert len(page.info_splitter.widget(0).findChildren(MetricTile)) == 3
    manager.set_current_tab("history")
    qt_app.processEvents()
    assert len(manager.history_stack.parent().findChildren(MetricTile)) == 3
    manager.close()
    title.close()
    toc.close()


def test_read_buttons_use_refresh_icon_style(qt_app):
    """All feature read buttons share the blue gradient primary style with a refresh glyph."""
    title = TitlePage()
    toc = TocPage()
    manager = MessageManagerPage(title_page=title, toc_page=toc)
    manager.resize(1120, 960)
    manager.show()
    qt_app.processEvents()

    expected = get_svg_icon("refresh", 13, 13).pixmap(26, 26).toImage()
    buttons = [manager.extract_button, title.extract_button, toc.extract_button]
    manager.refresh_theme()
    qt_app.processEvents()
    for button in buttons:
        assert button.objectName() == "primaryButton"
        assert not button.icon().isNull()
        assert button.icon().pixmap(26, 26).toImage() == expected
    for tab, label in (
        ("title", "提取分组与链接"),
        ("toc", "提取分组与链接"),
        ("download", "读取媒体列表"),
        ("forward", "读取消息列表"),
    ):
        manager.set_current_tab(tab)
        qt_app.processEvents()
        assert manager.extract_button.text() == label
        assert manager.extract_button.objectName() == "primaryButton"
        assert manager.extract_button.icon().pixmap(26, 26).toImage() == expected
    manager.close()
    title.close()
    toc.close()
