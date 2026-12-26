# -*- coding: utf-8 -*-
"""Inspect and export full EXIF / container metadata for a local media file."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...media.metadata import format_metadata_export, read_full_metadata
from ..theme import SPACE
from ...i18n import label as L

_MEDIA_FILTER = (
    "媒体与图片文件 (*.mp4 *.mov *.m4v *.mkv *.avi *.webm *.ts *.m2ts "
    "*.jpg *.jpeg *.png *.heic *.heif *.webp *.tif *.tiff *.gif);;"
    "所有文件 (*.*)"
)


class MetadataDialog(QDialog):
    """Show a friendly summary plus all ExifTool tags for one local file."""

    def __init__(
        self,
        parent=None,
        *,
        path: str | None = None,
        reader: Callable[..., dict] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(L("媒体元数据（EXIF）", "Media metadata (EXIF)"))
        self.resize(960, 620)
        self._reader = reader or read_full_metadata
        self._result: dict = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        intro = QLabel(
            L(
                "使用 ExifTool 读取完整元数据。复制或导出前请检查 GPS 和文件路径等隐私信息。",
                "Read full ExifTool metadata. Check GPS coordinates and file paths before copying or exporting.",
            )
        )
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        file_row = QHBoxLayout()
        file_row.setSpacing(SPACE["xs"])
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(
            L("选择本地视频或图片文件…", "Choose a local video or image…")
        )
        self.path_edit.setAccessibleName(L("元数据文件路径", "Media path"))
        self.path_edit.returnPressed.connect(self._read)
        self.browse_button = QPushButton(L("选择文件…", "Browse…"))
        self.browse_button.setObjectName("secondaryButton")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self._browse)
        self.read_button = QPushButton(L("读取元数据", "Read metadata"))
        self.read_button.setObjectName("primaryButton")
        self.read_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.read_button.clicked.connect(self._read)
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(self.browse_button)
        file_row.addWidget(self.read_button)
        layout.addLayout(file_row)

        self.status_label = QLabel(
            L("选择文件后点击“读取元数据”。", "Select a file and click Read metadata.")
        )
        self.status_label.setObjectName("mutedLabel")
        layout.addWidget(self.status_label)

        self.summary_widget = QWidget()
        self.summary_widget.setObjectName("cardContent")
        self.summary_form = QFormLayout(self.summary_widget)
        self.summary_form.setContentsMargins(
            SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"]
        )
        self.summary_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.summary_form.setFormAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.summary_form.setHorizontalSpacing(SPACE["lg"])
        self.summary_form.setVerticalSpacing(SPACE["xs"])
        layout.addWidget(self.summary_widget)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(SPACE["xs"])
        filter_label = QLabel(L("筛选标签", "Filter tags"))
        filter_label.setObjectName("mutedLabel")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(
            L("输入分组、标签名或值…", "Group, tag or value…")
        )
        self.filter_edit.setAccessibleName(L("筛选元数据标签", "Filter metadata"))
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.count_label = QLabel(L("0 项", "0 items"))
        self.count_label.setObjectName("mutedLabel")
        filter_row.addWidget(filter_label)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.count_label)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [L("分组", "Group"), L("标签", "Tag"), L("值", "Value")]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setAccessibleName(L("完整元数据标签", "All metadata tags"))
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_button = QPushButton(L("复制全部", "Copy all"))
        self.copy_button.setObjectName("ghostButton")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_all)
        self.export_json_button = QPushButton(L("导出 JSON", "Export JSON"))
        self.export_json_button.setObjectName("secondaryButton")
        self.export_json_button.setEnabled(False)
        self.export_json_button.clicked.connect(lambda: self._export("json"))
        self.export_csv_button = QPushButton(L("导出 CSV", "Export CSV"))
        self.export_csv_button.setObjectName("secondaryButton")
        self.export_csv_button.setEnabled(False)
        self.export_csv_button.clicked.connect(lambda: self._export("csv"))
        self.close_button = QPushButton(L("关闭", "Close"))
        self.close_button.setObjectName("secondaryButton")
        self.close_button.clicked.connect(self.accept)
        for button in (
            self.copy_button,
            self.export_json_button,
            self.export_csv_button,
            self.close_button,
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        if path:
            self.path_edit.setText(str(path))
            self._read()

    def _browse(self):
        start = self.path_edit.text().strip()
        start_dir = (
            str(Path(start).parent) if start and Path(start).parent.is_dir() else ""
        )
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            L("选择媒体文件", "Choose media"),
            start_dir,
            L(
                _MEDIA_FILTER,
                _MEDIA_FILTER.replace("媒体与图片文件", "Media").replace(
                    "所有文件", "All files"
                ),
            ),
        )
        if chosen:
            self.path_edit.setText(chosen)
            self._read()

    def _read(self):
        path = self.path_edit.text().strip()
        if not path:
            self.status_label.setText(L("请先选择文件。", "Select a file."))
            return
        self.status_label.setText(L("正在读取 ExifTool 元数据…", "Reading metadata…"))
        if getattr(self, "_worker", None):
            return
        from ..target_lookup import TargetLookupWorker

        def inspect(stop):
            if self._reader is read_full_metadata:
                return self._reader(path, cancelled=stop)
            return self._reader(path)

        worker = TargetLookupWorker(inspect, self)
        self._worker = worker
        self.path_edit.setReadOnly(True)
        self.read_button.setEnabled(False)
        self.browse_button.setEnabled(False)
        worker.finished.connect(self._finish_read)
        worker.start()

    def done(self, code):
        if getattr(self, "_worker", None):
            self._close_code = code
            self._worker.request_stop()
            return
        super().done(code)

    def _finish_read(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        if hasattr(self, "_close_code"):
            self.done(self._close_code)
            return
        self.path_edit.setReadOnly(False)
        self.read_button.setEnabled(True)
        self.browse_button.setEnabled(True)
        result = worker.result or {
            "error": str(worker.error),
            "entries": [],
            "summary": [],
        }
        self._result = result
        self._populate(result)

    def _populate(self, result: dict):
        entries = result.get("entries") or []
        summary = result.get("summary") or []
        error = result.get("error")

        while self.summary_form.rowCount():
            self.summary_form.removeRow(0)
        for label, value in summary[:12]:
            value_label = QLabel(str(value))
            value_label.setTextFormat(Qt.PlainText)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self.summary_form.addRow(f"{label}：", value_label)
        self.summary_widget.setVisible(bool(summary))

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(entries))
        for row, item in enumerate(entries):
            for column, key in enumerate(("group", "tag", "value")):
                cell = QTableWidgetItem(str(item.get(key, "")))
                if column == 2:
                    cell.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    )
                self.table.setItem(row, column, cell)
        self.table.setSortingEnabled(True)
        self._apply_filter(self.filter_edit.text())

        has_data = bool(entries)
        for button in (
            self.copy_button,
            self.export_json_button,
            self.export_csv_button,
        ):
            button.setEnabled(has_data)
        if error:
            self.status_label.setText(
                L(
                    f"读取完成：{error}（已显示 {len(entries)} 项标签）",
                    f"{error} ({len(entries)} tags)",
                )
            )
        elif has_data:
            self.status_label.setText(
                L(
                    f"共 {len(entries)} 项标签，其中 {len(summary)} 项常用信息。",
                    f"{len(entries)} tags, {len(summary)} summary fields",
                )
            )
        else:
            self.status_label.setText(
                L("未读取到任何 EXIF / 容器标签。", "No EXIF or container tags.")
            )

    def _apply_filter(self, text: str):
        needle = str(text or "").strip().lower()
        shown = 0
        for row in range(self.table.rowCount()):
            matched = not needle
            if needle:
                cells = [
                    self.table.item(row, col) for col in range(self.table.columnCount())
                ]
                matched = any(
                    needle in (cell.text().lower() if cell else "") for cell in cells
                )
            self.table.setRowHidden(row, not matched)
            shown += int(matched)
        self.count_label.setText(f"{shown} / {self.table.rowCount()}")

    def _copy_all(self):
        text = format_metadata_export(self._result, fmt="txt")
        QApplication.clipboard().setText(text)
        self.status_label.setText(
            L("已复制全部元数据到剪贴板。", "Copied metadata to clipboard.")
        )

    def _export(self, fmt: str):
        if (
            QMessageBox.question(
                self,
                L("确认导出", "Export metadata"),
                L(
                    "导出内容可能包含 GPS 和完整文件路径。继续？",
                    "GPS and full file paths may be included. Continue?",
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        suffix = "json" if fmt == "json" else "csv"
        path = self.path_edit.text().strip()
        stem = Path(path).stem if path else "metadata"
        default = (
            str(Path(path).parent / f"{stem}_metadata.{suffix}")
            if path
            else f"{stem}_metadata.{suffix}"
        )
        target, _ = QFileDialog.getSaveFileName(
            self,
            L("导出元数据", "Export metadata") + f" ({suffix.upper()})",
            default,
            f"{suffix.upper()} (*.{suffix});;*.*",
        )
        if not target:
            return
        text = format_metadata_export(self._result, fmt=fmt)
        try:
            Path(target).write_text(
                text, encoding="utf-8-sig" if fmt == "csv" else "utf-8"
            )
        except OSError as exc:
            QMessageBox.warning(self, L("导出失败", "Export failed"), str(exc))
            return
        self.status_label.setText(L("已导出到 ", "Exported to ") + target)


__all__ = ["MetadataDialog"]
