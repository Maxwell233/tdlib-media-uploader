"""Opt-in automation. Reuse the normal scanner, queue and account validation."""

import json
from dataclasses import asdict
from time import time
from uuid import uuid4
from datetime import datetime
from PySide6.QtCore import Qt, QObject, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QCheckBox,
    QComboBox,
    QSpinBox,
    QFormLayout,
    QListWidget,
    QMessageBox,
    QLabel,
    QApplication,
    QDialogButtonBox,
)
from ..automation import rules, notify
from ..core.archive import database, options, save_options
from ..config.snapshot import snapshot_config
from ..core.identity import validate_send_target
from ..i18n import label as L
from ..upload.queue import TaskStatus
from ..upload.schedule import Schedule
from . import config_service
from .target_lookup import TargetLookupWorker
from .dialogs.schedule import edit_schedule


def number(value, lower, upper):
    field = QSpinBox()
    field.setRange(lower, upper)
    field.setValue(value)
    return field


class Automation(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.exit_pending = False
        self.job = None
        self.delivery = None
        self.resume = window.queue.store.was_running
        self.initial_revision = window.queue.store.revision
        self.last = ""
        self.settings = {}
        self.retry = {}
        self.refresh()
        window.queue.timer.timeout.connect(self.tick)
        window.task_page.queue_menu.addAction(
            L("自动上传与通知…", "Automation and notifications…"), self.show
        )
        window.home.automation.clicked.connect(self.show)

    def refresh(self):
        try:
            self.settings = options()
            self.active = any(r.get("enabled") for _, r, _, _ in rules.rules())
        except (RuntimeError, OSError, ValueError) as err:
            self.active = False
            self.last = str(err)

    def show(self):
        AutomationDialog(self).exec()
        self.refresh()

    def before_close(self, event):
        for worker in (self.job, self.delivery):
            if worker:
                self.exit_pending = True
                self.window.queue.closing = True
                worker.request_stop()
                event.ignore()
                return True
        return False

    def finished(self, task):
        w = self.window
        if w.queue.write_blocked:
            return
        try:
            done = all(t.status in (TaskStatus.COMPLETED, TaskStatus.SKIPPED) for t in w.queue.store.tasks)
            notify.enqueue(
                task,
                w.queue.newly_confirmed,
                self.settings,
                drained=done,
                elapsed=getattr(w, "transfer_elapsed", 0),
            )
            self.send()
        except (OSError, RuntimeError, ValueError) as error:
            self.last = str(error)
        try:
            if task.status == TaskStatus.COMPLETED and w.queue.newly_confirmed:
                self.catalog(task.target, task.account_id)
        except (OSError, RuntimeError, ValueError) as error:
            self.last = str(error)

    def catalog(self, target, account):
        page = self.window.messages_page
        if not page.records.auto_catalogs(target):
            return
        data = json.dumps(dict(target), sort_keys=True)
        delay = self.settings.get("catalog_delay", 0)
        with database().write() as db:
            db.execute(
                "INSERT OR IGNORE INTO catalog_jobs VALUES (?,?,?,'')",
                (str(account) + "|" + data, data, time() + delay * 60),
            )

    def catalog_tick(self, account):
        with database().read() as db:
            job = db.execute(
                "SELECT id,target FROM catalog_jobs WHERE id LIKE ? AND due<=? ORDER BY due LIMIT 1",
                (str(account) + "|%", time()),
            ).fetchone()
        if job:
            key, raw = job
            with database().write() as db:
                db.execute("UPDATE catalog_jobs SET due=? WHERE id=?", (time() + 300, key))
            self.window.messages_page.after_upload(json.loads(raw), job=key)

    def send(self):
        if self.delivery or not self.settings.get("notify"):
            return
        with database().read() as db:
            if not db.execute(
                "SELECT 1 FROM notification_events WHERE due<=? AND kind=? AND attempts<5 LIMIT 1",
                (time(), self.settings.get("provider")),
            ).fetchone():
                return
        worker = TargetLookupWorker(lambda stop: notify.deliver(self.settings), self)
        self.delivery = worker

        def finish():
            self.delivery = None
            if self.exit_pending:
                QTimer.singleShot(0, self.window.request_exit)
            if worker.result is False or worker.error:
                self.last = L("通知失败，检查 HTTPS 地址和连接", "Notification failed. Check HTTPS endpoint.")
            worker.deleteLater()

        worker.finished.connect(finish, Qt.QueuedConnection)
        worker.start()

    def tick(self):
        w = self.window
        q = w.queue
        if (
            q.closing
            or q.confirming_exit
            or q.write_blocked
            or q.store.error
            or self.job
            or QApplication.activeModalWidget()
        ):
            return
        try:
            self.send()
            if (
                w.scanners
                or q.recovery_busy
                or q.committing
                or w.worker
                or w._target_check_worker
                or w._cache_clear_worker
                or w.messages_page.worker
                or w._target_editor_open
            ):
                return
            account = w.telegram_session.account_id
            if not account or not w.telegram_session.target_client(config_service.get_config()):
                return
            if self.resume:
                self.resume = False
                if (
                    self.settings.get("resume")
                    and q.store.revision == self.initial_revision
                    and q.store.paused
                    and not q.store.blocked_reason
                    and all(t.account_id == account for t in q.store.tasks if t.status == TaskStatus.PENDING)
                    and w.inflight_page.record_count == 0
                ):
                    q.set_paused(False)
                    return
                if self.settings.get("resume") and q.store.paused:
                    self.last = (q.store.blocked_reason or
                        L("自动继续已跳过，请核对账号、队列变更和未确认发送。","Resume skipped. Check account, queue changes and unresolved sends."))
                    w.statusBar().showMessage(self.last)
            self.catalog_tick(account)
            if w.messages_page.worker or not self.active or q.store.paused or q.store.blocked_reason:
                return
            for key, rule, due, _ in rules.rules():
                if rule["enabled"] and rule["account"] == account and due <= time():
                    self.start(key, rule)
                    return
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            self.last = str(error)

    def start(self, key, rule):
        w = self.window
        config = snapshot_config(config_service.get_config(), immutable=True)
        worker = TargetLookupWorker(lambda stop: rules.scan(key, rule, config, worker.cancelled), self)
        self.job = worker

        def finish():
            self.job = None
            worker.deleteLater()
            if self.exit_pending:
                QTimer.singleShot(0, self.window.request_exit)
            if w.queue.closing or w.queue.confirming_exit or worker.cancelled.is_set():
                return
            try:
                if worker.error:
                    raise worker.error
                task, held = worker.result
                latest = next((r for k, r, _, _ in rules.rules() if k == key), None)
                if (
                    not latest
                    or not latest["enabled"]
                    or dict(latest, initialized=True) != dict(rule, initialized=True)
                    or w.telegram_session.account_id != rule["account"]
                    or w.queue.store.paused
                    or w.queue.recovery_busy
                    or w.queue.write_blocked
                    or w.queue.committing
                    or w.queue.store.blocked_reason
                ):
                    return
                count = 0
                if task:
                    if len(task.items) >= 500 or len(task.plans) >= 500:
                        from .task_builder import commit
                        def saved():
                            try:
                                rules.outcome(key, f"+{len(task.items)} / {held}", rule["minutes"] * 60)
                            except (OSError, RuntimeError) as error:
                                self.last = str(error)
                        if w._target_check_worker or w.worker:
                            return
                        rules.outcome(key, "…", rule["minutes"] * 60)
                        commit(w, task, saved, watch_rule=key)
                        return
                    w.queue.store.enqueue(task, watch_rule=key)
                    w.queue.changed.emit()
                    count = len(task.items)
                self.retry.pop(key, None)
                self.last = L("入队 / 待核对 ", "Queued / review ") + f"{count} / {held}"
                rules.outcome(key, self.last, rule["minutes"] * 60)
                w.queue.schedule()
            except Exception as error:
                self.last = str(error)
                retries = self.retry[key] = self.retry.get(key, 0) + 1
                try:
                    rules.outcome(key, self.last, min(30 * 2 ** min(8, retries - 1), rule["minutes"] * 60))
                except (RuntimeError, OSError):
                    self.active = False
            w.statusBar().showMessage(self.last)

        worker.finished.connect(finish, Qt.QueuedConnection)
        worker.start()


class AutomationDialog(QDialog):
    def __init__(self, manager):
        super().__init__(manager.window)
        self.manager = manager
        self.setWindowTitle(L("自动上传与通知", "Automation and notifications"))
        self.resize(800, 570)
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                L(
                    "先登录并在媒体上传页配置来源和目标。启用规则后，保持应用和队列运行。",
                    "Sign in and configure the upload page first. Keep the queue and app running.",
                )
            )
        )
        self.list = QListWidget()
        layout.addWidget(self.list)
        line = QHBoxLayout()
        layout.addLayout(line)
        for text, action in [
            (L("添加当前来源", "Add current source"), self.add),
            (L("编辑", "Edit"), self.edit),
            (L("暂停 / 启用", "Pause / enable"), self.toggle),
            (L("立即扫描", "Scan now"), self.now),
            (L("重新纳入已移除文件", "Rearm removed files"), self.rearm),
            (L("删除", "Delete"), self.remove),
        ]:
            button = QPushButton(text)
            button.clicked.connect(action)
            line.addWidget(button)
        self.reload()
        form = QFormLayout()
        layout.addLayout(form)
        cfg = manager.settings
        self.resume = QCheckBox(
            L("重启后连接到同一账号时自动继续安全任务", "Resume eligible tasks after reconnecting on restart")
        )
        self.resume.setChecked(cfg.get("resume", False))
        form.addRow(self.resume)
        self.sample = QCheckBox(
            L("疑似重复检测（读取文件首尾）", "Check similar files (sample first and last blocks)")
        )
        self.sample.setChecked(cfg.get("sample", False))
        form.addRow(self.sample)
        self.floor = number(cfg.get("min_gb", 5), 0, 10000)
        self.percent = number(cfg.get("min_percent", 5), 0, 95)
        self.delay = number(cfg.get("catalog_delay", 0), 0, 1440)
        self.keep = number(cfg.get("retention", 0), 0, 36500)
        self.retries = number(cfg.get("offline_retries", 0), 0, 100)
        form.addRow(L("来源离线重试次数", "Offline volume retries"), self.retries)
        form.addRow(L("磁盘保留 GiB", "Disk reserve GiB"), self.floor)
        form.addRow(L("磁盘保留 %", "Disk reserve %"), self.percent)
        form.addRow(L("目录更新延迟（分钟）", "Catalog delay (min)"), self.delay)
        form.addRow(L("历史保留天数，0 永久", "History days, 0 forever"), self.keep)
        self.provider = QComboBox()
        self.provider.addItems(["JSON Webhook", "Synology Chat", "Telegram Bot", "Bark"])
        self.provider.setCurrentText(cfg.get("provider", "JSON Webhook"))
        self.when = QComboBox()
        for name, value in [
            (L("关闭", "Off"), ""),
            (L("任务结束", "Task complete"), "always"),
            (L("仅失败和待核对", "Errors and review"), "errors"),
            (L("队列完成", "Queue complete"), "drained"),
        ]:
            self.when.addItem(name, value)
        self.when.setCurrentIndex(max(0, self.when.findData(cfg.get("notify", ""))))
        form.addRow(L("外部通知", "External notifications"), self.when)
        form.addRow(L("服务", "Provider"), self.provider)
        layout.addWidget(
            QLabel(
                L(
                    "使用环境变量配置 HTTPS 地址，Telegram Bot 另需目标 ID。",
                    "Set the HTTPS endpoint in the environment. Telegram Bot also needs the chat ID.",
                )
                + "\nTDLIB_UPLOADER_WEBHOOK   ·   TDLIB_UPLOADER_NOTIFY_CHAT"
            )
        )
        layout.addWidget(QLabel(manager.last[:140]))
        retry = QPushButton(L("重试当前接收方的失败通知", "Retry failed notifications for this recipient"))
        retry.clicked.connect(self.retry_notifications)
        layout.addWidget(retry)
        save = QPushButton(L("保存设置", "Save settings"))
        save.clicked.connect(self.save)
        layout.addWidget(save)

    def retry_notifications(self):
        notify.retry(self.manager.settings)
        self.manager.send()

    def rearm(self):
        key, rule = self.current()
        if rule:
            with database().write() as db:
                db.execute("DELETE FROM watch_file_snapshots WHERE rule=? AND state='removed'", (key,))
            self.now()

    def save(self):
        save_options(
            dict(
                offline_retries=self.retries.value(),
                resume=self.resume.isChecked(),
                sample=self.sample.isChecked(),
                min_gb=self.floor.value(),
                min_percent=self.percent.value(),
                retention=self.keep.value(),
                catalog_delay=self.delay.value(),
                provider=self.provider.currentText(),
                notify=self.when.currentData(),
            )
        )
        self.accept()

    def reload(self):
        self.items = rules.rules()
        self.list.clear()
        for key, r, due, result in self.items:
            strategy = L("固定","Fixed") if r.get("snapshot") else L("全局","Global")
            prefix = f"{r['account']} · {strategy} · "
            self.list.addItem(
                prefix + f"{'▶' if r['enabled'] else 'Ⅱ'}  {r['kind']} · {r['root']} → {r['target']['chat_id']}"
                f" / {r['target'].get('forum_topic_id', 0)} · {r['minutes']} min · "
                f"{datetime.fromtimestamp(due):%m-%d %H:%M} · {result}"
                if due
                else prefix + f"{'▶' if r['enabled'] else 'Ⅱ'}  {r['root']} → {r['target']['chat_id']} · {r['minutes']} min"
            )

    def current(self):
        i = self.list.currentRow()
        return self.items[i][:2] if i >= 0 else (None, None)

    def toggle(self):
        key, r = self.current()
        if r:
            rules.save(key, dict(r, enabled=not r["enabled"]))
            self.reload()

    def now(self):
        key, r = self.current()
        if r and r["enabled"]:
            rules.outcome(key, "", 0)
            self.accept()
            QTimer.singleShot(0, self.manager.tick)

    def remove(self):
        key, r = self.current()
        if r and QMessageBox.question(self, L("删除规则", "Delete rule"), r["root"]) == QMessageBox.Yes:
            with database().write() as db:
                db.execute("DELETE FROM watch_rules WHERE id=?", (key,))
            self.reload()

    def add(self):
        w = self.manager.window
        account = w.telegram_session.account_id
        kind = w.upload_hub.current_kind()
        try:
            if not account:
                raise ValueError(L("请先登录", "Sign in first"))
            target = validate_send_target(config_service.target_for(kind))
            root = str(config_service.source_root_for(kind))
            self.configure(
                str(uuid4()),
                dict(
                    root=root,
                    account=account,
                    target=target,
                    kind=kind,
                    enabled=True,
                    minutes=30,
                    stable=120,
                    limit=500,
                    new_only=True,
                    schedule=asdict(Schedule()),
                ),
            )
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))

    def edit(self):
        key, rule = self.current()
        if rule:
            self.configure(key, rule)

    def configure(self, key, r):
        box = QDialog(self)
        box.setWindowTitle(L("确认自动上传规则", "Confirm automatic upload rule"))
        form = QFormLayout(box)
        form.addRow(
            QLabel(
                f"{r['root']}\n{r['account']} → {r['target']['chat_id']} / {r['target'].get('forum_topic_id', 0)}"
            )
        )
        minutes, stable, limit = (
            number(r["minutes"], 1, 1440),
            number(r["stable"], 1, 86400),
            number(r["limit"], 10, 100000),
        )
        form.addRow(L("周期（分钟）", "Interval (min)"), minutes)
        form.addRow(L("稳定时间（秒）", "Stable for (s)"), stable)
        form.addRow(L("单次文件上限", "Files per scan"), limit)
        new = QCheckBox(L("仅上传首次完整扫描后新增的文件", "Only files added after first complete scan"))
        new.setChecked(r["new_only"])
        new.setEnabled(not r.get("initialized"))
        form.addRow(new)
        changes = QCheckBox(
            L(
                "允许处理变更文件（历史冲突仍需核对）",
                "Include changes (history conflicts still require review)",
            )
        )
        changes.setChecked(r.get("allow_changes", False))
        form.addRow(changes)
        sample = QCheckBox(L("本规则检查疑似重复", "Sample files for this rule"))
        sample.setChecked(r.get("sample", self.sample.isChecked()))
        form.addRow(sample)
        fixed = QCheckBox(L("固定当前上传设置（不包含登录凭据）","Freeze upload settings without credentials"))
        fixed.setChecked(bool(r.get("snapshot")))
        form.addRow(fixed)
        schedule = QPushButton(L("设置时段与优先级", "Schedule and priority"))

        def choose():
            value = edit_schedule(box, Schedule(**r["schedule"]))
            if value:
                r["schedule"] = asdict(value)
                schedule.setText(value.label() or "24 h")

        schedule.clicked.connect(choose)
        form.addRow(schedule)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(box.accept)
        buttons.rejected.connect(box.reject)
        form.addRow(buttons)
        if box.exec():
            rules.save(
                key,
                dict(
                    r,
                    minutes=minutes.value(),
                    stable=stable.value(),
                    limit=limit.value(),
                    new_only=new.isChecked(),
                    allow_changes=changes.isChecked(),
                    sample=sample.isChecked(),
                    snapshot=(r.get("snapshot") or rules.freeze_settings(config_service.get_config())) if fixed.isChecked() else None,
                ),
            )
            self.reload()
