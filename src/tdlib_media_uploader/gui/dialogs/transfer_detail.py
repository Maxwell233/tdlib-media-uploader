"""Member-level transfer status. UI state belongs to one scan and task only."""

from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)
from ...i18n import label as L


def status(key):
    return L(
        {
            "failed": "失败",
            "done": "完成",
            "pending": "等待",
            "unknown": "待核对",
            "retry": "重试中",
        }.get(key, key),
        key,
    )


def describe_status(page, mid):
    state, detail, retries = page.outcomes.get(mid, ("", "", 0))
    amount, size, done = page.ticks.get(mid, (0, 0, False))
    if done and state not in ("failed", "unknown"):
        state = "done"
    text = status(state) if state else ""
    if not text and mid in page.ticks:
        # Even 100% received still needs the file verification and publish steps.
        text = (
            f"{min(99, amount * 100 // size)}%" if size else f"{amount / 2**20:.1f} MiB"
        )
    if state == "retry":
        text += f" {retries}"
    elif state == "done" and retries:
        text += " · " + L("重试", "Retries") + f" {retries}"
    if state == "failed" and detail:
        text += " · " + detail.splitlines()[0][:80]
    return state, text, detail


def details(page, items):
    dialog = QDialog(page)
    dialog.setWindowTitle(L("媒体与消息详情", "Media and message details"))
    dialog.resize(720, 440)
    layout = QVBoxLayout(dialog)
    summary = QLabel()
    summary.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(summary)
    table = QTreeWidget()
    table.setRootIsDecorated(False)
    table.setHeaderLabels(
        [
            L("消息", "Message"),
            L("文件或正文", "File or text"),
            "MiB",
            L("状态", "Status"),
        ]
    )
    table.setColumnWidth(1, 260)
    layout.addWidget(table)
    view = QPlainTextEdit()
    view.setReadOnly(True)
    layout.addWidget(view)
    completed = 0
    for item in items:
        mid = item["mid"]
        state, text, reason = describe_status(page, mid)
        completed += state == "done"
        name = item["name"] or item["text"]
        row = QTreeWidgetItem(
            table, [str(mid), name[:120], f"{item['size'] / 2**20:.2f}", text]
        )
        row.setCheckState(
            0, Qt.CheckState.Checked if mid in page.checked else Qt.CheckState.Unchecked
        )
        row.setToolTip(1, name)
        row.setToolTip(3, reason or text)
        row.setData(0, Qt.ItemDataRole.UserRole, mid)
        when = datetime.fromtimestamp(item["date"]).strftime("%Y-%m-%d %H:%M:%S")
        edited = page.overrides.get(str(mid))
        size = f"{item['size']:,} " + L("字节", "bytes") if item["size"] else ""
        lines = [when, size, item["name"], item["text"]]
        if edited is not None:
            lines.append(L("编辑后", "Edited") + "\n" + edited)
        lines.extend([status(state) if state == "failed" else text, reason])
        row.setData(
            1, Qt.ItemDataRole.UserRole, "\n".join(line for line in lines if line)
        )
    summary.setText(L("已完成 ", "Completed ") + f"{completed} / {len(items)}")
    table.currentItemChanged.connect(
        lambda row, _: view.setPlainText(
            row.data(1, Qt.ItemDataRole.UserRole) if row else ""
        )
    )
    table.setCurrentItem(table.topLevelItem(0))
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec():
        for n in range(table.topLevelItemCount()):
            member = table.topLevelItem(n)
            if member is None:
                continue
            mid = member.data(0, Qt.ItemDataRole.UserRole)
            if member.checkState(0) == Qt.CheckState.Checked:
                page.checked.add(mid)
            else:
                page.checked.discard(mid)
        page.render_rows()
    dialog.deleteLater()
