"""Choose a task's earliest start and daily dispatch window."""

from ...i18n import tr, label

from PySide6.QtCore import QDateTime, QTime
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QCheckBox,
    QDateTimeEdit,
    QTimeEdit,
    QComboBox,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QSpinBox,
    QMessageBox,
)
from ...upload.schedule import Schedule


def edit_schedule(parent, value, *, seconds=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("定时上传与优先级"))
    form = QFormLayout(dialog)
    enabled = QCheckBox(tr("指定最早启动时间"))
    enabled.setChecked(bool(value.start))
    date = QDateTimeEdit(
        QDateTime.fromSecsSinceEpoch(value.start)
        if value.start
        else QDateTime.currentDateTime().addSecs(3600)
    )
    date.setCalendarPopup(True)
    date.setDisplayFormat("yyyy-MM-dd HH:mm")
    enabled.toggled.connect(date.setEnabled)
    date.setEnabled(enabled.isChecked())
    form.addRow(enabled, date)
    begin, end = [QTimeEdit(QTime(m // 60, m % 60)) for m in (value.begin, value.end)]
    form.addRow(tr("每日上传时段"), begin)
    form.addRow(tr("结束（相同为全天）"), end)
    priority = QComboBox()
    priority.addItems([tr("低"), tr("普通"), tr("高")])
    priority.setCurrentIndex(value.priority + 1)
    form.addRow(tr("优先级"), priority)
    days = QLineEdit("".join(str(i + 1) for i in range(7) if value.days & (1 << i)))
    form.addRow(label("星期（1 周一至 7 周日）", "Weekdays (1 Mon to 7 Sun)"), days)
    extra = QLineEdit(",".join(f"{a // 60:02}:{a % 60:02}-{b // 60:02}:{b % 60:02}" for a, b in value.extra))
    extra.setPlaceholderText("12:00-14:00,19:30-21:30")
    form.addRow(label("附加时段（主时段全天时无效）", "Extra windows (unless all day)"), extra)
    gap = QSpinBox()
    gap.setRange(0, 86400)
    gap.setValue(value.gap)
    form.addRow(label("结束后间隔（秒）", "Delay after task (s)"), gap)
    form.addRow(
        QLabel(
            tr(
                "使用本机时间，支持跨午夜。到点后安全停止，下一时段自动继续。\n请保持应用运行并继续队列。重启后需手动继续。"
            )
        )
    )
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)

    def selected():
        import re

        if not re.fullmatch("[1-7]{1,7}", days.text()):
            raise ValueError
        windows = []
        for part in extra.text().split(",") if extra.text().strip() else ():
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d", part.strip()):
                raise ValueError
            windows.append(tuple(int(t[:2]) * 60 + int(t[3:]) for t in part.strip().split("-")))
        if len(windows) > 24 or any(a == b for a, b in windows):
            raise ValueError
        return Schedule(
            max(0, date.dateTime().toSecsSinceEpoch() // 60 * 60) if enabled.isChecked() else 0,
            begin.time().msecsSinceStartOfDay() // 60000,
            end.time().msecsSinceStartOfDay() // 60000,
            priority.currentIndex() - 1,
            sum(1 << (int(i) - 1) for i in set(days.text())),
            tuple(windows),
            gap.value(),
        )

    if seconds:
        from datetime import datetime

        eta = QLabel()
        form.insertRow(form.rowCount() - 1, eta)

        def refresh():
            try:
                result = selected().forecast(seconds, datetime.now())
            except (ValueError, OverflowError, OSError):
                result = None
            eta.setText(
                label("预计完成时间 / 时段数  ", "Estimated finish / windows  ")
                + (f"{result[0]:%Y-%m-%d %H:%M} / {result[1]}" if result else "—")
            )

        for signal in (
            enabled.toggled,
            date.dateTimeChanged,
            begin.timeChanged,
            end.timeChanged,
            days.textChanged,
            extra.textChanged,
        ):
            signal.connect(refresh)
        refresh()

    while dialog.exec():
        try:
            return selected()
        except ValueError:
            QMessageBox.warning(
                dialog, "Schedule", label("请检查星期和时段格式", "Check days and time windows")
            )
