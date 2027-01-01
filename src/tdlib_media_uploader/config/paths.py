# -*- coding: utf-8 -*-
"""Resolve immutable resources and the single writable data directory.

The supported application is a frozen PyInstaller build. Its immutable
resources live below the bundle resource directory and every mutable file is
kept below ``DATA_DIR``. The path rules stay free of configuration imports so
the packaged self-test can use them directly.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _source_resource_dir() -> Path:
    """Find the repository resource root for tests and build-time imports."""

    module_dir = Path(__file__).resolve().parent
    for candidate in (module_dir, *module_dir.parents):
        if (
            (candidate / "VERSION").is_file()
            and (candidate / "resources" / "default_config.toml").is_file()
        ):
            return candidate
    return module_dir


IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    RESOURCE_DIR = Path(
        getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)
    ).resolve()
    APP_ROOT = Path(sys.executable).resolve().parent
else:
    RESOURCE_DIR = _source_resource_dir()
    APP_ROOT = RESOURCE_DIR

# Installed applications keep user state out of read-only bundles.
# Windows remains a portable folder build.
if sys.platform == "darwin" and IS_FROZEN:
    DATA_BASE_DIR = Path.home() / "Library" / "Application Support" / "TDLib Media Uploader"
elif sys.platform.startswith("linux") and IS_FROZEN:
    _xdg_home = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not _xdg_home.is_absolute():
        _xdg_home = Path.home() / ".local" / "share"
    DATA_BASE_DIR = _xdg_home / "tdlib-media-uploader"
else:
    DATA_BASE_DIR = APP_ROOT

# All mutable files live below this directory.  APP_DATA_DIR remains as a
# source-compatible alias for integrations written before the V1.9 layout.
DATA_DIR = DATA_BASE_DIR / "data"
APP_DATA_DIR = DATA_DIR

STATE_DIR = DATA_DIR / "state"
VIDEO_STATE_DIR = STATE_DIR / "video"
IMAGE_STATE_DIR = STATE_DIR / "image"
MIXED_STATE_DIR = STATE_DIR / "mixed"
TELEGRAM_DIR = DATA_DIR / "telegram"
TDLIB_DATABASE_DIR = TELEGRAM_DIR / "database"
TDLIB_FILES_DIR = TELEGRAM_DIR / "files"
CAPTIONS_DIR = DATA_DIR / "captions"
UPLOAD_INFLIGHT_DIR = DATA_DIR / "upload_inflight"
CACHE_DIR = DATA_DIR / "cache"
THUMBNAIL_CACHE_DIR = CACHE_DIR / "thumbnails"
IMAGE_COMPRESSION_CACHE_DIR = CACHE_DIR / "image_compression"
VIDEO_PROCESSED_CACHE_DIR = CACHE_DIR / "video_processed"
STAGING_CACHE_DIR = CACHE_DIR / "staging"
LOG_DIR = DATA_DIR / "logs"
HISTORY_PATH = DATA_DIR / "history.json"

CONFIG_PATH = DATA_DIR / "config.toml"
PACKAGE_TEMPLATE_CONFIG_PATH = RESOURCE_DIR / "resources" / "default_config.toml"
TEMPLATE_CONFIG_PATH = PACKAGE_TEMPLATE_CONFIG_PATH
VERSION_PATH = RESOURCE_DIR / "VERSION"
ASSETS_DIR = RESOURCE_DIR / "assets"
TOOLS_DIR = RESOURCE_DIR / "tools"
FFMPEG_DIR = TOOLS_DIR / "ffmpeg"

# Filled during normal startup; the settings page only displays this result.
# This is a diagnostic, not a prerequisite for using a portable Windows build.
DATA_PERMISSION_DIAGNOSTIC = None


def read_version(default: str = "0.0.0") -> str:
    """Read the packaged VERSION file without ever failing application boot."""

    try:
        value = VERSION_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    return value or str(default)



def format_version_label(version: str) -> str:
    """Format a version for display (e.g. ``WorkBuddy版 v2.5.61`` / ``增强版 v2.5``).

    Single source of truth for sidebar labels and window titles so new releases
    never require editing multiple hard-coded version maps.
    """
    raw = str(version or "").strip()
    brand = None
    number = raw
    if raw.endswith("-workbuddy"):
        brand, number = "WorkBuddy版", raw[: -len("-workbuddy")]
    elif raw.endswith("-enhanced"):
        brand, number = "增强版", raw[: -len("-enhanced")]
    parts = number.split(".")
    if len(parts) == 3 and parts[2] == "0" and all(part.isdigit() for part in parts):
        number = f"{parts[0]}.{parts[1]}"
    return f"{brand} v{number}" if brand else f"v{number}"


def format_window_title(version: str) -> str:
    """Full main-window title for a ``VERSION`` string."""
    raw = str(version or "").strip()
    if raw.endswith("-workbuddy") or raw.endswith("-enhanced"):
        return f"TDLib Media Uploader · {format_version_label(raw)}"
    return f"TDLib Media Uploader · V{raw} · Maximum 2026"


def ensure_data_dirs() -> Path:
    """Create the standard writable directories and return ``DATA_DIR``."""

    global DATA_PERMISSION_DIAGNOSTIC
    from ..core.persistence import ensure_private_directory

    for directory in (
        DATA_DIR,
        STATE_DIR,
        VIDEO_STATE_DIR,
        IMAGE_STATE_DIR,
        MIXED_STATE_DIR,
        TELEGRAM_DIR,
        TDLIB_DATABASE_DIR,
        TDLIB_FILES_DIR,
        CAPTIONS_DIR,
        UPLOAD_INFLIGHT_DIR,
        CACHE_DIR,
        THUMBNAIL_CACHE_DIR,
        IMAGE_COMPRESSION_CACHE_DIR,
        VIDEO_PROCESSED_CACHE_DIR,
        STAGING_CACHE_DIR,
        LOG_DIR,
    ):
        ensure_private_directory(directory)
    if sys.platform == "win32":
        from ..core.windows_permissions import check_data_directory_permissions

        DATA_PERMISSION_DIAGNOSTIC = check_data_directory_permissions(DATA_DIR)
        if DATA_PERMISSION_DIAGNOSTIC.status == "warn":
            from ..core.logging import write_app_log

            write_app_log("WARNING", DATA_PERMISSION_DIAGNOSTIC.text, source="data-permissions")
    return DATA_DIR


__all__ = [
    "IS_FROZEN", "RESOURCE_DIR", "APP_ROOT", "DATA_BASE_DIR", "DATA_DIR",
    "APP_DATA_DIR", "CONFIG_PATH", "TEMPLATE_CONFIG_PATH",
    "PACKAGE_TEMPLATE_CONFIG_PATH", "VERSION_PATH",
    "ASSETS_DIR", "TOOLS_DIR", "FFMPEG_DIR",
    "STATE_DIR", "VIDEO_STATE_DIR", "IMAGE_STATE_DIR", "MIXED_STATE_DIR",
    "TELEGRAM_DIR", "TDLIB_DATABASE_DIR", "TDLIB_FILES_DIR",
    "CAPTIONS_DIR", "UPLOAD_INFLIGHT_DIR", "CACHE_DIR", "THUMBNAIL_CACHE_DIR",
    "IMAGE_COMPRESSION_CACHE_DIR", "STAGING_CACHE_DIR", "LOG_DIR",
    "HISTORY_PATH", "read_version", "ensure_data_dirs",
]


def check_media_source(source, staging=None, *, resolve=False):
    """Keep inputs separate from managed output and cleanup trees."""
    def normalize(path):
        return Path(path).resolve() if resolve else Path(os.path.abspath(path))

    root = normalize(source)
    for managed in (staging or STAGING_CACHE_DIR, CACHE_DIR, LOG_DIR, CAPTIONS_DIR, STATE_DIR):
        cache = normalize(managed)
        if root.is_relative_to(cache) or cache.is_relative_to(root):
            raise RuntimeError(f"媒体来源 {root} 与受管目录 {cache} 重叠，请选择独立目录")


def resolve_path(value, *, base=None):
    text = str(value).strip()

    if not text:
        raise RuntimeError(
            "config.toml 中存在空路径。"
        )

    path = Path(os.path.expandvars(os.path.expanduser(text)))

    if path.is_absolute():
        return path

    return Path(base or DATA_DIR) / path
