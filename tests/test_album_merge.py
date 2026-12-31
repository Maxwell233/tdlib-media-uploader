# -*- coding: utf-8 -*-
"""Regression tests for merging single media messages into Telegram albums."""

from __future__ import annotations

import json

import pytest

from tdlib_media_uploader.telegram.album_merge import (
    CAPTION_ALL, CAPTION_FIRST, CAPTION_NONE,
    MergeCancelled, MergeOptions, _merge_batches, build_album_contents,
    build_merge_item, merge_to_albums,
)
from tdlib_media_uploader.telegram.message_forward import ForwardItem


def _photo(message_id: int, file_id: int, caption: str = "", *, protected: bool = False) -> dict:
    return {
        "id": message_id,
        "media_album_id": 0,
        "has_protected_content": protected,
        "content": {
            "@type": "messagePhoto",
            "photo": {"sizes": [
                {"width": 100, "height": 80, "photo": {"id": file_id, "size": 1000}},
            ]},
            "caption": {"@type": "formattedText", "text": caption, "entities": []},
        },
    }


def _video(message_id: int, file_id: int, caption: str = "") -> dict:
    return {
        "id": message_id,
        "media_album_id": 0,
        "content": {
            "@type": "messageVideo",
            "video": {
                "width": 1920, "height": 1080, "duration": 42,
                "supports_streaming": True,
                "video": {"id": file_id, "size": 5000},
            },
            "caption": {"@type": "formattedText", "text": caption, "entities": []},
        },
    }


def test_build_merge_item_extracts_file_id_and_metadata():
    item = build_merge_item(_video(11, 77, "海边"))
    assert item is not None
    assert item.message_id == 11
    assert item.file_id == 77
    assert item.content_type == "messageVideo"
    assert item.width == 1920 and item.height == 1080 and item.duration == 42
    assert item.caption["text"] == "海边"
    assert build_merge_item({"id": 12, "content": {"@type": "messageText", "text": {"text": "hi"}}}) is None


def test_build_album_contents_uses_input_file_id_and_caption_policy():
    items = [build_merge_item(_photo(1, 101, "第一张")), build_merge_item(_video(2, 102, "第二支"))]
    assert items[0] is not None and items[1] is not None

    first_only = build_album_contents(items, caption_policy=CAPTION_FIRST)
    assert [c["@type"] for c in first_only] == ["inputMessagePhoto", "inputMessageVideo"]
    assert first_only[0]["photo"]["photo"] == {"@type": "inputFileId", "id": 101}
    assert first_only[1]["video"]["video"] == {"@type": "inputFileId", "id": 102}
    assert first_only[0]["caption"]["text"] == "第一张"
    assert first_only[1]["caption"] is None

    all_captions = build_album_contents(items, caption_policy=CAPTION_ALL)
    assert all_captions[1]["caption"]["text"] == "第二支"
    assert all(c["caption"] is None for c in build_album_contents(items, caption_policy=CAPTION_NONE))
    assert all(c["caption"] is None for c in build_album_contents(items, remove_caption=True))


def test_build_album_contents_trims_long_caption_and_entities():
    raw = _photo(1, 101, "x" * 1200)
    raw["content"]["caption"]["entities"] = [{"offset": 0, "length": 5, "type": {"@type": "textEntityTypeBold"}}]
    item = build_merge_item(raw)
    assert item is not None
    contents = build_album_contents([item])
    assert len(contents[0]["caption"]["text"]) == 1024
    assert contents[0]["caption"]["entities"] == []


def test_merge_batches_splits_and_absorbs_trailing_singleton():
    assert _merge_batches(list(range(12)), 10) == [list(range(10)), [10, 11]]
    assert _merge_batches(list(range(21)), 10) == [list(range(10)), list(range(10, 20)), [20]]
    assert _merge_batches(list(range(11)), 10) == [list(range(10)), [10]]
    assert _merge_batches([], 10) == []


def test_merge_to_albums_sends_albums_and_reports_result():
    calls = []
    next_id = {"n": 9000}

    def request(query):
        calls.append(query)
        if query["@type"] == "sendMessageAlbum":
            return {"@type": "messages", "messages": [
                {"id": next_id["n"] + i, "sending_state": None}
                for i in range(len(query["input_message_contents"]))
            ]}
        if query["@type"] == "sendMessage":
            return {"@type": "message", "id": next_id["n"]}
        raise AssertionError(f"unexpected query: {query['@type']}")

    raw = [_photo(i, 100 + i, f"标题{i}") for i in range(1, 6)]
    raw.append({"id": 6, "content": {"@type": "messageSticker", "sticker": {}}})
    result = merge_to_albums(request, raw, chat_id=-1001, topic_id=7)
    assert result.total == 6
    assert result.albums == 1
    assert result.merged_sources == [1, 2, 3, 4, 5]
    assert len(result.sent_message_ids) == 5
    assert len(result.skipped) == 1
    assert result.failed == []
    assert calls[0]["@type"] == "sendMessageAlbum"
    assert calls[0]["chat_id"] == -1001
    assert calls[0]["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 7}
    assert len(calls[0]["input_message_contents"]) == 5


def test_merge_to_albums_delete_source_happens_after_confirmed_send():
    calls = []

    def request(query):
        calls.append(query["@type"])
        if query["@type"] == "sendMessageAlbum":
            return {"@type": "messages", "messages": [
                {"id": 500 + i, "sending_state": None} for i in range(len(query["input_message_contents"]))
            ]}
        if query["@type"] == "deleteMessages":
            return {"@type": "messages", "messages": []}
        raise AssertionError(query["@type"])

    result = merge_to_albums(
        request, [_photo(1, 11), _video(2, 12)], chat_id=-1001,
        options=MergeOptions(delete_source=True),
    )
    assert calls == ["sendMessageAlbum", "deleteMessages"]
    assert result.deleted == [1, 2]
    assert result.delete_failed == []
    assert result.albums == 1


def test_merge_to_albums_does_not_delete_when_send_fails():
    calls = []

    def request(query):
        calls.append(query["@type"])
        if query["@type"] == "sendMessageAlbum":
            raise RuntimeError("FLOOD_WAIT_30")
        raise AssertionError(query["@type"])

    result = merge_to_albums(
        request, [_photo(1, 11), _photo(2, 12)], chat_id=-1001,
        options=MergeOptions(delete_source=True),
    )
    assert calls == ["sendMessageAlbum"]
    assert result.albums == 0
    assert result.deleted == []
    assert len(result.failed) == 2
    assert "FLOOD_WAIT_30" in result.failed[0]["error"]


def test_merge_to_albums_isolates_delete_failure():
    def request(query):
        if query["@type"] == "sendMessageAlbum":
            return {"@type": "messages", "messages": [
                {"id": 700, "sending_state": None}, {"id": 701, "sending_state": None},
            ]}
        if query["@type"] == "deleteMessages":
            raise RuntimeError("not enough rights to delete messages")
        raise AssertionError(query["@type"])

    result = merge_to_albums(
        request, [_photo(1, 11), _photo(2, 12)], chat_id=-1001,
        options=MergeOptions(delete_source=True),
    )
    assert result.albums == 1
    assert result.merged_sources == [1, 2]
    assert result.deleted == []
    assert len(result.delete_failed) == 2
    assert "新相册已发送" in result.delete_failed[0]["error"]


def test_merge_to_albums_protected_failure_reports_hint():
    def request(query):
        raise RuntimeError("file reference expired")

    result = merge_to_albums(
        request, [_photo(1, 11, protected=True), _photo(2, 12, protected=True)],
        chat_id=-1001,
    )
    assert result.albums == 0
    assert "受保护内容" in result.failed[0]["error"]


def test_merge_to_albums_rejects_incomplete_send_response():
    def request(query):
        return {"@type": "messages", "messages": [
            {"id": 800, "sending_state": None},
            {"id": 0, "sending_state": None},
        ]}

    result = merge_to_albums(request, [_photo(1, 11), _photo(2, 12)], chat_id=-1001)
    assert result.albums == 0
    assert result.failed and "保留原消息" in result.failed[0]["error"]


def test_merge_to_albums_honours_cancellation():
    def request(_query):
        raise AssertionError("should not send after cancellation")

    with pytest.raises(MergeCancelled):
        merge_to_albums(
            request, [_photo(1, 11), _photo(2, 12)], chat_id=-1001,
            cancelled=lambda: True,
        )


def test_forward_options_panel_persists_merge_settings(qt_app, tmp_path):
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.gui.settings.forward_options_panel import ForwardOptionsPanel

    prefs = UiPreferences(tmp_path / "ui.json")
    panel = ForwardOptionsPanel(preferences=prefs)
    panel.merge_size_combo.setCurrentIndex(4)  # 6 条
    panel.merge_caption_combo.setCurrentIndex(list(["first", "all", "none"]).index("all"))
    panel.merge_delete_check.setChecked(True)
    saved = prefs.get_forward_options()
    assert saved["merge_album_size"] == 6
    assert saved["merge_caption_policy"] == "all"
    assert saved["merge_delete_source"] is True

    reloaded = ForwardOptionsPanel(preferences=UiPreferences(tmp_path / "ui.json"))
    assert reloaded.merge_size_combo.currentData() == 6
    assert reloaded.merge_caption_combo.currentData() == "all"
    assert reloaded.merge_delete_check.isChecked()
    reloaded.close()
    panel.close()


def test_forward_page_merge_button_and_raw_messages(qt_app, tmp_path):
    from tdlib_media_uploader.gui.pages.message_forward import MessageForwardPage
    from tdlib_media_uploader.gui.preferences import UiPreferences

    prefs = UiPreferences(tmp_path / "ui.json")
    prefs.save_forward_options({"target": json.dumps({"chat_id": -1001}), "target_label": "目标"})
    page = MessageForwardPage(preferences=prefs)
    raw = [_photo(1, 101), _photo(2, 102), {"id": 3, "content": {"@type": "messageText", "text": {"text": "x"}}}]
    items = [ForwardItem(message_id=1, content_type="messagePhoto"),
             ForwardItem(message_id=2, content_type="messagePhoto"),
             ForwardItem(message_id=3, content_type="messageText")]
    page.set_raw_messages(raw)
    page.set_items(items, scanned=3)
    assert not page.merge_button.isEnabled()
    page._set_all_checked(True)
    assert page.merge_button.isEnabled()
    assert page.merge_stats() == (2, 1)
    assert len(page.raw_messages_for(items)) == 3
    opts = page.merge_options()
    assert opts.album_size == 10
    assert opts.caption_policy == CAPTION_FIRST
    assert opts.delete_source is False
    page.close()
