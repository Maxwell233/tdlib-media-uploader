# -*- coding: utf-8 -*-
"""Compact reference-styled table shared by directory/title operation records."""

from __future__ import annotations

from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget


def style_history_table(table: QTableWidget) -> None:
    """Apply the compact, checkbox-and-date table look used in Message Manager."""
    table.setObjectName("historyTable")
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(32)
    table.horizontalHeader().setFixedHeight(30)
    table.horizontalHeader().setHighlightSections(False)


def stretch_history_columns(table: QTableWidget, *, fixed: dict[int, int]) -> None:
    """Give fixed widths to compact columns and stretch the title columns."""
    header = table.horizontalHeader()
    for col in range(table.columnCount()):
        header.setSectionResizeMode(
            col,
            QHeaderView.ResizeMode.Fixed if col in fixed else QHeaderView.ResizeMode.Stretch,
        )
        if col in fixed:
            header.resizeSection(col, fixed[col])


__all__ = ["style_history_table", "stretch_history_columns"]
