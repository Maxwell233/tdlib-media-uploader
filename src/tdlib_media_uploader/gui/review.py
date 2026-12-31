from PySide6.QtWidgets import QCheckBox, QDialog, QVBoxLayout, QListWidget, QPushButton, QLabel
from time import monotonic
from PySide6.QtCore import Qt
from ..i18n import label as L
from ..telegram.delivery_tracker import candidates, settle_one
from ..core.upload_journal import _record_target
from . import config_service


def install(window):
    page = window.inflight_page
    page.auto_check = QCheckBox(L("自动查找候选", "Find matches automatically"))
    page.auto_check.setToolTip(L("打开本页时只读查询，每批记录检查一次，不自动重发",
                                 "Check once per set of records while this page is open. Never resend."))
    page.banner_layout.addWidget(page.auto_check)
    page.matches = QPushButton()
    page.matches.hide()
    page.banner_layout.addWidget(page.matches)
    page.matches.clicked.connect(lambda: show_cached(window))
    page.records_changed.connect(lambda *_: reset_matches(page) if page.checked_records and page.checked_records[1] != snapshots(page) else None)
    page.auto_check.toggled.connect(lambda _: reset_matches(page))
    reset_matches(page)
    for title, many in [(L("在线核对", "Check online"), False), (L("批量核对", "Check all"), True)]:
        btn = QPushButton(title)
        btn.clicked.connect(lambda _, batch=many: online(window, batch))
        page.header.actions.addWidget(btn)


def reset_matches(page):
    page.retry_at = 0
    page.checked_records = None
    page.suggestions = []
    page.matches.hide()


def snapshots(page):
    return [page.table.item(i, 0).data(Qt.UserRole) for i in range(page.table.rowCount())
            if page.table.item(i, 0) and page.table.item(i, 0).data(Qt.UserRole)]


def show_cached(window):
    page = window.inflight_page
    if page.checked_records == (window.telegram_session.account_id, snapshots(page)):
        show(window, page.suggestions)
    else:
        reset_matches(page)


def auto_check(window):
    page = window.inflight_page
    if not page.isVisible() or not page.auto_check.isChecked() or window._target_editor_open:
        return
    account = window.telegram_session.account_id
    records = snapshots(page)
    key = (account, records)
    if not account or not records or key == page.checked_records or monotonic() < page.retry_at:
        return
    reset_matches(page)
    page.retry_at = monotonic() + 30

    def done(values):
        if not page.auto_check.isChecked() or key != (window.telegram_session.account_id, snapshots(page)):
            return
        page.checked_records = key
        page.suggestions = values
        page.matches.setText(L("查看候选消息 ", "View matches ") + str(len(values)))
        page.matches.show()

    window.messages_page._run(
        lambda c, stop, report: candidates(c, records, stop, report), done
    )


def poll(window):
    from PySide6.QtWidgets import QApplication

    if (
        window.worker
        or window.queue.recovery_busy
        or window.queue.committing
        or window.queue.closing
        or window.messages_page.worker
        or window._cache_clear_worker
        or QApplication.activeModalWidget()
        or not window.inflight_page.record_count
    ):
        return
    session = window.telegram_session
    client = session.target_client(config_service.get_config())
    if not client:
        return
    completed = []
    try:
        for _ in range(8):
            updated = settle_one(client, session.account_id)
            if not updated:
                break
            record, complete = updated
            window.inflight_page.reload_records()
            if complete:
                completed.append(record)
        if not completed:
            auto_check(window)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
        window.statusBar().showMessage(str(error))
    finally:
        if completed and window.queue.refresh_reviews(tuple(completed)):
            window.statusBar().showMessage(
                L("已根据迟到回执修复断点", "Recovered a late delivery receipt")
            )


def online(window, batch):
    page = window.inflight_page
    records = (
        [page.table.item(i, 0).data(Qt.UserRole) for i in range(page.table.rowCount())]
        if batch
        else [page._selected_record()]
    )
    if not records or not records[0]:
        return
    window.sidebar.setCurrentRow(window.sidebar_rows["messages"])
    window.messages_page._run(
        lambda c, stop, report: candidates(c, records, stop, report), lambda values: show(window, values)
    )


def show(window, values):
    window.sidebar.setCurrentRow(window.sidebar_rows["inflight"])
    box = QDialog(window)
    box.setWindowTitle(L("候选消息", "Candidate messages"))
    layout = QVBoxLayout(box)
    layout.addWidget(
        QLabel(
            L(
                "仅供参考。未找到消息不代表发送失败，请核对后手动处理。",
                "Suggestions only. Missing results do not prove failure. Verify before acting.",
            )
        )
    )
    choices = QListWidget()
    for rec, group, _ in values:
        from ..telegram.delivery_tracker import match_reasons
        reasons = " / ".join(match_reasons(rec,group))
        choices.addItem(
            f"{reasons} · {rec['album_key']} · {group.date} · {group.first.id} · {group.title} · {group.names}"
        )
    layout.addWidget(choices)

    def request(copy):
        if choices.currentRow() >= 0:
            rec, group, account = values[choices.currentRow()]
            box.accept()
            window._history_link(dict(target=_record_target(rec), account_id=account), group.first.id, copy)

    for title, copy in [(L("打开消息", "Open message"), False), (L("复制链接", "Copy link"), True)]:
        btn = QPushButton(title)
        btn.clicked.connect(lambda _, c=copy: request(c))
        btn.setEnabled(bool(values))
        layout.addWidget(btn)
    box.resize(760, 380)
    box.exec()
