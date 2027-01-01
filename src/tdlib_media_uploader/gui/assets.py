# -*- coding: utf-8 -*-
"""Process-local SVG assets for Qt stylesheet controls."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from pathlib import Path

from PySide6.QtCore import QDir, QSaveFile

from .glyphs import build_svg_markup, glyph_body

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
        specs = dict(_asset_specs(palette))
        specs["calendar-prev"] = ("chevron_left", palette.text_secondary, 2.6)
        specs["calendar-next"] = ("chevron_right", palette.text_secondary, 2.6)
        custom_svgs = {
            "radio-unchecked": (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
                f'<circle cx="12" cy="12" r="9" fill="{palette.bg_input}" stroke="{palette.border_hover}" stroke-width="1.6"/></svg>'
            ).encode("utf-8"),
            "radio-checked": (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
                f'<circle cx="12" cy="12" r="10" fill="{palette.bg_surface}" stroke="{palette.accent}" stroke-width="1.8"/>'
                f'<circle cx="12" cy="12" r="5.4" fill="{palette.accent}"/></svg>'
            ).encode("utf-8"),
            "spin-up": (
                '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20">'
                f'<path d="M6 12.5l4-4 4 4" fill="none" stroke="{palette.text_muted}" '
                'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
            ).encode("utf-8"),
            "spin-down": (
                '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 20 20">'
                f'<path d="M6 7.5l4 4 4-4" fill="none" stroke="{palette.text_muted}" '
                'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
            ).encode("utf-8"),
        }
        paths = {}
        for name, (glyph, color, width) in specs.items():
            if glyph == "chevron_left":
                body = f'<g transform="translate(24 0) scale(-1 1)">{glyph_body("chevron_right")}</g>'
                data = (
                    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
                    'viewBox="0 0 24 24" fill="none" stroke="'
                    f'{color}" stroke-width="{width}" stroke-linecap="round" '
                    f'stroke-linejoin="round">{body}</svg>'
                ).encode("utf-8")
            else:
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
        for name, data in custom_svgs.items():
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
