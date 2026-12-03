from pathlib import Path

from PIL import Image, __version__ as pillow_version
import pytest

from tdlib_media_uploader.config.loader import _path_contains
from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.uploader_database import store_media_metadata
from tdlib_media_uploader.media import image_prepare
from tdlib_media_uploader.media.image_probe import ImageMediaInfo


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
