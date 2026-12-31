# -*- coding: utf-8 -*-
"""Read-only auto-reconciliation and rate-limit recognition regressions."""

from types import SimpleNamespace

import pytest

from tdlib_media_uploader.core.models import BatchStatus
from tdlib_media_uploader.core.upload_journal import (
    SUBMITTED,
    UNKNOWN,
    InflightJournal,
    UNRESOLVED,
    normalize_target,
)
from tdlib_media_uploader.telegram.send_result import (
    SendRequestRejected,
    flood_wait_seconds,
)
from tdlib_media_uploader.upload.auto_reconcile import (
    CONFIRMED_DECISION,
    MANUAL_DECISION,
    NOT_SENT_DECISION,
    auto_reconcile_record,
    verify_delivery,
)
from tdlib_media_uploader.upload.delivery import _ObservedSend


class NotFound(Exception):
    code = 400

    def __str__(self):
        return "TDLib error 400: MESSAGE_NOT_FOUND"


class Offline(Exception):
    pass


class FakeClient:
    def __init__(self, messages=None, errors=None):
        self.messages = messages or {}
        self.errors = errors or {}
        self.calls = []

    def request(self, query):
        self.calls.append(query)
        assert query["@type"] == "getMessage"
        mid = query["message_id"]
        if mid in self.errors:
            raise self.errors[mid]
        return self.messages.get(mid)


def _message(mid, chat_id=-1001234567007, content="messageVideo"):
    return {"@type": "message", "id": mid, "chat_id": chat_id,
            "content": {"@type": content}}


def _record(status=UNKNOWN, ids=(100, 101, 102)):
    return {
        "version": 2,
        "kind": "video",
        "album_key": "album-1",
        "status": status,
        "target_mode": "channel",
        "chat_id": -1001234567007,
        "channel_chat_id": -1001234567007,
        "target": {"target_mode": "channel", "chat_id": -1001234567007,
                   "channel_chat_id": -1001234567007},
        "message_ids": list(ids),
        "items": [{"path": f"d:\\video\\{i}.mp4"} for i in ids],
    }


class FakeService:
    def __init__(self, error=None):
        self.calls = []
        self.error = error
        self.confirmation = SimpleNamespace(album_key="album-1", syncable=True)

    def reconcile_inflight(self, album_key, *, sent, kind, target):
        self.calls.append((album_key, sent, kind, target))
        if self.error:
            raise self.error
        return self.confirmation


def test_verify_delivery_confirms_complete_album():
    client = FakeClient({mid: _message(mid) for mid in (100, 101, 102)})
    result = verify_delivery(client, _record())
    assert result.decision == CONFIRMED_DECISION
    assert result.found_ids == (100, 101, 102)
    assert len(client.calls) == 3


def test_verify_delivery_clears_completely_absent_album():
    client = FakeClient(errors={mid: NotFound() for mid in (100, 101, 102)})
    result = verify_delivery(client, _record())
    assert result.decision == NOT_SENT_DECISION
    assert result.missing_ids == (100, 101, 102)


def test_verify_delivery_keeps_partial_delivery_protected():
    client = FakeClient(
        messages={100: _message(100), 101: _message(101)},
        errors={102: NotFound()},
    )
    result = verify_delivery(client, _record())
    assert result.decision == MANUAL_DECISION
    assert result.found_ids == (100, 101)
    assert result.missing_ids == (102,)


def test_verify_delivery_treats_query_errors_as_manual():
    client = FakeClient(errors={100: Offline("network")})
    result = verify_delivery(client, _record())
    assert result.decision == MANUAL_DECISION
    assert "未能确认" in result.reason


def test_verify_delivery_returns_manual_for_service_message_or_missing_metadata():
    client = FakeClient({mid: _message(mid, content="messageService") for mid in (100, 101, 102)})
    assert verify_delivery(client, _record()).decision == MANUAL_DECISION
    record = _record()
    record.pop("target")
    record.pop("channel_chat_id")
    record.pop("chat_id")
    assert verify_delivery(FakeClient(), record).decision == MANUAL_DECISION
    assert verify_delivery(FakeClient(), _record(ids=())).decision == MANUAL_DECISION


def test_auto_reconcile_record_settles_and_returns_confirmation():
    record = _record()
    client = FakeClient({mid: _message(mid) for mid in (100, 101, 102)})
    service = FakeService()
    result = auto_reconcile_record(client, record, service=service)
    assert result.reconciled is True
    assert result.decision == CONFIRMED_DECISION
    assert result.confirmation is service.confirmation
    assert result.record == record
    assert service.calls == [("album-1", True, "video", normalize_target(record["target"]))]


def test_auto_reconcile_record_preserves_journal_when_settlement_fails():
    record = _record()
    client = FakeClient(errors={mid: NotFound() for mid in (100, 101, 102)})
    service = FakeService(error=RuntimeError("checkpoint unavailable"))
    result = auto_reconcile_record(client, record, service=service)
    assert result.decision == MANUAL_DECISION
    assert result.reconciled is False
    assert "结案失败" in result.reason


@pytest.mark.parametrize("code,text,expected", [
    (400, "TDLib error 400: Too Many Requests: retry after 20", 20.0),
    (429, "Too Many Requests: retry after 12", 12.0),
    (420, "FLOOD_WAIT_7", 7.0),
    (400, "TDLib error 400: Invalid file", None),
])
def test_flood_wait_recognizes_http_400_rate_limit(code, text, expected):
    assert flood_wait_seconds(code, text) == expected


def test_send_request_rejected_and_delivery_observe_400_rate_limit():
    rejection = SendRequestRejected(400, "Too Many Requests: retry after 15", 15.0)
    assert rejection.rate_limited is True
    assert rejection.retry_after_seconds == 15.0
    row = {
        "index": 0, "status": "failed", "can_retry": False, "requires_action": False,
        "error_code": 400, "error": "TDLib error 400: Too Many Requests: retry after 15",
        "retry_after": 15.0, "message_id": 42, "old_message_id": 42,
    }
    observed = _ObservedSend(status=BatchStatus.FAILED, message_ids=(42,), failed_ids=(42,),
                             item_results=(row,), request_rejection=rejection)
    assert observed.flood_wait() == 15.0
    assert observed.album_retry_delay(1, flood_only=True) == 15.0


def test_submitted_intermediate_state_still_protects_album(tmp_path):
    journal = InflightJournal(tmp_path / "upload_inflight", database=None)
    record = _record(status=SUBMITTED)
    journal.update("video", "album-1", SUBMITTED,
                   target=record["target"], items=record["items"], message_ids=[100])
    assert SUBMITTED in UNRESOLVED
    assert journal.unresolved("video", "album-1", target=record["target"]) is not None
    assert journal.unresolved_for_items(
        "video", record["items"], target=record["target"],
    )["status"] == SUBMITTED
    assert any(entry["status"] == SUBMITTED for entry in journal.list_unresolved(refresh=True))
