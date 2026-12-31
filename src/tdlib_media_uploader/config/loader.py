# -*- coding: utf-8 -*-
"""统一读取 config.toml。正常使用时无需修改本文件。"""

from __future__ import annotations

import math
import os
import sys
import tomllib
from pathlib import Path

from ..core.caption_style import normalize_styles
from ..core.persistence import atomic_write_text
from ..core.uploader_database import DEFAULT_MEDIA_METADATA_CACHE_MAX_ENTRIES

from .paths import (
    CONFIG_PATH,
    DATA_DIR,
    RESOURCE_DIR,
    TEMPLATE_CONFIG_PATH,
    read_version, check_media_source, resolve_path as _resolve_path,
)

APP_VERSION = read_version()
PROJECT_DIR = RESOURCE_DIR

# Telegram's current upload limits used by this application.  Keep these
# checks local so an oversized file is reported during scanning instead of
# failing later inside TDLib.
# Telegram calculates the upload ceiling from the maximum upload part size
# and the account's allowed part count.  Keep the exact byte values here so
# scan-time checks match the server boundary (the UI presents these as about
# 2 GB and about 4 GB for readability).
TELEGRAM_UPLOAD_PART_SIZE_MAX = 524_288
VIDEO_STANDARD_MAX_BYTES = 4000 * TELEGRAM_UPLOAD_PART_SIZE_MAX
VIDEO_PREMIUM_MAX_BYTES = 8000 * TELEGRAM_UPLOAD_PART_SIZE_MAX
VIDEO_MAX_BYTES = VIDEO_PREMIUM_MAX_BYTES
IMAGE_MAX_BYTES = 10 * 1024 ** 2


def _load():
    # The packaged health check must be independent of any user configuration
    # (including a partially written or invalid one).  Read the immutable
    # bundled template in memory and never create or modify ``data/config``.
    if "--self-test" in sys.argv[1:]:
        template = TEMPLATE_CONFIG_PATH
        if template.exists():
            try:
                with template.open("rb") as file:
                    return tomllib.load(file)
            except (OSError, tomllib.TOMLDecodeError) as error:
                raise RuntimeError(f"配置模板读取失败：{template}\n{error}") from error
    if not CONFIG_PATH.exists():
        # A fresh V1.9 installation starts with a writable data directory.
        # Normal startup copies the bundled template into the writable data
        # directory on first launch.
        template = TEMPLATE_CONFIG_PATH
        # Never look for or import a config from the old application root.
        try:
            if template.exists():
                atomic_write_text(CONFIG_PATH, template.read_text(encoding="utf-8"))
        except OSError as error:
            raise RuntimeError(f"配置文件创建失败：{CONFIG_PATH}\n{error}") from error
        if not CONFIG_PATH.exists():
            raise RuntimeError(
                "找不到配置模板：\n"
                f"{CONFIG_PATH}\n\n"
                "请确认默认配置资源已随程序一起安装。"
            )

    try:
        with CONFIG_PATH.open("rb") as file:
            return tomllib.load(file)
    except tomllib.TOMLDecodeError as error:
        raise RuntimeError(
            "config.toml 格式错误：\n"
            f"{error}"
        ) from error


CONFIG = _load()


def _section(name: str):
    value = CONFIG.get(name)

    if not isinstance(value, dict):
        raise RuntimeError(
            f"config.toml 缺少 [{name}] 配置段。"
        )

    return value


def _optional_section(name: str):
    """Return an optional TOML section while keeping old configs compatible."""
    value = CONFIG.get(name, {})
    if not isinstance(value, dict):
        raise RuntimeError(f"config.toml 中的 [{name}] 配置段必须是表格。")
    return value


def _required(section, key):
    if key not in section:
        raise RuntimeError(
            f"config.toml 缺少配置项：{key}"
        )

    return section[key]


def _resolve_resource_path(value):
    """Resolve a bundled tool before falling back to the writable data root."""

    text = str(value).strip()
    if not text:
        raise RuntimeError("config.toml 中存在空路径。")
    path = Path(os.path.expandvars(os.path.expanduser(text)))
    if path.is_absolute():
        return path
    bundled = RESOURCE_DIR / path
    if bundled.exists():
        return bundled
    local = DATA_DIR / path
    if sys.platform.startswith("linux") and path == Path("tools/exiftool") and not local.exists():
        system_tool = Path("/usr/bin/exiftool")
        if system_tool.is_file():
            return system_tool
    return local


def _extensions(values):
    if not isinstance(values, list):
        raise RuntimeError(
            "extensions 必须写成 TOML 数组，"
            '例如 [".mp4"]。'
        )

    result = set()

    for value in values:
        ext = str(value).strip().lower()

        if not ext:
            continue

        if not ext.startswith("."):
            ext = "." + ext

        result.add(ext)

    if not result:
        raise RuntimeError(
            "extensions 不能为空。"
        )

    return result


# Video extensions include native containers (MP4, MOV, M4V) as well as
# supported remux candidates (MKV, AVI, TS, MTS, M2TS) that can be losslessly
# stream-copied into a temporary MP4 without re-encoding video or audio.
NATIVE_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v"})
REMUX_VIDEO_EXTENSIONS = frozenset({".mkv", ".avi", ".ts", ".mts", ".m2ts"})
SUPPORTED_VIDEO_EXTENSIONS = frozenset(NATIVE_VIDEO_EXTENSIONS | REMUX_VIDEO_EXTENSIONS)
SUPPORTED_IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
)


def _media_extensions(values, supported: frozenset[str]) -> set[str]:
    """Keep only native media suffixes while upgrading older config files."""

    configured = _extensions(values)
    result = configured & supported
    # Older configurations may contain only document-oriented extensions.
    # Keep the application usable after the format policy is narrowed.
    if not result:
        result = set(supported)
    return result


def _boolean(key, value):
    if type(value) is not bool:
        raise RuntimeError(f"config.toml 中的 {key} 必须使用 true 或 false，不能加引号")
    return value


def _integer(key, value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        digits = value.strip().removeprefix("-").removeprefix("+")
        if digits.isascii() and digits.isdecimal() and len(digits) <= 19:
            try:
                return int(value)
            except ValueError:
                pass
    raise RuntimeError(f"config.toml 中的 {key} 必须是整数")


def _bounded_int(section, key: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = _integer(key, section.get(key, default))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"config.toml 中的 {key} 必须是整数。") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(
            f"config.toml 中的 {key} 必须在 {minimum}~{maximum} 范围内。"
        )
    return value


def _bounded_float(section, key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(section.get(key, default))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"config.toml 中的 {key} 必须是数字。") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(
            f"config.toml 中的 {key} 必须在 {minimum}~{maximum} 范围内。"
        )
    return value


upload_retry = _optional_section("upload_retry")
UPLOAD_RETRY_ENABLED = upload_retry.get("enabled", False)
if type(UPLOAD_RETRY_ENABLED) is not bool:
    raise RuntimeError("config.toml 中的 upload_retry.enabled 必须是布尔值。")
if type(upload_retry.get("max_retries", 2)) is not int:
    raise RuntimeError("config.toml 中的 upload_retry.max_retries 必须是整数。")
UPLOAD_RETRY_MAX_RETRIES = _bounded_int(upload_retry, "max_retries", 2, 1, 10)
UPLOAD_RETRY_DELAY_SECONDS = _bounded_float(upload_retry, "retry_delay_seconds", 1.0, 0, 3600)
UPLOAD_QUEUE_ERROR_POLICY = upload_retry.get("queue_error_policy", "pause_on_error")
if UPLOAD_QUEUE_ERROR_POLICY not in ("pause_on_error", "skip_and_retry"):
    raise RuntimeError("config.toml 中的 upload_retry.queue_error_policy 无效。")
UPLOAD_PAUSE_ON_UNKNOWN = upload_retry.get("pause_on_unknown", True)
if type(UPLOAD_PAUSE_ON_UNKNOWN) is not bool:
    raise RuntimeError("config.toml 中的 upload_retry.pause_on_unknown 必须是布尔值。")
UPLOAD_AUTO_RECONCILE = upload_retry.get("auto_reconcile", True)
if type(UPLOAD_AUTO_RECONCILE) is not bool:
    raise RuntimeError("config.toml 中的 upload_retry.auto_reconcile 必须是布尔值。")
LOGIN_QR_ENABLED = _optional_section("login").get("qr_enabled", True)
if type(LOGIN_QR_ENABLED) is not bool:
    raise RuntimeError("config.toml 中的 login.qr_enabled 必须是布尔值。")
UPLOAD_MIN_SEND_INTERVAL = _bounded_float(upload_retry, "min_send_interval_seconds", 0, 0, 3600)
UPLOAD_FLOOD_JITTER = _bounded_float(upload_retry, "flood_jitter_seconds", 0.25, 0, 10)
UPLOAD_FLOOD_MAX_RETRIES = _bounded_int(upload_retry, "flood_max_retries", 1, 0, 10)


def _caption_prefix(section, key: str = "caption_prefix") -> str:
    return " ".join(str(section.get(key, "Album") or "").split()).strip()[:24] or "Album"


def _caption_number_start(section, key: str = "caption_number_start") -> int:
    start = _integer(key, section.get(key, 1))
    if start < 1:
        raise RuntimeError(f"config.toml 中的 {key} 必须大于等于 1。")
    return min(9999, start)


def _thumbnail_timestamp_seconds(section, key: str, default: float = 1.0) -> float:
    """Read a finite, non-negative thumbnail timestamp at centisecond precision."""

    try:
        value = float(section.get(key, default))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"config.toml 中的 {key} 必须是数字。") from exc
    if not math.isfinite(value) or value < 0:
        raise RuntimeError(
            f"config.toml 中的 {key} 必须是大于等于 0 的有限数字。"
        )
    try:
        centiseconds = round(value * 100)
    except (OverflowError, ValueError) as exc:
        raise RuntimeError(f"config.toml 中的 {key} 数值过大。") from exc
    return centiseconds / 100


telegram = _section("telegram")
paths = _section("paths")
video = _section("video")
image = _section("image")
mixed = _optional_section("mixed")
tdlib = _section("tdlib")
proxy = _optional_section("proxy")
staging = _optional_section("staging")
scan = _optional_section("scan")
process = _optional_section("process")
upload = _optional_section("upload")
download = _optional_section("download")


# Telegram
API_ID = _integer("API_ID", _required(telegram, "api_id"))
API_HASH = str(_required(telegram, "api_hash")).strip()


def _target_section(name: str):
    value = telegram.get(name, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RuntimeError(f"config.toml 中的 [telegram.{name}] 配置段必须是表格。")
    return value


def _int_target_value(source, fallback, key: str) -> int:
    try:
        value = _integer(key, source.get(key, fallback))
        if not -(2**63) <= value < 2**63 or (key == "forum_topic_id" and value < 0):
            raise RuntimeError(f"Telegram 目标配置中的 {key} 超出范围")
        return value
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Telegram 目标配置中的 {key} 必须是整数。") from exc


def _parse_target(source: dict, fallback: dict | None = None) -> dict:
    fallback = fallback or {}
    mode = str(source.get("target_mode", fallback.get("target_mode", "forum_topic"))).strip().lower()
    if mode not in {"forum_topic", "channel"}:
        raise RuntimeError('[telegram].target_mode 只能是 "forum_topic" 或 "channel"。')
    group_chat_id = _int_target_value(source, fallback.get("group_chat_id", 0), "chat_id")
    channel_chat_id = _int_target_value(source, fallback.get("channel_chat_id", 0), "channel_chat_id")
    forum_topic_id = _int_target_value(source, fallback.get("forum_topic_id", 0), "forum_topic_id")
    return {
        "target_mode": mode,
        "group_chat_id": group_chat_id,
        "channel_chat_id": channel_chat_id,
        "forum_topic_id": forum_topic_id,
        "chat_id": channel_chat_id if mode == "channel" else group_chat_id,
    }


_BASE_TARGET = _parse_target(telegram)
if _BASE_TARGET["target_mode"] == "channel" and _BASE_TARGET["channel_chat_id"] == 0:
    raise RuntimeError("频道模式必须填写 [telegram].channel_chat_id。")
if _BASE_TARGET["target_mode"] == "forum_topic":
    if "chat_id" not in telegram:
        raise RuntimeError("config.toml 缺少配置项：chat_id")
    if "forum_topic_id" not in telegram:
        raise RuntimeError("config.toml 缺少配置项：forum_topic_id")

_TARGETS = {
    "video": _parse_target(_target_section("video"), _BASE_TARGET),
    "image": _parse_target(_target_section("image"), _BASE_TARGET),
    "mixed": _parse_target(_target_section("mixed"), _BASE_TARGET),
}


def target_for(kind: str) -> dict:
    """Return the effective target for a media upload type."""
    normalized = str(kind).strip().lower()
    if normalized not in {"video", "image", "mixed"}:
        raise ValueError(f"未知媒体类型：{kind}")
    return dict(_TARGETS[normalized])


# Keep the historical flat constants available for callers that do not select
# a media type explicitly. GUI workers use per-task target snapshots.
GROUP_CHAT_ID = _BASE_TARGET["group_chat_id"]
CHANNEL_CHAT_ID = _BASE_TARGET["channel_chat_id"]
TARGET_MODE = _BASE_TARGET["target_mode"]
CHAT_ID = _BASE_TARGET["chat_id"]
FORUM_TOPIC_ID = _BASE_TARGET["forum_topic_id"]

# 路径
VIDEO_DIR = _resolve_path(
    _required(
        paths,
        "video_dir"
    )
)

IMAGE_DIR = _resolve_path(
    _required(
        paths,
        "image_dir"
    )
)

EXIFTOOL_PATH = _resolve_resource_path(
    _required(
        paths,
        "exiftool_path"
    )
)
# Keep the shared template usable on Windows too: its extensionless path is
# convenient on macOS, while the Windows download is conventionally named
# ``exiftool.exe``.
if os.name == "nt" and not EXIFTOOL_PATH.exists() and EXIFTOOL_PATH.suffix.lower() != ".exe":
    windows_exiftool = EXIFTOOL_PATH.with_name(EXIFTOOL_PATH.name + ".exe")
    if windows_exiftool.exists():
        EXIFTOOL_PATH = windows_exiftool


# 视频
VIDEO_EXTENSIONS = _media_extensions(
    _required(
        video,
        "extensions"
    ),
    SUPPORTED_VIDEO_EXTENSIONS,
)

VIDEO_SORT_MODE = str(
    video.get(
        "sort_mode",
        "mtime",
    )
).strip().lower()
if VIDEO_SORT_MODE not in {"mtime", "name"}:
    raise RuntimeError(
        '[video].sort_mode 只能是 "mtime" 或 "name"。'
    )

# 关闭后完全跳过 EXIF、媒体创建日期和文件修改时间读取。为了让“仅按
# 文件名处理”保持确定性，实际排序和分组会固定为文件名/固定分组。
VIDEO_READ_DATES = _boolean("video.read_dates", video.get("read_dates",
        True,
    )
)

VIDEO_MISSING_DATE_POLICY = str(
    video.get(
        "missing_date_policy",
        "mtime"
    )
).strip().lower()

if VIDEO_MISSING_DATE_POLICY not in {
    "error",
    "mtime",
}:
    raise RuntimeError(
        '[video].missing_date_policy 只能是 '
        '"error" 或 "mtime"。'
    )

# 默认开启媒体创建日期以保持旧版本读取 QuickTime 日期的行为。扫描先由
# ExifTool 一次批量读取；缺少可用 EXIF 的视频才会使用 FFmpeg 回退。关闭后
# 仍优先使用 EXIF 日期，但跳过媒体日期回退，扫描更快。read_dates 关闭时
# 所有日期读取都会跳过。
VIDEO_READ_MEDIA_CREATION_DATE = _boolean("video.read_media_creation_date", video.get("read_media_creation_date",
        True,
    )
)

_video_zone = str(
    video.get(
        "quicktime_utc_target_zone",
        ""
    )
).strip()

VIDEO_QUICKTIME_UTC_TARGET_ZONE = (
    _video_zone
    if _video_zone
    else None
)

VIDEO_ALBUM_SIZE = _integer("VIDEO_ALBUM_SIZE",
    video.get(
        "album_size",
        10
    )
)

if not (1 <= VIDEO_ALBUM_SIZE <= 10):
    raise RuntimeError(
        "[video].album_size 必须为 1~10。"
    )

# Video grouping keeps the historical date mode and adds a configurable
# scan-order mode.  The legacy flag is accepted as a migration fallback.
_legacy_force_ten = _boolean("video.force_ten_per_album", video.get("force_ten_per_album", False))
VIDEO_GROUP_MODE = str(
    video.get(
        "group_mode",
        "fixed" if _legacy_force_ten else "date",
    )
).strip().lower()
if VIDEO_GROUP_MODE not in {"date", "fixed"}:
    raise RuntimeError(
        '[video].group_mode 只能是 "date" 或 "fixed"。'
    )

if not VIDEO_READ_DATES:
    VIDEO_SORT_MODE = "name"
    VIDEO_GROUP_MODE = "fixed"

VIDEO_CAPTION_YEAR_DIGITS = _integer("VIDEO_CAPTION_YEAR_DIGITS",
    video.get(
        "caption_year_digits",
        2
    )
)

VIDEO_GENERATE_THUMBNAIL = _boolean("video.generate_thumbnail", video.get("generate_thumbnail",
        True
    )
)

VIDEO_THUMBNAIL_TIMESTAMP_SECONDS = _thumbnail_timestamp_seconds(
    video,
    "thumbnail_timestamp_seconds",
    1.0,
)
VIDEO_THUMBNAIL_STYLE = str(
    video.get("thumbnail_style", "single")
).strip().lower()
if VIDEO_THUMBNAIL_STYLE != "single":
    # Grid collages were removed; keep older configs loadable by falling back.
    VIDEO_THUMBNAIL_STYLE = "single"

VIDEO_THUMB_MAX_EDGE = _integer("VIDEO_THUMB_MAX_EDGE",
    video.get(
        "thumb_max_edge",
        320
    )
)

VIDEO_THUMB_TARGET_BYTES = _integer("VIDEO_THUMB_TARGET_BYTES",
    video.get(
        "thumb_target_kib",
        80
    )
) * 1024

VIDEO_VERIFY_ALL_METADATA = _boolean("video.verify_all_metadata_before_upload", video.get("verify_all_metadata_before_upload",
        video.get("validate_media", False),
    )
)

PREFETCH_NEXT_ALBUM = _boolean("upload.prefetch_next_album", upload.get("prefetch_next_album", video.get("prefetch_next_album", True)))
PREFETCH_SLOTS = _bounded_int(upload, "prefetch_slots", 3, 1, 16)
PREFETCH_MAX_BYTES = _bounded_int(upload, "prefetch_max_bytes", 8 * 1024 ** 3, 1, 1024 ** 4)
VIDEO_PREFETCH_NEXT_ALBUM = PREFETCH_NEXT_ALBUM

VIDEO_COMPATIBILITY_POLICY = str(
    video.get("compatibility_policy", video.get("transcode_policy", "remux"))
).strip().lower()
if VIDEO_COMPATIBILITY_POLICY not in {"remux", "original"}:
    if VIDEO_COMPATIBILITY_POLICY == "transcode":
        VIDEO_COMPATIBILITY_POLICY = "remux"
    else:
        raise RuntimeError(
            '[video].compatibility_policy 只能是 "remux" 或 "original"。'
        )
VIDEO_TRANSCODE_POLICY = VIDEO_COMPATIBILITY_POLICY


# 图片
IMAGE_EXTENSIONS = _media_extensions(
    _required(
        image,
        "extensions"
    ),
    SUPPORTED_IMAGE_EXTENSIONS,
)

IMAGE_ALBUM_SIZE = _integer("IMAGE_ALBUM_SIZE",
    image.get(
        "album_size",
        10
    )
)

if not (
    1
    <=
    IMAGE_ALBUM_SIZE
    <=
    10
):
    raise RuntimeError(
        "[image].album_size 必须为 1~10。"
    )

IMAGE_ALBUM_NUMBERING = _boolean("image.album_numbering", image.get("album_numbering", True))
IMAGE_ALBUM_NUMBER_START = _integer("IMAGE_ALBUM_NUMBER_START", image.get("album_number_start", 1))
if IMAGE_ALBUM_NUMBER_START < 1:
    raise RuntimeError("[image].album_number_start 必须大于等于 1。")
IMAGE_CAPTION_NUMBERING_ENABLED = _boolean(
    "image.caption_numbering_enabled", image.get("caption_numbering_enabled", False)
)
IMAGE_CAPTION_PREFIX = _caption_prefix(image)
IMAGE_ALBUM_CAPTION_SEPARATOR = str(
    image.get("album_caption_separator", " · ")
)

VIDEO_ALBUM_CAPTION_SEPARATOR = str(
    video.get("album_caption_separator", " · ")
)
VIDEO_CAPTION_INCLUDE_FILENAMES = _boolean("video.caption_include_filenames", video.get("caption_include_filenames", False)
)
VIDEO_CAPTION_INCLUDE_FILENAME_NUMBERS = _boolean("video.caption_include_filename_numbers", video.get("caption_include_filename_numbers", True)
)
VIDEO_CAPTION_INCLUDE_GROUP_TITLE = _boolean("video.caption_include_group_title", video.get("caption_include_group_title", True)
)
VIDEO_CAPTION_NUMBERING_ENABLED = _boolean(
    "video.caption_numbering_enabled", video.get("caption_numbering_enabled", False)
)
VIDEO_CAPTION_PREFIX = _caption_prefix(video)
VIDEO_CAPTION_NUMBER_START = _caption_number_start(video)
_caption = _optional_section("caption")
CAPTION_GROUP_TITLE_STYLES = normalize_styles(_caption.get("group_title_styles", ()))
CAPTION_FILENAME_STYLES = normalize_styles(_caption.get("filename_styles", ()))
IMAGE_CAPTION_INCLUDE_FILENAMES = _boolean("image.caption_include_filenames", image.get("caption_include_filenames", False)
)

IMAGE_SORT_MODE = str(
    image.get(
        "sort_mode",
        "mtime"
    )
).strip().lower()

if IMAGE_SORT_MODE == "path":
    # ``path`` was the image-only spelling before the shared media sorter.
    # Normalize it immediately so newly written configuration is consistent.
    IMAGE_SORT_MODE = "name"
if IMAGE_SORT_MODE not in {"mtime", "mtime_desc", "taken", "taken_desc", "name"}:
    raise RuntimeError('[image].sort_mode 只能是 mtime、mtime_desc、taken、taken_desc 或 name。')

IMAGE_GROUP_MODE = str(image.get("group_mode", "fixed")).strip().lower()
if IMAGE_GROUP_MODE not in {"fixed", "month", "day"}:
    raise RuntimeError('[image].group_mode 只能是 fixed、month 或 day。')

IMAGE_VERIFY_ALL_IMAGES = _boolean("image.verify_all_images_before_upload", image.get("verify_all_images_before_upload",
        image.get("validate_media", False),
    )
)

IMAGE_EXTREME_ASPECT_POLICY = str(
    image.get("extreme_aspect_policy", "pad")
).strip().lower()
if IMAGE_EXTREME_ASPECT_POLICY not in {"pad", "skip"}:
    raise RuntimeError(
        '[image].extreme_aspect_policy 只能是 "pad" 或 "skip"。'
    )

IMAGE_TRANSPARENCY_BACKGROUND = str(
    image.get("transparency_background", "#FFFFFF")
).strip() or "#FFFFFF"


# 扫描/媒体读取的共享 I/O 参数。新配置按本地/网络盘分别设置；旧配置
# 的全局字段继续作为两者的兼容回退。
SCAN_STABILITY_CHECKS = _bounded_int(scan, "stability_checks", 2, 1, 8)
SCAN_STABILITY_INTERVAL_SECONDS = _bounded_float(
    scan, "stability_interval_seconds", 0.05, 0.0, 5.0
)
SCAN_STABILITY_CHECKS_LOCAL = _bounded_int(
    scan, "stability_checks_local", SCAN_STABILITY_CHECKS, 1, 8
)
SCAN_STABILITY_INTERVAL_LOCAL_SECONDS = _bounded_float(
    scan,
    "stability_interval_local_seconds",
    SCAN_STABILITY_INTERVAL_SECONDS,
    0.0,
    30.0,
)
SCAN_STABILITY_CHECKS_NETWORK = _bounded_int(
    scan,
    "stability_checks_network",
    SCAN_STABILITY_CHECKS if "stability_checks" in scan else 3,
    1,
    8,
)
SCAN_STABILITY_INTERVAL_NETWORK_SECONDS = _bounded_float(
    scan,
    "stability_interval_network_seconds",
    SCAN_STABILITY_INTERVAL_SECONDS if "stability_interval_seconds" in scan else 0.5,
    0.0,
    60.0,
)
SCAN_DISCOVERY_ATTEMPTS = _bounded_int(scan, "discovery_attempts", 3, 1, 8)
SCAN_DISCOVERY_INITIAL_DELAY_SECONDS = _bounded_float(
    scan, "discovery_initial_delay_seconds", 0.15, 0.0, 10.0
)
SCAN_DISCOVERY_MAX_DELAY_SECONDS = _bounded_float(
    scan, "discovery_max_delay_seconds", 1.0, 0.0, 60.0
)
SCAN_READINESS_ATTEMPTS = _bounded_int(scan, "readiness_attempts", 3, 1, 8)
SCAN_READ_PROBE_BYTES = _bounded_int(scan, "read_probe_bytes", 64 * 1024, 1, 4 * 1024 * 1024)
IO_WORKERS_LOCAL = _bounded_int(scan, "io_workers_local", 4, 1, 32)
IO_WORKERS_NETWORK = _bounded_int(scan, "io_workers_network", 2, 1, 16)


# 外部媒体工具必须有上限；将超时集中到 [process]，避免各入口出现不一致。
EXIFTOOL_TIMEOUT_SECONDS = _bounded_float(
    process, "exiftool_timeout_seconds", 120.0, 1.0, 86_400.0
)
FFMPEG_METADATA_TIMEOUT_SECONDS = _bounded_float(
    process, "ffmpeg_metadata_timeout_seconds", 30.0, 1.0, 86_400.0
)
FFMPEG_INFO_TIMEOUT_SECONDS = _bounded_float(
    process, "ffmpeg_info_timeout_seconds", 30.0, 1.0, 86_400.0
)
FFMPEG_THUMBNAIL_TIMEOUT_SECONDS = _bounded_float(
    process, "ffmpeg_thumbnail_timeout_seconds", 45.0, 1.0, 86_400.0
)
EXIFTOOL_BATCH_SIZE = _bounded_int(process, "exiftool_batch_size", 256, 1, 4096)
EXIFTOOL_RETRIES = _bounded_int(process, "exiftool_retries", 2, 0, 5)


# 混合上传：未填写 [mixed] 时使用公共目标和默认设置。混合目录下的一级
# 子目录是独立组，图片和视频直接继承 [image]/[video] 的扩展名与上限。
MIXED_DIR = _resolve_path(paths.get("mixed_dir", "Mixed"))
# Keep these public names for older integrations, but deliberately derive them
# from the primary media settings so mixed uploads cannot drift from the image
# and video pages. Legacy mixed.image_extensions/video_extensions keys are
# ignored after the inheritance change.
MIXED_IMAGE_EXTENSIONS = set(IMAGE_EXTENSIONS)
MIXED_VIDEO_EXTENSIONS = set(VIDEO_EXTENSIONS)
MIXED_EXTENSIONS = MIXED_IMAGE_EXTENSIONS | MIXED_VIDEO_EXTENSIONS
MIXED_ALBUM_SIZE = _integer("MIXED_ALBUM_SIZE", mixed.get("album_size", 10))
if not 1 <= MIXED_ALBUM_SIZE <= 10:
    raise RuntimeError("[mixed].album_size 必须为 1~10。")
MIXED_SORT_MODE = str(mixed.get("sort_mode", "name")).strip().lower()
if MIXED_SORT_MODE not in {"name", "mtime"}:
    raise RuntimeError('[mixed].sort_mode 只能是 "name" 或 "mtime"。')
MIXED_CAPTION_INCLUDE_GROUP_TITLE = _boolean("mixed.caption_include_group_title", mixed.get("caption_include_group_title", True)
)
MIXED_CAPTION_NUMBERING_ENABLED = _boolean(
    "mixed.caption_numbering_enabled", mixed.get("caption_numbering_enabled", False)
)
MIXED_CAPTION_PREFIX = _caption_prefix(mixed)
MIXED_CAPTION_NUMBER_START = _caption_number_start(mixed)
MIXED_CAPTION_INCLUDE_FILENAMES = _boolean("mixed.caption_include_filenames", mixed.get("caption_include_filenames", False)
)
MIXED_CAPTION_INCLUDE_FILENAME_NUMBERS = _boolean("mixed.caption_include_filename_numbers", mixed.get("caption_include_filename_numbers", True)
)
MIXED_ALBUM_CAPTION_SEPARATOR = str(
    mixed.get("album_caption_separator", " · ")
)
MIXED_GENERATE_THUMBNAIL = _boolean("mixed.generate_thumbnail", mixed.get("generate_thumbnail", VIDEO_GENERATE_THUMBNAIL)
)
MIXED_THUMBNAIL_TIMESTAMP_SECONDS = _thumbnail_timestamp_seconds(
    mixed,
    "thumbnail_timestamp_seconds",
    VIDEO_THUMBNAIL_TIMESTAMP_SECONDS,
)
MIXED_THUMBNAIL_STYLE = str(
    mixed.get("thumbnail_style", VIDEO_THUMBNAIL_STYLE)
).strip().lower()
if MIXED_THUMBNAIL_STYLE != "single":
    MIXED_THUMBNAIL_STYLE = "single"
MIXED_VERIFY_MEDIA = _boolean("mixed.verify_media_before_upload", mixed.get("verify_media_before_upload", mixed.get("validate_media", False))
)

# 可选本地暂存：源文件仍以原路径参与断点和标题键，发送前才复制到本地
# 缓存，适合不稳定的 SMB/NAS。旧配置没有此段时保持关闭。
# ``enabled`` remains the legacy switch.  The new mode lets callers stage only
# network paths while preserving the old true/false behavior exactly.
_legacy_staging_enabled = _boolean("staging.enabled", staging.get("enabled", False))
STAGING_MODE = str(
    staging.get("mode", "always" if _legacy_staging_enabled else "off")
).strip().lower()
if STAGING_MODE not in {"off", "network", "always"}:
    raise RuntimeError('[staging].mode 只能是 "off"、"network" 或 "always"。')
STAGING_ENABLED = STAGING_MODE != "off"
_staging_value = str(staging.get("directory", "cache/staging")).strip()
if not _staging_value:
    raise RuntimeError("config.toml 中的 staging.directory 不能为空。")
STAGING_DIR = Path(os.path.expandvars(os.path.expanduser(_staging_value)))
if not STAGING_DIR.is_absolute():
    STAGING_DIR = DATA_DIR / STAGING_DIR
# A user supplied value is a base directory.  Only this managed child is ever
# touched by cleanup; arbitrary files in the base remain safe.
STAGING_BASE_DIR = STAGING_DIR
if STAGING_DIR != DATA_DIR / "cache" / "staging" and STAGING_DIR.name != ".tdlib-media-uploader-staging":
    STAGING_DIR = STAGING_DIR / ".tdlib-media-uploader-staging"
STAGING_CLEANUP_ON_START = _boolean("staging.cleanup_on_start", staging.get("cleanup_on_start", True))
STAGING_CLEANUP_DAYS = _bounded_int(staging, "cleanup_days", 7, 0, 3650)
STAGING_CLEANUP_AFTER_SUCCESS = _boolean("staging.cleanup_after_success", staging.get("cleanup_after_success", True))

cache = _optional_section("cache")
THUMBNAIL_CACHE_MAX_BYTES = _bounded_int(cache, "thumbnail_max_mib", 512, 0, 1024 * 1024) * 1024**2
IMAGE_COMPRESSION_CACHE_MAX_BYTES = _bounded_int(cache, "image_compression_max_mib", 2048, 0, 1024 * 1024) * 1024**2
MEDIA_METADATA_CACHE_MAX_ENTRIES = _bounded_int(
    cache, "media_metadata_max_entries", DEFAULT_MEDIA_METADATA_CACHE_MAX_ENTRIES, 0, 1_000_000,
)


def _path_contains(parent: Path, child: Path) -> bool:
    """Lexically compare paths without resolving network mounts or links."""

    try:
        return Path(os.path.abspath(child)).is_relative_to(Path(os.path.abspath(parent)))
    except (OSError, ValueError):
        return False


for _source_root_name, _source_root in (
    ("video_dir", VIDEO_DIR),
    ("image_dir", IMAGE_DIR),
    ("mixed_dir", MIXED_DIR),
):
    check_media_source(_source_root, STAGING_DIR)


# [image] 与 [video] 的扩展名必须互斥，否则 mixed 无法确定媒体类型。
EXTENSION_CONFLICTS = IMAGE_EXTENSIONS & VIDEO_EXTENSIONS
if EXTENSION_CONFLICTS:
    values = ", ".join(sorted(EXTENSION_CONFLICTS))
    raise RuntimeError(
        f"图片和视频扩展名不能重复（{values}）。请从 [image].extensions 或 [video].extensions 中移除冲突项。"
    )


# 网络代理（由 TDLib 原生处理；默认关闭时明确使用直连）
PROXY_ENABLED = _boolean("proxy.enabled", proxy.get("enabled", False))
PROXY_TYPE = str(proxy.get("type", "socks5")).strip().lower()
PROXY_SERVER = str(proxy.get("server", "")).strip()
try:
    PROXY_PORT = _integer("PROXY_PORT", proxy.get("port", 1080))
except (TypeError, ValueError) as exc:
    if PROXY_ENABLED:
        raise RuntimeError("启用代理时 [proxy].port 必须是整数。") from exc
    PROXY_PORT = 1080
PROXY_USERNAME = str(proxy.get("username", ""))
PROXY_PASSWORD = str(proxy.get("password", ""))
PROXY_SECRET = str(proxy.get("secret", "")).strip()
PROXY_HTTP_ONLY = _boolean("proxy.http_only", proxy.get("http_only", False))

if PROXY_TYPE not in {"socks5", "http", "mtproto"}:
    if PROXY_ENABLED:
        raise RuntimeError(
            '[proxy].type 只能是 "socks5"、"http" 或 "mtproto"。'
        )
    PROXY_TYPE = "socks5"

if not 1 <= PROXY_PORT <= 65535:
    if PROXY_ENABLED:
        raise RuntimeError("[proxy].port 必须为 1~65535。")
    PROXY_PORT = 1080

if PROXY_ENABLED:
    if not PROXY_SERVER:
        raise RuntimeError("启用代理时必须填写 [proxy].server。")
    if PROXY_TYPE == "mtproto" and not PROXY_SECRET:
        raise RuntimeError("使用 MTProto 代理时必须填写 [proxy].secret。")


# TDLib
TDLIB_LOG_VERBOSITY = _integer("TDLIB_LOG_VERBOSITY",
    tdlib.get(
        "log_verbosity",
        1
    )
)

TDLIB_REQUEST_TIMEOUT = _integer("TDLIB_REQUEST_TIMEOUT",
    tdlib.get(
        "request_timeout_seconds",
        120
    )
)

TITLE_EDIT_INTERVAL_SECONDS = _bounded_float(
    tdlib, "title_edit_interval_seconds", 0.6, 0.0, 10.0,
)
HISTORY_SCAN_INTERVAL_SECONDS = _bounded_float(
    tdlib, "history_scan_interval_seconds", 0.5, 0.0, 10.0,
)
RATE_LIMIT_MAX_WAIT_SECONDS = _bounded_int(
    tdlib, "rate_limit_max_wait_seconds", 1800, 0, 3600,
)

TDLIB_MESSAGE_SEND_TIMEOUT = _integer("TDLIB_MESSAGE_SEND_TIMEOUT",
    tdlib.get(
        "message_send_timeout_seconds",
        86400
    )
)

TDLIB_ENABLE_PRELIMINARY_UPLOAD = tdlib.get("enable_preliminary_upload", False)
if type(TDLIB_ENABLE_PRELIMINARY_UPLOAD) is not bool:
    raise RuntimeError("config.toml 中的 tdlib.enable_preliminary_upload 必须是布尔值。")
TDLIB_MAX_CONCURRENT_FILE_UPLOADS = _bounded_int(tdlib, "max_concurrent_file_uploads", 4, 1, 16)
TDLIB_PRELIMINARY_WAIT_SECONDS = _bounded_int(tdlib, "preliminary_wait_seconds", 30, 1, 600)

TDLIB_DATABASE_ENCRYPTION_KEY = str(
    tdlib.get(
        "database_encryption_key",
        ""
    )
)

TDLIB_USE_FILE_DATABASE = _boolean("tdlib.use_file_database", tdlib.get("use_file_database",
        True
    )
)

TDLIB_USE_CHAT_INFO_DATABASE = _boolean("tdlib.use_chat_info_database", tdlib.get("use_chat_info_database",
        True
    )
)

TDLIB_USE_MESSAGE_DATABASE = _boolean("tdlib.use_message_database", tdlib.get("use_message_database",
        False
    )
)


# 媒体下载（消息管理 → 媒体下载）；目录与跳过选项保存在 ui_preferences.json
DOWNLOAD_MAX_CONCURRENT = _bounded_int(download, "max_concurrent", 2, 1, 8)
