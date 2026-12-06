# -*- coding: utf-8 -*-
"""History persistence service for TDLib Media Uploader GUI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from ..config.paths import HISTORY_PATH


def load_history(*, strict: bool = False) -> list[dict[str, Any]]:
    """Load upload history records from disk safely."""
    try:
        value = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        if not isinstance(value, list) or not all(isinstance(record, dict) for record in value):
            if strict:
                raise ValueError("历史记录格式无效")
            return value if isinstance(value, list) else []
        return value
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        if strict:
            raise
        return []


def save_history(records: list[dict[str, Any]]) -> None:
    """Save the most recent upload records to disk."""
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
            json.dump(records[-100:], stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, HISTORY_PATH)
    except OSError:
        pass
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
