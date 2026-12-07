# -*- coding: utf-8 -*-
"""Theme-aware vector icon rendering for TDLib Media Uploader.

Glyph geometry lives in :mod:`glyphs` (the project's original icon set); this
module rasterises it through ``QSvgRenderer`` so every icon stays crisp at 1x,
2x and 3x device pixel ratios.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from .glyphs import build_svg_markup, has_glyph
from .theme import THEME

#: Logical scales the icon cache is pre-rendered for.
_SCALES = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)

_APP_ICON_NAME = "tdlib_media_uploader_icon.png" if sys.platform == "darwin" else "tdlib_media_uploader_icon.ico"


def _active_dpr() -> float:
    app = QApplication.instance()
    if app:
        screen = app.primaryScreen()
        if screen:
            return max(1.0, float(screen.devicePixelRatio()))
    return 1.0


def _parse_icon_args(args, kwargs):
    """Keep the historic positional contract: ``(name, color, size)`` or ``(name, size)``."""
    color = kwargs.get("color")
    size = kwargs.get("size", 18)
    stroke_width = kwargs.get("stroke_width", 2.0)
    for arg in args:
        if isinstance(arg, (int, float)):
            size = int(arg)
        elif isinstance(arg, str):
            color = arg
    return color, size, stroke_width


@lru_cache(maxsize=128)
def _svg_renderer(name: str, color: str, stroke_width: float) -> QSvgRenderer:
    xml = build_svg_markup(name, color=color, stroke_width=stroke_width)
    return QSvgRenderer(QByteArray(xml.encode("utf-8")))


@lru_cache(maxsize=384)
def _glyph_pixmap(name: str, color: str, size: int, stroke_width: float, dpr: float) -> QPixmap:
    renderer = _svg_renderer(name, color, stroke_width)
    pixel_size = round(size * dpr)
    pixmap = QPixmap(max(1, pixel_size), max(1, pixel_size))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def get_svg_pixmap(
    name: str,
    *args,
    color: str | None = None,
    size: int = 18,
    stroke_width: float = 2.0,
    dpr: float | None = None,
) -> QPixmap:
    """Render the named glyph to a transparent, High-DPI aware ``QPixmap``."""
    c, s, sw = _parse_icon_args(args, {"color": color, "size": size, "stroke_width": stroke_width})
    target_dpr = dpr if dpr is not None else _active_dpr()
    return QPixmap(_glyph_pixmap(name, c or THEME.text_secondary, s, sw, target_dpr))


def get_svg_icon(
    name: str,
    *args,
    color: str | None = None,
    size: int = 18,
    stroke_width: float = 2.0,
    selected_color: str | None = None,
) -> QIcon:
    """Return a multi-scale ``QIcon`` covering Normal and Selected states."""
    c, s, sw = _parse_icon_args(args, {"color": color, "size": size, "stroke_width": stroke_width})
    return QIcon(_glyph_icon(name, c or THEME.text_secondary, s, sw, selected_color))


@lru_cache(maxsize=128)
def _glyph_icon(name, color, size, stroke_width, selected_color):
    icon = QIcon()
    for scale in _SCALES:
        px = get_svg_pixmap(name, color=color, size=size, stroke_width=stroke_width, dpr=scale)
        icon.addPixmap(px, QIcon.Mode.Normal, QIcon.State.Off)
        icon.addPixmap(px, QIcon.Mode.Normal, QIcon.State.On)
        if selected_color:
            sel = get_svg_pixmap(name, color=selected_color, size=size, stroke_width=stroke_width, dpr=scale)
            icon.addPixmap(sel, QIcon.Mode.Selected, QIcon.State.Off)
            icon.addPixmap(sel, QIcon.Mode.Selected, QIcon.State.On)
    return icon


def app_icon_path() -> Path:
    """Locate the packaged application icon."""
    from ..config.paths import RESOURCE_DIR

    candidates = [
        Path(RESOURCE_DIR) / "assets" / _APP_ICON_NAME,
        Path(RESOURCE_DIR) / "assets" / "tdlib_media_uploader_icon.png",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def get_app_icon_pixmap(size: int = 32, *, dpr: float | None = None) -> QPixmap:
    """Return the packaged application icon scaled to ``size`` logical pixels."""
    target_dpr = dpr if dpr is not None else _active_dpr()
    return QPixmap(_app_pixmap(size, target_dpr))


@lru_cache(maxsize=24)
def _app_pixmap(size: int, target_dpr: float) -> QPixmap:
    source = QPixmap(str(app_icon_path()))
    if source.isNull():
        return QPixmap()
    pixels = max(1, int(round(size * target_dpr)))
    scaled = source.scaled(
        pixels, pixels,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(target_dpr)
    return scaled


def get_app_icon(size: int = 32) -> QIcon:
    icon = QIcon()
    for scale in _SCALES:
        pixmap = get_app_icon_pixmap(size, dpr=scale)
        if not pixmap.isNull():
            icon.addPixmap(pixmap, QIcon.Mode.Normal, QIcon.State.Off)
    return icon


def set_themed_icon(widget, name: str, size: int = 14, *, color: str | None = None):
    """Bind settings controls whose icons can change independently of theme."""
    widget._theme_icon = (name, size, color)
    widget.setIcon(get_svg_icon(name, size, color=color))


def tinted_icon(name: str, color: str, size: int = 16, stroke_width: float = 2.0) -> QIcon:
    """Convenience wrapper for single-colour icons."""
    return get_svg_icon(name, color=color, size=size, stroke_width=stroke_width)


__all__ = [
    "app_icon_path",
    "build_svg_markup",
    "get_app_icon",
    "get_app_icon_pixmap",
    "get_svg_icon",
    "get_svg_pixmap",
    "has_glyph",
    "tinted_icon",
]
