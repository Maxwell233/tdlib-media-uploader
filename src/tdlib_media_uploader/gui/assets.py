# -*- coding: utf-8 -*-
"""Stylesheet glyph assets.

Qt stylesheets cannot draw vector shapes, so checkbox ticks, combo arrows and
tree branch markers are emitted as small SVG files that the stylesheet
references with ``image: url(...)``.  They reuse the project's original glyph
set.  Files are written once per colour signature into the system temp
directory and reused on later runs.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from .glyphs import build_svg_markup

_ROOT_NAME = "tdlib-media-uploader-ui"
_SIGNATURE_CACHE: dict[str, dict[str, str]] = {}


def _asset_specs(palette) -> dict[str, tuple[str, str, float]]:
    """Map asset name -> (glyph, colour, stroke width)."""
    return {
        "check": ("check", palette.accent_text, 3.2),
        "check-disabled": ("check", palette.text_dim, 3.2),
        "arrow-down": ("chevron_down", palette.text_muted, 2.4),
        "arrow-down-disabled": ("chevron_down", palette.text_dim, 2.4),
        "branch-closed": ("chevron_right", palette.text_dim, 2.2),
        "branch-open": ("chevron_down", palette.text_dim, 2.2),
    }


def stylesheet_assets(palette) -> dict[str, str]:
    """Return ``{asset name: posix path}`` for the given palette."""
    specs = _asset_specs(palette)
    signature = "|".join(f"{name}:{glyph}:{color}:{width}" for name, (glyph, color, width) in sorted(specs.items()))
    cached = _SIGNATURE_CACHE.get(signature)
    if cached is not None:
        return cached

    digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:16]
    directory = Path(tempfile.gettempdir()) / _ROOT_NAME / digest
    directory.mkdir(parents=True, exist_ok=True)

    paths: dict[str, str] = {}
    for name, (glyph, color, width) in specs.items():
        target = directory / f"{name}.svg"
        if not target.is_file():
            target.write_text(build_svg_markup(glyph, color=color, stroke_width=width), encoding="utf-8")
        paths[name] = target.as_posix()
    _SIGNATURE_CACHE[signature] = paths
    return paths


__all__ = ["stylesheet_assets"]
