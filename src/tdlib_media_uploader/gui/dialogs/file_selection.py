"""Reversible file selection. Never treat omitted files as delivered."""

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from ...core.filesystem import stable_path
from ...i18n import label as L


def filtered(current, excluded, path_of, size_of):
    base = current.get("_unfiltered", current)
    done = set(current.get("completed_paths", ()))
    excluded = set(excluded) - done
    captions = dict(current.get("_drafts", {}))
    captions.update(
        {
            a["key"]: a.get("caption", {})
            for g in current["groups"]
            for a in g["album_plans"]
        }
    )

    def keep(values):
        return [v for v in values if stable_path(path_of(v)) not in excluded]

    groups = []
    for group in base["groups"]:
        albums = []
        for album in group["album_plans"]:
            members = keep(album["items"])
            if members:
                albums.append(
                    dict(
                        album,
                        items=members,
                        pending_items=keep(album["pending_items"]),
                        caption=captions.get(album["key"], album.get("caption", {})),
                    )
                )
        if albums:
            groups.append(dict(group, items=keep(group["items"]), album_plans=albums))
    unavailable = excluded | done
    plans = []
    for plan in base["plans"]:
        members = tuple(i for i in plan.items if stable_path(i.path) not in excluded)
        if members:
            plans.append(
                replace(
                    plan,
                    items=members,
                    pending_items=tuple(
                        i
                        for i in plan.pending_items
                        if stable_path(i.path) not in unavailable
                    ),
                )
            )
    items = keep(base["items"])
    return dict(
        current,
        _unfiltered=base,
        _drafts=captions,
        excluded_paths=excluded,
        groups=groups,
        plans=tuple(plans),
        items=items,
        total_files=len(items),
        total_bytes=sum(map(size_of, items)),
    )


def select_files(page, current, path_of):
    base = current.get("_unfiltered", current)
    done = set(current.get("completed_paths", ()))
    excluded = current.get("excluded_paths", set())
    dialog = QDialog(page)
    dialog.setWindowTitle(L("勾选本次要上传的文件", "Select files for this upload"))
    dialog.resize(640, 480)
    layout = QVBoxLayout(dialog)
    view = QListWidget()
    view.setTextElideMode(Qt.ElideMiddle)
    layout.addWidget(view)
    rows = {}
    for plan in base["plans"]:
        for item in plan.pending_items:
            key = stable_path(item.path)
            if key in done:
                continue
            row = QListWidgetItem(str(item.path), view)
            row.setToolTip(str(item.path))
            row.setCheckState(Qt.Unchecked if key in excluded else Qt.Checked)
            rows[key] = row
    actions = QHBoxLayout()
    layout.addLayout(actions)

    def toggle(mode):
        for row in rows.values():
            on = mode == "all" or mode == "invert" and row.checkState() != Qt.Checked
            row.setCheckState(Qt.Checked if on else Qt.Unchecked)

    for name, mode in [
        (L("全选", "All"), "all"),
        (L("全不选", "None"), "none"),
        (L("反选", "Invert"), "invert"),
    ]:
        button = QPushButton(name)
        button.clicked.connect(lambda _, m=mode: toggle(m))
        actions.addWidget(button)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    selected = sum(row.checkState() == Qt.Checked for row in rows.values())
    accept = buttons.button(QDialogButtonBox.Ok)
    accept.setEnabled(selected > 0)

    def update_count(row):
        nonlocal selected
        selected += 1 if row.checkState() == Qt.Checked else -1
        accept.setEnabled(selected > 0)

    view.itemChanged.connect(update_count)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    actions.addWidget(buttons)
    try:
        if dialog.exec() == QDialog.Accepted:
            omit = {k for k, row in rows.items() if row.checkState() != Qt.Checked}
            if len(omit) < len(rows):
                return filtered(current, omit, path_of, page._size)
    finally:
        dialog.deleteLater()
