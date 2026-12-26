# -*- coding: utf-8 -*-
"""Directory (TOC) messages: grouping, links, pagination, sending and page flow."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tdlib_media_uploader.core.upload_journal import CONFIRMED
from tdlib_media_uploader.core.uploader_database import UploaderDatabase, encode_record
from tdlib_media_uploader.telegram import toc
from tdlib_media_uploader.telegram.send_result import SendRequestRejected
from tdlib_media_uploader.telegram.tdlib_common import (
    InvalidTDLibInputPayload,
    SendResultUnknown,
    TDLibError,
    TDJsonClient,
)

CHANNEL = {
    "target_mode": "channel", "chat_id": -1006047192703,
    "forum_topic_id": 0, "channel_chat_id": -1006047192703,
}
TOPIC = {
    "target_mode": "forum_topic", "chat_id": -1003495638417,
    "forum_topic_id": 62468, "channel_chat_id": 0,
}
URL = "https://t.me/c/6047192703/1001"


# ---------------------------------------------------------------------------
# Local checkpoint records
# ---------------------------------------------------------------------------

def _make_database(path: Path) -> Path:
    database = UploaderDatabase(path)
    with database.write() as connection:
        for key, source in (
            ("chan-video", {"version": 2, "kind": "video", "source_root": r"C:\media\shows", "target": CHANNEL}),
            ("topic-image", {"version": 2, "kind": "image", "source_root": r"C:\media\pics", "target": TOPIC}),
        ):
            connection.execute(
                "INSERT INTO checkpoint_sources VALUES (?, ?)", (key, encode_record(source)),
            )
        items = [
            ("chan-video", "s1", {"relative_path": "a.mp4", "size": 100, "message_id": 10, "sent_at": "2026-10-05T12:00:00+00:00",
                                  "capture_time": "2026-10-03T09:00:00+08:00", "media_kind": "video",
                                  "group_name": "2026-10", "month_key": "2026-10"}),
            ("chan-video", "s2", {"relative_path": "b.mp4", "size": 50, "message_id": 11, "sent_at": "2026-10-05T12:00:00+00:00",
                                  "capture_time": "2026-10-03T09:05:00+08:00", "media_kind": "video",
                                  "group_name": "2026-10", "month_key": "2026-10"}),
            ("chan-video", "s3", {"relative_path": "c.mp4", "size": 30, "message_id": 12, "sent_at": "2026-11-01T12:00:00+00:00",
                                  "capture_time": "2026-11-01T08:00:00+08:00", "media_kind": "video",
                                  "group_name": "2026-10", "month_key": "2026-10"}),
            ("chan-video", "s4", {"relative_path": "d.mp4", "size": 10, "message_id": None,
                                  "sent_at": "2026-11-01T12:00:00+00:00", "media_kind": "video"}),
            ("topic-image", "s5", {"relative_path": "p.jpg", "size": 5, "message_id": 90, "sent_at": "2026-09-01T00:00:00+00:00",
                                   "capture_time": "2026-09-01T10:00:00+08:00", "media_kind": "image",
                                   "group_name": "pics", "month_key": "2026-09"}),
        ]
        for key, signature, meta in items:
            connection.execute(
                "INSERT INTO checkpoint_items VALUES (?, ?, ?)", (key, signature, encode_record(meta)),
            )
    return path


def test_local_targets_and_record_filtering(tmp_path):
    db_path = _make_database(tmp_path / "uploader.db")
    targets = toc.local_targets(db_path)
    assert [entry["records"] for entry in targets] == [4, 1]
    assert targets[0]["target"]["chat_id"] == CHANNEL["chat_id"]

    records = toc.load_local_records(db_path, chat_id=CHANNEL["chat_id"])
    assert [record["message_id"] for record in records] == [10, 11, 12]
    assert records[0]["group_name"] == "2026-10" and records[0]["size"] == 100

    topic_records = toc.load_local_records(
        db_path, chat_id=TOPIC["chat_id"], topic_id=TOPIC["forum_topic_id"],
    )
    assert [record["message_id"] for record in topic_records] == [90]
    assert toc.load_local_records(db_path, chat_id=TOPIC["chat_id"], topic_id=999) == []
    assert toc.local_targets(tmp_path / "missing.db") == []
    assert toc.load_local_records(tmp_path / "missing.db", chat_id=-1001) == []


def test_group_local_records_by_album_day_month_folder_kind():
    def record(message_id, sent_at, when, name="a.mp4", group="2026-10", kind="video", root=r"D:\media\shows", size=10):
        return {
            "source_key": f"src-{root}", "kind": kind, "source_root": root, "chat_id": CHANNEL["chat_id"],
            "message_id": message_id, "size": size, "media_kind": kind, "group_name": group,
            "month_key": group, "sent_at": sent_at, "capture_time": when, "relative_path": name,
        }

    records = [
        record(10, "2026-10-05T12:00:00+00:00", "2026-10-03T09:00:00+08:00", "b.mp4", "片单"),
        record(11, "2026-10-05T12:00:00+00:00", "2026-10-03T09:05:00+08:00", "c.mp4", "片单"),
        record(12, "2026-10-05T12:00:00+00:00", "2026-10-03T09:10:00+08:00", "d.mp4", "片单"),
        record(20, "2026-10-06T12:00:00+00:00", "2026-10-06T08:00:00+08:00", "e.mp4", "片单"),
        record(30, "2026-11-01T12:00:00+00:00", "2026-11-01T08:00:00+08:00", "f.mp4", "冬季", kind="image", root=r"D:\media\pics"),
    ]
    albums = toc.group_local_records(records, "album")
    assert [group.message_id for group in albums] == [10, 20, 30]
    assert albums[0].count == 3 and albums[0].for_album is True and albums[0].size == 30
    assert albums[1].count == 1 and albums[1].for_album is False
    # Duplicate base titles are disambiguated with the time, then the first file.
    assert albums[0].title.startswith("片单 · ")
    assert len({group.title for group in albums}) == 3

    days = toc.group_local_records(records, "day")
    assert [group.title for group in days] == ["2026-10-03", "2026-10-06", "2026-11-01"]
    assert days[0].count == 3 and days[0].for_album is False and days[0].subtitle == "3 个文件"
    assert [group.message_id for group in days] == [10, 20, 30]

    months = toc.group_local_records(records, "month")
    assert [(group.title, group.count) for group in months] == [("2026-10", 4), ("2026-11", 1)]

    folders = toc.group_local_records(records, "folder")
    assert {group.title for group in folders} == {"shows", "pics"}
    shows = next(group for group in folders if group.title == "shows")
    assert shows.count == 4 and "2 个相册" in shows.subtitle

    kinds = toc.group_local_records(records, "kind")
    assert [(group.title, group.count) for group in kinds] == [("视频", 4), ("图片", 1)]

    with pytest.raises(ValueError):
        toc.group_local_records(records, "unknown")


def test_extract_local_groups_offline_links_and_omissions(tmp_path):
    db_path = _make_database(tmp_path / "uploader.db")
    extraction = toc.extract_local_groups(db_path, target=CHANNEL, grouping="album", request=None)
    assert extraction.mode == "local" and extraction.scanned == 3 and extraction.count == 2
    assert extraction.omitted == 0 and extraction.warnings == ()
    first, second = extraction.groups
    assert first.url == "https://t.me/c/6047192703/10"
    assert first.for_album is True and first.subtitle.startswith("2 个文件 · 2026-10-03")
    # Dedupe: same title "2026-10" and different date/time.
    assert first.title != second.title

    empty = toc.extract_local_groups(
        db_path, target={"target_mode": "channel", "chat_id": -1009999999999}, grouping="day",
    )
    assert empty.count == 0 and empty.scanned == 0 and empty.warnings
    with pytest.raises(ValueError):
        toc.extract_local_groups(db_path, target={"target_mode": "channel", "chat_id": 12345})
    with pytest.raises(ValueError):
        toc.extract_local_groups(db_path, target=CHANNEL, grouping="bogus")


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def test_fallback_message_url():
    assert toc.fallback_message_url(-1006047192703, 1001) == "https://t.me/c/6047192703/1001"
    assert toc.fallback_message_url(-1006047192703, 1001, topic_id=77) == "https://t.me/c/6047192703/77/1001"
    assert toc.fallback_message_url(-123456, 5) == ""
    assert toc.fallback_message_url(-1006047192703, 0) == ""


def test_message_link_requests_and_retries_without_newer_fields():
    queries = []

    def request(query):
        queries.append(dict(query))
        if "checklist_task_id" in query:
            raise TDLibError(400, "Can't parse JSON object")
        return {"@type": "messageLink", "link": URL + "?single", "is_public": False}

    link = toc.message_link(request, -1006047192703, 1001, for_album=True, in_thread=True)
    assert link == URL + "?single"
    assert len(queries) == 2
    assert queries[0]["for_album"] is True and queries[0]["in_message_thread"] is True
    assert "checklist_task_id" not in queries[1] and queries[1]["media_timestamp"] == 0

    with pytest.raises(TDLibError):
        toc.message_link(lambda query: (_ for _ in ()).throw(TDLibError(404, "Not Found")),
                         -1006047192703, 1)


def test_resolve_group_links_uses_fallback_and_reports_omitted():
    groups = [
        toc.TocGroup(key="a", title="A", message_id=10, url="", for_album=True),
        toc.TocGroup(key="b", title="B", message_id=11, url=""),
    ]

    def failing_request(query):
        if query["message_id"] == 10:
            return {"link": "https://t.me/c/1/2"}
        raise TDLibError(404, "message not found")

    resolved, omitted = toc.resolve_group_links(
        groups, request=failing_request, chat_id=-1006047192703,
    )
    assert [group.url for group in resolved] == [
        "https://t.me/c/1/2", "https://t.me/c/6047192703/11",
    ]
    assert omitted == 0

    resolved, omitted = toc.resolve_group_links(
        groups, request=None, chat_id=12345, fallback=True,
    )
    assert resolved == [] and omitted == 2


# ---------------------------------------------------------------------------
# Composition / pagination / validation
# ---------------------------------------------------------------------------

def _groups(count: int, *, prefix: str = "分组") -> list[toc.TocGroup]:
    return [
        toc.TocGroup(
            key=f"k{index}", title=f"{prefix}{index + 1} 📺", message_id=100 + index, count=index + 1,
            subtitle=f"{index + 1} 个文件 · 2026-10-05", date_text="2026-10-05",
            url=f"https://t.me/c/6047192703/{100 + index}", for_album=index % 2 == 0,
        )
        for index in range(count)
    ]


def _slice_utf16(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le")


def test_compose_toc_builds_utf16_entities_and_validates():
    document = toc.compose_toc(_groups(3), title="📑 目录", source_label="SHOMOCUM(目录)")
    assert not document.is_empty and len(document.pages) == 1 and document.total_entries == 3
    page = document.pages[0]
    text = page.text
    # Compact default layout: entries share a line separated by a bar.
    assert text.startswith("📑 目录\n共 3 组 · SHOMOCUM(目录)\n1. 分组1 📺 · 1 个文件")
    assert " ｜ 2. 分组2 📺 · 2 个文件" in text
    assert " ｜ 3. 分组3 📺 · 3 个文件" in text

    bold = [entity for entity in page.entities if entity["type"]["@type"] == "textEntityTypeBold"]
    assert len(bold) == 1
    assert _slice_utf16(text, bold[0]["offset"], bold[0]["length"]) == "📑 目录"

    links = [entity for entity in page.entities if entity["type"]["@type"] == "textEntityTypeTextUrl"]
    assert len(links) == 3
    for index, entity in enumerate(links):
        assert _slice_utf16(text, entity["offset"], entity["length"]) == f"分组{index + 1} 📺"
        assert entity["type"]["url"] == f"https://t.me/c/6047192703/{100 + index}"
    # Entities are ordered and non-overlapping; emoji take two UTF-16 units.
    ranges = sorted((entity["offset"], entity["offset"] + entity["length"]) for entity in page.entities)
    assert all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:]))
    content = page.input_content()
    toc.validate_toc_content(content)
    assert content["link_preview_options"] == {"@type": "linkPreviewOptions", "is_disabled": True}

    # Missing URLs degrade to plain titles rather than invalid link entities.
    plain = toc.compose_toc([toc.TocGroup(key="x", title="无链接", message_id=1, url="bad")])
    assert all(e["type"]["@type"] != "textEntityTypeTextUrl" for e in plain.pages[0].entities)
    toc.validate_toc_content(plain.pages[0].input_content())

    with pytest.raises(ValueError):
        toc.validate_toc_content({"@type": "inputMessageText", "text": "x"})
    with pytest.raises(ValueError):
        toc.validate_toc_content(toc.input_message_text("abc", [{
            "@type": "textEntity", "offset": 1, "length": 4,
            "type": {"@type": "textEntityTypeTextUrl", "url": URL},
        }]))
    with pytest.raises(ValueError):
        toc.validate_toc_content(toc.input_message_text("abc", [{
            "@type": "textEntity", "offset": 0, "length": 2,
            "type": {"@type": "textEntityTypeTextUrl", "url": "javascript:alert(1)"},
        }]))
    with pytest.raises(ValueError):
        toc.compose_toc(_groups(2), max_units=32)


def test_compose_toc_paginates_within_limit():
    groups = _groups(40)
    document = toc.compose_toc(groups, title="📑 目录", max_units=320)
    assert len(document.pages) > 1
    assert sum(page.entry_count for page in document.pages) == 40
    assert document.pages[0].first_index == 0
    covered = 0
    for number, page in enumerate(document.pages, 1):
        assert toc.utf16_length(page.text) <= 320
        assert page.first_index == covered
        covered += page.entry_count
        assert f"（{number}/{len(document.pages)}）" in page.text.splitlines()[0]
        toc.validate_toc_content(page.input_content())
        links = [e for e in page.entities if e["type"]["@type"] == "textEntityTypeTextUrl"]
        assert len(links) == page.entry_count
        for entity in links:
            assert _slice_utf16(page.text, entity["offset"], entity["length"]).startswith("分组")
    assert covered == 40
    # Numbering continues across pages.
    assert "\n1. 分组1 📺" in document.pages[0].text
    numbering = [match for page in document.pages for match in re.findall(r"(\d+)\. 分组", page.text)]
    assert numbering == [str(index) for index in range(1, 41)]

    # Default 4096 limit: 200 entries fit in one Telegram message or chain cleanly.
    big = toc.compose_toc(_groups(200), max_units=toc.MESSAGE_TEXT_LIMIT)
    assert all(toc.utf16_length(page.text) <= 4096 for page in big.pages)
    assert sum(page.entry_count for page in big.pages) == 200


def test_compose_toc_caps_entities_before_telegram_drops_links():
    # Telegram stores only the first 100 text entities per message. Even when
    # all short entries fit the 4096-char limit, pages must break before the
    # cap so entries past #100 keep their hyperlink.
    groups = [
        toc.TocGroup(key=f"k{i}", title=f"T{i}", message_id=i + 1, url=f"https://t.me/c/1/{i + 1}")
        for i in range(250)
    ]
    options = toc.TocFormatOptions(include_count=False, include_albums=False, time_mode="none")
    document = toc.compose_toc(groups, title="目录", options=options)
    assert sum(toc.utf16_length(page.text) for page in document.pages) < toc.MESSAGE_TEXT_LIMIT
    # 1 bold heading + 99 links = 100 entities per page.
    assert [page.entry_count for page in document.pages] == [99, 99, 52]
    assert [page.first_index for page in document.pages] == [0, 99, 198]
    assert sum(page.entry_count for page in document.pages) == 250
    for page in document.pages:
        assert len(page.entities) <= toc.MAX_MESSAGE_ENTITIES == 100
        links = [e for e in page.entities if e["type"]["@type"] == "textEntityTypeTextUrl"]
        assert len(links) == page.entry_count
        toc.validate_toc_content(page.input_content())
    assert re.findall(r"(\d+)\. T\d+", document.pages[0].text)[-1] == "99"
    assert re.findall(r"(\d+)\. T\d+", document.pages[1].text)[0] == "100"
    assert re.findall(r"(\d+)\. T\d+", document.pages[2].text)[0] == "199"

    # Entries without links do not consume the entity budget.
    plain = [toc.TocGroup(key=f"p{i}", title=f"T{i}", message_id=i + 1) for i in range(150)]
    plain_document = toc.compose_toc(plain, title="目录", options=options)
    assert len(plain_document.pages) == 1 and plain_document.pages[0].entry_count == 150
    assert len(plain_document.pages[0].entities) == 1  # bold heading only

    # The validator refuses payloads Telegram would silently truncate.
    entities = [
        {"@type": "textEntity", "offset": index, "length": 1,
         "type": {"@type": "textEntityTypeBold"}}
        for index in range(101)
    ]
    with pytest.raises(ValueError):
        toc.validate_toc_content(toc.input_message_text("a" * 101, entities))
    toc.validate_toc_content(toc.input_message_text("a" * 100, entities[:100]))


def test_compose_toc_truncates_single_oversized_entry():
    huge = [toc.TocGroup(key="h", title="很长的标题" * 80, message_id=1, url=URL, subtitle="说明" * 20)]
    document = toc.compose_toc(huge, max_units=256)
    assert len(document.pages) == 1
    page = document.pages[0]
    assert toc.utf16_length(page.text) <= 256
    assert page.entry_count == 1 and "…" in page.text
    toc.validate_toc_content(page.input_content())
    assert toc.compose_toc([]).is_empty


# ---------------------------------------------------------------------------
# Chat history extraction
# ---------------------------------------------------------------------------

def _text_message(message_id, date, text, *, album_id=0, topic_id=0, content_type="messageText"):
    if content_type == "messageText":
        content = {"@type": "messageText", "text": {"@type": "formattedText", "text": text, "entities": []}}
    else:
        content = {"@type": content_type, "caption": {"@type": "formattedText", "text": text, "entities": []}}
    message = {
        "@type": "message", "id": message_id, "date": date, "media_album_id": album_id, "content": content,
    }
    if topic_id:
        message["topic_id"] = {"@type": "messageTopicForum", "forum_topic_id": topic_id}
    return message


def test_history_message_parsing_and_grouping():
    assert toc.history_message_from_tdlib(_text_message(1, 100, "  标题行  \n第二行")) == toc.HistoryMessage(
        1, 100, 0, "标题行", "messageText",
    )
    photo = toc.history_message_from_tdlib(_text_message(2, 100, "相册标题\n说明", album_id=7, content_type="messagePhoto"))
    assert photo.album_id == 7 and photo.title == "相册标题"
    assert toc.history_message_from_tdlib({"@type": "message", "id": 3, "content": {"@type": "messageChatAddMembers"}}) is None
    assert toc.history_message_from_tdlib(_text_message(4, 100, "")) == toc.HistoryMessage(4, 100, 0, "", "messageText")

    messages = [
        toc.HistoryMessage(10, 1_700_000_000, 0, "第一条", "messageText"),
        toc.HistoryMessage(12, 1_700_000_100, 77, "相册说明", "messagePhoto"),
        toc.HistoryMessage(13, 1_700_000_100, 77, "", "messageVideo"),
        toc.HistoryMessage(14, 1_700_000_200, 0, "", "messageVideo"),
    ]
    albums = toc.group_history_messages(messages, "album")
    assert [group.message_id for group in albums] == [10, 12, 14]
    assert albums[1].title == "相册说明" and albums[1].count == 2 and albums[1].for_album is True
    assert albums[2].title == "媒体消息" and albums[2].for_album is False
    assert toc.group_history_messages(messages, "day")[0].title.count("-") == 2
    months = toc.group_history_messages(messages, "month")
    assert len(months) == 1 and len(months[0].title) == 7
    with pytest.raises(ValueError):
        toc.group_history_messages(messages, "folder")


def test_extract_history_paginates_filters_topic_and_links():
    calls = []

    def request(query):
        kind = query["@type"]
        if kind == "getChatHistory":
            calls.append(("history", query["from_message_id"], query["limit"]))
            if query["from_message_id"] == 0:
                return {"messages": [
                    _text_message(50, 1_700_000_500, "话题内新消息", topic_id=9),
                    _text_message(49, 1_700_000_490, "其它话题", topic_id=3),
                    _text_message(48, 1_700_000_480, "话题内相册", album_id=5, topic_id=9, content_type="messagePhoto"),
                    _text_message(47, 1_700_000_470, "话题内相册2", album_id=5, topic_id=9, content_type="messageVideo"),
                ]}
            if query["from_message_id"] == 47:
                return {"messages": [
                    _text_message(40, 1_700_000_400, "", topic_id=9, content_type="messageVideo"),
                ]}
            return {"messages": []}
        if kind == "getMessageLink":
            calls.append(("link", query["message_id"], query["in_message_thread"]))
            if query["message_id"] == 47:
                raise TDLibError(404, "not found")
            return {"link": f"https://t.me/c/3495638417/9/{query['message_id']}"}
        raise AssertionError(kind)

    progress = []
    extraction = toc.extract_history_groups(
        request, TOPIC["chat_id"], target=TOPIC, topic_id=9, limit=3, grouping="album",
        progress=progress.append,
    )
    assert extraction.mode == "history" and extraction.scanned == 3
    assert extraction.omitted == 0
    assert [(group.message_id, group.title, group.count) for group in extraction.groups] == [
        (47, "话题内相册2", 2), (50, "话题内新消息", 1),
    ]
    first, second = extraction.groups
    # Album 5's leader (47) has no link from TDLib, so its in-thread fallback URL is used.
    assert first.for_album is True and first.url == "https://t.me/c/3495638417/9/47"
    assert first.subtitle.startswith("2 条消息") and first.date_text
    assert second.for_album is False and second.url == "https://t.me/c/3495638417/9/50"
    assert any("正在生成消息链接" in line or "已提取" in line for line in progress)
    assert calls == [("history", 0, 100), ("link", 47, True), ("link", 50, True)]


# ---------------------------------------------------------------------------
# Sending through TDJsonClient
# ---------------------------------------------------------------------------

class _FakeTextClient:
    def __init__(self, outcomes=None):
        self.sent = []
        self.links = []
        self.outcomes = list(outcomes or [])

    def send_text_message(self, content, *, target=None, timeout=None):
        number = len(self.sent) + 1
        self.sent.append((content, dict(target or {}), timeout))
        if self.outcomes:
            outcome = self.outcomes[number - 1] if number - 1 < len(self.outcomes) else None
            if isinstance(outcome, BaseException):
                raise outcome
        return 900 + number

    def request_target_info(self, query, *, cancelled=None):
        assert query["@type"] == "getMessageLink"
        self.links.append(dict(query))
        if query["message_id"] == 901:
            raise TDLibError(404, "not found")
        return {"link": f"https://t.me/c/3495638417/9/{query['message_id']}"}


def test_send_toc_document_sends_pages_and_reports_links():
    document = toc.compose_toc(_groups(30), title="📑 目录", max_units=420)
    assert len(document.pages) > 1
    client = _FakeTextClient()
    progress = []
    result = toc.send_toc_document(client, document, target=TOPIC, progress=progress.append)
    assert [item["message_id"] for item in result["sent_items"]] == [900 + i for i in range(1, len(document.pages) + 1)]
    assert result["pages"] == len(document.pages) and result["target"]["chat_id"] == TOPIC["chat_id"]
    topic_time = TOPIC["forum_topic_id"]
    assert result["links"][0] == f"https://t.me/c/3495638417/{topic_time}/901"  # fallback on 404
    assert result["links"][1] == "https://t.me/c/3495638417/9/902"  # link returned by TDLib
    for content, target, timeout in client.sent:
        toc.validate_toc_content(content)
        assert target == TOPIC and timeout is None
    assert client.links[0]["in_message_thread"] is True
    assert any("正在发送第" in line for line in progress)

    with pytest.raises(ValueError):
        toc.send_toc_document(client, toc.compose_toc([]), target=TOPIC)
    with pytest.raises(ValueError):
        toc.send_toc_document(client, document, target={"target_mode": "channel", "chat_id": 5})


def test_send_toc_document_handles_unknown_partial_and_cancel():
    document = toc.compose_toc(_groups(30), title="📑 目录", max_units=420)
    assert len(document.pages) >= 2

    unknown = _FakeTextClient([None, SendResultUnknown("timeout", {"succeeded": [], "failed": [], "pending": [1]})])
    with pytest.raises(toc.TocSendUnknown) as caught:
        toc.send_toc_document(unknown, document, target=TOPIC)
    assert len(caught.value.sent) == 1 and "避免重复发送" in str(caught.value)

    rejected = _FakeTextClient([None, SendRequestRejected(403, "Forbidden", None)])
    with pytest.raises(toc.TocPartialSend) as caught:
        toc.send_toc_document(rejected, document, target=TOPIC)
    assert len(caught.value.sent) == 1 and "已确认发送 1 条" in str(caught.value)

    first_rejected = _FakeTextClient([SendRequestRejected(403, "Forbidden", None)])
    with pytest.raises(SendRequestRejected):
        toc.send_toc_document(first_rejected, document, target=TOPIC)

    state = {"stop": False}

    class StopAfterOne(_FakeTextClient):
        def send_text_message(self, content, *, target=None, timeout=None):
            result = super().send_text_message(content, target=target, timeout=timeout)
            state["stop"] = True
            return result

    partial = StopAfterOne()
    with pytest.raises(toc.TocCancelled) as caught:
        toc.send_toc_document(
            partial, document, target=TOPIC, cancelled=lambda: state["stop"],
        )
    assert len(caught.value.sent) == 1 and len(partial.sent) == 1
    assert "2/" in str(caught.value) or "已确认 1" in str(caught.value)


def _bare_client(request, waiter):
    client = object.__new__(TDJsonClient)
    client.request = request
    client.wait_for_send_results = waiter
    client._raise_if_cancelled = lambda: None
    client._target_identity = lambda: dict(TOPIC)
    return client


def test_tdlib_client_send_text_message_confirms_and_validates():
    content = toc.compose_toc(_groups(2)).pages[0].input_content()
    queries = []

    def request(query):
        queries.append(query)
        assert query["@type"] == "sendMessage"
        return {"@type": "message", "id": 55, "chat_id": query["chat_id"],
                "sending_state": {"@type": "messageSendingStatePending"}}

    waits = []

    def waiter(messages, **kwargs):
        waits.append((messages[0]["id"], kwargs["chat_id"]))
        return {"status": CONFIRMED, "succeeded": [55], "failed": [], "pending": []}

    client = _bare_client(request, waiter)
    assert client.send_text_message(content, target=TOPIC) == 55
    assert queries[0]["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": TOPIC["forum_topic_id"]}
    assert queries[0]["reply_to"] is None and queries[0]["input_message_content"] is content
    assert waits == [(55, TOPIC["chat_id"])]

    client = _bare_client(request, waiter)
    assert client.send_text_message(content, target=CHANNEL) == 55
    assert queries[1]["topic_id"] is None and queries[1]["chat_id"] == CHANNEL["chat_id"]
    assert waits == [(55, TOPIC["chat_id"]), (55, CHANNEL["chat_id"])]

    # Pending confirmation that never succeeds is ambiguous, not a success.
    client = _bare_client(request, lambda messages, **kw: {
        "status": "UNKNOWN", "succeeded": [], "failed": [], "pending": [55],
    })
    with pytest.raises(SendResultUnknown) as caught:
        client.send_text_message(content, target=TOPIC)
    assert caught.value.message_id == 55


def test_tdlib_client_send_text_message_returns_confirmed_id_not_temporary_id():
    content = toc.input_message_text("目录")
    temp_id, final_id = 16777217, 4242

    def request(query):
        return {"@type": "message", "id": temp_id, "chat_id": query["chat_id"],
                "sending_state": {"@type": "messageSendingStatePending"}}

    def waiter(messages, **kwargs):
        assert messages[0]["id"] == temp_id
        return {"status": CONFIRMED, "succeeded": [final_id], "failed": [], "pending": []}

    client = _bare_client(request, waiter)
    assert client.send_text_message(content, target=TOPIC) == final_id

    # A confirmation carrying an unexpected number of ids is still ambiguous.
    ambiguous = _bare_client(request, lambda messages, **kw: {
        "status": CONFIRMED, "succeeded": [final_id, 4243], "failed": [], "pending": [],
    })
    with pytest.raises(SendResultUnknown) as caught:
        ambiguous.send_text_message(content, target=TOPIC)
    assert caught.value.message_id == temp_id


def test_tdlib_client_send_text_message_maps_permission_errors():
    content = toc.input_message_text("目录")
    for message in ("CHAT_WRITE_FORBIDDEN", "Not enough rights to send text messages"):
        def request(query, text=message):
            raise TDLibError(403, text)

        client = _bare_client(request, lambda messages, **kw: {})
        with pytest.raises(SendRequestRejected) as caught:
            client.send_text_message(content, target=TOPIC)
        assert "权限" in str(caught.value)

    def topic_error(query):
        raise TDLibError(400, "TOPIC_ID_INVALID")

    with pytest.raises(SendRequestRejected) as caught:
        _bare_client(topic_error, lambda messages, **kw: {}).send_text_message(content, target=TOPIC)
    assert "话题" in str(caught.value)

    def missing_chat(query):
        raise TDLibError(400, "Chat not found")

    with pytest.raises(SendRequestRejected) as caught:
        _bare_client(missing_chat, lambda messages, **kw: {}).send_text_message(content, target=TOPIC)
    assert "找不到目标聊天" in str(caught.value)

    bad = _bare_client(lambda query: None, lambda messages, **kw: {})
    for invalid in (
        {"@type": "inputMessagePhoto"},
        toc.input_message_text("   "),
        toc.input_message_text("x" * 4097),
        {"@type": "inputMessageText", "text": {"@type": "formattedText", "text": "x", "entities": "bad"}},
        toc.input_message_text("abc", [{"@type": "textEntity", "offset": 0, "length": 1, "type": {"@type": "textEntityTypeTextUrl", "url": "ftp://x"}}]),
    ):
        with pytest.raises(InvalidTDLibInputPayload):
            bad.send_text_message(invalid, target=TOPIC)


# ---------------------------------------------------------------------------
# GUI page and worker
# ---------------------------------------------------------------------------

def _page_extraction(tmp_path) -> toc.TocExtraction:
    db_path = _make_database(tmp_path / "uploader.db")
    return toc.extract_local_groups(db_path, target=CHANNEL, grouping="album", request=None)


def test_toc_worker_reports_result_failure_and_cancel(qt_app):
    from tdlib_media_uploader.gui.toc_worker import TocWorker

    completed, failed, cancelled = [], [], []
    worker = TocWorker(lambda report, is_cancelled, token, ui: (report("步 1"), {"ok": True})[1])
    worker.completed.connect(completed.append)
    worker.run()
    assert worker.result == {"ok": True} and len(completed) == 1

    def boom(report, is_cancelled, token, ui):
        raise RuntimeError("网络不可用")

    failed_worker = TocWorker(boom)
    failed_worker.failed.connect(failed.append)
    failed_worker.run()
    assert failed == ["网络不可用"] and failed_worker.result is None

    def stop_me(report, is_cancelled, token, ui):
        error = toc.TocCancelled("已停止发送")
        error.sent = [{"page": 1, "message_id": 1, "link": "https://t.me/c/1/2"}]
        raise error

    cancel_worker = TocWorker(stop_me)
    cancel_worker.cancelled.connect(cancelled.append)
    cancel_worker.run()
    assert cancelled[0]["message"] == "已停止发送" and len(cancelled[0]["sent"]) == 1
    cancel_worker.request_stop()
    assert cancel_worker.cancel_event.is_set() and cancel_worker.cancel_token.is_cancelled()


def test_toc_page_extract_preview_send_flow(qt_app, tmp_path):
    from PySide6.QtCore import Qt
    from tdlib_media_uploader.gui.pages.toc import TocPage

    page = TocPage()
    page.resize(1080, 900)
    page.show()
    qt_app.processEvents()
    assert not page.update_ids_edit.isVisible()
    assert not page.fetch_existing_button.isVisible()
    assert abs(
        page.publish_mode_combo.geometry().center().y()
        - page.send_button.geometry().center().y()
    ) <= 2
    events = []
    page.extract_requested.connect(lambda: events.append("extract"))
    page.send_requested.connect(lambda: events.append("send"))
    page.pick_source_requested.connect(lambda mode: events.append(("pick-source", mode)))
    page.pick_dest_requested.connect(lambda mode: events.append(("pick-dest", mode)))
    page.stop_requested.connect(lambda: events.append("stop"))

    assert page.step_rail.state_text(0) == "active"
    assert not page.send_button.isEnabled()
    page._request_extract()
    assert events == [] and "请先选择来源" in page.step1_status.text()

    page.set_source_choices([
        {"target": CHANNEL, "names": {"chat_title": "SHOMOCUM(目录)"}, "records": 3,
         "label": "SHOMOCUM(目录) · 频道 · 3 条记录"},
        {"target": TOPIC, "names": {"chat_title": "群组"}, "records": 0},
    ])
    assert page.source_combo.count() == 2 and page.source_selected() == CHANNEL
    assert page.step_rail._hints[0] == "已选择来源"
    page.extract_button.click()
    assert events == ["extract"]
    page.pick_channel_button.click()
    page.pick_group_button.click()
    assert events[-2:] == [("pick-source", "channel"), ("pick-source", "forum_topic")]
    qt_app.processEvents()

    extraction = _page_extraction(tmp_path)
    page.apply_extract_result(extraction)
    qt_app.processEvents()
    assert page.entries_tree.topLevelItemCount() == extraction.count
    assert page.chip_groups.value.text() == "2" and page.chip_selected.value.text() == "2"
    assert page.chip_pages.value.text() == "1"
    text = page.preview_edit.toPlainText()
    assert "📑 目录" in text and "共 2 组 · SHOMOCUM(目录)" in text and "https://t.me" not in text
    assert page.send_button.isEnabled()
    assert page.step_rail.state_text(0) == "done" and page.step_rail.state_text(1) == "done"
    assert page.step_rail.state_text(2) == "active"

    # Unchecking updates the preview and numbering.
    first = page.entries_tree.topLevelItem(0)
    first.setCheckState(0, Qt.CheckState.Unchecked)
    qt_app.processEvents()
    assert page.chip_selected.value.text() == "1"
    assert "共 1 组" in page.preview_edit.toPlainText()
    assert "\n1. " in page.preview_edit.toPlainText()
    page.select_none_button.click()
    assert page.chip_selected.value.text() == "0" and not page.send_button.isEnabled()
    assert page.step_rail.state_text(1) == "active"
    page.select_all_button.click()
    assert page.chip_selected.value.text() == "2" and page.send_button.isEnabled()

    # Title edits and destination selection flow into the composed document.
    page.title_edit.setText("📚 片单目录")
    assert page.preview_edit.toPlainText().startswith("📚 片单目录")
    page.same_dest_check.setChecked(False)
    assert not page.send_button.isEnabled()
    assert page.dest_label.text().startswith("尚未选择")
    page.pick_dest_requested.emit("forum_topic")
    assert page.same_dest_check.isChecked() is False
    page.set_dest_target(TOPIC, {"chat_title": "群组", "topic_name": "话题"})
    assert page.effective_dest()[0]["chat_id"] == TOPIC["chat_id"]
    assert "群组 / 话题" in page.dest_label.text() and page.send_button.isEnabled()
    page.same_dest_check.setChecked(True)
    assert page.effective_dest()[0] == CHANNEL

    page.send_button.click()
    assert events[-1] == "send"
    assert page.document.pages[0].text.startswith("📚 片单目录")

    page.set_busy(True, "send")
    qt_app.processEvents()
    assert page.stop_button.isVisible() and not page.send_button.isEnabled() and not page.extract_button.isEnabled()
    assert page.step_rail.state_text(2) == "active" and "正在发送" in page.step_rail._hints[2]
    page.set_worker_progress("正在发送第 1/1 条目录消息…")
    assert "正在发送" in page.send_status.text()
    page.stop_button.click()
    assert events[-1] == "stop"
    page.set_busy(False)
    page.apply_send_result({"message_ids": [1], "links": ["https://t.me/c/6047192703/10"]})
    assert "已发送 1 条目录消息" in page.send_status.text() and "https://t.me" in page.send_status.text()

    assert page.refresh_theme() is None
    assert not page.grab().isNull()


def test_toc_page_mode_switches_grouping_options(qt_app):
    from tdlib_media_uploader.gui.pages.toc import TocPage

    page = TocPage()
    assert page.current_mode() == "local" and page.current_grouping() == "album"
    assert not page.limit_spin.isVisibleTo(page)
    model = page.grouping_combo.model()
    assert all(model.item(i).isEnabled() for i in range(page.grouping_combo.count()))
    page.grouping_combo.setCurrentIndex(page.grouping_combo.findData("folder"))
    assert page.current_grouping() == "folder"

    page.mode_combo.setCurrentIndex(page.mode_combo.findData("history"))
    qt_app.processEvents()
    assert page.current_mode() == "history" and page.current_grouping() == "album"
    enabled = {
        page.grouping_combo.itemData(i): model.item(i).isEnabled()
        for i in range(page.grouping_combo.count())
    }
    assert enabled == {"album": True, "day": True, "month": True, "folder": False, "kind": False}
    assert page.limit_spin.isVisibleTo(page) and page.history_limit() == toc.DEFAULT_HISTORY_LIMIT
    page.mode_combo.setCurrentIndex(page.mode_combo.findData("local"))
    qt_app.processEvents()
    assert model.item(page.grouping_combo.findData("folder")).isEnabled()


def test_sidebar_home_and_icon_expose_directory_feature(qt_app, tmp_path):
    from tdlib_media_uploader.gui.components.sidebar import NAV_GROUPS, NAV_ITEMS
    from tdlib_media_uploader.gui.icons import get_svg_pixmap
    from tdlib_media_uploader.gui.pages.home import HomePage
    from tdlib_media_uploader.gui.preferences import UiPreferences
    from tdlib_media_uploader.gui.components.sidebar import NavigationSidebar

    assert ("消息管理", "messages", "telegram") in NAV_ITEMS
    assert ("目录消息", "toc", "toc") not in NAV_ITEMS
    assert ("编辑标题", "title", "title") not in NAV_ITEMS
    routes = {route[0]: route for _, routes in NAV_GROUPS for route in routes}
    assert routes["messages"] == ("messages", "消息管理", "telegram")
    groups = {name: {route[0] for route in routes} for name, routes in NAV_GROUPS}
    # Directory messages and title editing are merged into the workspace group.
    assert {"messages", "dashboard", "upload", "task"} <= groups["工作区"]
    assert {"inflight", "history"} <= groups["核对与记录"]
    sidebar = NavigationSidebar(preferences=UiPreferences(tmp_path / "prefs.json"))
    assert sidebar._nav_rows["messages"] < sidebar._nav_rows["inflight"] < sidebar._nav_rows["settings"]
    assert not get_svg_pixmap("toc", 16).isNull()
    assert not get_svg_pixmap("title", 16).isNull()

    page = HomePage()
    opened = []
    page.open_messages.connect(lambda: opened.append("messages"))
    page.messages_button.click()
    assert opened == ["messages"]


# ---------------------------------------------------------------------------
# Main window wiring
# ---------------------------------------------------------------------------

def test_main_window_registers_directory_page_and_sources(monkeypatch, tmp_path):
    from tdlib_media_uploader.config import paths as config_paths
    from tdlib_media_uploader.gui import main_window as mw
    from tdlib_media_uploader.gui.preferences import UiPreferences

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_database(data_dir / "uploader.db")
    monkeypatch.setattr(config_paths, "DATA_DIR", data_dir)
    monkeypatch.setattr(mw, "DATA_DIR", data_dir)
    monkeypatch.setattr(config_paths, "HISTORY_PATH", data_dir / "history.json")
    monkeypatch.setattr(mw, "DATA_DIR", data_dir)

    window = mw.MainWindow(preferences=UiPreferences(tmp_path / "ui.json"))
    try:
        assert window.message_manager is window.stack.widget(window.sidebar_rows["messages"])
        assert window.message_manager.toc_page is window.toc_page
        assert window.message_manager.title_page is window.title_page
        assert window.sidebar_rows["messages"] == 3 and window.sidebar_rows["toc"] == 3
        assert window.sidebar_rows["title"] == 3
        assert window.sidebar_rows["inflight"] == 4 and window.sidebar_rows["history"] == 5
        assert window.sidebar_rows["settings"] == 6
        combo = window.toc_page.source_combo
        assert combo.count() == 2
        labels = [combo.itemText(index) for index in range(combo.count())]
        assert any("SHOMOCUM" not in label and "频道" in label and "4 条记录" in label for label in labels)
        window.home.messages_button.click()
        assert window.sidebar.currentRow() == window.sidebar_rows["messages"]
        assert window.message_manager is window.stack.currentWidget()
        assert window.message_manager.current_tab() == "toc"
        window.home.open_toc.emit()
        assert window.message_manager.current_tab() == "toc"
        assert window.toc_page is window.message_manager.stack.currentWidget()
        window.home.open_title.emit()
        assert window.message_manager.current_tab() == "title"
        assert window.title_page is window.message_manager.stack.currentWidget()
        assert window.title_page.source_combo.count() == 2
    finally:
        window.queue.closing = True
        window.queue.finish_after_wait()
        window.deleteLater()
