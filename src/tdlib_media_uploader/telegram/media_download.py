# -*- coding: utf-8 -*-
"""Download media files from Telegram history with progress and cancellation.

Qt-free so both tests and GUI worker threads can reuse the same backend.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import threading
import time as _time
from typing import Any, Callable, Iterable, Mapping

from ..core.logging import write_app_log
from .rate_limit import RequestPacer, call_paced
from .scan_scope import ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope
from .tdlib_common import TDLibError

DEFAULT_MAX_CONCURRENT = 2
DEFAULT_POLL_INTERVAL = 0.2
# Hard deadline is renewed whenever real progress is made, so slow-but-healthy
# links are never killed midway through a multi-gigabyte file.
DOWNLOAD_TIMEOUT_SECONDS = 1800.0
STALL_WINDOW_SECONDS = 90.0
STALL_MIN_PROGRESS_BYTES = 512 * 1024
STALL_RESTART_MAX = 4
STALL_RESTART_BACKOFF_SECONDS = (0.5, 1.0, 2.0, 4.0)
DOWNLOAD_FINALIZE_TIMEOUT_SECONDS = 120.0
DOWNLOAD_MAX_ATTEMPTS = 3
DOWNLOAD_RETRY_BACKOFF_SECONDS = (3.0, 8.0, 20.0)
STALE_TEMP_MAX_AGE_SECONDS = 30 * 60
SPEED_WINDOW_SECONDS = 4.0
CHECKPOINT_VERSION = 1
CHECKPOINT_MAX_AGE_SECONDS = 30 * 24 * 3600

# TDLib nests the actual ``file`` object inside a media descriptor:
#   messageVideo -> video (video) -> video (file)
#   messageDocument -> document (document) -> document (file)
#   messageVoiceNote -> voice_note (voiceNote) -> voice (file)
# Only messagePhoto has the file directly at photo.sizes[N].photo.
CONTENT_PAYLOAD_KEYS: dict[str, str] = {
    "messageVideo": "video",
    "messageAnimation": "animation",
    "messageDocument": "document",
    "messageAudio": "audio",
    "messageVoiceNote": "voice_note",
    "messageVideoNote": "video_note",
}
CONTENT_FILE_PATHS: dict[str, tuple[str, str]] = {
    "messageVideo": ("video", "video"),
    "messageAnimation": ("animation", "animation"),
    "messageDocument": ("document", "document"),
    "messageAudio": ("audio", "audio"),
    "messageVoiceNote": ("voice_note", "voice"),
    "messageVideoNote": ("video_note", "video"),
}
CONTENT_TYPE_LABELS: dict[str, str] = {
    "messagePhoto": "图片",
    "messageVideo": "视频",
    "messageAnimation": "动图",
    "messageDocument": "文件",
    "messageAudio": "音频",
    "messageVoiceNote": "语音",
    "messageVideoNote": "圆形视频",
}
CONTENT_EXTENSIONS: dict[str, str] = {
    "messagePhoto": ".jpg",
    "messageVideo": ".mp4",
    "messageAnimation": ".mp4",
    "messageDocument": ".bin",
    "messageAudio": ".mp3",
    "messageVoiceNote": ".ogg",
    "messageVideoNote": ".mp4",
}
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)


class DownloadCancelled(RuntimeError):
    """The user stopped the download job."""


class DownloadPaused(RuntimeError):
    """The user paused the job; partial progress is kept for resuming later."""


@dataclass(frozen=True)
class DownloadItem:
    message_id: int
    content_type: str
    file_id: int
    file_name: str = ""
    size: int = 0
    date: int = 0
    album_id: int = 0
    mime_type: str = ""
    caption: str = ""
    local_path: str = ""
    local_done: bool = False

    @property
    def label(self) -> str:
        return CONTENT_TYPE_LABELS.get(self.content_type, self.content_type or "媒体")


@dataclass(frozen=True)
class DownloadOptions:
    directory: str | Path = ""
    by_album: bool = True  # compatibility alias; now means "group by source"
    by_source: bool | None = None
    source_label: str = ""
    protected_content: bool = False
    cache_dir: str | Path = ""
    resume_dir: str | Path = ""
    skip_existing: bool = True
    max_concurrent: int = DEFAULT_MAX_CONCURRENT
    content_types: frozenset[str] | tuple[str, ...] | set[str] | None = None
    max_rate_wait: float = 600.0
    poll_interval: float = DEFAULT_POLL_INTERVAL

    def normalized(self) -> "DownloadOptions":
        try:
            concurrent = max(1, min(8, int(self.max_concurrent)))
        except (TypeError, ValueError):
            concurrent = DEFAULT_MAX_CONCURRENT
        try:
            poll = max(0.05, min(5.0, float(self.poll_interval)))
        except (TypeError, ValueError):
            poll = DEFAULT_POLL_INTERVAL
        types = frozenset(str(k) for k in self.content_types) if self.content_types else None
        by_source = bool(self.by_source if self.by_source is not None else self.by_album)
        return DownloadOptions(
            directory=self.directory,
            by_album=by_source,
            by_source=by_source,
            source_label=str(self.source_label or "").strip(),
            protected_content=bool(self.protected_content),
            cache_dir=self.cache_dir,
            resume_dir=self.resume_dir,
            skip_existing=bool(self.skip_existing),
            max_concurrent=concurrent,
            content_types=types,
            max_rate_wait=max(0.0, float(self.max_rate_wait or 0.0)),
            poll_interval=poll,
        )


@dataclass
class DownloadResult:
    downloaded: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    total: int = 0

    @property
    def ok_count(self) -> int:
        return len(self.downloaded) + len(self.skipped)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def media_file_info(message: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract the primary downloadable file from a TDLib ``message``."""
    if not isinstance(message, Mapping):
        return None
    content = message.get("content")
    if not isinstance(content, Mapping):
        return None
    content_type = str(content.get("@type") or "")
    caption_obj = content.get("caption")
    caption = caption_obj.get("text", "") if isinstance(caption_obj, Mapping) else ""
    base: dict[str, Any] = {
        "message_id": _int(message.get("id")),
        "content_type": content_type,
        "date": _int(message.get("date")),
        "album_id": _int(message.get("media_album_id")),
        "caption": str(caption or ""),
    }

    def local_info(payload: Mapping[str, Any]) -> dict[str, Any]:
        local = payload.get("local") if isinstance(payload.get("local"), Mapping) else {}
        return {
            "local_path": str(local.get("path") or ""),
            "local_done": local.get("is_done") is True,
        }

    if content_type == "messagePhoto":
        photo = content.get("photo")
        if not isinstance(photo, Mapping):
            return None
        sizes = [s for s in (photo.get("sizes") or ()) if isinstance(s, Mapping)]
        if not sizes:
            return None
        largest = max(sizes, key=lambda s: _int(s.get("width")) * _int(s.get("height")))
        payload = largest.get("photo") if isinstance(largest.get("photo"), Mapping) else None
        if not isinstance(payload, Mapping):
            return None
        return {
            **base,
            **local_info(payload),
            "file_id": _int(payload.get("id")),
            "size": _int(payload.get("size")),
            "file_name": "",
            "mime_type": str(payload.get("mime_type") or "image/jpeg"),
        }
    path = CONTENT_FILE_PATHS.get(content_type)
    if path is None:
        return None
    wrapper = content.get(path[0])
    if not isinstance(wrapper, Mapping):
        return None
    payload = wrapper.get(path[1])
    if not isinstance(payload, Mapping):
        return None
    file_id = _int(payload.get("id"))
    if file_id <= 0:
        return None
    # file_name / mime_type live on the media descriptor (video, animation,
    # document, audio, voiceNote), not on the nested file object.
    raw_name = wrapper.get("file_name") or payload.get("file_name")
    mime_type = wrapper.get("mime_type") or payload.get("mime_type")
    return {
        **base,
        **local_info(payload),
        "file_id": file_id,
        "size": _int(payload.get("size") or payload.get("expected_size")),
        "file_name": str(raw_name or "").strip(),
        "mime_type": str(mime_type or ""),
    }


def download_items(
    messages: Iterable[Any],
    *,
    content_types: Iterable[str] | None = None,
) -> list[DownloadItem]:
    """Build a stable, oldest-first list of downloadable media items."""
    allowed = frozenset(str(k) for k in content_types) if content_types else None
    items: list[DownloadItem] = []
    for raw in messages or ():
        info = media_file_info(raw)
        if info is None or info["file_id"] <= 0:
            continue
        if allowed is not None and info["content_type"] not in allowed:
            continue
        items.append(DownloadItem(
            message_id=info["message_id"],
            content_type=info["content_type"],
            file_id=info["file_id"],
            file_name=info["file_name"],
            size=info["size"],
            date=info["date"],
            album_id=info["album_id"],
            mime_type=info["mime_type"],
            caption=info["caption"],
            local_path=info.get("local_path", ""),
            local_done=bool(info.get("local_done", False)),
        ))
    items.sort(key=lambda item: item.message_id)
    return items


def sanitize_filename(name: str) -> str:
    """Return a Windows-safe single file name component."""
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = _INVALID_CHARS.sub("_", text)
    text = "".join(" " if ch in "\r\n\t" else ch for ch in text).strip()
    text = text.rstrip(". ")
    stem, dot, suffix = text.rpartition(".")
    if dot and stem and len(suffix) <= 8 and suffix.isalnum():
        base, ext = stem, dot + suffix
    else:
        base, ext = text, ""
    base = base.strip().rstrip(". ")
    if base.upper() in _RESERVED_NAMES:
        base = "_" + base
    if not base:
        base = "media"
    return (base[:120] + ext)[:160]


def fallback_filename(item: DownloadItem) -> str:
    """Generate a readable name when Telegram provides no file name."""
    ext = ""
    if item.file_name and "." in item.file_name:
        ext = "." + item.file_name.rsplit(".", 1)[-1].lower()
    elif item.mime_type and "/" in item.mime_type:
        subtype = item.mime_type.rsplit("/", 1)[-1].split(";")[0].strip()
        if re.fullmatch(r"[a-z0-9.+-]{1,12}", subtype):
            ext = "." + subtype
    if not ext or ext == ".bin":
        ext = CONTENT_EXTENSIONS.get(item.content_type, ".bin")
    when = datetime.fromtimestamp(item.date).strftime("%Y%m%d_%H%M%S") if item.date > 0 else "unknown"
    return sanitize_filename(f"{item.label}_{when}_{item.message_id}{ext}")


def is_protected_chat(chat: Any) -> bool:
    """Whether TDLib reports the chat as having protected (non-savable) content."""
    return isinstance(chat, Mapping) and chat.get("has_protected_content") is True


def source_folder_name(
    target: Mapping[str, Any] | None,
    names: Mapping[str, str] | None = None,
) -> str:
    """Build one safe subfolder name: channel, group topic, or plain group."""
    target = target if isinstance(target, Mapping) else {}
    names = names if isinstance(names, Mapping) else {}
    chat = str(names.get("chat_title") or "").strip()
    chat_id = _int(target.get("chat_id"))
    is_channel = str(target.get("target_mode") or "") == "channel"
    if not chat:
        chat = f"Chat {chat_id}" if chat_id else "Telegram"
    base = chat
    if not is_channel:
        topic = str(names.get("topic_name") or "").strip()
        topic_id = _int(target.get("forum_topic_id"))
        if topic:
            base = f"{chat}-{topic}"
        elif topic_id:
            base = f"{chat}-话题 {topic_id}"
    return sanitize_filename(base)


def download_target_directory(
    directory: str | Path,
    *,
    by_source: bool = True,
    source_label: str = "",
) -> Path:
    """Return the effective folder for the current source (root or source subfolder)."""
    root = Path(directory)
    label = str(source_label or "").strip()
    if by_source and label:
        return root / sanitize_filename(label)
    return root


def resolve_destination(
    directory: str | Path,
    item: DownloadItem,
    *,
    by_album: bool = True,
    skip_existing: bool = True,
    by_source: bool | None = None,
    source_label: str = "",
) -> tuple[Path, bool]:
    """Return ``(path, already_complete)`` for one item, avoiding name collisions."""
    group = bool(by_source if by_source is not None else by_album)
    root = download_target_directory(directory, by_source=group, source_label=source_label)
    name = sanitize_filename(item.file_name) if item.file_name else fallback_filename(item)
    candidate = root / name
    if skip_existing and candidate.is_file() and (not item.size or candidate.stat().st_size == item.size):
        return candidate, True
    if candidate.exists():
        stem, dot, suffix = name.rpartition(".")
        base, ext = (stem, dot + suffix) if dot and stem else (name, "")
        for index in range(2, 10000):
            candidate = root / f"{base}_{index}{ext}"
            if not candidate.exists():
                break
            # A previous download of this message may have been saved under a
            # collision suffix because another message used the same filename.
            # Recognise that complete copy instead of leaving a stale 99% state.
            if (
                skip_existing and item.size > 0 and candidate.is_file()
                and candidate.stat().st_size == item.size
            ):
                return candidate, True
    return candidate, False


def _size_matches(size: int, expected: int) -> bool:
    """Require an exact byte count so same-named messages cannot swap content."""
    if expected <= 0:
        return True
    return size == expected


def _protected_cached_path(item: DownloadItem, options: DownloadOptions) -> Path | None:
    """Find an already downloaded local file without contacting Telegram.

    Prefer the exact path reported by TDLib.  Filename fallback is restricted to
    exact names inside ``cache_dir`` (excluding ``temp``) with a strict size
    check, so different messages sharing a name cannot silently swap content.
    """
    expected = _int(item.size)
    exact = Path(item.local_path) if item.local_path else None
    candidates: list[Path] = [exact] if exact is not None else []
    cache = Path(options.cache_dir) if options.cache_dir else None
    if cache is not None and cache.is_dir():
        names = [n for n in (item.file_name, fallback_filename(item)) if n]
        for name in names:
            base = sanitize_filename(name)
            if not base:
                continue
            for found in cache.rglob(base):
                if not found.is_file():
                    continue
                try:
                    found.relative_to(cache / "temp")
                except ValueError:
                    candidates.append(found)
                if len(candidates) >= 200:
                    break
            if len(candidates) >= 200:
                break
    best: tuple[float, str, Path] | None = None
    for path in candidates:
        try:
            if not path.is_file():
                continue
            info = path.stat()
        except OSError:
            continue
        if not _size_matches(info.st_size, expected):
            continue
        if exact is not None and path.resolve() == exact.resolve():
            return path
        rank = (info.st_mtime, str(path), path)
        if best is None or rank > best:
            best = rank
    return best[2] if best is not None else _complete_cached_file(item, options, expected)


def _complete_cached_file(
    item: DownloadItem,
    options: DownloadOptions,
    expected_size: int | None = None,
    *,
    size_fallback: bool = False,
    min_mtime: float | None = None,
) -> Path | None:
    """Locate a completed file already written by TDLib into its cache dir.

    TDLib appends disambiguating suffixes such as ``_(0)`` when a filename
    already exists (e.g. ``1204 (2)_(0).mp4``), so exact-name lookup misses
    files that are in fact fully downloaded.  Only files outside ``cache/temp``
    are returned, and the byte size must match exactly.
    """
    expected = _int(expected_size) or _int(item.size)
    if expected <= 0:
        return None
    cache = Path(options.cache_dir) if options.cache_dir else None
    if cache is None or not cache.is_dir():
        return None

    candidates: list[tuple[float, str, Path]] = []

    def _consider(path: Path, exact: bool = False) -> Path | None:
        try:
            path.relative_to(cache / "temp")
        except ValueError:
            pass
        else:
            return None
        try:
            info = path.stat()
        except OSError:
            return None
        if not path.is_file() or info.st_size != expected:
            return None
        if min_mtime is not None and info.st_mtime + 60.0 < min_mtime:
            return None
        if exact:
            return path
        candidates.append((info.st_mtime, str(path), path))
        return None

    exact = Path(item.local_path) if item.local_path else None
    if exact is not None:
        hit = _consider(exact, exact=True)
        if hit is not None:
            return hit
    for name in [n for n in (item.file_name, fallback_filename(item)) if n]:
        base = sanitize_filename(name)
        stem, dot, suffix = base.rpartition(".")
        patterns = [base] + ([f"{stem}_*{suffix}"] if dot and stem else [])
        for pattern in patterns:
            try:
                matches = list(cache.rglob(pattern))
            except OSError:
                continue
            for found in matches:
                hit = _consider(found, exact=True)
                if hit is not None:
                    return hit
    if size_fallback:
        try:
            for found in cache.rglob("*"):
                _consider(found)
        except OSError:
            pass
    if candidates:
        return max(candidates)[2]
    return None


def _file_state(update: Mapping[str, Any]) -> dict[str, Any]:
    local = update.get("local") if isinstance(update.get("local"), Mapping) else {}
    return {
        "done": local.get("is_done") is True,
        "path": str(local.get("path") or ""),
        "downloaded": _int(local.get("downloaded_size")),
        "size": _int(update.get("expected_size") or local.get("downloaded_size")),
    }


def _merge_state(previous: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """Keep the freshest progress when a response races with an ``updateFile``."""
    if not previous:
        return incoming
    merged = dict(incoming)
    if previous.get("done") and not merged.get("done"):
        return dict(previous)
    if _int(previous.get("downloaded")) > _int(merged.get("downloaded")):
        merged["downloaded"] = _int(previous["downloaded"])
    merged["path"] = merged.get("path") or previous.get("path", "")
    merged["size"] = merged.get("size") or previous.get("size", 0)
    return merged


def _copy_file(source: str | Path, destination: Path) -> None:
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(f"TDLib 缓存文件不存在：{source_path}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_path, destination)


def _temp_path_of(path_value: Any, cache_dir: Any) -> Path | None:
    """Return ``path`` only when it is an incomplete temp file under ``cache_dir/temp``."""
    if not path_value or not cache_dir:
        return None
    try:
        temp_root = (Path(cache_dir) / "temp").resolve()
        candidate = Path(str(path_value)).resolve()
        candidate.relative_to(temp_root)
    except (OSError, ValueError, TypeError):
        return None
    return candidate


def cleanup_download_temp(
    request: Callable[[dict], Any] | None,
    file_id: int,
    options: DownloadOptions,
    *,
    local_path: str = "",
) -> bool:
    """Cancel a stalled/failed download and remove its incomplete temp file."""
    removed = False
    if request is not None:
        try:
            request({"@type": "cancelDownloadFile", "file_id": int(file_id), "only_if_pending": False})
        except Exception:  # noqa: BLE001 - best-effort cancellation
            pass
        try:
            info = request({"@type": "getFile", "file_id": int(file_id)})
            local = info.get("local") if isinstance(info, Mapping) else {}
            candidate = _temp_path_of(local.get("path"), options.cache_dir)
            if candidate is not None:
                candidate.unlink(missing_ok=True)
                removed = True
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass
    candidate = _temp_path_of(local_path, options.cache_dir)
    if candidate is not None:
        try:
            candidate.unlink(missing_ok=True)
            removed = True
        except OSError:
            pass
    return removed


def prune_stale_temp_files(
    cache_dir: Any,
    *,
    max_age: float = STALE_TEMP_MAX_AGE_SECONDS,
    now: float | None = None,
) -> tuple[int, int]:
    """Remove numeric TDLib temp files untouched for ``max_age`` seconds.

    Returns ``(removed_count, freed_bytes)``. Never touches completed files or
    non-numeric entries, so valid caches and the file database stay intact.
    """
    if not cache_dir:
        return (0, 0)
    temp_root = Path(cache_dir) / "temp"
    if not temp_root.is_dir():
        return (0, 0)
    current = float(now if now is not None else _time.time())
    count = 0
    freed = 0
    for entry in temp_root.iterdir():
        try:
            if not entry.name.isdigit() or not entry.is_file():
                continue
            info = entry.stat()
            if current - info.st_mtime < max_age:
                continue
            entry.unlink()
            count += 1
            freed += info.st_size
        except OSError:
            continue
    return (count, freed)


def _resume_root(cache_dir: Any, resume_dir: Any = "") -> Path | None:
    """Return the directory holding paused-download checkpoints."""
    explicit = Path(resume_dir) if resume_dir else None
    if explicit is not None:
        return explicit
    cache = Path(cache_dir) if cache_dir else None
    return cache.parent / "download_resume" if cache is not None else None


def _checkpoint_paths(
    cache_dir: Any, message_id: int, file_id: int, resume_dir: Any = "",
    *, expected_size: int = 0,
) -> tuple[Path, Path] | None:
    """Checkpoint key.

    TDLib may assign a new ``file_id`` for the same message across sessions, so
    the stable key is ``message_id + expected_size``.  Pass ``expected_size=0``
    for the legacy ``message_id + file_id`` key (still used for reading and
    cleaning up old checkpoints).
    """
    root = _resume_root(cache_dir, resume_dir)
    if root is None:
        return None
    size = _int(expected_size)
    key = f"{int(message_id)}_{size}" if size > 0 else f"{int(message_id)}_{int(file_id)}"
    return root / f"{key}.json", root / f"{key}.part"


def save_download_checkpoint(
    cache_dir: Any,
    *,
    message_id: int,
    file_id: int,
    expected_size: int,
    downloaded_size: int,
    temp_path: Any = "",
    file_name: str = "",
    resume_dir: Any = "",
) -> bool:
    """Persist incomplete temp bytes so a paused download can resume after restart.

    Follows IDM's rule: keep partial data only while paused, remove it as soon
    as the file completes.  Returns False when no valid partial data exists.
    """
    expected = _int(expected_size)
    downloaded = _int(downloaded_size)
    if expected <= 0 or downloaded <= 0 or downloaded >= expected:
        return False
    source = Path(temp_path) if temp_path else None
    if source is None or not source.is_file():
        return False
    paths = _checkpoint_paths(cache_dir, message_id, file_id, resume_dir, expected_size=expected)
    if paths is None:
        return False
    meta_path, part_path = paths
    try:
        if source.stat().st_size != downloaded:
            return False
        part_path.parent.mkdir(parents=True, exist_ok=True)
        temp_part = part_path.with_name(part_path.name + ".tmp")
        shutil.copy2(source, temp_part)
        temp_part.replace(part_path)
        if meta_path != _checkpoint_paths(cache_dir, message_id, file_id, resume_dir)[0]:
            _remove_checkpoint_files(
                _checkpoint_paths(cache_dir, message_id, file_id, resume_dir)
            )
        meta = {
            "version": CHECKPOINT_VERSION,
            "message_id": int(message_id),
            "file_id": int(file_id),
            "expected_size": expected,
            "downloaded_size": downloaded,
            "temp_name": source.name,
            "file_name": str(file_name or ""),
            "updated_at": _time.time(),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return True
    except OSError:
        return False


def _remove_checkpoint_files(paths: tuple[Path, Path] | None) -> None:
    if paths is None:
        return
    meta_path, part_path = paths
    for path in (meta_path, part_path, part_path.with_name(part_path.name + ".tmp")):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def load_download_checkpoint(
    cache_dir: Any,
    *,
    message_id: int,
    file_id: int,
    expected_size: int = 0,
    resume_dir: Any = "",
) -> dict[str, Any] | None:
    """Load a verified checkpoint, or None when stale/mismatched.

    Prefers the stable ``message_id + expected_size`` key and falls back to the
    legacy ``message_id + file_id`` key so checkpoints from older versions stay
    usable across a file_id change.
    """
    candidates = [
        _checkpoint_paths(cache_dir, message_id, file_id, resume_dir, expected_size=expected_size),
    ]
    if _int(expected_size) > 0:
        candidates.append(_checkpoint_paths(cache_dir, message_id, file_id, resume_dir))
    for paths in candidates:
        if paths is None:
            continue
        meta_path, part_path = paths
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, Mapping) or meta.get("version") != CHECKPOINT_VERSION:
            continue
        expected = _int(expected_size) or _int(meta.get("expected_size"))
        downloaded = _int(meta.get("downloaded_size"))
        if expected <= 0 or downloaded <= 0 or downloaded >= expected:
            continue
        if _int(meta.get("expected_size")) != expected:
            continue
        try:
            if part_path.stat().st_size != downloaded:
                continue
        except OSError:
            continue
        result = dict(meta)
        result["expected_size"] = expected
        result["downloaded_size"] = downloaded
        result["part_path"] = str(part_path)
        return result
    return None


def clear_download_checkpoint(
    cache_dir: Any, message_id: int, file_id: int, resume_dir: Any = "",
    *, expected_size: int = 0,
) -> None:
    """Remove checkpoint files once a download completes or is cancelled."""
    _remove_checkpoint_files(
        _checkpoint_paths(cache_dir, message_id, file_id, resume_dir, expected_size=expected_size)
    )
    _remove_checkpoint_files(_checkpoint_paths(cache_dir, message_id, file_id, resume_dir))


def prune_stale_checkpoints(
    cache_dir: Any,
    *,
    max_age: float = CHECKPOINT_MAX_AGE_SECONDS,
    now: float | None = None,
    resume_dir: Any = "",
) -> tuple[int, int]:
    """Remove checkpoints older than ``max_age`` or with missing/corrupt parts."""
    root = _resume_root(cache_dir, resume_dir)
    if root is None or not root.is_dir():
        return (0, 0)
    current = float(now if now is not None else _time.time())
    count = 0
    freed = 0
    try:
        metas = list(root.glob("*.json"))
    except OSError:
        return (0, 0)
    for meta_path in metas:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(meta, Mapping):
                continue
            part = meta_path.with_name(meta_path.stem + ".part")
            age = current - float(meta.get("updated_at") or meta_path.stat().st_mtime)
            stale = age >= max_age
            invalid = (
                not part.is_file()
                or part.stat().st_size != _int(meta.get("downloaded_size"))
                or _int(meta.get("downloaded_size")) <= 0
            )
            if not stale and not invalid:
                continue
            size = part.stat().st_size if part.is_file() else 0
            meta_path.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
            count += 1
            freed += size
        except (OSError, ValueError, TypeError):
            continue
    return (count, freed)


def _restore_resume_temp(options: DownloadOptions, checkpoint: Mapping[str, Any]) -> bool:
    """Place the saved partial bytes back into TDLib's temp path before offset resume."""
    cache = Path(options.cache_dir) if options.cache_dir else None
    if cache is None:
        return False
    temp_name = str(checkpoint.get("temp_name") or "")
    if not temp_name or Path(temp_name).name != temp_name:
        return False
    target = cache / "temp" / temp_name
    expected = _int(checkpoint.get("downloaded_size"))
    if expected <= 0:
        return False
    try:
        if target.is_file() and target.stat().st_size == expected:
            return True
        part = Path(str(checkpoint.get("part_path") or ""))
        if not part.is_file() or part.stat().st_size != expected:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(target.name + ".resume")
        shutil.copy2(part, staged)
        staged.replace(target)
        return target.stat().st_size == expected
    except OSError:
        return False


def _emit_item_progress(
    item_progress: Callable[[dict[str, Any]], None] | None,
    *,
    item: DownloadItem,
    state: str,
    downloaded: int = 0,
    size: int = 0,
    speed_bps: float = 0.0,
) -> None:
    if item_progress is None:
        return
    try:
        item_progress({
            "message_id": item.message_id,
            "file_id": item.file_id,
            "state": state,
            "downloaded": max(0, int(downloaded)),
            "size": max(0, int(size)),
            "speed_bps": max(0.0, float(speed_bps)),
        })
    except Exception:  # noqa: BLE001 - progress reporting must never break a download
        pass


def _is_retryable_download_error(exc: BaseException) -> bool:
    """Only transient failures are retried; permanent errors fail fast."""
    if isinstance(exc, (DownloadCancelled, DownloadPaused, KeyboardInterrupt, SystemExit)):
        return False
    if isinstance(exc, (FileNotFoundError, PermissionError, ValueError)):
        return False
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (28, 112):  # disk full
        return False
    if isinstance(exc, TDLibError):
        code = getattr(exc, "code", None)
        if isinstance(code, int) and 400 <= code < 500:
            return False
    return isinstance(exc, (TimeoutError, ConnectionError, RuntimeError, OSError))


def _persist_progress_checkpoint(
    item: DownloadItem,
    options: DownloadOptions,
    states: dict[int, dict[str, Any]],
    lock: threading.Lock,
    effective_id: int,
    state: dict[str, Any],
    request: Callable[[dict], Any] | None = None,
) -> bool:
    """Save partial bytes before retrying or failing so the next run can resume.

    Trust the actual temp-file byte count over TDLib's reported downloaded_size,
    which can lag behind buffered writes; otherwise the checkpoint would stay
    stuck at an older offset and hundreds of MB would be lost on resume.
    """
    with lock:
        current = states.get(effective_id, state)
    downloaded = _int(current.get("downloaded"))
    expected = _int(current.get("size")) or item.size
    temp = _temp_path_of(current.get("path"), options.cache_dir)
    if (temp is None or not temp.is_file()) and request is not None:
        try:
            info = request({"@type": "getFile", "file_id": effective_id})
            if isinstance(info, Mapping):
                file_state = _file_state(info)
                downloaded = _int(file_state.get("downloaded")) or downloaded
                expected = _int(file_state.get("size")) or expected
                temp = _temp_path_of(file_state.get("path"), options.cache_dir)
        except Exception:  # noqa: BLE001 - checkpointing is best effort
            pass
    if temp is None or not temp.is_file():
        return False
    try:
        actual = temp.stat().st_size
    except OSError:
        return False
    if actual > 0:
        downloaded = actual
    if downloaded <= 0 or expected <= 0 or downloaded >= expected:
        return False
    return save_download_checkpoint(
        options.cache_dir, message_id=item.message_id, file_id=effective_id,
        expected_size=expected, downloaded_size=downloaded, temp_path=temp,
        file_name=item.file_name, resume_dir=options.resume_dir,
    )


def _response_file_id(response: Any) -> int:
    """Resolve the actual file id TDLib returned for a downloadFile request."""
    if not isinstance(response, Mapping):
        return 0
    nested = response.get("file")
    if isinstance(nested, Mapping) and _int(nested.get("id")) > 0:
        return _int(nested.get("id"))
    return _int(response.get("id"))


def _has_temp_activity(options: DownloadOptions) -> bool:
    """Whether TDLib has any incomplete temp file that might be resumable."""
    cache = Path(options.cache_dir) if options.cache_dir else None
    if cache is None:
        return False
    temp = cache / "temp"
    if not temp.is_dir():
        return False
    try:
        return any(entry.name.isdigit() and entry.is_file() for entry in temp.iterdir())
    except OSError:
        return False


def _cancel_active_download(request: Callable[[dict], Any], effective_id: int) -> None:
    """Stop a wedged TDLib transfer so a fresh downloadFile can open a new connection."""
    try:
        request({"@type": "cancelDownloadFile", "file_id": int(effective_id),
                 "only_if_pending": False})
    except Exception:  # noqa: BLE001 - best effort
        pass


def _resume_anchor_state(
    item: DownloadItem,
    request: Callable[[dict], Any],
    options: DownloadOptions,
    states: dict[int, dict[str, Any]],
    lock: threading.Lock,
    effective_id: int,
    offset: int,
    *,
    cancelled: Callable[[], bool],
    progress: Callable[[str], None] | None,
    max_wait: float,
    cancel_exc: Callable[[str], BaseException],
) -> tuple[int, dict[str, Any], Path | None]:
    """Read TDLib's authoritative local progress and clear any stale active transfer.

    Using the real temp-file size as the anchor lets downloads resume even when
    no checkpoint JSON exists (e.g. after a crash or abrupt exit).
    """
    info = call_paced(
        request, {"@type": "getFile", "file_id": effective_id},
        cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
    )
    disk_state = _file_state(info)
    downloaded = _int(disk_state.get("downloaded"))
    temp = _temp_path_of(disk_state.get("path"), options.cache_dir)
    if downloaded > 0 and not disk_state["done"]:
        _cancel_active_download(request, effective_id)
    if temp is not None and temp.is_file():
        offset = max(offset, temp.stat().st_size)
    elif downloaded > offset:
        offset = downloaded
    anchored = dict(disk_state)
    anchored["downloaded"] = max(offset, downloaded)
    with lock:
        states[effective_id] = anchored
    return offset, disk_state, temp


def _restart_stalled_download(
    item: DownloadItem,
    request: Callable[[dict], Any],
    options: DownloadOptions,
    states: dict[int, dict[str, Any]],
    lock: threading.Lock,
    effective_id: int,
    *,
    cancelled: Callable[[], bool],
    progress: Callable[[str], None] | None,
    max_wait: float,
    cancel_exc: Callable[[str], BaseException],
    restart_index: int,
) -> tuple[int, int]:
    """Cancel the stuck transfer and re-issue downloadFile from the real offset.

    Returns ``(offset, active_file_id)``; TDLib may assign a new file_id when a
    download is re-issued, so the caller must switch to it before polling.
    """
    _persist_progress_checkpoint(
        item, options, states, lock, effective_id, {}, request=request,
    )
    _cancel_active_download(request, effective_id)
    delay = STALL_RESTART_BACKOFF_SECONDS[
        min(restart_index, len(STALL_RESTART_BACKOFF_SECONDS) - 1)
    ]
    _time.sleep(delay)
    if cancelled is not None and cancelled():
        raise DownloadCancelled("已取消下载")
    offset, _disk_state, temp = _resume_anchor_state(
        item, request, options, states, lock, effective_id, 0,
        cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
    )
    if (temp is None or not temp.is_file()) and offset > 0:
        checkpoint = load_download_checkpoint(
            options.cache_dir, message_id=item.message_id, file_id=effective_id,
            expected_size=item.size, resume_dir=options.resume_dir,
        )
        if checkpoint is not None and _restore_resume_temp(options, checkpoint):
            offset = max(offset, int(checkpoint["downloaded_size"]))
            with lock:
                states.setdefault(effective_id, {})["downloaded"] = offset
    response = call_paced(
        request,
        {"@type": "downloadFile", "file_id": effective_id, "priority": 16,
         "offset": offset, "limit": 0, "synchronous": False},
        cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
    )
    actual_id = _response_file_id(response)
    with lock:
        states[actual_id or effective_id] = _merge_state(
            states.get(effective_id),
            _file_state(response if isinstance(response, Mapping) else {}),
        )
    return offset, actual_id or effective_id


def _download_one(
    item: DownloadItem,
    request: Callable[[dict], Any],
    options: DownloadOptions,
    states: dict[int, dict[str, Any]],
    lock: threading.Lock,
    cancelled: Callable[[], bool],
    progress: Callable[[str], None] | None,
    max_wait: float,
    *,
    paused: Callable[[], bool] | None = None,
    item_progress: Callable[[dict[str, Any]], None] | None = None,
    allow_resume: bool = True,
    attempt: int = 0,
    on_file_id: Callable[[int], None] | None = None,
) -> tuple[Path | None, bool, str]:
    """Return ``(destination, skipped, error_message)`` for one item."""
    destination, already = resolve_destination(
        options.directory, item,
        by_source=options.by_source, by_album=options.by_album,
        source_label=options.source_label, skip_existing=options.skip_existing,
    )
    def _finish_without_download(target: Path, *, skipped: bool) -> tuple[Path | None, bool, str]:
        # These fast paths copy/reuse an already complete file.  Clear any
        # leftover checkpoint and report done so the UI never keeps a stale 99%.
        clear_download_checkpoint(
            options.cache_dir, item.message_id, item.file_id,
            resume_dir=options.resume_dir, expected_size=item.size,
        )
        _emit_item_progress(
            item_progress, item=item, state="done",
            downloaded=_int(item.size), size=_int(item.size),
        )
        return target, skipped, ""

    if already:
        return _finish_without_download(destination, skipped=True)
    cached_complete = _complete_cached_file(item, options)
    if cached_complete is not None:
        _copy_file(cached_complete, destination)
        return _finish_without_download(destination, skipped=False)
    if options.protected_content:
        cached = _protected_cached_path(item, options)
        if cached is not None:
            _copy_file(cached, destination)
            return _finish_without_download(destination, skipped=False)
        # No complete local copy: fall back to the normal TDLib download path
        # instead of disabling downloads entirely.
        if progress is not None:
            progress(f"本地无缓存，正在尝试下载 {item.file_name or item.message_id}…")
    cancel_exc = lambda _msg: DownloadCancelled("已取消下载")
    offset = 0
    effective_id = item.file_id
    if allow_resume:
        candidate = load_download_checkpoint(
            options.cache_dir, message_id=item.message_id, file_id=item.file_id,
            expected_size=item.size, resume_dir=options.resume_dir,
        )
        if candidate is not None and _restore_resume_temp(options, candidate):
            offset = int(candidate["downloaded_size"])
    state: dict[str, Any] = {"done": False, "path": "", "downloaded": offset, "size": item.size}
    try:
        # Anchor on TDLib's real local state before issuing downloadFile.  This
        # keeps partial bytes usable even without a checkpoint JSON and cancels
        # any wedged transfer left over from a previous attempt.
        if allow_resume and (offset > 0 or _has_temp_activity(options)):
            try:
                offset, disk_state, _temp = _resume_anchor_state(
                    item, request, options, states, lock, effective_id, offset,
                    cancelled=cancelled, progress=progress, max_wait=max_wait,
                    cancel_exc=cancel_exc,
                )
                expected_done = _int(disk_state.get("size")) or item.size
                if disk_state["done"] and disk_state["path"]:
                    try:
                        done_size = Path(disk_state["path"]).stat().st_size
                    except OSError:
                        done_size = 0
                    if expected_done <= 0 or done_size == expected_done:
                        _copy_file(disk_state["path"], destination)
                        clear_download_checkpoint(
                            options.cache_dir, item.message_id, effective_id,
                            resume_dir=options.resume_dir, expected_size=expected_done,
                        )
                        _emit_item_progress(
                            item_progress, item=item, state="done",
                            downloaded=expected_done, size=expected_done,
                        )
                        return destination, False, ""
            except (DownloadCancelled, DownloadPaused):
                raise
            except Exception:  # noqa: BLE001 - anchor is best effort
                pass
        query = {"@type": "downloadFile", "file_id": effective_id, "priority": 16,
                 "offset": offset, "limit": 0, "synchronous": False}
        response = call_paced(
            request, query,
            cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
        )
        actual_id = _response_file_id(response)
        if actual_id and actual_id != item.file_id:
            effective_id = actual_id
            if on_file_id is not None:
                on_file_id(effective_id)
        with lock:
            previous = states.pop(item.file_id, None) if effective_id != item.file_id else None
            state = _merge_state(
                previous or states.get(effective_id),
                _file_state(response if isinstance(response, Mapping) else {}),
            )
            states[effective_id] = state
        if not state["done"]:
            started = _time.monotonic()
            deadline = started + DOWNLOAD_TIMEOUT_SECONDS
            initial = _int(state.get("downloaded"))
            last_progress_bytes = initial
            progress_window: list[tuple[float, int]] = [(started, initial)]
            speed_window: list[tuple[float, int]] = [(started, initial)]
            restarts = 0
            final_wait_started: float | None = None
            while True:
                if cancelled is not None and cancelled():
                    raise DownloadCancelled("已取消下载")
                if paused is not None and paused():
                    raise DownloadPaused("已暂停下载")
                with lock:
                    current = states.get(effective_id, state)
                if current["done"] and current["path"]:
                    state = current
                    break
                current_downloaded = _int(current.get("downloaded"))
                expected_size = _int(current.get("size"))
                pct = min(99, int(current_downloaded * 100 / expected_size)) if expected_size > 0 else 0
                if progress is not None:
                    progress(f"正在下载 {item.file_name or item.message_id}（{pct}%）…")
                response = call_paced(
                    request, {"@type": "getFile", "file_id": effective_id},
                    cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
                )
                with lock:
                    states[effective_id] = _merge_state(
                        states.get(effective_id),
                        _file_state(response if isinstance(response, Mapping) else {}),
                    )
                    current = states[effective_id]
                    current_downloaded = _int(current.get("downloaded"))
                    expected_size = _int(current.get("size")) or expected_size
                now = _time.monotonic()
                # TDLib can finish writing the final file under a disambiguated
                # name (e.g. "1204 (2)_(0).mp4") while still reporting the old
                # file_id as unfinished.  Treat a fully received byte count as
                # finalization rather than a stall.
                all_bytes_received = expected_size > 0 and current_downloaded >= expected_size
                if all_bytes_received:
                    final_path = _complete_cached_file(
                        item, options, expected_size,
                        size_fallback=True, min_mtime=started - 60.0,
                    )
                    if final_path is not None:
                        state = {**current, "done": True, "path": str(final_path),
                                 "downloaded": expected_size}
                        with lock:
                            states[effective_id] = state
                        write_app_log(
                            "INFO",
                            f"TDLib 已落地完整文件：{item.file_name or item.message_id} "
                            f"({final_path.name}, {expected_size} 字节)",
                            source="download",
                        )
                        break
                    if final_wait_started is None:
                        final_wait_started = now
                    elif now - final_wait_started >= DOWNLOAD_FINALIZE_TIMEOUT_SECONDS:
                        raise TimeoutError(
                            f"TDLib 已收齐 {expected_size} 字节，但等待最终文件生成超时"
                            f"（{int(DOWNLOAD_FINALIZE_TIMEOUT_SECONDS)} 秒）；"
                            "可先在 Telegram 客户端打开该消息后重试。"
                        )
                else:
                    final_wait_started = None
                if current_downloaded >= last_progress_bytes + STALL_MIN_PROGRESS_BYTES:
                    last_progress_bytes = current_downloaded
                    deadline = now + DOWNLOAD_TIMEOUT_SECONDS
                if now >= deadline:
                    raise TimeoutError(
                        f"等待 TDLib 下载完成超时（{int(DOWNLOAD_TIMEOUT_SECONDS // 60)} 分钟）；"
                        "可先在 Telegram 客户端打开该消息后重试，或检查网络连接与代理设置。"
                    )
                speed_window.append((now, current_downloaded))
                while len(speed_window) > 2 and now - speed_window[0][0] > SPEED_WINDOW_SECONDS:
                    speed_window.pop(0)
                speed_start, speed_bytes = speed_window[0]
                speed_bps = max(0.0, (current_downloaded - speed_bytes) / max(0.001, now - speed_start))
                _emit_item_progress(
                    item_progress, item=item, state="downloading",
                    downloaded=current_downloaded, size=expected_size, speed_bps=speed_bps,
                )
                progress_window.append((now, current_downloaded))
                # Keep the oldest sample just outside the window so the elapsed
                # window can actually reach STALL_WINDOW_SECONDS, even when the
                # window is short relative to poll_interval.
                while len(progress_window) > 2 and now - progress_window[1][0] > STALL_WINDOW_SECONDS:
                    progress_window.pop(0)
                window_start, window_bytes = progress_window[0]
                if (
                    not all_bytes_received
                    and now - window_start >= STALL_WINDOW_SECONDS
                    and current_downloaded - window_bytes < STALL_MIN_PROGRESS_BYTES
                ):
                    if restarts < STALL_RESTART_MAX and not (
                        cancelled is not None and cancelled()
                    ) and not (paused is not None and paused()):
                        restarts += 1
                        if progress is not None:
                            progress(
                                f"下载连接停滞，正在从断点重建 "
                                f"{item.file_name or item.message_id}（第 {restarts} 次）…"
                            )
                        write_app_log(
                            "INFO",
                            f"下载停滞，重建连接：{item.file_name or item.message_id} "
                            f"(message_id={item.message_id}, file_id={effective_id}, "
                            f"已下载 {current_downloaded}/{expected_size} 字节，第 {restarts} 次)",
                            source="download",
                        )
                        offset, new_id = _restart_stalled_download(
                            item, request, options, states, lock, effective_id,
                            cancelled=cancelled, progress=progress, max_wait=max_wait,
                            cancel_exc=cancel_exc, restart_index=restarts - 1,
                        )
                        if new_id and new_id != effective_id:
                            old_id = effective_id
                            effective_id = new_id
                            if on_file_id is not None:
                                on_file_id(effective_id)
                            with lock:
                                old_state = states.pop(old_id, None)
                                states[effective_id] = _merge_state(
                                    old_state, states.get(effective_id),
                                )
                        final_wait_started = None
                        started = _time.monotonic()
                        deadline = started + DOWNLOAD_TIMEOUT_SECONDS
                        last_progress_bytes = offset
                        progress_window = [(started, offset)]
                        speed_window = [(started, offset)]
                        _emit_item_progress(
                            item_progress, item=item, state="downloading",
                            downloaded=offset, size=expected_size, speed_bps=0.0,
                        )
                        continue
                    raise TimeoutError(
                        f"下载长时间无有效进展（{int(STALL_WINDOW_SECONDS)} 秒内不足"
                        f" {STALL_MIN_PROGRESS_BYTES // 1024} KB，已自动重建连接 {restarts} 次）；"
                        "断点已保留，可检查代理节点或降低并发后重试。"
                    )
                _time.sleep(options.poll_interval)
        if not state["path"]:
            raise RuntimeError("TDLib 未返回本地文件路径")
        _copy_file(state["path"], destination)
        clear_download_checkpoint(
            options.cache_dir, item.message_id, effective_id, resume_dir=options.resume_dir,
            expected_size=item.size or _int(state.get("size")),
        )
        _emit_item_progress(
            item_progress, item=item, state="done",
            downloaded=_int(state.get("size")), size=_int(state.get("size")),
        )
        return destination, False, ""
    except DownloadPaused:
        # IDM-like pause: keep the partial bytes as a checkpoint and cancel the
        # TDLib request without deleting the temp file.
        try:
            info = call_paced(
                request, {"@type": "getFile", "file_id": effective_id},
                cancelled=cancelled, progress=progress, max_wait=max_wait, cancel_exc=cancel_exc,
            )
            pause_state = _merge_state(
                states.get(effective_id),
                _file_state(info if isinstance(info, Mapping) else {}),
            )
            with lock:
                states[effective_id] = pause_state
            save_download_checkpoint(
                options.cache_dir, message_id=item.message_id, file_id=effective_id,
                expected_size=_int(pause_state.get("size")) or item.size,
                downloaded_size=_int(pause_state.get("downloaded")),
                temp_path=_temp_path_of(pause_state.get("path"), options.cache_dir),
                file_name=item.file_name, resume_dir=options.resume_dir,
            )
        except Exception:  # noqa: BLE001 - checkpointing is best effort
            pass
        finally:
            try:
                request({"@type": "cancelDownloadFile", "file_id": effective_id,
                         "only_if_pending": False})
            except Exception:  # noqa: BLE001
                pass
        paused_state = states.get(effective_id, state)
        _emit_item_progress(
            item_progress, item=item, state="paused",
            downloaded=_int(paused_state.get("downloaded")),
            size=_int(paused_state.get("size")),
        )
        raise
    except Exception as exc:
        # Keep partial bytes before retrying or giving up so the next attempt
        # (or the next run) resumes from the checkpoint instead of starting over.
        checkpoint_ok = _persist_progress_checkpoint(
            item, options, states, lock, effective_id, state, request=request,
        )
        retryable = _is_retryable_download_error(exc)
        if offset > 0 and allow_resume and not retryable:
            # Resume rejected permanently: fall back to a clean full download.
            _cancel_active_download(request, effective_id)
            return _download_one(
                item, request, options, states, lock, cancelled, progress, max_wait,
                paused=paused, item_progress=item_progress, allow_resume=False,
                on_file_id=on_file_id,
            )
        if (
            retryable
            and attempt + 1 < DOWNLOAD_MAX_ATTEMPTS
            and not (cancelled is not None and cancelled())
            and not (paused is not None and paused())
        ):
            # A plain retry without cancelling leaves TDLib's wedged request in
            # place; cancel first so the resumed downloadFile opens a new link.
            _cancel_active_download(request, effective_id)
            delay = DOWNLOAD_RETRY_BACKOFF_SECONDS[
                min(attempt, len(DOWNLOAD_RETRY_BACKOFF_SECONDS) - 1)
            ]
            if progress is not None:
                progress(
                    f"下载中断，{delay:.0f} 秒后从断点重试 "
                    f"{item.file_name or item.message_id}（第 {attempt + 1} 次重试）…"
                )
            _time.sleep(delay)
            if cancelled is not None and cancelled():
                raise DownloadCancelled("已取消下载")
            if paused is not None and paused():
                raise DownloadPaused("已暂停下载")
            return _download_one(
                item, request, options, states, lock, cancelled, progress, max_wait,
                paused=paused, item_progress=item_progress, allow_resume=True,
                attempt=attempt + 1, on_file_id=on_file_id,
            )
        if checkpoint_ok:
            cleanup_download_temp(
                request, effective_id, options,
                local_path=str(state.get("path") or item.local_path or ""),
            )
        else:
            # Keep TDLib's temp file when no checkpoint could be written so the
            # partial bytes are still recoverable on the next run.
            _cancel_active_download(request, effective_id)
        _emit_item_progress(
            item_progress, item=item, state="failed",
            downloaded=_int(state.get("downloaded")), size=_int(state.get("size")),
        )
        raise


def download_media(
    request: Callable[[dict], Any],
    items: Iterable[DownloadItem],
    *,
    options: DownloadOptions | Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] | None = None,
    paused: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    item_progress: Callable[[dict[str, Any]], None] | None = None,
    update_registry: Any = None,
) -> DownloadResult:
    """Download selected items with bounded concurrency and per-item error isolation."""
    opts = (
        options.normalized() if isinstance(options, DownloadOptions)
        else DownloadOptions(**dict(options or {})).normalized()
    )
    if not opts.directory:
        raise ValueError("请先选择保存目录")
    selected = list(items)
    result = DownloadResult(total=len(selected))
    if not selected:
        return result
    states: dict[int, dict[str, Any]] = {}
    known_ids = {item.file_id for item in selected}
    lock = threading.Lock()

    def register_file_id(file_id: int) -> None:
        if file_id > 0:
            with lock:
                known_ids.add(file_id)
    def report_progress(text: str = "", done: int = 0):
        if progress is None:
            return
        with lock:
            snapshot = list(states.values())
        active = []
        for state in snapshot:
            size = state.get("size") or 0
            downloaded = state.get("downloaded") or 0
            if size > 0 and not state.get("done"):
                active.append(min(99, int(downloaded * 100 / size)))
        pct = f" · 进行中 {sum(active) // len(active)}%" if active else ""
        progress((text or f"已处理 {done}/{len(selected)} 个文件") + pct)

    active_progress = lambda text: report_progress(str(text or ""))

    def on_update(update: Any) -> None:
        if isinstance(update, Mapping) and update.get("@type") == "updateFile":
            file_obj = update.get("file")
            if isinstance(file_obj, Mapping):
                file_id = _int(file_obj.get("id"))
                if file_id in known_ids:
                    with lock:
                        states[file_id] = _merge_state(states.get(file_id), _file_state(file_obj))
                    report_progress()

    add = getattr(update_registry, "add_update_callback", None)
    remove = getattr(update_registry, "remove_update_callback", None)
    if callable(add):
        add(on_update)
    try:
        with ThreadPoolExecutor(max_workers=opts.max_concurrent) as pool:
            futures = {
                pool.submit(
                    _download_one, item, request, opts, states, lock, cancelled, active_progress,
                    opts.max_rate_wait, paused=paused, item_progress=item_progress,
                    on_file_id=register_file_id,
                ): item
                for item in selected
            }
            done_count = 0
            for future in as_completed(futures):
                item = futures[future]
                done_count += 1
                try:
                    dest, skipped, _error = future.result()
                except (DownloadCancelled, DownloadPaused):
                    for pending in futures:
                        pending.cancel()
                    raise
                except Exception as exc:  # noqa: BLE001 - isolate one failed file
                    error = str(exc)
                    if opts.protected_content and "本地无缓存" not in error:
                        error = (
                            f"本地无可用缓存，向服务器下载失败：{error}；"
                            "可先在 Telegram 客户端打开该消息后重试。"
                        )
                    with lock:
                        state_info = states.get(item.file_id) or {}
                    write_app_log(
                        "ERROR",
                        f"单文件下载失败：{item.file_name or item.message_id} "
                        f"(message_id={item.message_id}, file_id={item.file_id}, "
                        f"已下载 {_int(state_info.get('downloaded'))}/"
                        f"{_int(state_info.get('size')) or item.size} 字节)；原因：{error}",
                        source="download",
                    )
                    result.failed.append({"message_id": item.message_id, "name": item.file_name, "error": error})
                else:
                    if skipped:
                        result.skipped.append(dest)
                    else:
                        result.downloaded.append(dest)
                report_progress(done=done_count)
    finally:
        if callable(remove):
            remove(on_update)
    return result


def fetch_raw_media_messages(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    scope: ScanScope | None = None,
    content_types: Iterable[str] | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = 600.0,
) -> tuple[list[dict[str, Any]], int]:
    """Page history (newest first) and return raw media messages, oldest first."""
    effective = scope.normalized() if isinstance(scope, ScanScope) else ScanScope(
        mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300,
    )
    allowed = frozenset(str(k) for k in content_types) if content_types else None
    target_messages = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == MESSAGE_UNIT else None
    )
    target_groups = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == GROUP_UNIT else None
    )
    unlimited = effective.mode in {ALL_MODE, TIME_MODE}
    max_raw = 200000 if unlimited else max(effective.count * 8, 2000)
    from_id = 0
    raw_seen = 0
    collected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    group_keys: set[str] = set()
    finishing_album: int | None = None
    reached_old_limit = False
    reached_target = False
    pacer = RequestPacer(scan_interval)
    cancel_exc = lambda _msg: DownloadCancelled("已取消读取")

    while True:
        if cancelled is not None and cancelled():
            raise DownloadCancelled("已取消读取")
        if (target_messages is not None and len(collected) >= target_messages) or reached_target or reached_old_limit:
            break
        query = (
            {"@type": "getForumTopicHistory", "chat_id": int(chat_id),
             "forum_topic_id": int(topic_id), "from_message_id": from_id, "offset": 0, "limit": 100}
            if topic_id else
            {"@type": "getChatHistory", "chat_id": int(chat_id),
             "from_message_id": from_id, "offset": 0, "limit": 100, "only_local": False}
        )
        response = call_paced(
            request, query, pacer=pacer, cancelled=cancelled, progress=progress,
            max_wait=max_rate_wait, cancel_exc=cancel_exc,
        )
        messages = response.get("messages") if isinstance(response, dict) else None
        if not isinstance(messages, list) or not messages:
            break
        advanced = False
        for raw in messages:
            if not isinstance(raw, dict):
                continue
            message_id = _int(raw.get("id"))
            if message_id <= 0 or message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            from_id = message_id
            advanced = True
            raw_seen += 1
            if effective.mode == TIME_MODE and not effective.matches_date(_int(raw.get("date"))):
                date = _int(raw.get("date"))
                if effective.start_ts and date and date < effective.start_ts:
                    reached_old_limit = True
                    break
                continue
            info = media_file_info(raw)
            if info is None or (allowed is not None and info["content_type"] not in allowed):
                continue
            album = _int(raw.get("media_album_id"))
            if finishing_album is not None:
                if album == finishing_album:
                    collected.append(raw)
                    continue
                reached_target = True
                break
            collected.append(raw)
            if target_messages is not None and len(collected) >= target_messages:
                break
            if target_groups is not None:
                key = f"album:{album}" if album else f"msg:{message_id}"
                group_keys.add(key)
                if len(group_keys) >= target_groups:
                    if album:
                        finishing_album = album
                    else:
                        reached_target = True
                    break
        if progress is not None:
            progress(f"已读取 {len(collected)} 个媒体文件（扫描 {raw_seen} 条消息）…")
        if not advanced or from_id <= 1 or reached_target or reached_old_limit or raw_seen >= max_raw:
            break
    collected.sort(key=lambda raw: _int(raw.get("id")))
    return collected, raw_seen


__all__ = [
    "CONTENT_FILE_PATHS", "CONTENT_PAYLOAD_KEYS", "CONTENT_TYPE_LABELS",
    "DownloadCancelled", "DownloadItem",
    "DownloadOptions", "DownloadResult", "download_items", "download_media",
    "cleanup_download_temp", "download_target_directory", "fallback_filename",
    "fetch_raw_media_messages", "is_protected_chat", "media_file_info",
    "prune_stale_temp_files", "resolve_destination", "sanitize_filename", "source_folder_name",
]
