"""Choose a task's earliest start and daily dispatch window."""

from ...i18n import tr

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
)
from ...upload.schedule import Schedule


def edit_schedule(parent, value):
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
    form.addRow(
        QLabel(
            tr("使用本机时间，支持跨午夜。到点后安全停止，下一时段自动继续。\n请保持应用运行并继续队列。重启后需手动继续。")
        )
    )
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec():
        return Schedule(
            max(0, date.dateTime().toSecsSinceEpoch() // 60 * 60)
            if enabled.isChecked()
            else 0,
            begin.time().msecsSinceStartOfDay() // 60000,
            end.time().msecsSinceStartOfDay() // 60000,
            priority.currentIndex() - 1,
        )
