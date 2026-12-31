"""Production upload adapters exercised with temporary media and an offline TDLib transport."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image

from tdlib_media_uploader.config import loader as cfg
from tdlib_media_uploader.config.snapshot import snapshot_config
from tdlib_media_uploader.core import album
from tdlib_media_uploader.core.upload_journal import InflightJournal
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.gui import integration, models
from tdlib_media_uploader.media import image_pipeline
from tdlib_media_uploader.telegram import tdlib_common as td
from tdlib_media_uploader.telegram.targets import TargetRejected
from tdlib_media_uploader.upload.queue import UploadTask
from tdlib_media_uploader.upload.reconciliation import ReconciliationService, SourceRootRequired

TARGET = {'target_mode': 'channel', 'chat_id': -1001, 'channel_chat_id': -1001}


class OfflineClient(td.TDJsonClient):
    """Keep real content validation and send transitions, replace network I/O."""
    sent = []
    outcome = None
    journal_root = None
    submitted_records = []

    def __init__(self, ui, device_model, *, config=None):
        self.ui = ui
        self._config = config
        self.cancel_event = threading.Event()
        self.caption_length_limit = 1024
        self.is_premium = True
        self.update_callbacks = []
        self.inflight_journal = None

    def login(self): pass
    def refresh_account_limits(self): pass
    def set_fast_options(self): pass
    def validate_target(self): pass
    def close(self): pass

    def request(self, query, timeout=None):
        self.sent.append(query)
        contents = query.get('input_message_contents', [query.get('input_message_content')])
        messages = [{'id': i + 100} for i, _ in enumerate(contents)]
        return messages[0] if query['@type'] == 'sendMessage' else {'messages': messages}

    def wait_for_send_results(self, messages, timeout=None, **_kwargs):
        self.submitted_records.extend(json.loads(p.read_text(encoding="utf-8")) for p in self.journal_root.glob('*.json'))
        if self.outcome is not None:
            raise self.outcome
        return {'succeeded': [m['id'] for m in messages], 'failed': [], 'pending': []}


class UploadConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'images'; self.source.mkdir()
        self.photo = self.source / 'one.jpg'
        Image.new('RGB', (12, 12), 'red').save(self.photo)
        self.runtime = SimpleNamespace(IMAGE_STATE_DIR=self.root/'state', UPLOAD_INFLIGHT_DIR=self.root/'journal')
        self.config = snapshot_config(cfg, 'image', TARGET)
        self.config.IMAGE_DIR = self.source
        self.config.STAGING_MODE = 'off'; self.config.STAGING_ENABLED = False
        self.config.IMAGE_ALBUM_SIZE = 10
        self.config.SCAN_STABILITY_CHECKS_LOCAL = 1
        self.config.SCAN_STABILITY_INTERVAL_LOCAL_SECONDS = 0
        for obj, name, value in [(image_pipeline, 'cfg', self.config),
                                 (image_pipeline, 'STATE_DIR', self.runtime.IMAGE_STATE_DIR),
                                 (album, 'CAPTIONS_DIR', self.root/'captions')]:
            patcher = patch.object(obj, name, value); patcher.start(); self.addCleanup(patcher.stop)
        OfflineClient.sent = []; OfflineClient.outcome = None
        OfflineClient.journal_root = self.runtime.UPLOAD_INFLIGHT_DIR
        OfflineClient.submitted_records = []

    def preview(self, target=TARGET):
        bundle = integration.scan_v2('image', source_root=self.source, target=target,
                                     config=self.config, runtime_paths=self.runtime)
        return models.scan_result(bundle)

    def run_upload(self, preview, *, target=TARGET):
        return integration.run_v2_upload('image', ui=td.HeadlessUI(), source_root=self.source,
            target=target, config=self.config, runtime_paths=self.runtime,
            preview_result=preview, client_factory=OfflineClient)

    def test_confirmed_preview_keeps_original_files_target_and_edited_caption(self):
        preview = self.preview()
        Image.new('RGB', (12, 12), 'blue').save(self.source/'new.jpg')
        preview['caption_overrides'] = {preview['plans'][0].key: 'edited title'}
        with (
            patch.object(image_pipeline, 'scan_images', side_effect=AssertionError('must not rescan')),
            patch.object(td.cfg, 'CHAT_ID', -9999),
            patch.object(td.cfg, 'TARGET_MODE', 'forum_topic'),
        ):
            result = self.run_upload(preview)
        self.assertEqual(result.status, 'COMPLETED')
        self.assertEqual(len(OfflineClient.sent), 1)
        sent = OfflineClient.sent[0]
        self.assertEqual(sent['chat_id'], TARGET['chat_id'])
        self.assertIsNone(sent['topic_id'])
        content = sent['input_message_content']
        self.assertEqual(Path(content['photo']['photo']['path']), self.photo)
        self.assertEqual(content['caption']['text'], 'edited title')
        self.assertEqual(OfflineClient.submitted_records[0]['status'], 'SUBMITTED')
        self.assertEqual(OfflineClient.submitted_records[0]['message_ids'], [100])
        self.assertIn('source_root', OfflineClient.submitted_records[0]['items'][0])

    def test_replaced_preview_file_is_not_uploaded(self):
        preview = self.preview()
        self.photo.write_bytes(b'replacement')
        self.run_upload(preview)
        self.assertEqual(OfflineClient.sent, [])

    def test_account_caption_limit_rejects_a_queued_caption_before_submission(self):
        preview = self.preview()
        preview['caption_overrides'] = {preview['plans'][0].key: 'x' * 1100}
        task = UploadTask.from_preview('image', preview, self.config)
        result = self.run_upload(task.preview())
        self.assertEqual(result.status, 'FAILED')
        self.assertIn('1100 字符', result.error)
        self.assertIn('1024 字符', result.error)
        self.assertEqual(OfflineClient.sent, [])
        self.assertEqual(InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR).list_unresolved(), [])

    def test_queued_upload_revalidates_its_original_topic_before_preparing_media(self):
        target = {"target_mode": "forum_topic", "chat_id": -1000000000101, "forum_topic_id": 41}
        task = UploadTask.from_preview("image", self.preview(target), self.config)
        self.config.FORUM_TOPIC_ID = 42
        verify_calls = []

        def validate(_client, *, target, media_kinds, cancelled):
            verify_calls.append((target["forum_topic_id"], media_kinds))
            assert not cancelled()
            raise TargetRejected("当前 Telegram 账号不能在此群组发送图片")

        with patch.object(OfflineClient, "validate_target", validate), \
                patch.object(integration, "LocalStager", side_effect=AssertionError("entered media preparation")):
            result = self.run_upload(task.preview(), target=task.target)
        self.assertEqual(verify_calls, [(41, {"image"})])
        self.assertEqual(result.status, "FAILED")
        self.assertIn("不能在此群组发送图片", result.error)
        self.assertEqual(OfflineClient.sent, [])
        self.assertEqual(InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR).list_unresolved(), [])

    def test_partial_outcome_preserves_ids_and_blocks_regrouped_files(self):
        preview = self.preview()
        OfflineClient.outcome = td.SendResultUnknown('timeout', {'succeeded': [], 'failed': [], 'pending': [100]})
        result = self.run_upload(preview)
        self.assertEqual(result.status, 'UNKNOWN')
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        record = journal.list_unresolved()[0]
        self.assertEqual(record['pending_ids'], [100])
        self.assertEqual(record['message_ids'], [100])
        self.config.IMAGE_ALBUM_NUMBER_START += 1
        regrouped = self.preview()
        self.assertNotEqual(regrouped['plans'][0].key, preview['plans'][0].key)
        OfflineClient.outcome = None; OfflineClient.sent = []
        self.assertEqual(self.run_upload(regrouped).status, 'UNKNOWN')
        self.assertEqual(OfflineClient.sent, [])
        self.assertIsNone(journal.unresolved_for_items('image', record['items'],
                         target={'target_mode':'channel','chat_id':-2002}))

    def test_recovery_uses_original_root_without_resetting_other_checkpoints(self):
        preview = self.preview()
        OfflineClient.outcome = td.SendResultUnknown('timeout', {'succeeded': [], 'failed': [], 'pending':[100]})
        self.run_upload(preview)
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        record = journal.list_unresolved()[0]
        self.config.IMAGE_DIR = self.root/'different'
        ReconciliationService(journal).reconcile_inflight(record['album_key'], kind='image', sent=True, target=TARGET)
        state = UploadState(kind='image', source_root=self.source, target=TARGET, state_dir=self.runtime.IMAGE_STATE_DIR)
        self.assertTrue(state.is_completed(record['items'][0]))
        self.assertEqual(journal.list_unresolved(), [])

    def test_legacy_record_requires_explicit_root_and_keeps_guard(self):
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        record = journal.prepare('image','old',[{'path':self.photo}],target=TARGET)
        service = ReconciliationService(journal)
        with self.assertRaises(SourceRootRequired):
            service.reconcile_inflight('old',kind='image',sent=True,target=TARGET)
        self.assertIsNotNone(journal.unresolved('image','old',TARGET))
        service.reconcile_inflight('old',kind='image',sent=True,target=TARGET,source_root=self.source)
        state = UploadState(kind='image',source_root=self.source,target=TARGET,state_dir=self.runtime.IMAGE_STATE_DIR)
        self.assertTrue(state.is_completed(record['items'][0]))

    def test_all_failed_results_remain_safe_to_retry(self):
        preview = self.preview()
        OfflineClient.outcome = td.SendResultFailed('rejected', {'succeeded': [], 'failed':[100], 'pending':[]})
        self.assertEqual(self.run_upload(preview).status, 'FAILED')
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        self.assertEqual(journal.list_unresolved(), [])
        OfflineClient.outcome = None
        self.assertEqual(self.run_upload(preview).status, 'COMPLETED')

    def test_failure_after_submission_keeps_known_message_ids(self):
        preview = self.preview()
        OfflineClient.outcome = RuntimeError('connection lost')
        self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        record = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR).list_unresolved()[0]
        self.assertEqual(record['message_ids'], [100])

    def test_incomplete_album_response_keeps_available_ids(self):
        Image.new('RGB', (12, 12), 'blue').save(self.source/'two.jpg')
        preview = self.preview()
        with patch.object(OfflineClient, 'request', return_value={'messages': [{'id': 100}]}):
            self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        record = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR).list_unresolved()[0]
        self.assertEqual(record['message_ids'], [100])
        self.assertEqual(record['pending_ids'], [100])

    def test_duplicate_confirmation_ids_keep_guard_and_do_not_checkpoint(self):
        Image.new('RGB', (12, 12), 'blue').save(self.source/'two.jpg')
        preview = self.preview()
        with patch.object(OfflineClient, 'wait_for_send_results', return_value={
            'succeeded': [100, 100], 'failed': [], 'pending': [],
        }):
            result = self.run_upload(preview)
        self.assertEqual(result.status, 'UNKNOWN')
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        self.assertEqual(journal.list_unresolved()[0]['status'], 'UNKNOWN')
        state = UploadState(kind='image', source_root=self.source, target=TARGET,
                            state_dir=self.runtime.IMAGE_STATE_DIR)
        for item in preview['plans'][0].items:
            self.assertFalse(state.is_completed(item.path))
        OfflineClient.sent = []
        self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        self.assertEqual(OfflineClient.sent, [])

    def test_authorization_wait_has_a_real_deadline(self):
        client = object.__new__(td.TDJsonClient)
        client.cancel_event = threading.Event()
        client.request = lambda *args, **kwargs: {}
        client.auth_queue = queue.Queue()
        # QR login allows a longer confirmation window; phone login keeps the 120s deadline.
        client._config = SimpleNamespace(LOGIN_QR_ENABLED=False)
        with patch.object(td.time, 'monotonic', side_effect=[0, 121]):
            with self.assertRaisesRegex(TimeoutError, '授权状态超时'):
                client.login()

    def test_zero_confirmation_does_not_complete_or_permit_a_resend(self):
        preview = self.preview()
        with patch.object(OfflineClient, 'wait_for_send_results',
                          return_value={'succeeded': [0], 'failed': [], 'pending': []}):
            self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        self.assertEqual(journal.list_unresolved()[0]['status'], 'UNKNOWN')
        state = UploadState(kind='image', source_root=self.source, target=TARGET,
                            state_dir=self.runtime.IMAGE_STATE_DIR)
        self.assertFalse(state.is_completed(self.photo))
        self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        self.assertEqual(len(OfflineClient.sent), 1)

    def test_normalized_photo_survives_unknown_and_respects_budget_after_settlement(self):
        from tdlib_media_uploader.media import artifact_cache, image_prepare

        cache = self.root / 'jpeg-cache'
        self.photo = self.source / 'alpha.png'
        Image.new('RGBA', (40, 20), (12, 34, 56, 128)).save(self.photo)
        original = self.photo.read_bytes()
        preview = self.preview()
        with patch.object(image_prepare, 'IMAGE_COMPRESSION_CACHE_DIR', cache), \
             patch.object(artifact_cache, 'IMAGE_COMPRESSION_CACHE_DIR', cache):
            self.config.IMAGE_COMPRESSION_CACHE_MAX_BYTES = 0
            OfflineClient.outcome = td.SendResultUnknown('timeout', {'pending': [100, 101]})
            self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
            generated, = cache.glob('*.jpg')
            self.assertTrue(generated.is_file())
            journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
            journal.mark_not_sent('image', preview['plans'][0].key, target=TARGET)
            OfflineClient.outcome = None
            self.config.IMAGE_COMPRESSION_CACHE_MAX_BYTES = 1024 * 1024
            with patch.object(image_prepare, 'encode_jpeg_under_limit', side_effect=AssertionError('cache miss')):
                self.assertEqual(self.run_upload(preview).status, 'COMPLETED')
            self.assertTrue(generated.is_file())
            self.assertEqual(self.photo.read_bytes(), original)

    def test_invalid_failure_id_cannot_permit_a_resend(self):
        preview = self.preview()
        with patch.object(OfflineClient, 'wait_for_send_results',
                          return_value={'status': 'FAILED', 'failed': [0]}):
            self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        self.assertEqual(self.run_upload(preview).status, 'UNKNOWN')
        self.assertEqual(len(OfflineClient.sent), 1)

    def test_native_client_keeps_invalid_failure_receipt_unresolved_without_engine(self):
        client = OfflineClient(None, None, config=self.config)
        client.inflight_journal = InflightJournal(self.runtime.UPLOAD_INFLIGHT_DIR)
        content = {'@type': 'inputMessagePhoto', 'photo': {
            '@type': 'inputPhoto', 'photo': {'@type': 'inputFileId', 'id': 1}}}
        with patch.object(client, 'wait_for_send_results', return_value={'status': 'FAILED', 'failed': [0]}), \
             patch.object(client, '_safe_diagnose_upload_failure'), self.assertRaises(td.SendResultUnknown):
            client.send_contents([content], album_key='album', kind='image', target=TARGET)
        self.assertEqual(client.inflight_journal.get('image', 'album', TARGET)['status'], 'UNKNOWN')
