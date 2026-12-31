"""Source-specific forwarding rules and preview. No expression evaluation."""

from collections import Counter
from copy import deepcopy
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)
from ...i18n import label as L
from ...telegram.forward_plan import matches, expand, EDITABLE
from ...telegram.media_download import CONTENT_TYPE_LABELS
from ..rich_preview import show_formatted


def destination(target):
    return f"{target.get('name', '')} · {target['chat_id']} / {target.get('forum_topic_id', 0)}"


def note(body, text):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    body.addWidget(label)
    return label


def button(body, text, slot):
    btn = QPushButton(text)
    btn.clicked.connect(slot)
    body.addWidget(btn)
    return btn


def buttons(dialog, body, ok):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText(ok)
    box.button(QDialogButtonBox.Cancel).setDefault(True)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    body.addWidget(box)
    return box


class RulesDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setWindowTitle(L("消息路由与批量编辑", "Routing and bulk edits"))
        self.resize(740, 640)
        body = QVBoxLayout(self)
        note(
            body,
            L(
                "按原消息从上往下匹配。相册中任一所选成员命中，整组采用第一条命中的规则。",
                "Rules use the original messages. The first match among selected album members routes the entire album.",
            ),
        )
        self.rules = deepcopy(page.rules)
        self.list = QListWidget()
        body.addWidget(self.list, 1)
        self.field = QComboBox()
        for key, zh, en in [
            ("kind", "类型", "Type"),
            ("text", "正文或说明含", "Text contains"),
            ("name", "文件名含", "Filename contains"),
            ("min", "大小 ≥ MiB", "Size ≥ MiB"),
            ("max", "大小 < MiB", "Size < MiB"),
            ("sender", "发送者 ID", "Sender ID"),
            ("topic", "来源话题 ID", "Source topic ID"),
        ]:
            self.field.addItem(L(zh, en), key)
        self.kind = QComboBox()
        for k, v in dict(CONTENT_TYPE_LABELS, messageText="文本").items():
            self.kind.addItem(L(v, k[7:]), k)
        self.value = QLineEdit()
        self.value.hide()
        self.field.currentIndexChanged.connect(self.change_field)
        self.skip = QCheckBox(L("跳过命中项", "Skip matches"))
        conditions = QHBoxLayout()
        body.addLayout(conditions)
        for obj in (self.field, self.kind, self.value, self.skip):
            conditions.addWidget(obj)
        self.dest = QComboBox()
        for i in range(page.dest.count()):
            self.dest.addItem(page.dest.itemText(i), page.dest.itemData(i))
        self.label = QLineEdit()
        self.label.setReadOnly(True)
        self.target = None
        self.dest.currentIndexChanged.connect(self.reset_target)
        bar = QHBoxLayout()
        body.addLayout(bar)
        bar.addWidget(self.dest)
        bar.addWidget(self.label, 1)
        pick = button(
            bar,
            L("选择规则目标", "Pick destination"),
            lambda: page.owner._pick(False, transfer=self),
        )
        for obj in (self.dest, self.label, pick):
            self.skip.toggled.connect(obj.setDisabled)
        controls = QHBoxLayout()
        body.addLayout(controls)
        button(controls, L("新增", "Add"), lambda: self.put(False))
        button(controls, L("替换选中", "Replace selected"), lambda: self.put(True))
        button(controls, L("删除", "Delete"), self.delete)
        button(controls, "↑", lambda: self.move(-1))
        button(controls, "↓", lambda: self.move(1))
        self.list.currentRowChanged.connect(self.load)
        self.refresh()
        self.unmatched = QCheckBox(
            L(
                "跳过未匹配项（默认发往主界面所选目标）",
                "Skip unmatched messages instead of using the default destination",
            )
        )
        self.unmatched.setChecked(page.skip_unmatched)
        body.addWidget(self.unmatched)
        note(
            body,
            L(
                "批量编辑会制作副本。先替换，再套用模板。逐条编辑优先，改写正文时可能清除原格式。",
                "Bulk edits create copies. Replace first, then apply the template. Individual edits take priority. Rewriting may clear formatting.",
            ),
        )
        form = QFormLayout()
        body.addLayout(form)
        self.find = QLineEdit(page.editor.get("find", ""))
        self.replace = QLineEdit(page.editor.get("replace", ""))
        self.template = QPlainTextEdit()
        self.template.setPlainText(page.editor.get("template", "{text}"))
        self.template.setMaximumHeight(76)
        form.addRow(L("查找原文", "Find"), self.find)
        form.addRow(L("替换为", "Replace with"), self.replace)
        form.addRow(L("模板", "Template"), self.template)
        note(body, "{text}   {filename}   {id}   {sender}   {date}")
        buttons(self, body, L("保存规则", "Save rules"))

    def change_field(self):
        media = self.field.currentData() == "kind"
        self.kind.setVisible(media)
        self.value.setVisible(not media)

    def reset_target(self):
        self.target = None
        self.label.clear()

    def refresh(self, index=-1):
        self.list.clear()
        for n, r in enumerate(self.rules, 1):
            target = L("跳过", "Skip") if r.get("skip") else destination(r["target"])
            label = self.field.itemText(self.field.findData(r["field"]))
            value = (
                self.kind.itemText(self.kind.findData(r["value"]))
                if r["field"] == "kind"
                else r["value"]
            )
            self.list.addItem(f"{n}. {label} {value} → {target}")
        self.list.setCurrentRow(index)

    def load(self, index):
        if index < 0:
            return
        r = self.rules[index]
        self.field.setCurrentIndex(self.field.findData(r["field"]))
        if r["field"] == "kind":
            self.kind.setCurrentIndex(self.kind.findData(r["value"]))
        else:
            self.value.setText(r["value"])
        self.skip.setChecked(r.get("skip", False))
        target = r.get("target")
        if target:
            mode = target.get("target_mode")
            self.dest.setCurrentIndex(
                {"channel": 0, "supergroup": 1, "forum_topic": 2, "chat": 3}.get(
                    mode, 0
                )
            )
            self.target = dict(target)
            self.label.setText(destination(target))
        else:
            self.reset_target()

    def put(self, replace):
        index = self.list.currentRow()
        if replace and index < 0:
            return
        key = self.field.currentData()
        rule = dict(
            field=key,
            value=self.kind.currentData()
            if key == "kind"
            else self.value.text().strip(),
            skip=self.skip.isChecked(),
            target=None if self.skip.isChecked() else self.target,
        )
        try:
            if not rule["skip"] and not rule["target"]:
                raise ValueError(L("请选择规则目标", "Pick a rule destination"))
            matches(rule, dict(text="", kind="", name="", size=0))
        except (ValueError, OverflowError) as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            return
        if replace:
            self.rules[index] = rule
        else:
            self.rules.append(rule)
            index = len(self.rules) - 1
        self.refresh(index)

    def delete(self):
        i = self.list.currentRow()
        if i >= 0:
            self.rules.pop(i)
            self.refresh(min(i, len(self.rules) - 1))

    def move(self, step):
        i = self.list.currentRow()
        if i >= 0 and 0 <= i + step < len(self.rules):
            self.rules.insert(i + step, self.rules.pop(i))
            self.refresh(i + step)

    def accept(self):
        editor = dict(
            find=self.find.text(),
            replace=self.replace.text(),
            template=self.template.toPlainText() or "{text}",
        )
        page = self.page
        try:
            expand(editor["template"], dict(mid=1, name="", date=1700000000), "")
            page.owner.records.save(
                "preferences",
                dict(
                    id=page.rule_key(),
                    rules=self.rules,
                    editor=editor,
                    skip_unmatched=self.unmatched.isChecked(),
                ),
            )
        except Exception as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            return
        page.rules = self.rules
        page.editor = editor
        page.skip_unmatched = self.unmatched.isChecked()
        if editor["find"] or editor["template"] != "{text}":
            page.allow_edits()
        super().accept()


def edit_one(page, item):
    if item["kind"] not in EDITABLE:
        page.owner.status.setText(
            L("此类消息无法编辑", "This message type cannot be edited")
        )
        return
    key = str(item["mid"])
    dlg = QDialog(page)
    dlg.setWindowTitle(L("编辑转发副本", "Edit outgoing copy") + f" · {key}")
    dlg.resize(560, 380)
    body = QVBoxLayout(dlg)
    note(
        body,
        L(
            "此处输入最终正文或媒体说明。不会修改原消息。",
            "Enter final text or caption. The source stays unchanged.",
        ),
    )
    text = QPlainTextEdit()
    text.setPlainText(page.overrides.get(key, item["text"]))
    body.addWidget(text)

    def reset():
        page.overrides.pop(key, None)
        dlg.reject()

    button(body, L("取消单独编辑，跟随批量规则", "Reset to bulk rules"), reset)
    buttons(dlg, body, L("使用此文本", "Use text"))
    if dlg.exec():
        page.overrides[key] = text.toPlainText()
        page.allow_edits()
        page.checked.add(item["mid"])
    dlg.deleteLater()
    page.render_rows()


def preview(page, job, items):
    dlg = QDialog(page)
    dlg.resize(740, 570)
    dlg.setWindowTitle(L("核对转发目标与内容", "Review destinations and content"))
    body = QVBoxLayout(dlg)
    counts = Counter(destination(i.get("destination") or job["target"]) for i in items)
    note(
        body,
        f"{job['account']} · {destination(job['source'])} · {job['mode']} · {len(items)}"
        + L(" 条，跳过 ", " messages, skipped ")
        + str(job.get("skipped", 0)),
    )
    if job.get("review_count"):
        note(body, L("待核对消息不会自动重发 · ", "Unconfirmed messages won't be resent automatically · ")
             + str(job["review_count"]))
    bundles = {tuple(i["bundle"]) for i in items if len(i.get("bundle", ())) > 1}
    if bundles:
        singles = sum(len(i.get("bundle", ())) < 2 for i in items)
        note(body, L("重组相册 / 单条发送", "New albums / singles") + f"  {len(bundles)} / {singles}")
    targets = QPlainTextEdit()
    targets.setReadOnly(True)
    targets.setMaximumHeight(90)
    targets.setPlainText("\n".join(f"{n} × {t}" for t, n in counts.items()))
    body.addWidget(targets)
    note(
        body,
        L(
            "只发送所选成员。自动模式可能改为副本或下载后重新上传，可能不保留来源和部分媒体属性。",
            "Only selected members are sent. Auto may copy or re-upload, losing attribution or some media properties.",
        )
        if job["mode"] == "auto"
        else L("只发送所选成员。", "Only selected members are sent."),
    )
    spin = QSpinBox()
    spin.setRange(1, len(items))
    spin.setSuffix(f" / {len(items)}")
    body.addWidget(spin)
    description = note(body, "")
    texts = QHBoxLayout()
    body.addLayout(texts)
    before, after = QTextEdit(), QTextEdit()
    for box in (before, after):
        box.setReadOnly(True)
        texts.addWidget(box)

    def show(index):
        i = items[index - 1]
        target = destination(i.get("destination") or job["target"])
        description.setText(
            f"#{i['mid']} · {i['name'] or i['kind']} → {target}"
            + (L(" · 新相册 ", " · New album ") + ", ".join(map(str, i["bundle"])) if len(i.get("bundle", ())) > 1 else "")
            + L("\n原文 → 转发内容", "\nOriginal → Outgoing")
        )
        original = dict(text=i["text"], entities=i.get("entities", []))
        show_formatted(before, original)
        show_formatted(after, i.get("out", original))

    spin.valueChanged.connect(show)
    show(1)
    buttons(dlg, body, L("确认转发", "Confirm forwarding"))
    result = dlg.exec()
    dlg.deleteLater()
    return bool(result)
