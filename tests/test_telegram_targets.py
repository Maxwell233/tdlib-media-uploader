"""Offline regression tests for Telegram discovery and target verification."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from conftest import task_for
from tdlib_media_uploader.gui.dialogs.target_picker import TargetPicker
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.targets import TargetDirectory, TargetRejected
from tdlib_media_uploader.telegram.tdlib_common import TDJsonClient, TDLibError
from tdlib_media_uploader.upload.queue import UploadTask


GROUP = -1000000000101
CHANNEL = -1000000000102
FORUM = {"target_mode": "forum_topic", "chat_id": GROUP, "forum_topic_id": 41}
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
            return {"chat_ids": [GROUP, CHANNEL, 1000, GROUP]}
        if method == "loadChats":
            return {"@type": "ok"}
        if method == "getChat":
            if chat_id == 1000:
                return {"id": chat_id, "type": {"@type": "chatTypePrivate"}}
            return {
                "id": chat_id, "title": "摄影交流群" if chat_id == GROUP else "照片频道",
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
    assert picker.results.count() == 2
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
    offline = TargetPicker(SimpleNamespace(target_client=lambda _: None), None,
                           UiPreferences(prefs.path), lambda: False)
    offline.results.setCurrentRow(0)
    assert offline.results.currentItem().data(Qt.ItemDataRole.UserRole)[0] == target
    offline.choose.click()
    assert offline.selection == (target, names)


def test_legacy_task_records_wait_for_validation_without_changing_their_digest(tmp_path):
    task = task_for(tmp_path / "source", target=FORUM)
    raw = task.to_record()
    del raw["target_verified"]
    assert UploadTask.from_record(raw) == task
    verified = replace(task, target_verified=True)
    assert verified.manifest_digest == task.manifest_digest
    assert UploadTask.from_record(verified.to_record()) == verified
