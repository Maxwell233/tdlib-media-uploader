from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

from PIL import Image, __version__ as pillow_version
import pytest

from tdlib_media_uploader.config.loader import _path_contains
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.uploader_database import store_media_metadata
from tdlib_media_uploader.media import image_prepare, video_pipeline
from tdlib_media_uploader.media.image_probe import ImageMediaInfo
from tdlib_media_uploader.media.runtime import media_scope


@pytest.mark.parametrize(("mode", "color"), [("RGB", (0, 0, 0)), ("L", 0)])
def test_color_key_png_uses_configured_background_after_upgrade(tmp_path, monkeypatch, mode, color):
    source = tmp_path / "source.png"
    Image.new(mode, (12, 10), color).save(source, transparency=color)
    stat = source.stat()

    # Older probes reported that small PNGs with a tRNS color were opaque.
    old_probe = ImageMediaInfo("PNG", 12, 10, stat.st_size, False, 1, False,
                               False, False, False, False, True)
    store_media_metadata(f"pillow-photo-v1:{pillow_version}", [
        (source, stat.st_size, stat.st_mtime_ns, dict(old_probe)),
    ])
    monkeypatch.setattr(image_prepare, "IMAGE_COMPRESSION_CACHE_DIR", tmp_path / "cache")
    prepared = image_prepare.prepare_image_for_telegram(source, background="#00FF00")

    assert prepared.source_info.has_alpha
    with Image.open(prepared.upload_path) as output:
        assert output.format == "JPEG"
        red, green, blue = output.getpixel((4, 4))
        assert red < 5 and green > 250 and blue < 5


def test_color_key_png_discards_pre_upgrade_jpeg(tmp_path, monkeypatch):
    # Older versions resized this image while leaving transparent pixels black.
    source = tmp_path / "wide.png"
    Image.new("RGB", (2570, 257), (0, 0, 0)).save(source, transparency=(0, 0, 0))
    stat = source.stat()
    signature = f"{stable_path(source)}|{stat.st_size}|{stat.st_mtime_ns}"
    old_key = image_prepare.get_image_cache_key(signature, policy_version="image-v2")
    cache = tmp_path / "cache"
    cache.mkdir()
    Image.new("RGB", (2560, 256)).save(cache / f"{old_key}.jpg")
    monkeypatch.setattr(image_prepare, "IMAGE_COMPRESSION_CACHE_DIR", cache)

    prepared = image_prepare.prepare_image_for_telegram(source)
    with Image.open(prepared.upload_path) as output:
        assert output.getpixel((10, 10)) == (255, 255, 255)


def test_volume_root_contains_staging_directory(tmp_path):
    root = Path(tmp_path.anchor)
    assert _path_contains(root, tmp_path / "staging")
    assert not _path_contains(tmp_path / "stage", tmp_path / "stage-sibling")


def test_thumbnail_cache_follows_capture_and_output_settings(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.touch()
    monkeypatch.setattr(video_pipeline, "THUMB_CACHE_DIR", tmp_path / "thumbnails")
    monkeypatch.setattr(video_pipeline, "_FFMPEG_OVERRIDE", "ffmpeg")
    colors = {"1.00": (255, 0, 0), "2.00": (0, 255, 0)}
    captures = []

    def extract(command, **kwargs):
        timestamp = command[command.index("-ss") + 1]
        captures.append(timestamp)
        Image.new("RGB", (40, 20), colors[timestamp]).save(command[-1])
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(video_pipeline, "run_cancellable_process", extract)
    config = SimpleNamespace(VIDEO_THUMBNAIL_TIMESTAMP_SECONDS=1.0, VIDEO_THUMB_MAX_EDGE=40,
                             VIDEO_THUMB_TARGET_BYTES=64 * 1024)
    with media_scope(config):
        first = video_pipeline.build_thumbnail(source)
        second = video_pipeline.build_thumbnail(source, timestamp_seconds=2.0)
        assert first != second
        assert video_pipeline.build_thumbnail(source, timestamp_seconds=1.004) == first
        assert video_pipeline.build_thumbnail(source, timestamp_seconds=2.0) == second

    with Image.open(first[0]) as cover:
        assert cover.getpixel((0, 0))[0] > 250
    with Image.open(second[0]) as cover:
        assert cover.getpixel((0, 0))[1] > 250

    with media_scope(SimpleNamespace(**{**vars(config), "VIDEO_THUMB_MAX_EDGE": 20})):
        resized = video_pipeline.build_thumbnail(source)
    assert resized[1:] == (20, 10)
    assert resized[0] != first[0]
    assert captures == ["1.00", "2.00", "1.00"]


def test_concurrent_thumbnail_builds_publish_only_complete_jpegs(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.touch()
    cache = tmp_path / "thumbnails"
    monkeypatch.setattr(video_pipeline, "THUMB_CACHE_DIR", cache)
    monkeypatch.setattr(video_pipeline, "_FFMPEG_OVERRIDE", "ffmpeg")
    both_extracted = Barrier(2)
    temp_paths = []

    def extract(command, **kwargs):
        frame = Path(command[-1])
        temp_paths.append(frame)
        Image.new("RGB", (40, 20), "red").save(frame)
        both_extracted.wait(timeout=3)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(video_pipeline, "run_cancellable_process", extract)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(video_pipeline.build_thumbnail, [source, source]))
    assert len(set(temp_paths)) == 2
    assert results[0] == results[1]
    final_path, width, height = results[0]
    assert list(cache.iterdir()) == [final_path]
    with Image.open(final_path) as image:
        assert image.size == (width, height) == (40, 20)
        image.verify()


def test_thumbnail_encoder_failure_leaves_no_published_file(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.touch()
    cache = tmp_path / "thumbnails"
    monkeypatch.setattr(video_pipeline, "THUMB_CACHE_DIR", cache)
    monkeypatch.setattr(video_pipeline, "_FFMPEG_OVERRIDE", "ffmpeg")
    original_save = Image.Image.save

    def extract(command, **kwargs):
        original_save(Image.new("RGB", (40, 20)), command[-1], format="JPEG")
        return SimpleNamespace(returncode=0, stderr="")

    def fail_save(image, filename, *args, **kwargs):
        Path(filename).write_bytes(b"partial JPEG")
        raise OSError("disk full")

    monkeypatch.setattr(video_pipeline, "run_cancellable_process", extract)
    monkeypatch.setattr(Image.Image, "save", fail_save)
    with pytest.raises(OSError, match="disk full"):
        video_pipeline.build_thumbnail(source)
    assert list(cache.iterdir()) == []


def test_concurrent_photo_encoders_publish_independently(tmp_path, monkeypatch):
    source = tmp_path / "alpha.png"
    Image.new("RGBA", (30, 20), (10, 20, 30, 128)).save(source)
    cache = tmp_path / "compressed"
    monkeypatch.setattr(image_prepare, "IMAGE_COMPRESSION_CACHE_DIR", cache)
    both_written = Barrier(2)
    write_bytes = Path.write_bytes

    def write(path, data):
        result = write_bytes(path, data)
        if path.parent == cache:
            both_written.wait(timeout=5)
        return result

    monkeypatch.setattr(Path, "write_bytes", write)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(image_prepare.prepare_image_for_telegram, [source, source])
    assert first.upload_path == second.upload_path
    assert list(cache.iterdir()) == [first.upload_path]
    with Image.open(first.upload_path) as image:
        image.load()
        assert image.size == (30, 20)


def test_fallback_video_probe_preserves_cancellation_and_closes_once(tmp_path, monkeypatch):
    from threading import Event
    import imageio_ffmpeg
    from tdlib_media_uploader.media import video_probe

    cancelled = Event()
    finished = Event()
    closed = []

    class Reader:
        def __next__(self):
            cancelled.set()
            return {"size": (64, 32), "duration": 1}

        def close(self):
            closed.append(True)
            finished.set()

    source = tmp_path / "source.mp4"
    source.touch()
    monkeypatch.setattr(video_probe, "_find_ffprobe", lambda: None)
    monkeypatch.setattr(imageio_ffmpeg, "read_frames", lambda path: Reader())
    with pytest.raises(TimeoutError, match="取消"):
        video_probe.probe_video(source, cancel_event=cancelled)
    assert finished.wait(2)
    assert closed == [True]
