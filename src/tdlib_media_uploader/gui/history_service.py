# -*- coding: utf-8 -*-
"""History persistence service for TDLib Media Uploader GUI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from ..config.paths import HISTORY_PATH


def load_history() -> list[dict[str, Any]]:
    """Read history. A missing file is the only implicit empty history."""
    try:
        value = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if HISTORY_PATH.is_symlink():
            raise
        return []
    if not isinstance(value, list) or not all(isinstance(record, dict) for record in value):
        raise ValueError("历史记录格式无效")
    for record in value:
        for field in ("total_files", "total_bytes", "confirmed_files", "confirmed_bytes"):
            try:
                float(int(record.get(field, 0) or 0))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"历史记录中的 {field} 无效") from exc
    return value


def save_history(records: list[dict[str, Any]]) -> None:
    """Replace history atomically and report a failed write to the caller."""
    temporary = None
    try:
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=HISTORY_PATH.parent,
            prefix=f".{HISTORY_PATH.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(records[-100:], stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, HISTORY_PATH)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


__all__ = [
    "HISTORY_PATH",
    "load_history",
    "save_history",
]
