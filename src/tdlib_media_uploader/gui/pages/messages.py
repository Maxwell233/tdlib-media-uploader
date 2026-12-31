"""Message management. Workers borrow the application's existing Telegram session."""

from ...i18n import tr, label as L
from .. import catalog_options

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
    # Keep the original value as the stable key for previously saved rules.
    for value in values:
        box.addItem(tr(value), value)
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
        self.link_cache = {}
        self.drafts = {}
        self.checked = {}
        self.rows = []
        self.text_limit, self.caption_limit = 4096, 1024
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
        header = PageHeader(tr("工作区"), tr("消息管理"), tr("读取 Telegram 历史，生成目录或整理视频标题。"))
        self.stop = button(tr("停止"), self.cancel)
        self.stop.setEnabled(False)
        header.actions.addWidget(self.stop)
        layout.addWidget(header)
        self.panel = QWidget()
        layout.addWidget(self.panel, 1)
        body = QVBoxLayout(self.panel)
        body.setContentsMargins(0, 0, 0, 0)
        self.source_mode = combo("频道", "超级群", "群组话题", "普通会话")
        self.source_label = QLineEdit()
        self.source_label.setReadOnly(True)
        self.source_label.setPlaceholderText(tr("选择来源，首次使用可在选择窗口登录"))
        self.source_mode.currentIndexChanged.connect(self._clear_source)
        row(body, tr("来源"), self.source_mode, button(tr("选择来源"), lambda: self._pick(True)), self.source_label)
        self.scope = combo(tr("最近 N 组"), tr("日期范围"), tr("全部历史"))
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
        self.split = QCheckBox(tr("按单条消息"))
        self.split.setToolTip(tr("将相册拆成独立目录条目。批量改标题须按整组扫描。"))
        self.split.toggled.connect(self._invalidate)
        row(body, self.scope, self.maximum, self.start, self.end, self.split, None,
            button(tr("扫描历史"), self._scan, True))
        self.kind = combo("全部媒体", "视频", "图片", "混合")
        self.titles = combo("全部标题", "有标题", "无标题")
        self.order = combo(tr("时间升序"), tr("时间降序"))
        row(body, self.kind, self.titles, self.order, None, button(tr("全选"), lambda: self._select("all")),
            button(tr("反选"), lambda: self._select("invert")), button(tr("仅选空标题"), lambda: self._select("empty")))
        self.page_number = QSpinBox()
        self.page_number.setPrefix(tr("第 "))
        self.page_number.valueChanged.connect(self._refresh)
        self.page_number.setToolTip(tr("每页 300 行。选择和操作覆盖筛选结果的所有页。"))
        self.pace = combo(L("常规节奏","Standard pace"),L("快速","Fast"),L("保守","Slow"))
        self.pace.setToolTip(L("扫描分页和标题修改间隔","Delay between pages and caption edits"))
        row(body, self.page_number, None, self.pace)
        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 1)
        self.catalog = table([tr("日期"), tr("媒体"), tr("目录标题（双击编辑）"), tr("链接")])
        self.catalog.itemChanged.connect(self._remember)
        self.edits = table([tr("日期"), tr("原始标题"), tr("新标题"), tr("状态")])
        self.edits.itemChanged.connect(self._remember)
        from ..message_history_model import OperationTable
        self.history = OperationTable()
        self.history.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._catalog_tab()
        self._edit_tab()
        history = self._tab(tr("操作记录"), self.history)
        row(history, button(tr("刷新"), self._history), button(tr("增量更新"), self._increment),
            button(tr("关闭自动更新"), self._disable_auto), button(tr("核对并续发"), self._resume), None, button(tr("恢复原标题"), self._restore))
        from ...i18n import label
        row(history, button(label("批量更新自动目录", "Refresh auto catalogs"), self._batch), None)
        from .transfers import TransferPage
        self.downloads, self.forwards = TransferPage(self, True), TransferPage(self, False)
        self.tabs.addTab(self.downloads, label("媒体下载", "Download"))
        self.tabs.addTab(self.forwards, label("消息转发", "Forward"))
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.progress.connect(self.status.setText, Qt.ConnectionType.QueuedConnection)
        self.tabs.currentChanged.connect(self._change_tab)
        for field in (self.kind, self.titles, self.order, self.fallback):
            field.currentIndexChanged.connect(self._refresh)
        self._invalidate()
        try:
            settings = self.records.list("settings", 1)
            if settings:
                self._load_settings(settings[0])
        except Exception as exc:
            self.status.setText(tr('消息设置加载失败 · {0}').format(exc))

    def _tab(self, name, view):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.addWidget(view, 1)
        self.tabs.addTab(widget, name)
        return layout

    def _catalog_tab(self):
        layout = self._tab(tr("目录生成"), self.catalog)
        self.group = combo("相册", "日期", "月份", "话题")
        self.group.currentIndexChanged.connect(self._refresh)
        self.fallback = combo(tr("用文件名"), tr("用日期和 ID"), tr("跳过"))
        self.heading = QLineEdit(tr("媒体目录"))
        row(layout, tr("分组"), self.group, tr("缺标题"), self.fallback, tr("目录名"), self.heading)
        self.template = QLineEdit("{index}. {title}")
        self.template.setToolTip("{index} {title} {date} {filename} {video_count} {photo_count} {duration} {topic} {link}")
        row(layout, tr("条目模板"), self.template, button(tr("保存规则"), self._save_settings))
        self.dest_mode = combo("原会话", "频道", "超级群", "群组话题", "普通会话")
        self.dest_mode.currentIndexChanged.connect(self._clear_target)
        self.dest_label = QLineEdit()
        self.dest_label.setReadOnly(True)
        self.choose_target = button(tr("选择目标"), lambda: self._pick(False))
        row(layout, tr("发送到"), self.dest_mode, self.choose_target, self.dest_label)
        self._clear_target()
        self.columns = combo(L("每行一条", "One per row"), L("每行两条","Two per row"),
                             L("每行三条","Three per row"), L("连续排列","Continuous"))
        self.show_count = QCheckBox(L("数量","Count"))
        self.show_date = QCheckBox(L("日期","Date"))
        row(layout, self.columns, self.show_count, self.show_date, None,
            button(L("本地目录","Local catalog"),lambda:catalog_options.preview(self)),
            button(L("查找远程目录","Find remote catalog"),lambda:self._preview("find")))
        self.auto = QCheckBox(tr("上传后自动增量更新"))
        self.auto.setToolTip(tr("仅同一来源和目标可用。按筛选条件加入之后的所有新增媒体，新增分页需人工确认。"))
        row(layout, self.auto, None, button(tr("更新已有目录"), lambda: self._preview(True)),
            button(tr("预览并发送"), lambda: self._preview(False), True))

    def _edit_tab(self):
        layout = self._tab(tr("视频标题管理"), self.edits)
        self.policy = combo("仅补空标题", "追加", "替换", "前置")
        self.style = combo(tr("首个文件名"), tr("全部文件名"), tr("编号清单"), tr("自定义模板"))
        self.style.setCurrentIndex(2)
        self.pattern = QLineEdit("{numbered_filenames}")
        self.pattern.setToolTip(tr(r"{first_filename} {filenames} {numbered_filenames} {date} {video_count} {duration}，用 \n 换行"))
        self.pattern.setReadOnly(True)
        self.style.currentIndexChanged.connect(self._style)
        self.policy.currentIndexChanged.connect(self._refresh)
        self.pattern.editingFinished.connect(self._refresh)
        row(layout, self.policy, self.style, self.pattern)
        from ..components.caption_styles import CaptionStyleRow
        self.title_prefix = QLineEdit()
        self.title_prefix.setPlaceholderText(L("填写前缀后按列表顺序编号", "Prefix enables numbering in list order"))
        self.title_start = QSpinBox()
        self.title_start.setRange(0, 99999999)
        self.title_start.setValue(1)
        self.title_prefix.editingFinished.connect(self._refresh)
        self.title_start.valueChanged.connect(self._refresh)
        row(layout, self.title_prefix, L("起始编号","Start at"), self.title_start)
        self.prefix_styles = CaptionStyleRow(L("前缀","Prefix"))
        self.name_styles = CaptionStyleRow(L("文件名","Files"))
        for styles in (self.prefix_styles, self.name_styles):
            styles.changed.connect(self._refresh)
            layout.addWidget(styles)
        row(layout, button(tr("保存规则"), self._save_settings), None,
            button(tr("预览并修改"), self._apply, True))

    def _style(self, index):
        self.pattern.setReadOnly(index != 3)
        if index < 3:
            self.pattern.setText(("{first_filename}", "{filenames}", "{numbered_filenames}")[index])
        self._refresh()

    def _settings(self):
        return dict(group="单条消息" if self.split.isChecked() else self.group.currentData(),
                    descending=bool(self.order.currentIndex()), heading=self.heading.text().strip(),
                    template=self.template.text(), fallback=("filename", "date", "skip")[self.fallback.currentIndex()],
                    pace=self.pace.currentIndex(), columns=(self.columns.currentIndex()+1)%4, show_count=self.show_count.isChecked(),
                    show_date=self.show_date.isChecked(), kind=self.kind.currentData(), titles=self.titles.currentData())

    def _save_settings(self):
        try:
            self.records.save("settings", dict(self._settings(), id="settings", policy=self.policy.currentData(),
                                               style=self.style.currentIndex(), pattern=self.pattern.text(), caption=self._options()))
            self.status.setText(tr("已保存目录模板、筛选与标题规则。"))
        except Exception as exc:
            self.status.setText(str(exc))

    def _load_settings(self, data):
        self.split.setChecked(data["group"] == "单条消息")
        self.group.setCurrentText(tr(data["group"]))
        self.heading.setText(data["heading"])
        self.template.setText(data["template"])
        self.order.setCurrentIndex(int(data["descending"]))
        self.fallback.setCurrentIndex(("filename", "date", "skip").index(data["fallback"]))
        self.kind.setCurrentText(tr(data["kind"]))
        self.titles.setCurrentText(tr(data["titles"]))
        self.policy.setCurrentText(tr(data["policy"]))
        self.style.setCurrentIndex(data["style"])
        self.pattern.setText(data["pattern"])
        self.pace.setCurrentIndex(data.get("pace",0))
        self.columns.setCurrentIndex((data.get("columns",1)-1)%4)
        self.show_count.setChecked(data.get("show_count",False))
        self.show_date.setChecked(data.get("show_date",False))
        options = data.get("caption",{})
        self.title_prefix.setText(options.get("prefix",""))
        self.title_start.setValue(options.get("start",1))
        self.prefix_styles.set_styles(options.get("CAPTION_GROUP_TITLE_STYLES",()))
        self.name_styles.set_styles(options.get("CAPTION_FILENAME_STYLES",()))
        self._refresh()

    def _clear_target(self):
        self.target = None
        self.dest_label.clear()
        self.choose_target.setEnabled(self.dest_mode.currentIndex() != 0)
        self.dest_label.setPlaceholderText(tr("与来源相同") if not self.dest_mode.currentIndex() else tr("请选择目标"))

    def _clear_source(self):
        self.source = None
        self.source_label.clear()
        self._invalidate()

    def _invalidate(self):
        self.downloads.invalidate()
        self.forwards.invalidate()
        self.groups = []
        self.page_number.setValue(1)
        self.link_cache.clear()
        self.drafts.clear()
        self.checked.clear()
        self.account = None
        self.start.setVisible(self.scope.currentIndex() == 1)
        self.end.setVisible(self.scope.currentIndex() == 1)
        self.maximum.setVisible(self.scope.currentIndex() == 0)
        self.group.setEnabled(not self.split.isChecked())
        self.scope.setItemText(0, tr("最近 N 条") if self.split.isChecked() else tr("最近 N 组"))
        if self.split.isChecked() and self.tabs.currentIndex() == 1:
            self.tabs.setCurrentIndex(0)
        self.tabs.setTabEnabled(1, not self.split.isChecked())
        self._refresh()
        self.status.setText(tr("选择来源和范围后扫描。日期使用本机时区。"))

    def _pick(self, source, *, transfer=None):
        selector = transfer.dest if transfer else self.source_mode if source else self.dest_mode
        mode = selector.currentData()
        key = {"频道": "channel", "超级群": "supergroup", "群组话题": "forum_topic", "普通会话": "chat"}[mode]
        host = self.host
        picker = TargetPicker(host.telegram_session, config_service.get_config(), host.nav_sidebar.preferences,
                              lambda: host.worker is None, self, target_mode=key, allow_switch=True)
        host._target_editor_open = True
        try:
            if picker.exec() == QDialog.DialogCode.Accepted:
                target, names = picker.selection
                for title, value_key in {"频道":"channel", "超级群":"supergroup", "群组话题":"forum_topic", "普通会话":"chat"}.items():
                    if target.get("target_mode") == value_key:
                        selector.setCurrentIndex(selector.findData(title))
                        break
                name = " / ".join(filter(None, (names.get("chat_title"), names.get("topic_name"))))
                value = dict(target, name=name)
                if source:
                    self.source = value
                    self.source_label.setText(destination(value))
                    self._invalidate()
                elif transfer:
                    transfer.target = value
                    transfer.label.setText(destination(value))
                else:
                    self.target = value
                    self.dest_label.setText(destination(value))
        finally:
            host._target_editor_open = False
            host.queue.schedule()
            picker.deleteLater()

    def _run(self, operation, success, *, writing=False, offline=False):
        host = self.host
        if self.worker or host.worker or host._cache_clear_worker or host._target_editor_open:
            self.status.setText(tr("请等待当前任务结束"))
            return
        from ...telegram.tdlib_common import TDJsonClient

        config = snapshot_config(config_service.get_config(), immutable=True)
        session = host.telegram_session
        expected = session.target_client(config)
        if expected is None and not offline:
            self.status.setText(tr("请先在“选择来源”中登录 Telegram。"))
            return
        ui = GuiConsoleUI(AuthBridge(), "messages")
        ui.message_added.connect(lambda _, message: self.progress.emit(message))
        ui.auth_bridge.requested.connect(lambda *_: ui.auth_bridge.answer(""))

        def work(cancelled):
            def report(message):
                self.progress.emit(tr('已读取 {0} 条消息').format(message) if isinstance(message, int) else message)
            if offline:
                return operation(None, cancelled, report)
            with session.acquire(ui, "TDLib Media Uploader", config=config, factory=TDJsonClient) as client:
                if client is not expected:
                    raise RuntimeError(tr("会话已切换，请重新登录并扫描"))
                return operation(client, cancelled, report)

        self.worker = TargetLookupWorker(work, self)
        self.ui = ui
        self.success = success
        self.writing = writing
        self.worker.finished.connect(self._finished)
        self.panel.setEnabled(False)
        self.stop.setEnabled(True)
        self.status.setText(L("正在读取本地记录…","Reading receipts…") if offline else tr("正在处理 Telegram 消息…"))
        host._update_disconnect_button()
        self.worker.start()

    def cancel(self):
        if self.worker:
            self.worker.request_stop()
            self.ui.request_safe_stop()
            self.status.setText(tr("已请求停止，正在等待当前请求确认…"))

    @Slot()
    def _finished(self):
        worker, self.worker = self.worker, None
        self.panel.setEnabled(True)
        self.stop.setText(tr("停止"))
        self.stop.setEnabled(False)
        self.host._update_disconnect_button()
        try:
            if self.writing:
                self._invalidate()
            if worker.error:
                self.status.setText(str(worker.error))
                self.host.statusBar().showMessage(tr('消息管理 · {0}').format(worker.error))
            elif worker.cancelled.is_set():
                self.status.setText(tr("任务已停止，已完成的操作保留在操作记录中。"))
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
            self.status.setText(tr("请先选择来源"))
            return
        scope = self.scope.currentIndex()
        options = dict(interval=(.2,.05,.6)[self.pace.currentIndex()], maximum=self.maximum.value() if scope == 0 else 0, single=self.split.isChecked())
        if scope == 1:
            options.update(since=self.start.date().toPython(), until=self.end.date().toPython())
            if options["since"] > options["until"]:
                self.status.setText(tr("开始日期不能晚于结束日期"))
                return
        if self.tabs.currentIndex() >= 3:
            self.tabs.currentWidget().scan(self.source, options)
            return
        source = self.source
        options["links"] = False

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

    def _change_tab(self):
        with QSignalBlocker(self.page_number):
            self.page_number.setValue(1)
        self._refresh()

    def _refresh(self):
        tab = self.tabs.currentIndex()
        for field in (self.kind,self.titles,self.order):
            field.setEnabled(tab in (0,1))
        if tab >= 3:
            self.page_number.hide()
            self.tabs.currentWidget().changed()
            return
        self.page_number.setVisible(tab != 2 and len(self.groups) > 300)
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
        with QSignalBlocker(self.page_number):
            pages = max(1, (len(filtered)+299)//300)
            self.page_number.setMaximum(pages)
            self.page_number.setSuffix(tr(' / {0} 页').format(pages))
        start = (self.page_number.value()-1)*300
        view.setRowCount(min(300,len(filtered)-start))
        self.rows = []
        enabled = 0
        self.filtered = filtered
        for i, group in enumerate(filtered[start:start+300]):
            change = None
            if tab:
                try:
                    change, reason = caption_change(group, self._options(), self.caption_limit, start+i)
                except ValueError as exc:
                    reason = str(exc)
                values = ("\n".join(m.text for m in group.items if m.text) or tr("（空）"),
                          change.new["text"] if change else "", reason or tr("可修改"))
                valid = bool(change)
            else:
                title = self.drafts.get(group.first.id, group.label(opts["fallback"]))
                values = (f"{tr(group.media_kind)} · {len(group.items)}", title,
                          (tr("公开") if group.public else tr("仅成员")) if group.link else group.error or tr("预览时获取"))
                valid = bool(not group.error and title)
            self.rows.append((group, change))
            first = cell(group.date)
            first.setData(Qt.ItemDataRole.UserRole, group.first.id)
            selected = self.checked.get((tab, group.first.id), valid)
            first.setCheckState(Qt.CheckState.Checked if selected and (valid or (not tab and not group.error)) else Qt.CheckState.Unchecked)
            if not (change if tab else not group.error):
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
        unit = tr("条") if self.split.isChecked() else tr("组")
        self.status.setText(tr('扫描 {0} {1} · 显示 {2} {3} · 本页可操作 {4} {5}').format(len(self.groups), unit, len(filtered), unit, enabled, unit))

    def _options(self):
        return dict(policy=self.policy.currentData(), prefix=self.title_prefix.text(), start=self.title_start.value(),
                    CAPTION_GROUP_TITLE_STYLES=self.prefix_styles.styles(),
                    CAPTION_FILENAME_STYLES=self.name_styles.styles(), template=self.pattern.text().replace("\\n", "\n"))

    def _select(self, mode):
        if self.tabs.currentIndex() >= 3:
            self.tabs.currentWidget().select(mode)
            return
        if self.tabs.currentIndex() == 2:
            return
        tab = self.tabs.currentIndex()
        for group, value in self._eligible(tab):
            key = (tab, group.first.id)
            self.checked[key] = (not group.title if mode == "empty" else
                                 mode == "all" or not self.checked.get(key, True))
        self._refresh()

    def _eligible(self, tab):
        opts = self._options() if tab else self._settings()
        for idx,g in enumerate(getattr(self, "filtered", ())):
            if tab:
                try:
                    value = caption_change(g, opts, self.caption_limit,idx)[0]
                except ValueError:
                    continue
            else:
                value = self.drafts.get(g.first.id, g.label(opts["fallback"])) if not g.error else ""
            if value:
                yield g, value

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
            choose = combo(*(tr('第 {0} 页 / 共 {1} 页').format(i + 1, len(pages)) for i in range(len(pages))))
            choose.currentIndexChanged.connect(lambda i: show_formatted(view, pages[i]))
            layout.addWidget(choose)
        show_formatted(view, pages[0])
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(action)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("取消"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        confirmed = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return confirmed

    def _preview(self, update, resolved=None):
        target = self.target if self.dest_mode.currentIndex() else self.source
        if not target or not self.account:
            self.status.setText(tr("请先扫描并选择发送目标"))
            return
        try:
            opts = self._settings()
            if resolved is None:
                selected = [(g, title) for g, title in self._eligible(0)
                            if self.checked.get((0, g.first.id), True)]
                single = self.split.isChecked()
                account = self.account
                def resolve(client, stopped, report):
                    from ...telegram.message_history import with_link
                    actions.check_account(client, account)
                    rows = []
                    for g, title in selected:
                        if stopped():
                            raise InterruptedError(tr("已取消"))
                        key = (account, g.first.chat, g.first.id, single)
                        linked = self.link_cache.get(key)
                        if linked is None:
                            linked = with_link(client, g, single=single)
                            if linked.link:
                                self.link_cache[key] = linked
                        if not linked.link:
                            raise ValueError(tr('消息 {0} 无法获取链接，请取消勾选。{1}').format(g.first.id, linked.error))
                        rows.append(entry(linked, title, single))
                        if len(rows) % 100 == 0:
                            report(tr('正在获取链接 {0}/{1}').format(len(rows), len(selected)))
                    return rows
                self._run(resolve, lambda rows: self._preview(update, rows))
                return
            entries = resolved
            if not entries:
                raise ValueError(tr("请勾选有标题和链接的条目"))
            plan = {}
            if update == "find":
                plan = dict(source=self.source,target=target,account=self.account,auto=False,entries=entries,
                            settings=opts,cursor=max(g.first.id for g in self.groups))
                catalog_options.find(self, plan, pages_for(entries,opts,self.text_limit))
                return
            if update:
                from PySide6.QtWidgets import QInputDialog
                choices = [p for p in self.records.list("catalog") if p["account"] == self.account
                           and same_place(p["source"], self.source) and same_place(p["target"], target)
                           and p["sent"] and not p["pending"] and not p.get("operation")]
                if not choices:
                    raise ValueError(tr("没有同账号、来源和目标的已发布目录"))
                names = [f"{p['time']} · {p['settings']['heading']} · {p['sent'][0]['id']}" for p in choices]
                name, ok = QInputDialog.getItem(self, tr("替换目录"), tr("将用本次勾选内容替换所选目录"), names, 0, False)
                if not ok:
                    return
                plan = dict(choices[names.index(name)])
            auto = self.auto.isChecked()
            if auto and not same_place(self.source, target):
                raise ValueError(tr("自动更新仅支持发布到原会话和原话题"))
            plan.update(source=self.source, target=target, account=self.account, auto=auto,
                        entries=entries, settings=opts, cursor=max(g.first.id for g in self.groups))
            self._publish(plan, pages_for(entries, opts, self.text_limit))
        except Exception as exc:
            self.status.setText(str(exc))

    def _publish(self, plan, pages):
        target = plan["target"]
        action = tr("更新目录") if plan.get("sent") else tr("发送目录")
        detail = tr('{0}\n共 {1} 条，将发布 {2} 页。').format(destination(target), len(plan['entries']), len(pages))
        if plan.get("sent"):
            detail += tr(' 将替换原目录（首条 ID {0}）。').format(plan['sent'][0]['id'])
        if not same_place(plan["source"], target):
            detail += tr("\n跨会话发布会公开标题。私有链接只能由有权访问来源的成员打开。")
        if plan["auto"]:
            detail += tr("\n以后每次向此处上传成功后，自动加入来源中所有符合当前筛选的新媒体，不限本次上传。")
        if self._confirm(action, detail, pages, action):
            self._run(lambda c, stop, report: actions.publish(c, self.records, plan, pages, stop),
                      self._published)

    def _published(self, record):
        self.status.setText(tr('目录已确认 · {0} 页 · 消息 ID {1}').format(len(record['sent']), record['sent'][0]['id']))

    def _apply(self):
        changes = [change for g, change in self._eligible(1)
                   if self.checked.get((1,g.first.id), True)]
        if not changes or self.split.isChecked():
            self.status.setText(tr("请先按整组扫描并勾选可修改的视频"))
            return
        from ...telegram.rich_text import formatted, units
        previews = []
        for c in changes:
            header = L("消息 ","Message ") + str(c.item.id) + L("\n原文\n","\nOriginal\n")
            prefix = header + (c.item.caption["text"] or tr("（空）")) + L("\n\n改为\n","\nNew\n")
            entities = [dict(e,offset=e["offset"]+units(header)) for e in c.item.caption.get("entities",())]
            entities.extend(dict(e,offset=e["offset"]+units(prefix)) for e in c.new["entities"])
            previews.append(formatted(prefix+c.new["text"],entities))
        detail = tr('{0}\n将按「{1}」修改 {2} 组。执行前逐条备份。').format(destination(self.source), self.policy.currentText(), len(changes))
        if self._confirm(tr("核对视频标题"), detail, previews, tr("确认修改")):
            account = self.account
            interval = (.6,.2,1.2)[self.pace.currentIndex()]
            self._run(lambda c, stop, report: actions.apply_changes(c, self.records, account, changes, stop, report, interval=interval),
                      self._caption_result, writing=True)

    def _caption_result(self, result):
        self.status.setText(result.splitlines()[0][:300])
        if "\n" in result or len(result)>300:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setTextFormat(Qt.PlainText)
            box.setText(L("标题操作结果","Caption results"))
            box.setDetailedText(result)
            box.exec()

    def _history(self):
        try:
            offset = (self.page_number.value()-1)*300 if self.tabs.currentIndex() == 2 else 0
            total, self.logs = self.records.summaries(offset,300)
            if self.tabs.currentIndex() == 2:
                blocker = QSignalBlocker(self.page_number)
                pages = max(1,(total+299)//300)
                self.page_number.setMaximum(pages)
                self.page_number.setSuffix(tr(' / {0} 页').format(pages))
                self.page_number.setVisible(pages > 1)
                del blocker
        except Exception as exc:
            self.status.setText(str(exc))
            return
        rows = []
        for i, record in enumerate(self.logs):
            if "ref" in record:
                ref = record["ref"]
                target = f"{ref['chat_id']} / {ref['message_id']}"
                state = tr(record["state"])
            else:
                target = destination(record["target"])
                state = tr("目录 · ") + (tr("待核对") if record["pending"] else tr("可重试") if record.get("rejected") else tr("已暂停") if record.get("operation") else tr("自动更新") if record["auto"] else tr("已发布"))
                mid = record.get("first_id") or (record["sent"][0]["id"] if record.get("sent") else None)
                if mid:
                    target += f" / {mid}"
            rows.append((record.get("last_scan",record["time"]), record["account"], target, state))
        self.history.model().reset_rows(rows)

    def _selected_record(self, caption=False):
        index = self.history.currentRow()
        if index < 0 or ("ref" in self.logs[index]) != caption:
            self.status.setText(tr("请选择一条标题修改记录") if caption else tr("请选择一条目录记录"))
            return None
        try:
            return self.records.get(self.logs[index]["id"])
        except Exception as error:
            self.status.setText(str(error))
            return None

    def _restore(self):
        selected = self.history.selectionModel().selectedRows()
        if len(selected) > 1:
            try:
                records = [self.records.get(self.logs[index.row()]["id"]) for index in selected]
                if any("ref" not in r or r["state"] == "已恢复" for r in records):
                    raise ValueError(L("请只选择未恢复的标题记录","Select unrestored captions only"))
                unique = {(r["ref"]["chat_id"], r["ref"]["message_id"]) for r in records}
                if len({r["account"] for r in records}) != 1 or len(unique)!=len(records):
                    raise ValueError(L("同一账号每条消息只选一次","Select one account and one edit per message"))
                detail = "\n".join(f"{r['ref']['chat_id']} / {r['ref']['message_id']} · {r['before']['text']}" for r in records)
                if self._confirm(tr("恢复原标题"),str(len(records)),[dict(text=detail,entities=[])],tr("确认恢复")):
                    self._run(lambda c,stop,report: actions.restore_many(c,self.records,records,stop,report),
                              self._caption_result,writing=True)
            except Exception as exc:
                self.status.setText(str(exc))
            return
        record = self._selected_record(True)
        if not record or record["state"] == "已恢复":
            return
        ref = record["ref"]
        if self._confirm(tr("恢复原标题"), tr('会话 {0} · 消息 {1} · 空白表示移除标题').format(ref['chat_id'], ref['message_id']),
                         [record["before"]], tr("确认恢复")):
            self._run(lambda c, stop, report: actions.restore(c, self.records, record),
                      self.status.setText, writing=True)

    def _disable_auto(self):
        record = self._selected_record()
        if record and not record.get("operation"):
            try:
                self.records.save("catalog", dict(record, auto=False))
                self._history()
                self.status.setText(tr("已关闭该目录自动更新"))
            except Exception as exc:
                self.status.setText(str(exc))

    def _resume(self):
        plan = self._selected_record()
        if not plan or not plan.get("pages"):
            self.status.setText(tr("请选择可恢复的分页目录记录"))
            return
        if not plan["pending"]:
            self._publish(plan, plan["pages"])
            return
        from PySide6.QtWidgets import QInputDialog
        value, ok = QInputDialog.getText(self, tr("核对目录"),
            tr('第 {0} 页请核对 Telegram。粘贴 t.me 消息链接或输入 TDLib 消息 ID 回读，确认未发送请输入 未发送。').format(plan['pending']))
        if not ok:
            return
        if value.startswith("https://t.me/"):
            def from_link(client, stop, report):
                actions.check_account(client, plan["account"])
                info = client.request({"@type": "getMessageLinkInfo", "url": value})
                msg = info.get("message") or {}
                if msg.get("chat_id") != plan["target"]["chat_id"] or not msg.get("id"):
                    raise ValueError(tr("链接不属于目标会话或消息不存在"))
                return actions.reconcile_page(client, self.records, plan, msg["id"])
            self._run(from_link, lambda updated: self._publish(updated, updated["pages"]))
            return
        if value == tr("未发送"):
            mid = 0
        elif value.isdecimal() and len(value) <= 19 and int(value):
            mid = int(value)
        else:
            self.status.setText(tr("请输入有效的消息 ID"))
            return
        self._run(lambda c, stop, report: actions.reconcile_page(c, self.records, plan, mid),
                  lambda updated: self._publish(updated, updated["pages"]))

    def _batch(self):
        plan = self._selected_record()
        if plan:
            self.after_upload(plan["target"])

    def _increment(self):
        plan = self._selected_record()
        if not plan:
            return
        if plan["pending"] or plan.get("operation"):
            self.status.setText(tr("请先在 Telegram 核对上次结果，未确认目录不能自动续发"))
            return
        def increment(c, stop, report):
            new, pages = actions.incremental(c, plan, stop, report)
            if not stop() and new["cursor"] > plan["cursor"] and len(new["entries"]) == len(plan["entries"]):
                self.records.save("catalog", new)
            return new, pages
        self._run(increment,
                  lambda result: self._publish(*result) if len(result[0]["entries"]) > len(plan["entries"])
                  else self.status.setText(tr("没有符合条件的新条目")))

    def after_upload(self, target, job=None):
        try:
            plans = [p for p in self.records.auto_catalogs(target) if not p.get("operation")
                     and same_place(p["source"], target) and same_place(p["target"], target)]
        except Exception as exc:
            self.status.setText(str(exc))
            return
        if not plans:
            if job:
                from ...core.archive import database
                with database().write() as db:
                    db.execute("DELETE FROM catalog_jobs WHERE id=?", (job,))
            return

        def update(client, stopped, report):
            account = client.request({"@type": "getMe"})["id"]
            if job and not job.startswith(f"{account}|"):
                raise ValueError(tr("请切换到上传时的账号"))
            from ...i18n import label
            count, errors, cache = 0, list(getattr(self.records, "catalog_errors", ())), {}
            retry = False
            for plan in plans:
                if stopped():
                    raise InterruptedError
                if account != plan["account"]:
                    continue
                actions.check_account(client, account)
                try:
                    new, pages = actions.incremental(client, plan, stopped, report, cache=cache)
                    if stopped():
                        raise InterruptedError
                    from datetime import datetime
                    new["last_scan"] = datetime.now().isoformat(timespec="seconds")
                    if len(new["entries"]) == len(plan["entries"]):
                        if new["cursor"] > plan["cursor"]:
                            self.records.save("catalog", new)
                        continue
                    if len(pages) > len(plan["sent"]):
                        plan["auto"] = False
                        plan["review"] = tr("新增条目需要分页，请在操作记录中手动增量更新")
                        if hasattr(self.records, "save"):
                            self.records.save("catalog", plan)
                        errors.append(plan["review"])
                        continue
                    new["published_cursor"] = new["cursor"]
                    actions.publish(client, self.records, new, pages, stopped)
                    count += 1
                except InterruptedError:
                    raise
                except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
                    retry = retry or isinstance(exc, (RuntimeError, OSError))
                    errors.append(f"{plan['id']} · {exc}")
            if job:
                from ...core.archive import database
                with database().write() as db:
                    if retry:
                        db.execute("UPDATE catalog_jobs SET error=? WHERE id=?", (" / ".join(errors),job))
                    else:
                        db.execute("DELETE FROM catalog_jobs WHERE id=?", (job,))
            return tr('自动更新了 {0} 份目录').format(count) + (
                label("，需处理 ", ", review ") + str(len(errors)) + " · " + " / ".join(errors) if errors else "")

        self._run(update, self.status.setText)
