# -*- coding: utf-8 -*-
"""On-demand full metadata inspection backed by the bundled ExifTool.

The regular scan only asks ExifTool for ``-time:all`` so it stays fast and its
cache remains small.  This module performs a separate, one-file read with all
tags when the user explicitly wants to inspect or export metadata; it never
touches the scan cache or changes grouping/caption behaviour.
"""

from __future__ import annotations

import csv
import io
import json
import subprocess
import time
from ..i18n import label as L
from pathlib import Path
from typing import Any

from ..config import loader as cfg
from ..processes.media_tools import _find_tool, hidden_subprocess_kwargs

DEFAULT_TIMEOUT_SECONDS = 60.0

# Friendly summary shown above the full tag table.  Each tuple is
# (display label, candidate tag names in priority order).
SUMMARY_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("文件名", ("FileName",)),
    ("文件大小", ("FileSize",)),
    ("文件类型", ("FileType", "MIMEType")),
    ("创建时间", ("CreateDate", "CreationDate", "DateTimeOriginal", "MediaCreateDate")),
    ("拍摄时间", ("DateTimeOriginal", "CreateDate", "SubSecCreateDate")),
    ("修改时间", ("ModifyDate", "FileModifyDate")),
    ("时长", ("Duration", "MediaDuration")),
    ("分辨率", ("ImageSize", "Size")),
    ("帧率", ("FrameRate", "AvgFrameRate")),
    ("总比特率", ("AvgBitrate", "BitRate")),
    ("相机厂商", ("Make",)),
    ("相机型号", ("Model",)),
    ("镜头", ("LensModel", "LensID", "Lens")),
    ("ISO", ("ISO", "PhotographicSensitivity")),
    ("光圈", ("FNumber", "Aperture")),
    ("快门", ("ExposureTime", "ShutterSpeed")),
    ("焦距", ("FocalLength", "FocalLengthIn35mmFormat")),
    ("GPS 位置", ("GPSPosition", "GPSLatitude", "GPSLongitude")),
    ("编码", ("CodecName", "VideoCodec", "CompressorID")),
    ("标题", ("Title", "XPTitle", "ObjectName")),
    ("作者", ("Artist", "Creator", "XPAuthor")),
    ("注释", ("Comment", "XPComment", "Description", "ImageDescription")),
)


def exiftool_path() -> Path | None:
    """Return the configured or bundled ExifTool executable when it exists."""
    candidate = getattr(cfg, "EXIFTOOL_PATH", None)
    if candidate is not None:
        path = Path(candidate)
        if path.is_file():
            return path
    found = _find_tool("exiftool")
    return Path(found) if found else None


def _exiftool_command(tool: Path) -> list[str]:
    return [
        str(tool),
        "-charset",
        "FileName=UTF8",
        "-j",
        "-a",
        "-G1",
        "-s",
        "-api",
        "LargeFileSupport=1",
        "-d",
        "%Y-%m-%d %H:%M:%S%z",
        "-@",
        "-",
    ]


def flatten_exif_rows(rows: Any) -> list[dict[str, str]]:
    """Flatten ExifTool JSON rows into sorted ``{group, tag, value}`` entries."""
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return []
    entries: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if key in ("SourceFile", "Error") or value is None:
                continue
            group, _, tag = str(key).partition(":")
            if not tag:
                tag, group = group, ""
            if isinstance(value, (dict, list)):
                text = json.dumps(value, ensure_ascii=False)
            else:
                text = str(value).strip()
            if not text:
                continue
            entries.append({"group": group, "tag": tag, "value": text})
    entries.sort(key=lambda item: (item["group"].lower(), item["tag"].lower()))
    return entries


def summarize_metadata(entries: list[dict[str, str]]) -> list[tuple[str, str]]:
    """Pick the most useful human-readable fields for a compact summary."""
    by_tag: dict[str, list[dict[str, str]]] = {}
    for entry in entries:
        by_tag.setdefault(entry["tag"].lower(), []).append(entry)
    summary: list[tuple[str, str]] = []
    for label, candidates in SUMMARY_FIELDS:
        for candidate in candidates:
            matches = by_tag.get(candidate.lower())
            if matches:
                value = matches[0]["value"]
                if value.startswith("0000") or value.startswith("Undef"):
                    continue
                summary.append((L(label, candidate), value))
                break
    return summary


def read_full_metadata(
    path: str | Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cancelled=lambda: False,
) -> dict:
    """Read every ExifTool tag for a single local file.

    Returns ``{"path": str(path), "rows": [...], "entries": [...],
    "summary": [...], "error": str | None}``.  Failures are reported in
    ``error`` rather than raised so the UI can display a clear message.
    """
    file_path = Path(path)
    result: dict[str, Any] = {
        "path": str(file_path),
        "rows": [],
        "entries": [],
        "summary": [],
        "error": None,
    }
    tool = exiftool_path()
    if tool is None:
        result["error"] = L(
            "找不到 ExifTool，请在设置中指定可执行文件路径。",
            "Set the ExifTool path in Settings.",
        )
        return result
    if not file_path.is_file():
        result["error"] = L("文件不存在 ", "File missing ") + str(file_path)
        return result
    try:
        if "\n" in str(file_path) or "\r" in str(file_path):
            result["error"] = "Invalid file name"
            return result
        if cancelled():
            raise InterruptedError
        with subprocess.Popen(
            _exiftool_command(tool),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **hidden_subprocess_kwargs(),
        ) as proc:
            deadline = time.monotonic() + max(1.0, float(timeout))
            data = (str(file_path.absolute()) + "\n").encode()
            try:
                while True:
                    if cancelled():
                        raise InterruptedError
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    try:
                        out, err = proc.communicate(data, timeout=0.2)
                        break
                    except subprocess.TimeoutExpired:
                        data = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            completed = subprocess.CompletedProcess(
                proc.args,
                proc.returncode,
                out.decode("utf-8-sig", "replace"),
                err.decode("utf-8", "replace"),
            )
    except InterruptedError:
        raise
    except TimeoutError:
        result["error"] = L(
            "读取超时，请检查文件位置。", "Timeout. Check the file location."
        )
        return result
    except (OSError, subprocess.SubprocessError) as exc:
        result["error"] = L("ExifTool 调用失败 ", "ExifTool failed ") + str(exc)
        return result
    if completed.returncode != 0 and not completed.stdout.strip():
        message = " ".join(completed.stderr.split())[:300]
        result["error"] = f"ExifTool · {message or completed.returncode}"
        return result
    try:
        rows = json.loads(completed.stdout or "[]")
    except (ValueError, TypeError) as exc:
        result["error"] = f"ExifTool JSON · {exc}"
        return result
    if not isinstance(rows, list):
        rows = [rows] if isinstance(rows, dict) else []
    errors = [
        str(row.get("Error"))
        for row in rows
        if isinstance(row, dict) and row.get("Error")
    ]
    if errors and not rows:
        result["error"] = "ExifTool：" + "；".join(errors)
        return result
    entries = flatten_exif_rows(rows)
    result["rows"] = rows
    result["entries"] = entries
    result["summary"] = summarize_metadata(entries)
    if errors:
        result["error"] = L("部分标签读取受限 ", "Restricted tags ") + "；".join(errors)
    return result


def format_metadata_export(result: dict, *, fmt: str = "json") -> str:
    """Render inspection results as JSON, CSV or plain text."""
    entries = result.get("entries") or []
    fmt = str(fmt or "json").lower()
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([L("分组", "Group"), L("标签", "Tag"), L("值", "Value")])
        for item in entries:
            writer.writerow(
                [
                    "'" + value
                    if value.lstrip().startswith(("=", "+", "-", "@"))
                    else value
                    for value in (str(item[k]) for k in ("group", "tag", "value"))
                ]
            )
        return buffer.getvalue()
    if fmt == "txt":
        lines = [f"文件：{result.get('path', '')}"]
        lines += [f"{label}：{value}" for label, value in (result.get("summary") or [])]
        lines.append("")
        lines.append("完整标签：")
        lines += [
            f"{item['group']}:{item['tag']} = {item['value']}" for item in entries
        ]
        return "\n".join(lines) + "\n"
    payload = {
        "path": result.get("path", ""),
        "summary": dict(result.get("summary") or []),
        "tags": [
            {"group": item["group"], "tag": item["tag"], "value": item["value"]}
            for item in entries
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


__all__ = [
    "SUMMARY_FIELDS",
    "exiftool_path",
    "flatten_exif_rows",
    "format_metadata_export",
    "read_full_metadata",
    "summarize_metadata",
]
