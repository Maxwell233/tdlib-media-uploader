"""Scan preview model with stable item indexes and in-place status updates."""

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QStyleOptionViewItem, QStyledItemDelegate

from .theme import status_color

_UNSET = object()
CHECK_COLUMN = 4
PATH_COLUMN = 3


def elide_path_keep_filename(text: str, metrics: QFontMetrics, max_width: int) -> str:
    """Shorten a POSIX-style path so the trailing filename remains readable."""
    value = str(text or "")
    if max_width <= 0 or metrics.horizontalAdvance(value) <= max_width:
        return value
    prefix = "…/"
    if "/" not in value:
        return metrics.elidedText(value, Qt.TextElideMode.ElideMiddle, max_width)
    parts = value.split("/")
    name = parts[-1]
    dirs = parts[:-1]
    for keep in range(len(dirs), 0, -1):
        candidate = prefix + "/".join(dirs[-keep:]) + "/" + name
        if metrics.horizontalAdvance(candidate) <= max_width:
            return candidate
    candidate = prefix + name
    if metrics.horizontalAdvance(candidate) <= max_width:
        return candidate
    available = max_width - metrics.horizontalAdvance(prefix)
    if available <= 0:
        return metrics.elidedText(value, Qt.TextElideMode.ElideRight, max_width)
    return prefix + metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, available)


class PathColumnDelegate(QStyledItemDelegate):
    """Delegate that elides leading directories instead of the filename."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex):
        super().initStyleOption(option, index)
        if index.column() == PATH_COLUMN:
            width = max(10, option.rect.width() - 8)
            option.text = elide_path_keep_filename(
                option.text, QFontMetrics(option.font), width,
            )


class PreviewRow:
    __slots__ = (
        "children",
        "file_keys",
        "parent",
        "position",
        "values",
        "tooltips",
        "plan",
        "delivery_status",
        "excluded",
        "key",
        "checked",
        "checkable",
    )

    def __init__(
        self,
        values=(),
        parent=None,
        *,
        plan=None,
        delivery_status: str = "",
        excluded: bool = False,
        key: str = "",
        checked: bool | None = True,
        checkable: bool = True,
    ):
        self.children = []
        self.file_keys = ()
        self.parent = parent
        self.position = len(parent.children) if parent is not None else 0
        self.values = list(values)
        self.tooltips = {}
        self.plan = plan
        self.delivery_status = str(delivery_status or (values[0] if values else ""))
        self.excluded = bool(excluded)
        self.key = str(key)
        # ``checked`` is tri-state for group / Album rows: None means partial.
        self.checked = checked
        self.checkable = bool(checkable)
        if parent is not None:
            parent.children.append(self)


class PreviewTreeModel(QAbstractItemModel):
    """Columns 0..3 map to ``PreviewRow.values[0..3]``; column 4 is the skip checkbox."""

    headers = ("状态", "日期 / 分组", "大小", "文件路径", "选择")

    def __init__(self, load_files, parent=None, *, on_check_toggle=None):
        super().__init__(parent)
        self.root = PreviewRow()
        self._load_files = load_files
        self._on_check_toggle = on_check_toggle
        self.group_title_font: QFont | None = None

    def set_root(self, root=None):
        self.beginResetModel()
        self.root = root if root is not None else PreviewRow()
        self.endResetModel()

    def row(self, index):
        return index.internalPointer() if index.isValid() else self.root

    def rowCount(self, parent=QModelIndex()):
        return len(self.row(parent).children) if parent.column() <= 0 else 0

    def index_for_row(self, row):
        return self.createIndex(row.position, 0, row)

    def hasChildren(self, parent=QModelIndex()):
        return bool(self.rowCount(parent) or self.canFetchMore(parent))

    def canFetchMore(self, parent):
        return parent.isValid() and parent.column() == 0 and bool(
            self.row(parent).file_keys and not self.row(parent).children
        )

    def fetchMore(self, parent):
        if not self.canFetchMore(parent):
            return
        album = self.row(parent)
        self.beginInsertRows(parent, 0, len(album.file_keys) - 1)
        self._load_files(album)
        self.endInsertRows()

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        return self.createIndex(row, column, self.row(parent).children[row])

    def parent(self, index):
        if index.isValid():
            parent = self.row(index).parent
            if parent is not self.root:
                return self.createIndex(parent.position, 0, parent)
        return QModelIndex()

    @staticmethod
    def _check_state(row: PreviewRow):
        if row.checked is None:
            return Qt.CheckState.PartiallyChecked
        return Qt.CheckState.Checked if row.checked else Qt.CheckState.Unchecked

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == CHECK_COLUMN and self.row(index).checkable:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.row(index)
        col = index.column()
        if col == CHECK_COLUMN:
            if role == Qt.ItemDataRole.CheckStateRole:
                return self._check_state(row)
            if role == Qt.ItemDataRole.ToolTipRole:
                return "勾选纳入上传，取消勾选跳过该文件"
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return row.values[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.tooltips.get(col)
        if role == Qt.ItemDataRole.ForegroundRole and col == 0:
            label = str(row.values[0] or "")
            if label and label != "分组":
                return QColor(status_color(label))
        if role == Qt.ItemDataRole.FontRole and (
            (row.values[0] == "分组" and col in (0, 1))
            or (row.plan is not None and col in (0, 1))
        ):
            font = QFont(self.group_title_font) if self.group_title_font is not None else QFont()
            if row.values[0] == "分组":
                font.setBold(True)
            return font
        if role == Qt.ItemDataRole.UserRole and col == 0:
            return row.plan
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != CHECK_COLUMN:
            return False
        row = self.row(index)
        if not row.checkable or self._on_check_toggle is None:
            return False
        checked = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value, True, 1)
        self._on_check_toggle(row, checked)
        return True

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def update_row(
        self,
        row,
        *,
        text=None,
        tooltips=None,
        delivery_status=None,
        excluded=None,
        checked=_UNSET,
        checkable=_UNSET,
    ):
        changed = set()
        roles = []
        if delivery_status is not None:
            row.delivery_status = str(delivery_status)
        if excluded is not None:
            row.excluded = bool(excluded)
        if checked is not _UNSET and row.checked != checked:
            row.checked = checked
            changed.add(CHECK_COLUMN)
            roles.append(Qt.ItemDataRole.CheckStateRole)
        if checkable is not _UNSET and row.checkable != bool(checkable):
            row.checkable = bool(checkable)
            changed.add(CHECK_COLUMN)
            roles.append(Qt.ItemFlag.ItemIsUserCheckable)
        for column, value in (text or {}).items():
            if row.values[column] != value:
                row.values[column] = value
                changed.add(column)
        if changed and Qt.ItemDataRole.DisplayRole not in roles:
            roles.append(Qt.ItemDataRole.DisplayRole)
        changed_tooltips = set()
        for column, value in (tooltips or {}).items():
            if row.tooltips.get(column) != value:
                row.tooltips[column] = value
                changed_tooltips.add(column)
        if changed_tooltips:
            roles.append(Qt.ItemDataRole.ToolTipRole)
            changed.update(changed_tooltips)
        if not changed and not roles:
            return
        self.dataChanged.emit(self.createIndex(row.position, min(changed), row),
                              self.createIndex(row.position, max(changed), row), roles)


class PreviewTreeFilter(QSortFilterProxyModel):
    """Accept matching leaves and their ancestors, keeping pending-only semantics."""

    def __init__(self, source, file_matches, parent=None):
        super().__init__(parent)
        self._file_matches = file_matches
        self._visible = None
        self.setDynamicSortFilter(False)
        self.setSourceModel(source)

    @staticmethod
    def _row_matches_query(row: PreviewRow, query: str) -> bool:
        if not query:
            return True
        return (
            query in " ".join(row.values).casefold()
            or query in row.tooltips.get(1, "").casefold()
            or query in row.tooltips.get(3, "").casefold()
        )

    @staticmethod
    def _leaf_visible(row: PreviewRow, match: bool, pending_only: bool) -> bool:
        status = row.delivery_status or row.values[0]
        return match and (
            not pending_only
            or (not row.excluded and status not in {"已完成", "已跳过"})
        )

    def _visit_subtree(self, row: PreviewRow, inherited: bool, query: str, pending_only: bool, visible: set):
        match = inherited or self._row_matches_query(row, query)
        if row.file_keys:
            accepted = False
            for index in range(len(row.file_keys)):
                if self._file_matches(row, index, match, query, pending_only):
                    # An item is searchable before Qt requests its row.
                    visible.add((row, index))
                    accepted = True
        elif row.children:
            accepted = False
            for child in row.children:
                accepted = self._visit_subtree(child, match, query, pending_only, visible) or accepted
        else:
            accepted = self._leaf_visible(row, match, pending_only)
        if accepted:
            visible.add(row)
        return accepted

    def set_filters(self, query, pending_only):
        if not query and not pending_only and self._visible is None:
            return
        self.beginFilterChange()
        if query or pending_only:
            visible = set()
            for row in self.sourceModel().root.children:
                self._visit_subtree(row, False, query, pending_only, visible)
            self._visible = visible
        else:
            self._visible = None
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def update_album_rows(self, album_rows, query: str, pending_only: bool) -> None:
        """Incrementally refresh filter visibility for touched Albums when active."""
        if not query and not pending_only:
            if self._visible is not None:
                self.set_filters("", False)
            return
        if self._visible is None or not album_rows:
            self.set_filters(query, pending_only)
            return

        root = self.sourceModel().root
        to_add = set()
        to_remove = set()
        touched_groups: set[PreviewRow] = set()

        for album_row in album_rows:
            parent = album_row.parent
            group_inherited = (
                self._row_matches_query(parent, query)
                if parent is not None and parent is not root
                else False
            )
            sub_visible = set()
            self._visit_subtree(album_row, group_inherited, query, pending_only, sub_visible)

            subtree_nodes = [album_row, *((album_row, index) for index in range(len(album_row.file_keys)))]
            for node in subtree_nodes:
                now_vis = node in sub_visible
                was_vis = node in self._visible
                if now_vis and not was_vis:
                    to_add.add(node)
                elif was_vis and not now_vis:
                    to_remove.add(node)
            if parent is not None and parent is not root:
                touched_groups.add(parent)

        for group_row in touched_groups:
            group_vis = any(
                (child in to_add) or (child in self._visible and child not in to_remove)
                for child in group_row.children
            )
            was_vis = group_row in self._visible
            if group_vis and not was_vis:
                to_add.add(group_row)
            elif was_vis and not group_vis:
                to_remove.add(group_row)

        if not to_add and not to_remove:
            return
        self.beginFilterChange()
        self._visible.difference_update(to_remove)
        self._visible.update(to_add)
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, source_row, source_parent):
        if self._visible is None:
            return True
        parent = self.sourceModel().row(source_parent)
        key = (parent, source_row) if parent.file_keys else parent.children[source_row]
        return key in self._visible
