# -*- coding: utf-8 -*-
"""Custom-painted interface primitives.

Qt stylesheets cannot express everything the design system needs -- rounded
progress rails, status dots, a sliding navigation indicator, empty-state
illustrations.  These widgets paint themselves so the result stays crisp at any
device pixel ratio and re-colours itself from :data:`theme.THEME` on repaint,
which removes most of the manual theme-refresh plumbing.
"""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QSpinBox,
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
    "accent": "accent_on_surface",
    "success": "success_text",
    "warning": "warning_text",
    "danger": "danger_text",
    "info": "info_text",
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
            pixmap = get_app_icon_pixmap(self._size, dpr=self.devicePixelRatioF())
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
        self.setAccessibleName(self._text)
        self._tone = tone
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_status(self, text: str, tone: str = "neutral"):
        if (str(text), tone) == (self._text, self._tone):
            return
        self._text = str(text)
        self.setAccessibleName(self._text)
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
        outer.addLayout(self.body, 1)

    def set_title(self, text: str):
        self.title_label.setText(text)

    def add_header_widget(self, widget: QWidget):
        self.header.addWidget(widget)


class PageHeader(QWidget):
    """Shared page title with an accessible section name and optional actions."""

    def __init__(self, eyebrow: str, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE["md"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(3)
        self.setAccessibleDescription(eyebrow)
        self.eyebrow = QLabel(str(eyebrow or ""), self)
        self.eyebrow.setObjectName("pageEyebrow")
        self.eyebrow.setVisible(bool(eyebrow))
        text_column.addWidget(self.eyebrow)
        self.title = QLabel(title, self)
        self.title.setObjectName("pageTitle")
        text_column.addWidget(self.title)
        self.subtitle = QLabel(subtitle, self)
        self.subtitle.setObjectName("pageSubtitle")
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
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
    """A single readout: quiet label above a tabular figure, or an inline chip."""

    def __init__(self, label: str, value: str = "—", parent=None, *, tone: str = "",
                 compact: bool = False):
        super().__init__(parent)
        self.compact = bool(compact)
        self.setObjectName("inlineMetric" if self.compact else "metricChip")
        if self.compact:
            layout = QHBoxLayout(self)
            layout.setContentsMargins(SPACE["xs"], 0, SPACE["xs"], 0)
            layout.setSpacing(5)
            label_name, value_name = "inlineMetricLabel", "inlineMetricValue"
            self.setFixedHeight(24)
            self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        else:
            layout = QVBoxLayout(self)
            layout.setContentsMargins(SPACE["sm"], SPACE["xs"], SPACE["sm"], SPACE["xs"])
            layout.setSpacing(2)
            label_name, value_name = "metricChipLabel", "metricChipValue"
        self.label = QLabel(label)
        self.label.setObjectName(label_name)
        self.value = QLabel(value)
        self.value.setObjectName(value_name)
        self.value.setProperty("tone", tone)
        layout.addWidget(self.label)
        layout.addWidget(self.value)

    def set_value(self, text: str, tone: str | None = None):
        self.value.setText(str(text))
        if tone is not None and tone != self.value.property("tone"):
            self.value.setProperty("tone", tone)
            self.value.style().unpolish(self.value)
            self.value.style().polish(self.value)


class EmptyState(QWidget):
    """Empty-state block: glyph, headline, one line of guidance, optional action."""

    def __init__(self, icon: str = "info", title: str = "", hint: str = "",
                 action_text: str = "", parent=None, *, compact: bool = False):
        super().__init__(parent)
        self.compact = bool(compact)
        if self.compact:
            self.setObjectName("emptyStateCompact")
            layout = QHBoxLayout(self)
            layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
            layout.setSpacing(SPACE["sm"])
            self.setFixedHeight(64)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            text_column = QVBoxLayout()
            text_column.setContentsMargins(0, 0, 0, 0)
            text_column.setSpacing(2)
        else:
            layout = QVBoxLayout(self)
            layout.setContentsMargins(SPACE["xs"], SPACE["sm"], SPACE["xs"], SPACE["sm"])
            layout.setSpacing(SPACE["xs"])
            layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            text_column = layout

        self.icon_name = icon
        icon_size = 14 if self.compact else 16
        icon_box = 24 if self.compact else 30
        self.icon_label = GlyphLabel(icon, icon_size, tone="accent", stroke_width=1.7)
        self.icon_label.setFixedSize(icon_box, icon_box)
        self.icon_label.setObjectName("emptyIcon")
        if self.compact:
            self.icon_label.setProperty("compact", "true")
        layout.addWidget(self.icon_label,
                         alignment=Qt.AlignmentFlag.AlignVCenter if self.compact
                         else Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("sectionTitle" if self.compact else "valueLabel")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignLeft if self.compact
                                      else Qt.AlignmentFlag.AlignCenter)
        text_column.addWidget(self.title_label)

        self.hint_label = QLabel(self)
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setObjectName("mutedLabel")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignLeft if self.compact
                                     else Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        self.hint_label.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        view = QAction("查看全文", self.hint_label)
        view.triggered.connect(lambda: show_text_details(self, "状态详情", self._hint))
        copy = QAction("复制全文", self.hint_label)
        copy.triggered.connect(lambda: QApplication.clipboard().setText(self._hint))
        self.hint_label.addActions([view, copy])
        self._hint = ""
        self.setAccessibleName(title)
        self.set_text(title, hint)
        text_column.addWidget(self.hint_label)
        if self.compact:
            layout.addLayout(text_column, 1)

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

    def set_text(self, title: str, hint: str = ""):
        if title != self.title_label.text():
            self.title_label.setText(title)
            self.setAccessibleName(title)
        if self._hint != hint:
            self._hint = hint
            self.hint_label.setText(hint if len(hint) <= 144 else f"{hint[:140]}…")
            self.hint_label.setAccessibleName(hint)
        self.hint_label.setVisible(bool(hint))

    def refresh_theme(self):
        self.icon_label.refresh_theme()


def show_text_details(parent: QWidget, title: str, text: str):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(540, 300)
    layout = QVBoxLayout(dialog)
    contents = QPlainTextEdit(text, dialog)
    contents.setReadOnly(True)
    contents.setAccessibleName(title)
    layout.addWidget(contents)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    copy = buttons.addButton("复制全文", QDialogButtonBox.ButtonRole.ActionRole)
    copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()


class ElidedLabel(QLabel):
    """A label that elides in the middle instead of forcing the layout wider.

    Long file system paths are the main offender; eliding the middle keeps both
    the drive root and the file name readable.
    """

    def __init__(self, text: str = "", parent=None, *, mode=Qt.TextElideMode.ElideMiddle):
        super().__init__(parent)
        self._mode = mode
        self._full_text = ""
        self._display_text = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str):
        text = str(text)
        if text == self._full_text:
            return
        self._full_text = text
        self._display_text = " ".join(text.splitlines())
        self.setAccessibleName(text)
        preview = text if len(text) <= 480 else text[:480] + "…"
        self.setToolTip(f"<p>{escape(preview)}</p>" if preview else "")
        self.update()

    def contextMenuEvent(self, event):
        if not self._full_text:
            return
        menu = QMenu(self)
        menu.addAction("查看全文", lambda: show_text_details(self, "状态详情", self._full_text))
        menu.addAction("复制全文", lambda: QApplication.clipboard().setText(self._full_text))
        menu.exec(event.globalPos())

    def text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._display_text), self.fontMetrics().height() + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(48, self.sizeHint().height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            rect = self.contentsRect()
            painter.setFont(self.font())
            elided = self.fontMetrics().elidedText(self._display_text, self._mode, rect.width())
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(rect, self.alignment() | Qt.AlignmentFlag.AlignVCenter, elided)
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
        tone = self.tone if tone is None else tone
        if (name, tone) != (self.glyph, self.tone):
            self.glyph, self.tone = name, tone
            self.refresh_theme()

    def refresh_theme(self):
        colour = tone_text(self.tone) if self.tone else THEME.text_muted
        self.setPixmap(get_svg_pixmap(self.glyph, color=colour, size=self.glyph_size,
                                      stroke_width=self.stroke_width, dpr=self.devicePixelRatioF()))

    def event(self, event):
        handled = super().event(event)
        if event.type() in (QEvent.Type.Show, QEvent.Type.DevicePixelRatioChange):
            self.refresh_theme()
        return handled


# --------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------
class NavItem(QAbstractButton):
    """One sidebar row: glyph, label, optional count badge and an active rail."""

    def __init__(self, label: str, icon_name: str, parent=None):
        super().__init__(parent)
        self.label_text = label
        self.icon_name = icon_name
        self._count: int | None = 0
        self._badge_set = False
        self._tone = "accent"
        self._collapsed = False
        self._hover = False
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setText(label)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setMouseTracking(True)
        self._row_height = 40
        self._compact_height = 52

    # -- state ---------------------------------------------------------
    def set_badge(self, count: int | None, tone: str = "accent"):
        count = None if count is None else max(0, int(count))
        if self._badge_set and (count, tone) == (self._count, self._tone):
            return
        self._badge_set = True
        self._count = count
        self._tone = tone
        description = "数量未知，打开页面重试读取" if count is None else f"{count} 条记录"
        self.setAccessibleDescription(description)
        self.setToolTip(f"{self.label_text} · {description}")
        self.update()

    def set_collapsed(self, collapsed: bool):
        collapsed = bool(collapsed)
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.updateGeometry()
            self.update()

    def shows_label(self) -> bool:
        """Both the wide sidebar and the Telegram-style narrow rail show text."""
        return True

    def compact_label_font(self) -> QFont:
        font = QFont()
        font.setPixelSize(11)
        font.setBold(self.isChecked())
        return font

    def sizeHint(self) -> QSize:
        if self._collapsed:
            return QSize(64, self._compact_height)
        font = QFont()
        font.setPixelSize(TYPE["body-lg"])
        width = 12 + 17 + 9 + _text_width(font, self.label_text) + 12 + 32
        return QSize(max(width, 156), self._row_height)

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
            painter.setPen(Qt.PenStyle.NoPen)
            if checked:
                tint = QColor(THEME.accent)
                tint.setAlpha(48 if self._collapsed else 34)
                painter.setBrush(tint)
            else:
                painter.setBrush(QColor(THEME.bg_card_hover))
            margin = 2 if self._collapsed else 3
            radius = 10 if self._collapsed else 9
            painter.drawRoundedRect(rect.adjusted(margin, 1, -margin, -1), radius, radius)

        if self.hasFocus():
            # Keep a visible focus indicator for keyboard users without letting
            # it dominate the row after a mouse click.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen = QColor(THEME.border_focus)
            painter.setPen(QPen(pen, 1.25))
            painter.drawRoundedRect(rect.adjusted(1.5, 2.5, -1.5, -2.5), RADIUS["md"], RADIUS["md"])

        icon_colour = THEME.accent_on_surface if checked else (THEME.text_primary if hovered else THEME.text_muted)
        has_badge = self._badge_set and self._count != 0
        if self._collapsed:
            icon_size = 20
            icon_x = rect.center().x() - icon_size / 2.0
            icon_y = rect.top() + 6
        else:
            icon_size = 16
            icon_x = rect.left() + 14
            icon_y = rect.center().y() - icon_size / 2.0
        icon_rect = QRectF(icon_x, icon_y, icon_size, icon_size)
        icon_pixmap = get_svg_pixmap(self.icon_name, color=icon_colour, size=icon_size, dpr=self.devicePixelRatioF())
        painter.drawPixmap(icon_rect, icon_pixmap, QRectF(icon_pixmap.rect()))

        if self._collapsed:
            font = self.compact_label_font()
            painter.setFont(font)
            painter.setPen(QColor(icon_colour if (checked or hovered) else THEME.text_secondary))
            label_rect = self.compact_label_rect(rect)
            text = painter.fontMetrics().elidedText(self.label_text, Qt.TextElideMode.ElideRight, int(label_rect.width()))
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, text)
        else:
            font = QFont()
            font.setPixelSize(TYPE["body-lg"])
            font.setBold(checked)
            painter.setFont(font)
            painter.setPen(QColor(THEME.text_primary if checked else icon_colour))
            text_rect = QRectF(icon_rect.right() + 9, rect.top(), rect.width() - icon_rect.width() - 44, rect.height())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.label_text)

        if has_badge:
            self._paint_badge(painter, rect)
        painter.end()

    def compact_label_rect(self, rect: QRectF | None = None) -> QRectF:
        rect = QRectF(self.rect()) if rect is None else QRectF(rect)
        top = rect.top() + 28
        return QRectF(rect.left() + 2, top, rect.width() - 4, max(14.0, rect.height() - (top - rect.top()) - 3))

    def _compact_badge_pill(self, rect: QRectF, text: str, font: QFont) -> QRectF:
        width = max(15.0, _text_width(font, text) + 8)
        height = 15.0
        icon_right = rect.center().x() + 10
        right_edge = min(rect.right() - 4, icon_right + 15)
        return QRectF(right_edge - width, rect.top() + 4, width, height)

    def _paint_badge(self, painter: QPainter, rect: QRectF):
        count = self._count
        text = "?" if count is None else "99+" if count > 99 else str(count)
        tone = "warning" if count is None else self._tone
        if self._collapsed:
            font = QFont()
            font.setPixelSize(9)
            font.setBold(True)
            painter.setFont(font)
            pill = self._compact_badge_pill(rect, text, font)
            fill = THEME.danger if tone == "danger" else (THEME.warning if tone == "warning" else THEME.accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(pill, pill.height() / 2.0, pill.height() / 2.0)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
            return
        font = _mono_font(TYPE["micro"], bold=True)
        painter.setFont(font)
        width = max(20, _text_width(font, text) + 10)
        height = 18
        y = rect.center().y() - height / 2
        pill = QRectF(rect.right() - width - 5, y, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tone_bg(tone)))
        painter.drawRoundedRect(pill, height / 2, height / 2)
        painter.setPen(QColor(tone_text(tone)))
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
        self._group_spacers: list[QSpacerItem] = []

    def add_group(self, title: str):
        if title:
            label = QLabel(title)
            label.setObjectName("sidebarGroupLabel")
            spacer = QSpacerItem(0, SPACE["sm"], QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            self._group_spacers.append(spacer)
            self._layout.addItem(spacer)
            self._layout.addWidget(label)
            self._group_labels.append(label)
        return self

    def add_item(self, key: str, label: str, icon_name: str) -> NavItem:
        item = NavItem(label, icon_name, self)
        row = len(self._items)
        self._items.append(item)
        self._rows[key] = row
        item.clicked.connect(lambda _checked=False, r=row: self.setCurrentRow(r))
        item.installEventFilter(self)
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

    def set_badge(self, key: str, count: int | None, tone: str = "accent"):
        row = self._rows.get(key)
        if row is None:
            return
        self._items[row].set_badge(count, tone)

    def set_collapsed(self, collapsed: bool):
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        side = 4 if collapsed else SPACE["xs"]
        self._layout.setContentsMargins(side, 2 if collapsed else 0, side, 0)
        self._layout.setSpacing(1 if collapsed else 2)
        for item in self._items:
            item.set_collapsed(collapsed)
        for label in self._group_labels:
            label.setVisible(not collapsed)
        for spacer in self._group_spacers:
            spacer.changeSize(0, 6 if collapsed else SPACE["sm"], QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._layout.invalidate()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and watched in self._items:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                watched.click()
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End):
                row = self._items.index(watched)
                last = len(self._items) - 1
                target = {
                    Qt.Key.Key_Up: max(0, row - 1),
                    Qt.Key.Key_Down: min(last, row + 1),
                    Qt.Key.Key_Home: 0,
                    Qt.Key.Key_End: last,
                }[key]
                self._items[target].setFocus(Qt.FocusReason.OtherFocusReason)
                self.setCurrentRow(target)
                return True
        return super().eventFilter(watched, event)

    def refresh_theme(self):
        for item in self._items:
            item.update()


class RoundedSpinBox(QSpinBox):
    """SpinBox without steppers, self-painted to match QLineEdit / QComboBox."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setFrame(False)
        self.setMinimumHeight(30)
        editor = self.lineEdit()
        editor.setStyleSheet(
            "background: transparent; border: none; padding: 6px 10px;"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.isEnabled():
            bg = THEME.bg_surface if not self.hasFocus() else THEME.bg_input
            border = THEME.accent if self.hasFocus() else THEME.border_subtle
            if self.underMouse() and not self.hasFocus():
                border = THEME.border_hover
        else:
            bg = THEME.bg_surface
            border = THEME.border_subtle
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, RADIUS["md"], RADIUS["md"])
        painter.setPen(QPen(QColor(border), 1))
        painter.drawRoundedRect(rect, RADIUS["md"], RADIUS["md"])
        painter.end()
        super().paintEvent(event)


__all__ = [
    "RoundedSpinBox",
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
