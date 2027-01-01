# -*- coding: utf-8 -*-
"""Forward or copy Telegram messages with pacing, cancellation and failure isolation.

Qt-free so both tests and GUI worker threads can reuse the same backend.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping

from .forward_checkpoint import ForwardScanCheckpoint
from .media_download import CONTENT_TYPE_LABELS
from .rate_limit import RateLimitWaitExceeded, RequestPacer, call_paced, rate_limit_seconds
from .scan_scope import ALL_MODE, COUNT_MODE, GROUP_UNIT, MESSAGE_UNIT, TIME_MODE, ScanScope

FORWARD_MODE = "forward"
COPY_MODE = "copy"
MODE_LABELS = {FORWARD_MODE: "普通转发（含来源）", COPY_MODE: "普通转发（去引用）"}
DEFAULT_BATCH_SIZE = 10
MAX_BATCH_SIZE = 50  # Telegram 风控上限：单条消息每批最多 50 条；Album 整组单独发送
CUSTOM_PACING = "custom"
CUSTOM_BATCH_MIN = 1
CUSTOM_INTERVAL_MAX = 10.0

# Conservative-by-default pacing presets to avoid Telegram flood waits on
# large forwarding jobs.  Values are (standalone_messages_per_batch, interval_seconds);
# an Album stays intact and gets a proportional one-off wait instead.
PACING_PRESETS: dict[str, tuple[int, float]] = {
    "fast": (10, 0.2),
    "balanced": (5, 0.6),
    "conservative": (2, 1.2),
}
PACING_LABELS = {"fast": "快速", "balanced": "均衡", "conservative": "保守", CUSTOM_PACING: "自定义"}
DEFAULT_PACING = "balanced"

# TDLib service / non-copyable content types.  Telegram cannot create a copy
# (send_copy=true) of service messages or invoices, so including them makes
# "去引用" output differ from the source; exclude them from selectable items.
_NON_COPYABLE_CONTENT_TYPES = frozenset({
    "messageService", "messageInvoice", "messageUnsupported",
    "messageBasicGroupChatCreate", "messageSupergroupChatCreate",
    "messageChatChangeTitle", "messageChatChangePhoto", "messageChatDeletePhoto",
    "messageChatAddMembers", "messageChatJoinByLink", "messageChatJoinByRequest",
    "messageChatDeleteMember", "messageChatUpgradeTo", "messageChatUpgradeFrom",
    "messagePinMessage", "messageScreenshotTaken", "messageChatSetTheme",
    "messageChatSetMessageAutoDeleteTime", "messageForumTopicCreated",
    "messageForumTopicEdited", "messageForumTopicIsClosedToggled",
    "messageForumTopicIsHiddenToggled", "messageGeneralForumTopicHidden",
    "messageGeneralForumTopicUnhidden", "messageCustomServiceAction",
    "messageUserShared", "messageChatShared", "messageWriteAccessAllowed",
    "messageBotWriteAccessAllowed", "messagePassportDataSent",
    "messagePassportDataReceived", "messagePaymentSuccessful",
    "messagePaymentSuccessfulBot", "messagePaymentRefunded",
    "messageProximityAlertTriggered", "messageContactRegistered",
    "messageWebsiteConnected", "messageInviteVideoChatParticipants",
    "messageVideoChatStarted", "messageVideoChatEnded", "messageVideoChatScheduled",
    "messageGiveawayCreated", "messageGiveaway", "messageGiveawayWinners",
    "messageGiveawayCompleted", "messageWebAppDataSent", "messageWebAppDataReceived",
    "messageProtected", "messageContextMenuInteraction",
})
_SERVICE_TYPE_SUFFIXES = (
    "Service", "ChatChange", "ChatDelete", "ChatAdd", "ChatJoin", "ChatUpgrade",
    "ChatSet", "ForumTopic", "Payment", "Passport", "WriteAccessAllowed",
    "VideoChat", "Giveaway", "ScreenshotTaken", "PinMessage",
)


def is_copyable_content_type(content_type: str) -> bool:
    """Whether a TDLib message content type can be copied without a forward header."""
    value = str(content_type or "")
    if not value or value in _NON_COPYABLE_CONTENT_TYPES:
        return False
    return not any(value.endswith(suffix) for suffix in _SERVICE_TYPE_SUFFIXES)


def pacing_values(
    pacing: str | None,
    *,
    custom_batch_size: int | None = None,
    custom_interval: float | None = None,
) -> tuple[int, float]:
    """Return the (batch_size, interval) for a named forwarding pace."""
    key = str(pacing or "")
    if key == CUSTOM_PACING:
        try:
            batch = max(CUSTOM_BATCH_MIN, min(MAX_BATCH_SIZE, int(custom_batch_size or 1)))
        except (TypeError, ValueError):
            batch = 1
        try:
            interval = max(0.0, min(CUSTOM_INTERVAL_MAX, float(custom_interval or 0.0)))
        except (TypeError, ValueError):
            interval = 0.0
        return batch, interval
    return PACING_PRESETS.get(key, PACING_PRESETS[DEFAULT_PACING])

_EXTRA_LABELS = {
    "messageText": "文字",
    "messageService": "服务消息",
    "messageSticker": "贴纸",
    "messagePoll": "投票",
    "messageLocation": "位置",
    "messageVenue": "地点",
    "messageContact": "联系人",
    "messageDice": "骰子",
    "messageGame": "游戏",
    "messageInvoice": "账单",
    "messageCall": "通话",
    "messageUnsupported": "不支持的消息",
}
CONTENT_LABELS = {**_EXTRA_LABELS, **CONTENT_TYPE_LABELS}


class ForwardCancelled(RuntimeError):
    """The user stopped the forward job."""


class ForwardPaused(ForwardCancelled):
    """The user paused between batches; progress is saved for a safe resume."""


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text_of(raw: Mapping[str, Any]) -> str:
    for key in ("content", "caption"):
        block = raw.get(key)
        if not isinstance(block, Mapping):
            continue
        for field in ("text", "caption"):
            value = block.get(field)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())
            if isinstance(value, Mapping):
                inner = value.get("text")
                if isinstance(inner, str) and inner.strip():
                    return " ".join(inner.split())
    return ""


@dataclass(frozen=True)
class ForwardItem:
    message_id: int
    content_type: str = ""
    date: int = 0
    text: str = ""
    album_id: int = 0
    protected: bool = False

    @property
    def label(self) -> str:
        return CONTENT_LABELS.get(self.content_type, self.content_type or "消息")

    @property
    def summary(self) -> str:
        text = self.text
        if len(text) > 90:
            text = text[:89] + "…"
        return text or self.label


@dataclass(frozen=True)
class ForwardOptions:
    mode: str = FORWARD_MODE
    remove_caption: bool = False
    batch_size: int = DEFAULT_BATCH_SIZE
    interval: float = 0.0
    max_rate_wait: float = 1800.0
    pacing: str = ""
    custom_batch_size: int = 1
    custom_interval: float = 1.0

    def normalized(self) -> "ForwardOptions":
        mode = str(self.mode or FORWARD_MODE)
        if mode not in MODE_LABELS:
            mode = FORWARD_MODE
        try:
            batch = max(CUSTOM_BATCH_MIN, min(MAX_BATCH_SIZE, int(self.batch_size)))
        except (TypeError, ValueError):
            batch = DEFAULT_BATCH_SIZE
        pacing = str(self.pacing or "")
        if pacing not in PACING_LABELS:
            pacing = ""
        try:
            custom_batch = max(CUSTOM_BATCH_MIN, min(MAX_BATCH_SIZE, int(self.custom_batch_size or 1)))
        except (TypeError, ValueError):
            custom_batch = 1
        try:
            custom_interval = max(0.0, min(CUSTOM_INTERVAL_MAX, float(self.custom_interval or 0.0)))
        except (TypeError, ValueError):
            custom_interval = 0.0
        return ForwardOptions(
            mode=mode,
            remove_caption=bool(self.remove_caption and mode == COPY_MODE),
            batch_size=batch,
            interval=max(0.0, min(CUSTOM_INTERVAL_MAX, float(self.interval or 0.0))),
            max_rate_wait=max(0.0, float(self.max_rate_wait or 0.0)),
            pacing=pacing,
            custom_batch_size=custom_batch,
            custom_interval=custom_interval,
        )


@dataclass
class ForwardResult:
    total: int = 0
    forwarded: list[int] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    skipped_done: int = 0
    # Messages whose forwardMessages call timed out / hit a 5xx after submission:
    # they may already exist in the destination chat and are NEVER auto-resent.
    uncertain: list[dict[str, Any]] = field(default_factory=list)
    # Albums where Telegram delivered only some members.  Delivered members are
    # persisted for deduplication; missing members are never sent piecemeal.
    partial_albums: list[dict[str, Any]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        skip = f"，跳过防重复保护 {self.skipped_done} 条" if self.skipped_done else ""
        extra = f"，结果未确认 {len(self.uncertain)} 条" if self.uncertain else ""
        if self.partial_albums:
            extra += f"，部分送达 Album {len(self.partial_albums)} 组"
        return f"成功转发 {len(self.forwarded)} 条，失败/未确认 {len(self.failed)} 条{extra}{skip}（共 {self.total} 条）"


def forward_items(
    messages: Iterable[Mapping[str, Any]], *, protected: bool = False,
) -> list[ForwardItem]:
    """Build selectable forward items from raw TDLib messages, oldest first.

    ``protected`` is the source chat's ``is_protected_chat`` flag; individual
    messages can additionally carry ``has_protected_content`` in TDLib.
    """
    items: list[ForwardItem] = []
    seen: set[int] = set()
    for raw in messages:
        if not isinstance(raw, Mapping):
            continue
        message_id = _int(raw.get("id"))
        content_type = str(raw.get("content", {}).get("@type") or "") if isinstance(raw.get("content"), Mapping) else ""
        if message_id <= 0 or message_id in seen or not is_copyable_content_type(content_type):
            continue
        seen.add(message_id)
        items.append(ForwardItem(
            message_id=message_id,
            content_type=content_type,
            date=_int(raw.get("date")),
            text=_text_of(raw),
            album_id=_int(raw.get("media_album_id")),
            protected=bool(protected or raw.get("has_protected_content") is True),
        ))
    items.sort(key=lambda item: item.message_id)
    # An Album is indivisible: if any of its raw messages was filtered out
    # (service / unsupported / duplicate), drop the whole Album instead of
    # forwarding a partial group.
    album_raw_counts: dict[int, int] = {}
    for raw in messages:
        if isinstance(raw, Mapping):
            album = _int(raw.get("media_album_id"))
            if album:
                album_raw_counts[album] = album_raw_counts.get(album, 0) + 1
    album_item_counts: dict[int, int] = {}
    for item in items:
        if item.album_id:
            album_item_counts[item.album_id] = album_item_counts.get(item.album_id, 0) + 1
    complete_albums = {
        album for album, count in album_raw_counts.items()
        if album_item_counts.get(album, 0) == count
    }
    items = [
        item for item in items
        if not item.album_id or item.album_id in complete_albums
    ]
    return items


def fetch_raw_messages(
    request: Callable[[dict], Any],
    chat_id: int,
    *,
    topic_id: int = 0,
    scope: ScanScope | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    scan_interval: float = 0.0,
    max_rate_wait: float = 600.0,
    checkpoint: ForwardScanCheckpoint | None = None,
    on_checkpoint: Callable[[ForwardScanCheckpoint | None], None] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Page history (newest first) and return raw messages, oldest first.

    When *checkpoint* matches the requested source and scope, resume from its
    cursor with the raw messages already collected.  *on_checkpoint* receives a
    snapshot on flood-wait/cancel interruption and ``None`` on completion.
    """
    effective = scope.normalized() if isinstance(scope, ScanScope) else ScanScope(
        mode=COUNT_MODE, unit=MESSAGE_UNIT, count=300,
    )
    target_messages = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == MESSAGE_UNIT else None
    )
    target_groups = (
        effective.count if effective.mode == COUNT_MODE and effective.unit == GROUP_UNIT else None
    )
    unlimited = effective.mode in {ALL_MODE, TIME_MODE}
    max_raw = 200000 if unlimited else max(effective.count * 8, 2000)
    from_id = 0
    raw_seen = 0
    collected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    group_keys: set[str] = set()
    active_album: int | None = None
    if checkpoint is not None and checkpoint.matches(chat_id, topic_id, effective):
        from_id = checkpoint.from_message_id
        raw_seen = checkpoint.raw_seen
        collected = [dict(raw) for raw in checkpoint.collected]
        seen_ids = {_int(raw.get("id")) for raw in collected}
        group_keys = set(checkpoint.group_keys)
        active_album = checkpoint.active_album
    history_exhausted = False
    reached_old_limit = False
    reached_target = False
    pacer = RequestPacer(scan_interval)
    cancel_exc = lambda _msg: ForwardCancelled("已取消读取")

    def _save_checkpoint() -> None:
        if on_checkpoint is None or from_id <= 1:
            return
        on_checkpoint(ForwardScanCheckpoint(
            chat_id=int(chat_id),
            topic_id=int(topic_id),
            scope=effective.to_dict(),
            from_message_id=from_id,
            raw_seen=raw_seen,
            collected=collected,
            active_album=active_album,
            group_keys=sorted(group_keys),
        ))

    interrupted: Exception | None = None
    while True:
        if cancelled is not None and cancelled():
            interrupted = ForwardCancelled("已取消读取")
            break
        if (target_messages is not None and len(collected) >= target_messages) or reached_target or reached_old_limit:
            break
        query = (
            {"@type": "getForumTopicHistory", "chat_id": int(chat_id),
             "forum_topic_id": int(topic_id), "from_message_id": from_id, "offset": 0, "limit": 100}
            if topic_id else
            {"@type": "getChatHistory", "chat_id": int(chat_id),
             "from_message_id": from_id, "offset": 0, "limit": 100, "only_local": False}
        )
        try:
            response = call_paced(
                request, query, pacer=pacer, cancelled=cancelled, progress=progress,
                max_wait=max_rate_wait, cancel_exc=cancel_exc,
            )
        except (ForwardCancelled, RateLimitWaitExceeded) as exc:
            interrupted = exc
            break
        messages = response.get("messages") if isinstance(response, Mapping) else None
        if not isinstance(messages, list) or not messages:
            history_exhausted = True
            break
        advanced = False
        for raw in messages:
            if not isinstance(raw, Mapping):
                continue
            message_id = _int(raw.get("id"))
            if message_id <= 0 or message_id in seen_ids:
                continue
            seen_ids.add(message_id)
            from_id = message_id
            advanced = True
            raw_seen += 1
            album = _int(raw.get("media_album_id"))
            date = _int(raw.get("date"))
            # Once the first member of an Album is kept, every remaining member
            # must be kept too, even past count/date/group boundaries, so a scan
            # can never return a half Album.
            in_active_album = active_album is not None and album == active_album
            if active_album is not None and not in_active_album:
                active_album = None
            if not in_active_album and (
                reached_target or reached_old_limit
                or (target_messages is not None and len(collected) >= target_messages)
            ):
                break
            content = raw.get("content")
            if not isinstance(content, Mapping) or not is_copyable_content_type(content.get("@type")):
                continue
            if not in_active_album and effective.mode == TIME_MODE and not effective.matches_date(date):
                if effective.start_ts and date and date < effective.start_ts:
                    reached_old_limit = True
                continue
            collected.append(raw)
            if album:
                active_album = album
            else:
                active_album = None
            if target_messages is not None and len(collected) >= target_messages:
                reached_target = True
            if target_groups is not None:
                key = f"album:{album}" if album else f"msg:{message_id}"
                group_keys.add(key)
                if len(group_keys) >= target_groups:
                    reached_target = True
            if reached_target and active_album is None:
                break
        if progress is not None:
            progress(f"已读取 {len(collected)} 条可转发消息（扫描 {raw_seen} 条）…")
        if not advanced or from_id <= 1:
            history_exhausted = True
            break
        if reached_target or reached_old_limit or raw_seen >= max_raw:
            break
    if interrupted is not None:
        if from_id > 1 and not history_exhausted:
            _save_checkpoint()
        raise interrupted
    if on_checkpoint is not None:
        on_checkpoint(None)
    if not history_exhausted and active_album is not None:
        # Stopped mid-Album (raw cap or older-than-range boundary): drop the
        # incomplete trailing Album rather than exposing a changed group.
        incomplete = active_album
        collected = [raw for raw in collected if _int(raw.get("media_album_id")) != incomplete]
    collected.sort(key=lambda raw: _int(raw.get("id")))
    return collected, raw_seen


def _forward_request(
    from_chat_id: int,
    to_chat_id: int,
    to_topic_id: int,
    message_ids: list[int],
    options: ForwardOptions,
) -> dict[str, Any]:
    return {
        "@type": "forwardMessages",
        "chat_id": int(to_chat_id),
        "topic_id": (
            {"@type": "messageTopicForum", "forum_topic_id": int(to_topic_id)}
            if to_topic_id else None
        ),
        "from_chat_id": int(from_chat_id),
        "message_ids": [int(mid) for mid in message_ids],
        "options": None,
        "send_copy": options.mode == COPY_MODE,
        "remove_caption": bool(options.remove_caption),
    }


def forward_batches(items: Iterable[ForwardItem], max_size: int) -> list[list[ForwardItem]]:
    """Pack messages into atomic batches; an Album is indivisible.

    A media Album (consecutive messages sharing a non-zero ``album_id``) is
    always emitted as its own standalone ``forwardMessages`` batch with all of
    its members in ascending order — never split by ``max_size`` and never mixed
    with other messages — so the forwarded group is exactly the source group.
    ``max_size`` (capped at 50) only controls how many standalone messages are
    packed into one batch; Telegram Albums hold at most 10 messages, so an
    Album batch always stays within the 50-message hard cap as well.
    """
    limit = max(CUSTOM_BATCH_MIN, min(MAX_BATCH_SIZE, int(max_size)))
    ordered = sorted(
        (item for item in items if item.message_id > 0),
        key=lambda item: item.message_id,
    )
    units: list[tuple[bool, list[ForwardItem]]] = []
    for item in ordered:
        album = int(item.album_id or 0)
        if album and units and units[-1][0] and int(units[-1][1][0].album_id or 0) == album:
            units[-1][1].append(item)
        elif album:
            units.append((True, [item]))
        else:
            units.append((False, [item]))
    batches: list[list[ForwardItem]] = []
    singles: list[ForwardItem] = []
    for is_album, unit in units:
        if is_album:
            if singles:
                batches.append(singles)
                singles = []
            batches.append(unit)
        else:
            singles.extend(unit)
            while len(singles) >= limit:
                batches.append(singles[:limit])
                singles = singles[limit:]
    if singles:
        batches.append(singles)
    return batches


def forward_messages(
    request: Callable[[dict], Any],
    items: Iterable[ForwardItem],
    *,
    from_chat_id: int,
    to_chat_id: int,
    to_topic_id: int = 0,
    options: ForwardOptions | Mapping[str, Any] | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[str], None] | None = None,
    already_forwarded: Iterable[int] | None = None,
    on_batch_done: Callable[[list[int]], None] | None = None,
    pause: Callable[[], bool] | None = None,
) -> ForwardResult:
    """Forward selected messages in batches; isolate protected/unforwardable items."""
    opts = (
        options.normalized() if isinstance(options, ForwardOptions)
        else ForwardOptions(**dict(options or {})).normalized()
    )
    selected = sorted(
        (item for item in items if item.message_id > 0),
        key=lambda item: item.message_id,
    )
    result = ForwardResult(total=len(selected))
    if not selected:
        return result
    done_ids = {_int(mid) for mid in (already_forwarded or []) if _int(mid) > 0}
    pacer = RequestPacer(opts.interval)
    cancel_exc = lambda _msg: ForwardCancelled("已取消转发")
    done_count = 0

    def _forwarded_ok(returned: Any, index: int) -> bool:
        return (
            isinstance(returned, list)
            and index < len(returned)
            and isinstance(returned[index], Mapping)
            and _int(returned[index].get("id")) > 0
        )

    def _reject_error(item: ForwardItem) -> str:
        if item.protected:
            return "受保护内容，Telegram 禁止转发或复制此消息"
        return "该消息受保护或不允许转发/复制"

    def _is_uncertain_submit_error(exc: Exception) -> bool:
        """Whether a failed forwardMessages call may already have been executed.

        Timeouts, connection drops and 5xx gateway errors do not tell us whether
        Telegram committed the messages.  We never replay them automatically.
        """
        if rate_limit_seconds(exc) is not None:
            return False
        if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
            return True
        text = str(exc).lower()
        return any(token in text for token in (
            "timeout", "timed out", "temporarily",
            "internal server error", "bad gateway", "service unavailable",
            "gateway timeout", "http 500", "http 502", "http 503", "http 504",
            " 502", " 503", " 504",
        ))

    def _batch_done(batch: list[ForwardItem]) -> bool:
        if not done_ids:
            return False
        ids = [item.message_id for item in batch]
        # Albums stay atomic forever: if any member was already delivered (or
        # recorded as delivered), skip the whole group on resume so we neither
        # duplicate delivered members nor send a partial group piecemeal.
        if batch[0].album_id:
            return any(mid in done_ids for mid in ids)
        return all(mid in done_ids for mid in ids)

    all_batches = forward_batches(selected, opts.batch_size)
    batches: list[list[ForwardItem]] = []
    for batch in all_batches:
        if _batch_done(batch):
            continue
        if batch[0].album_id:
            batches.append(batch)
        else:
            # Single-message batches may mix delivered and pending items; drop
            # the delivered ones so a pause/stop never re-sends them.
            pending = [item for item in batch if item.message_id not in done_ids]
            if pending:
                batches.append(pending)
    result.skipped_done = len(selected) - sum(len(batch) for batch in batches)
    pending_total = sum(len(batch) for batch in batches)
    if progress is not None and result.skipped_done:
        progress(f"已从断点跳过 {result.skipped_done} 条已转发消息，剩余 {pending_total} 条")
    for batch in batches:
        if pause is not None and pause():
            raise ForwardPaused("已暂停转发，已送达进度已保存")
        ids = [item.message_id for item in batch]
        is_album_batch = bool(batch[0].album_id)
        # Never alter an Album's content (caption removal would change the group).
        batch_opts = replace(opts, remove_caption=False) if is_album_batch else opts
        query = _forward_request(from_chat_id, to_chat_id, to_topic_id, ids, batch_opts)
        # Telegram rates forwarding by message count, not by Album count.  An
        # Album occupies one request but may carry up to 10 messages; add a
        # one-off wait proportional to its size so a conservative preset stays
        # conservative for Albums without slowing later single-message batches.
        extra_wait = 0.0
        if is_album_batch and opts.batch_size > 0 and len(batch) > opts.batch_size:
            extra_wait = pacer.interval * (len(batch) / opts.batch_size - 1.0)
        if is_album_batch and any(item.protected for item in batch):
            # A protected member cannot be forwarded; sending the rest would
            # split the group, so skip the entire Album atomically.
            for item in batch:
                result.failed.append({
                    "message_id": item.message_id,
                    "summary": item.summary,
                    "error": "Album 内含受保护消息，整组不可转发（按组原样转发，不拆分）",
                })
            done_count += len(batch)
            if progress is not None:
                progress(f"已处理 {done_count}/{pending_total} 条")
            continue
        try:
            response = call_paced(
                request, query, pacer=pacer, cancelled=cancelled, progress=progress,
                max_wait=opts.max_rate_wait, cancel_exc=cancel_exc,
                extra_wait=extra_wait,
            )
        except ForwardCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate one failed batch
            if isinstance(exc, RateLimitWaitExceeded):
                # Telegram's required wait exceeds the configured ceiling:
                # stop this round instead of hammering the closed window.
                for item in batch:
                    result.failed.append({
                        "message_id": item.message_id,
                        "summary": item.summary,
                        "error": str(exc),
                    })
                done_count += len(batch)
                if progress is not None:
                    progress(f"{exc} 已停止本轮后续批次，避免继续触发限流。")
                break
            if _is_uncertain_submit_error(exc):
                # Submission state is unknown: Telegram may already have sent
                # some or all of these messages.  Never replay automatically
                # (neither item-by-item nor as a whole Album on resume); persist
                # them in the dedupe progress and let the user verify manually.
                reason = (
                    "发送结果未确认（可能已送达），已加入防重复保护、绝不自动重发，"
                    f"请在目标聊天核对后手动处理：{exc}"
                )
                for item in batch:
                    row = {"message_id": item.message_id, "summary": item.summary, "error": reason}
                    result.uncertain.append(dict(row))
                    result.failed.append(dict(row))
                done_ids.update(ids)
                if on_batch_done is not None:
                    on_batch_done(ids)
                if progress is not None:
                    progress(
                        f"{len(ids)} 条消息发送超时/网络异常，结果未确认：已保护性防重、不再自动重发，请人工核对。"
                    )
            else:
                # Definitive rejections (permissions, deleted messages, flood
                # limit exceeded before sending): not delivered, so they are
                # kept out of done_ids and stay eligible for a future retry.
                for item in batch:
                    result.failed.append({
                        "message_id": item.message_id, "summary": item.summary, "error": str(exc),
                    })
            done_count += len(batch)
            if progress is not None:
                progress(f"已处理 {done_count}/{pending_total} 条")
            continue
        returned = response.get("messages") if isinstance(response, Mapping) else None
        if is_album_batch:
            complete = (
                isinstance(returned, list)
                and len(returned) >= len(batch)
                and all(_forwarded_ok(returned, index) for index in range(len(batch)))
            )
            if complete:
                result.forwarded.extend(ids)
                if on_batch_done is not None:
                    on_batch_done(ids)
            else:
                delivered_ids = [
                    batch[index].message_id
                    for index in range(len(batch))
                    if _forwarded_ok(returned, index)
                ]
                delivered_set = set(delivered_ids)
                if delivered_ids:
                    # Persist delivered members so resume never re-sends them
                    # and never piecemeal-sends the missing tail of the group.
                    done_ids.update(delivered_ids)
                    if on_batch_done is not None:
                        on_batch_done(delivered_ids)
                result.partial_albums.append({
                    "album_id": int(batch[0].album_id),
                    "delivered_source_ids": delivered_ids,
                    "missing_source_ids": [
                        item.message_id for item in batch if item.message_id not in delivered_set
                    ],
                    "delivered": len(delivered_ids),
                    "total": len(batch),
                })
                for item in batch:
                    if item.message_id in delivered_set:
                        error = (
                            f"Album 整组未完整转发：本条已送达目标群（{len(delivered_ids)}/{len(batch)} 条已发出），"
                            "已记入防重复进度，不会重复发送"
                        )
                    else:
                        error = (
                            f"Album 整组未完整转发：仅 {len(delivered_ids)}/{len(batch)} 条送达目标群，本条未发出；"
                            "为避免重复与拆组补发已保护性跳过，请人工核对后决定补发或清理"
                        )
                    result.failed.append({
                        "message_id": item.message_id,
                        "summary": item.summary,
                        "error": error,
                    })
                if progress is not None:
                    progress(
                        f"注意：一个 Album 仅送达 {len(delivered_ids)}/{len(batch)} 条，已记录防重复、"
                        "不会自动重发或拆组补发，请人工检查目标聊天。"
                    )
        else:
            batch_ok: list[int] = []
            for index, item in enumerate(batch):
                if _forwarded_ok(returned, index):
                    result.forwarded.append(item.message_id)
                    batch_ok.append(item.message_id)
                else:
                    result.failed.append({
                        "message_id": item.message_id,
                        "summary": item.summary,
                        "error": _reject_error(item),
                    })
            if batch_ok and on_batch_done is not None:
                on_batch_done(batch_ok)
        done_count += len(batch)
        if progress is not None:
            progress(f"已处理 {done_count}/{pending_total} 条")
    return result


__all__ = [
    "CONTENT_LABELS", "COPY_MODE", "CUSTOM_PACING", "DEFAULT_BATCH_SIZE", "DEFAULT_PACING",
    "FORWARD_MODE", "MAX_BATCH_SIZE", "MODE_LABELS", "PACING_LABELS", "PACING_PRESETS",
    "ForwardCancelled", "ForwardItem", "ForwardOptions", "ForwardPaused", "ForwardResult",
    "fetch_raw_messages", "forward_batches", "forward_items", "forward_messages",
    "is_copyable_content_type", "pacing_values",
]
