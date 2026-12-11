from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pytest

from tdlib_media_uploader.contracts import UploadContext
from tdlib_media_uploader.core.concurrency import CancellationRequested, ordered_bounded_map
from tdlib_media_uploader.core.models import AlbumPlan, BatchStatus, FileSnapshot, MediaItem, ScanResult
from tdlib_media_uploader.core.upload_state import UploadState
from tdlib_media_uploader.media import image_pipeline, mixed_pipeline, video_pipeline
from tdlib_media_uploader.media.runtime import media_scope
from tdlib_media_uploader.telegram.send_result import SendResult
from tdlib_media_uploader.upload.engine import RUN_CANCELLED, UploadEngine
from tdlib_media_uploader.upload.staging import LocalStager


class Token:
    def __init__(self):
        self.immediate = Event()
        self.safe = Event()

    def is_cancelled(self):
        return self.immediate.is_set()

    def stop_after_current(self):
        return self.safe.is_set()


def make_context(root, token, *, count=4, size=6, stager=None, sender=None, **metadata):
    items = []
    for index in range(count):
        path = root / f"source-{index}.jpg"
        path.write_bytes(b"a" * size)
        items.append(MediaItem(path, root, "image", FileSnapshot(str(path), size, path.stat().st_mtime_ns)))
    plans = tuple(AlbumPlan(f"album-{index}", "image", root, "", 1, (item,), (item,), "caption", {})
                  for index, item in enumerate(items))
    return UploadContext(
        root, {}, token, SimpleNamespace(emit=lambda _: None), kind="image",
        scan_result=ScanResult(tuple(items)), plans=plans, stager=stager,
        sender=SimpleNamespace(send=sender), metadata={"prefetch_next": True, **metadata},
    )


class Strategy:
    kind = "image"

    def build_contents(self, plan, *, context, **_kwargs):
        return ({"@type": "inputMessagePhoto"},)


class PrefetchPipelineTest(TestCase):
    def test_completion_read_waits_for_state_lock(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            context = make_context(root, Token(), count=1)
            item = context.plans[0].pending_items[0]
            state = UploadState(kind="image", source_root=root, state_dir=root / "state")
            started = Event()
            finished = Event()
            result = []

            def read():
                started.set()
                result.append(state.is_completed(item.path))
                finished.set()

            with state.lock:
                worker = Thread(target=read, daemon=True)
                worker.start()
                self.assertTrue(started.wait(1))
                self.assertFalse(finished.wait(0.05))
            worker.join(1)
            self.assertEqual(result, [False])

    def test_safe_stop_immediately_removes_abandoned_staged_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            stage_dir = root / "stage"
            stager = LocalStager(SimpleNamespace(STAGING_MODE="always", STAGING_DIR=stage_dir))
            token = Token()
            second_prepared = Event()

            class SignallingEngine(UploadEngine):
                def _prepare_plan(self, strategy, plan, *args):
                    result = super()._prepare_plan(strategy, plan, *args)
                    if plan.key == "album-1":
                        second_prepared.set()
                    return result

            def send(contents, *, plan, **_kwargs):
                self.assertEqual(plan.key, "album-0")
                self.assertTrue(second_prepared.wait(1))
                self.assertEqual(len(tuple(stage_dir.glob("*/*.jpg"))), 2)
                token.safe.set()
                return SendResult(BatchStatus.CONFIRMED, succeeded_ids=(1,))

            context = make_context(root, token, stager=stager, sender=send, count=2)
            result = SignallingEngine().run(Strategy(), context=context)
            self.assertEqual(result.status, RUN_CANCELLED)
            self.assertEqual(tuple(stage_dir.glob("*/*.jpg")), ())
            self.assertTrue(all(item.path.is_file() for item in context.scan_result.items))

    def test_immediate_stop_does_not_wait_for_unresponsive_preparation(self):
        for metadata in ({}, {"prefetch_next": False}, {"prefetch_max_bytes": 1}):
            with self.subTest(metadata=metadata), TemporaryDirectory() as directory:
                root = Path(directory)
                entered = Event()
                release = Event()
                finished = Event()
                token = Token()
                exits = []

                class BlockedStrategy(Strategy):
                    def build_contents(self, *args, **kwargs):
                        entered.set()
                        release.wait(5)
                        return super().build_contents(*args, **kwargs)

                context = make_context(root, token, count=1, **metadata)

                def run():
                    exits.append(UploadEngine().run(BlockedStrategy(), context=context))
                    finished.set()

                worker = Thread(target=run, daemon=True)
                worker.start()
                try:
                    self.assertTrue(entered.wait(1))
                    token.immediate.set()
                    self.assertTrue(finished.wait(1))
                    self.assertEqual(exits[0].status, RUN_CANCELLED)
                finally:
                    release.set()
                    worker.join(1)

    def test_reservations_limit_slots_and_bytes_without_reordering(self):
        for slots, budget in ((2, 100), (4, 12)):
            with self.subTest(slots=slots, budget=budget), TemporaryDirectory() as directory:
                root = Path(directory)
                lock = Lock()
                staged_twice = Event()
                live = {}
                peaks = []
                delivered = []

                class TrackingStager:
                    def stage(self, plan, *, context):
                        with lock:
                            live[plan.key] = sum(item.snapshot.size for item in plan.pending_items)
                            peaks.append((len(live), sum(live.values())))
                            if len(live) >= 2:
                                staged_twice.set()
                        return plan

                    def cleanup(self, plan, *, context, confirmed):
                        with lock:
                            live.pop(plan.key)

                def send(contents, *, plan, **_kwargs):
                    self.assertTrue(staged_twice.wait(1))
                    delivered.append(plan.key)
                    return SendResult(BatchStatus.CONFIRMED, succeeded_ids=(len(delivered),))

                context = make_context(root, Token(), stager=TrackingStager(), sender=send,
                                       prefetch_slots=slots, prefetch_max_bytes=budget)
                result = UploadEngine().run(Strategy(), context=context)
                self.assertTrue(result.status == "COMPLETED", result.error)
                self.assertEqual(delivered, [plan.key for plan in context.plans])
                self.assertEqual(max(peaks), (2, 12))
                self.assertFalse(live)

    def test_all_builders_prepare_in_parallel_and_put_caption_on_first_valid_item(self):
        for mode, module, method, build in (
            ("image", image_pipeline, "input_photo", image_pipeline.build_image_contents),
            ("video", video_pipeline, "input_video", video_pipeline.build_video_contents),
            ("mixed", image_pipeline, "input_photo", mixed_pipeline.build_mixed_contents),
        ):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                paths = [root / f"{index}.jpg" for index in range(10)]
                items = paths if mode == "image" else [{"path": path, "media_kind": "image"} for path in paths]
                barrier = Barrier(len(paths))

                def construct(value, caption, **kwargs):
                    path = value if isinstance(value, Path) else value["path"]
                    barrier.wait(2)
                    sleep(0.02)
                    if path == paths[0]:
                        raise OSError("unreadable")
                    return {"path": path, "caption": module.formatted_text(caption)}

                cfg = SimpleNamespace(IMAGE_DIR=root, VIDEO_DIR=root, MIXED_DIR=root,
                                      IMAGE_MAX_BYTES=1024, IO_WORKERS_LOCAL=10)
                with media_scope(cfg), patch.object(module, method, construct):
                    started = monotonic()
                    contents, valid, skipped = build(items, "完整标题")
                self.assertLess(monotonic() - started, 0.7)
                self.assertEqual([entry["path"] for entry in contents], paths[1:])
                self.assertEqual(valid, items[1:])
                self.assertEqual([entry["path"] for entry in skipped], paths[:1])
                self.assertEqual([entry["caption"]["text"] for entry in contents], ["完整标题"] + [""] * 8)


def test_cancellation_between_results_never_refills_the_worker_pool():
    submitted = []
    cancelled = Event()

    def submit(worker, item):
        submitted.append(item)
        future = Future()
        future.set_result(worker(item))
        return future

    results = ordered_bounded_map(SimpleNamespace(submit=submit), range(3), str, 1, cancel_event=cancelled)
    assert next(results) == "0"
    cancelled.set()
    with pytest.raises(CancellationRequested):
        next(results)
    assert submitted == [0]


def test_cancel_pending_once_when_an_earlier_result_is_ready():
    ready, pending = Future(), Future()
    ready.set_result(1)
    pending.cancel = Mock(wraps=pending.cancel)
    executor = SimpleNamespace(submit=Mock(side_effect=[ready, pending]))
    cancelled = Event()

    def wait_for_first(*args, **kwargs):
        cancelled.set()
        return {ready}, {pending}

    with patch("tdlib_media_uploader.core.concurrency.wait", wait_for_first):
        with pytest.raises(CancellationRequested):
            list(ordered_bounded_map(executor, (1, 2), str, 2, cancel_event=cancelled))
    assert pending.cancelled()
    pending.cancel.assert_called_once()


def test_cancel_during_content_build_releases_staged_copy(tmp_path):
    from tdlib_media_uploader.upload.engine import UploadCancelled

    stage_dir = tmp_path / "stage"
    sender = Mock()
    stager = LocalStager(SimpleNamespace(STAGING_MODE="always", STAGING_DIR=stage_dir))
    context = make_context(tmp_path, Token(), count=1, stager=stager, sender=sender)

    class CancelBuild(Strategy):
        def build_contents(self, *args, **kwargs):
            assert len(list(stage_dir.glob("*/*.jpg"))) == 1
            raise UploadCancelled("cancel during build")

    result = UploadEngine().run(CancelBuild(), context=context)
    assert result.status == RUN_CANCELLED
    sender.assert_not_called()
    assert not list(stage_dir.glob("*/*.jpg"))
    assert (tmp_path / "source-0.jpg").is_file()


def test_confirmed_upload_only_reclaims_sent_video(tmp_path, monkeypatch):
    from tdlib_media_uploader.media import video_prepare
    from tdlib_media_uploader.media.video_probe import VideoMediaInfo
    from tdlib_media_uploader.upload.engine import RUN_COMPLETED

    monkeypatch.setattr(video_prepare, "VIDEO_PROCESSED_CACHE_DIR", tmp_path / "cache")
    info = VideoMediaInfo("matroska", "h264", "aac", 320, 240, 1, 25, True, "remux")

    def remux(source, output, **kwargs):
        output.write_bytes(source.read_bytes())
        return output

    monkeypatch.setattr(video_prepare, "remux_video_lossless", remux)
    monkeypatch.setattr(video_prepare, "probe_video", lambda *a, **kw: info)
    sender = Mock(return_value=SendResult(BatchStatus.CONFIRMED, succeeded_ids=(12,)))
    context = make_context(tmp_path, Token(), count=1, sender=sender)
    plan = context.plans[0]
    source = plan.pending_items[0].path
    other = tmp_path / "other.ts"
    other.write_bytes(b"unsent")
    sent, pending = [
        video_prepare.prepare_video_for_telegram(
            path, info=info, generate_thumbnail=False, group_key=plan.key,
        ).upload_path for path in (source, other)
    ]

    class VideoContent(Strategy):
        def build_contents(self, *args, **kwargs):
            local = {"@type": "inputFileLocal", "path": str(sent)}
            return ({"@type": "inputMessageVideo", "video": {"video": local}},)

    result = UploadEngine().run(VideoContent(), context=context)
    assert result.status == RUN_COMPLETED
    sender.assert_called_once()
    assert not sent.exists()
    assert pending.read_bytes() == b"unsent"
    assert source.is_file() and other.is_file()
