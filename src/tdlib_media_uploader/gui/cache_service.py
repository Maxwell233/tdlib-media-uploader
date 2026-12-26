# -*- coding: utf-8 -*-
"""Cache and temporary file maintenance service for TDLib Media Uploader GUI."""

from __future__ import annotations

from ..i18n import tr

import os
from pathlib import Path
import stat

from ..config.paths import (
    CAPTIONS_DIR,
    DATA_DIR,
    HISTORY_PATH,
    IMAGE_COMPRESSION_CACHE_DIR,
    IMAGE_STATE_DIR,
    LOG_DIR,
    MIXED_STATE_DIR,
    STAGING_CACHE_DIR,
    THUMBNAIL_CACHE_DIR,
    UPLOAD_INFLIGHT_DIR,
    VIDEO_PROCESSED_CACHE_DIR,
    VIDEO_STATE_DIR,
)
from ..core.filesystem import is_link_or_junction
from ..core.upload_state import reset_checkpoints
from ..core.uploader_database import database_for
from .config_service import get_cfg
from .tools import format_size

CACHE_TARGETS: dict[str, tuple[str, Path]] = {
    "video_state": (tr("视频上传状态"), VIDEO_STATE_DIR),
    "image_state": (tr("图片上传状态"), IMAGE_STATE_DIR),
    "mixed_state": (tr("混合上传状态"), MIXED_STATE_DIR),
    "thumb_cache": (tr("视频封面缓存"), THUMBNAIL_CACHE_DIR),
    "video_processed": (tr("已处理视频缓存"), VIDEO_PROCESSED_CACHE_DIR),
    "image_compression": (tr("图片压缩缓存"), IMAGE_COMPRESSION_CACHE_DIR),
    "video_album_captions": (tr("视频 Album 标题"), CAPTIONS_DIR / "video.json"),
    "image_album_captions": (tr("图片 Album 标题"), CAPTIONS_DIR / "image.json"),
    "mixed_album_captions": (tr("混合 Album 标题"), CAPTIONS_DIR / "mixed.json"),
    "upload_inflight": (tr("未确认上传记录"), UPLOAD_INFLIGHT_DIR),
    "media_metadata": (tr("媒体元数据缓存"), DATA_DIR / "uploader.db"),
    "staging": (tr("本地暂存文件"), STAGING_CACHE_DIR),
    "gui_history": (tr("GUI 历史记录"), HISTORY_PATH),
    "logs": (tr("运行日志"), LOG_DIR),
}
ALL_CACHE_KEYS = tuple(key for key in CACHE_TARGETS if key != "upload_inflight")
_CHECKPOINT_KINDS = {"video_state": "video", "image_state": "image", "mixed_state": "mixed"}


def current_cache_targets(base_targets: dict[str, tuple[str, Path]] | None = None) -> dict[str, tuple[str, Path]]:
    """Resolve dynamic cache locations, especially configured staging."""
    targets = dict(base_targets if base_targets is not None else CACHE_TARGETS)
    targets["staging"] = (tr("本地暂存文件"), Path(get_cfg("STAGING_DIR", STAGING_CACHE_DIR)))
    return targets


def cache_usage(path: Path, cancel_event=None) -> tuple[int, int]:
    """Return file count and byte size without following a directory symlink."""
    try:
        if is_link_or_junction(path):
            return (1, path.lstat().st_size)
        if path.is_file():
            return (1, path.stat().st_size)
        if not path.is_dir():
            return (0, 0)
        count = 0
        total = 0

        stack = [os.fspath(path)]
        while stack:
            if cancel_event is not None and cancel_event.is_set():
                break
            current_dir = stack.pop()
            try:
                with os.scandir(current_dir) as it:
                    for entry in it:
                        if cancel_event is not None and cancel_event.is_set():
                            break
                        try:
                            if entry.name == ".marker.json":
                                continue
                            is_junction = getattr(entry, "is_junction", None)
                            if entry.is_symlink() or (
                                callable(is_junction) and is_junction()
                            ):
                                continue
                            info = entry.stat(follow_symlinks=False)
                            if stat.S_ISREG(info.st_mode):
                                count += 1
                                total += info.st_size
                            elif stat.S_ISDIR(info.st_mode):
                                stack.append(entry.path)
                        except OSError:
                            continue
            except OSError:
                continue

        return (count, total)
    except OSError:
        return (0, 0)


def cache_status_text(cancel_event=None) -> str:
    """Return human-readable summary of all cache targets."""
    rows = []
    database_path = DATA_DIR / "uploader.db"
    for key, (label, path) in current_cache_targets().items():
        if cancel_event is not None and cancel_event.is_set():
            return tr("统计已取消")
        if database_path.is_file() and key in {*_CHECKPOINT_KINDS, "upload_inflight", "media_metadata"}:
            database = database_for(database_path)
            with database.read() as connection:
                if key in _CHECKPOINT_KINDS:
                    prefix = database.key(path) + os.sep
                    count, total = connection.execute(
                        "SELECT COUNT(*), COALESCE(SUM(length(CAST(metadata AS BLOB))), 0) FROM checkpoint_items "
                        "WHERE substr(source_key, 1, ?)=?", (len(prefix), prefix)
                    ).fetchone()
                elif key == "upload_inflight":
                    count, total = connection.execute(
                        "SELECT COUNT(*), COALESCE(SUM(length(CAST(metadata AS BLOB))), 0) FROM inflight "
                        "WHERE journal_root=? AND status<>'FAILED'", (database.key(path),)
                    ).fetchone()
                else:
                    count, total = connection.execute(
                        "SELECT COUNT(*), COALESCE(SUM(length(CAST(metadata AS BLOB))), 0) FROM media_metadata_cache"
                    ).fetchone()
            rows.append(tr('{0} {1} 项 · {2}').format(label, count, format_size(total)))
            continue
        if not (path.exists() or path.is_symlink()):
            continue
        count, total = cache_usage(path, cancel_event=cancel_event)
        rows.append(tr('{0} {1} 项 · {2}').format(label, count, format_size(total)))
    from ..core.uploader_database import cache_metrics
    from ..i18n import label
    hits, total = cache_metrics()
    if total:
        rows.append(label("元数据命中 ", "Metadata hits ") + f"{hits}/{total} ({hits/total:.0%})")
    return tr("当前应用缓存：") + (" · ".join(rows) if rows else tr("无"))


def remove_cache_path(path: Path, *, key=None, cancel_event=None, progress=None) -> None:
    """Only purge recognized app outputs. Leave unrelated media and links intact."""
    import re
    from ..media.video_prepare import cleanup_processed_group, safe_group_key

    if is_link_or_junction(path):
        raise RuntimeError(tr('不清理链接目录 {0}').format(path))
    if key == "gui_history" and path == HISTORY_PATH:
        from ..core.archive import database, clear
        with database().write() as db:
            clear(db)
    if key == "gui_history" or key in {
        "video_album_captions", "image_album_captions", "mixed_album_captions"
    }:
        if path.is_file():
            path.unlink()
        return
    patterns = {
        "thumb_cache": r"[0-9a-f]{40}(?:\.[0-9a-f]{32})?(?:\.tmp)?\.jpg",
        "image_compression": r"[0-9a-f]{64}(?:\.[0-9a-f]{32}\.tmp)?\.jpg",
        "logs": r"(?:app|tdlib)\.log(?:\.\d+)?",
    }
    for child in path.iterdir():
        if cancel_event is not None and cancel_event.is_set():
            return
        if is_link_or_junction(child):
            continue
        if progress:
            progress(str(child))
        if key == "video_processed":
            if child.is_dir() and safe_group_key(child.name) == child.name:
                cleanup_processed_group(child.name, root=path)
        elif key in patterns and re.fullmatch(patterns[key], child.name) and child.is_file():
            child.unlink(missing_ok=True)


def clear_cache(
    keys: tuple[str, ...],
    targets: dict[str, tuple[str, Path]] | None = None,
    *, cancel_event=None, progress=None,
) -> tuple[list[str], list[str]]:
    """Clear specified cache components, returning lists of cleared labels and errors."""
    removed = []
    errors = []
    active_targets = targets if targets is not None else current_cache_targets()
    from ..config.paths import check_media_source
    for field in ("VIDEO_DIR", "IMAGE_DIR", "MIXED_DIR"):
        source = get_cfg(field)
        if source:
            check_media_source(source, get_cfg("STAGING_DIR"), resolve=True)
    if set(keys).intersection({"staging", "video_processed", "thumb_cache", "image_compression"}):
        from ..core.upload_journal import InflightJournal
        if InflightJournal().list_unresolved():
            return [], [tr("存在未确认上传，请先核对后再清理媒体缓存。")]
    for key in keys:
        if cancel_event is not None and cancel_event.is_set():
            break
        if key not in active_targets or key == "upload_inflight":
            continue
        label, path = active_targets[key]
        production_checkpoint = key in _CHECKPOINT_KINDS and path == CACHE_TARGETS[key][1]
        metadata_cache = key == "media_metadata" and path == CACHE_TARGETS[key][1]
        if not (production_checkpoint or path.exists() or path.is_symlink()):
            continue
        try:
            if production_checkpoint or metadata_cache:
                if progress is not None:
                    progress(str(path))
                database = database_for(DATA_DIR / "uploader.db")
                if production_checkpoint:
                    reset_checkpoints(database, path, _CHECKPOINT_KINDS[key])
                else:
                    with database.write() as connection:
                        connection.execute("DELETE FROM media_metadata_cache")
            elif key == "staging":
                from ..upload.staging import cleanup_staging
                cleanup_staging(path, remove_empty=True, cancel_event=cancel_event, progress=progress)
            else:
                remove_cache_path(path, key=key, cancel_event=cancel_event, progress=progress)
            if cancel_event is not None and cancel_event.is_set():
                break
            removed.append(label)
        except (OSError, RuntimeError) as exc:
            errors.append(f"{label}：{exc}")
    return removed, errors


__all__ = [
    "ALL_CACHE_KEYS",
    "CACHE_TARGETS",
    "cache_status_text",
    "cache_usage",
    "clear_cache",
    "current_cache_targets",
    "remove_cache_path",
]
