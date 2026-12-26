# -*- coding: utf-8 -*-
"""Themed date picker with a styled calendar popup.

The stock ``QDateEdit`` mixes native spinbox arrows and a system calendar
dialog into the toolbar, which clashes with the application's combobox-style
controls.  This widget keeps the same ``date()`` / ``setDate()`` /
``dateChanged`` API while rendering both the field and the calendar popup
with the active theme stylesheet.
"""

from __future__ import annotations

from PySide6.QtCore import QDate, QLocale, QPoint, QRegularExpression, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QRegularExpressionValidator, QTextCharFormat, QTransform
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..icons import get_svg_icon
from ..theme import THEME

_DATE_FORMAT = "yyyy-MM-dd"


class _CalendarPopup(QFrame):
    datePicked = Signal(QDate)

    def __init__(self, date: QDate, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("datePickerPopup")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(268)
        self._closing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        self.calendar = QCalendarWidget(self)
        self.calendar.setObjectName("datePickerCalendar")
        self.calendar.setSelectedDate(date)
        self.calendar.setGridVisible(False)
        self.calendar.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.calendar.setLocale(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
        self.calendar.setHorizontalHeaderFormat(
            QCalendarWidget.HorizontalHeaderFormat.SingleLetterDayNames
        )
        self.calendar.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader
        )
        self.calendar.setNavigationBarVisible(True)
        self.calendar.setMinimumDate(QDate(1900, 1, 1))
        self.calendar.setMaximumDate(QDate(2100, 12, 31))
        weekend_format = QTextCharFormat()
        weekend_format.setForeground(QColor(THEME.text_secondary))
        for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            self.calendar.setWeekdayTextFormat(day, weekend_format)
        right_icon = get_svg_icon(
            "chevron_right", 14, color=THEME.text_secondary, stroke_width=2.6
        )
        left_icon = QIcon(
            right_icon.pixmap(QSize(14, 14)).transformed(QTransform().scale(-1, 1))
        )
        for name, icon in (
            ("qt_calendar_prevmonth", left_icon),
            ("qt_calendar_nextmonth", right_icon),
        ):
            button = self.calendar.findChild(QToolButton, name)
            if button is not None:
                button.setIcon(icon)
                button.setIconSize(QSize(14, 14))
        self.calendar.clicked.connect(self._on_picked)
        self.calendar.activated.connect(self._on_picked)
        layout.addWidget(self.calendar)

        app = QApplication.instance()
        if app is not None and app.styleSheet():
            self.setStyleSheet(app.styleSheet())

    def _on_picked(self, date: QDate):
        if self._closing or not date.isValid():
            return
        self._closing = True
        self.datePicked.emit(date)
        self.close()


class DatePicker(QWidget):
    """A combobox-styled date field that pops up a themed calendar."""

    dateChanged = Signal(QDate)

    def __init__(self, date: QDate | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("datePicker")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._date = date if isinstance(date, QDate) and date.isValid() else QDate.currentDate()
        self._popup: _CalendarPopup | None = None
        self._updating = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.edit = QLineEdit(self._date.toString(_DATE_FORMAT), self)
        self.edit.setObjectName("datePickerEdit")
        self.edit.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.edit.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d{4}-\d{2}-\d{2}"), self.edit)
        )
        self.edit.editingFinished.connect(self._on_edit_finished)
        self.edit.installEventFilter(self)

        self.button = QToolButton(self)
        self.button.setObjectName("datePickerButton")
        self.button.setAutoRaise(True)
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setToolTip("选择日期")
        self.button.clicked.connect(self._toggle_popup)

        layout.addWidget(self.edit, 1)
        layout.addWidget(self.button)
        self.setFixedHeight(32)
        self.setMinimumWidth(136)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        text_width = self.edit.fontMetrics().horizontalAdvance("2026-11-23")
        return QSize(max(136, text_width + 44), 32)

    def showEvent(self, event):
        super().showEvent(event)
        self.updateGeometry()

    def date(self) -> QDate:
        return QDate(self._date)

    def setDate(self, date: QDate):
        if not isinstance(date, QDate) or not date.isValid():
            return
        changed = date != self._date
        self._date = QDate(date)
        self._updating = True
        try:
            self.edit.setText(self._date.toString(_DATE_FORMAT))
        finally:
            self._updating = False
        if changed:
            self.dateChanged.emit(self._date)

    def setAccessibleName(self, name: str):
        super().setAccessibleName(name)
        self.edit.setAccessibleName(name)
        self.button.setAccessibleName(f"{name}（打开日历）")

    def eventFilter(self, watched, event):
        if watched is self.edit and event.type() in (
            event.Type.FocusIn, event.Type.FocusOut
        ):
            focused = event.type() == event.Type.FocusIn
            self.setProperty("focused", "true" if focused else "false")
            self.style().unpolish(self)
            self.style().polish(self)
        if watched is self.edit and event.type() == event.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                step = 1 if key == Qt.Key.Key_Up else -1
                self.setDate(self._date.addDays(step))
                return True
            if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                step = 1 if key == Qt.Key.Key_PageUp else -1
                self.setDate(self._date.addMonths(step))
                return True
        return super().eventFilter(watched, event)

    def _on_edit_finished(self):
        if self._updating:
            return
        parsed = QDate.fromString(self.edit.text().strip(), _DATE_FORMAT)
        if parsed.isValid():
            self.setDate(parsed)
        else:
            self.edit.setText(self._date.toString(_DATE_FORMAT))

    def _toggle_popup(self):
        if self._popup is not None and self._popup.isVisible():
            self._popup.close()
            return
        popup = _CalendarPopup(self._date, self)
        popup.datePicked.connect(self._on_picked)
        popup.destroyed.connect(lambda: setattr(self, "_popup", None))
        self._popup = popup

        sizes = popup.sizeHint()
        pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        app = QApplication.instance()
        screen = app.screenAt(pos) if app is not None else None
        if screen is None and app is not None:
            screen = app.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if pos.y() + sizes.height() > area.bottom():
                pos = self.mapToGlobal(QPoint(0, -sizes.height() - 4))
            pos.setX(max(area.left(), min(pos.x(), area.right() - sizes.width())))
        popup.move(pos)
        popup.show()

    def _on_picked(self, date: QDate):
        self.setDate(date)

    def closeEvent(self, event):
        if self._popup is not None:
            self._popup.close()
        super().closeEvent(event)


__all__ = ["DatePicker"]
