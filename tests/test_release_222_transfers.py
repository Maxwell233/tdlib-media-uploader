"""Protocol and UI checks for protected downloads, copy, routing and edits."""

from pathlib import Path
from unittest.mock import Mock
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from test_release_222 import Client, video, running
from test_ui_refresh_regressions import window as window
from tdlib_media_uploader.core import archive
from tdlib_media_uploader.telegram import transfers, forward_plan, forward_content
from tdlib_media_uploader.telegram.tdlib_common import TDLibError
from tdlib_media_uploader.telegram.rich_text import formatted, entity
from tdlib_media_uploader.gui.dialogs import forward_options

SOURCE = dict(chat_id=-1)
DEFAULT = dict(chat_id=-2)
TOPIC = dict(chat_id=-3, forum_topic_id=17)
RULE = dict(field="text", value="Keyword", target=TOPIC)


def text_message(mid, text):
    return dict(
        id=mid,
        chat_id=-1,
        date=1710000000,
        content={"@type": "messageText", "text": formatted(text)},
    )


class Fake(Client):
    def __init__(self, tmp):
        super().__init__(tmp)
        self.sends = []
        self.protected = True
        self.responses = []
        for m in self.messages:
            m["content"]["video"]["video"]["local"] = dict(can_be_downloaded=True)

    def request_target_info(self, q, cancelled=None):
        kind = q["@type"]
        if kind == "getChat":
            return dict(id=-1, has_protected_content=self.protected)
        if kind == "getMessageLinkInfo":
            return dict(message=self.messages[0])
        if kind in {"sendMessage", "sendMessageAlbum", "forwardMessages"}:
            self.sends.append(q)
            if self.responses:
                result = self.responses.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result
            count = len(q.get("message_ids") or q.get("input_message_contents") or [1])
            rows = [
                dict(chat_id=q["chat_id"], id=201 + i, topic_id=q.get("topic_id"))
                for i in range(count)
            ]
            return rows[0] if kind == "sendMessage" else dict(messages=rows)
        return super().request_target_info(q, cancelled)

    def restrict(self):
        self.props.update(
            can_be_saved=False, can_be_copied=False, can_be_forwarded=False
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "options", lambda: dict(min_gb=0, min_percent=0))
    return Fake(tmp_path), transfers.Journal(tmp_path / "jobs.db")


def job(c, j, items=None, **kwargs):
    opts = dict(
        source=SOURCE, account=7, mode="auto", fallback=True, target=DEFAULT, interval=0
    )
    opts.update(kwargs)
    return j.add(opts, items or [transfers.describe(m) for m in c.messages])


def run(c, j, task):
    return transfers.run(c, j, task, running, lambda _: None)


@pytest.mark.parametrize(
    "protected,flags,expected",
    [
        (True, {}, "done"),
        (True, {"authorized_protected": False}, "done"),
        (False, {"authorized_protected": True}, "failed"),
        (False, {}, "failed"),
    ],
)
def test_protected_files(env, tmp_path, protected, flags, expected):
    c, j = env
    c.restrict()
    c.protected = protected
    t = job(
        c,
        j,
        mode="download",
        directory=str(tmp_path / "downloads"),
        **flags,
    )
    assert run(c, j, t) == {expected: 2}
    assert len(list((tmp_path / "downloads").iterdir())) == (
        2 if expected == "done" else 0
    )


@pytest.mark.parametrize("case", ["secret", "expired", "missing", "noaccess", "paid"])
def test_unavailable_media_is_not_downloaded(env, tmp_path, case):
    c, j = env
    c.messages = c.messages[:1]
    raw = c.messages[0]
    c.restrict()
    if case == "secret":
        raw["content"]["is_secret"] = True
    if case == "expired":
        raw["self_destruct_type"] = {"@type": "messageSelfDestructTypeImmediately"}
    if case == "missing":
        raw["content"]["video"]["video"]["remote"] = {}
    if case == "noaccess":
        raw["content"]["video"]["video"]["local"]["can_be_downloaded"] = False
    if case == "paid":
        raw["content"] = {"@type": "messagePaidMedia"}
    t = job(
        c,
        j,
        mode="download",
        directory=str(tmp_path / "downloads"),
    )
    assert run(c, j, t) == {"failed": 1}
    assert not any(q["@type"] == "downloadFile" for q in c.calls)


def test_by_links_dedupe_and_scope(env):
    c, j = env
    links = ["https://t.me/c/1/1", "https://t.me/c/1/1?single"]
    user, items = transfers.linked(c, SOURCE, links, running, print, download=True)
    assert user == 7 and [i["mid"] for i in items] == [2]
    with pytest.raises(ValueError):
        transfers.linked(c, TOPIC, links, running, print, download=False)


def test_explicit_rejections_fall_back_as_one_album(env):
    c, j = env
    c.responses = [
        TDLibError(400, "CHAT_FORWARDS_RESTRICTED", response_received=True),
        TDLibError(400, "MESSAGE_COPY_FORBIDDEN", response_received=True),
    ]
    assert run(c, j, job(c, j)) == {"done": 2}
    direct, copy, send = c.sends
    assert not direct["send_copy"] and copy["send_copy"]
    assert send["@type"] == "sendMessageAlbum"
    inputs = send["input_message_contents"]
    assert [i["video"]["@type"] for i in inputs] == ["inputVideo"] * 2
    assert [Path(i["video"]["video"]["path"]).name for i in inputs] == [
        "clip.mp4",
        "clip.mp4",
    ]
    assert all(not Path(i["video"]["video"]["path"]).exists() for i in inputs)


def test_partial_rejection_falls_back_only_for_null(env):
    c, j = env
    c.responses = [dict(messages=[dict(id=123, chat_id=-2), None])]
    assert run(c, j, job(c, j)) == {"done": 2}
    assert [q["message_ids"] for q in c.sends] == [[1, 2], [2]]
    assert c.sends[1]["send_copy"]


def test_no_fallback_after_uncertain_delivery(env):
    c, j = env
    t = job(c, j)
    c.responses = [TimeoutError()]
    with pytest.raises(TimeoutError):
        run(c, j, t)
    with pytest.raises(ValueError):
        run(c, transfers.Journal(j.path), t)
    assert len(c.sends) == 1 and {r[1] for r in j.rows(t)} == {"unknown"}


def test_target_refusal_is_not_copy_signal(env):
    c, j = env
    c.responses = [TDLibError(403, "CHAT_WRITE_FORBIDDEN", response_received=True)]
    assert run(c, j, job(c, j)) == {"failed": 2}
    assert len(c.sends) == 1


@pytest.mark.parametrize("by", ["current_user", "other_user"])
def test_protected_message_in_regular_chat(env, tmp_path, by):
    c, j = env
    c.restrict()
    c.protected = False
    c.props[f"has_protected_content_by_{by}"] = True
    t = job(c, j, mode="download", directory=str(tmp_path / "downloads"))
    assert run(c, j, t) == {"done": 2}


def test_protected_album_edit_and_route(env):
    c, j = env
    c.restrict()
    c.messages[0]["content"]["caption"] = formatted("keyword · first")
    items = [transfers.describe(m) for m in c.messages]
    rules = [RULE, dict(field="kind", value="messageVideo", target=DEFAULT)]
    selected = forward_plan.plan(
        items,
        DEFAULT,
        rules,
        dict(find="first", replace="last", template="🎬 {text}"),
        {},
    )
    assert all(r["rule"] == 1 for r in selected)
    t = job(c, j, selected)
    selected[0]["destination"]["chat_id"] = -90
    assert run(c, transfers.Journal(j.path), t) == {"done": 2}
    (q,) = c.sends
    assert q["chat_id"] == -3 and q["topic_id"]["forum_topic_id"] == 17
    assert [p["caption"]["text"] for p in q["input_message_contents"]] == [
        "",
        "🎬 keyword · last",
    ]
    assert c.messages[0]["content"]["caption"]["text"] == "keyword · first"


def test_rewrite_text_preserves_unmodified_entities(env):
    c, j = env
    c.messages = [text_message(1, "hi"), text_message(2, "keyword")]
    c.messages[0]["content"]["text"] = formatted("hi", [entity("Bold", 0, 2)])
    items = [transfers.describe(m) for m in c.messages]
    selected = forward_plan.plan(
        items, DEFAULT, [RULE], dict(template="🚀 {text}"), {"2": "replacement"}
    )
    assert run(c, j, job(c, j, selected)) == {"done": 2}
    a, b = c.sends
    assert (a["chat_id"], b["chat_id"]) == (-2, -3)
    assert a["input_message_content"]["text"]["entities"][0]["offset"] == 3
    assert b["input_message_content"]["text"]["text"] == "replacement"
    assert not any(q["@type"].startswith("edit") for q in c.calls)


def test_edited_single_media_is_copy(env):
    c, j = env
    c.messages = [video(7)]
    selected = forward_plan.plan(
        [transfers.describe(c.messages[0])], DEFAULT, [], {}, {"7": "test"}
    )
    assert run(c, j, job(c, j, selected)) == {"done": 1}
    content = c.sends[0]["input_message_content"]
    assert content["@type"] == "inputMessageForwarded"
    assert content["copy_options"]["new_caption"]["text"] == "test"


def test_edited_album_uses_tdlib_media_ids(env):
    c, j = env
    items = [transfers.describe(m) for m in c.messages]
    selected = forward_plan.plan(
        items, DEFAULT, [], dict(template="{filename} · {id}"), {}
    )
    assert run(c, j, job(c, j, selected)) == {"done": 2}
    a, b = c.sends[0]["input_message_contents"]
    assert a["video"]["video"] == {"@type": "inputFileId", "id": 1}
    assert a["caption"]["text"] == "clip.mp4 · 1" and not b["caption"]["text"]


def test_destination_bound_dedupe(env):
    c, j = env
    c.messages = [text_message(1, "keyword")]
    i = transfers.describe(c.messages[0])
    selected = forward_plan.plan([i], DEFAULT, [RULE], {}, {})
    assert run(c, j, job(c, j, selected)) == {"done": 1}
    assert run(c, j, job(c, j, [i])) == {"done": 1}
    assert run(c, j, job(c, j, selected)) == {"failed": 1}
    assert [q["chat_id"] for q in c.sends] == [-3, -2]


def test_pending_on_other_topic_is_never_confirmed(env):
    c, j = env
    c.messages = [text_message(1, "keyword")]
    selected = forward_plan.plan(
        [transfers.describe(c.messages[0])], DEFAULT, [RULE], {}, {}
    )
    c.responses = [dict(messages=[dict(chat_id=-3, id=999)])]
    task = job(c, j, selected)
    assert run(c, j, task) == {"unknown": 1}
    with pytest.raises(ValueError):
        run(c, j, task)
    assert len(c.sends) == 1


@pytest.mark.parametrize(
    "key,value",
    [
        ("name", "CLIP"),
        ("sender", "22"),
        ("topic", "8"),
        ("min", "2"),
        ("max", "3"),
        ("kind", "messageVideo"),
    ],
)
def test_match_and_skip(key, value):
    item = dict(transfers.describe(video(45)), sender=22, topic=8, size=2 * 2**20)
    rule = dict(field=key, value=value, skip=True)
    assert forward_plan.matches(rule, item)
    with pytest.raises(ValueError):
        forward_plan.plan([item], DEFAULT, [rule], {}, {})


@pytest.mark.parametrize(
    "template",
    [
        "{text.__class__}",
        "{id!r}",
        "{unknown}",
        "{filename[0]}",
        "{text:>20}",
        "x" * 4097,
    ],
)
def test_invalid_or_oversize_template(template):
    with pytest.raises(ValueError):
        forward_plan.plan(
            [transfers.describe(text_message(1, "hi"))],
            DEFAULT,
            [],
            dict(template=template),
            {},
        )


@pytest.mark.parametrize(
    "kind,key,sub",
    [
        ("Photo", "photo", "photo"),
        ("Video", "video", "video"),
        ("Animation", "animation", "animation"),
        ("VoiceNote", "voice_note", "voice"),
        ("Audio", "audio", "audio"),
        ("Document", "document", "document"),
        ("VideoNote", "video_note", "video"),
    ],
)
def test_tdlib_media_envelopes(env, kind, key, sub):
    c, j = env
    file = dict(id=7, size=4)
    content = {"@type": "message" + kind, key: {sub: file}}
    if kind == "Photo":
        content[key] = dict(sizes=[dict(photo=file, width=4, height=4)])
    raw = dict(video(7), content=content)
    result = forward_content.content_for(
        {"id": "test"}, transfers.describe(raw), raw, "upload", c, running, print
    )
    assert result["@type"] == "inputMessage" + kind
    assert result[key]["@type"] == "input" + kind
    assert result[key][key]["@type"] == "inputFileLocal"


def test_ui_rules_edit_and_preview(window, monkeypatch, tmp_path):
    owner = window.messages_page
    owner.tabs.setCurrentIndex(4)
    owner.source = SOURCE
    c = Fake(tmp_path)
    monkeypatch.setattr(owner, "_run", lambda fn, done: done(fn(c, running, print)))
    page = owner.forwards
    assert all(not hasattr(p, "authorized") for p in (owner.downloads, page))
    page.scan(SOURCE, dict(maximum=1))
    dialog = forward_options.RulesDialog(page)
    dialog.kind.setCurrentIndex(dialog.kind.findData("messageVideo"))
    dialog.target = TOPIC
    dialog.put(False)
    dialog.template.setPlainText("intro {text}")
    dialog.accept()
    assert len(page.rules) == 1
    page.scan(SOURCE, dict(maximum=1))
    assert page.rules[0]["target"] == TOPIC
    page.select("all")

    def edit():
        box = QApplication.activeModalWidget()
        box.findChild(QPlainTextEdit).setPlainText("edited")
        box.accept()

    QTimer.singleShot(0, edit)
    forward_options.edit_one(page, page.results[0])
    assert page.overrides["2"] == "edited"
    start = Mock()
    monkeypatch.setattr(page, "start", start)
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
    page.submit()
    task = start.call_args.args[0]
    assert all(i["destination"] == TOPIC for i, *_ in page.journal.rows(task))
    assert task["mode"] == "auto"
    assert "authorized_protected" not in task
    owner._clear_source()
    assert not page.overrides and not page.rules


def test_stage_preserved_until_manual_confirmation(env):
    c, j = env
    c.restrict()
    c.responses = [TimeoutError()]
    t = job(c, j)
    with pytest.raises(TimeoutError):
        run(c, j, t)
    for i, status, *_ in j.rows(t):
        path = forward_content.spool_path(t, i)
        assert status == "unknown" and path.read_bytes() == bytes([i["mid"]]) * 4
        j.update(t, i, "done", "reviewed")
        assert not path.exists()


def test_explicit_failed_receipt_allows_copy_but_not_resending_success(env):
    c, j = env
    c.responses = [
        dict(
            messages=[
                dict(id=20, chat_id=-2),
                dict(
                    id=31,
                    chat_id=-2,
                    sending_state={"@type": "messageSendingStatePending"},
                ),
            ]
        )
    ]
    c.send_events[-2, 31] = {
        "@type": "updateMessageSendFailed",
        "old_message_id": 31,
        "error": dict(code=400, message="CHAT_FORWARDS_RESTRICTED"),
    }
    t = job(c, j)
    assert run(c, j, t) == {"done": 2}
    assert [q["message_ids"] for q in c.sends] == [[1, 2], [2]]
    assert c.sends[-1]["send_copy"]


def test_recheck_before_reupload(env, monkeypatch):
    c, j = env
    c.restrict()
    t = job(c, j)
    original = c.request_target_info

    def changed(q, cancelled=None):
        data = original(q, cancelled)
        if q["@type"] == "downloadFile":
            c.messages[0]["edit_date"] = 12
        return data

    monkeypatch.setattr(c, "request_target_info", changed)
    assert run(c, j, t) == {"failed": 2}
    assert not c.sends
    assert all(not forward_content.spool_path(t, i).exists() for i, *_ in j.rows(t))
