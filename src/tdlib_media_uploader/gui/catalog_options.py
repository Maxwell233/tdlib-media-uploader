"""Preview local receipts without logging in and explicitly adopt remote catalogs."""

from dataclasses import replace
from PySide6.QtWidgets import QInputDialog
from ..i18n import label as L
from ..telegram import local_catalog, message_actions
from ..telegram.catalog import entry, pages_for
from ..telegram.rich_text import formatted


def preview(owner):
    title = L("本地上传目录", "Local upload catalog")

    def select(rows):
        if not rows:
            owner.status.setText(
                L(
                    "没有可用的上传回执，请扫描 Telegram 历史。",
                    "No receipts. Scan Telegram history.",
                )
            )
            return
        names = [f"{a} · {c} / {t} · {n}" for a, c, t, n in rows]
        chosen, ok = QInputDialog.getItem(
            owner,
            title,
            L("账号 · 会话 / 话题 · 文件数", "Account · Chat / Topic · Files"),
            names,
            0,
            False,
        )
        if not ok:
            return
        identity = tuple(rows[names.index(chosen)][:3])
        modes = {
            L("文件夹", "Folder"): "folder",
            L("媒体类型", "Media type"): "kind",
            L("日期", "Day"): "day",
            L("月份", "Month"): "month",
            L("相册", "Album"): "album",
        }
        key, ok = QInputDialog.getItem(
            owner, title, L("分组", "Group"), list(modes), 0, False
        )
        if not ok:
            return
        mode = modes[key]
        owner._run(
            lambda c, stop, report: local_catalog.groups(identity, mode, stop),
            lambda results: draft(owner, identity, results),
            offline=True,
        )

    owner._run(lambda *args: local_catalog.sources(), select, offline=True)


def draft(owner, identity, groups):
    account, chat, topic = identity
    source = dict(chat_id=chat, forum_topic_id=topic)
    target = owner.target if owner.dest_mode.currentIndex() else source
    settings = dict(owner._settings(), group="单条消息")
    selected = [
        (g, g.title) for g in groups if message_actions.matches(g, settings) and g.title
    ]
    if not selected:
        owner.status.setText(L("没有符合筛选的本地记录", "No matching receipts"))
        return
    rows = [entry(replace(g, link="…"), title, True) for g, title in selected]
    pages = [formatted(p["text"]) for p in pages_for(rows, settings, 4096)]
    detail = L(
        "仅含本地已确认记录。链接和权限将在联网后核验。",
        "Confirmed local receipts only. Links and permissions require online verification.",
    )
    if not owner._confirm(
        L("离线草稿", "Offline draft"), detail, pages, L("联网核验", "Check online")
    ):
        return
    if not account or not target:
        owner.status.setText(
            L(
                "缺少账号或目标，请重新扫描或选择目标。",
                "Missing account or target. Scan or select a destination.",
            )
        )
        return
    plan = dict(
        account=account,
        source=source,
        target=target,
        auto=False,
        settings=settings,
        cursor=max(m.id for g in groups for m in g.items),
    )

    def resolve(client, stop, report):
        entries = local_catalog.resolve(client, plan, selected, stop, report)
        limit = client.request(
            {"@type": "getOption", "name": "message_text_length_max"}
        )["value"]
        return dict(plan, entries=entries), pages_for(entries, settings, int(limit))

    owner._run(resolve, lambda result: owner._publish(*result))


def find(owner, plan, pages):
    def lookup(client, stop, report):
        message_actions.check_account(client, plan["account"])
        managed = {
            p["id"]
            for record in owner.records.list("catalog")
            if record["target"]["chat_id"] == plan["target"]["chat_id"]
            for p in record["sent"]
        }
        return [
            r
            for r in local_catalog.discover(client, plan["target"], stop, report)
            if r["id"] not in managed
        ]

    def show(items):
        if not items:
            owner.status.setText(
                L("没有找到未登记的候选目录", "No untracked catalog candidates")
            )
            return
        labels = [
            str(r["id"]) + " · " + r["text"]["text"][:60].replace("\n", " ")
            for r in items
        ]
        name, ok = QInputDialog.getItem(
            owner,
            L("查找远程目录", "Find remote catalog"),
            L(
                "含链接的已发消息，需人工核对",
                "Outgoing messages with links. Verify manually.",
            ),
            labels,
            0,
            False,
        )
        if not ok:
            return
        selected = items[labels.index(name)]
        if owner._confirm(
            L("核对原文", "Review original"),
            L(
                "仅替换此消息，其余新页将另发。",
                "Only this message will be replaced. Additional pages are sent separately.",
            )
            + f" ID {selected['id']}",
            [selected["text"]],
            L("检查新目录", "Preview replacement"),
        ):
            owner._publish(dict(plan, sent=[selected], auto=False), pages)

    owner._run(lookup, show)
