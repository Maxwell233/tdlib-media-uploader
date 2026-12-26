"""Search all archived runs, files and attempts without populating the overview."""

import csv
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from PySide6.QtCore import Qt
import json
from PySide6.QtWidgets import (
    QDialog, QProgressDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QFileDialog,
    QMessageBox,
    QAbstractItemView,
)
from ..core.archive import database, stats
from ..i18n import label as L


class ArchiveDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setWindowTitle(L("上传历史库", "Upload archive"))
        self.resize(990, 560)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        filters = QHBoxLayout()
        layout.addLayout(filters)
        self.mode = QComboBox()
        self.mode.addItems([L("文件", "Files"), L("执行记录", "Runs"), L("投递尝试", "Attempts")])
        filters.addWidget(self.mode)
        self.fields = []
        for hint in (
            L("文件、目录或任务", "Path / task"),
            "Account",
            "Chat ID",
            "Topic ID",
            L("起始日期", "From YYYY-MM-DD"),
            L("截止日期", "To YYYY-MM-DD"),
        ):
            field = QLineEdit()
            field.setPlaceholderText(hint)
            field.returnPressed.connect(self.search)
            self.fields.append(field)
            filters.addWidget(field)
        self.table = QTableWidget()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(lambda *_: self.details())
        layout.addWidget(self.table)
        line = QHBoxLayout()
        layout.addLayout(line)
        self.offset = 0
        for title, action in [
            (L("查询", "Search"), self.search),
            ("‹", self.previous),
            ("›", self.next),
            (L("详情 / 消息", "Details / message"), self.details),
            (L("重新扫描来源", "Rescan source"), self.recreate),
            ("CSV", self.export),
        ]:
            button = QPushButton(title)
            button.clicked.connect(action)
            line.addWidget(button)
        self.note = QLabel()
        line.addWidget(self.note)
        self.mode.currentIndexChanged.connect(self.search)
        self.search()

    def query(self):
        mode = self.mode.currentIndex()
        sql = [
            "SELECT sent, account, chat, topic, path, size, mid, task, album FROM upload_file_history",
            """SELECT coalesce(json_extract(payload,'$.finished_at'),'') AS sent,
            json_extract(payload,'$.account_id') AS account,json_extract(payload,'$.target.chat_id') AS chat,
            json_extract(payload,'$.target.forum_topic_id') AS topic,json_extract(payload,'$.source_dir') AS path,
            json_extract(payload,'$.outcome'),json_extract(payload,'$.task_id') AS task,payload FROM upload_runs""",
            """SELECT updated AS sent,json_extract(evidence,'$.account_id') AS account,
            json_extract(evidence,'$.chat_id') AS chat,json_extract(evidence,'$.forum_topic_id') AS topic,
            album AS path,status,task,evidence FROM delivery_attempts""",
        ][mode]
        values = []
        filters = []
        for field, column in zip(self.fields, ["path", "account", "chat", "topic", "start", "end"]):
            value = field.text().strip()
            if not value:
                continue
            if column == "path":
                filters.append("(instr(lower(path),lower(?)) OR instr(task,?))")
                values.extend([value, value])
            elif column in ("start", "end"):
                filters.append("date(sent,'localtime')" + (">=" if column == "start" else "<=") + "date(?)")
                values.append(value)
            else:
                filters.append(f"cast({column} as text)=?")
                values.append(value)
        return sql + (" WHERE " + " AND ".join(filters) if filters else "") + " ORDER BY rowid DESC", values

    def search(self):
        self.offset = 0
        self.refresh()

    def previous(self):
        self.offset = max(0, self.offset - 200)
        self.refresh()

    def next(self):
        if len(self.rows) == 200:
            self.offset += 200
            self.refresh()

    def refresh(self):
        sql, params = self.query()
        with database().read() as db:
            cursor = db.execute(sql + " LIMIT 200 OFFSET ?", [*params, self.offset])
            self.rows = cursor.fetchall()
            self.columns = [c[0] for c in cursor.description]
        self.table.clear()
        self.table.setColumnCount(len(self.columns))
        self.table.setHorizontalHeaderLabels(self.columns)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            for col, value in enumerate(row):
                self.table.setItem(
                    index, col, QTableWidgetItem(str(value if value is not None else "")[:280])
                )
        self.table.setColumnWidth(0, 195)
        self.table.setColumnWidth(4, 300)
        self.note.setText(f"{self.offset + 1 if self.rows else 0} – {self.offset + len(self.rows)}")
        self.summary.setText(
            L("最近 31 天 · 日期 / 文件 / 源文件 MiB  ", "Last 31 days · date / files / source MiB  ")
            + "    ".join(f"{d} / {n} / {(s or 0) / 2**20:.1f}" for d, n, s in stats())
        )

    def details(self):
        i = self.table.currentRow()
        if i < 0:
            return
        row = self.rows[i]
        if self.mode.currentIndex() == 0 and row[6] and row[2]:
            self.accept()
            self.page.message_requested.emit(
                dict(
                    account_id=row[1],
                    target=dict(
                        chat_id=row[2],
                        forum_topic_id=row[3],
                        target_mode="forum_topic" if row[3] else "channel",
                    ),
                ),
                row[6],
                False,
            )
        else:
            box = QMessageBox(self)
            box.setText(str(row[4]))
            box.setDetailedText(str(row[-1]))
            box.exec()

    def recreate(self):
        i = self.table.currentRow()
        if i >= 0 and self.mode.currentIndex() == 1:
            self.accept()
            self.page.rescan_requested.emit(json.loads(self.rows[i][-1]))

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "CSV", "uploads.csv", "*.csv")
        if not path:
            return
        from .target_lookup import TargetLookupWorker
        query = self.query()
        columns = tuple(self.columns)
        progress = QProgressDialog(L("正在导出全部匹配记录…","Exporting all matches…"),
                                   L("取消","Cancel"),0,0,self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setAutoClose(False)
        worker = TargetLookupWorker(lambda stop: export_rows(path,query,columns,stop), self)
        progress.canceled.connect(worker.request_stop)
        worker.finished.connect(progress.accept)
        worker.start()
        progress.exec()
        if not worker.isFinished():
            worker.request_stop()
            worker.wait()
        worker.deleteLater()
        progress.deleteLater()
        if worker.error and not worker.cancelled.is_set():
            QMessageBox.warning(self, "CSV", str(worker.error))


def export_rows(path, query, columns, stop):
    temp = None
    try:
        with database().read() as db, NamedTemporaryFile(mode="w",dir=Path(path).parent,delete=False,
                                                        newline="",encoding="utf-8-sig") as file:
            temp = Path(file.name)
            db.set_progress_handler(lambda: int(stop()), 1000)
            writer = csv.writer(file)
            writer.writerow(columns)
            for row in db.execute(*query):
                if stop():
                    return
                writer.writerow(["'" + v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@"))
                                 else v for v in row])
        if not stop():
            os.replace(temp,path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
