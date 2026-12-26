# -*- coding: utf-8 -*-
"""Offline health check used by frozen package CI and support diagnostics."""

from __future__ import annotations

from ..i18n import tr

import importlib
from importlib.metadata import version
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryFile

from ..config.paths import (
    DATA_DIR,
    IS_FROZEN,
    RESOURCE_DIR,
    TEMPLATE_CONFIG_PATH,
    TDLIB_DATABASE_DIR,
    TDLIB_FILES_DIR,
    ensure_data_dirs,
    read_version,
)


def configure_cli_encoding() -> None:
    """Make command-line diagnostics safe on legacy Windows consoles.

    PyInstaller's windowed executable can inherit a stream whose code page
    cannot represent the Chinese paths reported by the self-test.  Reusing
    the existing stream keeps redirection and CI capture intact while
    replacing unrepresentable characters instead of aborting the check.
    ``StringIO`` and other stream-like objects used by callers may not expose
    ``reconfigure``; those streams are intentionally left untouched.
    """

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, TypeError, ValueError):
            # A redirected or embedded stream may reject changing its codec.
            # The caller can still capture the diagnostic through that stream.
            continue


def _is_within(child: Path, parent: Path) -> bool:
    """Check containment without resolving links or touching network paths."""

    try:
        child_text = os.path.normcase(os.path.abspath(str(child)))
        parent_text = os.path.normcase(os.path.abspath(str(parent)))
        return os.path.commonpath((child_text, parent_text)) == parent_text
    except (OSError, ValueError):
        return False


TDJSON_VERSION = "1.8.72"


def check_tdjson():
    """Query the loaded library synchronously without opening a Telegram session."""
    import tdjson

    binding = version("tdjson")
    for symbol in ("td_create_client_id", "td_execute", "td_send", "td_receive"):
        if not callable(getattr(tdjson, symbol, None)):
            raise RuntimeError(tr('tdjson 缺少 {0}').format(symbol))
    option = json.loads(tdjson.td_execute(b'{"@type":"getOption","name":"version"}'))
    native = option.get("value")
    if (binding != TDJSON_VERSION or option.get("@type") != "optionValueString"
            or native != TDJSON_VERSION.split(".post")[0]):
        raise RuntimeError(tr('预期 tdjson {0}，实际绑定 {1}、原生 TDLib {2}').format(TDJSON_VERSION, binding, native))
    return binding, native


def run_self_test(*, emit=print, dependency_errors=()) -> int:
    configure_cli_encoding()
    failures: list[str] = list(dependency_errors)
    emit(f"TDLib Media Uploader V{read_version()}")
    emit(tr('资源目录：{0}').format(RESOURCE_DIR))
    emit(tr('数据目录：{0}').format(DATA_DIR))
    emit(tr('TDLib 数据库目录：{0}').format(TDLIB_DATABASE_DIR))
    emit(tr('TDLib 文件目录：{0}').format(TDLIB_FILES_DIR))
    try:
        ensure_data_dirs()
        expected_database = DATA_DIR / "telegram" / "database"
        expected_files = DATA_DIR / "telegram" / "files"
        if TDLIB_DATABASE_DIR != expected_database:
            failures.append(tr('TDLib database_directory 路径错误：{0}').format(TDLIB_DATABASE_DIR))
        if TDLIB_FILES_DIR != expected_files:
            failures.append(tr('TDLib files_directory 路径错误：{0}').format(TDLIB_FILES_DIR))
        if not _is_within(TDLIB_DATABASE_DIR, DATA_DIR) or not _is_within(TDLIB_FILES_DIR, DATA_DIR):
            failures.append(tr("TDLib 登录数据目录必须位于 DATA_DIR 内。"))
        # Developer/CI checks intentionally place ``data`` below the
        # repository, so RESOURCE_DIR is an ancestor there. A frozen bundle must keep its
        # writable data beside the executable (Windows) or in Application
        # Support (macOS) or XDG data (Linux), never inside the read-only _internal/resource tree.
        if IS_FROZEN and (
            _is_within(TDLIB_DATABASE_DIR, RESOURCE_DIR)
            or _is_within(TDLIB_FILES_DIR, RESOURCE_DIR)
        ):
            failures.append(tr("TDLib 登录数据目录不能位于 RESOURCE_DIR 或 PyInstaller _internal 内。"))
        # Validate the payload that login actually sends, rather than only
        # checking the exported constants above.  Importing this pure helper
        # does not create a client or connect to Telegram.
        from ..telegram.tdlib_common import build_tdlib_parameters

        parameters = build_tdlib_parameters("self-test")
        if parameters.get("database_directory") != str(TDLIB_DATABASE_DIR.resolve()):
            failures.append(tr("setTdlibParameters.database_directory 未使用 DATA_DIR。"))
        if parameters.get("files_directory") != str(TDLIB_FILES_DIR.resolve()):
            failures.append(tr("setTdlibParameters.files_directory 未使用 DATA_DIR。"))
        if not _is_within(Path(parameters["database_directory"]), DATA_DIR):
            failures.append(tr("TDLib 参数中的 database_directory 不在 DATA_DIR 内。"))
        if not _is_within(Path(parameters["files_directory"]), DATA_DIR):
            failures.append(tr("TDLib 参数中的 files_directory 不在 DATA_DIR 内。"))
        with TemporaryFile(dir=DATA_DIR) as probe:
            probe.write(b"ok")
    except OSError as exc:
        failures.append(tr('data 不可写：{0}').format(exc))
    if not TEMPLATE_CONFIG_PATH.is_file():
        failures.append(tr('缺少配置模板：{0}').format(TEMPLATE_CONFIG_PATH))
    try:
        binding, native = check_tdjson()
        emit(f"tdjson {binding} / TDLib {native}")
    except Exception as exc:
        failures.append(tr('TDLib 版本自检失败：{0}').format(exc))
    try:
        from zoneinfo import ZoneInfo

        zone = ZoneInfo.no_cache("Asia/Shanghai")
        emit(f"tzdata {version('tzdata')} / {zone.key}")
    except Exception as exc:
        failures.append(tr('导入 {0} 失败：{1}: {2}').format("tzdata", type(exc).__name__, exc))
    for module_name in (
        "PIL", "tdlib_media_uploader.telegram.tdlib_common",
        "tdlib_media_uploader.media.video_pipeline", "tdlib_media_uploader.media.image_pipeline",
        "tdlib_media_uploader.media.mixed_pipeline",
    ):
        try:
            importlib.import_module(module_name)
        except Exception as exc:
            failures.append(tr('导入 {0} 失败：{1}: {2}').format(module_name, type(exc).__name__, exc))
    try:
        import subprocess
        from ..processes.media_tools import find_ffmpeg, find_ffprobe, hidden_subprocess_kwargs
        from ..processes.runner import run_cancellable_process

        for name, executable in (("FFmpeg", find_ffmpeg()), ("FFprobe", find_ffprobe())):
            if not executable:
                if IS_FROZEN:
                    failures.append(tr('发布包缺少必需的 {0}，请重新安装完整发布包。').format(name))
                else:
                    emit(tr('提示：源码检查未找到 {0}（可选依赖）；视频探测、重新封装或封面功能受限。').format(name))
                continue
            if IS_FROZEN and not _is_within(Path(executable).resolve(), RESOURCE_DIR.resolve()):
                failures.append(tr('发布包缺少内置 {0}，检测到的外部工具不能代替发布包文件：{1}').format(name, executable))
                continue
            emit(f"{name}：{executable}")
            try:
                run_cancellable_process(
                    [executable, "-version"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=True,
                    **hidden_subprocess_kwargs(),
                )
            except Exception as exc:
                failures.append(tr('{0} 检查失败：{1}').format(name, exc))
    except Exception as exc:
        failures.append(tr('媒体工具查找失败：{0}').format(exc))
    if failures:
        for failure in failures:
            emit(tr('失败：{0}').format(failure))
        return 1
    emit("SELF-TEST OK")
    return 0


__all__ = ["configure_cli_encoding", "run_self_test"]
