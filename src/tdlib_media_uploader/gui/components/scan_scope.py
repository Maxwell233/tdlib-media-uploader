# -*- coding: utf-8 -*-
"""Compact, shared scan-scope bar for directory and title history reads."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QWidget,
)

from ...telegram.scan_scope import (
    ALL_MODE, COUNT_MODE, DEFAULT_SCAN_COUNT, GROUP_UNIT, MESSAGE_UNIT,
    SCAN_MODES, SCAN_UNITS, TIME_MODE, ScanScope, day_end_ts, day_start_ts,
)
from ..theme import SPACE
from .date_picker import DatePicker
from .preset_limit_combo import PresetLimitCombo

_MAX_COUNT = 2000


def _date_to_ts(date: QDate, *, end: bool = False) -> int:
    if not date.isValid():
        return 0
    try:
        when = (
            datetime(date.year(), date.month(), date.day(), 23, 59, 59)
            if end else datetime(date.year(), date.month(), date.day(), 0, 0, 0)
        )
        return int(when.timestamp())
    except (OverflowError, OSError, ValueError):
        return 0


def _ts_to_date(ts: int) -> QDate:
    if not ts:
        return QDate.currentDate()
    try:
        when = datetime.fromtimestamp(ts)
        return QDate(when.year, when.month, when.day)
    except (OverflowError, OSError, ValueError):
        return QDate.currentDate()


class ScanScopeBar(QWidget):
    """Choose between all / time-range / recent N messages or groups.

    ``count_spin`` is exposed under the same interface as the old limit combo
    so existing page preferences and shortcuts keep working.
    """

    changed = Signal()

    def __init__(self, parent=None, *, label: str = "扫描范围"):
        super().__init__(parent)
        self._updating = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE["xs"])

        self.scope_label = QLabel(label)
        self.scope_label.setObjectName("mutedLabel")
        self.scope_label.setFixedWidth(80)
        self.scope_label.setToolTip("控制从 Telegram 聊天历史读取的范围")

        self.mode_combo = QComboBox()
        self.mode_combo.setObjectName("scanScopeMode")
        for key, text in SCAN_MODES:
            self.mode_combo.addItem(text, key)
        self._fit_combo_width(self.mode_combo, ("全部扫描", "按时间范围", "按数量"))
        self.mode_combo.setToolTip("全部扫描：读取整个聊天历史；按时间范围：只读取指定日期；按数量：读取最近的若干条或若干组")
        self.mode_combo.currentIndexChanged.connect(self._on_changed)

        self.unit_combo = QComboBox()
        self.unit_combo.setObjectName("scanScopeUnit")
        for key, text in SCAN_UNITS:
            self.unit_combo.addItem(text, key)
        self._fit_combo_width(self.unit_combo, ("按单条消息", "按组"))
        self.unit_combo.setToolTip("按单条消息计数，或按媒体组/目录分组计数（可设置条数）")
        self.unit_combo.currentIndexChanged.connect(self._on_changed)

        self.count_spin = PresetLimitCombo(20, _MAX_COUNT)
        self.count_spin.setObjectName("scanScopeCount")
        self.count_spin.setAccessibleName("扫描数量")
        self.count_spin.setFixedWidth(108)
        self.count_spin.valueChanged.connect(self._on_changed)

        today = QDate.currentDate()
        self.start_date = DatePicker(today.addDays(-30))
        self.start_date.setAccessibleName("扫描开始日期")
        self.start_date.dateChanged.connect(self._on_changed)
        self.date_sep = QLabel("~")
        self.date_sep.setObjectName("mutedLabel")
        self.end_date = DatePicker(today)
        self.end_date.setAccessibleName("扫描结束日期")
        self.end_date.dateChanged.connect(self._on_changed)

        layout.addWidget(self.scope_label)
        layout.addWidget(self.mode_combo)
        layout.addWidget(self.unit_combo)
        layout.addWidget(self.count_spin)
        layout.addWidget(self.start_date)
        layout.addWidget(self.date_sep)
        layout.addWidget(self.end_date)
        layout.addStretch(1)
        self._sync_visibility()

    @staticmethod
    def _fit_combo_width(combo: QComboBox, labels: tuple[str, ...]) -> None:
        combo.ensurePolished()
        widest = max(combo.fontMetrics().horizontalAdvance(text) for text in labels)
        # Measure actual QSS padding + drop-down chrome instead of assuming 36px
        # (default QSS chrome is ~69px wide and clipped option text at +36).
        chrome = max(36, combo.sizeHint().width() - widest)
        combo.setFixedWidth(max(116, widest + chrome + 6))

    def _on_changed(self, *_args):
        if self._updating:
            return
        self._sync_visibility()
        self.changed.emit()

    def _sync_visibility(self):
        mode = str(self.mode_combo.currentData() or COUNT_MODE)
        is_count = mode == COUNT_MODE
        is_time = mode == TIME_MODE
        self.unit_combo.setVisible(is_count)
        self.count_spin.setVisible(is_count)
        if is_count:
            self.count_spin.set_suffix("组" if self.unit_combo.currentData() == GROUP_UNIT else "条")
        self.start_date.setVisible(is_time)
        self.date_sep.setVisible(is_time)
        self.end_date.setVisible(is_time)

    def count(self) -> int:
        return int(self.count_spin.value())

    def set_count(self, value: int):
        self._updating = True
        try:
            self.count_spin.setValue(max(20, min(_MAX_COUNT, int(value))))
        finally:
            self._updating = False
        self._sync_visibility()

    def scope(self) -> ScanScope:
        mode = str(self.mode_combo.currentData() or COUNT_MODE)
        unit = str(self.unit_combo.currentData() or MESSAGE_UNIT)
        start = _date_to_ts(self.start_date.date()) if mode == TIME_MODE else 0
        end = _date_to_ts(self.end_date.date(), end=True) if mode == TIME_MODE else 0
        return ScanScope(
            mode=mode, unit=unit, count=self.count(), start_ts=start, end_ts=end,
        ).normalized()

    def apply_scope(self, scope: ScanScope | None):
        effective = scope.normalized() if isinstance(scope, ScanScope) else ScanScope(
            mode=COUNT_MODE, unit=MESSAGE_UNIT, count=DEFAULT_SCAN_COUNT,
        )
        self._updating = True
        try:
            mode_index = self.mode_combo.findData(effective.mode)
            self.mode_combo.setCurrentIndex(max(0, mode_index))
            unit_index = self.unit_combo.findData(effective.unit)
            self.unit_combo.setCurrentIndex(max(0, unit_index))
            self.count_spin.setValue(effective.count)
            if effective.start_ts:
                self.start_date.setDate(_ts_to_date(effective.start_ts))
            if effective.end_ts:
                self.end_date.setDate(_ts_to_date(effective.end_ts))
        finally:
            self._updating = False
        self._sync_visibility()

    # Convenience aliases for the time-range boundary timestamps.
    @staticmethod
    def day_bounds(start_ts: int, end_ts: int) -> tuple[int, int]:
        return day_start_ts(start_ts), day_end_ts(end_ts)


__all__ = ["ScanScopeBar"]
