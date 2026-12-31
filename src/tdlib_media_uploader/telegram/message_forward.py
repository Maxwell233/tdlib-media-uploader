"""Forward in original order. Write intent before submitting a batch to TDLib."""

import time
from .transfers import wait
from .send_result import rate_limit_error
from .tdlib_common import TDLibError
from ..i18n import label as L


def _route(item):
    target = item.get("destination") or {}
    return target.get("chat_id"), target.get("forum_topic_id") or 0


def batches(items, limit):
    block: list[dict] = []
    for item in sorted(items, key=lambda x: ((x.get("bundle") or [x["mid"]])[0], x["mid"])):
        if block and (
            _route(item) != _route(block[0])
            or item.get("bundle") != block[0].get("bundle")
            or not item.get("bundle") and item["album"] != block[0]["album"]
            or (not item.get("bundle") and not item["album"] and len(block) >= limit)
        ):
            yield block
            block = []
        block.append(item)
    if block:
        yield block


def forget_receipt(client, job, temporary):
    with client.send_condition:
        client.send_events.pop((job["target"]["chat_id"], temporary), None)


def receipt(client, job, temporary, stop, timeout):
    key = job["target"]["chat_id"], temporary
    deadline = time.monotonic() + timeout
    with client.send_condition:
        while key not in client.send_events:
            left = deadline - time.monotonic()
            if stop() or left <= 0:
                return None
            client.send_condition.wait(min(0.2, left))
        event = client.send_events[key]
        if event.get("old_message_id") != temporary:
            return None
        if event.get("@type") == "updateMessageSendSucceeded":
            return event.get("message")
        if event.get("@type") == "updateMessageSendFailed":
            return {"failed": event.get("error", {})}
    return None


def confirm(journal, job, item, message):
    if not message:
        return False
    if "failed" in message:
        journal.update(job, item, "failed", message["failed"])
        return True
    target = job["target"]
    if (
        message.get("chat_id") != target["chat_id"]
        or message.get("sending_state")
        or message.get("scheduling_state")
        or message.get("id", 0) <= 0
        or (message.get("topic_id") or {}).get("forum_topic_id", 0)
        != (target.get("forum_topic_id") or 0)
    ):
        return False
    journal.update(job, item, "done", remote=message["id"])
    return True


def scoped(job, item):
    return dict(job, target=item.get("destination") or job["target"])


def strategies(job, batch, pairs):
    from .media_download import media_file_info
    from .transfers import accessible

    auto = job["mode"] == "auto"
    edited = any("out" in i or i.get("bundle") for i in batch)
    if (
        not edited
        and (auto or job["mode"] == "forward")
        and all(p.get("can_be_forwarded") for _, p in pairs)
    ):
        yield "forward"
    if (auto or job["mode"] == "copy") and all(
        p.get("can_be_copied") for _, p in pairs
    ):
        yield "copy"
    if (
        auto
        and job.get("fallback")
        and all(
            (
                raw["content"]["@type"] == "messageText"
                and (props.get("can_be_copied") or accessible(job, raw, props))
            )
            or (media_file_info(raw) and accessible(job, raw, props))
            for raw, props in pairs
        )
    ):
        yield "upload"


def rejected_for_content(error):
    # Only a definitive rejection can release send protection for another method.
    return error.code in (400, 403) and any(
        t in error.message.upper()
        for t in (
            "CHAT_FORWARDS_RESTRICTED",
            "MESSAGE_FORWARD_FORBIDDEN",
            "MESSAGE_COPY_FORBIDDEN",
            "CAN'T BE FORWARDED",
            "CAN'T BE COPIED",
            "CANNOT BE FORWARDED",
            "CANNOT BE COPIED",
            "FORWARDING IS NOT ALLOWED",
            "PROTECTED CONTENT",
            "FILE_REFERENCE_EXPIRED",
        )
    )


class ForwardPace:
    """Per-run pacing. A send with an ambiguous outcome is never retried here."""

    def __init__(self, base, journal, account):
        self.journal = journal
        self.account = account
        self.base = self.interval = base
        self.streak = 0
        self.cooldown = 0
        self.clean = True

    def rejected(self, error, report):
        self.clean = False
        self.streak = 0
        if not rate_limit_error(error.code, error.message):
            return
        if not self.cooldown:
            self.interval = max(self.base, min(10, max(1, self.interval * 2)))
            report(
                L("触发限流，批次间隔已调至 ", "Rate limited. Batch interval now ")
                + f"{self.interval:.1f} s"
            )
        self.cooldown = max(self.cooldown, error.retry_after or 5)
        self.journal.limit_forwarding(self.account, error.retry_after or 5)

    def after_batch(self):
        if self.clean and self.interval > self.base:
            self.streak += 1
            if self.streak == 3:
                self.streak = 0
                self.interval = max(self.base, self.interval / 2)
                if self.interval < 0.1 and self.base == 0:
                    self.interval = 0
        delay = max(self.cooldown, self.interval)
        self.clean = True
        self.cooldown = 0
        return delay


def submit(client, journal, job, batch, stop, report, timeout, pace):
    from ..config import paths
    from ..core.archive import options
    from ..upload.disk_budget import DiskBudget
    from .forward_content import build_request, discard
    from .transfers import read_item

    skipped = set()
    retries = 0
    reason = L("消息权限或类型不支持此操作", "Unsupported message permission or type")
    while not stop():
        budget = None
        protected = False
        try:
            pairs = [read_item(client, job, i, stop, report) for i in batch]
            modes = [m for m in strategies(job, batch, pairs) if m not in skipped]
            if not modes:
                raise PermissionError(reason)
            mode = modes[0]
            if mode == "upload":
                budget = DiskBudget(None, paths.TDLIB_FILES_DIR, options(), report)
                size = sum(
                    i["size"] or 2**20 for i in batch if i["kind"] != "messageText"
                )
                if size and not budget.reserve_paths(
                    job["id"], [(paths.TDLIB_FILES_DIR, size), (paths.CACHE_DIR, size)]
                ):
                    raise OSError(L("磁盘空间不足", "Insufficient disk space"))
                report(L("自动回退到重新发送", "Falling back to re-send"))
            query = build_request(
                client, job, batch, [r for r, _ in pairs], mode, stop, report
            )
            if stop():
                return False
            if mode == "upload":
                # A long download must not race a deletion or a changed source.
                fresh = [read_item(client, job, i, stop, report) for i in batch]
                if mode not in strategies(job, batch, fresh):
                    raise PermissionError(reason)
            if stop():
                return False
            journal.protect(job, batch)
            protected = True
        except (ValueError, OSError, TDLibError) as exc:
            if stop() or isinstance(exc, InterruptedError):
                return False
            if isinstance(exc, TDLibError) and rate_limit_error(exc.code, exc.message):
                raise
            pace.clean = False
            pace.streak = 0
            # A local rejection happened before submission. Keep true albums atomic.
            if len(batch) > 1 and not batch[0]["album"] and not batch[0].get("bundle"):
                for index, single in enumerate(batch):
                    if index:
                        delay = pace.after_batch()
                        if delay > 600:
                            return False
                        wait(delay, stop, report)
                    if not submit(client, journal, job, [single], stop, report, timeout, pace):
                        return False
                return True
            for item in batch:
                journal.update(job, item, "failed", exc)
            return True
        finally:
            if budget:
                budget.release(job["id"])
                if not protected:
                    for i in batch:
                        discard(job, i)
        try:
            reply = client.request_target_info(query, cancelled=stop)
        except Exception as exc:
            rejected = (
                isinstance(exc, TDLibError)
                and exc.response_received
                and 400 <= exc.code < 500
                and exc.code != 408  # A timeout does not establish non-delivery.
            )
            if not rejected and getattr(exc, "submitted", None) is not False:
                raise
            for item in batch:
                journal.update(job, item, "failed", exc)
            if not isinstance(exc, TDLibError) or not rejected:
                raise
            pace.rejected(exc, report)
            if rate_limit_error(exc.code, exc.message):
                delay = max(1, pace.cooldown)
                if delay > 600 or retries >= 3:
                    raise
                retries += 1
                wait(max(delay, 2 ** (retries - 1)), stop, report)
                pace.cooldown = 0
                continue
            if job["mode"] == "auto" and rejected_for_content(exc) and len(modes) > 1:
                reason = str(exc)
                skipped.add(mode)
                continue
            return True
        messages = (
            [reply] if query["@type"] == "sendMessage" else reply.get("messages", [])
        )
        if len(messages) != len(batch):
            return False
        pending = []
        refused = []

        def refused_content(error):
            rejection = TDLibError(error.get("code", 0), error.get("message", ""))
            pace.rejected(rejection, report)
            return rejected_for_content(rejection)

        for item, message in zip(batch, messages):
            if message is None:
                pace.clean = False
                pace.streak = 0
                refused.append(item)
                journal.update(job, item, "failed", L("无法转发", "Not forwarded"))
            elif (message.get("sending_state") or {}).get(
                "@type"
            ) == "messageSendingStateFailed" and message.get("chat_id") == job[
                "target"
            ]["chat_id"]:
                error = message["sending_state"].get("error") or {}
                journal.update(job, item, "failed", error)
                if refused_content(error):
                    refused.append(item)
            elif not confirm(journal, job, item, message):
                temporary = (
                    message.get("id")
                    if (
                        message.get("chat_id") == job["target"]["chat_id"]
                        and message.get("sending_state")
                    )
                    else None
                )
                journal.update(
                    job,
                    item,
                    "unknown",
                    remote=temporary,
                    session=getattr(client, "receipt_session", None),
                )
                pending.append((item, temporary))
        end = time.monotonic() + (
            max(timeout, 600) if mode == "upload" and timeout > 0 else timeout
        )
        for item, temporary in pending:
            if not temporary:
                return False
            result = receipt(client, job, temporary, stop, end - time.monotonic())
            if not confirm(journal, job, item, result):
                return False
            forget_receipt(client, job, temporary)
            if result.get("failed"):
                error = result["failed"]
                if refused_content(error):
                    refused.append(item)
        if pace.cooldown:
            # Individual members may already have succeeded. Leave the failed
            # members in the journal and honor the wait before any new batch.
            return True
        if refused and len(modes) > 1 and job["mode"] == "auto":
            if batch[0].get("bundle") and len(refused) != len(batch):
                return True
            batch = refused
            skipped.add(mode)
            continue
        return True
    return False


def forward(client, journal, job, stop, report, *, timeout=30):
    from .forward_plan import resume_items

    session = getattr(client, "receipt_session", None)
    pace = ForwardPace(job.get("interval", 0.6), journal, job["account"])
    blocked = False
    blocked_bundle = False
    rows = journal.rows(job)
    limited = set()
    for item, status, _, remote, token in rows:
        if status != "unknown":
            continue
        task = scoped(job, item)
        result = session and token == session and remote and receipt(client, task, remote, stop, 0)
        if result and result.get("failed"):
            error = result["failed"]
            if rate_limit_error(error.get("code"), error.get("message")):
                pace.rejected(TDLibError(error["code"], error.get("message", "")), report)
                limited.update(item.get("bundle") or [item["mid"]])
        if not confirm(journal, task, item, result):
            if item.get("bundle"):
                blocked_bundle = True
            else:
                blocked = True
        else:
            forget_receipt(client, task, remote)
    if blocked:
        raise ValueError(L("请先核对未确认的转发", "Review unknown sends first"))
    if any(row[1] == "unknown" for row in rows):
        rows = journal.rows(job)
    ready, partial = resume_items(rows, job.get("retry_partial", False))
    ready = [i for i in ready if i["mid"] not in limited]
    if blocked_bundle:
        notice = L("未确认的重组相册已暂停，请先核对", "Unconfirmed albums paused for review")
        if not ready:
            raise ValueError(notice)
        report(notice)
    if partial and not job.get("retry_partial"):
        message = L("重组相册已有部分成功，可在队列中单独重试剩余消息",
                    "Partially delivered album. Retry remaining messages separately in the queue.")
        if not ready:
            raise ValueError(message)
        report(message)
    delay = max(pace.cooldown, journal.forward_delay(job["account"]))
    if ready and delay:
        if delay > 600:
            raise ValueError(L("限流等待超过 10 分钟，请稍后继续", "Rate limit exceeds 10 minutes. Resume later."))
        wait(delay, stop, report)
        pace.cooldown = 0
    count = sum(row[1] == "done" for row in rows)
    # Never group unrelated messages in a sendMessageAlbum fallback.
    limit = (
        1
        if job["mode"] == "auto" or any("out" in i for i in ready)
        else max(1, min(100, job.get("batch", 5)))
    )
    remaining = len(ready)
    for batch in batches(ready, limit):
        if stop():
            return
        task = scoped(job, batch[0])
        if not submit(client, journal, task, batch, stop, report, timeout, pace):
            return
        count += len(batch)
        report(f"{count} / {len(rows)}")
        remaining -= len(batch)
        if remaining:
            delay = pace.after_batch()
            if delay > 600:
                raise ValueError(
                    L(
                        "限流等待超过 10 分钟，请稍后继续",
                        "Rate limit exceeds 10 minutes. Resume later.",
                    )
                )
            wait(delay, stop, report)
