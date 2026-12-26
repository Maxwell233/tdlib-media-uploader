"""Lazy Album rows. The model only materializes labels for requested indexes."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import QTreeView, QTreeWidgetItem

_ROLES = {0, 3, 7, 9, 256}  # display, tooltip, alignment, foreground, user


class Rows(dict):
    def reset(self, plans, create):
        self.clear()
        self.create = create
        self.plans = plans
        self.positions = {plan.key: i for i, plan in enumerate(plans)}

    def __missing__(self, key):
        row = self.create(self.plans[self.positions[key]])
        if len(self) >= 1024:
            for old in tuple(self)[:256]:
                del self[old]
        self[key] = row
        return row

    def get(self, key, default=None):
        return self[key] if key in self.positions else default


class AlbumModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = Rows()
        self.rows.reset((), None)
        self.labels = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows.plans)

    def columnCount(self, parent=QModelIndex()):
        return len(self.labels)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and section < len(self.labels):
            return self.labels[section]

    def data(self, index, role):
        if role in _ROLES and index.isValid():
            return self.rows[self.rows.plans[index.row()].key].data(index.column(), role)


class AlbumView(QTreeView):
    itemClicked = Signal(object, int)
    itemActivated = Signal(object, int)
    itemSelectionChanged = Signal()

    def __init__(self):
        super().__init__()
        self.source = AlbumModel(self)
        self.setModel(self.source)
        self.setUniformRowHeights(True)
        self.setStyleSheet("QTreeView::item { min-height: 28px; }")
        self.clicked.connect(lambda i: self.itemClicked.emit(self.topLevelItem(i.row()), i.column()))
        self.activated.connect(lambda i: self.itemActivated.emit(self.topLevelItem(i.row()), i.column()))
        self.selectionModel().currentChanged.connect(lambda *_: self.itemSelectionChanged.emit())

    def reset_plans(self, plans, create):
        self.source.beginResetModel()
        self.source.rows.reset(plans, create)
        self.source.endResetModel()

    def setHeaderLabels(self, labels):
        self.source.beginResetModel()
        self.source.labels = labels
        self.source.endResetModel()

    def set_heading(self, col, value):
        self.source.labels[col] = value
        self.source.headerDataChanged.emit(Qt.Horizontal, col, col)

    def topLevelItemCount(self):
        return self.source.rowCount()

    def topLevelItem(self, i):
        if 0 <= i < self.topLevelItemCount():
            return self.source.rows[self.source.rows.plans[i].key]

    def currentItem(self):
        return self.topLevelItem(self.currentIndex().row())

    def index_for(self, row):
        return self.source.index(self.source.rows.positions[row.data(0, Qt.UserRole)], 0)

    def setCurrentItem(self, row):
        self.setCurrentIndex(self.index_for(row))

    def visualItemRect(self, row):
        return self.visualRect(self.index_for(row))

    def changed(self, row):
        first = self.index_for(row)
        self.source.dataChanged.emit(first, first.siblingAtColumn(4))

    @staticmethod
    def create_row(values):
        return QTreeWidgetItem(values)
