# -*- coding: utf-8 -*-
"""Custom-painted interface primitives.

Qt stylesheets cannot express everything the design system needs -- rounded
progress rails, status dots, a sliding navigation indicator, empty-state
illustrations.  These widgets paint themselves so the result stays crisp at any
device pixel ratio and re-colours itself from :data:`theme.THEME` on repaint,
which removes most of the manual theme-refresh plumbing.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..icons import get_app_icon_pixmap, get_svg_pixmap
from ..theme import FONT_MONO, RADIUS, SPACE, THEME, TYPE

#: Tone name -> palette attribute holding the readable foreground colour.
_TONE_TEXT = {
    "accent": "accent_on_surface",
    "success": "success_text",
    "warning": "warning_text",
    "danger": "danger_text",
    "info": "info_text",
    "neutral": "text_muted",
}
_TONE_BG = {
    "accent": "accent_soft",
    "success": "success_bg",
    "warning": "warning_bg",
    "danger": "danger_bg",
    "info": "info_bg",
    "neutral": "bg_surface",
}
_TONE_SOLID = {
    "accent": "accent",
    "success": "success",
    "warning": "warning",
    "danger": "danger",
    "info": "info",
    "neutral": "text_muted",
}


def tone_text(tone: str) -> str:
    return getattr(THEME, _TONE_TEXT.get(tone, "text_muted"))


def tone_bg(tone: str) -> str:
    return getattr(THEME, _TONE_BG.get(tone, "bg_surface"))


def tone_solid(tone: str) -> str:
    return getattr(THEME, _TONE_SOLID.get(tone, "text_muted"))


def _mono_font(pixel_size: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamily(FONT_MONO.split(",")[0].strip().strip('"'))
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    return font


def _text_width(font: QFont, text: str) -> int:
    from PySide6.QtGui import QFontMetrics

    return QFontMetrics(font).horizontalAdvance(text)


# --------------------------------------------------------------------------
# Brand
# --------------------------------------------------------------------------
class BrandMark(QWidget):
    """The packaged application icon, drawn at the widget's device pixel ratio."""

    def __init__(self, size: int = 32, parent=None):
        super().__init__(parent)
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        try:
            pixmap = get_app_icon_pixmap(self._size)
            if pixmap.isNull():
                return
            painter.drawPixmap(QRectF(self.rect()), pixmap, QRectF(pixmap.rect()))
        finally:
            painter.end()


# --------------------------------------------------------------------------
# Small indicators
# --------------------------------------------------------------------------
class StatusDot(QWidget):
    """A status dot with a soft halo, so state never relies on colour alone."""

    def __init__(self, tone: str = "neutral", size: int = 10, parent=None):
        super().__init__(parent)
        self._tone = tone
        self._size = int(size)
        self.setFixedSize(self._size + 4, self._size + 4)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_tone(self, tone: str):
        if tone != self._tone:
            self._tone = tone
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = QColor(tone_solid(self._tone))
        centre = self.rect().center()
        radius = self._size / 2.0
        halo = QColor(colour)
        halo.setAlpha(56)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(centre, radius + 2.0, radius + 2.0)
        painter.setBrush(colour)
        painter.drawEllipse(centre, radius - 1.0, radius - 1.0)
        painter.end()


class StatusPill(QWidget):
    """Tinted pill carrying a status dot and a label."""

    def __init__(self, text: str = "", tone: str = "neutral", parent=None):
        super().__init__(parent)
        self._text = str(text)
        self._tone = tone
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_status(self, text: str, tone: str = "neutral"):
        self._text = str(text)
        self._tone = tone
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        font = QFont()
        font.setPixelSize(TYPE["micro"])
        font.setBold(True)
        width = 26 + _text_width(font, self._text)
        return QSize(width, 20)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        background = QColor(tone_bg(self._tone))
        border = QColor(tone_solid(self._tone))
        border.setAlpha(80)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 9.5, 9.5)

        dot = QColor(tone_solid(self._tone))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QRectF(rect.left() + 8, rect.center().y() - 3, 6, 6))

        font = QFont()
        font.setPixelSize(TYPE["micro"])
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(tone_text(self._tone)))
        painter.drawText(
            QRectF(rect.left() + 20, rect.top(), rect.width() - 28, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )
        painter.end()


# --------------------------------------------------------------------------
# Progress
# --------------------------------------------------------------------------
class ProgressRail(QProgressBar):
    """A thin rounded progress rail.

    Keeps the full ``QProgressBar`` API (``setRange``, ``value``, ``maximum``)
    so existing callers and tests are unaffected.
    """

    def __init__(self, parent=None, *, thickness: int = 6, tone: str = "accent"):
        super().__init__(parent)
        self._tone = tone
        self._thickness = int(thickness)
        self.setTextVisible(False)
        self.setMinimumHeight(self._thickness)
        self.setMaximumHeight(self._thickness)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_tone(self, tone: str):
        if tone != self._tone:
            self._tone = tone
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        radius = rect.height() / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(THEME.bg_inset))
        painter.drawRoundedRect(rect, radius, radius)

        span = self.maximum() - self.minimum()
        if span <= 0:
            painter.end()
            return
        ratio = max(0.0, min(1.0, (self.value() - self.minimum()) / span))
        if ratio <= 0.0:
            painter.end()
            return
        fill = QRectF(rect.left(), rect.top(), max(rect.height(), rect.width() * ratio), rect.height())
        painter.setBrush(QColor(tone_solid(self._tone)))
        painter.drawRoundedRect(fill, radius, radius)
        painter.end()


# --------------------------------------------------------------------------
# Structure
# --------------------------------------------------------------------------
class Hairline(QFrame):
    """1px separator; ``vertical=True`` draws a column divider."""

    def __init__(self, parent=None, *, vertical: bool = False):
        super().__init__(parent)
        self.setObjectName("vHairline" if vertical else "hairline")
        self.setFrameShape(QFrame.Shape.NoFrame)
        if vertical:
            self.setFixedWidth(1)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        else:
            self.setFixedHeight(1)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class Panel(QFrame):
    """A titled surface with a header row and a body layout.

    ``Panel`` replaces ad-hoc card nesting: a page holds panels, a panel holds
    rows and hairlines, and nothing sits inside another card.
    """

    def __init__(self, title: str = "", parent=None, *, object_name: str = "surfaceCard",
                 padding: tuple[int, int, int, int] | None = None):
        super().__init__(parent)
        self.setObjectName(object_name)
        outer = QVBoxLayout(self)
        pad = padding if padding is not None else (SPACE["md"], SPACE["md"], SPACE["md"], SPACE["md"])
        outer.setContentsMargins(*pad)
        outer.setSpacing(SPACE["sm"])

        self.header = QHBoxLayout()
        self.header.setContentsMargins(0, 0, 0, 0)
        self.header.setSpacing(SPACE["xs"])
        self.title_label = QLabel(title)
        self.title_label.setObjectName("sectionTitle")
        self.header.addWidget(self.title_label)
        self.header.addStretch(1)
        if title:
            outer.addLayout(self.header)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(SPACE["sm"])
        outer.addLayout(self.body)

    def set_title(self, text: str):
        self.title_label.setText(text)

    def add_header_widget(self, widget: QWidget):
        self.header.addWidget(widget)


class PageHeader(QWidget):
    """Shared page chrome: eyebrow, title, description and right-aligned actions."""

    def __init__(self, eyebrow: str, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE["md"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        if eyebrow:
            self.eyebrow = QLabel(eyebrow)
            self.eyebrow.setObjectName("pageEyebrow")
            text_column.addWidget(self.eyebrow)
        else:
            self.eyebrow = None
        self.title = QLabel(title)
        self.title.setObjectName("pageTitle")
        text_column.addWidget(self.title)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("pageSubtitle")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        text_column.addWidget(self.subtitle)
        layout.addLayout(text_column, 1)

        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(SPACE["xs"])
        self.actions.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self.actions)

    def set_subtitle(self, text: str):
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))


class MetricTile(QFrame):
    """A single readout: quiet label above a tabular figure."""

    def __init__(self, label: str, value: str = "—", parent=None, *, tone: str = ""):
        super().__init__(parent)
        self.setObjectName("metricChip")
        self._tone = tone
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
        layout.setSpacing(2)
        self.label = QLabel(label)
        self.label.setObjectName("metricChipLabel")
        self.value = QLabel(value)
        self.value.setObjectName("metricChipValue")
        layout.addWidget(self.label)
        layout.addWidget(self.value)

    def set_value(self, text: str, tone: str | None = None):
        self.value.setText(str(text))
        if tone is not None:
            self._tone = tone
        self.value.setStyleSheet(
            f"color: {tone_text(self._tone)};" if self._tone else ""
        )


class EmptyState(QWidget):
    """Empty-state block: glyph, headline, one line of guidance, optional action."""

    def __init__(self, icon: str = "info", title: str = "", hint: str = "",
                 action_text: str = "", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["lg"], SPACE["2xl"], SPACE["lg"], SPACE["2xl"])
        layout.setSpacing(SPACE["xs"])
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_name = icon
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_size = 34
        self._render_icon()
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("valueLabel")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("mutedLabel")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setMaximumWidth(360)
        layout.addWidget(self.hint_label)

        self.action_button = None
        if action_text:
            row = QHBoxLayout()
            row.setContentsMargins(0, SPACE["xs"], 0, 0)
            row.addStretch(1)
            self.action_button = QPushButton(action_text)
            self.action_button.setObjectName("secondaryButton")
            row.addWidget(self.action_button)
            row.addStretch(1)
            layout.addLayout(row)

    def _render_icon(self):
        self.icon_label.setPixmap(
            get_svg_pixmap(self.icon_name, color=THEME.text_dim, size=self._icon_size, stroke_width=1.6)
        )

    def set_text(self, title: str, hint: str = ""):
        self.title_label.setText(title)
        self.hint_label.setText(hint)
        self.hint_label.setVisible(bool(hint))

    def refresh_theme(self):
        self._render_icon()


class ElidedLabel(QLabel):
    """A label that elides in the middle instead of forcing the layout wider.

    Long file system paths are the main offender; eliding the middle keeps both
    the drive root and the file name readable.
    """

    def __init__(self, text: str = "", parent=None, *, mode=Qt.TextElideMode.ElideMiddle):
        super().__init__(text, parent)
        self._mode = mode
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str):
        self._full_text = str(text)
        super().setText(text)
        self.setToolTip(self._full_text)
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._full_text

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(48, hint.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            metrics = self.fontMetrics()
            available = max(24, self.width() - 2)
            elided = metrics.elidedText(self._full_text, self._mode, available)
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(self.rect(), int(self.alignment()) | Qt.AlignmentFlag.AlignVCenter, elided)
        finally:
            painter.end()


class GlyphLabel(QLabel):
    """A label that renders a glyph and re-tints itself on theme change."""

    def __init__(self, name: str = "info", size: int = 18, tone: str = "", parent=None,
                 *, stroke_width: float = 2.0):
        super().__init__(parent)
        self.glyph = name
        self.glyph_size = int(size)
        self.tone = tone
        self.stroke_width = stroke_width
        self.setFixedSize(self.glyph_size + 2, self.glyph_size + 2)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.refresh_theme()

    def set_glyph(self, name: str, tone: str | None = None):
        self.glyph = name
        if tone is not None:
            self.tone = tone
        self.refresh_theme()

    def refresh_theme(self):
        colour = tone_text(self.tone) if self.tone else THEME.text_muted
        self.setPixmap(get_svg_pixmap(self.glyph, color=colour, size=self.glyph_size,
                                      stroke_width=self.stroke_width))


# --------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------
class NavItem(QAbstractButton):
    """One sidebar row: glyph, label, optional count badge and an active rail."""

    def __init__(self, label: str, icon_name: str, parent=None):
        super().__init__(parent)
        self.label_text = label
        self.icon_name = icon_name
        self._count = 0
        self._tone = "accent"
        self._collapsed = False
        self._hover = False
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(label)
        self.setMouseTracking(True)
        self._row_height = 36

    # -- state ---------------------------------------------------------
    def set_badge(self, count: int, tone: str = "accent"):
        count = max(0, int(count))
        if count == self._count and tone == self._tone:
            return
        self._count = count
        self._tone = tone
        self.update()

    def set_collapsed(self, collapsed: bool):
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:
        if self._collapsed:
            return QSize(44, self._row_height)
        font = QFont()
        font.setPixelSize(TYPE["body"])
        width = 12 + 18 + 10 + _text_width(font, self.label_text) + 12 + 34
        return QSize(max(width, 168), self._row_height)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    # -- painting ------------------------------------------------------
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        checked = self.isChecked()
        hovered = self._hover and self.isEnabled()

        if checked or hovered:
            background = QColor(THEME.accent_soft if checked else THEME.bg_card_hover)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(background)
            painter.drawRoundedRect(rect.adjusted(0, 1, 0, -1), RADIUS["md"], RADIUS["md"])

        if checked:
            rail = QRectF(rect.left() + 1, rect.center().y() - 9, 3, 18)
            painter.setBrush(QColor(THEME.accent))
            painter.drawRoundedRect(rail, 1.5, 1.5)

        if self.hasFocus():
            # Keep a visible focus indicator for keyboard users without letting
            # it dominate the row after a mouse click.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QColor(THEME.border_focus)
            pen.setAlpha(105)
            painter.setPen(QPen(pen, 1.25))
            painter.drawRoundedRect(rect.adjusted(1.5, 2.5, -1.5, -2.5), RADIUS["md"], RADIUS["md"])

        icon_colour = THEME.text_primary if checked else (THEME.text_secondary if hovered else THEME.text_muted)
        icon_size = 18
        if self._collapsed:
            icon_x = rect.center().x() - icon_size / 2.0
        else:
            icon_x = rect.left() + 13
        icon_rect = QRectF(icon_x, rect.center().y() - icon_size / 2.0, icon_size, icon_size)
        icon_pixmap = get_svg_pixmap(self.icon_name, color=icon_colour, size=icon_size)
        painter.drawPixmap(icon_rect, icon_pixmap, QRectF(icon_pixmap.rect()))

        font = QFont()
        font.setPixelSize(TYPE["body"])
        font.setBold(checked)
        painter.setFont(font)
        if not self._collapsed:
            painter.setPen(QColor(THEME.text_primary if checked else (THEME.text_secondary if hovered else THEME.text_muted)))
            text_rect = QRectF(icon_rect.right() + 10, rect.top(), rect.width() - icon_rect.width() - 46, rect.height())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.label_text)

        if self._count > 0:
            self._paint_badge(painter, rect, checked)
        painter.end()

    def _paint_badge(self, painter: QPainter, rect: QRectF, checked: bool):
        text = "99+" if self._count > 99 else str(self._count)
        font = QFont()
        font.setPixelSize(TYPE["micro"])
        font.setBold(True)
        painter.setFont(font)
        if self._collapsed:
            dot = QRectF(rect.center().x() + 7, rect.top() + 7, 7, 7)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tone_solid(self._tone)))
            painter.drawEllipse(dot)
            return
        width = max(20, _text_width(font, text) + 12)
        pill = QRectF(rect.right() - width - 8, rect.center().y() - 9, width, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._tone in {"danger", "warning"}:
            painter.setBrush(QColor(tone_solid(self._tone)))
            painter.setPen(QColor(THEME.accent_text if self._tone == "warning" else "#ffffff"))
        else:
            painter.setBrush(QColor(THEME.accent_soft if not checked else THEME.bg_card))
            painter.setPen(QColor(THEME.accent_on_surface))
        painter.drawRoundedRect(pill, 9, 9)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)


class NavList(QWidget):
    """Sidebar navigation with group headings.

    Exposes the small ``QListWidget``-shaped surface the rest of the application
    already relies on (``currentRowChanged``, ``setCurrentRow``, ``currentRow``)
    so nothing downstream needs to change.
    """

    currentRowChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[NavItem] = []
        self._rows: dict[str, int] = {}
        self._current = -1
        self._collapsed = False
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(SPACE["xs"], 0, SPACE["xs"], 0)
        self._layout.setSpacing(2)
        self._group_labels: list[QLabel] = []

    def add_group(self, title: str):
        if title:
            label = QLabel(title)
            label.setObjectName("sidebarGroupLabel")
            self._layout.addSpacing(SPACE["xs"])
            self._layout.addWidget(label)
            self._group_labels.append(label)
        return self

    def add_item(self, key: str, label: str, icon_name: str) -> NavItem:
        item = NavItem(label, icon_name, self)
        row = len(self._items)
        self._items.append(item)
        self._rows[key] = row
        item.clicked.connect(lambda _checked=False, r=row: self.setCurrentRow(r))
        self._layout.addWidget(item)
        return item

    def add_stretch(self):
        self._layout.addStretch(1)

    # -- compatibility surface ----------------------------------------
    def count(self) -> int:
        return len(self._items)

    def currentRow(self) -> int:
        return self._current

    def setCurrentRow(self, row: int):
        row = int(row)
        if row < 0 or row >= len(self._items) or row == self._current:
            if 0 <= row < len(self._items):
                for index, item in enumerate(self._items):
                    item.setChecked(index == row)
            return
        self._current = row
        for index, item in enumerate(self._items):
            item.setChecked(index == row)
        self.currentRowChanged.emit(row)

    def row_for(self, key: str) -> int:
        return self._rows.get(key, -1)

    def item_at(self, row: int) -> NavItem | None:
        return self._items[row] if 0 <= row < len(self._items) else None

    def set_badge(self, key: str, count: int, tone: str = "accent"):
        row = self._rows.get(key)
        if row is None:
            return
        self._items[row].set_badge(count, tone)

    def set_collapsed(self, collapsed: bool):
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        for item in self._items:
            item.set_collapsed(collapsed)
        for label in self._group_labels:
            label.setVisible(not collapsed)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            step = 1 if event.key() == Qt.Key.Key_Down else -1
            if self._items:
                target = max(0, min(len(self._items) - 1, self._current + step))
                self.setCurrentRow(target)
            event.accept()
            return
        super().keyPressEvent(event)

    def refresh_theme(self):
        for item in self._items:
            item.update()


__all__ = [
    "BrandMark",
    "ElidedLabel",
    "EmptyState",
    "GlyphLabel",
    "Hairline",
    "MetricTile",
    "NavItem",
    "NavList",
    "PageHeader",
    "Panel",
    "ProgressRail",
    "StatusDot",
    "StatusPill",
    "tone_bg",
    "tone_solid",
    "tone_text",
]
