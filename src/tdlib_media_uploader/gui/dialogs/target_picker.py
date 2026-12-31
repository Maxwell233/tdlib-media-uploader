"""Browse Telegram destinations and create forum topics."""

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidgetItem, QMessageBox, QPushButton,
)

from ...config.snapshot import snapshot_config
from ...core.identity import canonical_target
from ..components.primitives import ElidedLabel
from ..events import AuthBridge, GuiConsoleUI
from ..integration import GuiCancelToken
from .qr_login_dialog import QrLoginDialog
from ..target_lookup import TargetLookupWorker, has_telegram_credentials
from ...telegram.targets import TargetDirectory, TargetRejected
from ..theme import SPACE
from .target_ui import target_buttons, target_layout, target_list, target_row


class TargetPicker(QDialog):
    def __init__(self, session, config, preferences, can_login, parent=None, *,
                 target_mode="forum_topic", allow_plain_group=False, source_mode=False):
        super().__init__(parent)
        self._target_mode = target_mode
        self._all_targets = target_mode == "all"
        self._channel = target_mode == "channel"
        self._allow_plain_group = bool((allow_plain_group or self._all_targets) and not self._channel)
        self.source_mode = bool(source_mode)
        self._chat_kind = "频道、群组和话题" if self._all_targets else ("频道" if self._channel else "群组")
        title = (
            "查找 Telegram 转发目标" if self._all_targets
            else ("查找 Telegram 频道" if self._channel else "查找 Telegram 群组和话题")
        )
        self.setWindowTitle("查找 Telegram 来源" if self.source_mode else title)
        self.session = session
        self.config = snapshot_config(config, immutable=True)
        self.preferences = preferences
        self.can_login = can_login
        self.selection = None
        self._pending_selection = None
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

        layout = target_layout(
            self, ("查找来源 · 频道、群组和话题" if self.source_mode else "查找频道、群组和话题")
            if self._all_targets else ("查找频道" if self._channel else "查找群组和话题")
        )
        self.account = ElidedLabel()
        self.account.setObjectName("mutedLabel")
        layout.addWidget(self.account)
        controls = QHBoxLayout()
        self.back = QPushButton("返回列表" if self._all_targets else "返回群组列表")
        self.all_chats = QPushButton(f"浏览{self._chat_kind}")
        self.all_chats.setToolTip(f"清除搜索条件，重新获取{self._chat_kind}")
        self.recent = QPushButton("最近目标")
        self.pinned = QPushButton("常用目标")
        self.login = QPushButton("登录 Telegram")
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
        self.search = QPushButton("搜索")
        self.search.setObjectName("secondaryButton")
        self.search.setAutoDefault(False)
        self.manual_id = QPushButton("手动填写 ID")
        self.manual_id.setObjectName("secondaryButton")
        self.manual_id.setAutoDefault(False)
        self.manual_id.setToolTip("直接输入负数 Chat ID 或 @用户名，不依赖搜索结果")
        search_row.addWidget(self.query, 1)
        search_row.addWidget(self.search)
        search_row.addWidget(self.manual_id)
        layout.addLayout(search_row)

        self.status = QLabel()
        self.status.setObjectName("mutedLabel")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setWordWrap(True)
        self.search_hint = QLabel("搜索条件已更改，按回车或点击“搜索”更新列表。")
        self.search_hint.setObjectName("mutedLabel")
        layout.addWidget(self.search_hint)
        layout.addWidget(self.status)
        self.results = target_list("查找结果")
        layout.addWidget(self.results, 1)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE["xs"])
        self.more = QPushButton("加载更多话题")
        self.more.setAutoDefault(False)
        self.create_topic = QPushButton("创建话题…")
        self.create_topic.setAutoDefault(False)
        self.pin_group = QPushButton("固定此目标")
        self.pin_group.setAutoDefault(False)
        for button in (self.more, self.create_topic, self.pin_group):
            button.setObjectName("secondaryButton")
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        buttons, self.choose, self.cancel = target_buttons(self, "选择", self._select)
        layout.addWidget(buttons)

        self.back.clicked.connect(self._back_to_chats)
        self.all_chats.clicked.connect(self._show_all_chats)
        self.recent.clicked.connect(self._show_recent)
        self.pinned.clicked.connect(self._show_pinned)
        self.login.clicked.connect(self._login)
        self.search.clicked.connect(self._search)
        self.manual_id.clicked.connect(self._manual_id)
        self.query.returnPressed.connect(self._submit_query)
        self.query.textChanged.connect(self._query_changed)
        self.more.clicked.connect(self._load_more)
        self.create_topic.clicked.connect(self._create_topic)
        self.pin_group.clicked.connect(self._toggle_pin_group)
        self.results.itemActivated.connect(self._select)
        self.results.currentItemChanged.connect(self._update_controls)
        if not self._channel and self.preferences.pinned_groups:
            self._show_pinned()
        else:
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
            self.status.setText("本地无匹配目标。连接后可点击“在线搜索”或“手动填写 ID”。")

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
        connected = self._client() is not None
        account = getattr(self.session, "account_label", "") if connected else ""
        self.account.setText(f"当前账号 · {account}" if account else "")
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
            self.pin_group.setText("取消固定" if pinned else "固定此目标")
        self.cancel.setEnabled(not self._creating_topic)
        self.login.setVisible(not connected)
        self.login.setEnabled(not busy)
        item = self.results.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        channel_target = (
            isinstance(data, tuple) and len(data) == 2
            and isinstance(data[0], dict)
            and data[0].get("target_mode") == "channel"
        )
        plain_group = (
            isinstance(data, tuple) and len(data) == 2
            and isinstance(data[0], dict)
            and data[0].get("target_mode") == "forum_topic"
            and not data[0].get("forum_topic_id")
        )
        browse_groups = (
            not self._channel and not channel_target and self._chat is None and not plain_group
            and (self._showing_pinned or not self._local_list)
        )
        choose_text = (
            "打开话题列表" if browse_groups else
            ("使用此频道" if self._channel or channel_target
             else ("使用此群组" if plain_group else "使用此话题"))
        )
        self.choose.setText(choose_text)
        self.choose.setEnabled(not busy and current and item is not None and not item.isHidden())
        self.results.setEnabled(not busy and current)
        for widget in (self.query, self.search, self.recent, self.pinned, self.manual_id):
            widget.setEnabled(not busy)
        self.search.setEnabled(not busy and connected)
        local = self._local_list and self._chat is None
        self.search.setText("在线搜索" if local else "搜索")
        if local:
            self.query.setPlaceholderText("筛选常用目标" if self._showing_pinned else "按名称或 ID 筛选最近目标")
        elif self._chat:
            self.query.setPlaceholderText("按话题名称搜索")
        elif self._channel:
            self.query.setPlaceholderText("按频道名称或 Chat ID 搜索")
        elif self._all_targets:
            self.query.setPlaceholderText("按频道/群组名称、Chat ID 或 -100...:话题ID 搜索")
        else:
            self.query.setPlaceholderText("按群组名称、Chat ID 或 -100...:话题ID 搜索")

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
            if not self._all_targets and target["target_mode"] != self._target_mode:
                continue
            if not self._allow_plain_group and target["target_mode"] == "forum_topic" and not target["forum_topic_id"]:
                continue
            names = self.preferences.get_target_label(target)
            self._add_result(target_row(target, names), (target, names))
        if self.results.count():
            self.status.setText("选择最近使用的目标，可按名称或 ID 筛选。")
        elif self._client() is None:
            self.status.setText(f"登录后可浏览和搜索{self._chat_kind}。")
        else:
            self.status.setText(f"暂无最近目标，可按{self._chat_kind}名称或 Chat ID 搜索。")
        self._update_controls()

    def _show_pinned(self, *, selected_chat=None):
        if self._channel:
            return
        self._showing_pinned = True
        self._leave_topics()
        self.query.clear()
        known = {}
        for target in self.preferences.recent_targets:
            if not target.get("chat_id") or target.get("forum_topic_id"):
                continue
            if target.get("target_mode") == "channel":
                known[target["chat_id"]] = (True, True)
            elif target.get("target_mode") == "forum_topic":
                known[target["chat_id"]] = (False, False)
        for entry in self._chat_results:
            if len(entry) >= 4 and (not entry[2] or entry[3]):
                known[entry[0]] = (bool(entry[2]), bool(entry[3]))
        chats = tuple(
            (chat_id, title, *known.get(chat_id, (True, False)))
            for chat_id, title in self.preferences.pinned_groups.items()
        )
        self._show_chats(chats, selected_chat=selected_chat)
        if chats and self.results.currentItem() is None:
            self.results.setCurrentRow(0)
        self.status.setText(
            "选择常用目标后，可直接创建话题或打开话题列表。"
            if chats else "在目标列表中选中一个频道或群组，再点击“固定此目标”。"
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
            self.status.setText(f"无法保存常用目标：{error}")
            return
        if self._showing_pinned and self._chat is None:
            self._show_pinned(selected_chat=chat_id)
        self._update_controls()
        self.status.setText(f"{'已固定' if pin else '已取消固定'}目标：{title}")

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
            if self.source_mode and isinstance(worker.error, TargetRejected):
                self.status.setText(str(worker.error))
                QMessageBox.warning(
                    self, "来源不可用",
                    f"当前登录账号无法读取该来源：{worker.error}\n\n"
                    "可能原因：已退出该频道/群组、频道已删除，或最近目标来自其他账号。\n"
                    "请重新在线选择来源，或点击「手动填写 ID」。",
                )
                return
            if (self.source_mode and self._pending_selection
                    and isinstance(worker.error, (TimeoutError, OSError, RuntimeError, ValueError))):
                # Network/session errors degrade to cached names; the history
                # scan verifies the source again before reading messages.
                self.selection = self._pending_selection
                self.accept()
                return
            self.status.setText(str(worker.error))
        else:
            success(worker.result)

    def _confirm_selection(self, target, names):
        """Accept a target, verifying source accessibility first when needed."""
        names = dict(names or {})
        client = self._client() if self.source_mode else None
        if client is None:
            self.selection = target, names
            self.accept()
            return
        self._pending_selection = target, names
        self._start(
            lambda cancelled: TargetLookupWorker.directory(client, cancelled).verify_source(target),
            self._source_verified,
            status="正在在线核对当前账号能否读取该来源…",
        )

    def _source_verified(self, verified):
        target, names = self._pending_selection
        verified_names = (verified[1] if verified else None) or {}
        for key, value in verified_names.items():
            if value:
                names[key] = value
        self.selection = target, names
        self.accept()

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
        auth.qr_requested.connect(lambda link: self._show_qr_login(link, ui), Qt.ConnectionType.QueuedConnection)
        auth.qr_hidden.connect(self._hide_qr_login, Qt.ConnectionType.QueuedConnection)
        ui.message_added.connect(self._login_message, Qt.ConnectionType.QueuedConnection)

        def login(_cancelled):
            from ...telegram.tdlib_common import TDJsonClient

            with self.session.acquire(ui, "TDLib Media Uploader", config=self.config, factory=TDJsonClient):
                token = GuiCancelToken(ui.cancel_event, ui.stop_after_current_event)
                self.session.wait_until_ready(token, timeout=30)

        def show_after_login(_result):
            if self._showing_pinned and self._chat is None:
                self.status.setText("已连接 Telegram，可直接打开常用目标或创建话题。")
            else:
                self._search()

        self._start(login, show_after_login, login_ui=ui, status="正在登录 Telegram…")

    @Slot(str, str)
    def _login_message(self, _level, text):
        if self._worker is not None and self._worker.login_ui is not None:
            self.status.setText(text)

    def _show_qr_login(self, link: str, ui: GuiConsoleUI):
        dialog = getattr(self, "_qr_dialog", None)
        if dialog is None:
            dialog = QrLoginDialog(self)
            dialog.refresh_requested.connect(self._refresh_qr_login)
            dialog.phone_login_requested.connect(self._switch_qr_to_phone)
            dialog.cancelled.connect(self._cancel_qr_login)
            self._qr_dialog = dialog
        self._qr_ui = ui
        dialog.set_link(link)
        dialog.show()
        dialog.raise_()

    def _hide_qr_login(self):
        dialog = getattr(self, "_qr_dialog", None)
        if dialog is not None:
            dialog.hide()

    def _refresh_qr_login(self):
        ui = getattr(self, "_qr_ui", None)
        client = getattr(ui, "_client", None)
        if client is None:
            return
        try:
            client.request({"@type": "requestQrCodeAuthentication", "other_user_ids": []}, timeout=20)
        except Exception as exc:
            if self._qr_dialog is not None:
                self._qr_dialog.set_status(f"刷新失败：{type(exc).__name__}: {exc}")

    def _switch_qr_to_phone(self):
        ui = getattr(self, "_qr_ui", None)
        if ui is not None:
            ui.qr_mode = "phone"
            ui.info("已切换为手机号登录。")

    def _cancel_qr_login(self):
        ui = getattr(self, "_qr_ui", None)
        self._hide_qr_login()
        if ui is not None:
            ui.request_immediate_stop()
        if self._worker is not None:
            self._worker.request_stop()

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

    @staticmethod
    def _parse_manual_id(raw):
        text = str(raw or "").strip()
        topic_id, has_topic = 0, False
        link_chat_id = TargetDirectory._link_chat_id(text)
        if link_chat_id:
            return str(link_chat_id), 0, False
        if "t.me/" not in text.lower():
            for sep in (":", "/"):
                if sep in text:
                    head, _, tail = text.rpartition(sep)
                    if not (tail and tail.isascii() and tail.isdigit()):
                        return None, 0, False
                    topic_id, has_topic = int(tail), True
                    text = head.strip()
                    break
        by_id = text.startswith("-") and text.isascii() and text[1:].isdigit()
        if by_id or text.startswith("@") or "t.me/" in text.lower():
            return text, topic_id, has_topic
        return None, 0, False

    @Slot()
    def _manual_id(self):
        if self._worker is not None:
            return
        prompt = (
            "频道 Chat ID（例如 -1001234567890）或 @用户名"
            if self._channel else
            ("频道或群组 Chat ID（例如 -1001234567890）或 @用户名；话题可附加 :话题 ID"
             if self._all_targets else
             "群组 Chat ID 与话题 ID（例如 -1001234567890:41），或群组 Chat ID / @用户名")
        )
        value, accepted = QInputDialog.getText(self, "手动填写目标 ID", prompt)
        if not accepted:
            return
        raw = str(value or "").strip()
        if not raw:
            self.status.setText("未填写目标 ID。")
            return
        chat_text, topic_id, has_topic = self._parse_manual_id(raw)
        if chat_text is None:
            self.status.setText("ID 格式无效：请输入负数 Chat ID 或 @用户名（群组可附加 :话题 ID）。")
            return
        if has_topic and topic_id <= 0:
            self.status.setText("话题 ID 必须是大于 0 的数字。")
            return
        client = self._client()
        if client is None:
            self._manual_offline(chat_text, topic_id, has_topic, raw)
            return

        def operation(cancelled):
            directory = TargetLookupWorker.directory(client, cancelled)
            if self._all_targets:
                return directory.resolve_mixed(chat_text, allow_plain_group=True)
            return directory.resolve_with_kind(
                chat_text, target_mode=self._target_mode, allow_plain_group=self._allow_plain_group,
            )

        def done(choices):
            self._apply_manual_choices(choices, topic_id, has_topic, raw)

        self._start(operation, done, status=f"正在核对目标 {chat_text}…")

    def _manual_offline(self, chat_text, topic_id, has_topic, raw):
        if not (chat_text.startswith("-") and chat_text.isascii() and chat_text[1:].isdigit()):
            self.status.setText("按用户名查找需要连接 Telegram；请直接输入负数 Chat ID。")
            return
        chat_id = int(chat_text)
        title = str(chat_id)
        if self._channel:
            self._confirm_selection(
                canonical_target({"target_mode": "channel", "channel_chat_id": chat_id}),
                {"chat_title": title, "topic_name": ""},
            )
            return
        if has_topic and topic_id > 0:
            self._confirm_selection(*self._forum_selection(chat_id, title, topic_id, ""))
            return
        if self._allow_plain_group and not self._all_targets:
            self._confirm_selection(*self._group_selection(chat_id, title))
            return
        self.status.setText(
            "离线填写时无法区分频道与普通群组，请连接 Telegram 后核对目标类型；"
            "话题目标可直接输入 -1001234567890:41。"
        )

    def _apply_manual_choices(self, choices, topic_id, has_topic, raw):
        if not choices:
            kind = "转发目标" if self._all_targets else ("频道" if self._channel else "群组")
            self.status.setText(f"未找到匹配的{kind}：{raw}。请核对 ID / 用户名，以及当前账号是否已加入。")
            return
        choice = choices[0]
        chat_id, title = choice[0], choice[1]
        is_forum = choice[2] if len(choice) > 2 else True
        is_channel = choice[3] if len(choice) > 3 else False
        if self._channel or (self._all_targets and is_channel):
            self._confirm_selection(
                canonical_target({"target_mode": "channel", "channel_chat_id": chat_id}),
                {"chat_title": title, "topic_name": ""},
            )
            return
        if has_topic and topic_id > 0:
            self._confirm_selection(*self._forum_selection(chat_id, title, topic_id, ""))
            return
        if self._allow_plain_group and not is_forum:
            self._confirm_selection(*self._group_selection(chat_id, title))
            return
        self._chat = chat_id, title
        self._local_list = False
        self._showing_pinned = False
        self._chat_query = ""
        self.query.clear()
        self._search()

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
            self._local_list = False
            self._chat_query = query
            chat_text, topic_id, has_topic = self._parse_manual_id(query)
            by_id_with_topic = bool(
                chat_text and chat_text.startswith("-") and chat_text.isascii() and chat_text[1:].isdigit()
            )
            if has_topic and topic_id > 0 and by_id_with_topic and not self._channel:
                self._start(
                    lambda cancelled: TargetLookupWorker.directory(client, cancelled).resolve_topic(
                        int(chat_text), topic_id,
                    ),
                    self._show_exact_topic,
                    status=f"正在核对群组和话题 {chat_text}:{topic_id}…",
                )
                return
            def _lookup(cancelled):
                directory = TargetLookupWorker.directory(client, cancelled)
                if self._all_targets:
                    return directory.mixed_chats(query, allow_plain_group=True)
                if self._allow_plain_group:
                    return directory.chats_with_kind(
                        query, target_mode=self._target_mode, allow_plain_group=True,
                    )
                return directory.chats(query, target_mode=self._target_mode)

            self._start(_lookup, self._show_chats)
        else:
            self._topic_ids.clear()
            self._request_topics(client, query, (0, 0, 0))

    def _show_exact_topic(self, choice):
        chat_id, title, topic_id, name = choice
        self._confirm_selection(*self._forum_selection(chat_id, title, topic_id, name))

    def _show_chats(self, chats, *, selected_chat=None):
        self._chat_results = chats
        for row, entry in enumerate(chats):
            chat_id, title = entry[0], entry[1]
            is_forum = entry[2] if len(entry) > 2 else True
            is_channel = entry[3] if len(entry) > 3 else False
            if self._channel or (self._all_targets and is_channel):
                target = canonical_target({"target_mode": "channel", "channel_chat_id": chat_id})
                data = target, {"chat_title": title, "topic_name": ""}
                label = target_row(*data)
            elif self._allow_plain_group and not is_forum:
                data = self._group_selection(chat_id, title)
                label = f"{title}  ·  群组  ·  Chat ID {chat_id}"
            else:
                data = chat_id, title
                label = f"{title}  ·  群组  ·  Chat ID {chat_id}"
            self._add_result(label, data)
            if chat_id == selected_chat:
                self.results.setCurrentRow(row)
        if chats:
            message = (
                ("选择频道后即可作为来源使用。" if self.source_mode
                 else "选择频道后即可直接使用。") if self._channel else
                "选择频道或普通群组，或打开带话题的群组再选择话题。"
                if self._all_targets else
                ("选择普通群组，或打开带话题的群组再选择话题。"
                 if self._allow_plain_group else "打开群组，再选择话题。")
            )
        else:
            message = f"未找到匹配的{self._chat_kind}。"
        if not self._local_list:
            topic_hint = "，群组话题可直接输入 -100...:话题ID" if not self._channel else ""
            message += f" 可输入完整负数 Chat ID 精确查找{topic_hint}，或点击“手动填写 ID”。"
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

    @staticmethod
    def _group_selection(chat_id, title):
        target = canonical_target({
            "target_mode": "forum_topic", "chat_id": chat_id, "forum_topic_id": 0,
        })
        return target, {"chat_title": title, "topic_name": ""}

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
            self._confirm_selection(*self._forum_selection(chat_id, title, topic_id, name))

        self._creating_topic = True
        self._start(lambda _cancelled: client.create_forum_topic(chat_id, name), select_created,
                    status="正在创建 Telegram 话题…")

    def _load_more(self):
        client = self._client()
        if client is not None and self._next_offset is not None:
            self._request_topics(client, self._paged_query, self._next_offset)

    def _select(self, *_):
        item = self.results.currentItem()
        if item is None or item.isHidden() or self._worker is not None or not self._results_current():
            return
        first, second = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(first, int):
            if self._client() is None:
                self.status.setText("请先登录并连接 Telegram。")
                self._update_controls()
                return
            self._list_scroll = self.results.verticalScrollBar().value()
            self._pinned_query = self.query.text()
            self._chat = first, second
            self.query.clear()
            self._search()
            return
        self._confirm_selection(first, second)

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
