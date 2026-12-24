"""Shared presentation for Telegram target selection and lookup."""

from ...i18n import tr

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QListWidget, QVBoxLayout

from ..components.primitives import PageHeader
from ..theme import SPACE


def target_layout(dialog, title):
    dialog.resize(620, 480)
    dialog.setMinimumWidth(480)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(SPACE["xl"], SPACE["lg"], SPACE["xl"], SPACE["lg"])
    layout.setSpacing(SPACE["sm"])
    layout.addWidget(PageHeader("Telegram", title))
    return layout


def target_buttons(dialog, label, on_accept):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
    confirm.setText(label)
    confirm.setObjectName("primaryButton")
    cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    cancel.setText(tr("取消"))
    cancel.setObjectName("secondaryButton")
    for button in buttons.buttons():
        button.setAutoDefault(False)
    buttons.accepted.connect(on_accept)
    buttons.rejected.connect(dialog.reject)
    return buttons, confirm, cancel


def target_list(name):
    results = QListWidget()
    results.setAccessibleName(name)
    results.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return results


def target_ids(target):
    ids = f"Chat ID {target['chat_id']}"
    if target["forum_topic_id"]:
        ids += f" · Topic ID {target['forum_topic_id']}"
    return ids


def target_title(target, names):
    chat = names.get("chat_title")
    if target["target_mode"] == "channel":
        title = tr('频道 · {0}').format(chat) if chat else tr("频道")
    else:
        topic = names.get("topic_name")
        title = tr("群组话题")
        if chat or topic:
            title += f" · {chat or tr('未命名群组')} / {topic or tr('未命名话题')}"
    return " ".join(title.splitlines())


def target_row(target, names):
    # Keep the name, type and IDs in the same order as online search results.
    kind = tr("频道") if target["target_mode"] == "channel" else tr("群组话题")
    name = names.get("chat_title") or ""
    if target["target_mode"] == "forum_topic" and names.get("topic_name"):
        name = f"{name} / {names['topic_name']}" if name else names["topic_name"]
    return "  ·  ".join(filter(None, (" ".join(name.splitlines()), kind, target_ids(target))))
