"""Browse Telegram destinations and create forum topics."""

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from ...config.snapshot import snapshot_config
from ...core.identity import canonical_target
from ..events import AuthBridge, GuiConsoleUI
from ..integration import GuiCancelToken
from ..target_lookup import TargetLookupWorker, has_telegram_credentials


class TargetPicker(QDialog):
    def __init__(self, session, config, preferences, can_login, parent=None, *, target_mode="forum_topic"):
        super().__init__(parent)
        self._target_mode = target_mode
        self._channel = target_mode == "channel"
        self._chat_kind = "频道" if self._channel else "群组"
        self.setWindowTitle("查找 Telegram 频道" if self._channel else "查找 Telegram 群组和话题")
        self.resize(620, 480)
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
        self._chat_results = ()
        self._showing_pinned = False
        self._next_offset = None
        self._paged_query = ""
        self._topic_ids = set()

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.back = QPushButton("返回群组列表")
        self.all_chats = QPushButton(f"全部{self._chat_kind}")
        self.all_chats.setToolTip(f"清除搜索条件，重新获取{self._chat_kind}")
        self.recent = QPushButton("最近目标")
        self.pinned = QPushButton("常用群组")
        self.login = QPushButton("登录 Telegram")
        for button in (self.back, self.all_chats, self.pinned, self.recent, self.login):
            button.setAutoDefault(False)
            controls.addWidget(button)
        self.pinned.setHidden(self._channel)
        controls.addStretch()
        layout.addLayout(controls)

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.search = QPushButton("搜索")
        self.search.setAutoDefault(False)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(self.search)
        layout.addLayout(search_row)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.results = QListWidget()
        layout.addWidget(self.results, 1)

        actions = QHBoxLayout()
        self.more = QPushButton("加载更多话题")
        self.more.setAutoDefault(False)
        self.create_topic = QPushButton("创建话题…")
        self.create_topic.setAutoDefault(False)
        self.pin_group = QPushButton("固定此群组")
        self.pin_group.setAutoDefault(False)
        self.choose = QPushButton("选择")
        self.choose.setAutoDefault(False)
        self.cancel = QPushButton("取消")
        self.cancel.setAutoDefault(False)
        actions.addWidget(self.more)
        actions.addWidget(self.create_topic)
        actions.addWidget(self.pin_group)
        actions.addStretch()
        actions.addWidget(self.cancel)
        actions.addWidget(self.choose)
        layout.addLayout(actions)

        self.back.clicked.connect(self._back_to_chats)
        self.all_chats.clicked.connect(self._show_all_chats)
        self.recent.clicked.connect(self._show_recent)
        self.pinned.clicked.connect(self._show_pinned)
        self.login.clicked.connect(self._login)
        self.search.clicked.connect(self._search)
        self.query.returnPressed.connect(self._search)
        self.query.textChanged.connect(self._update_controls)
        self.more.clicked.connect(self._load_more)
        self.create_topic.clicked.connect(self._create_topic)
        self.pin_group.clicked.connect(self._toggle_pin_group)
        self.choose.clicked.connect(self._select)
        self.results.itemDoubleClicked.connect(self._select)
        self.results.currentItemChanged.connect(self._update_controls)
        self.cancel.clicked.connect(self.reject)
        if not self._channel and self.preferences.pinned_groups:
            self._show_pinned()
        else:
            self._show_recent()
            if self._client() is not None:
                self._search()

    def _client(self):
        return self.session.target_client(self.config)

    def _update_controls(self, *_):
        busy = self._worker is not None
        connected = self._client() is not None
        group = self._selected_group()
        can_create_here = self._creation_group() is not None
        self.back.setVisible(self._chat is not None)
        self.back.setEnabled(self._can_leave_topics())
        self.all_chats.setEnabled(not busy)
        self.more.setVisible(self._next_offset is not None)
        self.more.setEnabled(not busy and connected and self.query.text().strip() == self._paged_query)
        self.create_topic.setVisible(can_create_here)
        self.create_topic.setEnabled(can_create_here and not busy and connected)
        self.pin_group.setVisible(group is not None)
        self.pin_group.setEnabled(group is not None and not busy)
        if group is not None:
            pinned = group[0] in self.preferences.pinned_groups
            self.pin_group.setText("取消固定" if pinned else "固定此群组")
        self.cancel.setEnabled(not self._creating_topic)
        self.login.setVisible(not connected)
        self.login.setEnabled(not busy)
        self.choose.setText("打开话题列表" if self._showing_pinned and self._chat is None else "选择")
        self.choose.setEnabled(not busy and self.results.currentItem() is not None)
        for widget in (self.query, self.search, self.results, self.recent, self.pinned):
            widget.setEnabled(not busy)
        self.query.setPlaceholderText("按话题名称搜索" if self._chat else f"按{self._chat_kind}名称搜索")

    def _add_result(self, text, data):
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, data)
        self.results.addItem(item)

    def _leave_topics(self):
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
            summary = self.preferences.format_target_summary(target)
            self._add_result(f"{summary}  ·  {self._ids(target)}", (target, names))
        self.status.setText("最近目标" if self.results.count() else f"登录后可浏览和搜索{self._chat_kind}。")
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
            "选择常用群组后，可直接创建话题或打开话题列表。"
            if chats else "在群组列表中选中一个群组，再点击“固定此群组”。"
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
            self.status.setText(f"无法保存常用群组：{error}")
            return
        if self._showing_pinned and self._chat is None:
            self._show_pinned(selected_chat=chat_id)
        self._update_controls()
        self.status.setText(f"{'已固定' if pin else '已取消固定'}群组：{title}")

    @staticmethod
    def _ids(target):
        ids = f"Chat ID {target['chat_id']}"
        if target["forum_topic_id"]:
            ids += f" · Topic ID {target['forum_topic_id']}"
        return ids

    def _start(self, operation, success, *, login_ui=None, status="正在查询 Telegram…"):
        if self._worker is not None:
            return
        self._success = success
        self._worker = TargetLookupWorker(operation, self, login_ui=login_ui)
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
            self.status.setText("已取消 Telegram 查询或登录")
        elif worker.error is not None:
            self.status.setText(str(worker.error))
        else:
            success(worker.result)

    def _login(self):
        if self._client() is not None:
            self._search()
            return
        if not has_telegram_credentials(self.config):
            self.status.setText("请先在“设置 → Telegram”填写 API ID 和 API Hash。")
            return
        if not self.can_login():
            self.status.setText("现有上传任务正在连接 Telegram。连接后可搜索目标。")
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
                self.status.setText("已连接 Telegram，可直接打开常用群组或创建话题。")
            else:
                self._search()

        self._start(login, show_after_login, login_ui=ui, status="正在登录 Telegram…")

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
        value, accepted = QInputDialog.getText(self, "Telegram 登录", text, echo)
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
            self.status.setText("请先登录并连接 Telegram。")
            self._update_controls()
            return
        query = self.query.text().strip()
        self._next_offset = None
        self.results.clear()
        if self._chat is None:
            self._showing_pinned = False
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
            if self._channel:
                target = canonical_target({"target_mode": "channel", "channel_chat_id": chat_id})
                data = target, {"chat_title": title, "topic_name": ""}
            else:
                data = chat_id, title
            self._add_result(f"{title}  ·  {self._chat_kind}  ·  Chat ID {chat_id}", data)
            if chat_id == selected_chat:
                self.results.setCurrentRow(row)
        if chats:
            message = "选择频道以填写频道 Chat ID。" if self._channel else "打开群组，再选择话题。"
        else:
            message = f"未找到匹配的{self._chat_kind}。"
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
            return
        self._leave_topics()
        self.query.setText(self._chat_query)
        self._show_chats(self._chat_results, selected_chat=chat_id)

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
                label = f"{name}  ·  Topic ID {topic_id}" + ("  ·  已关闭" if closed else "")
                self._add_result(label, self._forum_selection(chat_id, title, topic_id, name))
            self.status.setText(f"{title} · Chat ID {chat_id}" if self._topic_ids else f"{title} · 未找到匹配的话题")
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
            self, f"创建话题 · {title}",
            f"目标群组 Chat ID {chat_id}\n话题名称（1–128 字符）\n确认后会立即在 Telegram 创建话题。",
        )
        if not accepted:
            return
        client = self._client()
        if client is None:
            self.status.setText("请先登录并连接 Telegram。")
            self._update_controls()
            return

        def select_created(topic):
            topic_id, name = topic
            self.selection = self._forum_selection(chat_id, title, topic_id, name)
            self.accept()

        self._creating_topic = True
        self._start(lambda _cancelled: client.create_forum_topic(chat_id, name), select_created,
                    status="正在创建 Telegram 话题…")

    def _load_more(self):
        client = self._client()
        if client is not None and self._next_offset is not None:
            self._request_topics(client, self._paged_query, self._next_offset)

    def _select(self, *_):
        item = self.results.currentItem()
        if item is None or self._worker is not None:
            return
        first, second = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(first, int):
            if self._client() is None:
                self.status.setText("请先登录并连接 Telegram。")
                self._update_controls()
                return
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
            self.status.setText("正在等待 Telegram 确认话题是否创建…")
            return
        if self._worker is not None:
            self._closing = True
            self._worker.request_stop()
            self.status.setText("正在结束 Telegram 查询…")
            return
        super().reject()
