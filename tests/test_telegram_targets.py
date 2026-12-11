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
        if method in {"searchChatsOnServer", "getChats"}:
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

    reopened.choose.click()
    pump(lambda: reopened._worker is None)
    assert client.queries[-1]["@type"] == "getForumTopics"
    assert client.queries[-1]["chat_id"] == GROUP
    reopened.back.click()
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
