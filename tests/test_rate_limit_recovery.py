"""Only a definite rejection or an explicitly retryable failed message is retried."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.telegram import tdlib_common as td
from tdlib_media_uploader.telegram.send_result import map_send_result


def failed(message_id, retry_after=0, **options):
    return {"id": message_id, "sending_state": {
        "@type": "messageSendingStateFailed", "can_retry": True,
        "retry_after": retry_after, **options,
    }}


class RateLimitRecoveryTests(unittest.TestCase):
    def client(self):
        client = object.__new__(td.TDJsonClient)
        client.cancel_event = threading.Event()
        client.send_condition = threading.Condition()
        client.send_events = {}
        client.closed_event = threading.Event()
        client.pending_lock = threading.Lock()
        client.pending = {}
        client.ui = SimpleNamespace(info=Mock(), warning=Mock())
        client._config = SimpleNamespace(TDLIB_MESSAGE_SEND_TIMEOUT=0)
        client._wait_for_retry = Mock()
        return client

    def test_success_without_a_valid_final_id_cannot_confirm_a_temporary_id(self):
        for final_id in (None, 0, False, 8.5, "invalid"):
            with self.subTest(final_id=final_id):
                client = self.client()
                client.send_events[-1001, -1] = {
                    "@type": "updateMessageSendSucceeded", "old_message_id": -1,
                    "message": {"chat_id": -1001, "id": final_id},
                }
                with self.assertRaises(td.SendResultUnknown) as caught:
                    client.wait_for_send_results(
                        [{"id": -1, "sending_state": {"@type": "messageSendingStatePending"}}],
                        chat_id=-1001,
                    )
                self.assertEqual(caught.exception.result["succeeded"], [])
                self.assertEqual(caught.exception.result["pending"], [-1])

    def test_malformed_immediate_result_is_never_confirmed(self):
        for message in ({"id": 0}, {"id": 3.2}, {"id": 42, "sending_state": {}}):
            with self.subTest(message=message):
                self.assertEqual(map_send_result([message]).status.value, "UNKNOWN")

    def test_failed_update_keeps_retry_metadata_and_actual_failed_message_id(self):
        result = map_send_result([{"id": -1, "sending_state": {"@type": "messageSendingStatePending"}}], [
            {"@type": "updateMessageSendFailed", "old_message_id": -1,
             "message": failed(41, 7.5), "error": {"code": 429, "message": "retry after 7.5"}},
        ])
        self.assertEqual(result.failed_ids, (41,))
        self.assertEqual(result.item_results[0]["retry_after"], 7.5)
        self.assertTrue(result.item_results[0]["can_retry"])

    def test_explicit_request_limit_waits_and_retries_once(self):
        for text in ("Too Many Requests: retry after 3", "FLOOD_WAIT_3"):
            with self.subTest(text=text):
                client = self.client()
                client._request_once = Mock(side_effect=[td.TDLibError(429, text), {"@type": "ok"}])
                self.assertEqual(client.request({"@type": "sendMessage"})["@type"], "ok")
                client._wait_for_retry.assert_called_once_with(3)
                self.assertEqual(client._request_once.call_count, 2)

    def test_timeout_is_not_retried(self):
        client = self.client()
        client._request_once = Mock(side_effect=TimeoutError("response lost"))
        with self.assertRaises(TimeoutError):
            client.request({"@type": "sendMessage"})
        client._request_once.assert_called_once()
        client._wait_for_retry.assert_not_called()

    def test_retry_wait_can_be_cancelled_immediately(self):
        client = self.client()
        client.cancel_event.set()
        client.ui.rate_limit = Mock()
        with self.assertRaises(td.TDLibCancelled) as caught:
            td.TDJsonClient._wait_for_retry(client, 60)
        self.assertIs(caught.exception.submitted, False)
        self.assertEqual(client.ui.rate_limit.call_args.args, (0,))

    def test_native_close_ends_rate_limit_wait_with_original_rejection(self):
        client = self.client()
        rejection = td.TDLibError(429, "FLOOD_WAIT_3", response_received=True)
        client._request_once = Mock(side_effect=[rejection, AssertionError("Retried a closed session")])
        del client._wait_for_retry  # Exercise the real wait loop after the rejection.

        def close_during_wait(_timeout):
            self.assertFalse(client.closed_event.is_set(), "Waited again after close")
            client.closed_event.set()
            return False

        client.cancel_event.wait = close_during_wait
        with self.assertRaises(td.TDLibError) as caught:
            client.request({"@type": "sendMessage"})
        self.assertIs(caught.exception, rejection)
        client._request_once.assert_called_once()

    def test_sorted_resend_ids_keep_original_file_positions(self):
        client = self.client()
        client.request = Mock(return_value={"messages": [{"id": 110}, {"id": 120}]})
        result = client.wait_for_send_results([failed(20, 2), failed(10, 5)], chat_id=-1001)
        self.assertEqual(client.request.call_args.args[0]["message_ids"], [10, 20])
        self.assertEqual(result["succeeded"], [120, 110])
        client._wait_for_retry.assert_called_once_with(5)

    def test_resend_uses_failed_message_id_instead_of_previous_temporary_id(self):
        client = self.client()
        client.send_events[-1001, -1] = {
            "@type": "updateMessageSendFailed", "old_message_id": -1,
            "message": failed(41), "error": {"code": 429},
        }
        client.request = Mock(return_value={"messages": [{"id": 101}]})
        result = client.wait_for_send_results([
            {"id": -1, "sending_state": {"@type": "messageSendingStatePending"}},
        ], chat_id=-1001)
        self.assertEqual(client.request.call_args.args[0]["message_ids"], [41])
        self.assertEqual(result["succeeded"], [101])

    def test_late_receipt_from_another_chat_cannot_confirm_current_send(self):
        client = self.client()
        client.stop_event = threading.Event()
        client.update_callbacks = []
        client.client_id = 1

        def receive_receipt(chat_id, final_id):
            update = {"@type": "updateMessageSendSucceeded", "old_message_id": 17,
                      "message": {"chat_id": chat_id, "id": final_id}}
            client.stop_event.clear()

            def receive(_timeout):
                client.stop_event.set()
                return client._encode(update)

            with patch.object(td.tdjson, "td_receive", receive):
                client._receiver_loop()

        def wait(chat_id):
            return client.wait_for_send_results(
                [{"chat_id": chat_id, "id": 17, "sending_state": {"@type": "messageSendingStatePending"}}],
                chat_id=chat_id,
            )

        receive_receipt(-1001, 101)
        with self.assertRaises(td.SendResultUnknown):
            wait(-1002)
        receive_receipt(-1002, 202)
        self.assertEqual(wait(-1001)["succeeded"], [101])
        self.assertEqual(wait(-1002)["succeeded"], [202])

    def test_native_close_before_or_during_initial_send_preserves_submission_status(self):
        for already_closed in (True, False):
            with self.subTest(already_closed=already_closed), TemporaryDirectory() as directory:
                client = self.client()
                client._config = SimpleNamespace(TDLIB_REQUEST_TIMEOUT=1)
                client.stop_event = threading.Event()
                client.auth_queue = Mock()
                client.update_callbacks = []
                client.inflight_journal = InflightJournal(Path(directory))
                target = {"target_mode": "channel", "chat_id": -1001}
                closed = {"@type": "updateAuthorizationState",
                          "authorization_state": {"@type": "authorizationStateClosed"}}

                def receive_close():
                    with patch.object(td.tdjson, "td_receive", return_value=client._encode(closed)):
                        client._receiver_loop()

                if already_closed:
                    receive_close()
                client.send_raw = Mock(side_effect=lambda _query: receive_close())
                content = {"@type": "inputMessagePhoto", "photo": {
                    "@type": "inputPhoto", "photo": {"@type": "inputFileId", "id": 1}}}
                with self.assertRaisesRegex(ConnectionError, "会话.*关闭") as caught:
                    client.send_contents([content], album_key="album", kind="image", target=target)
                self.assertIs(caught.exception.submitted, not already_closed)
                self.assertEqual(client.send_raw.call_count, int(not already_closed))
                self.assertFalse(client.pending)
                status = client.inflight_journal.get("image", "album", target)["status"]
                self.assertEqual(status, "FAILED" if already_closed else "UNKNOWN")

    def test_native_close_wakes_pending_send_without_discarding_confirmed_messages(self):
        client = self.client()
        waiting = threading.Event()

        class ObservedCondition(threading.Condition):
            def wait(self, timeout=None):
                waiting.set()
                return super().wait(timeout)

        client.send_condition = ObservedCondition()
        client.stop_event = threading.Event()
        client.auth_queue = Mock()
        client.update_callbacks = []
        client.client_id = 1
        messages = [{"id": 11}, {"id": -22, "sending_state": {"@type": "messageSendingStatePending"}}]
        update = {"@type": "updateAuthorizationState", "authorization_state": {"@type": "authorizationStateClosed"}}
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(client.wait_for_send_results, messages, 5, chat_id=-1001)
            try:
                self.assertTrue(waiting.wait(2))
                with patch.object(td.tdjson, "td_receive", return_value=client._encode(update)):
                    client._receiver_loop()
                with self.assertRaisesRegex(td.SendResultUnknown, "会话.*关闭") as caught:
                    result.result(timeout=0.5)
                self.assertEqual(caught.exception.result["status"], "UNKNOWN")
                self.assertEqual(caught.exception.result["succeeded"], [11])
                self.assertEqual(caught.exception.result["pending"], [-22])
            finally:
                client.cancel_event.set()
                with client.send_condition:
                    client.send_condition.notify_all()

    def test_partial_or_pending_album_does_not_resend_its_failed_sibling(self):
        client = self.client()
        snapshots = []
        client.request = Mock()
        with self.assertRaises(td.SendResultUnknown) as caught:
            client.wait_for_send_results([
                {"id": 11}, failed(22),
                {"id": -3, "sending_state": {"@type": "messageSendingStatePending"}},
            ], chat_id=-1001, on_result=snapshots.append)
        self.assertEqual(caught.exception.result["succeeded"], [11])
        self.assertEqual(caught.exception.result["failed"], [22])
        self.assertEqual(caught.exception.result["pending"], [-3])
        self.assertEqual([row["status"] for row in snapshots[-1]["item_results"]],
                         ["succeeded", "failed", "pending"])
        client.request.assert_not_called()

    def test_lost_resend_response_remains_pending(self):
        client = self.client()
        client.request = Mock(side_effect=TimeoutError("resend response lost"))
        with self.assertRaises(td.SendResultUnknown) as caught:
            client.wait_for_send_results([failed(22), failed(33)], chat_id=-1001)
        self.assertEqual(caught.exception.result["succeeded"], [])
        self.assertEqual(caught.exception.result["failed"], [])
        self.assertEqual(caught.exception.result["pending"], [22, 33])
        client.request.assert_called_once()

    def test_user_action_or_payment_is_not_automatically_authorized(self):
        for options in ({"need_another_sender": True}, {"need_another_reply_quote": True},
                        {"need_drop_reply": True}, {"required_paid_message_star_count": 1},
                        {"can_retry": False}):
            with self.subTest(options=options):
                client = self.client()
                client.request = Mock()
                result = client.wait_for_send_results([failed(22, **options)], chat_id=-1001)
                self.assertEqual(result["status"], "FAILED")
                client.request.assert_not_called()

    def test_null_or_repeat_failure_does_not_loop(self):
        for response in (None, failed(33)):
            with self.subTest(response=response):
                client = self.client()
                client.request = Mock(return_value={"messages": [response]})
                result = client.wait_for_send_results([failed(22)], chat_id=-1001)
                self.assertEqual(result["status"], "FAILED")
                client.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
