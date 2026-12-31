"""Offline regression tests for Telegram discovery and target verification."""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QInputDialog, QPushButton

from conftest import task_for
from tdlib_media_uploader.gui.dialogs import target_dialog
from tdlib_media_uploader.gui.dialogs.target_picker import TargetPicker
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.targets import TargetDirectory, TargetRejected
from tdlib_media_uploader.telegram.tdlib_common import TDJsonClient, TDLibCancelled, TDLibError, TDLibSessionClosed
from tdlib_media_uploader.upload.queue import UploadTask


GROUP = -1000000000101
CHANNEL = -1000000000102
PLAIN_GROUP = -1000000000103
FORUM = {"target_mode": "forum_topic", "chat_id": GROUP, "forum_topic_id": 41}
CHANNEL_TARGET = {"target_mode": "channel", "chat_id": CHANNEL, "channel_chat_id": CHANNEL, "forum_topic_id": 0}
TOPIC = {"forum_topic_id": 41, "name": "柏林图库", "is_closed": True}
MEMBER = {"@type": "chatMemberStatusMember"}


class TelegramDirectory:
    def __init__(self):
        self.queries = []
        self.current_member = MEMBER
        self.default_permissions = {"can_send_photos": True, "can_send_videos": False}

    def request_target_info(self, query, *, cancelled=None):
        self.queries.append(query)
        method = query["@type"]
        chat_id = query.get("chat_id")
        if method in {"searchChatsOnServer", "searchChats", "getChats", "searchPublicChats"}:
            return {"chat_ids": [GROUP, CHANNEL, PLAIN_GROUP, 1000, GROUP]}
        if method == "loadChats":
            return {"@type": "ok"}
        if method == "getChat":
            if chat_id == 1000:
                return {"id": chat_id, "type": {"@type": "chatTypePrivate"}}
            return {
                "id": chat_id, "title": {GROUP: "摄影交流群", CHANNEL: "照片频道", PLAIN_GROUP: "普通超级群组"}[chat_id],
                "type": {"@type": "chatTypeSupergroup", "supergroup_id": -chat_id - 1000000000000,
                         "is_channel": chat_id == CHANNEL},
                "permissions": self.default_permissions,
            }
        if method == "getSupergroup":
            return {"is_forum": query["supergroup_id"] == 101, "status": MEMBER}
        if method == "getMe":
            return {"id": 29}
        if method == "getChatMember":
            return {"status": self.current_member}
        if method == "getForumTopics":
            if query["offset_forum_topic_id"]:
                return {"topics": [{"info": TOPIC}]}
            return {
                "topics": [{"info": {"forum_topic_id": 40, "name": "柏林讨论"}}],
                "next_offset_date": 300, "next_offset_message_id": 500, "next_offset_forum_topic_id": 40,
            }
        if method == "getForumTopic":
            if query["forum_topic_id"] != 41:
                raise TDLibError(400, "TOPIC_DELETED")
            return {"info": TOPIC}
        raise AssertionError(f"Unexpected {method} request")


def test_permission_check_uses_current_member_and_exact_media_kinds():
    client = TelegramDirectory()
    directory = TargetDirectory(client.request_target_info)
    result = directory.check(FORUM, {"image"})
    assert result.verified and result.topic_name == TOPIC["name"]
    # Closing the topic alone does not reject the target.
    assert TOPIC["is_closed"]
    with pytest.raises(TargetRejected, match="不能在此群组发送视频"):
        directory.check(FORUM, {"image", "video"})
    client.current_member = {
        "@type": "chatMemberStatusRestricted", "is_member": True,
        "permissions": {"can_send_photos": False, "can_send_videos": True},
    }
    with pytest.raises(TargetRejected, match="不能在此群组发送图片"):
        directory.check(FORUM, {"image"})
    assert directory.check(FORUM, {"video"}).verified
    with pytest.raises(TargetRejected, match="话题 42"):
        directory.check({**FORUM, "forum_topic_id": 42}, {"image"})


def test_channel_post_permission_and_unknown_member():
    client = TelegramDirectory()
    directory = TargetDirectory(client.request_target_info)
    target = {"target_mode": "channel", "channel_chat_id": CHANNEL}
    with pytest.raises(TargetRejected, match="频道发帖"):
        directory.check(target, {"image"})
    client.current_member = {"@type": "chatMemberStatusAdministrator", "rights": {"can_post_messages": True}}
    assert directory.check(target, {"image", "video"}).verified
    client.current_member["rights"] = {}
    assert not directory.check(target, {"image", "video"}).verified
    assert {q["@type"] for q in client.queries} <= {"getMe", "getChatMember", "getChat", "getSupergroup"}

    client.ensure_target_chat = lambda chat_id: client.request_target_info({"@type": "getChat", "chat_id": chat_id})
    client.ui = SimpleNamespace(target=lambda *_: None)
    with pytest.raises(TargetRejected, match="无法确认当前账号"):
        TDJsonClient.validate_target(client, target=target, media_kinds={"image", "video"})


def test_qt_picker_finds_closed_topic_on_next_page_and_reuses_it_offline(qt_app, pump, tmp_path):
    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    prefs = UiPreferences(tmp_path / "ui.json")
    picker = TargetPicker(session, SimpleNamespace(), prefs, lambda: False)
    pump(lambda: picker._worker is None)
    picker.query.setText("摄影")
    picker._search()
    pump(lambda: picker._worker is None)
    assert picker.results.count() == 1
    assert f"Chat ID {GROUP}" in picker.results.item(0).text()
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    picker.query.setText("柏林")
    picker._search()
    pump(lambda: picker._worker is None)
    picker.more.click()
    pump(lambda: picker._worker is None)
    topic_requests = [q for q in client.queries if q["@type"] == "getForumTopics"]
    assert topic_requests[-1]["query"] == "柏林"
    assert topic_requests[-1]["offset_forum_topic_id"] == 40
    assert topic_requests[-1]["chat_id"] == GROUP
    picker.results.setCurrentRow(1)
    assert "已关闭" in picker.results.currentItem().text()
    picker.choose.click()
    target, names = picker.selection
    assert picker.result() == QDialog.DialogCode.Accepted
    assert target["chat_id"] == GROUP and target["forum_topic_id"] == 41

    prefs.save_target_label(target, **names)
    prefs.remember_target(target)
    prefs.remember_target(CHANNEL_TARGET)
    offline = TargetPicker(SimpleNamespace(target_client=lambda _: None), None,
                           UiPreferences(prefs.path), lambda: False)
    assert offline.results.count() == 1
    offline.results.setCurrentRow(0)
    assert offline.results.currentItem().data(Qt.ItemDataRole.UserRole)[0] == target
    offline.choose.click()
    assert offline.selection == (target, names)


def test_channel_picker_filters_online_results_and_cached_targets(qt_app, pump, tmp_path):
    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    prefs = UiPreferences(tmp_path / "ui.json")
    prefs.set_group_pinned(GROUP, "摄影交流群", pinned=True)
    prefs.remember_target(CHANNEL_TARGET)
    prefs.remember_target(FORUM)

    picker = TargetPicker(session, None, prefs, lambda: False, target_mode="channel")
    pump(lambda: picker._worker is None)
    assert picker.results.count() == 1
    assert f"照片频道  ·  频道  ·  Chat ID {CHANNEL}" == picker.results.item(0).text()
    assert picker.pinned.isHidden() and picker.create_topic.isHidden()
    picker.query.setText("照片")
    picker.search.click()
    pump(lambda: picker._worker is None)
    assert picker.results.count() == 1
    assert any(q.get("query") == "照片" for q in client.queries)
    assert not any(q["@type"] in {"getSupergroup", "getForumTopics"} for q in client.queries)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    assert picker.result() == QDialog.DialogCode.Accepted
    assert picker.selection[0] == CHANNEL_TARGET

    offline = TargetPicker(SimpleNamespace(target_client=lambda _: None), None,
                           UiPreferences(prefs.path), lambda: False, target_mode="channel")
    assert offline.results.count() == 1
    assert offline.results.item(0).data(Qt.ItemDataRole.UserRole)[0] == CHANNEL_TARGET


def test_target_dialog_uses_selected_mode_and_fills_its_ids(qt_app, tmp_path, monkeypatch):
    class Picker:
        def __init__(self, *_args, target_mode):
            targets = {"channel": CHANNEL_TARGET, "forum_topic": FORUM}
            modes.append(target_mode)
            self.selection = targets[target_mode], {}

        def exec(self):
            return QDialog.DialogCode.Accepted

        def deleteLater(self):
            pass

    modes = []
    monkeypatch.setattr(target_dialog, "TargetPicker", Picker)
    dialog = target_dialog.TargetDialog(session=object(), preferences=UiPreferences(tmp_path / "ui.json"))
    for mode, button_text in (("channel", "查找频道…"), ("forum_topic", "查找群组和话题…")):
        dialog.target_mode.setCurrentIndex(dialog.target_mode.findData(mode))
        pick = next(button for button in dialog.findChildren(QPushButton) if button.text() == button_text)
        pick.click()
        assert dialog.target_mode.currentData() == mode

    assert modes == ["channel", "forum_topic"]
    assert dialog.channel_chat_id.text() == str(CHANNEL)
    assert dialog.chat_id.text() == str(GROUP)
    assert dialog.topic_id.text() == "41"


def test_qt_picker_back_restores_chat_search_without_another_request(qt_app, pump, tmp_path):
    client = TelegramDirectory()
    queries = client.queries
    session = SimpleNamespace(target_client=lambda _: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    picker.query.setText("摄影")
    picker.search.click()
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    picker.query.setText("柏林")
    picker.search.click()
    pump(lambda: picker._worker is None)
    request_count = len(client.queries)
    client = None

    picker.back.click()

    assert picker._worker is None
    assert picker.query.text() == "摄影"
    assert picker.results.count() == 1
    assert "摄影交流群" in picker.results.currentItem().text()
    assert picker.back.isHidden() and picker.more.isHidden()
    assert len(queries) == request_count


def test_qt_picker_can_go_back_during_topic_search(qt_app, pump, tmp_path):
    class DelayedTopics(TelegramDirectory):
        def request_target_info(self, query, *, cancelled=None):
            if query["@type"] == "getForumTopics" and query["query"] == "柏林":
                searching.set()
                assert release.wait(5)
                cancellation_observed.append(cancelled())
            return super().request_target_info(query, cancelled=cancelled)

    searching = Event()
    release = Event()
    cancellation_observed = []
    client = DelayedTopics()
    session = SimpleNamespace(target_client=lambda _: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    picker.query.setText("柏林")
    picker.search.click()
    try:
        pump(searching.is_set)
        assert picker.back.isEnabled()
        picker.back.click()
        assert picker.results.count() == 1
    finally:
        release.set()
        pump(lambda: picker._worker is None)

    assert cancellation_observed == [True]
    assert picker.results.count() == 1
    assert picker.query.text() == ""
    assert picker.more.isHidden()
    assert "选择话题" in picker.status.text()


@pytest.mark.parametrize("from_topics", [False, True])
def test_qt_picker_all_chats_clears_search_and_reloads_both_lists(qt_app, pump, tmp_path, from_topics):
    class FilteredChats(TelegramDirectory):
        def request_target_info(self, query, *, cancelled=None):
            reply = super().request_target_info(query, cancelled=cancelled)
            if query["@type"] == "searchChatsOnServer":
                return {"chat_ids": [GROUP]}
            return reply

    client = FilteredChats()
    session = SimpleNamespace(target_client=lambda _: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    picker.query.setText("摄影")
    picker.search.click()
    pump(lambda: picker._worker is None)
    assert picker.results.count() == 1
    if from_topics:
        picker.results.setCurrentRow(0)
        picker.choose.click()
        pump(lambda: picker._worker is None)
        picker.query.setText("柏林")
        picker.search.click()
        pump(lambda: picker._worker is None)
    request_count = len(client.queries)

    picker.all_chats.click()
    pump(lambda: picker._worker is None)

    assert picker.query.text() == ""
    assert picker.results.count() == 1
    assert "摄影交流群" in picker.results.item(0).text()
    assert picker.back.isHidden() and picker.more.isHidden()
    assert [query["chat_list"]["@type"] for query in client.queries[request_count:]
            if query["@type"] == "getChats"] == ["chatListMain", "chatListArchive"]


def test_create_topic_uses_one_request_and_checks_identity():
    replies = iter([
        {"@type": "forumTopicInfo", "chat_id": GROUP, "forum_topic_id": 45, "name": "新相册"},
        {"@type": "forumTopicInfo", "chat_id": CHANNEL, "forum_topic_id": 45, "name": "新相册"},
    ])
    requests = []

    def request(query, **options):
        requests.append((query, options))
        return next(replies)

    client = SimpleNamespace(_request_once=request, _target_session_unavailable=lambda: False)
    with pytest.raises(ValueError, match="1 到 128"):
        TDJsonClient.create_forum_topic(client, GROUP, "    ")
    with pytest.raises(ValueError, match="1 到 128"):
        TDJsonClient.create_forum_topic(client, GROUP, "图" * 129)
    assert not requests

    assert TDJsonClient.create_forum_topic(client, GROUP, "  新相册  ") == (45, "新相册")
    (query, options), = requests
    assert query == {
        "@type": "createForumTopic", "chat_id": GROUP, "name": "新相册", "is_name_implicit": False,
        "icon": {"@type": "forumTopicIcon", "color": 0x6FB9F0, "custom_emoji_id": "0"},
    }
    assert options["use_upload_stop"] is False
    with pytest.raises(RuntimeError, match="无法确认话题是否已创建"):
        TDJsonClient.create_forum_topic(client, GROUP, "新相册")


@pytest.mark.parametrize(("error", "message"), [
    (TDLibError(400, "Not enough rights to create a topic"), "没有权限"),
    (TimeoutError(), "无法确认话题是否已创建"),
    (TDLibCancelled(), "无法确认话题是否已创建"),
    (TDLibSessionClosed(submitted=True), "无法确认话题是否已创建"),
    (TDLibSessionClosed(submitted=False), "会话当前不可用"),
    (TDLibError(429, "Too Many Requests: retry after 10"), "未能创建话题"),
])
def test_create_topic_reports_error_without_retry(error, message):
    requests = []

    def request(query, **_options):
        requests.append(query)
        raise error

    client = SimpleNamespace(_request_once=request, _target_session_unavailable=lambda: False)
    with pytest.raises(RuntimeError, match=message):
        TDJsonClient.create_forum_topic(client, GROUP, "新相册")
    assert len(requests) == 1


def test_qt_picker_creates_and_selects_topic(qt_app, pump, tmp_path, monkeypatch):
    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    requests = []

    def create(chat_id, name):
        requests.append((chat_id, name))
        return 45, name

    client.create_forum_topic = create
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    assert picker.create_topic.isHidden()
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    assert not picker.create_topic.isHidden()
    assert picker.create_topic.isEnabled()

    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("放弃的标题", False))
    picker.create_topic.click()
    assert requests == []
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("新相册", True))
    picker.create_topic.click()
    assert not picker.create_topic.isEnabled()
    assert not picker.back.isEnabled() and not picker.all_chats.isEnabled()
    picker.reject()
    pump(lambda: picker._worker is None)
    assert picker.result() == QDialog.DialogCode.Accepted
    assert requests == [(GROUP, "新相册")]
    target, names = picker.selection
    assert (target["chat_id"], target["forum_topic_id"]) == (GROUP, 45)
    assert names == {"chat_title": "摄影交流群", "topic_name": "新相册"}


def test_pinned_group_opens_on_restart_and_creates_a_topic_directly(qt_app, pump, tmp_path, monkeypatch):
    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    prefs_path = tmp_path / "ui.json"
    prefs = UiPreferences(prefs_path)
    picker = TargetPicker(session, None, prefs, lambda: False)
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    assert picker.pin_group.text() == "固定此群组"
    picker.pin_group.click()
    assert UiPreferences(prefs_path).pinned_groups == {GROUP: "摄影交流群"}
    picker.pinned.click()
    assert picker.choose.text() == "打开话题列表"

    client.queries.clear()
    reopened = TargetPicker(session, None, UiPreferences(prefs_path), lambda: False)
    assert reopened.results.count() == 1
    assert "摄影交流群" in reopened.results.currentItem().text()
    assert reopened.create_topic.isEnabled()
    assert client.queries == []

    reopened.query.setText("摄影")
    reopened.query.returnPressed.emit()
    assert not client.queries and reopened.results.currentRow() == 0
    reopened.choose.click()
    pump(lambda: reopened._worker is None)
    assert client.queries[-1]["@type"] == "getForumTopics"
    assert client.queries[-1]["chat_id"] == GROUP
    reopened.back.click()
    assert reopened.query.text() == "摄影"
    assert reopened.results.count() == 1
    assert reopened.choose.text() == "打开话题列表"

    client.queries.clear()
    requests = []

    def create(chat_id, name):
        requests.append((chat_id, name))
        return 45, name

    client.create_forum_topic = create
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("新相册", True))
    reopened.create_topic.click()
    pump(lambda: reopened._worker is None)
    assert requests == [(GROUP, "新相册")]
    assert client.queries == []
    assert reopened.result() == QDialog.DialogCode.Accepted
    target, _ = reopened.selection
    assert (target["chat_id"], target["forum_topic_id"]) == (GROUP, 45)

    offline = TargetPicker(SimpleNamespace(target_client=lambda _: None), None,
                           UiPreferences(prefs_path), lambda: False)
    assert not offline.create_topic.isEnabled()
    assert offline.pin_group.text() == "取消固定"
    offline.pin_group.click()
    assert offline.results.count() == 0
    assert UiPreferences(prefs_path).pinned_groups == {}


def test_legacy_task_records_wait_for_validation_without_changing_their_digest(tmp_path):
    task = task_for(tmp_path / "source", target=FORUM)
    raw = task.to_record()
    del raw["target_verified"]
    assert UploadTask.from_record(raw) == task
    verified = replace(task, target_verified=True)
    assert verified.manifest_digest == task.manifest_digest
    assert UploadTask.from_record(verified.to_record()) == verified


def test_channel_mode_does_not_copy_channel_into_blank_group(qt_app, monkeypatch):
    from tdlib_media_uploader.gui.components import telegram_target_editor as editor

    monkeypatch.setattr(editor, "_target_for", lambda _: {**CHANNEL_TARGET, "group_chat_id": 0})
    form = editor.TelegramTargetEditor()
    form.target_mode.setCurrentIndex(form.target_mode.findData("forum_topic"))
    assert not form.chat_id.text()
    assert form.channel_chat_id.text() == str(CHANNEL)


def test_editing_channel_query_cannot_commit_previous_search(qt_app, tmp_path, pump):
    session = SimpleNamespace(target_client=lambda _: TelegramDirectory())
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "prefs.json"), lambda: False,
                          target_mode="channel")
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.query.setText("另一个频道")
    assert not picker.choose.isEnabled()
    picker._select()
    assert picker.selection is None
    picker.search.click()
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    assert picker.selection[0] == CHANNEL_TARGET


def test_channel_lookup_by_exact_id_never_offers_forums():
    client = TelegramDirectory()
    directory = TargetDirectory(client.request_target_info)
    assert directory.chats(str(CHANNEL), target_mode="channel") == [(CHANNEL, "照片频道")]
    assert directory.chats(str(GROUP), target_mode="channel") == []
    assert [query["@type"] for query in client.queries] == ["getChat", "getChat"]


def test_topic_actions_fit_narrow_picker_without_hiding_confirmation(qt_app, tmp_path, pump):
    from tdlib_media_uploader.gui.theme import initialize_theme

    prefs = UiPreferences(tmp_path / "prefs.json")
    initialize_theme(qt_app, prefs)
    session = SimpleNamespace(target_client=lambda _: TelegramDirectory())
    picker = TargetPicker(session, None, prefs, lambda: False)
    picker.show()
    pump(lambda: picker._worker is None)
    picker.results.setCurrentRow(0)
    picker.choose.click()
    pump(lambda: picker._worker is None)
    picker.resize(480, 420)
    qt_app.processEvents()
    buttons = (picker.more, picker.create_topic, picker.pin_group, picker.choose, picker.cancel)
    bounds = []
    for button in buttons:
        assert button.isVisible()
        rect = button.rect().translated(button.mapTo(picker, button.rect().topLeft()))
        assert picker.rect().contains(rect)
        assert not any(rect.intersects(other) for other in bounds)
        bounds.append(rect)
    picker.close()


def test_recent_target_preview_disambiguates_names_and_only_saves_active_ids(qt_app, tmp_path, monkeypatch):
    from tdlib_media_uploader.gui.components import telegram_target_editor as editor

    prefs = UiPreferences(tmp_path / "prefs.json")
    other = {**CHANNEL_TARGET, "chat_id": CHANNEL - 1, "channel_chat_id": CHANNEL - 1}
    for target in (CHANNEL_TARGET, other, FORUM):
        prefs.remember_target(target)
        prefs.save_target_label(target, chat_title="作品集", topic_name="柏林" if target == FORUM else "")
    monkeypatch.setattr(editor, "_target_for", lambda _: FORUM)
    writes = []
    monkeypatch.setattr(target_dialog, "_write_config_values", writes.append)
    dialog = target_dialog.TargetDialog("image", preferences=prefs)
    assert dialog.recent.currentRow() == 0
    dialog.manual.click()
    dialog.topic_id.setText("invalid")
    assert not dialog.save_button.isEnabled()
    dialog.manual.click()
    for row, expected in ((1, CHANNEL - 1), (2, CHANNEL)):
        dialog.recent.setCurrentRow(row)
        assert dialog.target_mode.currentData() == "channel"
        assert dialog.preview_name.text() == "频道 · 作品集"
        assert dialog.preview_ids.text() == f"Chat ID {expected}"
        assert dialog.save_button.isEnabled()
    assert writes == [] and prefs.recent_targets[0]["chat_id"] == GROUP
    dialog.save_button.click()
    assert writes == [{("telegram.image", "target_mode"): "channel", ("telegram.image", "channel_chat_id"): CHANNEL}]
    assert UiPreferences(prefs.path).recent_targets[0] == CHANNEL_TARGET


def test_direct_channel_lookup_can_be_cancelled_and_manual_edits_drop_stale_names(qt_app, tmp_path, monkeypatch):
    from tdlib_media_uploader.gui.components import telegram_target_editor as editor

    prefs = UiPreferences(tmp_path / "prefs.json")
    monkeypatch.setattr(editor, "_target_for", lambda _: FORUM)
    writes = []
    monkeypatch.setattr(target_dialog, "_write_config_values", writes.append)
    responses = iter([QDialog.DialogCode.Rejected, QDialog.DialogCode.Accepted])

    def make_picker(*args, target_mode):
        assert target_mode == "channel"
        return SimpleNamespace(exec=lambda: next(responses), deleteLater=lambda: None,
                               selection=(CHANNEL_TARGET, {"chat_title": "照片频道"}))

    monkeypatch.setattr(target_dialog, "TargetPicker", make_picker)
    dialog = target_dialog.TargetDialog(session=object(), preferences=prefs)
    button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "查找频道…")
    button.click()
    assert dialog.target_mode.currentData() == "forum_topic"
    assert str(GROUP) in dialog.preview_ids.text()
    button.click()
    assert dialog.target_mode.currentData() == "channel"
    assert "照片频道" in dialog.preview_name.text()
    dialog.channel_chat_id.setText(str(CHANNEL - 1))
    assert "照片频道" not in dialog.preview_name.text()
    dialog.reject()
    assert not writes and not prefs.recent_targets and not prefs.get_target_label(CHANNEL_TARGET)


def test_same_channel_can_refresh_name_without_rewriting_config(qt_app, tmp_path, monkeypatch):
    from tdlib_media_uploader.gui.components import telegram_target_editor as editor

    monkeypatch.setattr(editor, "_target_for", lambda _: CHANNEL_TARGET)
    prefs = UiPreferences(tmp_path / "prefs.json")
    monkeypatch.setattr(target_dialog, "_write_config_values", lambda _: pytest.fail("unexpected config write"))
    dialog = target_dialog.TargetDialog(session=object(), preferences=prefs)
    monkeypatch.setattr(target_dialog, "TargetPicker", lambda *a, **k: SimpleNamespace(
        exec=lambda: QDialog.DialogCode.Accepted, deleteLater=lambda: None,
        selection=(CHANNEL_TARGET, {"chat_title": "新名称"})))
    dialog._pick("channel")
    assert not prefs.get_target_label(CHANNEL_TARGET)
    dialog.save_button.click()
    assert prefs.get_target_label(CHANNEL_TARGET)["chat_title"] == "新名称"


def test_offline_filter_cannot_accept_hidden_recent_target(qt_app, tmp_path):
    prefs = UiPreferences(tmp_path / "prefs.json")
    prefs.remember_target(CHANNEL_TARGET)
    prefs.save_target_label(CHANNEL_TARGET, chat_title="照片频道")
    picker = TargetPicker(SimpleNamespace(target_client=lambda _: None), None, prefs, lambda: False,
                          target_mode="channel")
    picker.results.setCurrentRow(0)
    picker.query.setText("不匹配")
    assert picker.results.item(0).isHidden()
    assert not picker.choose.isEnabled()
    picker._select()
    assert picker.selection is None
    picker.query.setText(str(CHANNEL))
    assert not picker.results.item(0).isHidden()
    picker.results.setCurrentRow(0)
    picker.choose.click()
    assert picker.selection[0] == CHANNEL_TARGET


def test_switch_to_channel_preserves_inactive_group_and_other_media_on_disk(qt_app, tmp_path, monkeypatch):
    import tomllib

    from tdlib_media_uploader.gui import config_service
    from tdlib_media_uploader.gui.components import telegram_target_editor as editor

    path = tmp_path / "config.toml"
    path.write_text(
        f'[telegram.video]\ntarget_mode = "forum_topic"\nchat_id = {GROUP}\nforum_topic_id = 41\n'
        '[telegram.image]\ntarget_mode = "channel"\nchannel_chat_id = -1001234567890\n',
        encoding="utf-8",
    )
    before = tomllib.loads(path.read_text(encoding="utf-8"))["telegram"]
    monkeypatch.setattr(config_service, "CONFIG_PATH", path)
    monkeypatch.setattr(config_service, "reload_config", lambda: "")
    monkeypatch.setattr(editor, "_target_for", lambda _: FORUM)
    prefs = UiPreferences(tmp_path / "ui.json")
    prefs.remember_target(CHANNEL_TARGET)
    dialog = target_dialog.TargetDialog("video", preferences=prefs)
    dialog.recent.setCurrentRow(0)
    dialog.save_button.click()
    after = tomllib.loads(path.read_text(encoding="utf-8"))["telegram"]
    assert after == {**before, "video": {**before["video"], "target_mode": "channel", "channel_chat_id": CHANNEL}}


def test_target_directory_resolves_missing_chat_and_public_username():
    class FallbackDirectory(TelegramDirectory):
        def request_target_info(self, query, *, cancelled=None):
            method = query["@type"]
            if method == "getChat" and query["chat_id"] == -1009999999999:
                raise TDLibError(404, "Chat not found")
            if method == "createSupergroupChat" and query["supergroup_id"] == 9999999999:
                return {"id": -1009999999999, "title": "未订阅频道",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": 9999999999,
                                 "is_channel": True}}
            if method == "searchPublicChat":
                if query["username"] != "my_channel":
                    raise TDLibError(404, "Username not found")
                return {"id": CHANNEL, "title": "公开频道",
                        "type": {"@type": "chatTypeSupergroup",
                                 "supergroup_id": -CHANNEL - 1000000000000, "is_channel": True}}
            if method in {"searchChatsOnServer", "searchChats"} and query["query"] in {"only_local", "my_channel"}:
                return {"chat_ids": [CHANNEL] if query["query"] == "only_local" else []}
            return super().request_target_info(query, cancelled=cancelled)

    client = FallbackDirectory()
    directory = TargetDirectory(client.request_target_info)
    assert directory.resolve("-1009999999999", target_mode="channel") == [(-1009999999999, "未订阅频道")]
    assert directory.resolve("@my_channel", target_mode="channel") == [(CHANNEL, "公开频道")]
    assert directory.resolve("https://t.me/my_channel", target_mode="channel") == [(CHANNEL, "公开频道")]
    assert directory.chats("only_local", target_mode="channel") == [(CHANNEL, "照片频道")]
    assert directory.chats("my_channel", target_mode="channel") == [(CHANNEL, "公开频道")]
    assert directory.resolve("https://t.me/c/102/45", target_mode="channel") == [(CHANNEL, "照片频道")]
    with pytest.raises(ValueError, match="负数 Chat ID"):
        directory.resolve("无效 输入", target_mode="channel")


def test_chats_query_merges_public_directory_and_deduplicates():
    public = -1000000000202

    class PublicDirectory(TelegramDirectory):
        def request_target_info(self, query, *, cancelled=None):
            method = query["@type"]
            if method == "searchPublicChats":
                self.queries.append(query)
                return {"chat_ids": [public, CHANNEL]} if query["query"] == "风景" else {"chat_ids": []}
            if method == "searchChatsOnServer":
                assert query["limit"] == 100
                return {"chat_ids": [CHANNEL]}
            if method == "searchChats":
                return {"chat_ids": [CHANNEL]}
            if method in {"loadChats", "getChats"}:
                assert query["limit"] == 100
            if method == "getChat" and query["chat_id"] == public:
                self.queries.append(query)
                return {"id": public, "title": "风景公开频道",
                        "type": {"@type": "chatTypeSupergroup", "supergroup_id": -public - 1000000000000,
                                 "is_channel": True}}
            if method == "getSupergroup" and query["supergroup_id"] == -public - 1000000000000:
                return {"is_forum": True, "status": MEMBER}
            return super().request_target_info(query, cancelled=cancelled)

    client = PublicDirectory()
    directory = TargetDirectory(client.request_target_info)
    assert directory.chats("风景", target_mode="channel") == [
        (CHANNEL, "照片频道"), (public, "风景公开频道"),
    ]
    get_ids = [q["chat_id"] for q in client.queries if q["@type"] == "getChat"]
    assert get_ids == [CHANNEL, public]
    client.queries.clear()
    # Public channels are still filtered out of forum_topic mode, but the public
    # directory is queried so public discussion groups would be discovered.
    assert directory.chats("风景", target_mode="forum_topic") == []
    assert any(q["@type"] == "searchPublicChats" for q in client.queries)


def test_public_directory_errors_do_not_break_local_search():
    class PublicFails(TelegramDirectory):
        def request_target_info(self, query, *, cancelled=None):
            if query["@type"] == "searchPublicChats":
                raise TDLibError(404, "Unsupported")
            return super().request_target_info(query, cancelled=cancelled)

    client = PublicFails()
    directory = TargetDirectory(client.request_target_info)
    assert (CHANNEL, "照片频道") in directory.chats("照片", target_mode="channel")

    class PublicThrottled(PublicFails):
        def request_target_info(self, query, *, cancelled=None):
            if query["@type"] == "searchPublicChats":
                raise TDLibError(429, "Too Many Requests: retry after 5")
            return super().request_target_info(query, cancelled=cancelled)

    with pytest.raises(TDLibError) as exc:
        TargetDirectory(PublicThrottled().request_target_info).chats("照片", target_mode="channel")
    assert exc.value.code == 429


def test_qt_picker_manual_channel_id_online_and_offline(qt_app, pump, tmp_path, monkeypatch):
    from tdlib_media_uploader.core.identity import canonical_target

    answers = iter([(str(CHANNEL), True), ("-1005555555555", True), ("不是 ID", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args: next(answers))

    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False,
                          target_mode="channel")
    pump(lambda: picker._worker is None)
    picker.manual_id.click()
    pump(lambda: picker._worker is None)
    assert picker.result() == QDialog.DialogCode.Accepted
    assert picker.selection == (
        CHANNEL_TARGET, {"chat_title": "照片频道", "topic_name": ""},
    )

    offline = TargetPicker(SimpleNamespace(target_client=lambda _: None), None,
                           UiPreferences(tmp_path / "ui.json"), lambda: False,
                           target_mode="channel")
    offline.manual_id.click()
    assert offline.result() == QDialog.DialogCode.Accepted
    assert offline.selection[0] == canonical_target(
        {"target_mode": "channel", "channel_chat_id": -1005555555555}
    )
    assert offline.selection[1]["chat_title"] == "-1005555555555"

    assert picker._parse_manual_id("https://t.me/c/102/45") == (str(CHANNEL), 0, False)
    picker.selection = None
    picker.manual_id.click()
    assert picker.selection is None
    assert "ID 格式无效" in picker.status.text()


def test_qt_picker_manual_forum_topic_id_and_chat_resolution(qt_app, pump, tmp_path, monkeypatch):
    from tdlib_media_uploader.core.identity import canonical_target

    answers = iter([(f"{GROUP}:41", True), (str(GROUP), True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args: next(answers))

    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    picker.manual_id.click()
    pump(lambda: picker._worker is None)
    assert picker.result() == QDialog.DialogCode.Accepted
    assert picker.selection == (
        canonical_target(FORUM), {"chat_title": "摄影交流群", "topic_name": ""},
    )

    picker2 = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker2._worker is None)
    picker2.manual_id.click()
    pump(lambda: picker2._worker is None)
    assert picker2.selection is None
    assert picker2._chat == (GROUP, "摄影交流群")
    assert picker2.results.count() == 1


def test_directory_resolve_topic_exact_id():
    directory = TargetDirectory(TelegramDirectory().request_target_info)
    assert directory.resolve_topic(GROUP, 41) == (GROUP, "摄影交流群", 41, TOPIC["name"])
    with pytest.raises(TargetRejected, match="未开启话题"):
        directory.resolve_topic(PLAIN_GROUP, 41)
    with pytest.raises(TargetRejected, match="是频道"):
        directory.resolve_topic(CHANNEL, 41)
    with pytest.raises(TargetRejected, match="话题 42"):
        directory.resolve_topic(GROUP, 42)


def test_qt_picker_search_box_accepts_chat_and_topic_id(qt_app, pump, tmp_path):
    from tdlib_media_uploader.core.identity import canonical_target
    from tdlib_media_uploader.gui.components.telegram_target_editor import TelegramTargetEditor

    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False)
    pump(lambda: picker._worker is None)
    picker.query.setText(f"{GROUP}:41")
    picker.search.click()
    pump(lambda: picker._worker is None)
    assert picker.result() == QDialog.DialogCode.Accepted
    assert picker.selection == (
        canonical_target(FORUM), {"chat_title": "摄影交流群", "topic_name": TOPIC["name"]},
    )

    editor = TelegramTargetEditor()
    editor.chat_id.setText(f"{GROUP}：41")
    assert editor.validate() == (True, "")
    assert editor.chat_id.text() == str(GROUP)
    assert editor.topic_id.text() == "41"


def test_plain_supergroup_source_discovery_and_verification():
    from tdlib_media_uploader.core.identity import validate_send_target, validate_source_target

    directory = TargetDirectory(TelegramDirectory().request_target_info)
    assert directory.chats_with_kind(str(PLAIN_GROUP), target_mode="forum_topic") == []
    assert directory.chats_with_kind(
        str(PLAIN_GROUP), target_mode="forum_topic", allow_plain_group=True,
    ) == [(PLAIN_GROUP, "普通超级群组", False)]
    assert directory.resolve_with_kind(
        str(PLAIN_GROUP), target_mode="forum_topic", allow_plain_group=True,
    ) == [(PLAIN_GROUP, "普通超级群组", False)]
    assert directory.chats_with_kind(
        str(GROUP), target_mode="forum_topic", allow_plain_group=True,
    ) == [(GROUP, "摄影交流群", True)]

    plain = {"target_mode": "forum_topic", "chat_id": PLAIN_GROUP, "forum_topic_id": 0}
    assert validate_source_target(plain)["forum_topic_id"] == 0
    with pytest.raises(ValueError, match="必须填写大于零"):
        validate_send_target(plain)
    chat, names = directory.verify_source(plain)
    assert chat["id"] == PLAIN_GROUP and names == {"chat_title": "普通超级群组", "topic_name": ""}
    with pytest.raises(TargetRejected, match="已启用话题"):
        directory.verify_source({"target_mode": "forum_topic", "chat_id": GROUP, "forum_topic_id": 0})
    with pytest.raises(TargetRejected, match="未启用话题"):
        directory.verify_source({**plain, "forum_topic_id": 41})


def test_qt_picker_and_dialog_allow_plain_group_source(qt_app, pump, tmp_path, monkeypatch):
    from tdlib_media_uploader.core.identity import canonical_target

    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _config: client)
    picker = TargetPicker(
        session, None, UiPreferences(tmp_path / "ui.json"), lambda: False,
        allow_plain_group=True,
    )
    pump(lambda: picker._worker is None)
    picker.query.setText(str(PLAIN_GROUP))
    picker.search.click()
    pump(lambda: picker._worker is None)
    assert picker.results.count() == 1
    assert "普通超级群组" in picker.results.item(0).text()
    picker.results.setCurrentRow(0)
    picker.choose.click()
    assert picker.selection == (
        canonical_target({"target_mode": "forum_topic", "chat_id": PLAIN_GROUP, "forum_topic_id": 0}),
        {"chat_title": "普通超级群组", "topic_name": ""},
    )

    answers = iter([(str(PLAIN_GROUP), True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args: next(answers))
    manual = TargetPicker(
        session, None, UiPreferences(tmp_path / "ui.json"), lambda: False,
        allow_plain_group=True,
    )
    pump(lambda: manual._worker is None)
    manual.manual_id.click()
    pump(lambda: manual._worker is None)
    assert manual.selection[0] == picker.selection[0]

    prefs = UiPreferences(tmp_path / "prefs.json")
    offline_session = SimpleNamespace(target_client=lambda _config: None)
    source_dialog = target_dialog.TargetDialog(
        session=offline_session, preferences=prefs, source_mode=True,
    )
    assert source_dialog.target_editor.allow_plain_group is True
    source_dialog.target_mode.setCurrentIndex(source_dialog.target_mode.findData("forum_topic"))
    source_dialog.chat_id.setText(str(PLAIN_GROUP))
    source_dialog.topic_id.clear()
    assert source_dialog.target_editor.validate(active_only=True) == (True, "")

    upload_dialog = target_dialog.TargetDialog(session=object(), preferences=prefs)
    assert upload_dialog.target_editor.allow_plain_group is False
    upload_dialog.chat_id.setText(str(PLAIN_GROUP))
    upload_dialog.topic_id.clear()
    assert upload_dialog.target_editor.validate(active_only=True)[0] is False


def test_mixed_target_mode_allows_channel_group_and_topic_destinations(qt_app, pump, tmp_path):
    from tdlib_media_uploader.core.identity import canonical_target

    client = TelegramDirectory()
    directory = TargetDirectory(client.request_target_info)
    mixed = directory.mixed_chats("")
    assert (CHANNEL, "照片频道", False, True) in mixed
    assert (GROUP, "摄影交流群", True, False) in mixed
    assert (PLAIN_GROUP, "普通超级群组", False, False) in mixed
    assert directory.resolve_mixed(str(CHANNEL)) == [(CHANNEL, "照片频道", False, True)]
    assert directory.resolve_mixed(str(PLAIN_GROUP)) == [(PLAIN_GROUP, "普通超级群组", False, False)]

    session = SimpleNamespace(target_client=lambda _config: client)
    prefs = UiPreferences(tmp_path / "ui_all.json")

    # A channel source can forward to a channel.
    picker = TargetPicker(session, None, prefs, lambda: False, target_mode="all")
    pump(lambda: picker._worker is None)
    def select_named(dialog, name):
        rows = [i for i in range(dialog.results.count()) if name in dialog.results.item(i).text()]
        assert rows, f"{name} not found in {[dialog.results.item(i).text() for i in range(dialog.results.count())]}"
        dialog.results.setCurrentRow(rows[0])

    picker.query.setText("照片")
    picker.search.click()
    pump(lambda: picker._worker is None)
    select_named(picker, "照片频道")
    assert picker.choose.text() == "使用此频道"
    picker.choose.click()
    assert picker.selection == (
        canonical_target(CHANNEL_TARGET),
        {"chat_title": "照片频道", "topic_name": ""},
    )

    # A channel source can also forward to a plain group.
    plain = TargetPicker(session, None, prefs, lambda: False, target_mode="all")
    pump(lambda: plain._worker is None)
    plain.query.setText("普通")
    plain.search.click()
    pump(lambda: plain._worker is None)
    select_named(plain, "普通超级群组")
    assert plain.choose.text() == "使用此群组"
    plain.choose.click()
    assert plain.selection == (
        canonical_target({"target_mode": "forum_topic", "chat_id": PLAIN_GROUP, "forum_topic_id": 0}),
        {"chat_title": "普通超级群组", "topic_name": ""},
    )

    # A group source can forward to a forum topic in another group.
    forum = TargetPicker(session, None, prefs, lambda: False, target_mode="all")
    pump(lambda: forum._worker is None)
    forum.query.setText("摄影")
    forum.search.click()
    pump(lambda: forum._worker is None)
    select_named(forum, "摄影交流群")
    assert forum.choose.text() == "打开话题列表"
    forum.choose.click()
    pump(lambda: forum._worker is None)
    forum.query.setText("柏林讨论")
    forum.search.click()
    pump(lambda: forum._worker is None)
    forum.results.setCurrentRow(0)
    forum.choose.click()
    assert forum.selection == (
        canonical_target({"target_mode": "forum_topic", "chat_id": GROUP, "forum_topic_id": 40}),
        {"chat_title": "摄影交流群", "topic_name": "柏林讨论"},
    )
