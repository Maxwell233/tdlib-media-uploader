"""Browse Telegram destinations and create forum topics."""

from ...i18n import tr

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidgetItem, QPushButton,
)

from ...config.snapshot import snapshot_config
from ...core.identity import canonical_target
from ..components.primitives import ElidedLabel
from ..events import AuthBridge, GuiConsoleUI
from ..integration import GuiCancelToken
from ..target_lookup import TargetLookupWorker, has_telegram_credentials
from ..theme import SPACE
from .target_ui import target_buttons, target_layout, target_list, target_row


class TargetPicker(QDialog):
    def __init__(self, session, config, preferences, can_login, parent=None, *, target_mode="forum_topic", allow_switch=False):
        super().__init__(parent)
        self._target_mode = target_mode
        self._direct = target_mode in {"supergroup", "chat"}
        self._channel = target_mode != "forum_topic"
        self._chat_kind = {"channel": tr("频道"), "chat": tr("会话"), "supergroup": tr("超级群")}.get(target_mode, tr("群组"))
        self.setWindowTitle(tr('查找 Telegram {0}').format(self._chat_kind) if self._channel else tr("查找 Telegram 群组和话题"))
        self.session = session
        self.config = snapshot_config(config, immutable=True)
        self.preferences = preferences
        self.can_login = can_login
        self.selection = None
        self._worker = None
        self._success = None
        self._closing = False
        self._creating_topic = False
        self._chat = None
        self._chat_query = ""
        self._list_scroll = 0
        self._pinned_query = ""
        self._chat_results = ()
        self._showing_pinned = False
        self._local_list = True
        self._next_offset = None
        self._paged_query = ""
        self._topic_ids = set()

        layout = target_layout(self, tr('查找{0}').format(self._chat_kind) if self._channel else tr("查找群组和话题"))
        self.account = ElidedLabel()
        self.account.setObjectName("mutedLabel")
        layout.addWidget(self.account)
        controls = QHBoxLayout()
        self.back = QPushButton(tr("返回群组列表"))
        self.all_chats = QPushButton(tr('浏览{0}').format(self._chat_kind))
        self.all_chats.setToolTip(tr('清除搜索条件，重新获取{0}').format(self._chat_kind))
        self.recent = QPushButton(tr("最近目标"))
        self.pinned = QPushButton(tr("常用群组"))
        self.login = QPushButton(tr("登录 Telegram"))
        tabs = QFrame()
        tabs.setObjectName("segmentedFrame")
        tab_row = QHBoxLayout(tabs)
        tab_row.setContentsMargins(3, 3, 3, 3)
        tab_row.setSpacing(2)
        for button in (self.all_chats, self.pinned, self.recent):
            button.setObjectName("segmentedButton")
            button.setCheckable(True)
            button.setAutoDefault(False)
            tab_row.addWidget(button)
        self.pinned.setHidden(self._channel)
        controls.addWidget(tabs)
        controls.addStretch()
        for button in (self.back, self.login):
            button.setAutoDefault(False)
            button.setObjectName("secondaryButton")
            controls.addWidget(button)
        layout.addLayout(controls)

        search_row = QHBoxLayout()
        search_row.setSpacing(SPACE["xs"])
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.search = QPushButton(tr("搜索"))
        self.search.setObjectName("secondaryButton")
        self.search.setAutoDefault(False)
        self.mode_box = QComboBox()
        for title, key in [("频道", "channel"), ("超级群", "supergroup"),
                           ("群组话题", "forum_topic"), ("普通会话", "chat")]:
            self.mode_box.addItem(tr(title), key)
        self.mode_box.setCurrentIndex(self.mode_box.findData(target_mode))
        self.mode_box.setVisible(allow_switch)
        self.mode_box.currentIndexChanged.connect(self._change_mode)
        search_row.addWidget(self.mode_box)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(self.search)
        layout.addLayout(search_row)

        self.status = QLabel()
        self.status.setObjectName("mutedLabel")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setWordWrap(True)
        self.search_hint = QLabel(tr("搜索条件已更改，按回车或点击“搜索”更新列表。"))
        self.search_hint.setObjectName("mutedLabel")
        layout.addWidget(self.search_hint)
        layout.addWidget(self.status)
        self.results = target_list(tr("查找结果"))
        layout.addWidget(self.results, 1)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE["xs"])
        self.more = QPushButton(tr("加载更多话题"))
        self.more.setAutoDefault(False)
        self.create_topic = QPushButton(tr("创建话题…"))
        self.create_topic.setAutoDefault(False)
        self.pin_group = QPushButton(tr("固定此群组"))
        self.pin_group.setAutoDefault(False)
        for button in (self.more, self.create_topic, self.pin_group):
            button.setObjectName("secondaryButton")
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        buttons, self.choose, self.cancel = target_buttons(self, tr("选择"), self._select)
        layout.addWidget(buttons)

        self.back.clicked.connect(self._back_to_chats)
        self.all_chats.clicked.connect(self._show_all_chats)
        self.recent.clicked.connect(self._show_recent)
        self.pinned.clicked.connect(self._show_pinned)
        self.login.clicked.connect(self._login)
        self.search.clicked.connect(self._search)
        self.query.returnPressed.connect(self._submit_query)
        self.query.textChanged.connect(self._query_changed)
        self.more.clicked.connect(self._load_more)
        self.create_topic.clicked.connect(self._create_topic)
        self.pin_group.clicked.connect(self._toggle_pin_group)
        # Some platforms emit itemActivated on a single click, others emit
        # both signals on double click. Keep mouse and keyboard independent.
        self.results.itemDoubleClicked.connect(self._select)
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(key, self.results)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._select)
        self.results.setToolTip(tr("双击即可选择") if self._channel else tr("双击群组打开话题列表，双击话题即可选择"))
        self.recent.setHidden(self._direct)
        self.results.currentItemChanged.connect(self._update_controls)
        if not self._channel and self.preferences.pinned_groups:
            self._show_pinned()
        else:
            self._show_recent()
            if self._client() is not None:
                self._search()

    def _change_mode(self):
        if self._worker:
            return
        self._target_mode = self.mode_box.currentData()
        self._direct = self._target_mode in {"supergroup", "chat"}
        self._channel = self._target_mode != "forum_topic"
        self._chat_kind = self.mode_box.currentText()
        self.setWindowTitle(tr('查找 Telegram {0}').format(self._chat_kind))
        self.layout().itemAt(0).widget().title.setText(tr('查找{0}').format(self._chat_kind))
        self.all_chats.setText(tr('浏览{0}').format(self._chat_kind))
        self.all_chats.setToolTip(tr('清除搜索条件，重新获取{0}').format(self._chat_kind))
        self.results.setToolTip(tr("双击即可选择") if self._channel else tr("双击群组打开话题列表，双击话题即可选择"))
        self.pinned.setHidden(self._channel)
        self.recent.setHidden(self._direct)
        self._chat_results = []
        self._chat_query = ""
        self._show_recent()
        if self._client() is not None:
            self._search()

    def _client(self):
        return self.session.target_client(self.config)

    def _results_current(self):
        if self._chat is None and self._local_list:
            return True
        submitted = self._paged_query if self._chat else self._chat_query
        return submitted == self.query.text().strip()

    def _submit_query(self):
        if self._chat is not None or not self._local_list:
            self.search.click()
            return
        matches = [i for i in range(self.results.count()) if not self.results.item(i).isHidden()]
        if matches:
            self.results.setCurrentRow(matches[0])
            self.results.setFocus()
        else:
            self.status.setText(tr("本地无匹配目标。连接后可点击“在线搜索”。"))

    def _query_changed(self, text):
        if self._chat is None and self._local_list:
            key = text.strip().casefold()
            for row in range(self.results.count()):
                item = self.results.item(row)
                item.setHidden(key not in item.text().casefold())
            if self.results.currentItem() and self.results.currentItem().isHidden():
                self.results.setCurrentRow(-1)
        self._update_controls()

    def _update_controls(self, *_):
        busy = self._worker is not None
        self.mode_box.setEnabled(not busy)
        connected = self._client() is not None
        account = getattr(self.session, "account_label", "") if connected else ""
        self.account.setText(tr('当前账号 · {0}').format(account) if account else "")
        self.account.setVisible(bool(account))
        current = self._results_current()
        self.search_hint.setVisible(not current and not busy)
        self.status.setVisible(current or busy)
        group = self._selected_group()
        can_create_here = self._creation_group() is not None
        self.back.setVisible(self._chat is not None)
        self.back.setEnabled(self._can_leave_topics())
        self.all_chats.setChecked(not self._local_list)
        self.recent.setChecked(self._local_list and not self._showing_pinned)
        self.pinned.setChecked(self._showing_pinned)
        self.all_chats.setEnabled(not busy and connected)
        self.more.setVisible(self._next_offset is not None)
        self.more.setEnabled(not busy and connected and self.query.text().strip() == self._paged_query)
        self.create_topic.setVisible(can_create_here)
        self.create_topic.setEnabled(can_create_here and not busy and connected and current)
        self.pin_group.setVisible(group is not None)
        self.pin_group.setEnabled(group is not None and not busy and current)
        if group is not None:
            pinned = group[0] in self.preferences.pinned_groups
            self.pin_group.setText(tr("取消固定") if pinned else tr("固定此群组"))
        self.cancel.setEnabled(not self._creating_topic)
        self.login.setVisible(not connected)
        self.login.setEnabled(not busy)
        item = self.results.currentItem()
        browse_groups = not self._channel and self._chat is None and (self._showing_pinned or not self._local_list)
        self.choose.setText(tr("打开话题列表") if browse_groups else (tr('使用此{0}').format(self._chat_kind) if self._channel else tr("使用此话题")))
        self.choose.setEnabled(not busy and current and item is not None and not item.isHidden())
        self.results.setEnabled(not busy and current)
        for widget in (self.query, self.search, self.recent, self.pinned):
            widget.setEnabled(not busy)
        self.search.setEnabled(not busy and connected)
        local = self._local_list and self._chat is None
        self.search.setText(tr("在线搜索") if local else tr("搜索"))
        if local:
            self.query.setPlaceholderText(tr("筛选常用群组") if self._showing_pinned else tr("按名称或 ID 筛选最近目标"))
        else:
            self.query.setPlaceholderText(tr("按话题名称搜索") if self._chat else tr('按{0}名称或 Chat ID 搜索').format(self._chat_kind))

    def _add_result(self, text, data):
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, data)
        self.results.addItem(item)

    def _leave_topics(self):
        self._local_list = True
        self._chat = self._next_offset = None
        self._topic_ids.clear()
        self.results.clear()

    def _show_recent(self):
        self._showing_pinned = False
        self._leave_topics()
        self.query.clear()
        for target in self.preferences.recent_targets:
            if target["target_mode"] != self._target_mode:
                continue
            names = self.preferences.get_target_label(target)
            self._add_result(target_row(target, names), (target, names))
        if self.results.count():
            self.status.setText(tr("选择最近使用的目标，可按名称或 ID 筛选。"))
        elif self._client() is None:
            self.status.setText(tr('登录后可浏览和搜索{0}。').format(self._chat_kind))
        else:
            self.status.setText(tr('暂无最近目标，可按{0}名称或 Chat ID 搜索。').format(self._chat_kind))
        self._update_controls()

    def _show_pinned(self, *, selected_chat=None):
        if self._channel:
            return
        self._showing_pinned = True
        self._leave_topics()
        self.query.clear()
        chats = tuple(self.preferences.pinned_groups.items())
        self._show_chats(chats, selected_chat=selected_chat)
        if chats and self.results.currentItem() is None:
            self.results.setCurrentRow(0)
        self.status.setText(
            tr("选择常用群组后，可直接创建话题或打开话题列表。")
            if chats else tr("在群组列表中选中一个群组，再点击“固定此群组”。")
        )

    def _selected_group(self):
        if self._chat is not None:
            return self._chat
        item = self.results.currentItem()
        if item is None:
            return None
        first, second = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(first, int):
            return first, second
        if first["target_mode"] == "forum_topic":
            chat_id = first["chat_id"]
            return chat_id, second.get("chat_title") or str(chat_id)
        return None

    def _creation_group(self):
        return self._chat or (self._selected_group() if self._showing_pinned else None)

    def _toggle_pin_group(self):
        group = self._selected_group()
        if group is None or self._worker is not None:
            return
        chat_id, title = group
        pin = chat_id not in self.preferences.pinned_groups
        try:
            self.preferences.set_group_pinned(chat_id, title, pinned=pin)
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText(tr('无法保存常用群组：{0}').format(error))
            return
        if self._showing_pinned and self._chat is None:
            self._show_pinned(selected_chat=chat_id)
        self._update_controls()
        self.status.setText(tr('{0}群组：{1}').format(tr('已固定') if pin else tr('已取消固定'), title))

    def _start(self, operation, success, *, login_ui=None, status=tr("正在查询 Telegram…")):
        if self._worker is not None:
            return
        self._success = success
        self._worker = TargetLookupWorker(operation, self, login_ui=login_ui)
        if login_ui is not None:
            from .qr_login import LoginChoice
            self._worker.login_dialog = LoginChoice(self, login_ui.auth_bridge, self._worker)
        self._worker.finished.connect(self._finished)
        self.status.setText(status)
        self._update_controls()
        self._worker.start()

    @Slot()
    def _finished(self):
        worker, self._worker = self._worker, None
        success, self._success = self._success, None
        self._creating_topic = False
        worker.deleteLater()
        if self._closing:
            super().reject()
            return
        self._update_controls()
        if success is None:  # Navigation already replaced the view.
            return
        if worker.cancelled.is_set():
            self.status.setText(tr("已取消 Telegram 查询或登录"))
        elif worker.error is not None:
            self.status.setText(str(worker.error))
        else:
            success(worker.result)

    def _login(self):
        if self._client() is not None:
            self._search()
            return
        if not has_telegram_credentials(self.config):
            self.status.setText(tr("请先在“设置 → Telegram”填写 API ID 和 API Hash。"))
            return
        if not self.can_login():
            self.status.setText(tr("现有上传任务正在连接 Telegram。连接后可搜索目标。"))
            return
        auth = AuthBridge()
        ui = GuiConsoleUI(auth, "target")
        auth.requested.connect(self._prompt, Qt.ConnectionType.QueuedConnection)
        ui.message_added.connect(self._login_message, Qt.ConnectionType.QueuedConnection)

        def login(_cancelled):
            from ...telegram.tdlib_common import TDJsonClient

            with self.session.acquire(ui, "TDLib Media Uploader", config=self.config, factory=TDJsonClient):
                token = GuiCancelToken(ui.cancel_event, ui.stop_after_current_event)
                self.session.wait_until_ready(token, timeout=30)

        def show_after_login(_result):
            if self._showing_pinned and self._chat is None:
                self.status.setText(tr("已连接 Telegram，可直接打开常用群组或创建话题。"))
            else:
                self._search()

        self._start(login, show_after_login, login_ui=ui, status=tr("正在登录 Telegram…"))

    @Slot(str, str)
    def _login_message(self, _level, text):
        if self._worker is not None and self._worker.login_ui is not None:
            self.status.setText(text)

    @Slot(str, bool)
    def _prompt(self, text, password):
        worker = self._worker
        if worker is None or worker.cancelled.is_set():
            return
        echo = QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        value, accepted = QInputDialog.getText(self, tr("Telegram 登录"), text, echo)
        if not password:
            value = value.strip()
        if accepted and value:
            worker.login_ui.auth_bridge.answer(value)
        else:
            worker.request_stop()

    def _search(self):
        if self._worker is not None:
            return
        client = self._client()
        if client is None:
            self.status.setText(tr("请先登录并连接 Telegram。"))
            self._update_controls()
            return
        query = self.query.text().strip()
        self._next_offset = None
        self.results.clear()
        if self._chat is None:
            import re
            match = re.fullmatch(r"(-\d+)[ ,:/]+(\d+)", query)
            if match and self._target_mode == "forum_topic":
                self._showing_pinned = self._local_list = False
                self._chat_query = query
                chat_id, topic_id = map(int, match.groups())
                def resolve(cancelled):
                    directory = TargetLookupWorker.directory(client, cancelled)
                    choices = directory.chats(str(chat_id), target_mode="forum_topic")
                    choices = [choice for choice in choices if choice[0] == chat_id]
                    if not choices:
                        raise ValueError(tr("未配置"))
                    topic = client.request_target_info({"@type": "getForumTopic", "chat_id": chat_id,
                                                        "forum_topic_id": topic_id}, cancelled=cancelled)["info"]
                    if topic["forum_topic_id"] != topic_id:
                        raise ValueError(tr("未配置"))
                    return self._forum_selection(chat_id, choices[0][1], topic_id, topic["name"])
                def show(value):
                    self._add_result(target_row(*value), value)
                    self.results.setCurrentRow(0)
                    self._update_controls()
                self._start(resolve, show)
                return
            self._showing_pinned = False
            self._local_list = False
            self._chat_query = query
            self._start(
                lambda cancelled: TargetLookupWorker.directory(client, cancelled).chats(
                    query, target_mode=self._target_mode,
                ),
                self._show_chats,
            )
        else:
            self._topic_ids.clear()
            self._request_topics(client, query, (0, 0, 0))

    def _show_chats(self, chats, *, selected_chat=None):
        self._chat_results = chats
        for row, (chat_id, title) in enumerate(chats):
            if self._direct:
                target = {"target_mode": self._target_mode, "chat_id": chat_id, "forum_topic_id": 0}
                data = target, {"chat_title": title, "topic_name": ""}
                label = f"{title}  ·  {self._chat_kind}  ·  Chat ID {chat_id}"
            elif self._channel:
                target = canonical_target({"target_mode": "channel", "channel_chat_id": chat_id})
                data = target, {"chat_title": title, "topic_name": ""}
                label = target_row(*data)
            else:
                data = chat_id, title
                label = tr('{0}  ·  群组  ·  Chat ID {1}').format(title, chat_id)
            self._add_result(label, data)
            if chat_id == selected_chat:
                self.results.setCurrentRow(row)
        if chats:
            message = tr('双击选择{0}。').format(self._chat_kind) if self._channel else tr("双击打开群组，再双击选择话题。")
        else:
            message = tr('未找到匹配的{0}。').format(self._chat_kind)
        if not self._local_list:
            message += tr(" 仅显示部分结果，可输入完整负数 Chat ID 精确查找。")
        self.status.setText(message)
        self._update_controls()

    def _can_leave_topics(self):
        return (self._chat is not None and not self._creating_topic
                and (self._worker is None or self._worker.login_ui is None))

    def _back_to_chats(self):
        if not self._can_leave_topics():
            return
        chat_id, _ = self._chat
        if self._worker is not None:
            self._success = None
            self._worker.request_stop()
        if self._showing_pinned:
            self._show_pinned(selected_chat=chat_id)
            self.query.setText(self._pinned_query)
            self.results.verticalScrollBar().setValue(self._list_scroll)
            return
        self._leave_topics()
        self._local_list = False
        self.query.setText(self._chat_query)
        self._show_chats(self._chat_results, selected_chat=chat_id)
        self.results.verticalScrollBar().setValue(self._list_scroll)

    def _show_all_chats(self):
        if self._worker is not None:
            return
        self._showing_pinned = False
        self._leave_topics()
        self.query.clear()
        self._search()

    def _request_topics(self, client, query, offset):
        chat_id, title = self._chat
        self._paged_query = query

        def show_topics(page):
            topics, self._next_offset = page
            for topic_id, name, closed in topics:
                if topic_id in self._topic_ids:
                    continue
                self._topic_ids.add(topic_id)
                label = f"{name}  ·  Topic ID {topic_id}" + (tr("  ·  已关闭") if closed else "")
                self._add_result(label, self._forum_selection(chat_id, title, topic_id, name))
            self.status.setText(f"{title} · Chat ID {chat_id}" if self._topic_ids else tr('{0} · 未找到匹配的话题').format(title))
            self._update_controls()

        self._start(lambda cancelled: TargetLookupWorker.directory(client, cancelled).topics(chat_id, query, offset),
                    show_topics)

    @staticmethod
    def _forum_selection(chat_id, title, topic_id, name):
        target = canonical_target({
            "target_mode": "forum_topic", "chat_id": chat_id, "forum_topic_id": topic_id,
        })
        return target, {"chat_title": title, "topic_name": name}

    def _create_topic(self):
        group = self._creation_group()
        if group is None or self._worker is not None:
            return
        chat_id, title = group
        name, accepted = QInputDialog.getText(
            self, tr('创建话题 · {0}').format(title),
            tr('目标群组 Chat ID {0}\n话题名称（1–128 字符）\n确认后会立即在 Telegram 创建话题。').format(chat_id),
        )
        if not accepted:
            return
        client = self._client()
        if client is None:
            self.status.setText(tr("请先登录并连接 Telegram。"))
            self._update_controls()
            return

        def select_created(topic):
            topic_id, name = topic
            self.selection = self._forum_selection(chat_id, title, topic_id, name)
            self.accept()

        self._creating_topic = True
        self._start(lambda _cancelled: client.create_forum_topic(chat_id, name), select_created,
                    status=tr("正在创建 Telegram 话题…"))

    def _load_more(self):
        client = self._client()
        if client is not None and self._next_offset is not None:
            self._request_topics(client, self._paged_query, self._next_offset)

    def _select(self, clicked=None):
        item = clicked if isinstance(clicked, QListWidgetItem) else self.results.currentItem()
        if item is None or item.isHidden() or self._worker is not None or not self._results_current():
            return
        first, second = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(first, int):
            if self._client() is None:
                self.status.setText(tr("请先登录并连接 Telegram。"))
                self._update_controls()
                return
            self._list_scroll = self.results.verticalScrollBar().value()
            self._pinned_query = self.query.text()
            self._chat = first, second
            self.query.clear()
            self._search()
            return
        self.selection = first, second
        self.accept()

    def closeEvent(self, event):
        if self._worker is not None:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self):
        if self._creating_topic:
            self.status.setText(tr("正在等待 Telegram 确认话题是否创建…"))
            return
        if self._worker is not None:
            self._closing = True
            self._worker.request_stop()
            self.status.setText(tr("正在结束 Telegram 查询…"))
            return
        super().reject()
