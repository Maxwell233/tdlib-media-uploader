# -*- coding: utf-8 -*-
"""Design tokens and stylesheet for TDLib Media Uploader.

Slate backgrounds, a blue action colour and bright, high-contrast status text.
Foreground tokens are chosen for the surfaces and interactive states on which they appear.

Public names (``THEME``, ``Palette``, ``DARK_PALETTE``, ``LIGHT_PALETTE``,
``DynamicTheme``, ``build_stylesheet``, ``status_color``, ``initialize_theme``,
``get_current_theme_mode``, ``set_theme_mode``, ``toggle_theme``,
``FONT_FAMILY``) keep their historic signatures.
"""

from __future__ import annotations

import sys
from typing import NamedTuple

from .assets import stylesheet_assets


# --------------------------------------------------------------------------
# Colour helpers
# --------------------------------------------------------------------------
def hex_to_rgb(value: str) -> tuple[int, int, int]:
    """Parse ``#RGB`` / ``#RRGGBB`` into a tuple of 0-255 channel values."""
    text = str(value).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return (0, 0, 0)
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def rgba(value: str, alpha: float) -> str:
    """Return a Qt stylesheet ``rgba()`` colour with ``alpha`` in 0..1."""
    r, g, b = hex_to_rgb(value)
    return f"rgba({r}, {g}, {b}, {max(0, min(255, int(round(alpha * 255))))})"


def mix(first: str, second: str, amount: float) -> str:
    """Blend ``first`` toward ``second`` by ``amount`` (0..1) and return hex."""
    a = hex_to_rgb(first)
    b = hex_to_rgb(second)
    t = max(0.0, min(1.0, float(amount)))
    return "#" + "".join(f"{int(round(a[i] + (b[i] - a[i]) * t)):02x}" for i in range(3))


# --------------------------------------------------------------------------
# Palette
# --------------------------------------------------------------------------
class Palette(NamedTuple):
    # Surfaces -- deep graphite slate, cool accent.
    bg_base: str = "#0e1017"
    bg_sidebar: str = "#12151f"
    bg_surface: str = "#171b27"
    bg_card: str = "#1c2131"
    bg_card_hover: str = "#242c40"
    bg_input: str = "#10141d"
    bg_selection: str = "#22355c"
    bg_alt_row: str = "#151925"
    bg_raised: str = "#232b3e"
    bg_inset: str = "#11151e"

    # Borders -- hairline steps, never heavier than 1px.
    border_subtle: str = "#2a3145"
    border_card: str = "#343d56"
    border_hover: str = "#4a5a7d"
    border_strong: str = "#4a5a7d"
    border_focus: str = "#8abaff"

    # Text
    text_primary: str = "#f5f7fc"
    text_secondary: str = "#cbd4e4"
    text_muted: str = "#a0b0c2"
    text_dim: str = "#475569"

    # Accent -- action blue.
    accent: str = "#458bff"
    accent_hover: str = "#649eff"
    accent_active: str = "#204fc1"
    accent_soft: str = "#233454"
    accent_text: str = "#ffffff"
    accent_on_surface: str = "#8abaff"
    accent_fill: str = "#285fe0"

    text_selection: str = "#f5f7fc"

    # Semantics -- ``*_text`` variants are tuned for >=4.5:1 on surfaces,
    # ``*_fill`` variants carry their label text on buttons.
    success: str = "#10b981"
    success_hover: str = "#06714f"
    success_bg: str = "#064e3b"
    success_text: str = "#34d399"
    success_fill: str = "#047857"

    warning: str = "#f59e0b"
    warning_hover: str = "#d97706"
    warning_bg: str = "#78350f"
    warning_text: str = "#fbbf24"
    warning_fill: str = "#f59e0b"
    warning_on_fill: str = "#10121a"

    danger: str = "#ef4444"
    danger_hover: str = "#dc2626"
    danger_bg: str = "#7f1d1d"
    danger_text: str = "#ffa1a1"
    danger_fill: str = "#dc2626"

    info: str = "#6366f1"
    info_hover: str = "#4f46e5"
    info_bg: str = "#312e81"
    info_text: str = "#a5afff"
    info_fill: str = "#4f46e5"

    overlay: str = "#000000"


DARK_PALETTE = Palette()

LIGHT_PALETTE = Palette(
    bg_base="#f2f5fb",
    bg_sidebar="#ffffff",
    bg_surface="#ffffff",
    bg_card="#ffffff",
    bg_card_hover="#eef3fc",
    bg_input="#ffffff",
    bg_selection="#d8e7ff",
    bg_alt_row="#f6f8fd",
    bg_raised="#ffffff",
    bg_inset="#eef2fa",
    border_subtle="#e0e6f1",
    border_card="#cbd5e5",
    border_hover="#94a3b8",
    border_strong="#94a3b8",
    border_focus="#214fba",
    text_primary="#0f172a",
    text_secondary="#334155",
    text_muted="#505f76",
    text_dim="#94a3b8",
    accent="#458bff",
    accent_hover="#649eff",
    accent_active="#204fc1",
    accent_soft="#deeaff",
    accent_text="#ffffff",
    accent_on_surface="#214fba",
    accent_fill="#285fe0",
    text_selection="#214fba",
    success="#10b981",
    success_hover="#066c4d",
    success_bg="#dcfce7",
    success_text="#066246",
    success_fill="#047857",
    warning="#f59e0b",
    warning_hover="#d97706",
    warning_bg="#fef3c7",
    warning_text="#934209",
    warning_fill="#f59e0b",
    warning_on_fill="#0f172a",
    danger="#ef4444",
    danger_hover="#dc2626",
    danger_bg="#fee2e2",
    danger_text="#b91c1c",
    danger_fill="#dc2626",
    info="#6366f1",
    info_hover="#4f46e5",
    info_bg="#e0e7ff",
    info_text="#4338ca",
    info_fill="#4f46e5",
    overlay="#0f172a",
)


class DynamicTheme(Palette):
    """Palette proxy that switches between light and dark at runtime."""

    def __init__(self, default_mode: str = "dark"):
        super().__init__()
        object.__setattr__(self, "_mode", "dark")
        object.__setattr__(self, "_palette", DARK_PALETTE)
        if default_mode != "dark":
            self.set_mode(default_mode)

    @property
    def mode(self) -> str:
        return object.__getattribute__(self, "_mode")

    @property
    def current(self) -> Palette:
        return object.__getattribute__(self, "_palette")

    def set_mode(self, mode: str) -> str:
        norm = "light" if str(mode).lower() in ("light", "white", "亮色", "浅色") else "dark"
        object.__setattr__(self, "_mode", norm)
        object.__setattr__(self, "_palette", LIGHT_PALETTE if norm == "light" else DARK_PALETTE)
        return norm

    def toggle(self) -> str:
        return self.set_mode("light" if self.mode == "dark" else "dark")

    def __getattribute__(self, name: str):
        if name in (
            "_mode", "_palette", "mode", "current", "set_mode", "toggle",
            "__class__", "__dict__", "__repr__",
        ):
            return object.__getattribute__(self, name)
        curr = object.__getattribute__(self, "_palette")
        if hasattr(curr, name):
            return getattr(curr, name)
        return object.__getattribute__(self, name)

    def __repr__(self) -> str:
        return f"<DynamicTheme mode={self.mode!r}>"


THEME = DynamicTheme()


def get_current_theme_mode() -> str:
    """Return the current theme mode string ('dark' or 'light')."""
    return THEME.mode


def set_theme_mode(mode: str) -> str:
    """Set the theme mode ('dark' or 'light') and return the normalized mode."""
    return THEME.set_mode(mode)


def toggle_theme() -> str:
    """Toggle between dark and light theme modes and return the new mode."""
    return THEME.toggle()


# --------------------------------------------------------------------------
# Non-colour tokens
# --------------------------------------------------------------------------
#: 8px rhythm.  Every margin, padding and gap in the interface comes from here.
SPACE = {"2xs": 3, "xs": 6, "sm": 10, "md": 14, "lg": 16, "xl": 20, "2xl": 26, "3xl": 32}

#: Corner radii.  Fresh, softly rounded surfaces: chips stay tight, panels open up.
RADIUS = {"xs": 6, "sm": 8, "md": 10, "lg": 14, "xl": 18}

#: Type scale in logical pixels.
TYPE = {
    "micro": 11,
    "caption": 12,
    "body": 13,
    "body-lg": 14,
    "subhead": 15,
    "title": 17,
    "display": 23,
    "hero": 26,
}

#: Control heights, so buttons and inputs line up on the same baseline.
CONTROL_HEIGHT = {"sm": 28, "md": 34, "lg": 38}

FONT_FAMILY = (
    '"SF Pro Text", "Helvetica Neue", "PingFang SC", "Hiragino Sans GB", '
    '"Microsoft YaHei UI", sans-serif'
    if sys.platform == "darwin"
    else '"Noto Sans", "Noto Sans CJK SC", "DejaVu Sans", sans-serif'
    if sys.platform.startswith("linux")
    else '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif'
)

#: Tabular figures for metrics, identifiers and paths.  Used functionally --
#: it keeps columns of numbers aligned -- never as decoration.
FONT_MONO = (
    '"SF Mono", "Menlo", "Consolas", "DejaVu Sans Mono", monospace'
    if sys.platform == "darwin"
    else '"DejaVu Sans Mono", "Noto Sans Mono", monospace'
    if sys.platform.startswith("linux")
    else '"Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace'
)


# --------------------------------------------------------------------------
# Stylesheet
# --------------------------------------------------------------------------
def _base(p: Palette) -> str:
    return f"""
/* ================= Base ================= */
QMainWindow, QWidget {{
    background-color: {p.bg_base};
    color: {p.text_secondary};
    font-size: {TYPE['body']}px;
}}
QWidget:disabled {{ color: {p.text_dim}; }}
QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
QStackedWidget {{ background: transparent; }}
QFrame {{ border: 0; }}
QAbstractScrollArea::corner {{ background: transparent; border: 0; }}
QScrollArea {{ border: 0; background: transparent; }}
"""


def _typography(p: Palette) -> str:
    return f"""
/* ================= Typography ================= */
QLabel#pageEyebrow {{
    color: {p.accent_on_surface};
    font-size: {TYPE['micro']}px;
    font-weight: 700;
}}
QLabel#pageTitle {{
    color: {p.text_primary};
    font-size: {TYPE['display']}px;
    font-weight: 700;
}}
QLabel#pageSubtitle {{
    color: {p.text_muted};
    font-size: {TYPE['caption']}px;
}}
QLabel#launchIcon {{
    background-color: {p.accent_soft};
    border-radius: 11px;
}}
QLabel#launchIcon[tone="success"] {{ background-color: {p.success_bg}; }}
QLabel#launchIcon[tone="info"] {{ background-color: {p.info_bg}; }}
QLabel#launchTitle {{
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 700;
}}
QLabel#sectionTitle {{
    color: {p.text_primary};
    font-size: {TYPE['subhead']}px;
    font-weight: 600;
}}
QLabel#cardTitle {{
    color: {p.text_primary};
    font-size: {TYPE['body-lg']}px;
    font-weight: 600;
}}
QLabel#valueLabel {{
    color: {p.text_primary};
    font-weight: 600;
}}
QLabel#mutedLabel {{
    color: {p.text_muted};
    font-size: {TYPE['caption']}px;
}}
QLabel#microLabel {{
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
}}
QLabel#monoLabel {{
    color: {p.text_secondary};
    font-family: {FONT_MONO};
    font-size: {TYPE['caption']}px;
}}
QLabel#statValue {{
    color: {p.text_primary};
    font-size: {TYPE['hero']}px;
    font-weight: 700;
    font-family: {FONT_MONO};
}}
QLabel#statValue[good="true"] {{ color: {p.success_text}; }}
QLabel#statValue[good="false"] {{ color: {p.warning_text}; }}
QLabel#statusValue {{
    color: {p.text_primary};
    font-size: {TYPE['title']}px;
    font-weight: 700;
}}
QLabel#statusValue[good="true"] {{ color: {p.success_text}; }}
QLabel#statusValue[good="false"] {{ color: {p.warning_text}; }}
QLabel#statusValue[state="neutral"] {{ color: {p.text_secondary}; }}
QLabel#metricChipValue {{
    color: {p.text_primary};
    font-size: {TYPE['subhead']}px;
    font-weight: 700;
    font-family: {FONT_MONO};
}}
QLabel#metricChipValue[tone="accent"] {{ color: {p.accent_on_surface}; }}
QLabel#metricChipValue[tone="success"] {{ color: {p.success_text}; }}
QLabel#metricChipValue[tone="warning"] {{ color: {p.warning_text}; }}
QLabel#metricChipValue[tone="danger"] {{ color: {p.danger_text}; }}
QLabel#metricChipValue[tone="info"] {{ color: {p.info_text}; }}
QLabel#metricChipValue[tone="neutral"] {{ color: {p.text_muted}; }}
QLabel#metricChipLabel {{
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-weight: 500;
}}
QLabel#inlineMetricValue {{
    color: {p.text_primary};
    font-size: {TYPE['caption']}px;
    font-weight: 700;
    font-family: {FONT_MONO};
}}
QLabel#inlineMetricValue[tone="accent"] {{ color: {p.accent_on_surface}; }}
QLabel#inlineMetricValue[tone="success"] {{ color: {p.success_text}; }}
QLabel#inlineMetricValue[tone="warning"] {{ color: {p.warning_text}; }}
QLabel#inlineMetricValue[tone="danger"] {{ color: {p.danger_text}; }}
QLabel#inlineMetricValue[tone="info"] {{ color: {p.info_text}; }}
QLabel#inlineMetricLabel {{
    color: {p.text_muted};
    font-size: {TYPE['caption']}px;
}}
QLabel#badgeLabel {{
    font-size: {TYPE['micro']}px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 9px;
}}
"""


def _surfaces(p: Palette) -> str:
    return f"""
/* ================= Surfaces ================= */
QFrame#surfaceCard, QFrame#panelCard {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['lg']}px;
}}
/* Uniform inset band around embedded cards (message manager workbench). */
QSplitter#contentSplitter, QWidget#insetHost {{
    background-color: {p.bg_base};
}}
QFrame#statCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['lg']}px;
}}
QFrame#statCard:hover {{ border-color: {p.border_card}; }}
QFrame#surfaceCard[clickable="true"]:hover,
QFrame#statCard[clickable="true"]:hover {{
    border-color: {rgba(p.accent, 0.55)};
    background-color: {p.bg_card_hover};
}}
QFrame#progressBox {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QLabel#recordKindChip {{
    background-color: {p.accent_soft};
    color: {p.accent_on_surface};
    font-size: {TYPE['micro']}px;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 7px;
}}
QLabel#emptyIcon {{
    background-color: {p.accent_soft};
    border-radius: 15px;
}}
QWidget#cardContent, QFrame#summaryColumn {{ background: transparent; border: 0; }}
QFrame#summaryColumn[clickable="true"]:hover {{ background-color: {p.bg_card_hover}; }}
QPushButton#cardAction {{
    background: transparent;
    border: 2px solid transparent;
    border-radius: {RADIUS['lg']}px;
    min-height: 0;
    padding: 0;
}}
QPushButton#cardAction:hover {{ border-color: {p.accent}; }}
QPushButton#cardAction:pressed {{ background-color: {rgba(p.accent, 0.1)}; }}
QPushButton#cardAction:focus {{ border-color: {p.border_focus}; }}
QFrame#insetFrame {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#recentEntry {{
    border-top: 1px solid {p.border_subtle};
    background-color: transparent;
}}
QFrame#metricChip {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#inlineMetric {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: 11px;
}}
QWidget#emptyStateCompact {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QLabel#emptyIcon[compact="true"] {{ border-radius: 13px; }}
/* Compact operation-history table: light header, pale blue selection, tight rows. */
QTableWidget#historyTable {{
    background-color: {p.bg_surface};
    alternate-background-color: {p.bg_card_hover};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
    gridline-color: transparent;
    font-size: {TYPE['caption']}px;
    selection-background-color: {p.accent_soft};
    selection-color: {p.accent_on_surface};
}}
QTableWidget#historyTable::item {{
    padding: 4px 8px;
    border-bottom: 1px solid {p.border_subtle};
    color: {p.text_primary};
}}
QTableWidget#historyTable::item:selected {{
    background-color: {p.accent_soft};
    color: {p.accent_on_surface};
}}
QTableWidget#historyTable QHeaderView::section {{
    background-color: {p.bg_inset};
    color: {p.text_muted};
    border: 0;
    border-bottom: 1px solid {p.border_subtle};
    padding: 6px 8px;
    font-size: {TYPE['caption']}px;
    font-weight: 600;
}}
QFrame#envCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#envCard:hover {{ border-color: {p.border_card}; }}
QFrame#bannerFrame {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#bannerFrame[tone="info"] {{
    background-color: {p.info_bg};
    border-color: {rgba(p.info, 0.35)};
}}
QFrame#bannerFrame[tone="warning"] {{
    background-color: {p.warning_bg};
    border-color: {rgba(p.warning, 0.35)};
}}
QFrame#bannerFrame[tone="danger"] {{
    background-color: {p.danger_bg};
    border-color: {rgba(p.danger, 0.35)};
}}
QFrame#bannerFrame[tone="success"] {{
    background-color: {p.success_bg};
    border-color: {rgba(p.success, 0.35)};
}}
QFrame#bannerFrame[tone] QLabel#mutedLabel {{ color: {p.text_primary}; }}
QFrame#hairline {{
    background-color: {p.border_subtle};
    border: 0;
    max-height: 1px;
    min-height: 1px;
}}
QFrame#vHairline {{
    background-color: {p.border_subtle};
    border: 0;
    max-width: 1px;
    min-width: 1px;
}}
QGroupBox {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['lg']}px;
    margin-top: 16px;
    padding: 16px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 16px;
    padding: 0 8px;
    color: {p.text_primary};
    background-color: {p.bg_surface};
}}
"""


def _sidebar(p: Palette) -> str:
    return f"""
/* ================= Sidebar ================= */
QFrame#sidebarFrame {{
    background-color: {p.bg_sidebar};
    border: 0;
    border-right: 1px solid {p.border_subtle};
}}
QLabel#sidebarAppTitle {{
    font-size: {TYPE['subhead']}px;
    font-weight: 700;
    color: {p.text_primary};
}}
QLabel#sidebarBadge {{
    background-color: {p.bg_card};
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-weight: 600;
    padding: 1px 7px;
    border-radius: 8px;
    border: 1px solid {p.border_subtle};
}}
QLabel#sidebarSubtitle {{
    font-size: {TYPE['micro']}px;
    color: {p.text_muted};
}}
QLabel#sidebarGroupLabel {{
    font-size: {TYPE['micro']}px;
    font-weight: 600;
    color: {p.text_muted};
    letter-spacing: 1px;
    padding: 5px 12px;
}}
QFrame#sidebarStatusBox {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#sidebarStatusBox[compact="true"] {{
    background-color: transparent;
    border: none;
}}
QPushButton#sidebarCollapseBtn {{
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 0;
}}
QPushButton#sidebarCollapseBtn:hover {{
    background-color: {p.bg_card_hover};
}}
QPushButton#sidebarCollapseBtn:focus {{
    border: 1px solid {p.border_focus};
}}
QWidget#sidebarAccountColumn {{
    background: transparent;
    border: 0;
}}
QLabel#sidebarAccountName {{
    color: {p.text_primary};
    font-size: {TYPE['caption']}px;
    font-weight: 600;
}}
QLabel#sidebarAccountUsername {{
    color: {p.accent_on_surface};
    font-size: {TYPE['micro']}px;
}}
QLabel#sidebarAccountId {{
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-family: {FONT_MONO};
}}
QLabel#sidebarStatusText {{
    color: {p.text_secondary};
    font-size: {TYPE['micro']}px;
    font-weight: 500;
}}
QLabel#sidebarAvatar {{
    background: transparent;
    border: 0;
}}
QPushButton#sidebarLoginButton {{
    min-height: 24px;
    padding: 2px 8px;
    border-radius: {RADIUS['sm']}px;
    border: 1px solid {p.accent};
    background-color: {p.accent};
    color: #ffffff;
    font-size: {TYPE['micro']}px;
    font-weight: 600;
}}
QPushButton#sidebarLoginButton:hover {{
    background-color: {p.accent_hover};
}}
QLabel#sidebarVersionLabel {{
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-family: {FONT_MONO};
}}
QListWidget#sidebar {{
    background-color: transparent;
    border: 0;
    padding: 8px;
    outline: 0;
}}
QListWidget#sidebar::item {{
    padding: 9px 12px;
    margin: 2px 0;
    border-radius: {RADIUS['sm']}px;
    color: {p.text_muted};
    font-weight: 500;
}}
QListWidget#sidebar::item:hover {{
    background-color: {p.bg_card};
    color: {p.text_primary};
}}
QListWidget#sidebar::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
    font-weight: 600;
}}
"""


def _buttons(p: Palette) -> str:
    return f"""
/* ================= Buttons ================= */
QPushButton {{
    min-height: {CONTROL_HEIGHT['md']}px;
    padding: 0 14px;
    border-radius: {RADIUS['md']}px;
    border: 1px solid {p.border_card};
    background-color: {p.bg_card};
    color: {p.text_secondary};
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {p.bg_card_hover};
    border-color: {p.border_hover};
    color: {p.text_primary};
}}
QPushButton:pressed {{ background-color: {p.bg_input}; }}
QPushButton:focus {{ border-color: {p.border_focus}; }}
QPushButton:disabled {{
    color: {p.text_dim};
    background-color: {p.bg_surface};
    border-color: {p.border_subtle};
}}
QPushButton#primaryButton {{
    background-color: {p.accent_fill};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {p.accent}, stop:1 {p.accent_fill});
    border: 1px solid {p.accent_fill};
    color: {p.accent_text};
    font-weight: 600;
    padding: 0 18px;
}}
QPushButton#primaryButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {p.accent}, stop:1 {p.accent_fill});
    border-color: {p.border_focus};
    color: {p.accent_text};
}}
QPushButton#primaryButton:pressed {{
    background-color: {p.accent_active};
    border-color: {p.accent_text};
}}
QPushButton#primaryButton:focus {{ border-color: {p.border_focus}; }}
QPushButton#primaryButton:disabled {{
    background-color: {p.bg_inset};
    border-color: {p.border_subtle};
    color: {p.text_muted};
}}
QPushButton#scanButton[highlight="true"] {{
    background-color: {p.accent_fill};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {mix(p.accent_fill, p.accent, 0.28)}, stop:1 {p.accent_fill});
    border-color: {p.accent_fill};
    color: {p.accent_text};
    font-weight: 600;
}}
QPushButton#scanButton[highlight="true"]:hover {{
    background: {p.accent_active};
    border-color: {p.border_focus};
}}
QPushButton#scanButton[highlight="true"]:focus {{ border-color: {p.border_focus}; }}
QPushButton#secondaryButton {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_card};
    color: {p.text_primary};
}}
QPushButton#secondaryButton:hover {{
    background-color: {p.bg_card_hover};
    border-color: {p.border_hover};
}}
QPushButton#secondaryButton:checked {{
    background-color: {p.bg_card_hover};
    border-color: {p.border_hover};
    color: {p.text_primary};
}}
QPushButton#secondaryButton:focus, QPushButton#themeToggleBtn:focus,
QPushButton#iconButton:focus, QPushButton#segmentedButton:focus {{
    border-color: {p.border_focus};
}}
QPushButton#successButton {{
    background-color: {p.success_fill};
    border-color: {p.success_fill};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton#successButton:hover {{ background-color: {p.success_hover}; border-color: {p.success_hover}; }}
QPushButton#dangerButton {{
    background-color: {p.danger_fill};
    border-color: {p.danger_fill};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton#dangerButton:hover {{ background-color: {p.danger_hover}; border-color: {p.danger_hover}; }}
QPushButton#dangerButton:disabled {{
    background-color: {p.bg_surface};
    border-color: {p.border_subtle};
    color: {p.text_dim};
}}
QPushButton#warningButton {{
    background-color: {p.warning_fill};
    border-color: {p.warning_fill};
    color: {p.warning_on_fill};
    font-weight: 600;
}}
QPushButton#warningButton:hover {{ background-color: {p.warning_hover}; border-color: {p.warning_hover}; }}
QPushButton#ghostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p.text_muted};
}}
QPushButton#ghostButton:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QPushButton#dangerGhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p.danger_text};
    font-weight: 500;
}}
QPushButton#dangerGhostButton:hover {{
    background-color: {p.danger_bg};
    border-color: {rgba(p.danger, 0.4)};
    color: {p.danger_text};
}}
QPushButton#dangerGhostButton:disabled {{
    color: {p.text_dim};
    background-color: transparent;
    border-color: transparent;
}}
QPushButton#compactButton {{
    min-height: {CONTROL_HEIGHT['sm']}px;
    padding: 0 10px;
    font-size: {TYPE['caption']}px;
    border-radius: {RADIUS['sm']}px;
}}
QPushButton#iconButton {{
    min-width: {CONTROL_HEIGHT['md']}px;
    max-width: {CONTROL_HEIGHT['md']}px;
    min-height: {CONTROL_HEIGHT['md']}px;
    max-height: {CONTROL_HEIGHT['md']}px;
    padding: 0;
    border-radius: {RADIUS['md']}px;
    background-color: transparent;
    border: 1px solid transparent;
}}
QPushButton#iconButton:hover {{
    background-color: {p.bg_card_hover};
    border-color: {p.border_card};
}}
QPushButton#themeToggleBtn {{
    min-height: 28px;
    max-height: 28px;
    min-width: 28px;
    max-width: 28px;
    padding: 0;
    border-radius: 14px;
    background-color: {p.bg_card};
    border: 1px solid {p.border_card};
}}
QPushButton#themeToggleBtn:hover {{
    background-color: {p.bg_card_hover};
    border-color: {p.border_hover};
}}
/* Segmented control */
QFrame#segmentedFrame {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QPushButton#segmentedButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS['sm']}px;
    color: {p.text_muted};
    font-weight: 500;
    padding: 0 14px;
    min-height: 28px;
}}
QPushButton#segmentedButton:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QPushButton#segmentedButton[active="true"],
QPushButton#segmentedButton:checked {{
    background-color: {p.bg_card};
    border-color: {p.border_card};
    color: {p.text_primary};
    font-weight: 600;
}}
/* Full-width segmented tab bar (upload parameters) -- same neutral style as other tabs */
QWidget#uploadTabBar {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
    padding: 3px;
}}
QPushButton#uploadTabButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS['sm']}px;
    color: {p.text_muted};
    font-weight: 500;
    min-height: 28px;
    padding: 0 14px;
}}
QPushButton#uploadTabButton:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QPushButton#uploadTabButton:checked {{
    background-color: {p.bg_card};
    border-color: {p.border_card};
    color: {p.text_primary};
    font-weight: 600;
}}
"""


def _mode_radio_indicator(p: Palette, assets: dict[str, str]) -> str:
    if assets:
        return f"""
QRadioButton#modeOptionCheck::indicator {{
    width: 16px;
    height: 16px;
    border: none;
    background: transparent;
    image: url("{assets['radio-unchecked']}");
}}
QRadioButton#modeOptionCheck::indicator:checked {{
    image: url("{assets['radio-checked']}");
}}"""
    return f"""
QRadioButton#modeOptionCheck::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 7px;
    border: 1px solid {p.border_hover};
    background-color: {p.bg_input};
}}
QRadioButton#modeOptionCheck::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}"""


def _combo_indicator(assets: dict[str, str]) -> str:
    if not assets:
        return ""
    return f"""
QComboBox {{ padding-right: 30px; }}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 26px;
    border: 0;
}}
QComboBox::down-arrow {{
    image: url("{assets['arrow-down']}");
    width: 14px;
    height: 14px;
}}
QComboBox::down-arrow:disabled {{ image: url("{assets['arrow-down-disabled']}"); }}
"""


def _checkbox_indicator(p: Palette, assets: dict[str, str]) -> str:
    if not assets:
        return ""
    return f"""
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid {p.border_hover};
    background-color: {p.bg_input};
}}
QCheckBox::indicator:hover {{ border-color: {p.accent}; }}
QCheckBox::indicator:checked {{
    background-color: {p.accent_fill};
    border-color: {p.accent_fill};
    image: url("{assets['check']}");
}}
QCheckBox::indicator:checked:hover {{
    background-color: {p.accent_fill};
    border-color: {p.border_focus};
}}
QCheckBox::indicator:indeterminate {{
    background-color: {p.accent};
    border-color: {p.accent};
}}
QCheckBox::indicator:disabled {{
    border-color: {p.border_subtle};
    background-color: {p.bg_surface};
}}
QCheckBox::indicator:checked:disabled {{
    background-color: {p.bg_card};
    border-color: {p.border_subtle};
    image: url("{assets['check-disabled']}");
}}
"""


def _inputs(p: Palette, assets: dict[str, str]) -> str:
    return f"""
/* ================= Inputs ================= */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    placeholder-text-color: {p.text_muted};
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
    padding: 6px 10px;
    selection-background-color: {p.bg_selection};
    selection-color: {p.text_selection};
}}
QLineEdit:hover, QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {{
    border-color: {p.border_hover};
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {p.border_focus};
}}
QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {{
    color: {p.text_dim};
    background-color: {p.bg_surface};
    border-color: {p.border_subtle};
}}
QLineEdit[readOnly="true"], QPlainTextEdit[readOnly="true"] {{
    background-color: {p.bg_inset};
    color: {p.text_secondary};
}}
/* Let Fusion lay out the native stepper and its embedded editor. */
QAbstractSpinBox {{ min-height: 30px; }}
QLineEdit#searchField {{
    padding-left: 32px;
    border-radius: {RADIUS['md']}px;
}}
{_combo_indicator(assets)}
QComboBox QAbstractItemView {{
    background-color: {p.bg_raised};
    color: {p.text_secondary};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
    padding: 6px;
    selection-background-color: {p.bg_selection};
    selection-color: {p.text_selection};
    outline: 0;
}}
QComboBox QAbstractItemView::item {{
    padding: 7px 10px;
    border-radius: {RADIUS['sm']}px;
    min-height: 22px;
}}
/* Checkboxes and radios */
QCheckBox, QRadioButton {{
    spacing: 8px;
    color: {p.text_secondary};
}}
QCheckBox:hover, QRadioButton:hover {{ color: {p.text_primary}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {p.text_dim}; }}
QCheckBox#modeOptionCheck, QRadioButton#modeOptionCheck {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['sm']}px;
    padding: 7px 10px;
    font-size: 13px;
    color: {p.text_secondary};
}}
QCheckBox#modeOptionCheck::indicator {{
    width: 13px;
    height: 13px;
    border-radius: 4px;
}}
{_mode_radio_indicator(p, assets)}
QCheckBox#modeOptionCheck:checked, QRadioButton#modeOptionCheck:checked {{
    background-color: {p.info_bg};
    border: 1px solid {rgba(p.info, 0.35)};
    color: {p.text_primary};
}}
{_checkbox_indicator(p, assets)}
QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 8px;
    border: 1px solid {p.border_hover};
    background-color: {p.bg_input};
}}
QRadioButton::indicator:hover {{ border-color: {p.accent}; }}
QRadioButton::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}
/* Sliders */
QSlider::groove:horizontal {{
    height: 4px;
    border-radius: 2px;
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
}}
QSlider::sub-page:horizontal {{
    background-color: {p.accent};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 7px;
    background-color: {p.text_primary};
    border: 2px solid {p.accent};
}}
"""


def _tree_indicators(assets: dict[str, str]) -> str:
    if not assets:
        return ""
    return f"""
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:has-children:!has-siblings:closed,
QTreeView::branch:has-children:has-siblings:closed {{
    image: url("{assets['branch-closed']}");
}}
QTreeView::branch:has-children:!has-siblings:open,
QTreeView::branch:has-children:has-siblings:open {{
    image: url("{assets['branch-open']}");
}}
"""


def _date_picker(p: Palette, assets: dict[str, str]) -> str:
    arrow = f'image: url("{assets["arrow-down"]}");' if assets else ""
    return f"""
/* ================= Date picker & themed calendar ================= */
QFrame#datePicker {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
    padding: 0;
}}
QFrame#datePicker:hover {{ border-color: {p.border_hover}; }}
QFrame#datePicker[focused="true"] {{ border-color: {p.border_focus}; }}
QLineEdit#datePickerEdit {{
    background-color: transparent;
    border: 0;
    padding: 6px 0 6px 10px;
    color: {p.text_primary};
}}
QLineEdit#datePickerEdit:focus {{ border: 0; }}
QToolButton#datePickerButton {{
    background-color: transparent;
    border: 0;
    width: 28px;
    {arrow}
}}
QToolButton#datePickerButton:hover {{ background-color: {p.bg_card_hover}; border-radius: 6px; }}
QFrame#datePickerPopup {{
    background-color: {p.bg_raised};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
}}
QCalendarWidget#datePickerCalendar {{
    background-color: {p.bg_raised};
    color: {p.text_primary};
}}
QCalendarWidget#datePickerCalendar QWidget#qt_calendar_navigationbar {{
    background-color: {p.bg_inset};
    border: 0;
    border-bottom: 1px solid {p.border_subtle};
    padding: 4px;
}}
QCalendarWidget#datePickerCalendar QToolButton {{
    background-color: transparent;
    border: 0;
    border-radius: 6px;
    padding: 4px;
    color: {p.text_primary};
    font-weight: 600;
}}
QCalendarWidget#datePickerCalendar QToolButton:hover {{
    background-color: {p.bg_card_hover};
}}
QCalendarWidget#datePickerCalendar QToolButton#qt_calendar_prevmonth,
QCalendarWidget#datePickerCalendar QToolButton#qt_calendar_nextmonth {{
    width: 18px;
    height: 18px;
}}
QCalendarWidget#datePickerCalendar QToolButton#qt_calendar_prevmonth {{
    {f'image: url("{assets["calendar-prev"]}");' if assets else ''}
}}
QCalendarWidget#datePickerCalendar QToolButton#qt_calendar_nextmonth {{
    {f'image: url("{assets["calendar-next"]}");' if assets else ''}
}}
QCalendarWidget#datePickerCalendar QSpinBox {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border_card};
    border-radius: 6px;
    padding: 2px 4px;
}}
QCalendarWidget#datePickerCalendar QTableView {{
    background-color: {p.bg_raised};
    color: {p.text_secondary};
    gridline-color: transparent;
    selection-background-color: {p.accent_fill};
    selection-color: {p.accent_text};
}}
QCalendarWidget#datePickerCalendar QAbstractItemView {{
    background-color: {p.bg_raised};
    color: {p.text_secondary};
    selection-background-color: {p.accent_fill};
    selection-color: {p.accent_text};
    alternate-background-color: {p.bg_raised};
}}
QCalendarWidget#datePickerCalendar QAbstractItemView:disabled {{ color: {p.text_dim}; }}
QCalendarWidget#datePickerCalendar QAbstractItemView::item {{
    border-radius: 6px;
    padding: 5px;
}}
QCalendarWidget#datePickerCalendar QAbstractItemView::item:hover {{
    background-color: {p.bg_card_hover};
}}
QCalendarWidget#datePickerCalendar QMenu {{
    background-color: {p.bg_raised};
    color: {p.text_secondary};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
    padding: 6px;
}}
QCalendarWidget#datePickerCalendar QMenu::item {{ padding: 6px 12px; border-radius: 6px; }}
QCalendarWidget#datePickerCalendar QMenu::item:selected {{
    background-color: {p.bg_selection};
    color: {p.text_selection};
}}
"""


def _views(p: Palette, assets: dict[str, str]) -> str:
    return f"""
/* ================= Data views ================= */
QTreeView, QTreeWidget, QTableWidget, QListWidget {{
    background-color: {p.bg_inset};
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['lg']}px;
    padding: 4px;
    alternate-background-color: {p.bg_alt_row};
    gridline-color: transparent;
    selection-background-color: {p.bg_selection};
    selection-color: {p.text_selection};
    outline: 0;
}}
QTreeView:focus, QTreeWidget:focus, QTableWidget:focus, QListWidget:focus {{
    border-color: {p.border_focus};
}}
QTreeView::item, QTreeWidget::item, QTableWidget::item, QListWidget::item {{
    padding: 6px 8px;
    border-radius: {RADIUS['sm']}px;
}}
QTreeView::item:hover, QTreeWidget::item:hover,
QTableWidget::item:hover, QListWidget::item:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QTreeView::item:selected, QTreeWidget::item:selected,
QTableWidget::item:selected, QListWidget::item:selected {{
    background-color: {p.bg_selection};
    color: {p.text_selection};
}}
{_tree_indicators(assets)}
QHeaderView {{ background-color: transparent; }}
QHeaderView::section {{
    background-color: transparent;
    color: {p.text_muted};
    border: 0;
    border-bottom: 1px solid {p.border_subtle};
    padding: 8px 10px;
    font-weight: 600;
    font-size: {TYPE['micro']}px;
    letter-spacing: 0.5px;
}}
QHeaderView::section:hover {{ color: {p.text_primary}; }}
QHeaderView::section:first {{ border-top-left-radius: {RADIUS['md']}px; }}
QHeaderView::section:last {{ border-top-right-radius: {RADIUS['md']}px; }}
QTableCornerButton::section {{ background: transparent; border: 0; }}
QTreeWidget#taskQueueList, QTreeWidget#taskAlbumList {{
    background-color: {p.bg_inset};
}}
QListWidget#albumFilesList {{
    background-color: {p.bg_inset};
    font-family: {FONT_MONO};
    font-size: {TYPE['caption']}px;
}}
QPlainTextEdit#taskLog {{
    background-color: {p.bg_inset};
    font-family: {FONT_MONO};
    font-size: {TYPE['caption']}px;
    color: {p.text_secondary};
}}
QPlainTextEdit#taskAlbumReason {{
    background-color: {p.warning_bg};
    border-color: {rgba(p.warning, 0.35)};
    color: {p.text_primary};
}}
QListWidget#settingsNav {{
    background-color: transparent;
    border: 0;
    padding: 0;
    outline: 0;
}}
QListWidget#settingsNav::item {{
    border-radius: {RADIUS['md']}px;
    padding: 9px 12px;
    margin: 2px 0;
    color: {p.text_muted};
    font-weight: 500;
    min-height: 26px;
}}
QListWidget#settingsNav::item:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QListWidget#settingsNav::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
    font-weight: 600;
}}
"""


def _feedback(p: Palette) -> str:
    return f"""
/* ================= Progress & tabs ================= */
QProgressBar {{
    background-color: {p.bg_inset};
    border: 0;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
    color: transparent;
    font-size: 1px;
}}
QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 3px;
}}
QTabWidget::pane {{
    border: 0;
    background: transparent;
    padding: 0;
    margin-top: 6px;
}}
QTabBar::tab {{
    background-color: transparent;
    border: 0;
    border-bottom: 2px solid transparent;
    color: {p.text_muted};
    padding: 7px 14px;
    margin-right: 6px;
    font-weight: 600;
    font-size: {TYPE['body']}px;
}}
QTabBar::tab:hover {{ color: {p.text_primary}; }}
QTabBar::tab:selected {{
    color: {p.text_primary};
    border-bottom: 2px solid {p.accent};
}}
"""


def _chrome(p: Palette) -> str:
    return f"""
/* ================= Scrollbars ================= */
QScrollBar:vertical {{
    background-color: transparent;
    width: 12px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background-color: {p.border_card};
    border-radius: 4px;
    min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background-color: {p.border_hover}; }}
QScrollBar:horizontal {{
    background-color: transparent;
    height: 12px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background-color: {p.border_card};
    border-radius: 4px;
    min-width: 32px;
}}
QScrollBar::handle:horizontal:hover {{ background-color: {p.border_hover}; }}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
    border: 0;
    background: transparent;
}}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ================= Overlays ================= */
QMenu {{
    background-color: {p.bg_raised};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['lg']}px;
    padding: 6px;
}}
QMenu::item {{
    padding: 7px 14px;
    border-radius: {RADIUS['sm']}px;
    color: {p.text_secondary};
}}
QMenu::item:selected {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QMenu::item:disabled {{ color: {p.text_dim}; }}
QMenu::separator {{
    height: 1px;
    background-color: {p.border_subtle};
    margin: 5px 8px;
}}
QToolTip {{
    background-color: {p.bg_raised};
    color: {p.text_primary};
    border: 1px solid {p.border_card};
    border-radius: {RADIUS['md']}px;
    padding: 7px 10px;
    font-size: {TYPE['caption']}px;
}}
QDialog, QMessageBox, QInputDialog {{ background-color: {p.bg_surface}; }}
QMessageBox QLabel {{ color: {p.text_secondary}; }}
QMessageBox QPushButton, QDialogButtonBox QPushButton {{ min-width: 88px; }}

/* ================= Status bar & misc ================= */
QStatusBar {{
    background-color: {p.bg_sidebar};
    color: {p.text_muted};
    border-top: 1px solid {p.border_subtle};
    font-size: {TYPE['caption']}px;
}}
QStatusBar::item {{ border: 0; }}
QPushButton#statusDetailButton {{
    min-height: 24px;
    padding: 0 10px;
    background-color: transparent;
    border-color: transparent;
    color: {p.text_muted};
}}
QPushButton#statusDetailButton:hover {{ color: {p.text_primary}; }}
QPushButton#statusDetailButton:focus {{ border-color: {p.border_focus}; }}
QSplitter::handle {{ background-color: {p.border_subtle}; }}
QSplitter::handle:hover {{ background-color: {p.accent}; }}
/* Keep vertical resize draggable without a heavy divider between cards. */
QSplitter#contentSplitter::handle {{
    background-color: transparent;
    border: 0;
}}
QSplitter#contentSplitter::handle:hover {{ background-color: {p.border_card}; }}
QFrame#downloadInfoBar {{
    background-color: {p.bg_inset};
    border-top: 1px solid {p.border_subtle};
}}
QProgressBar#downloadInfoProgress {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_subtle};
    border-radius: 3px;
}}
QProgressBar#downloadInfoProgress::chunk {{
    background-color: {p.accent};
    border-radius: 2px;
}}
"""


def _semantics(p: Palette) -> str:
    return f"""
/* ================= Semantic pills & inline status ================= */
QLabel#statusPill {{
    border-radius: 9px;
    padding: 2px 10px;
    font-size: {TYPE['micro']}px;
    font-weight: 600;
}}
QLabel#statusPill[status="success"] {{
    color: {p.success_text};
    background-color: {p.success_bg};
    border: 1px solid {rgba(p.success, 0.3)};
}}
QLabel#statusPill[status="warning"] {{
    color: {p.warning_text};
    background-color: {p.warning_bg};
    border: 1px solid {rgba(p.warning, 0.3)};
}}
QLabel#statusPill[status="danger"] {{
    color: {p.danger_text};
    background-color: {p.danger_bg};
    border: 1px solid {rgba(p.danger, 0.3)};
}}
QLabel#statusPill[status="info"] {{
    color: {p.info_text};
    background-color: {p.info_bg};
    border: 1px solid {rgba(p.info, 0.3)};
}}
QLabel#statusPill[status="neutral"] {{
    color: {p.text_muted};
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
}}
QLabel#statusPill[status="accent"] {{
    color: {p.accent_on_surface};
    background-color: {p.accent_soft};
    border: 1px solid {rgba(p.accent, 0.3)};
}}
QLabel#actionCardBadge {{
    background-color: {p.bg_inset};
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 8px;
    border: 1px solid {p.border_subtle};
}}
QLabel#actionCardIcon {{ font-size: 18px; }}
QLabel#configStatus {{ font-size: {TYPE['caption']}px; }}
QLabel#configStatus[status="danger"] {{ color: {p.danger_text}; font-weight: 600; }}
QLabel#configStatus[status="warning"] {{ color: {p.warning_text}; font-weight: 600; }}
QLabel#configStatus[status="success"] {{ color: {p.success_text}; }}
QLabel#envStatus {{ font-size: {TYPE['caption']}px; font-weight: 600; }}
QLabel#envStatus[status="ok"] {{ color: {p.success_text}; }}
QLabel#envStatus[status="warn"] {{ color: {p.warning_text}; }}
QLabel#envStatus[status="muted"] {{ color: {p.text_muted}; }}
QLabel#captionCount {{ font-size: {TYPE['caption']}px; font-family: {FONT_MONO}; }}
QLabel#captionCount[over_limit="true"] {{ color: {p.danger_text}; font-weight: 600; }}
QLabel#captionCount[over_limit="false"] {{ color: {p.text_muted}; }}
QLabel#saveStatusLabel {{ font-size: {TYPE['caption']}px; }}
QLabel#saveStatusLabel[status="muted"] {{ color: {p.text_muted}; }}
QLabel#saveStatusLabel[status="success"] {{ color: {p.success_text}; font-weight: 600; }}
QLabel#saveStatusLabel[status="warning"] {{ color: {p.warning_text}; font-weight: 600; }}
QLabel#saveStatusLabel[status="danger"] {{ color: {p.danger_text}; font-weight: 600; }}
"""




def _polish_v263(p: Palette, assets: dict[str, str]) -> str:
    del assets
    return f"""
QLabel#statValue[compact="true"] {{
    font-size: 19px;
    font-weight: 700;
}}
QComboBox#scanScopeMode, QComboBox#scanScopeUnit, QComboBox#scanScopeCount {{
    padding-left: 8px;
    padding-right: 24px;
}}
QComboBox#scanScopeMode::drop-down, QComboBox#scanScopeUnit::drop-down, QComboBox#scanScopeCount::drop-down {{
    width: 20px;
}}
"""


def _polish_v262(p: Palette, assets: dict[str, str]) -> str:
    radio_img = f'image: url("{assets['radio-checked']}");' if assets else ""
    radio_img_off = f'image: url("{assets['radio-unchecked']}");' if assets else ""
    return f"""
/* Clean capsule chips for caption text styles (keeps QCheckBox behaviour) */
QCheckBox#captionStyleChip {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: 13px;
    padding: 4px 11px;
    font-size: 13px;
    color: {p.text_secondary};
    min-height: 22px;
}}
QCheckBox#captionStyleChip::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    image: none;
}}
QCheckBox#captionStyleChip:hover {{
    border-color: {p.accent};
    color: {p.text_primary};
}}
QCheckBox#captionStyleChip:checked {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent};
    color: {p.accent_on_surface};
    font-weight: 600;
}}
QCheckBox#captionStyleChip:disabled {{
    color: {p.text_dim};
    background-color: {p.bg_inset};
}}

/* Unconfirmed-upload mode radios */
QRadioButton#modeOptionCheck {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border_subtle};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    color: {p.text_primary};
    spacing: 8px;
}}
{_mode_radio_indicator(p, assets)}
QRadioButton#modeOptionCheck:checked {{
    background-color: {p.info_bg};
    border: 1px solid {rgba(p.info, 0.35)};
    color: {p.text_primary};
}}

/* Settings bottom save bar and navigation dirty dot */
QFrame#settingsSaveBar {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#settingsSaveBar QLabel {{
    background: transparent;
}}
QLabel#previewCaption {{
    font-size: 12px;
    font-weight: 600;
    color: {p.text_muted};
}}
QFrame#previewCard {{
    background-color: {p.bg_inset};
    border: 1px solid {p.border_subtle};
    border-radius: {RADIUS['md']}px;
}}
QFrame#previewCard QLabel#titlePreviewText {{
    background: transparent;
    font-size: 13px;
    color: {p.text_primary};
}}

/* Floating upload monitor card */
QWidget#floatingMonitor {{
    background-color: transparent;
    border: none;
}}
QWidget#floatingMonitor QLabel {{
    background: transparent;
}}
QWidget#floatingMonitor QLabel#floatingTitle {{
    font-size: 12px;
    font-weight: 600;
    color: {p.text_primary};
}}
QWidget#floatingMonitor QLabel#floatingSpeed {{
    font-size: 15px;
    font-weight: 700;
    color: {p.accent_on_surface};
}}
QWidget#floatingMonitor QLabel#floatingPercent {{
    font-size: 14px;
    font-weight: 700;
    color: {p.text_primary};
}}
QWidget#floatingMonitor QLabel#floatingDetail {{
    font-size: 12px;
    color: {p.text_muted};
}}
QWidget#floatingMonitor QProgressBar#floatingProgress {{
    background-color: {p.bg_inset};
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
}}
QWidget#floatingMonitor QProgressBar#floatingProgress::chunk {{
    background-color: {p.accent};
    border-radius: 3px;
}}
QPushButton#floatingChipButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 11px;
    color: {p.text_muted};
    min-height: 20px;
}}
QPushButton#floatingChipButton:hover {{
    background-color: {p.bg_card_hover};
    color: {p.text_primary};
}}
QWidget#floatingMonitor QLabel#floatingSpeed {{
    font-size: 14px;
}}
"""



def _polish_modern_v2564(p: Palette, assets: dict[str, str]) -> str:
    """Modern soft-surface pass: hairline cards, borderless tonal buttons, clean controls."""
    is_light = sum(hex_to_rgb(p.bg_base)) > 380
    hairline = rgba(p.text_primary, 0.075)
    input_border = mix(p.bg_input, p.text_primary, 0.13 if is_light else 0.12)
    input_hover = mix(p.bg_input, p.text_primary, 0.22 if is_light else 0.20)
    if is_light:
        btn_bg = "#eef1f7"
        btn_hover = "#e4e9f3"
        btn_pressed = "#d9e1ef"
        btn_disabled = "#f1f3f8"
        seg_active = "#ffffff"
    else:
        btn_bg = mix(p.bg_card, p.text_primary, 0.065)
        btn_hover = mix(p.bg_card, p.text_primary, 0.105)
        btn_pressed = mix(p.bg_card, p.text_primary, 0.145)
        btn_disabled = mix(p.bg_surface, p.text_primary, 0.02)
        seg_active = mix(p.bg_raised, p.text_primary, 0.08)

    if assets:
        radio_off = f'image: url("{assets["radio-unchecked"]}");'
        radio_on = f'image: url("{assets["radio-checked"]}");'
        spin_rules = f"""
QRadioButton::indicator {{
    width: 18px;
    height: 18px;
    border: none;
    background: transparent;
    {radio_off}
}}
QRadioButton::indicator:hover {{ {radio_off} }}
QRadioButton::indicator:checked {{
    border: none;
    background: transparent;
    {radio_on}
}}
QRadioButton#modeOptionCheck::indicator {{
    width: 18px;
    height: 18px;
    border: none;
    background: transparent;
    {radio_off}
}}
QRadioButton#modeOptionCheck::indicator:checked {{
    width: 18px;
    height: 18px;
    border: none;
    background: transparent;
    {radio_on}
}}
"""
    else:
        radio_fallback = f"border: 1px solid {p.border_hover}; background-color: {p.bg_input};"
        radio_on_fallback = f"background-color: {p.accent}; border-color: {p.accent};"
        spin_rules = f"""
QRadioButton::indicator {{
    width: 16px; height: 16px; border-radius: 8px; {radio_fallback}
}}
QRadioButton::indicator:checked {{
    border-radius: 8px; {radio_on_fallback}
}}
QRadioButton#modeOptionCheck::indicator {{
    width: 16px; height: 16px; border-radius: 8px; {radio_fallback}
}}
QRadioButton#modeOptionCheck::indicator:checked {{
    border-radius: 8px; {radio_on_fallback}
}}
"""

    return f"""
/* ================= Modern surface pass (v2.5.64) ================= */
QFrame#sidebarFrame {{ border-right: 1px solid {hairline}; }}
QFrame#appHeaderBar {{
    background-color: {p.bg_base};
    border: 0;
    border-bottom: 1px solid {hairline};
}}
QLabel#headerPageTitle {{
    font-size: {TYPE['body']}px;
    font-weight: 600;
    color: {p.text_primary};
    background: transparent;
}}
QFrame#headerAccountChip {{
    background-color: {p.bg_surface};
    border: 1px solid {hairline};
    border-radius: 13px;
}}
QFrame#headerAccountChip QLabel {{
    background: transparent;
    border: 0;
}}
QLabel#headerAccountName {{
    color: {p.text_primary};
    font-size: {TYPE['caption']}px;
    font-weight: 600;
}}
QLabel#headerAccountUsername {{
    color: {p.accent_on_surface};
    font-size: {TYPE['caption']}px;
    font-weight: 500;
}}
QPushButton#headerLoginButton {{
    min-height: 20px;
    padding: 0 9px;
    border-radius: 10px;
    border: none;
    background: {p.accent_fill};
    color: #ffffff;
    font-size: {TYPE['micro']}px;
    font-weight: 600;
}}
QPushButton#headerLoginButton:hover {{ background: {p.accent}; }}

/* Cards and inset surfaces: soft hairlines instead of grey boxes */
QFrame#surfaceCard, QFrame#panelCard, QFrame#statCard {{
    border: 1px solid {hairline};
    border-radius: {RADIUS['lg']}px;
}}
QFrame#statCard:hover {{ border-color: {rgba(p.accent, 0.40)}; }}
QFrame#sidebarStatusBox {{ border: 1px solid {hairline}; }}
QFrame#sidebarStatusBox[compact="true"] {{ border: none; background: transparent; }}
QLabel#sidebarAccountUsername {{
    font-size: {TYPE['caption']}px;
    font-weight: 600;
    color: {p.accent_on_surface};
}}
QLabel#sidebarAccountName {{ font-size: {TYPE['body']}px; }}
QFrame#insetFrame, QFrame#metricChip, QFrame#inlineMetric, QFrame#settingsSaveBar {{
    border-color: {hairline};
}}
QFrame#settingsSaveBar {{ background-color: {p.bg_surface}; }}
QFrame#segmentedFrame, QWidget#uploadTabBar {{
    border: 1px solid {hairline};
    background-color: {p.bg_inset};
}}

/* Buttons: borderless tonal fills, solid accent primary */
QPushButton {{
    background-color: {btn_bg};
    border: 1px solid transparent;
    color: {p.text_primary};
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {btn_hover};
    border-color: transparent;
    color: {p.text_primary};
}}
QPushButton:pressed {{ background-color: {btn_pressed}; border-color: transparent; }}
QPushButton:focus {{ border-color: {p.accent}; }}
QPushButton:disabled {{
    background-color: {btn_disabled};
    border-color: transparent;
    color: {p.text_dim};
}}
QPushButton#primaryButton {{
    background: {p.accent_fill};
    border: 1px solid transparent;
    color: {p.accent_text};
    font-weight: 600;
}}
QPushButton#primaryButton:hover {{
    background: {p.accent};
    border-color: transparent;
    color: {p.accent_text};
}}
QPushButton#primaryButton:pressed {{
    background: {p.accent_active};
    border-color: transparent;
}}
QPushButton#primaryButton:focus {{ border-color: {p.accent_hover}; }}
QPushButton#primaryButton:disabled {{
    background: {btn_disabled};
    border-color: transparent;
    color: {p.text_dim};
}}
QPushButton#scanButton[highlight="true"] {{
    background: {p.accent_fill};
    border-color: transparent;
}}
QPushButton#scanButton[highlight="true"]:hover {{
    background: {p.accent};
    border-color: transparent;
}}
QPushButton#secondaryButton {{
    background-color: {btn_bg};
    border: 1px solid transparent;
    color: {p.text_primary};
}}
QPushButton#secondaryButton:hover {{
    background-color: {btn_hover};
    border-color: transparent;
}}
QPushButton#secondaryButton:checked {{
    background-color: {p.accent_soft};
    border-color: transparent;
    color: {p.accent_on_surface};
}}
QPushButton#secondaryButton:pressed {{ background-color: {btn_pressed}; border-color: transparent; }}
QPushButton#secondaryButton:focus {{ border-color: {p.accent}; }}
QPushButton#compactButton {{
    background-color: {btn_bg};
    border: 1px solid transparent;
    color: {p.text_primary};
}}
QPushButton#compactButton:hover {{ background-color: {btn_hover}; border-color: transparent; }}
QPushButton#themeToggleBtn {{
    background-color: transparent;
    border: none;
    border-radius: 8px;
}}
QPushButton#themeToggleBtn:hover {{ background-color: {btn_bg}; border: none; }}
QPushButton#themeToggleBtn:focus {{ background-color: {btn_bg}; border: 1px solid {p.accent}; }}
QPushButton#ghostButton, QPushButton#dangerGhostButton {{
    border: 1px solid transparent;
}}
QPushButton#ghostButton:hover {{ background-color: {btn_bg}; border-color: transparent; }}
QPushButton#successButton, QPushButton#dangerButton, QPushButton#warningButton {{
    border: 1px solid transparent;
}}
QPushButton#segmentedButton {{ border: 1px solid transparent; }}
QPushButton#segmentedButton[active="true"], QPushButton#segmentedButton:checked {{
    background-color: {seg_active};
    border-color: transparent;
    color: {p.text_primary};
}}
QPushButton#uploadTabButton {{ border: 1px solid transparent; }}
QPushButton#uploadTabButton:checked {{
    background-color: {seg_active};
    border-color: transparent;
    color: {p.text_primary};
}}
QPushButton#iconButton {{ background-color: transparent; border: none; }}
QPushButton#iconButton:hover {{ background-color: {btn_bg}; border: none; }}

/* Inputs: lighter hairline, clean focus accent. SpinBoxes keep their native
   subcontrol geometry (QSS borders on QAbstractSpinBox break NoButtons editors). */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    border: 1px solid {input_border};
}}
QLineEdit:hover, QComboBox:hover, QPlainTextEdit:hover, QTextEdit:hover {{
    border-color: {input_hover};
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {p.accent};
}}
{spin_rules}

/* GroupBox: title inside the card, never sitting on a broken border line */
QGroupBox {{
    background-color: {p.bg_surface};
    border: 1px solid {hairline};
    border-radius: {RADIUS['lg']}px;
    margin-top: 8px;
    padding: 36px 14px 14px 14px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: padding;
    subcontrol-position: top left;
    top: 10px;
    left: 14px;
    padding: 0;
    color: {p.text_primary};
    background: transparent;
}}

/* Radios & unconfirmed-upload mode options: clean text + ring indicator, no full-width bars */
QCheckBox#modeOptionCheck, QRadioButton#modeOptionCheck,
QRadioButton#modeOptionCheck:checked, QCheckBox#modeOptionCheck:checked {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 3px 2px;
    color: {p.text_primary};
    font-weight: 500;
    spacing: 8px;
}}
QCheckBox#modeOptionCheck:checked, QRadioButton#modeOptionCheck:checked {{
    color: {p.text_primary};
    font-weight: 600;
}}
QCheckBox#modeOptionCheck:hover, QRadioButton#modeOptionCheck:hover {{
    background: transparent;
    border: none;
    color: {p.accent_on_surface};
}}

/* Data views & chrome hairlines */
QTreeView, QTreeWidget, QTableWidget, QListWidget {{ border-color: {hairline}; }}
QHeaderView::section {{ border-bottom: 1px solid {hairline}; }}
QStatusBar {{ border-top: 1px solid {hairline}; }}
QToolTip {{ border: 1px solid {hairline}; }}

/* Sidebar containers inherit sidebarFrame's background (no white blocks) */
QWidget#sidebarBrandBox, QWidget#sidebarFooter, QWidget#navList,
NavList#navList {{
    background-color: transparent;
}}

/* Embedded preview panes: remove double white card framing */
QFrame#surfaceCard[embedded="true"] {{
    background-color: transparent;
    border: none;
}}

/* Message-management categories moved into a sidebar flyout */
QFrame#mmCategoryFlyout {{
    background-color: {p.bg_surface};
    border: 1px solid {mix(p.bg_surface, p.text_primary, 0.14)};
    border-radius: 12px;
}}
QLabel#mmFlyoutTitle {{
    color: {p.text_muted};
    font-size: {TYPE['micro']}px;
    font-weight: 600;
    background: transparent;
    border: none;
    padding: 2px 8px 4px 8px;
}}
QFrame#mmCategoryFlyout QPushButton#segmentedButton {{
    text-align: left;
    padding: 0 12px;
    min-height: 32px;
    max-height: 32px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
    color: {p.text_secondary};
    font-size: {TYPE['body']}px;
    font-weight: 500;
}}
QFrame#mmCategoryFlyout QPushButton#segmentedButton:hover {{
    background-color: {btn_hover};
    color: {p.text_primary};
}}
QFrame#mmCategoryFlyout QPushButton#segmentedButton:checked,
QFrame#mmCategoryFlyout QPushButton#segmentedButton[active="true"] {{
    background-color: {p.accent_soft};
    color: {p.accent_on_surface};
    font-weight: 600;
    border: none;
}}

/* Dense Step-1 scan controls */
QPushButton#primaryButton[denseScan="true"], QPushButton#secondaryButton[denseScan="true"] {{
    padding-left: 10px;
    padding-right: 10px;
    min-height: 28px;
    max-height: 28px;
}}
"""


def build_stylesheet(palette: Palette | str = THEME) -> str:
    """Generate the complete Qt stylesheet for the given palette."""
    if isinstance(palette, str):
        palette = LIGHT_PALETTE if palette.lower() == "light" else DARK_PALETTE
    assets = stylesheet_assets(palette)
    return "".join(
        (
            _base(palette),
            _typography(palette),
            _surfaces(palette),
            _sidebar(palette),
            _buttons(palette),
            _inputs(palette, assets),
            _date_picker(palette, assets),
            _views(palette, assets),
            _feedback(palette),
            _chrome(palette),
            _semantics(palette),
            _polish_v262(palette, assets),
            _polish_v263(palette, assets),
            _polish_modern_v2564(palette, assets),
        )
    )


# --------------------------------------------------------------------------
# Status mapping
# --------------------------------------------------------------------------
_DANGER_KEYS = {
    "FAILED", "CORRUPT", "DANGER", "ERROR", "失败", "损坏的上传记录", "停止/失败",
}
_WARNING_KEYS = {
    "PARTIAL", "DEFERRED", "UNKNOWN", "INTERRUPTED", "NEEDS_REVIEW",
    "PREPARED", "SUBMITTED", "WARNING",
    "部分完成", "暂缓", "待核对", "已中断", "待确认 / 尚未完成发送",
    "已提交 / 等待确认", "未确认 / 禁止自动重试", "Telegram 已确认 / 本地断点待修复",
}
_ACTIVE_KEYS = {"RUNNING", "PREPARING", "INFO", "上传中", "准备中", "待上传"}
_MUTED_KEYS = {"SKIPPED", "MUTED", "已跳过"}
_PENDING_KEYS = {"PENDING", "等待中", "等待验证"}
_SUCCESS_KEYS = {"COMPLETED", "CONFIRMED", "SUCCESS", "已完成", "成功"}


def status_tone(status: str) -> str:
    """Classify a status label into ``success`` / ``warning`` / ``danger`` / ``active`` / ``muted`` / ``pending``."""
    key = str(status or "").strip()
    if key.endswith(" · 已排除"):
        base = key[: -len(" · 已排除")].strip()
        if base == "待上传":
            return "muted"
        key = base
    upper = key.upper()
    if upper in _SUCCESS_KEYS or key in _SUCCESS_KEYS:
        return "success"
    if upper in _DANGER_KEYS or key in _DANGER_KEYS:
        return "danger"
    if upper in _WARNING_KEYS or key in _WARNING_KEYS or key.startswith("冷却中"):
        return "warning"
    if upper in _ACTIVE_KEYS or key in _ACTIVE_KEYS:
        return "active"
    if upper in _MUTED_KEYS or key in _MUTED_KEYS:
        return "muted"
    if upper in _PENDING_KEYS or key in _PENDING_KEYS:
        return "pending"
    return "pending"


def status_color(status: str, palette: Palette | None = None) -> str:
    """Return a readable foreground colour token for a status key or label."""
    tokens = palette or THEME
    return {
        "success": tokens.success_text,
        "danger": tokens.danger_text,
        "warning": tokens.warning_text,
        "active": tokens.accent_on_surface,
        "muted": tokens.text_muted,
        "pending": tokens.text_secondary,
    }[status_tone(status)]


def install_wheel_guard(application):
    """Ignore wheel events on option controls so scrolling never changes settings.

    Wheel events are marked ignored so the enclosing scroll area can still
    scroll; only focused dropdown popups keep their own wheel scrolling.
    """
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox

    guard = getattr(application, "_tdlib_wheel_guard", None)
    if guard is not None:
        return guard

    class _WheelGuard(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Wheel:
                if isinstance(obj, QComboBox):
                    view = obj.view()
                    if view is None or not view.isVisible():
                        event.ignore()
                        return True
                elif isinstance(obj, QAbstractSpinBox):
                    event.ignore()
                    return True
            return super().eventFilter(obj, event)

    guard = _WheelGuard(application)
    application._tdlib_wheel_guard = guard
    application.installEventFilter(guard)
    return guard


def initialize_theme(application, preferences):
    """Restore theme tokens before creating widgets or generating icons."""
    set_theme_mode(preferences.theme_mode)
    application.setStyle("Fusion")
    apply_theme(application)
    _apply_base_font(application)
    install_wheel_guard(application)


def apply_theme(application):
    from PySide6.QtGui import QColor, QPalette

    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: THEME.bg_base,
        QPalette.ColorRole.WindowText: THEME.text_secondary,
        QPalette.ColorRole.Base: THEME.bg_input,
        QPalette.ColorRole.AlternateBase: THEME.bg_alt_row,
        QPalette.ColorRole.Text: THEME.text_primary,
        QPalette.ColorRole.Button: THEME.bg_card,
        QPalette.ColorRole.ButtonText: THEME.text_primary,
        QPalette.ColorRole.Highlight: THEME.bg_selection,
        QPalette.ColorRole.HighlightedText: THEME.text_selection,
        QPalette.ColorRole.PlaceholderText: THEME.text_muted,
        QPalette.ColorRole.Link: THEME.accent_on_surface,
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(THEME.text_dim))
    application.setPalette(palette)
    application.setStyleSheet(build_stylesheet(THEME))


def _apply_base_font(application) -> None:
    """Normalise the platform UI font so all desktop targets share one scale."""
    from PySide6.QtGui import QFont

    font = QFont()
    font.setPixelSize(TYPE["body"])
    application.setFont(font)


def __getattr__(name: str):
    """Lazily expose the historic ``APP_STYLE`` constant.

    Building the stylesheet writes glyph assets to disk, so it must not happen
    at import time -- Qt may not have a GUI application yet.
    """
    if name == "APP_STYLE":
        return build_stylesheet()
    raise AttributeError(name)


__all__ = [
    "APP_STYLE",
    "CONTROL_HEIGHT",
    "DARK_PALETTE",
    "DynamicTheme",
    "FONT_FAMILY",
    "FONT_MONO",
    "LIGHT_PALETTE",
    "Palette",
    "RADIUS",
    "SPACE",
    "THEME",
    "TYPE",
    "build_stylesheet",
    "get_current_theme_mode",
    "hex_to_rgb",
    "initialize_theme",
    "mix",
    "rgba",
    "set_theme_mode",
    "status_color",
    "status_tone",
    "toggle_theme",
]
