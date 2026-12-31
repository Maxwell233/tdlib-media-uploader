# -*- coding: utf-8 -*-
"""Online title editing: extraction, Album numbering, placeholders, edits and page flow."""

from __future__ import annotations

import pytest

from tdlib_media_uploader.telegram import titles
from tdlib_media_uploader.telegram.tdlib_common import TDLibError

CHANNEL = {
    "target_mode": "channel", "chat_id": -1001234567001,
    "forum_topic_id": 0, "channel_chat_id": -1001234567001,
}
TOPIC = {
    "target_mode": "forum_topic", "chat_id": -1001234567002,
    "forum_topic_id": 62468, "channel_chat_id": 0,
}


def _formatted(text="", entities=()):
    return {"@type": "formattedText", "text": text, "entities": list(entities)}


def _photo(mid, *, date=100, caption="", album=0, show_above=False):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": album,
        "content": {
            "@type": "messagePhoto", "caption": _formatted(caption),
            "show_caption_above_media": show_above,
            "photo": {"@type": "photo", "sizes": []},
        },
    }


def _video(mid, file_name="", *, date=100, caption="", album=0, show_above=False):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": album,
        "content": {
            "@type": "messageVideo", "caption": _formatted(caption),
            "show_caption_above_media": show_above,
            "video": {"@type": "video", "file_name": file_name},
        },
    }


def _document(mid, file_name="", *, date=100, caption="", album=0):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": album,
        "content": {
            "@type": "messageDocument", "caption": _formatted(caption),
            "document": {"@type": "document", "file_name": file_name},
        },
    }


def _animation(mid, file_name="", *, date=100, caption="", album=0):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": album,
        "content": {
            "@type": "messageAnimation", "caption": _formatted(caption),
            "animation": {"@type": "animation", "file_name": file_name},
        },
    }


def _audio(mid, file_name="", *, date=100, caption="", album=0):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": album,
        "content": {
            "@type": "messageAudio", "caption": _formatted(caption),
            "audio": {"@type": "audio", "file_name": file_name},
        },
    }


def _text(mid, text="hello", *, date=100):
    return {
        "@type": "message", "id": mid, "date": date, "media_album_id": 0,
        "content": {"@type": "messageText", "text": _formatted(text)},
    }


def _paged_request(messages, *, page_size=100, calls=None):
    ordered = sorted(messages, key=lambda message: -int(message["id"]))
    calls = calls if calls is not None else []

    def request(query):
        calls.append(query)
        from_id = int(query.get("from_message_id") or 0)
        pool = [message for message in ordered if int(message["id"]) < from_id] if from_id else ordered
        limit = min(page_size, int(query.get("limit") or 100))
        return {"@type": "messages", "total_count": len(ordered), "messages": pool[:limit]}

    request.calls = calls
    return request


# ---------------------------------------------------------------------------
# Parsing and title rendering
# ---------------------------------------------------------------------------

def test_media_item_extracts_file_names_and_placeholders():
    photo = titles.media_item_from_tdlib(_photo(10, caption="旧标题", show_above=True))
    assert photo == titles.TitleItem(
        10, "messagePhoto", "", "旧标题", show_caption_above_media=True, date=100,
    )
    assert photo.display_name == "图片" and photo.type_label == "图片"
    assert not photo.has_file_name

    video = titles.media_item_from_tdlib(_video(11, r"C:\clips\clip  01.mp4 ".strip()))
    assert video.file_name == "clip  01.mp4" and video.display_name == "clip  01.mp4"
    # Empty or missing file names fall back to a readable placeholder.
    assert titles.media_item_from_tdlib(_video(12, "")).display_name == "视频"
    assert titles.media_item_from_tdlib(_animation(13, "a.gif")).display_name == "a.gif"
    assert titles.media_item_from_tdlib(_animation(14, "")).display_name == "动图"
    assert titles.media_item_from_tdlib(_document(15, "dir/report.pdf")).file_name == "report.pdf"
    assert titles.media_item_from_tdlib(_document(16, "")).display_name == "文件"
    assert titles.media_item_from_tdlib(_audio(17, "song.mp3")).display_name == "song.mp3"
    assert titles.media_item_from_tdlib(_audio(18, "")).display_name == "音频"
    voice = {"@type": "message", "id": 19, "content": {
        "@type": "messageVoiceNote", "caption": _formatted("语音说明"),
        "voice_note": {"@type": "voiceNote"}, "is_listened": False,
    }}
    note = titles.media_item_from_tdlib(voice)
    assert note.display_name == "语音" and note.caption == "语音说明"
    round_note = {"@type": "message", "id": 20, "content": {
        "@type": "messageVideoNote", "video_note": {"@type": "videoNote"}, "is_viewed": False,
    }}
    assert titles.media_item_from_tdlib(round_note).display_name == "圆形视频"

    assert titles.media_item_from_tdlib(_text(30)) is None
    assert titles.media_item_from_tdlib({"@type": "message", "id": 0, "content": {}}) is None
    assert titles.media_item_from_tdlib({"@type": "message", "id": 31, "content": {}}) is None
    assert titles.media_item_from_tdlib("bad") is None


def test_build_title_groups_numbers_albums_oldest_first_with_placeholders():
    messages = [
        # Newest first, as chat history returns them.
        _photo(25, date=500, caption=""),
        _document(20, "doc.pdf", date=400, caption="说明"),
        _video(13, "b.mp4", date=150, caption="", album=77),
        _photo(12, date=150, caption="旧标题", album=77),
        _photo(10, date=100, caption=""),
        _video(11, "a.mp4", date=150, caption="", album=77),
        _text(9, "not media"),
    ]
    groups = titles.build_title_groups(messages)
    assert [group.number for group in groups] == [1, 2, 3, 4]
    assert [group.key for group in groups] == ["msg:10", "album:77", "msg:20", "msg:25"]
    assert [group.leader_id for group in groups] == [10, 11, 20, 25]
    assert [group.kind for group in groups] == ["image", "mixed", "mixed", "image"]
    # A single media message is its own group and still receives Album N.
    assert groups[0].caption == "Album 1\n1. 图片"
    assert groups[0].original_caption == ""
    # Album items are ordered by message id and placeholders keep their index.
    assert [item.message_id for item in groups[1].items] == [11, 12, 13]
    assert [item.display_name for item in groups[1].items] == ["a.mp4", "图片", "b.mp4"]
    assert groups[1].original_caption == ""
    assert groups[1].caption == "Album 2\n1. a.mp4\n2. 图片\n3. b.mp4"
    assert groups[2].caption == "Album 3\n1. doc.pdf"
    assert groups[3].caption == "Album 4\n1. 图片"
    assert groups[1].changed and not groups[0].with_caption("").changed
    assert groups[1].with_caption("新").changed
    assert groups[1].message_ids == (11, 12, 13) and groups[1].count == 3
    assert groups[0].to_dict()["items"][0]["display_name"] == "图片"


def test_title_format_options_and_truncation():
    items = (
        titles.TitleItem(12, "messagePhoto", "", "", date=1),
        titles.TitleItem(13, "messageVideo", "b.mp4", "", date=2),
    )
    assert titles.format_title_caption(2, items, include_title=False) == "1. 图片\n2. b.mp4"
    assert titles.format_title_caption(2, items, include_filenames=False) == "Album 2"
    assert titles.format_title_caption(2, items, numbered=False) == "Album 2\n图片\nb.mp4"
    assert titles.format_title_caption(
        2, items, include_title=False, include_filenames=False,
    ) == ""
    assert titles.format_title_caption(2, items, include_title=False, numbered=False) == "图片\nb.mp4"

    long_items = [
        titles.TitleItem(1, "messageDocument", "很长的文件名" * 12 + ".pdf", "", date=1),
        titles.TitleItem(2, "messageDocument", "second.bin", "", date=2),
    ]
    text = titles.format_title_caption(7, long_items, limit=60)
    assert len(text) <= 60 and text.startswith("Album 7\n")
    assert text.endswith(titles.OMISSION_MARKER)

    groups = titles.build_title_groups(
        [_photo(1, caption="x"), _video(2, "v.mp4", album=5), _photo(3, album=5)],
    )
    rerendered = titles.new_title_groups(
        groups, titles.TitleOptions(include_title=True, include_filenames=True, numbered=False),
    )
    assert rerendered[0].caption == "Album 1\n图片"
    assert rerendered[1].caption == "Album 2\nv.mp4\n图片"
    assert rerendered[0].base_title == "Album 1"
    plain = titles.new_title_groups(
        groups, titles.TitleOptions(include_title=False, include_filenames=False, numbered=False),
    )
    # Two groups: msg:1 alone and album 5 with [2, 3].
    assert [group.key for group in plain] == ["msg:1", "album:5"]
    assert [group.caption for group in plain] == ["", ""]
    assert plain[0].base_title == ""


# ---------------------------------------------------------------------------
# History reading
# ---------------------------------------------------------------------------

def test_fetch_media_messages_pages_history_and_orders_oldest_first():
    messages = [
        _text(15), _photo(14), _video(13, "c.mp4"), _text(12), _document(11, "d.pdf"),
        _text(10), _photo(9), _animation(8, "g.gif"), _text(7), _photo(6),
    ]
    request = _paged_request(messages, page_size=4)
    progress = []
    collected = titles.fetch_media_messages(
        request, CHANNEL["chat_id"], limit=5, progress=progress.append,
    )
    # Newest-first scan: 14,13,11,9,8 -> returned oldest first.
    assert [message["id"] for message in collected] == [8, 9, 11, 13, 14]
    assert all(call["@type"] == "getChatHistory" for call in request.calls)
    assert all(call["chat_id"] == CHANNEL["chat_id"] and call["only_local"] is False for call in request.calls)
    assert request.calls[0]["from_message_id"] == 0
    # The next page starts from the oldest message of the previous page (12),
    # even though that message itself is not media.
    assert request.calls[1]["from_message_id"] == 12
    assert any("条媒体消息" in line for line in progress)


def test_fetch_media_messages_forum_topic_uses_topic_history():
    messages = [_photo(30, album=5), _video(29, "a.mp4", album=5), _text(28), _photo(27)]
    request = _paged_request(messages, page_size=2)
    collected = titles.fetch_media_messages(
        request, TOPIC["chat_id"], topic_id=TOPIC["forum_topic_id"], limit=10,
    )
    assert [message["id"] for message in collected] == [27, 29, 30]
    assert all(call["@type"] == "getForumTopicHistory" for call in request.calls)
    assert all(call["forum_topic_id"] == TOPIC["forum_topic_id"] for call in request.calls)
    assert request.calls[1]["from_message_id"] == 29


def test_fetch_media_messages_cancels_and_extract_builds_target():
    messages = [_photo(10), _photo(9), _photo(8)]
    request = _paged_request(messages, page_size=2)
    with pytest.raises(titles.TitleCancelled):
        titles.fetch_media_messages(
            request, CHANNEL["chat_id"], limit=10, cancelled=lambda: True,
        )

    extraction = titles.extract_title_history(
        _paged_request(messages), CHANNEL["chat_id"], target=CHANNEL, limit=50,
    )
    assert extraction.count == 3 and extraction.scanned == 3
    assert extraction.item_count == 3 and extraction.target == CHANNEL
    assert [group.number for group in extraction.groups] == [1, 2, 3]
    assert extraction.warnings == ()

    empty = titles.extract_title_history(
        _paged_request([]), CHANNEL["chat_id"], target=CHANNEL,
    )
    assert empty.count == 0 and "未找到" in empty.warnings[0]

    topic = titles.extract_title_history(
        _paged_request([_photo(5, album=3), _video(4, "t.mp4", album=3)]),
        TOPIC["chat_id"], target=TOPIC, topic_id=TOPIC["forum_topic_id"],
    )
    assert topic.target == TOPIC
    assert topic.groups[0].caption == "Album 1\n1. t.mp4\n2. 图片"

    with pytest.raises(ValueError):
        titles.extract_title_history(_paged_request([]), 12345)
    with pytest.raises(ValueError):
        titles.apply_title_edits(lambda query: {}, 12345, [])


# ---------------------------------------------------------------------------
# Writing titles back
# ---------------------------------------------------------------------------

def _groups_with_messages(*, entries):
    """Build groups whose original leader captions are explicitly controlled."""
    messages = []
    for entry in entries:
        message = entry["message"]
        message["content"]["caption"]["text"] = entry.get("original", "")
        messages.append(message)
    return titles.build_title_groups(messages)


def _edit_request(edited, *, props=None, prop_errors=None, edit_errors=None, calls=None, on_edit=None):
    calls = calls if calls is not None else []

    def request(query):
        calls.append(query)
        kind = query["@type"]
        mid = query["message_id"]
        if kind == "getMessageProperties":
            if prop_errors and mid in prop_errors:
                raise prop_errors[mid]
            return dict((props or {}).get(mid) or {
                "@type": "messageProperties", "can_be_edited": True,
            })
        assert kind == "editMessageCaption"
        if on_edit is not None:
            on_edit(query)
        error = (edit_errors or {}).get(mid)
        if isinstance(error, Exception):
            raise error
        edited.append(query)
        return {"@type": "message", "id": mid}

    return request, calls


def test_edit_caption_query_and_error_classification():
    query = titles.edit_caption_query(CHANNEL["chat_id"], 42, "Album 1\n1. 图片", show_caption_above_media=True)
    assert query == {
        "@type": "editMessageCaption", "chat_id": CHANNEL["chat_id"], "message_id": 42,
        "reply_markup": None,
        "caption": {"@type": "formattedText", "text": "Album 1\n1. 图片", "entities": []},
        "show_caption_above_media": True,
    }
    assert titles.classify_edit_error(TDLibError(400, "Message is not modified")) == "unchanged"
    assert titles.classify_edit_error(TDLibError(400, "Message can't be edited")) == "not_editable"
    assert titles.classify_edit_error(TDLibError(400, "MESSAGE_EDIT_TIME_EXPIRED")) == "not_editable"
    assert titles.classify_edit_error(TDLibError(400, "Message to edit not found")) == "missing"
    assert titles.classify_edit_error(TDLibError(400, "MESSAGE_ID_INVALID")) == "missing"
    assert titles.classify_edit_error(TDLibError(403, "CHAT_WRITE_FORBIDDEN")) == "forbidden"
    assert titles.classify_edit_error(TDLibError(400, "Not enough rights to edit message")) == "forbidden"
    assert titles.classify_edit_error(TDLibError(500, "Internal Server Error")) == "failed"


def test_apply_title_edits_updates_leaders_and_reports_skips_and_failures():
    groups = _groups_with_messages(entries=[
        {"message": _photo(1), "original": "旧 1"},                       # edited (photo)
        {"message": _photo(2), "original": "Album 2\n1. 图片"},           # unchanged
        {"message": _photo(3), "original": "旧 3"},                       # can_be_edited False
        {"message": _photo(4), "original": "旧 4"},                       # edit -> can't be edited
        {"message": _photo(5), "original": "旧 5"},                       # edit -> 403
        {"message": _document(6, "a.pdf"), "original": "旧 6"},           # edit -> 500 failed
        {"message": _photo(7), "original": "旧 7"},                       # properties -> missing
        {"message": _video(8, "v.mp4", show_above=True), "original": "旧 8"},  # edited + show_above
        {"message": _photo(9), "original": "旧 9"},                       # timeout failed
    ])
    edited = []
    request, calls = _edit_request(
        edited,
        props={3: {"@type": "messageProperties", "can_be_edited": False}},
        prop_errors={7: TDLibError(404, "Message not found")},
        edit_errors={
            4: TDLibError(400, "Message can't be edited"),
            5: TDLibError(403, "CHAT_WRITE_FORBIDDEN"),
            6: TDLibError(500, "Internal Server Error"),
            9: TimeoutError("TDLib 请求超时：editMessageCaption"),
        },
    )
    progress = []
    result = titles.apply_title_edits(
        request, CHANNEL["chat_id"], groups, progress=progress.append,
    )
    assert result["total"] == 9
    assert [item["message_id"] for item in result["edited"]] == [1, 8]
    assert [item["caption"] for item in result["edited"]] == [
        "Album 1\n1. 图片", "Album 8\n1. v.mp4",
    ]
    skipped = {item["message_id"]: item["reason"] for item in result["skipped"]}
    assert skipped == {2: "unchanged", 3: "not_editable", 4: "not_editable", 5: "forbidden", 7: "missing"}
    failed = {item["message_id"]: item["detail"] for item in result["failed"]}
    assert set(failed) == {6, 9} and "超时" in failed[9] and "Internal" in failed[6]

    # Each album edits only its leader message; captions carry the generated title.
    edit_queries = [query for query in calls if query["@type"] == "editMessageCaption"]
    assert [query["message_id"] for query in edit_queries] == [1, 4, 5, 6, 8, 9]
    by_id = {query["message_id"]: query for query in edit_queries}
    assert by_id[1]["caption"]["text"] == "Album 1\n1. 图片"
    assert by_id[1]["show_caption_above_media"] is False
    assert by_id[8]["caption"]["text"] == "Album 8\n1. v.mp4"
    assert by_id[8]["show_caption_above_media"] is True
    assert by_id[1]["reply_markup"] is None and by_id[1]["chat_id"] == CHANNEL["chat_id"]
    # The unchanged group is skipped without asking Telegram to edit it.
    assert 2 not in by_id
    # Every candidate was checked for editability first (except unchanged group).
    checked = [q["message_id"] for q in calls if q["@type"] == "getMessageProperties"]
    assert checked == [1, 3, 4, 5, 6, 7, 8, 9]
    assert any("正在写回第 1/9 组" in line for line in progress)
    assert any("已写回 2/9 组" in line for line in progress)

    summary = titles.summarize_edit_result(result)
    assert "已更新 2 组标题" in summary and "跳过 5 组" in summary and "失败 2 组" in summary
    assert "不可编辑" in summary and "没有编辑权限" in summary
    assert titles.summarize_edit_result(None) == ""


def test_apply_title_edits_cancel_and_too_long_caption():
    groups = _groups_with_messages(entries=[
        {"message": _photo(1), "original": "旧"},
        {"message": _photo(2), "original": "旧"},
        {"message": _photo(3), "original": "旧"},
    ])
    edited = []
    state = {"stop": False}

    def on_edit(query):
        state["stop"] = True

    request, _calls = _edit_request(edited, on_edit=on_edit)
    with pytest.raises(titles.TitleCancelled) as caught:
        titles.apply_title_edits(
            request, CHANNEL["chat_id"], groups, cancelled=lambda: state["stop"],
        )
    assert caught.value.result["edited"][0]["message_id"] == 1
    assert len(caught.value.result["edited"]) == 1
    assert "已更新 1/3 组" in str(caught.value)

    long_groups = _groups_with_messages(entries=[
        {"message": _photo(1), "original": "旧"},
    ])
    long_caption = "长" * (titles.MESSAGE_CAPTION_HARD_LIMIT + 1)
    long_groups = [
        group.with_caption(long_caption if index == 0 else group.caption)
        for index, group in enumerate(long_groups)
    ]
    edited.clear()
    request, calls = _edit_request(edited)
    result = titles.apply_title_edits(request, CHANNEL["chat_id"], long_groups)
    assert not edited and not calls
    assert result["failed"][0]["reason"] == "failed"
    assert "超过 Telegram 上限" in result["failed"][0]["detail"]


# ---------------------------------------------------------------------------
# Worker and page
# ---------------------------------------------------------------------------

def test_title_worker_reports_result_failure_and_cancel(qt_app):
    from tdlib_media_uploader.gui.title_worker import TitleWorker

    completed, failed, cancelled = [], [], []
    worker = TitleWorker(lambda report, is_cancelled, token, ui: (report("读取中"), {"ok": True})[1])
    worker.completed.connect(completed.append)
    worker.run()
    assert worker.result == {"ok": True} and completed == [{"ok": True}]

    def boom(report, is_cancelled, token, ui):
        raise RuntimeError("网络不可用")

    failed_worker = TitleWorker(boom)
    failed_worker.failed.connect(failed.append)
    failed_worker.run()
    assert failed == ["网络不可用"] and failed_worker.result is None

    def stop_me(report, is_cancelled, token, ui):
        raise titles.TitleCancelled("已停止写回", {"edited": [{"number": 1}], "skipped": [], "failed": []})

    cancel_worker = TitleWorker(stop_me)
    cancel_worker.cancelled.connect(cancelled.append)
    cancel_worker.run()
    assert cancelled[0]["message"] == "已停止写回"
    assert cancelled[0]["result"]["edited"][0]["number"] == 1
    cancel_worker.request_stop()
    assert cancel_worker.cancel_event.is_set() and cancel_worker.cancel_token.is_cancelled()


def _page_messages():
    return [
        _photo(30, caption=""),
        _document(20, "doc.pdf", caption=""),
        _video(11, "b.mp4", caption="", album=77),
        _photo(10, caption="旧标题", album=77),
    ]


def test_title_page_extract_edit_and_apply_flow(qt_app):
    from PySide6.QtCore import Qt
    from tdlib_media_uploader.gui.pages.title_editor import TitlePage

    page = TitlePage()
    page.resize(1080, 900)
    page.show()
    qt_app.processEvents()
    events = []
    page.extract_requested.connect(lambda: events.append("extract"))
    page.apply_requested.connect(lambda: events.append("apply"))
    page.stop_requested.connect(lambda: events.append("stop"))
    page.pick_source_requested.connect(lambda mode: events.append(("pick", mode)))

    assert page.step_rail.state_text(0) == "active"
    assert not page.apply_button.isEnabled()
    page._request_extract()
    assert events == [] and "请先选择来源" in page.step1_status.text()

    page.set_source_choices([
        {"target": CHANNEL, "names": {"chat_title": "SHOMOCUM(标题)"}, "records": 4,
         "label": "SHOMOCUM(标题) · 频道 · 4 条记录"},
        {"target": TOPIC, "names": {"chat_title": "群组"}},
    ])
    assert page.source_combo.count() == 2 and page.source_selected() == CHANNEL
    assert page.step_rail._hints[0] == "已选择来源"
    assert page.title_options() == titles.TitleOptions(True, True, True)
    page.extract_button.click()
    assert events == ["extract"]
    page.pick_channel_button.click()
    page.pick_group_button.click()
    assert events[-2:] == [("pick", "channel"), ("pick", "forum_topic")]
    qt_app.processEvents()

    extraction = titles.extract_title_history(
        _paged_request(_page_messages()), CHANNEL["chat_id"], target=CHANNEL,
        options=page.title_options(),
    )
    assert extraction.count == 3 and extraction.scanned == 4
    page.apply_extraction(extraction)
    qt_app.processEvents()
    assert page.titles_tree.topLevelItemCount() == 3
    assert page.chip_groups.value.text() == "3" and page.chip_items.value.text() == "4"
    assert page.chip_changes.value.text() == "3" and page.apply_button.isEnabled()
    assert page.step_rail.state_text(0) == "done" and page.step_rail.state_text(2) == "active"
    first = page.titles_tree.topLevelItem(0)
    assert first.text(0) == "Album 1" and first.text(1) == "2 个媒体"
    assert first.text(2) == "旧标题" and first.text(3) == "Album 1"
    assert [first.child(i).text(0) for i in range(first.childCount())] == ["1. 图片", "2. b.mp4"]
    assert "占位" in first.child(0).text(1)
    assert first.checkState(0) == Qt.CheckState.Checked
    assert page.display_groups()[0].caption == "Album 1\n1. 图片\n2. b.mp4"
    assert page.display_groups()[1].caption == "Album 2\n1. doc.pdf"
    assert page.display_groups()[2].caption == "Album 3\n1. 图片"

    # The first changed group is selected and loaded into the editor.
    assert page.caption_edit.toPlainText() == "Album 1\n1. 图片\n2. b.mp4"
    assert "手动修改" not in page.caption_count.text()
    assert page.caption_count.property("over_limit") == "false"

    # Checkbox toggles update the preview count and the write-back set.
    first.setCheckState(0, Qt.CheckState.Unchecked)
    qt_app.processEvents()
    assert page.chip_changes.value.text() == "2"
    first.setCheckState(0, Qt.CheckState.Checked)
    qt_app.processEvents()
    assert page.chip_changes.value.text() == "3"

    # Manual title editing overrides only that group and can be reset.
    page.titles_tree.setCurrentItem(first)
    qt_app.processEvents()
    page.caption_edit.setPlainText("我的相册标题")
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "我的相册标题"
    assert first.text(3) == "我的相册标题" and first.checkState(0) == Qt.CheckState.Checked
    assert "手动修改" in page.caption_count.text()
    assert page.reset_title_button.isEnabled()
    assert [group.key for group in page.selected_groups()][0] == "album:77"
    page.reset_title_button.click()
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "Album 1\n1. 图片\n2. b.mp4"
    assert not page.reset_title_button.isEnabled()
    assert "手动修改" not in page.caption_count.text()

    # Title-format options mirror the uploader: group title, filenames, numbering.
    page.group_title_check.setChecked(False)
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "1. 图片\n2. b.mp4"
    assert first.text(3) == "1. 图片"
    page.group_title_check.setChecked(True)
    page.numbered_check.setChecked(False)
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "Album 1\n图片\nb.mp4"
    page.numbered_check.setChecked(True)
    page.filenames_check.setChecked(False)
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "Album 1"
    page.filenames_check.setChecked(True)
    qt_app.processEvents()
    assert page.display_groups()[0].caption == "Album 1\n1. 图片\n2. b.mp4"

    # Over-limit captions block write-back and show the excess.
    page.caption_edit.setPlainText("超" * (page.caption_limit + 5))
    qt_app.processEvents()
    assert page.caption_count.property("over_limit") == "true"
    assert "超出上限 5 字符" in page.caption_count.text()
    assert not page.apply_button.isEnabled()
    assert "上限" in page.apply_status.text()
    page.caption_edit.setPlainText("Album 1\n1. 图片\n2. b.mp4")
    qt_app.processEvents()
    assert page.caption_count.property("over_limit") == "false"
    assert page.apply_button.isEnabled()

    page.apply_button.click()
    assert events[-1] == "apply"

    # Busy state disables editing, exposes stop and streams progress.
    page.set_busy(True, "apply")
    qt_app.processEvents()
    assert page.stop_button.isVisible() and not page.apply_button.isEnabled()
    assert not page.extract_button.isEnabled() and not page.caption_edit.isEnabled()
    assert page.step_rail.state_text(2) == "active" and "正在写回" in page.step_rail._hints[2]
    page.set_worker_progress("正在写回第 1/3 组标题（Album 1）…")
    assert "正在写回第 1/3" in page.apply_status.text()
    page.stop_button.click()
    assert events[-1] == "stop"
    page.set_busy(False)
    qt_app.processEvents()

    # Applying the result updates originals, check state and status summary.
    result = {
        "chat_id": CHANNEL["chat_id"], "total": 3,
        "edited": [{"key": "album:77", "number": 1, "message_id": 10,
                    "caption": "Album 1\n1. 图片\n2. b.mp4", "old_caption": "旧标题"}],
        "skipped": [{"key": "msg:20", "number": 2, "message_id": 20,
                     "reason": "not_editable", "detail": "Message can't be edited"}],
        "failed": [{"key": "msg:30", "number": 3, "message_id": 30,
                    "reason": "failed", "detail": "Internal Server Error"}],
    }
    page.apply_result(result)
    qt_app.processEvents()
    assert "已更新 1 组标题" in page.apply_status.text()
    assert "跳过 1 组" in page.apply_status.text() and "失败 1 组" in page.apply_status.text()
    assert "Album 1" in page.apply_status.toolTip() and "不可编辑" in page.apply_status.toolTip()
    assert page.last_result == result
    updated_first = page.titles_tree.topLevelItem(0)
    assert updated_first.checkState(0) == Qt.CheckState.Unchecked
    assert page.display_groups()[0].original_caption == "Album 1\n1. 图片\n2. b.mp4"
    assert page.chip_changes.value.text() == "2"

    assert page.refresh_theme() is None
    assert not page.grab().isNull()


def test_title_page_empty_and_unchanged_states(qt_app):
    from PySide6.QtCore import Qt
    from tdlib_media_uploader.gui.pages.title_editor import TitlePage

    page = TitlePage()
    events = []
    page.apply_requested.connect(lambda: events.append("apply"))
    page.set_source_choices([{"target": CHANNEL, "names": {"chat_title": "频道"}}])

    empty = titles.extract_title_history(_paged_request([]), CHANNEL["chat_id"], target=CHANNEL)
    page.apply_extraction(empty)
    assert page.entries_stack.currentWidget() is page.empty_state
    assert not page.apply_button.isEnabled() and page.chip_groups.value.text() == "—"
    assert "未找到" in page.step1_status.text()
    page._request_apply()
    assert events == [] and "请先读取媒体" in page.apply_status.text()

    # All groups already carry the generated title: nothing to write back.
    all_current = titles.extract_title_history(
        _paged_request([_video(1, "a.mp4", caption="Album 1\n1. a.mp4")]),
        CHANNEL["chat_id"], target=CHANNEL,
    )
    page.apply_extraction(all_current)
    qt_app.processEvents()
    assert page.chip_changes.value.text() == "0" and not page.apply_button.isEnabled()
    item = page.titles_tree.topLevelItem(0)
    assert item.checkState(0) == Qt.CheckState.Unchecked
    page._request_apply()
    assert events == [] and "至少一个" in page.apply_status.text()

    # Selecting a source clears stale results.
    page.set_source_target(TOPIC, {"chat_title": "群组", "topic_name": "话题"})
    assert page.extraction is None and page.titles_tree.topLevelItemCount() == 0
    assert not page.apply_button.isEnabled()
    assert "已更换来源" in page.step1_status.text()
    assert page.source_selected() == TOPIC
    assert "群组 / 话题" in page._source_label()


# ---------------------------------------------------------------------------
# Main window wiring and layout fixes
# ---------------------------------------------------------------------------

def test_title_page_options_match_main_window_state(qt_app, tmp_path, runtime_paths, monkeypatch):
    from tdlib_media_uploader.config import paths as config_paths
    from tdlib_media_uploader.gui import main_window as mw
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    monkeypatch.setattr(config_paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(mw, "DATA_DIR", tmp_path / "data")
    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    window = mw.MainWindow(queue_store=store, preferences=preferences)
    try:
        assert window.message_manager is window.stack.widget(window.sidebar_rows["messages"])
        assert window.message_manager.title_page is window.title_page
        assert window.sidebar_rows["messages"] == 3
        assert window.sidebar_rows["title"] == 3
        assert window.title_page.source_combo.count() == 0
        assert window._title_can_start("extract")
        # Pausing the queue while a title job runs is resumed on release.
        store.paused = False
        assert window._title_pause_queue() and window.queue.store.paused
        assert window._title_resume_queue
        window._title_release()
        assert not window.queue.store.paused
        assert window.sidebar_rows["messages"] < window.sidebar_rows["inflight"]
        window.show()
        qt_app.processEvents()
        detail = window.statusBar()._detail
        assert detail.width() >= detail.fontMetrics().horizontalAdvance("状态详情") + 20
        version = mw.APP_VERSION.split("-")[0]
        display_version = version[:-2] if version.endswith(".0") else version
        label = "WorkBuddy版" if mw.APP_VERSION.endswith("-workbuddy") else "增强版"
        assert window._window_title().endswith(f"{label} v{display_version}")
    finally:
        window.queue.closing = True
        window.queue.finish_after_wait()
        window.deleteLater()


def test_task_transfer_has_no_file_progress_rows(qt_app, tmp_path, runtime_paths):
    from tdlib_media_uploader.gui import theme
    from tdlib_media_uploader.gui.main_window import MainWindow
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.upload.queue_store import UploadQueue

    preferences = UiPreferences(tmp_path / "theme.json")
    theme.initialize_theme(qt_app, preferences)
    store = UploadQueue(tmp_path / "queue.json", runtime_paths=runtime_paths)
    window = MainWindow(queue_store=store, preferences=preferences)
    try:
        window.resize(window.minimumSize())
        window.show()
        window.sidebar.setCurrentRow(window.sidebar_rows["task"])
        qt_app.processEvents()
        page = window.task_page
        page.start_session("mixed", {
            "task_name": "Trip", "pending_files": 3, "pending_bytes": 15000, "album_count": 1,
        })
        files = [
            {"key": "a", "name": "001.jpg", "size": 5000, "uploaded": 5000, "ratio": 1.0, "state": "done"},
            {"key": "b", "name": "002.jpg", "size": 5000, "uploaded": 2500, "ratio": 0.5, "state": "uploading"},
            {"key": "c", "name": "003.jpg", "size": 5000, "uploaded": 0, "ratio": 0.0, "state": "pending"},
        ]
        page.show_album({"title": "Trip", "subtitle": "3 个文件", "album_key": "k"})
        page.show_progress({
            "ratio": 0.4, "speed": 4_000_000, "eta": 12, "done_files": 1, "total_files": 3,
            "done_bytes": 5000, "total_bytes": 15000, "files": files,
            "album_number": 1, "album_total": 1, "album_key": "k",
        })
        qt_app.processEvents()
        assert not hasattr(page, "file_progress_panel")
        assert page.progress.value() == 400
        # The page fits the viewport at the minimum window size, so the queue
        # action buttons are not pushed below the fold.
        assert page.minimumSizeHint().height() <= window.workspace_scroll.viewport().height() + 2
        assert window.workspace_scroll.verticalScrollBar().maximum() == 0

        window.resize(1024, 760)
        qt_app.processEvents()
        assert window.workspace_scroll.verticalScrollBar().maximum() == 0
    finally:
        window.queue.closing = True
        window.queue.finish_after_wait()
        window.deleteLater()
