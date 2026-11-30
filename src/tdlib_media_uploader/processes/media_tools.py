"""Locate the media tools used by diagnostics and upload preparation."""

import os
from pathlib import Path
import shutil
import subprocess

from ..config.paths import APP_DATA_DIR, RESOURCE_DIR


def hidden_subprocess_kwargs() -> dict:
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0), "startupinfo": startupinfo}


def _configured_tool(*variables):
    for variable in variables:
        value = os.environ.get(variable, "").strip()
        if value and Path(value).is_file():
            return str(Path(value).resolve())
    return None


def _find_tool(name):
    filename = f"{name}.exe" if os.name == "nt" else name
    for directory in (
        RESOURCE_DIR / "tools" / "ffmpeg", RESOURCE_DIR / "tools", RESOURCE_DIR,
        APP_DATA_DIR / "tools" / "ffmpeg", APP_DATA_DIR / "tools",
    ):
        candidate = directory / filename
        if candidate.is_file():
            return str(candidate.resolve())
    return shutil.which(name)


def find_ffmpeg(*, include_wheel=True) -> str | None:
    executable = _configured_tool("IMAGEIO_FFMPEG_EXE") or _find_tool("ffmpeg")
    if executable or not include_wheel:
        return executable
    try:
        import imageio_ffmpeg

        fallback = Path(imageio_ffmpeg.get_ffmpeg_exe())
        return str(fallback.resolve()) if fallback.is_file() else None
    except Exception:
        return None


def find_ffprobe() -> str | None:
    configured = _configured_tool("TDLIB_FFPROBE_EXE", "IMAGEIO_FFPROBE_EXE")
    if configured:
        return configured
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        sibling = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.is_file():
            return str(sibling.resolve())
    return _find_tool("ffprobe")
