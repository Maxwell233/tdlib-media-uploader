"""Keep generated media caches within their configured budgets."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
from stat import S_ISREG
from time import sleep, time_ns
from uuid import uuid4

from ..config.paths import IMAGE_COMPRESSION_CACHE_DIR, THUMBNAIL_CACHE_DIR
from ..core.filesystem import is_link_or_junction
from ..core.uploader_database import prune_media_metadata


@contextmanager
def atomic_artifact(destination: Path, *, suffix: str):
    """Publish only a complete media file, even when workers share a cache key."""
    temporary = destination.with_name(f"{destination.stem}.{uuid4().hex}.tmp{suffix}")
    try:
        yield temporary
        # Windows readers may briefly deny replacement of the prior JPEG.
        # Keep the old artifact intact until an atomic replacement succeeds.
        for delay in (0.01, 0.025, 0.05, 0.1, None):
            try:
                temporary.replace(destination)
                break
            except PermissionError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                sleep(delay)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def record_cache_access(path, stat):
    try:
        os.utime(path, ns=(time_ns(), stat.st_mtime_ns), follow_symlinks=False)
    except (OSError, NotImplementedError):
        pass


def prune_artifact_cache(directory, max_bytes, name_pattern):
    directory = Path(directory)
    if is_link_or_junction(directory):
        return
    candidates = []
    size = 0
    for path in directory.glob("*.jpg"):
        if not re.fullmatch(name_pattern, path.name):
            continue
        try:
            stat = path.stat(follow_symlinks=False)
        except OSError:
            continue
        if S_ISREG(stat.st_mode):
            size += stat.st_size
            candidates.append((max(stat.st_mtime_ns, stat.st_atime_ns), path, stat.st_size))
    if size <= max_bytes:
        return
    for _last_access, path, file_bytes in sorted(candidates):
        if size <= max_bytes:
            break
        try:
            path.unlink()
        except OSError:
            continue
        size -= file_bytes


def prune_media_artifacts(config, *, startup=False):
    """Enforce artifact budgets at startup and after a settled upload."""
    if startup:
        prune_media_metadata(config)
    thumbnail = r"[0-9a-f]{40}"
    photo = r"[0-9a-f]{64}"
    if startup:
        # Only thumbnails used the old, unsuffixed temporary name.
        thumbnail += r"(?:(?:\.[0-9a-f]{32})?\.tmp)?"
        photo += r"(?:\.[0-9a-f]{32}\.tmp)?"
    for directory, limit, pattern in (
        (THUMBNAIL_CACHE_DIR, getattr(config, "THUMBNAIL_CACHE_MAX_BYTES", None), thumbnail),
        (IMAGE_COMPRESSION_CACHE_DIR, getattr(config, "IMAGE_COMPRESSION_CACHE_MAX_BYTES", None), photo),
    ):
        if limit is not None:
            prune_artifact_cache(directory, limit, pattern + r"\.jpg")
