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
        self.setWindowTitle("媒体元数据（EXIF）")
        self.resize(960, 620)
        self._reader = reader or read_full_metadata
        self._result: dict = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])

        intro = QLabel(
            "按需使用内置 ExifTool 读取所选文件的完整元数据（拍摄时间、相机型号、GPS、分辨率、时长、编码等）；"
            "不影响扫描缓存与上传分组。"
        )
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        file_row = QHBoxLayout()
        file_row.setSpacing(SPACE["xs"])
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("选择本地视频或图片文件…")
        self.path_edit.setAccessibleName("元数据文件路径")
        self.path_edit.returnPressed.connect(self._read)
        self.browse_button = QPushButton("选择文件…")
        self.browse_button.setObjectName("secondaryButton")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self._browse)
        self.read_button = QPushButton("读取元数据")
        self.read_button.setObjectName("primaryButton")
        self.read_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.read_button.clicked.connect(self._read)
        file_row.addWidget(self.path_edit, 1)
        file_row.addWidget(self.browse_button)
        file_row.addWidget(self.read_button)
        layout.addLayout(file_row)

        self.status_label = QLabel("选择文件后点击“读取元数据”。")
        self.status_label.setObjectName("mutedLabel")
        layout.addWidget(self.status_label)

        self.summary_widget = QWidget()
        self.summary_widget.setObjectName("cardContent")
        self.summary_form = QFormLayout(self.summary_widget)
        self.summary_form.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        self.summary_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.summary_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.summary_form.setHorizontalSpacing(SPACE["lg"])
        self.summary_form.setVerticalSpacing(SPACE["xs"])
        layout.addWidget(self.summary_widget)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(SPACE["xs"])
        filter_label = QLabel("筛选标签")
        filter_label.setObjectName("mutedLabel")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("输入分组、标签名或值…")
        self.filter_edit.setAccessibleName("筛选元数据标签")
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.count_label = QLabel("0 项")
        self.count_label.setObjectName("mutedLabel")
        filter_row.addWidget(filter_label)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.count_label)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["分组", "标签", "值"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setAccessibleName("完整元数据标签")
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.copy_button = QPushButton("复制全部")
        self.copy_button.setObjectName("ghostButton")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_all)
        self.export_json_button = QPushButton("导出 JSON")
        self.export_json_button.setObjectName("secondaryButton")
        self.export_json_button.setEnabled(False)
        self.export_json_button.clicked.connect(lambda: self._export("json"))
        self.export_csv_button = QPushButton("导出 CSV")
        self.export_csv_button.setObjectName("secondaryButton")
        self.export_csv_button.setEnabled(False)
        self.export_csv_button.clicked.connect(lambda: self._export("csv"))
        self.close_button = QPushButton("关闭")
        self.close_button.setObjectName("secondaryButton")
        self.close_button.clicked.connect(self.accept)
        for button in (
            self.copy_button, self.export_json_button, self.export_csv_button, self.close_button,
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        if path:
            self.path_edit.setText(str(path))
            self._read()

    def _browse(self):
        start = self.path_edit.text().strip()
        start_dir = str(Path(start).parent) if start and Path(start).parent.is_dir() else ""
        chosen, _ = QFileDialog.getOpenFileName(self, "选择媒体文件", start_dir, _MEDIA_FILTER)
        if chosen:
            self.path_edit.setText(chosen)
            self._read()

    def _read(self):
        path = self.path_edit.text().strip()
        if not path:
            self.status_label.setText("请先选择文件。")
            return
        self.status_label.setText("正在读取 ExifTool 元数据…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self._reader(path)
        except Exception as exc:  # noqa: BLE001 - surface unexpected reader errors in UI
            result = {"path": path, "entries": [], "summary": [], "error": str(exc)}
        finally:
            QApplication.restoreOverrideCursor()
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
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.summary_form.addRow(f"{label}：", value_label)
        self.summary_widget.setVisible(bool(summary))

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(entries))
        for row, item in enumerate(entries):
            for column, key in enumerate(("group", "tag", "value")):
                cell = QTableWidgetItem(str(item.get(key, "")))
                if column == 2:
                    cell.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(row, column, cell)
        self.table.setSortingEnabled(True)
        self._apply_filter(self.filter_edit.text())

        has_data = bool(entries)
        for button in (self.copy_button, self.export_json_button, self.export_csv_button):
            button.setEnabled(has_data)
        if error:
            self.status_label.setText(f"读取完成：{error}（已显示 {len(entries)} 项标签）")
        elif has_data:
            self.status_label.setText(f"读取完成：共 {len(entries)} 项标签，其中 {len(summary)} 项常用信息。")
        else:
            self.status_label.setText("未读取到任何 EXIF / 容器标签。")

    def _apply_filter(self, text: str):
        needle = str(text or "").strip().lower()
        shown = 0
        for row in range(self.table.rowCount()):
            matched = not needle
            if needle:
                cells = [self.table.item(row, col) for col in range(self.table.columnCount())]
                matched = any(needle in (cell.text().lower() if cell else "") for cell in cells)
            self.table.setRowHidden(row, not matched)
            shown += int(matched)
        self.count_label.setText(f"{shown} / {self.table.rowCount()} 项")

    def _copy_all(self):
        text = format_metadata_export(self._result, fmt="txt")
        QApplication.clipboard().setText(text)
        self.status_label.setText("已复制全部元数据到剪贴板。")

    def _export(self, fmt: str):
        suffix = "json" if fmt == "json" else "csv"
        path = self.path_edit.text().strip()
        stem = Path(path).stem if path else "metadata"
        default = str(Path(path).parent / f"{stem}_metadata.{suffix}") if path else f"{stem}_metadata.{suffix}"
        target, _ = QFileDialog.getSaveFileName(
            self, f"导出元数据 ({suffix.upper()})", default,
            f"{suffix.upper()} 文件 (*.{suffix});;所有文件 (*.*)",
        )
        if not target:
            return
        text = format_metadata_export(self._result, fmt=fmt)
        try:
            Path(target).write_text(text, encoding="utf-8-sig" if fmt == "csv" else "utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_label.setText(f"已导出到：{target}")


__all__ = ["MetadataDialog"]
