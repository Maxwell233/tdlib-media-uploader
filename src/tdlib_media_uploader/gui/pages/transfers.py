"""Download and forwarding workspaces sharing the message page's TDLib lease."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import Qt, QUrl, Signal, QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QProgressBar,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ...config import paths
from ...i18n import label as L
from ...telegram import transfers
from ...telegram import forward_plan
from ..dialogs import forward_options
from ..dialogs.transfer_detail import describe_status, details, status
from ...telegram.media_download import CONTENT_TYPE_LABELS, sanitize_filename


def action(layout, title, slot):
    button = QPushButton(title)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return button


def line(layout, *controls):
    row = QHBoxLayout()
    for control in controls:
        row.addWidget(control)
    layout.addLayout(row)
    return row


def destination(target):
    return f"{target.get('name', '')} · {target['chat_id']} / {target.get('forum_topic_id', 0)}"


class TransferPage(QWidget):
    updated = Signal(object)

    def __init__(self, owner, download):
        super().__init__()
        self.owner = owner
        self.download = download
        self.mode = "download" if download else "forward"
        self._journal = None
        self.account = self.source = None
        self.results = []
        self.checked = set()
        self.shown = {}
        self.generation = 0
        self.key = "preferences-" + self.mode
        try:
            cfg = owner.records.get(self.key)
        except (OSError, RuntimeError, ValueError, KeyError):
            cfg = {}
        body = QVBoxLayout(self)
        self.types = QComboBox()
        self.types.addItem(L("全部媒体", "All media"), "")
        for key, name in CONTENT_TYPE_LABELS.items():
            self.types.addItem(L(name, key[7:]), key)
        self.types.currentIndexChanged.connect(self.invalidate)
        if download:
            self.directory = QLineEdit(
                cfg.get("directory", str(Path.home() / "Downloads"))
            )
            self.parallel = QSpinBox()
            self.parallel.setRange(1, 8)
            self.parallel.setValue(cfg.get("concurrent", 2))
            self.parallel.setPrefix(L("并发 ", "Parallel "))
            self.group = QCheckBox(L("按来源分目录", "Source folders"))
            self.group.setChecked(cfg.get("group", True))
            self.skip = QCheckBox(L("跳过已验证文件", "Skip verified"))
            self.skip.setChecked(cfg.get("skip", True))
            bar = line(body, self.directory)
            action(bar, L("选择目录", "Folder"), self.pick)
            action(bar, L("打开目录", "Open"), self.open)
            line(body, self.types, self.parallel, self.group, self.skip)
        else:
            self.method = QComboBox()
            for title, value in [
                (L("原样转发", "Forward"), "forward"),
                (L("副本", "Copy"), "copy"),
                (L("自动回退", "Auto fallback"), "auto"),
            ]:
                self.method.addItem(title, value)
            self.method.setCurrentIndex(
                max(0, self.method.findData(cfg.get("mode", "auto")))
            )
            self.remove = QCheckBox(L("副本去掉说明", "Remove caption on copy"))
            self.remove.setChecked(cfg.get("remove_caption", False))
            self.method.currentIndexChanged.connect(self.update_mode)
            self.update_mode()
            self.pace = QComboBox()
            self.pace.addItems(
                [L("快速", "Fast"), L("均衡", "Balanced"), L("保守", "Slow"), L("自定义", "Custom")]
            )
            self.pace.setCurrentIndex(cfg.get("pace", 1))
            self.dest = QComboBox()
            for zh, en in [
                ("频道", "Channel"),
                ("超级群", "Group"),
                ("群组话题", "Topic"),
                ("普通会话", "Chat"),
            ]:
                self.dest.addItem(L(zh, en), zh)
            self.target = None
            self.label = QLineEdit()
            self.label.setReadOnly(True)
            self.dest.currentIndexChanged.connect(self.reset_target)
            bar = line(body, self.dest, self.label)
            action(bar, L("选择目标", "Destination"), self.pick)
            self.whole = QCheckBox(L("整组选中扫描结果", "Include scanned album members"))
            self.whole.toggled.connect(self.changed)
            line(body, self.method, self.remove, self.pace, self.whole)
            self.custom_batch = QSpinBox()
            self.custom_batch.setRange(1, 50)
            self.custom_batch.setValue(cfg.get("custom_batch", 5))
            self.custom_batch.setPrefix(L("每批最多 ", "Batch max "))
            self.custom_delay = QDoubleSpinBox()
            self.custom_delay.setRange(0.1, 60)
            self.custom_delay.setSingleStep(0.1)
            self.custom_delay.setValue(cfg.get("custom_delay", 0.6))
            self.custom_delay.setPrefix(L("间隔 ", "Delay "))
            self.custom_delay.setSuffix(" s")
            self.bundle = QCheckBox(L("按目标重组照片和视频", "Regroup photos/videos by target"))
            self.bundle_size = QSpinBox()
            self.bundle_size.setRange(2, 10)
            self.bundle_size.setValue(10)
            self.bundle_size.setEnabled(False)
            self.bundle.toggled.connect(self.bundle_size.setEnabled)
            line(body, self.bundle, self.bundle_size, self.custom_batch, self.custom_delay)
            for box in (self.custom_batch, self.custom_delay):
                self.pace.currentIndexChanged.connect(lambda index, w=box: w.setVisible(index == 3))
                box.setVisible(self.pace.currentIndex() == 3)
        extras = line(body)
        self.restart = QCheckBox(L("忽略扫描断点", "Fresh scan"))
        extras.addWidget(self.restart)
        self.protection = QLabel()
        self.protection.setToolTip(
            L(
                "仅显示来源聊天的保护状态。执行时逐条检查消息和文件。",
                "Chat-level flag only. Each message and file is checked when the job runs.",
            )
        )
        extras.addWidget(self.protection)
        extras.addStretch()
        action(extras, L("详情", "Details"), self.show_details)
        action(extras, L("粘贴消息链接", "Paste message links"), self.paste_links)
        if not download:
            self.rules_button = action(
                extras, L("路由与编辑", "Routing and edits"), self.configure
            )
            action(extras, L("编辑单条", "Edit one"), self.edit_current)
        self.meter = QProgressBar()
        self.meter.setRange(0, 1000)
        self.meter.hide()
        body.addWidget(self.meter)
        self.updated.connect(self.show_progress, Qt.ConnectionType.QueuedConnection)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(
            [
                L("消息 / 相册", "Message / album"),
                L("时间", "Time"),
                L("类型", "Type"),
                L("文件或正文", "File or text"),
                "MiB",
                L("进度", "Progress"),
            ]
        )
        self.tree.setColumnWidth(0, 145)
        self.tree.setColumnWidth(1, 130)
        self.tree.setColumnWidth(2, 75)
        self.tree.setColumnWidth(3, 240)
        self.tree.itemChanged.connect(self.changed)
        self.tree.setColumnWidth(5, 180)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemDoubleClicked.connect(self.double_click)
        body.addWidget(self.tree, 1)
        self.page = QSpinBox()
        self.page.valueChanged.connect(self.render_rows)
        bar = line(body, self.page)
        action(bar, L("全部勾选", "All"), lambda: self.select("all"))
        action(bar, L("清空选择", "None"), lambda: self.select("none"))
        bar.addStretch()
        action(bar, L("队列 / 继续", "Queue / resume"), self.queue)
        self.go = action(
            bar,
            L("下载所选", "Download") if download else L("转发所选", "Forward"),
            self.submit,
        )
        self.go.setObjectName("primaryButton")
        self.invalidate()

    @property
    def journal(self):
        if self._journal is None:
            self._journal = transfers.Journal(paths.DATA_DIR / "transfers.sqlite3")
        return self._journal

    def reset_target(self):
        self.target = None
        self.label.clear()

    def pick(self):
        if self.download:
            path = QFileDialog.getExistingDirectory(
                self, L("选择目录", "Choose folder"), self.directory.text()
            )
            if path:
                self.directory.setText(path)
        else:
            self.owner._pick(False, transfer=self)

    def open(self):
        path = Path(self.directory.text()).expanduser()
        if path.is_absolute() and path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def paste_links(self):
        if not self.owner.source:
            self.owner.status.setText(
                L("请先选择链接所属来源", "Select the source chat first")
            )
            return
        text, ok = QInputDialog.getMultiLineText(
            self,
            L("按消息链接读取", "Load message links"),
            L(
                "逐行粘贴当前来源的 Telegram 消息链接，仅加载链接所指消息。",
                "One Telegram link per line from this source. Only linked messages are loaded.",
            ),
        )
        links = list(dict.fromkeys(x.strip() for x in text.splitlines() if x.strip()))
        if ok and links:
            self.scan(self.owner.source, dict(links=links, single=True))

    def rule_key(self):
        if self.source is None:
            raise ValueError(L("请重新扫描", "Scan again"))
        return f"routing-{self.account}-{self.source['chat_id']}-{self.source.get('forum_topic_id', 0)}"

    def update_mode(self):
        self.remove.setEnabled(self.method.currentData() != "forward")

    def allow_edits(self):
        if self.method.currentData() == "forward":
            self.method.setCurrentIndex(self.method.findData("auto"))

    def double_click(self, row, column):
        if self.download or row.childCount() or column == 5:
            self.show_details()
        else:
            self.edit_current()

    def show_details(self):
        row = self.tree.currentItem()
        if row is None:
            self.owner.status.setText(
                L("请先选择消息或相册", "Select a message or album")
            )
            return
        group = row.parent() or row
        items = [
            group.child(n).data(0, Qt.ItemDataRole.UserRole)
            for n in range(group.childCount())
        ]
        details(self, items or [row.data(0, Qt.ItemDataRole.UserRole)])

    def edit_current(self):
        row = self.tree.currentItem()
        if row and row.data(0, Qt.ItemDataRole.UserRole):
            forward_options.edit_one(self, row.data(0, Qt.ItemDataRole.UserRole))
        else:
            self.owner.status.setText(
                L(
                    "请选择一条消息，展开相册可选择成员。",
                    "Select a message. Expand an album to pick a member.",
                )
            )

    def configure(self):
        if not self.source:
            return
        dialog = forward_options.RulesDialog(self)
        if dialog.exec():
            self.show_rules()
        dialog.deleteLater()

    def show_rules(self):
        self.rules_button.setText(
            L("路由与编辑", "Routing and edits") + f" ({len(self.rules)})"
        )
        self.rules_button.setEnabled(bool(self.source))

    def invalidate(self):
        self.meter.hide()
        self.ticks = {}
        self.outcomes = {}
        self.active_task = None
        self.protection.clear()
        self.generation += 1
        self.account = self.source = None
        self.results = []
        self.checked.clear()
        self.shown.clear()
        self.tree.clear()
        self.go.setEnabled(False)
        self.groups = []
        self.overrides = {}
        self.rules = []
        self.editor = {}
        self.skip_unmatched = False
        if not self.download:
            self.show_rules()

    def scan(self, source, options):
        self.invalidate()
        token = self.generation
        kind = self.types.currentData()
        frozen = dict(source)
        restart = self.restart.isChecked()
        completed_scans = []

        def done(data):
            if token != self.generation or self.owner.source != frozen:
                return
            self.account, self.results, protected, caption_limit = data
            self.owner.caption_limit = caption_limit
            if protected is not None:
                self.protection.setText(
                    L("受保护聊天", "Protected chat")
                    if protected
                    else L("普通聊天", "Standard chat")
                )
            self.source = frozen
            if not self.download:
                try:
                    settings = self.owner.records.get(self.rule_key())
                except ValueError:
                    settings = {}
                self.rules = settings.get("rules", [])
                self.editor = settings.get("editor", {})
                self.skip_unmatched = settings.get("skip_unmatched", False)
                self.show_rules()
            groups = defaultdict(list)
            for item in self.results:
                groups[
                    ("a", item["album"])
                    if item["album"] and not options.get("single")
                    else ("m", item["mid"])
                ].append(item)
            self.groups = list(groups.values())
            self.page.setRange(1, max(1, (len(groups) + 199) // 200))
            self.page.setSuffix(f" / {self.page.maximum()}")
            self.page.setValue(1)
            self.select("none")
            for key in completed_scans:
                self.journal.clear_scan(key)

        def scan_source(client, stop, report):
            from ...telegram.tdlib_common import TDLibError

            try:
                protected = transfers.source_protection(
                    client, frozen["chat_id"], stop, report
                )
            except (OSError, TDLibError):
                if stop():
                    raise
                protected = None
            args = dict(download=self.download, kinds=[kind] if kind else ())
            if options.get("links"):
                data = transfers.linked(
                    client, frozen, options["links"], stop, report, **args
                )
            else:
                data = transfers.scan(client, frozen, stop, report, journal=self.journal, restart=restart, completed_scans=completed_scans, **args, **options)
            return (*data, protected, getattr(client, "caption_length_limit", None) or 1024)

        self.owner._run(scan_source, done)

    def select(self, mode):
        if mode == "invert":
            self.checked = {i["mid"] for i in self.results} - self.checked
        elif mode == "empty":
            self.checked = {i["mid"] for i in self.results if not i["text"].strip()}
        elif mode == "all":
            self.checked = {i["mid"] for i in self.results}
        else:
            self.checked = set()
        self.render_rows()

    def render_rows(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        self.shown = {}
        start = (self.page.value() - 1) * 200
        for items in (
            getattr(self, "groups", [])[start : start + 200] if self.results else []
        ):
            parent: QTreeWidget | QTreeWidgetItem = self.tree
            if len(items) > 1:
                parent = QTreeWidgetItem(self.tree, [f"Album · {len(items)}"])
                parent.setFlags(
                    parent.flags()
                    | Qt.ItemFlag.ItemIsAutoTristate
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
            for i in items:
                value = i["name"] or i["text"]
                if str(i["mid"]) in self.overrides:
                    value = L("已编辑 · ", "Edited · ") + self.overrides[str(i["mid"])]
                kind = i["kind"][7:]
                row = QTreeWidgetItem(
                    parent,
                    [
                        str(i["mid"]),
                        datetime.fromtimestamp(i["date"]).strftime("%Y-%m-%d %H:%M"),
                        L(CONTENT_TYPE_LABELS.get(i["kind"], kind), kind),
                        value[:120],
                        f"{i['size'] / 2**20:.1f}",
                    ],
                )
                row.setData(0, Qt.ItemDataRole.UserRole, i)
                row.setToolTip(3, value)
                row.setCheckState(
                    0,
                    Qt.CheckState.Checked
                    if i["mid"] in self.checked
                    else Qt.CheckState.Unchecked,
                )
                self.shown[i["mid"]] = row
        self.paint_ticks()
        self.tree.blockSignals(False)
        self.changed()

    def selected_items(self):
        items = [i for i in self.results if i["mid"] in self.checked]
        if self.download or not self.whole.isChecked():
            return items
        albums = {i["album"] for i in items if i["album"]}
        return [i for i in self.results if i["mid"] in self.checked or i["album"] in albums]

    def changed(self, *_):
        for mid, row in self.shown.items():
            (
                self.checked.add
                if row.checkState(0) == Qt.CheckState.Checked
                else self.checked.discard
            )(mid)
        self.go.setEnabled(bool(self.checked))
        count = len(self.checked)
        extra = 0
        if not self.download and self.whole.isChecked():
            extra = len(self.selected_items()) - count
        status_text = L("已选 ", "Selected ") + f"{count} / {len(self.results)}"
        if extra:
            status_text += L(" · 整组补选 ", " · Album additions ") + str(extra)
        self.owner.status.setText(status_text)
        self.owner.page_number.hide()

    def submit(self):
        try:
            items = self.selected_items()
            if not items or self.source != self.owner.source:
                raise ValueError(L("请重新扫描", "Scan again"))
            if self.download:
                root = Path(self.directory.text().strip()).expanduser()
                if not root.is_absolute():
                    raise ValueError(L("请选择绝对路径", "Choose an absolute path"))
                cfg = dict(
                    directory=str(root),
                    concurrent=self.parallel.value(),
                    mode=self.mode,
                    group=self.group.isChecked(),
                    skip=self.skip.isChecked(),
                )
                folder = (
                    root / sanitize_filename(destination(self.source).replace("/", "-"))
                    if cfg["group"]
                    else root
                )
                options = dict(cfg, directory=str(folder))
            else:
                speed = self.pace.currentIndex()
                batch, interval = [(10, 0.2), (5, 0.6), (2, 1.2),
                                   (self.custom_batch.value(), self.custom_delay.value())][speed]
                cfg = dict(
                    mode=self.method.currentData(),
                    remove_caption=self.remove.isEnabled() and self.remove.isChecked(),
                    pace=speed, custom_batch=self.custom_batch.value(),
                    custom_delay=self.custom_delay.value(),
                )
                count = len(items)
                items = forward_plan.plan(
                    items,
                    self.target,
                    self.rules,
                    self.editor,
                    self.overrides,
                    remove=cfg["remove_caption"],
                    skip_unmatched=self.skip_unmatched,
                    caption_limit=self.owner.caption_limit,
                    text_limit=self.owner.text_limit,
                )
                if self.bundle.isChecked():
                    if cfg["mode"] == "forward":
                        raise ValueError(L("重组需要副本或自动回退", "Regrouping requires Copy or Auto"))
                    items = forward_plan.regroup(items, self.bundle_size.value())
                if cfg["mode"] == "forward" and any("out" in i for i in items):
                    raise ValueError(
                        L(
                            "编辑内容需要选择副本或自动回退",
                            "Select Copy or Auto for edited messages",
                        )
                    )
                options = dict(
                    cfg,
                    target=dict(self.target or items[0]["destination"]),
                    batch=batch,
                    interval=interval,
                    fallback=cfg["mode"] == "auto",
                    skipped=count - len(items),
                    routed=bool(self.rules),
                )
            options.update(source=dict(self.source), account=self.account)
            if not self.confirm(options, items):
                return
            self.owner.records.save("preferences", dict(cfg, id=self.key))
            self.start(self.journal.add(options, items))
        except Exception as exc:
            self.owner.status.setText(str(exc))

    def confirm(self, job, items):
        if not self.download:
            return forward_options.preview(self, job, items)
        target = job["directory"]
        detail = f"{job['account']} · {destination(job['source'])}\n→ {target}\n{job['mode']} · {len(items)}"
        return (
            QMessageBox.question(
                self,
                L("确认任务", "Confirm task"),
                detail,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def paint_ticks(self, changed=None):
        # A completion can arrive for every file. Avoid repainting 200 groups per event.
        albums: dict[int, QTreeWidgetItem] = {}
        for mid in self.shown if changed is None else changed:
            row = self.shown.get(mid)
            if row is None:
                continue
            state, text, tip = describe_status(self, mid)
            row.setText(5, text)
            row.setToolTip(5, tip or text)
            row.setData(5, Qt.ItemDataRole.UserRole, state)
            parent = row.parent()
            if parent:
                albums[id(parent)] = parent
        for parent in albums.values():
            states = [
                child.data(5, Qt.ItemDataRole.UserRole)
                for n in range(parent.childCount())
                if (child := parent.child(n)) is not None
            ]
            completed, failed = states.count("done"), states.count("failed")
            label = f"{completed} / {parent.childCount()}"
            if failed:
                label += " · " + status("failed") + f" {failed}"
            parent.setText(5, label)

    def show_progress(self, data):
        token, kind, payload = data
        if token != self.active_task:
            return
        changed = None
        if kind == "progress":
            current, total, speed, updates = payload
            self.meter.show()
            self.meter.setRange(0, 1000 if total else 0)
            if total:
                self.meter.setValue(min(1000, int(1000 * current / total)))
                self.meter.setFormat(
                    f"%p%  ·  {current / 2**20:.1f} / {total / 2**20:.1f} MiB  ·  {speed / 2**20:.2f} MiB/s"
                )
            if not self.matching_task:
                return
            self.ticks.update(updates)
            changed = updates.keys()
        elif kind == "status" and self.matching_task:
            mid, state, detail, retries = payload
            self.outcomes[mid] = (state, detail, retries)
            changed = (mid,)
        elif kind == "finished":
            self.active_task = None
            self.meter.hide()
            if self.matching_task:
                for mid, state, detail in payload:
                    count = self.outcomes.get(mid, ("", "", 0))[2]
                    self.outcomes[mid] = (state, detail, count)
        with QSignalBlocker(self.tree):
            self.paint_ticks(changed)

    def start(self, job):
        def done(result):
            self.owner.status.setText(
                "  ·  ".join(f"{status(k)} {v}" for k, v in result.items())
            )

        self.ticks = {}
        self.outcomes = {}
        self.meter.hide()
        with QSignalBlocker(self.tree):
            self.paint_ticks()
        journal = self.journal
        token = (job["id"], self.generation, object())
        self.active_task = token
        self.matching_task = (
            job["source"] == self.source and job["account"] == self.account
        )

        def run(client, stop, report):
            try:
                return transfers.run(
                    client,
                    journal,
                    job,
                    stop,
                    report,
                    on_progress=lambda *args: self.updated.emit(
                        (token, "progress", args)
                    ),
                    on_status=lambda *args: self.updated.emit((token, "status", args)),
                )
            finally:
                # The worker may finish by cancellation, bypassing the success callback.
                rows = journal.results(job)
                self.updated.emit((token, "finished", rows))

        self.owner._run(run, done)
        if self.owner.worker:
            self.owner.stop.setText(L("暂停任务", "Pause job"))

    def queue(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(
            L(
                "下载队列" if self.download else "转发队列",
                "Downloads" if self.download else "Forwards",
            )
        )
        dialog.resize(850, 510)
        body = QVBoxLayout(dialog)
        jobs = QComboBox()
        body.addWidget(jobs)
        for job, stamp in self.journal.list(self.mode):
            dest = job.get("directory") or destination(job["target"])
            if job.get("routed"):
                dest = L("按规则分配，见下方目标列", "Routed, see destinations below")
            jobs.addItem(
                f"{datetime.fromtimestamp(stamp):%m-%d %H:%M} · {job['account']} · {destination(job['source'])} → {dest}",
                job,
            )
        view = QTreeWidget()
        view.setHeaderLabels(
            [
                "ID",
                L("消息", "Message"),
                L("状态", "State"),
                L("路径、回执或原因", "Path, receipt or error"),
                L("目标", "Destination"),
            ]
        )
        view.setColumnWidth(1, 205)
        view.setColumnWidth(3, 210)
        body.addWidget(view)

        def refresh():
            view.clear()
            if jobs.currentData():
                for i, state, detail, remote, _ in self.journal.rows(
                    jobs.currentData()
                ):
                    row = QTreeWidgetItem(
                        view,
                        [
                            str(i["mid"]),
                            (i["name"] or i["text"])[:120],
                            status(state),
                            detail or str(remote or ""),
                            jobs.currentData().get("directory")
                            or destination(
                                i.get("destination") or jobs.currentData()["target"]
                            ),
                        ],
                    )
                    row.setToolTip(3, detail)
                    row.setData(0, Qt.ItemDataRole.UserRole, (i, state))

        jobs.currentIndexChanged.connect(refresh)
        refresh()

        def resume():
            job = jobs.currentData()
            if not job:
                return
            rows = self.journal.rows(job)
            if self.download:
                items = [i for i, *_ in rows]
            else:
                items, partial = forward_plan.resume_items(rows)
                if partial:
                    answer = QMessageBox.question(
                        dialog, L("部分送达", "Partial delivery"),
                        L("是否将部分送达相册的剩余成员逐条重试？选择否将跳过这些相册，继续其他消息。",
                          "Retry remaining album members individually? No skips these albums and continues other messages."),
                        QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
                    if answer == QMessageBox.Cancel:
                        return
                    if answer == QMessageBox.Yes:
                        items, _ = forward_plan.resume_items(rows, True)
                        job = dict(job, retry_partial={i["mid"] for i in items if len(i.get("bundle", ())) == 1})
                # Unknown receipts can still settle during resume. Show the original members.
                unresolved = {i["mid"] for i, state, *_ in rows if state == "unknown"}
                if unresolved:
                    job = dict(job, review_count=len(unresolved))
                items.extend(i for i, state, *_ in rows if state != "done" and
                             not unresolved.isdisjoint(i.get("bundle") or [i["mid"]]))
            if items and self.confirm(job, items):
                dialog.accept()
                self.start(job)

        def resolve(sent):
            row = view.currentItem()
            if not row:
                return
            item, state = row.data(0, Qt.ItemDataRole.UserRole)
            if (
                state == "unknown"
                and QMessageBox.question(
                    dialog,
                    L("人工核对", "Review"),
                    L(
                        "已在目标会话核实此消息的发送结果？错误标为未发送可能造成重复。",
                        "Verified in the destination? An incorrect retry may duplicate the message.",
                    ),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                == QMessageBox.Yes
            ):
                self.journal.update(
                    jobs.currentData(),
                    item,
                    "done" if sent else "pending",
                    L("人工核对", "Reviewed"),
                )
                refresh()

        bar = line(body)
        if not self.download:
            action(bar, L("确认已发", "Mark sent"), lambda: resolve(True))
            action(bar, L("确认未发", "Mark unsent"), lambda: resolve(False))
        bar.addStretch()
        action(bar, L("继续 / 重试失败项", "Resume / retry failed"), resume)
        dialog.exec()
        dialog.deleteLater()
