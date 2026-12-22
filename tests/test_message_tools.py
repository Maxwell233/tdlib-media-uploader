from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from conftest import task_for
from test_telegram_targets import TelegramDirectory
from tdlib_media_uploader.gui.dialogs.target_picker import TargetPicker
from tdlib_media_uploader.gui.dialogs.caption_dialog import CaptionEditDialog
from tdlib_media_uploader.gui.pages.messages import MessagesPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.telegram.catalog import caption_change, entry, pages_for
from tdlib_media_uploader.telegram.message_actions import Records, apply_changes, incremental, publish, restore
from tdlib_media_uploader.telegram.message_history import read_groups
from tdlib_media_uploader.telegram.rich_text import formatted, entity, units
from tdlib_media_uploader.upload.queue import UploadTask
from tdlib_media_uploader.upload.engine import UploadEngine

SOURCE = dict(chat_id=-1001, forum_topic_id=42)
OPTIONS = dict(group="日期", descending=False, template="{index}. {title}", heading="📑",
               kind="全部媒体", titles="全部标题", fallback="filename")


def active():
    return False


def video(mid, album="0", title="", filename="课程.01.mp4"):
    return dict(id=mid, chat_id=-1001, date=1720000000, media_album_id=album,
                topic_id=dict(forum_topic_id=42),
                content={"@type": "messageVideo", "caption": formatted(title), "show_caption_above_media": True,
                         "video": dict(file_name=filename, duration=49, video=dict(id=mid))})


class Client:
    caption_length_limit = 1024

    def __init__(self):
        self.items = {4: video(4, "777"), 3: video(3, "777"), 2: video(2, title="🧪 示例"), 1: video(1)}
        self.calls = []
        self.texts = {}
        self.account = 12

    def request(self, q, **kwargs):
        self.calls.append(q)
        method = q["@type"]
        mid = q.get("message_id")
        if method == "getMe":
            return dict(id=self.account)
        if method == "getChat":
            return {"type": {"@type": "chatTypeSupergroup", "supergroup_id": 1, "is_channel": False}}
        if method == "getSupergroup":
            return {"status": {"@type": "chatMemberStatusCreator"}}
        if method == "getForumTopic":
            return dict(info=dict(name="话题一", forum_topic_id=42))
        if method in {"getForumTopicHistory", "getChatHistory"}:
            ids = sorted((i for i in self.items if i <= (q["from_message_id"] or 999)), reverse=True)
            return dict(messages=[self.items[i] for i in ids[:2 if q["from_message_id"] else 1]])
        if method == "getMessageProperties":
            return dict(can_get_link=True, can_be_edited=True)
        if method == "getOption":
            return dict(value="4096")
        if method == "getMessageLink":
            return dict(link=f"https://t.me/c/1/{mid}", is_public=False)
        if method == "getMessage":
            return self.texts[mid] if mid in self.texts else self.items[mid]
        if method == "editMessageCaption":
            assert kwargs["retry_rate_limit"] is False
            self.items[mid]["content"]["caption"] = q["caption"]
            return self.items[mid]
        if method in {"sendMessage", "editMessageText"}:
            if method == "sendMessage":
                assert q["topic_id"]["forum_topic_id"] == 42
                mid = 100 + len(self.texts)
            self.texts[mid] = dict(id=mid, content=dict(text=q["input_message_content"]["text"]))
            return self.texts[mid]
        raise AssertionError(q)

    def wait_for_send_results(self, messages, **kwargs):
        return dict(succeeded=[messages[0]["id"]])


def test_group_pagination_and_entity_offsets():
    client = Client()
    groups = read_groups(client, SOURCE, active)
    assert [[m.id for m in g.items] for g in groups] == [[3, 4], [2], [1]]
    assert [q["for_album"] for q in client.calls if q["@type"] == "getMessageLink"] == [True, False, False]
    assert len(read_groups(client, SOURCE, active, maximum=1)[0].items) == 2
    assert len(read_groups(client, SOURCE, active, single=True)) == 4
    rows = [entry(g, g.label("filename")) for g in groups]
    pages = pages_for(rows, OPTIONS, 35)
    assert len(pages) >= 2
    for page in pages:
        assert len(page["text"]) <= 35
        for e in page["entities"]:
            buf = page["text"].encode("utf-16-le")
            label = buf[2*e["offset"]:2*(e["offset"]+e["length"])].decode("utf-16-le")
            assert label in page["text"].splitlines()
    with pytest.raises(ValueError):
        pages_for(rows, dict(OPTIONS, template="{title.__class__}"), 100)


def test_update_and_conflict(tmp_path):
    c = Client()
    db = Records(tmp_path / "records")
    groups = read_groups(c, SOURCE, active)
    rows = [entry(g, g.label("filename")) for g in groups]
    plan = dict(account=12, cursor=3, source=SOURCE, target=SOURCE, entries=rows, settings=OPTIONS)
    result = publish(c, db, plan, pages_for(rows, OPTIONS, 4096), active)
    assert result["sent"][0]["id"] == 100
    c.items[5] = video(5, title="新视频")
    updated, pages = incremental(c, result, active, lambda _: None)
    assert len(updated["entries"]) == 4
    saved = publish(c, db, updated, pages, active)
    assert len(c.texts) == 1
    assert "新视频" in c.texts[100]["content"]["text"]["text"]
    assert db.list("catalog") == [saved]
    c.texts[100]["content"]["text"] = formatted("手工修改")
    with pytest.raises(ValueError, match="已被修改"):
        publish(c, db, saved, pages, active)
    c.account = 15
    with pytest.raises(ValueError, match="账号"):
        publish(c, db, saved, pages, active)


def test_caption_backup_restore_and_guard(tmp_path):
    c = Client()
    db = Records(tmp_path / "records")
    opts = dict(policy="仅补空标题", template="{numbered_filenames}")
    groups = read_groups(c, SOURCE, active)
    assert not caption_change(groups[1], opts, 1024)[0]
    change, _ = caption_change(groups[0], opts, 1024)
    assert change.new["text"] == "1. 课程.01\n2. 课程.01"
    c.items[4]["content"]["caption"] = formatted("刚改过")
    apply_changes(c, db, 12, [change], active, lambda _: None)
    assert not db.list("caption")
    c.items[4]["content"]["caption"] = formatted("")
    apply_changes(c, db, 12, [change], active, lambda _: None)
    record = db.list("caption")[0]
    assert record["state"] == "已修改" and record["above"]
    assert c.items[4]["content"]["caption"] == formatted("")
    restore(c, db, record)
    assert c.items[3]["content"]["caption"] == formatted("")
    with pytest.raises(ValueError):
        restore(c, db, record)


@pytest.mark.parametrize("kind", ["image", "mixed", "video"])
def test_rich_queue_end_to_end(qt_app, kind, tmp_path):
    dialog = CaptionEditDialog("🧪", "*标题*", mode="markdown_v2")
    assert dialog.preview.toPlainText() == "🧪 · 标题"
    task = task_for(tmp_path, kind=kind)
    preview = task.preview()
    draft = dict(text="🧪 · *标题*", custom_text="*标题*", mode="markdown_v2")
    preview["groups"] = [dict(album_plans=[dict(key=task.plans[0].key, caption=draft)])]
    updated = UploadTask.from_preview(kind, preview, SimpleNamespace(**{kind.upper()+"_CAPTION_INCLUDE_FILENAMES": True}))
    restored = UploadTask.from_record(updated.to_record())
    plan = restored.execution_plans()[0]
    assert plan.caption.startswith("🧪 · 标题\n")
    result = UploadEngine._send(lambda contents, **_: contents, [{}], plan, SimpleNamespace(metadata={}, target={}))
    assert result[0]["caption"]["entities"] == [entity("Bold", units("🧪 · "), 2)]
    raw = updated.to_record()
    raw["plans"][0]["caption_entities"][0]["offset"] = 1
    with pytest.raises(ValueError):
        UploadTask.from_record(raw)
    del raw["plans"][0]["caption_entities"]
    with pytest.raises(ValueError, match="清单已变化"):
        UploadTask.from_record(raw)
    legacy = task.to_record()
    assert "caption_entities" not in legacy["plans"][0]
    assert UploadTask.from_record(legacy).to_record() == legacy


@pytest.mark.parametrize("mode", ["channel", "forum_topic", "supergroup", "chat"])
def test_double_click(qt_app, pump, tmp_path, mode):
    client = TelegramDirectory()
    session = SimpleNamespace(target_client=lambda _: client)
    picker = TargetPicker(session, None, UiPreferences(tmp_path / "ui.json"), lambda: False, target_mode=mode)
    picker.show()
    for _ in range(2 if mode == "forum_topic" else 1):
        pump(lambda: picker._worker is None)
        widget = picker.results
        point = widget.visualItemRect(widget.item(0)).center()
        QTest.mouseClick(widget.viewport(), Qt.MouseButton.LeftButton, pos=point)
        assert not picker.selection
        QTest.mouseDClick(widget.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qt_app.processEvents()
    assert picker.selection[0]["target_mode"] == mode


def test_management_scan_and_send(qt_app, pump, monkeypatch):
    c = Client()
    session = SimpleNamespace(target_client=lambda cfg: c, acquire=lambda *a, **k: nullcontext(c))
    host = SimpleNamespace(telegram_session=session, worker=None, _target_editor_open=False,
                           _cache_clear_worker=None, _update_disconnect_button=lambda: None,
                           queue=SimpleNamespace(schedule=lambda: None))
    page = MessagesPage(host)
    page.source = SOURCE
    page._scan()
    pump(lambda: page.worker is None)
    assert page.catalog.rowCount() == 3, page.status.text()
    monkeypatch.setattr(page, "_confirm", lambda *args: True)
    page.catalog.item(0, 2).setText("保留我的目录标题")
    page.order.setCurrentIndex(1)
    assert page.catalog.item(2, 2).text() == "保留我的目录标题"
    page.auto.setChecked(True)
    page._preview(False)
    pump(lambda: page.worker is None)
    assert len(c.texts) == 1, page.status.text()
    c.items[5] = video(5, title="新增")
    page.after_upload(dict(SOURCE, forum_topic_id=43))
    assert page.worker is None
    page.after_upload(SOURCE)
    pump(lambda: page.worker is None)
    assert "新增" in c.texts[100]["content"]["text"]["text"]
    assert "保留我的目录标题" in c.texts[100]["content"]["text"]["text"]
    page.tabs.setCurrentIndex(1)
    page._apply()
    pump(lambda: page.worker is None)
    assert len(page.records.list("caption")) == 2, page.status.text()
    page.tabs.setCurrentIndex(2)
    assert page.history.rowCount() == 3


def test_flood_rechecks_and_does_not_repeat_unknown_write(tmp_path):
    from tdlib_media_uploader.telegram.tdlib_common import TDLibError

    class Limited(Client):
        count = 0

        def request(self, q, **kwargs):
            if q["@type"] == "editMessageCaption":
                self.count += 1
                if self.count == 1:
                    raise TDLibError(429, "retry after 1", response_received=True)
                super().request(q, **kwargs)
                raise TimeoutError("确认超时")
            return super().request(q, **kwargs)

        def _wait_for_retry(self, delay):
            assert delay == 1
            return True

    c = Limited()
    records = Records(tmp_path / "log")
    change, _ = caption_change(read_groups(c, SOURCE, active)[0],
                               dict(template="{first_filename}", policy="仅补空标题"), 1024)
    apply_changes(c, records, 12, [change], active, lambda _: None)
    assert c.count == 2 and records.list("caption")[0]["state"] == "已修改"


def test_unconfirmed_directory_not_retried(tmp_path):
    c = Client()
    records = Records(tmp_path / "log")
    rows = [entry(g, g.label("filename")) for g in read_groups(c, SOURCE, active)]
    plan = dict(account=12, cursor=3, source=SOURCE, target=SOURCE, entries=rows, settings=OPTIONS)
    pages = pages_for(rows, OPTIONS, 4096)
    c.wait_for_send_results = lambda *a, **k: dict(succeeded=[])
    with pytest.raises(RuntimeError, match="未确认"):
        publish(c, records, plan, pages, active)
    pending = records.list("catalog")[0]
    assert pending["pending"] == 1 and not pending["auto"]
    with pytest.raises(ValueError):
        publish(c, records, pending, pages, active)
    assert len(c.texts) == 1


def test_rich_entities_and_invalid_syntax(qt_app):
    from tdlib_media_uploader.telegram.rich_text import parse_caption
    text = "*粗体* _斜体_ __下划线__ ~删除线~ ||剧透|| [链接](https://telegram.org) " + chr(96) + "code" + chr(96)
    text += "\n>引用\n![👍](tg://emoji?id=5368324170671202286)"
    parsed = parse_caption(text, text, "markdown_v2")
    assert {e["type"]["@type"].removeprefix("textEntityType") for e in parsed["entities"]} == {
        "Bold", "Italic", "Underline", "Strikethrough", "Spoiler", "TextUrl", "Code", "BlockQuote", "CustomEmoji"}
    dialog = CaptionEditDialog("A._", "未转义.", mode="markdown_v2")
    assert not dialog.save_button.isEnabled()
    dialog.custom_edit.selectAll()
    dialog.buttons["转义"].click()
    assert dialog.save_button.isEnabled()
    assert dialog.preview.toPlainText() == "A._ · 未转义."


def test_append_preserves_entities_and_missing_files_are_skipped():
    c = Client()
    c.items[2]["content"]["caption"] = formatted("🧪 示例", [entity("Bold", 0, 2)])
    c.items[1]["content"]["video"]["file_name"] = ""
    opts = dict(template="{filenames}", policy="追加")
    groups = read_groups(c, SOURCE, active)
    change, _ = caption_change(groups[1], opts, 1024)
    assert change.new["entities"] == [entity("Bold", 0, 2)]
    assert change.new["text"] == "🧪 示例\n\n课程.01"
    assert caption_change(groups[2], opts, 1024)[0] is None
    with pytest.raises(InterruptedError):
        read_groups(c, SOURCE, lambda: True)
