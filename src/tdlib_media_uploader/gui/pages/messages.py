"""Message management. Workers borrow the application's existing Telegram session."""

from PySide6.QtCore import QDate, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from ...config import paths
from ...config.snapshot import snapshot_config
from ...telegram import message_actions as actions
from ...telegram.catalog import caption_change, entry, pages_for
from ...telegram.message_history import read_groups
from .. import config_service
from ..components.primitives import PageHeader
from ..dialogs.target_picker import TargetPicker
from ..events import AuthBridge, GuiConsoleUI
from ..rich_preview import show_formatted
from ..target_lookup import TargetLookupWorker
from ..theme import SPACE


def combo(*values):
    box = QComboBox()
    box.addItems(values)
    return box


def button(label, fn, primary=False):
    btn = QPushButton(label)
    btn.setObjectName("primaryButton" if primary else "secondaryButton")
    btn.clicked.connect(fn)
    return btn


def row(layout, *widgets):
    line = QHBoxLayout()
    for widget in widgets:
        if widget is None:
            line.addStretch()
        elif isinstance(widget, str):
            line.addWidget(QLabel(widget))
        else:
            line.addWidget(widget)
    layout.addLayout(line)


def table(headers):
    view = QTableWidget(0, len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.verticalHeader().hide()
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    view.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    view.setMinimumHeight(155)
    return view


def cell(value, editable=False):
    item = QTableWidgetItem(str(value))
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    item.setToolTip(str(value))
    return item


def destination(target):
    topic = target.get("forum_topic_id")
    return f"{target.get('name', '')} · {target['chat_id']}" + (f" / {topic}" if topic else "")


def same_place(a, b):
    return a["chat_id"] == b["chat_id"] and a.get("forum_topic_id", 0) == b.get("forum_topic_id", 0)


class MessagesPage(QWidget):
    progress = Signal(str)

    def __init__(self, window):
        super().__init__()
        self.host = window
        self.records = actions.Records(paths.DATA_DIR / "messages.sqlite3")
        self.worker = self.source = self.target = self.account = None
        self.groups = []
        self.drafts = {}
        self.checked = {}
        self.rows = []
        self.text_limit, self.caption_limit = 4096, 1024
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        header = PageHeader("工作区", "消息管理", "读取 Telegram 历史，生成目录或整理视频标题。")
        self.stop = button("停止", self.cancel)
        self.stop.setEnabled(False)
        header.actions.addWidget(self.stop)
        layout.addWidget(header)
        self.panel = QWidget()
        layout.addWidget(self.panel, 1)
        body = QVBoxLayout(self.panel)
        body.setContentsMargins(0, 0, 0, 0)
        self.source_mode = combo("频道", "超级群", "群组话题")
        self.source_label = QLineEdit()
        self.source_label.setReadOnly(True)
        self.source_label.setPlaceholderText("选择来源，首次使用可在选择窗口登录")
        self.source_mode.currentIndexChanged.connect(self._clear_source)
        row(body, "来源", self.source_mode, button("选择来源", lambda: self._pick(True)), self.source_label)
        self.scope = combo("最近 N 组", "日期范围", "全部历史")
        self.maximum = QSpinBox()
        self.maximum.setRange(1, 100000)
        self.maximum.setValue(100)
        self.start = QDateEdit(QDate.currentDate().addMonths(-1))
        self.end = QDateEdit(QDate.currentDate())
        for field in (self.start, self.end):
            field.setCalendarPopup(True)
            field.setDisplayFormat("yyyy-MM-dd")
            field.dateChanged.connect(self._invalidate)
        self.maximum.valueChanged.connect(self._invalidate)
        self.scope.currentIndexChanged.connect(self._invalidate)
        self.split = QCheckBox("按单条消息")
        self.split.setToolTip("将相册拆成独立目录条目。批量改标题须按整组扫描。")
        self.split.toggled.connect(self._invalidate)
        row(body, self.scope, self.maximum, self.start, self.end, self.split, None,
            button("扫描历史", self._scan, True))
        self.kind = combo("全部媒体", "视频", "图片", "混合")
        self.titles = combo("全部标题", "有标题", "无标题")
        self.order = combo("时间升序", "时间降序")
        row(body, self.kind, self.titles, self.order, None, button("全选", lambda: self._select("all")),
            button("反选", lambda: self._select("invert")), button("仅选空标题", lambda: self._select("empty")))
        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 1)
        self.catalog = table(["日期", "媒体", "目录标题（双击编辑）", "链接"])
        self.catalog.itemChanged.connect(self._remember)
        self.edits = table(["日期", "原始标题", "新标题", "状态"])
        self.edits.itemChanged.connect(self._remember)
        self.history = table(["时间", "账号", "会话 / 消息", "操作"])
        self._catalog_tab()
        self._edit_tab()
        history = self._tab("操作记录", self.history)
        row(history, button("刷新", self._history), button("增量更新", self._increment),
            button("关闭自动更新", self._disable_auto), None, button("恢复原标题", self._restore))
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.progress.connect(self.status.setText, Qt.ConnectionType.QueuedConnection)
        self.tabs.currentChanged.connect(self._refresh)
        for field in (self.kind, self.titles, self.order, self.fallback):
            field.currentIndexChanged.connect(self._refresh)
        self._invalidate()
        try:
            settings = self.records.list("settings", 1)
            if settings:
                self._load_settings(settings[0])
        except Exception as exc:
            self.status.setText(f"消息设置加载失败 · {exc}")

    def _tab(self, name, view):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.addWidget(view, 1)
        self.tabs.addTab(widget, name)
        return layout

    def _catalog_tab(self):
        layout = self._tab("目录生成", self.catalog)
        self.group = combo("相册", "日期", "月份", "话题")
        self.group.currentIndexChanged.connect(self._refresh)
        self.fallback = combo("用文件名", "用日期和 ID", "跳过")
        self.heading = QLineEdit("媒体目录")
        row(layout, "分组", self.group, "缺标题", self.fallback, "目录名", self.heading)
        self.template = QLineEdit("{index}. {title}")
        self.template.setToolTip("{index} {title} {date} {filename} {video_count} {photo_count} {duration} {topic} {link}")
        row(layout, "条目模板", self.template, button("保存规则", self._save_settings))
        self.dest_mode = combo("原会话", "频道", "超级群", "群组话题", "普通会话")
        self.dest_mode.currentIndexChanged.connect(self._clear_target)
        self.dest_label = QLineEdit()
        self.dest_label.setReadOnly(True)
        self.choose_target = button("选择目标", lambda: self._pick(False))
        row(layout, "发送到", self.dest_mode, self.choose_target, self.dest_label)
        self._clear_target()
        self.auto = QCheckBox("上传后自动增量更新")
        self.auto.setToolTip("仅同一来源和目标可用。按筛选条件加入之后的所有新增媒体，新增分页需人工确认。")
        row(layout, self.auto, None, button("更新已有目录", lambda: self._preview(True)),
            button("预览并发送", lambda: self._preview(False), True))

    def _edit_tab(self):
        layout = self._tab("视频标题管理", self.edits)
        self.policy = combo("仅补空标题", "追加", "替换")
        self.style = combo("首个文件名", "全部文件名", "编号清单", "自定义模板")
        self.style.setCurrentIndex(2)
        self.pattern = QLineEdit("{numbered_filenames}")
        self.pattern.setToolTip(r"{first_filename} {filenames} {numbered_filenames} {date} {video_count} {duration}，用 \n 换行")
        self.pattern.setReadOnly(True)
        self.style.currentIndexChanged.connect(self._style)
        self.policy.currentIndexChanged.connect(self._refresh)
        self.pattern.editingFinished.connect(self._refresh)
        row(layout, self.policy, self.style, self.pattern)
        row(layout, button("保存规则", self._save_settings), None,
            button("预览并修改", self._apply, True))

    def _style(self, index):
        self.pattern.setReadOnly(index != 3)
        if index < 3:
            self.pattern.setText(("{first_filename}", "{filenames}", "{numbered_filenames}")[index])
        self._refresh()

    def _settings(self):
        return dict(group="单条消息" if self.split.isChecked() else self.group.currentText(),
                    descending=bool(self.order.currentIndex()), heading=self.heading.text().strip(),
                    template=self.template.text(), fallback=("filename", "date", "skip")[self.fallback.currentIndex()],
                    kind=self.kind.currentText(), titles=self.titles.currentText())

    def _save_settings(self):
        try:
            self.records.save("settings", dict(self._settings(), id="settings", policy=self.policy.currentText(),
                                               style=self.style.currentIndex(), pattern=self.pattern.text()))
            self.status.setText("已保存目录模板、筛选与标题规则。")
        except Exception as exc:
            self.status.setText(str(exc))

    def _load_settings(self, data):
        self.split.setChecked(data["group"] == "单条消息")
        self.group.setCurrentText(data["group"])
        self.heading.setText(data["heading"])
        self.template.setText(data["template"])
        self.order.setCurrentIndex(int(data["descending"]))
        self.fallback.setCurrentIndex(("filename", "date", "skip").index(data["fallback"]))
        self.kind.setCurrentText(data["kind"])
        self.titles.setCurrentText(data["titles"])
        self.policy.setCurrentText(data["policy"])
        self.style.setCurrentIndex(data["style"])
        self.pattern.setText(data["pattern"])

    def _clear_target(self):
        self.target = None
        self.dest_label.clear()
        self.choose_target.setEnabled(self.dest_mode.currentIndex() != 0)
        self.dest_label.setPlaceholderText("与来源相同" if not self.dest_mode.currentIndex() else "请选择目标")

    def _clear_source(self):
        self.source = None
        self.source_label.clear()
        self._invalidate()

    def _invalidate(self):
        self.groups = []
        self.drafts.clear()
        self.checked.clear()
        self.account = None
        self.start.setVisible(self.scope.currentIndex() == 1)
        self.end.setVisible(self.scope.currentIndex() == 1)
        self.maximum.setVisible(self.scope.currentIndex() == 0)
        self.group.setEnabled(not self.split.isChecked())
        self.scope.setItemText(0, "最近 N 条" if self.split.isChecked() else "最近 N 组")
        if self.split.isChecked() and self.tabs.currentIndex() == 1:
            self.tabs.setCurrentIndex(0)
        self.tabs.setTabEnabled(1, not self.split.isChecked())
        self._refresh()
        self.status.setText("选择来源和范围后扫描。日期使用本机时区。")

    def _pick(self, source):
        mode = (self.source_mode if source else self.dest_mode).currentText()
        key = {"频道": "channel", "超级群": "supergroup", "群组话题": "forum_topic", "普通会话": "chat"}[mode]
        host = self.host
        picker = TargetPicker(host.telegram_session, config_service.get_config(), host.nav_sidebar.preferences,
                              lambda: host.worker is None, self, target_mode=key)
        host._target_editor_open = True
        try:
            if picker.exec() == QDialog.DialogCode.Accepted:
                target, names = picker.selection
                name = " / ".join(filter(None, (names.get("chat_title"), names.get("topic_name"))))
                value = dict(target, name=name)
                if source:
                    self.source = value
                    self.source_label.setText(destination(value))
                    self._invalidate()
                else:
                    self.target = value
                    self.dest_label.setText(destination(value))
        finally:
            host._target_editor_open = False
            host.queue.schedule()
            picker.deleteLater()

    def _run(self, operation, success, *, writing=False):
        host = self.host
        if self.worker or host.worker or host._cache_clear_worker or host._target_editor_open:
            self.status.setText("请等待当前任务结束")
            return
        from ...telegram.tdlib_common import TDJsonClient

        config = snapshot_config(config_service.get_config(), immutable=True)
        session = host.telegram_session
        expected = session.target_client(config)
        if expected is None:
            self.status.setText("请先在“选择来源”中登录 Telegram。")
            return
        ui = GuiConsoleUI(AuthBridge(), "messages")
        ui.message_added.connect(lambda _, message: self.progress.emit(message))
        ui.auth_bridge.requested.connect(lambda *_: ui.auth_bridge.answer(""))

        def work(cancelled):
            def report(message):
                self.progress.emit(f"已读取 {message} 条消息" if isinstance(message, int) else message)
            with session.acquire(ui, "TDLib Media Uploader", config=config, factory=TDJsonClient) as client:
                if client is not expected:
                    raise RuntimeError("会话已切换，请重新登录并扫描")
                return operation(client, cancelled, report)

        self.worker = TargetLookupWorker(work, self)
        self.ui = ui
        self.success = success
        self.writing = writing
        self.worker.finished.connect(self._finished)
        self.panel.setEnabled(False)
        self.stop.setEnabled(True)
        self.status.setText("正在处理 Telegram 消息…")
        host._update_disconnect_button()
        self.worker.start()

    def cancel(self):
        if self.worker:
            self.worker.request_stop()
            self.ui.request_safe_stop()
            self.status.setText("已请求停止，正在等待当前请求确认…")

    @Slot()
    def _finished(self):
        worker, self.worker = self.worker, None
        self.panel.setEnabled(True)
        self.stop.setEnabled(False)
        self.host._update_disconnect_button()
        try:
            if self.writing:
                self._invalidate()
            if worker.error:
                self.status.setText(str(worker.error))
                self.host.statusBar().showMessage(f"消息管理 · {worker.error}")
            elif worker.cancelled.is_set():
                self.status.setText("任务已停止，已完成的操作保留在操作记录中。")
            else:
                self.success(worker.result)
            if self.tabs.currentIndex() == 2:
                self._history()
        except Exception as exc:
            self.status.setText(str(exc))
        finally:
            worker.deleteLater()
            self.host.queue.schedule()

    def _scan(self):
        if not self.source:
            self.status.setText("请先选择来源")
            return
        scope = self.scope.currentIndex()
        options = dict(maximum=self.maximum.value() if scope == 0 else 0, single=self.split.isChecked())
        if scope == 1:
            options.update(since=self.start.date().toPython(), until=self.end.date().toPython())
            if options["since"] > options["until"]:
                self.status.setText("开始日期不能晚于结束日期")
                return
        source = self.source

        def scan(client, cancelled, progress):
            account = client.request({"@type": "getMe"})["id"]
            limit = client.request({"@type": "getOption", "name": "message_text_length_max"})["value"]
            groups = read_groups(client, source, cancelled, progress=progress, **options)
            return account, groups, int(limit), client.caption_length_limit or 1024

        def show(result):
            self.account, self.groups, self.text_limit, self.caption_limit = result
            if self.tabs.currentIndex() == 2:
                self.tabs.setCurrentIndex(0)
            self._refresh()

        self._invalidate()
        self._run(scan, show)

    def _remember(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key is not None:
            if item.column() == 2:
                self.drafts[key] = item.text()
            elif item.column() == 0:
                self.checked[(self.tabs.currentIndex(), key)] = item.checkState() == Qt.CheckState.Checked

    def _refresh(self):
        tab = self.tabs.currentIndex()
        if tab == 2:
            self._history()
            return
        opts = self._settings()
        filtered = [g for g in self.groups if actions.matches(g, opts)]
        if tab:
            filtered = [g for g in filtered if g.media_kind == "视频"]
        if not opts["descending"]:
            filtered.reverse()
        if tab == 0 and opts["group"] == "话题":
            filtered.sort(key=lambda g: g.first.topic)
        view = self.edits if tab else self.catalog
        blocker = QSignalBlocker(view)
        view.setRowCount(len(filtered))
        self.rows = []
        enabled = 0
        for i, group in enumerate(filtered):
            change = None
            if tab:
                try:
                    change, reason = caption_change(group, self._options(), self.caption_limit)
                except ValueError as exc:
                    reason = str(exc)
                values = ("\n".join(m.text for m in group.items if m.text) or "（空）",
                          change.new["text"] if change else "", reason or "可修改")
                valid = bool(change)
            else:
                title = self.drafts.get(group.first.id, group.label(opts["fallback"]))
                values = (f"{group.media_kind} · {len(group.items)}", title,
                          ("公开" if group.public else "仅成员") if group.link else group.error or "无链接")
                valid = bool(group.link and title)
            self.rows.append((group, change))
            first = cell(group.date)
            first.setData(Qt.ItemDataRole.UserRole, group.first.id)
            selected = self.checked.get((tab, group.first.id), valid)
            first.setCheckState(Qt.CheckState.Checked if selected and (valid or (not tab and group.link)) else Qt.CheckState.Unchecked)
            if not (change if tab else group.link):
                first.setFlags(first.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            view.setItem(i, 0, first)
            for column, value in enumerate(values, 1):
                item = cell(value, editable=not tab and column == 2)
                if column == 2 and not tab:
                    item.setData(Qt.ItemDataRole.UserRole, group.first.id)
                if column == 3 and not tab and group.link:
                    item.setToolTip(group.link)
                view.setItem(i, column, item)
            enabled += valid
        blocker.unblock()
        unit = "条" if self.split.isChecked() else "组"
        self.status.setText(f"扫描 {len(self.groups)} {unit} · 显示 {len(filtered)} {unit} · 可操作 {enabled} {unit}")

    def _options(self):
        return dict(policy=self.policy.currentText(), template=self.pattern.text().replace("\\n", "\n"))

    def _select(self, mode):
        if self.tabs.currentIndex() == 2:
            return
        view = self.edits if self.tabs.currentIndex() else self.catalog
        for i, (group, _) in enumerate(self.rows):
            item = view.item(i, 0)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                check = (not group.title if mode == "empty" else
                         mode == "all" or item.checkState() != Qt.CheckState.Checked)
                item.setCheckState(Qt.CheckState.Checked if check else Qt.CheckState.Unchecked)

    def _confirm(self, title, detail, pages, action):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(640, 500)
        layout = QVBoxLayout(dialog)
        label = QLabel(detail)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        view = QTextEdit()
        view.setReadOnly(True)
        if len(pages) > 1:
            choose = combo(*(f"第 {i+1} 页 / 共 {len(pages)} 页" for i in range(len(pages))))
            choose.currentIndexChanged.connect(lambda i: show_formatted(view, pages[i]))
            layout.addWidget(choose)
        show_formatted(view, pages[0])
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(action)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        confirmed = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return confirmed

    def _preview(self, update):
        target = self.target if self.dest_mode.currentIndex() else self.source
        if not target or not self.account:
            self.status.setText("请先扫描并选择发送目标")
            return
        try:
            opts = self._settings()
            entries = [entry(g, self.catalog.item(i, 2).text(), self.split.isChecked())
                       for i, (g, _) in enumerate(self.rows)
                       if self.catalog.item(i, 0).checkState() == Qt.CheckState.Checked]
            if not entries:
                raise ValueError("请勾选有标题和链接的条目")
            plan = {}
            if update:
                from PySide6.QtWidgets import QInputDialog
                choices = [p for p in self.records.list("catalog") if p["account"] == self.account
                           and same_place(p["source"], self.source) and same_place(p["target"], target)
                           and p["sent"] and not p["pending"]]
                if not choices:
                    raise ValueError("没有同账号、来源和目标的已发布目录")
                names = [f"{p['time']} · {p['settings']['heading']} · {p['sent'][0]['id']}" for p in choices]
                name, ok = QInputDialog.getItem(self, "替换目录", "将用本次勾选内容替换所选目录", names, 0, False)
                if not ok:
                    return
                plan = dict(choices[names.index(name)])
            auto = self.auto.isChecked()
            if auto and not same_place(self.source, target):
                raise ValueError("自动更新仅支持发布到原会话和原话题")
            plan.update(source=self.source, target=target, account=self.account, auto=auto,
                        entries=entries, settings=opts, cursor=max(g.first.id for g in self.groups))
            self._publish(plan, pages_for(entries, opts, self.text_limit))
        except Exception as exc:
            self.status.setText(str(exc))

    def _publish(self, plan, pages):
        target = plan["target"]
        action = "更新目录" if plan.get("sent") else "发送目录"
        detail = f"{destination(target)}\n共 {len(plan['entries'])} 条，将发布 {len(pages)} 页。"
        if plan.get("sent"):
            detail += f" 将替换原目录（首条 ID {plan['sent'][0]['id']}）。"
        if not same_place(plan["source"], target):
            detail += "\n跨会话发布会公开标题。私有链接只能由有权访问来源的成员打开。"
        if plan["auto"]:
            detail += "\n以后每次向此处上传成功后，自动加入来源中所有符合当前筛选的新媒体，不限本次上传。"
        if self._confirm(action, detail, pages, action):
            self._run(lambda c, stop, report: actions.publish(c, self.records, plan, pages, stop),
                      self._published)

    def _published(self, record):
        self.status.setText(f"目录已确认 · {len(record['sent'])} 页 · 消息 ID {record['sent'][0]['id']}")

    def _apply(self):
        changes = [change for i, (_, change) in enumerate(self.rows)
                   if change and self.edits.item(i, 0).checkState() == Qt.CheckState.Checked]
        if not changes or self.split.isChecked():
            self.status.setText("请先按整组扫描并勾选可修改的视频")
            return
        before_after = "\n\n".join(f"消息 {c.item.id}\n原文　{c.item.text or '（空）'}\n改为　{c.new['text']}"
                                   for c in changes)
        detail = f"{destination(self.source)}\n将按「{self.policy.currentText()}」修改 {len(changes)} 组。执行前逐条备份。"
        if self._confirm("核对视频标题", detail, [dict(text=before_after, entities=[])], "确认修改"):
            account = self.account
            self._run(lambda c, stop, report: actions.apply_changes(c, self.records, account, changes, stop, report),
                      self.status.setText, writing=True)

    def _history(self):
        try:
            self.logs = sorted(self.records.list("caption") + self.records.list("catalog"),
                               key=lambda r: r["time"], reverse=True)
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.history.setRowCount(len(self.logs))
        for i, record in enumerate(self.logs):
            if "ref" in record:
                ref = record["ref"]
                target = f"{ref['chat_id']} / {ref['message_id']}"
                state = record["state"]
            else:
                target = destination(record["target"])
                state = "目录 · " + ("待核对" if record["pending"] else "自动更新" if record["auto"] else "已发布")
                if record["sent"]:
                    target += f" / {record['sent'][0]['id']}"
            for j, text in enumerate((record["time"], record["account"], target, state)):
                self.history.setItem(i, j, cell(text))

    def _selected_record(self, caption=False):
        index = self.history.currentRow()
        if index < 0 or ("ref" in self.logs[index]) != caption:
            self.status.setText("请选择一条标题修改记录" if caption else "请选择一条目录记录")
            return None
        return self.logs[index]

    def _restore(self):
        record = self._selected_record(True)
        if not record or record["state"] == "已恢复":
            return
        ref = record["ref"]
        if self._confirm("恢复原标题", f"会话 {ref['chat_id']} · 消息 {ref['message_id']} · 空白表示移除标题",
                         [record["before"]], "确认恢复"):
            self._run(lambda c, stop, report: actions.restore(c, self.records, record),
                      self.status.setText, writing=True)

    def _disable_auto(self):
        record = self._selected_record()
        if record:
            try:
                self.records.save("catalog", dict(record, auto=False))
                self._history()
                self.status.setText("已关闭该目录自动更新")
            except Exception as exc:
                self.status.setText(str(exc))

    def _increment(self):
        plan = self._selected_record()
        if not plan:
            return
        if plan["pending"]:
            self.status.setText("请先在 Telegram 核对上次结果，未确认目录不能自动续发")
            return
        self._run(lambda c, stop, report: actions.incremental(c, plan, stop, report),
                  lambda result: self._publish(*result) if len(result[0]["entries"]) > len(plan["entries"])
                  else self.status.setText("没有符合条件的新条目"))

    def after_upload(self, target):
        try:
            plans = [p for p in self.records.list("catalog") if p.get("auto") and not p["pending"]
                     and same_place(p["source"], target) and same_place(p["target"], target)]
        except Exception as exc:
            self.status.setText(str(exc))
            return
        if not plans:
            return

        def update(client, stopped, report):
            account = client.request({"@type": "getMe"})["id"]
            count = 0
            for plan in plans:
                if account != plan["account"] or stopped():
                    continue
                new, pages = actions.incremental(client, plan, stopped, report)
                if len(pages) > len(plan["sent"]):
                    raise ValueError("新增条目需要分页，请在操作记录中手动增量更新")
                if len(new["entries"]) > len(plan["entries"]):
                    actions.publish(client, self.records, new, pages, stopped)
                    count += 1
            return f"自动更新了 {count} 份目录"

        self._run(update, self.status.setText)
