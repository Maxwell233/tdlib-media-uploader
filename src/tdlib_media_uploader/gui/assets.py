# -*- coding: utf-8 -*-
"""Process-local SVG assets for Qt stylesheet controls."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from pathlib import Path

from PySide6.QtCore import QDir, QSaveFile

from .glyphs import build_svg_markup

_PREFIX = "tdlibuistyle"
_asset_directory: tempfile.TemporaryDirectory | None = None
_log = logging.getLogger(__name__)


def _asset_specs(palette) -> dict[str, tuple[str, str, float]]:
    return {
        "check": ("check", palette.accent_text, 3.2),
        "check-disabled": ("check", palette.text_dim, 3.2),
        "arrow-down": ("chevron_down", palette.text_muted, 2.4),
        "arrow-down-disabled": ("chevron_down", palette.text_dim, 2.4),
        "branch-closed": ("chevron_right", palette.text_muted, 2.2),
        "branch-open": ("chevron_down", palette.text_muted, 2.2),
    }


def stylesheet_assets(palette) -> dict[str, str]:
    """Generate themed SVGs and return Qt search paths safe to embed in QSS."""
    global _asset_directory
    try:
        # Keep the directory alive for as long as Qt may lazily load the images.
        if _asset_directory is None:
            _asset_directory = tempfile.TemporaryDirectory(prefix="tdlib-uploader-ui-")
        root = Path(_asset_directory.name)
        root.mkdir(exist_ok=True)
        paths = {}
        for name, (glyph, color, width) in _asset_specs(palette).items():
            data = build_svg_markup(glyph, color=color, stroke_width=width).encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()[:16]
            filename = f"{name}-{digest}.svg"
            target = root / filename
            if not target.is_file():
                stream = QSaveFile(str(target))
                if not stream.open(QSaveFile.OpenModeFlag.WriteOnly):
                    raise OSError(stream.errorString())
                if stream.write(data) != len(data):
                    stream.cancelWriting()
                    raise OSError(stream.errorString())
                if not stream.commit():
                    raise OSError(stream.errorString())
            paths[name] = f"{_PREFIX}:{filename}"
        QDir.setSearchPaths(_PREFIX, [root.as_posix()])
        return paths
    except (OSError, ValueError) as exc:
        _log.warning("Could not prepare stylesheet icons; using Qt control indicators: %s", exc)
        return {}


__all__ = ["stylesheet_assets"]
