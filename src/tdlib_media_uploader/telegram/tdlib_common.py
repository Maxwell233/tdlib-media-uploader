# -*- coding: utf-8 -*-
"""TDLib shared client/helpers for the media uploaders."""

from __future__ import annotations

import getpass
import json
import math
import platform
import queue
import sys
import threading
import time
import uuid
from pathlib import Path

import tdjson

from ..config import loader as cfg
from ..core.compat import call_supported
from ..core.identity import validate_send_target
from ..core.logging import TDLIB_LOG_PATH, write_app_log, write_exception
from ..core.readiness import probe_readable
from ..core.filesystem import snapshot_file, stable_path
from ..config.paths import TDLIB_DATABASE_DIR, TDLIB_FILES_DIR
from ..core.upload_journal import (
    CONFIRMED,
    FAILED,
    InflightJournal,
    SUBMITTED,
    UNKNOWN,
    normalize_target,
)
from .send_result import SendRequestRejected, flood_wait_seconds, is_file_reference_rejection
from .send_result import _error_text as _send_failure_text


_PRELIMINARY_REQUEST_PREFIX = "req:preliminary:"


class TDLibError(RuntimeError):
    def __init__(self, code: int, message: str, *, response_received=False):
        self.response_received = response_received
        self.code = int(code)
        self.message = str(message)
        self.retry_after = flood_wait_seconds(self.code, self.message)
        super().__init__(f"TDLib error {self.code}: {self.message}")


class TDLibCancelled(RuntimeError):
    """Raised when a GUI or caller requests an immediate upload stop."""


class TDLibSessionClosed(ConnectionError):
    def __init__(self, *, submitted: bool):
        super().__init__("Telegram 会话已关闭")
        self.submitted = submitted


class InvalidTDLibInputPayload(ValueError):
    """A generated InputMessageContent does not match TDLib's schema."""


class UploadUnknownError(RuntimeError):
    """The Telegram request may have been accepted but was not confirmed."""

    submitted = True


class SendResultFailed(RuntimeError):
    """All submitted messages have a final failed delivery result."""

    submitted = True

    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


class SendResultUnknown(TimeoutError):
    """A submitted Album has known and/or unknown individual outcomes."""

    submitted = True

    def __init__(self, message: str, result: dict):
        super().__init__(message)
        self.result = {**result, "status": UNKNOWN}


def _send_failure_summary(result) -> str:
    """Format failed-send details without changing old result requirements."""

    if not isinstance(result, dict):
        return ""
    details = result.get("failed_errors") or []
    values = []
    for detail in details:
        if isinstance(detail, dict):
            message_id = detail.get("message_id")
            error = detail.get("error")
            if error:
                values.append(
                    f"消息 {message_id}: {error}" if message_id is not None else str(error)
                )
        elif detail:
            values.append(str(detail))
    if not values and result.get("error"):
        values.append(str(result["error"]))
    return "；".join(dict.fromkeys(values))


def formatted_text(text: str = "") -> dict:
    return {"@type": "formattedText", "text": text, "entities": []}


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def validate_message_text_content(content) -> None:
    """Validate a generated ``inputMessageText`` before submitting it."""
    if not isinstance(content, dict) or content.get("@type") != "inputMessageText":
        raise InvalidTDLibInputPayload("消息内容必须是 inputMessageText")
    formatted = content.get("text")
    if not isinstance(formatted, dict) or formatted.get("@type") != "formattedText":
        raise InvalidTDLibInputPayload("消息内容缺少 formattedText")
    text = formatted.get("text")
    if not isinstance(text, str) or not text.strip():
        raise InvalidTDLibInputPayload("消息文本不能为空")
    total = _utf16_units(text)
    if total > 4096:
        raise InvalidTDLibInputPayload(f"消息文本超过 Telegram 4096 字符上限（{total}）")
    entities = formatted.get("entities", [])
    if not isinstance(entities, list):
        raise InvalidTDLibInputPayload("消息文本的 entities 必须是列表")
    for entity in entities:
        if not isinstance(entity, dict) or entity.get("@type") != "textEntity":
            raise InvalidTDLibInputPayload("消息文本包含未知的文本实体")
        offset, length = entity.get("offset"), entity.get("length")
        if (type(offset) is not int or type(length) is not int
                or offset < 0 or length <= 0 or offset + length > total):
            raise InvalidTDLibInputPayload("消息文本的文本实体范围无效")
        entity_type = entity.get("type")
        kind = entity_type.get("@type") if isinstance(entity_type, dict) else ""
        if kind == "textEntityTypeTextUrl":
            url = entity_type.get("url")
            if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                raise InvalidTDLibInputPayload("消息文本包含无效的超链接")
        elif kind != "textEntityTypeBold":
            raise InvalidTDLibInputPayload(f"消息文本包含不支持的样式：{kind}")


_TDLIB_INPUT_FILE_TYPES = frozenset(
    {
        "inputFileLocal",
        "inputFileId",
        "inputFileRemote",
        "inputFileGenerated",
    }
)


def _safe_payload_summary(value, *, _depth: int = 0):
    """Return a bounded, secret-free summary suitable for application logs."""

    if _depth > 8:
        return "<nested payload truncated>"
    if isinstance(value, dict):
        result = {}
        payload_type = value.get("@type")
        if payload_type is not None:
            result["@type"] = str(payload_type)
        for key, nested in value.items():
            if key == "@type":
                continue
            if key in {"path", "original_path", "conversion"}:
                if isinstance(nested, (str, Path)):
                    text = str(nested)
                    if key == "path":
                        try:
                            source = Path(text)
                            exists = source.is_file()
                            result[key] = {
                                "value": text,
                                "exists": exists,
                                "size": source.stat().st_size if exists else None,
                            }
                        except (OSError, TypeError, ValueError):
                            result[key] = {"value": text, "exists": False, "size": None}
                    else:
                        result[key] = text
                else:
                    result[key] = repr(nested)
            elif key == "caption" and isinstance(nested, dict):
                text = nested.get("text", "")
                result[key] = {
                    "@type": nested.get("@type"),
                    "length": len(str(text)) if text is not None else 0,
                    "entities": len(nested.get("entities") or []),
                }
            elif isinstance(nested, (dict, list, tuple)):
                result[key] = _safe_payload_summary(nested, _depth=_depth + 1)
            elif isinstance(nested, (str, int, float, bool)) or nested is None:
                result[key] = nested
            else:
                result[key] = repr(nested)
        return result
    if isinstance(value, (list, tuple)):
        return [_safe_payload_summary(item, _depth=_depth + 1) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def _payload_source_label(items, index: int, content) -> str:
    """Get a useful source filename without assuming a particular item shape."""

    if isinstance(items, (list, tuple)) and index < len(items):
        item = items[index]
        raw = item.get("path") if isinstance(item, dict) else item
        if raw:
            return str(raw)
    for raw_path in TDJsonClient._iter_local_input_paths(content):
        if raw_path:
            return str(raw_path)
    return "<未提供源文件>"


def _invalid_payload(
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    actual,
    content,
) -> InvalidTDLibInputPayload:
    summary = json.dumps(
        _safe_payload_summary(content),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return InvalidTDLibInputPayload(
        f"TDLib InputMessageContent 无效：content index={index + 1}, "
        f"content_type={content_type or '<missing>'}, source={source}, "
        f"field={field}, actual={actual!r}, summary={summary}"
    )


def _validate_input_file(
    value,
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    content,
) -> None:
    if not isinstance(value, dict):
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=field,
            actual=value,
            content=content,
        )
    file_type = value.get("@type")
    if file_type not in _TDLIB_INPUT_FILE_TYPES:
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=f"{field}.@type",
            actual=file_type,
            content=content,
        )
    if file_type == "inputFileLocal":
        path = value.get("path")
        if not isinstance(path, (str, Path)) or not str(path).strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.path",
                actual=path,
                content=content,
            )
    elif file_type == "inputFileId":
        file_id = value.get("id")
        if isinstance(file_id, bool) or not isinstance(file_id, int):
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.id",
                actual=file_id,
                content=content,
            )
    elif file_type == "inputFileRemote":
        remote_id = value.get("id")
        if not isinstance(remote_id, str) or not remote_id.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.id",
                actual=remote_id,
                content=content,
            )
    elif file_type == "inputFileGenerated":
        original_path = value.get("original_path")
        conversion = value.get("conversion")
        if not isinstance(original_path, str) or not original_path.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.original_path",
                actual=original_path,
                content=content,
            )
        if not isinstance(conversion, str) or not conversion.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.conversion",
                actual=conversion,
                content=content,
            )


def _validate_input_thumbnail(
    value,
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    content,
) -> None:
    if not isinstance(value, dict) or value.get("@type") != "inputThumbnail":
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=f"{field}.@type",
            actual=value,
            content=content,
        )
    _validate_input_file(
        value.get("thumbnail"),
        index=index,
        content_type=content_type,
        source=source,
        field=f"{field}.thumbnail",
        content=content,
    )
    for dimension in ("width", "height"):
        raw = value.get(dimension)
        if raw is not None and (isinstance(raw, bool) or not isinstance(raw, int) or raw < 0):
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.{dimension}",
                actual=raw,
                content=content,
            )


def validate_input_message_contents(contents, *, items=None) -> None:
    """Validate generated photo/video content before any journal/request.

    This checks the TDLib object shape and required InputFile types.  Local
    path existence is checked separately by ``_validate_local_input_paths`` so
    a disappearing file keeps its more actionable FileNotFoundError and can be
    diagnosed as a source race.
    """

    if not isinstance(contents, (list, tuple)) or not contents:
        raise InvalidTDLibInputPayload(
            "TDLib InputMessageContent 无效：contents 必须是非空列表"
        )
    for index, content in enumerate(contents):
        content_type = content.get("@type") if isinstance(content, dict) else ""
        source = _payload_source_label(items, index, content)
        if content_type not in {"inputMessagePhoto", "inputMessageVideo"}:
            raise _invalid_payload(
                index=index,
                content_type=str(content_type or ""),
                source=source,
                field="@type",
                actual=content_type,
                content=content,
            )
        media_field, media_type = (
            ("photo", "inputPhoto") if content_type == "inputMessagePhoto" else ("video", "inputVideo")
        )
        media = content.get(media_field)
        if not isinstance(media, dict) or media.get("@type") != media_type:
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{media_field}.@type",
                actual=media,
                content=content,
            )
        _validate_input_file(
            media.get(media_field),
            index=index,
            content_type=content_type,
            source=source,
            field=f"{media_field}.{media_field}",
            content=content,
        )
        thumbnail = media.get("thumbnail")
        if thumbnail is not None:
            _validate_input_thumbnail(
                thumbnail,
                index=index,
                content_type=content_type,
                source=source,
                field=f"{media_field}.thumbnail",
                content=content,
            )
        if content_type == "inputMessageVideo":
            cover = media.get("cover")
            if cover is not None:
                _validate_input_file(
                    cover,
                    index=index,
                    content_type=content_type,
                    source=source,
                    field="video.cover",
                    content=content,
                )


class HeadlessUI:
    """Default logging adapter for media helpers outside the GUI worker."""

    def register_client(self, client):
        self.client = client

    @staticmethod
    def _write_log(level, text):
        write_app_log(level, text, source="ui")

    def log(self, text=""):
        self._write_log("INFO", text)

    def info(self, text):
        self._write_log("INFO", text)

    def success(self, text):
        self._write_log("INFO", text)

    def warning(self, text):
        self._write_log("WARNING", text)

    def error(self, text):
        self._write_log("ERROR", text)

    def target(self, chat_title, topic_name, chat_id, topic_id):
        self._write_log("INFO", f"Telegram 目标：{chat_title} / {topic_name or '频道'} ({chat_id})")

    def album(self, *, kind, title, subtitle="", rows=None, album_key: str = ""):
        self._write_log("INFO", f"{title}\n{subtitle}".strip())

    def progress(self, **kwargs):
        pass

    def finish(self):
        self._write_log("INFO", "当前媒体组处理结束")

    def prompt(self, text: str, *, password: bool = False):
        return getpass.getpass(text) if password else input(text)


def build_tdlib_parameters(device_model: str, config=None) -> dict:
    """Build the one canonical TDLib initialization payload.

    Keeping this payload in a pure helper makes the writable data locations
    inspectable by ``--self-test`` without creating a TDLib client or opening
    a network connection.  Both paths are always below the V1.9 ``DATA_DIR``.
    """

    config = cfg if config is None else config
    return {
        "@type": "setTdlibParameters",
        "use_test_dc": False,
        "database_directory": str(TDLIB_DATABASE_DIR.resolve()),
        "files_directory": str(TDLIB_FILES_DIR.resolve()),
        "database_encryption_key": config.TDLIB_DATABASE_ENCRYPTION_KEY,
        "use_file_database": config.TDLIB_USE_FILE_DATABASE,
        "use_chat_info_database": config.TDLIB_USE_CHAT_INFO_DATABASE,
        "use_message_database": config.TDLIB_USE_MESSAGE_DATABASE,
        "use_secret_chats": False,
        "api_id": int(config.API_ID),
        "api_hash": config.API_HASH,
        "system_language_code": "zh-Hans",
        "device_model": str(device_model),
        "system_version": "macOS" if sys.platform == "darwin" else platform.system(),
        "application_version": config.APP_VERSION,
    }


class TDJsonClient:
    """Small synchronous wrapper around TDLib's JSON interface."""

    _lifecycle_lock = threading.Lock()
    _active_client = None

    @classmethod
    def unclosed_instance(cls):
        with cls._lifecycle_lock:
            value = TDJsonClient._active_client
            return value if value is not None and not value.closed_event.is_set() else None

    def __init__(self, ui, device_model: str, *, config=None):
        if TDJsonClient.unclosed_instance() is not None:
            raise RuntimeError("上一个 TDLib 客户端尚未关闭，请稍后重试。")
        from ..config.snapshot import snapshot_config
        self._config = snapshot_config(config if config is not None else cfg, immutable=True)
        self.ui = ui
        self.device_model = device_model
        TDLIB_DATABASE_DIR.mkdir(parents=True, exist_ok=True)
        TDLIB_FILES_DIR.mkdir(parents=True, exist_ok=True)

        # Keep TDLib's native diagnostic stream beside the durable app log so
        # wrapped errors such as upload code 400 can be investigated later.
        try:
            TDLIB_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            result = self.execute({
                "@type": "setLogStream",
                "log_stream": {
                    "@type": "logStreamFile",
                    "path": str(TDLIB_LOG_PATH),
                    "max_file_size": 20 * 1024 * 1024,
                    "redirect_stderr": False,
                },
            })
            if isinstance(result, dict) and result.get("@type") == "error":
                write_app_log(
                    "WARNING",
                    f"TDLib 日志流配置失败：{result.get('message', result)}",
                    source="tdlib",
                )
        except Exception as exc:
            write_exception("TDLib 日志流配置失败", exc, source="tdlib")

        self.execute({
            "@type": "setLogVerbosityLevel",
            "new_verbosity_level": int(self.config.TDLIB_LOG_VERBOSITY),
        })

        self.closed_event = threading.Event()
        self.pending: dict[str, queue.Queue] = {}
        self.pending_lock = threading.Lock()
        self.auth_queue: queue.Queue = queue.Queue()
        self.send_events: dict[tuple[int, int], dict] = {}
        self.send_condition = threading.Condition()
        # Keep close idempotent because a stop request can arrive while a
        # sendMessage request is still waiting for its response.
        self.close_lock = threading.Lock()
        self.close_sent = False
        self.update_callbacks = []
        self.connection_state = None
        self.authorization_ready = False
        self._upload_work_lock = threading.Lock()
        self._message_send_active = False
        self._upload_work_cancelled = threading.Event()
        self.preliminary_generation = 0
        self.stop_event = threading.Event()
        self.cancel_event = threading.Event()
        self.is_premium: bool | None = None
        self.caption_length_limit: int | None = None
        self.inflight_journal = InflightJournal()
        self.receiver_thread = threading.Thread(
            target=self._receiver_loop,
            name="TDLibReceiver",
            daemon=True,
        )
        # All fallible Python setup happens before allocating the native client.
        with self._lifecycle_lock:
            previous = TDJsonClient._active_client
            if previous is not None and not previous.closed_event.is_set():
                raise RuntimeError("上一个 TDLib 客户端尚未关闭，请稍后重试。")
            self.client_id = tdjson.td_create_client_id()
            TDJsonClient._active_client = self
            self.receiver_thread.start()
        try:
            self._register_ui_client()
        except Exception:
            self._send_close_now()
            raise

    def _register_ui_client(self):
        register_client = getattr(self.ui, "register_client", None)
        if callable(register_client):
            register_client(self)

    def bind_job(self, ui, config):
        """Attach a task's immutable settings and callbacks to an idle client."""
        from ..config.snapshot import snapshot_config

        self._config = snapshot_config(config, immutable=True)
        self.ui = ui
        with self._upload_work_lock:
            self._upload_work_cancelled.clear()
            self.preliminary_generation += 1
        self._register_ui_client()

    def release_job(self, idle_ui):
        """Detach the task while letting late preliminary replies clean up during idle."""
        with self._upload_work_lock:
            self._upload_work_cancelled.set()
            self.ui = idle_ui

    @property
    def config(self):
        return getattr(self, "_config", cfg)

    @staticmethod
    def _encode(obj: dict) -> bytes:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    @staticmethod
    def _decode(raw):
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)

    @classmethod
    def execute(cls, query: dict):
        raw = tdjson.td_execute(cls._encode(query))
        return cls._decode(raw) if raw else None

    def send_raw(self, query: dict):
        tdjson.td_send(self.client_id, self._encode(query))

    def cancel(self):
        """Stop promptly and cooperatively, including an active TDLib upload."""
        self.cancel_event.set()
        # TDLib 1.8.64 does not expose a generic cancelUploadFile method for
        # media sent through sendMessage/sendMessageAlbum.  Closing the client
        # is the supported way to abort the in-flight transfer; send it here
        # immediately instead of waiting for the worker's finally block.
        self._send_close_now()
        self._wake_pending_requests()
        with self.send_condition:
            self.send_condition.notify_all()

    def _wake_pending_requests(self):
        with self.pending_lock:
            for waiter in self.pending.values():
                try:
                    waiter.put_nowait(None)
                except queue.Full:
                    pass

    def cancel_upload_work(self):
        """Keep a ready session open when no message send has started."""
        with self._upload_work_lock:
            self._upload_work_cancelled.set()
            if self.authorization_ready and not self._message_send_active:
                return
        self.cancel()

    def preliminary_upload_file(self, input_file, file_type, *, priority=16, generation=None, cancel_token=None):
        generation = self.preliminary_generation if generation is None else generation
        response = self._request_once({
            "@type": "preliminaryUploadFile", "file": dict(input_file),
            "file_type": {"@type": file_type}, "priority": priority,
        }, preliminary_generation=generation, cancel_token=cancel_token)
        if (response.get("@type") != "file" or type(response.get("id")) is not int
                or response["id"] <= 0):
            raise RuntimeError("TDLib 未返回有效的预上传文件 ID")
        return response

    def preliminary_file_status(self, file_id, *, timeout=None, generation=None, cancel_token=None):
        request_timeout = self.config.TDLIB_REQUEST_TIMEOUT
        if timeout is not None:
            request_timeout = min(request_timeout, timeout)
        return self._request_once({"@type": "getFile", "file_id": file_id}, timeout=request_timeout,
                                  preliminary_generation=generation, cancel_token=cancel_token)

    def cancel_preliminary_upload_file(self, file_id, *, generation=None):
        # There is no caller waiting for the result, and sending the command
        # directly also works when a concurrent immediate stop closes TDLib.
        with self._upload_work_lock:
            if generation is not None and generation != self.preliminary_generation:
                return
            if not self.closed_event.is_set() and not self.close_sent:
                self.send_raw({"@type": "cancelPreliminaryUploadFile", "file_id": file_id})

    def _send_close_now(self):
        """Send TDLib's close command once, without a cancellable waiter."""
        with self.close_lock:
            if self.close_sent:
                return
            try:
                self.send_raw({"@type": "close"})
            except Exception:
                # Let a later finally/close call retry if the first send raced
                # TDLib teardown or failed before reaching the native client.
                return
            self.close_sent = True

    def _raise_if_cancelled(self):
        if self.cancel_event.is_set():
            raise TDLibCancelled("上传任务已立即停止")

    def request(self, query: dict, timeout: int | float | None = None, *, retry_rate_limit=True):
        try:
            return self._request_once(query, timeout)
        except TDLibError as error:
            if not retry_rate_limit or error.retry_after is None or not math.isfinite(error.retry_after):
                raise
            if self._wait_for_retry(error.retry_after) is False:
                raise
            return self._request_once(query, timeout)

    def _safe_stop_before_retry(self):
        return getattr(getattr(self, "ui", None), "safe_stop_requested", False) is True

    def _wait_for_retry(self, seconds):
        """Honor Telegram's delay without blocking immediate cancellation."""
        self.ui.info(f"Telegram 限流，等待 {math.ceil(seconds)} 秒后重试；可以立即中断。"
                     if seconds > 0 else "Telegram 允许重试，正在重发失败消息。")
        show = getattr(self.ui, "rate_limit", None)
        deadline = time.monotonic() + seconds
        try:
            displayed = None
            while (remaining := deadline - time.monotonic()) > 0:
                if self.closed_event.is_set():
                    return False
                if self._safe_stop_before_retry() and not self.cancel_event.is_set():
                    return False
                seconds_left = math.ceil(remaining)
                if callable(show) and seconds_left != displayed:
                    show(seconds_left)
                    displayed = seconds_left
                if self.cancel_event.wait(min(0.05, remaining)):
                    error = TDLibCancelled("已取消限流等待")
                    error.submitted = False
                    raise error
            return not self.closed_event.is_set() and not self._safe_stop_before_retry()
        finally:
            if callable(show):
                show(0)

    def request_target_info(self, query, *, cancelled=None):
        """Read target information without sharing the upload's cancellation flag."""
        def stopped():
            return self._target_session_unavailable() or (cancelled is not None and cancelled())

        return self._request_once(query, timeout=10, cancel_token=stopped, use_upload_stop=False)

    def _target_session_unavailable(self):
        return self.close_sent or self.closed_event.is_set() or not self.authorization_ready

    def create_forum_topic(self, chat_id: int, name: str) -> tuple[int, str]:
        name = name.strip()
        if not 1 <= len(name) <= 128:
            raise ValueError("话题名称须为 1 到 128 个字符")

        unconfirmed = "无法确认话题是否已创建。请先搜索同名话题，再决定是否重试。"
        try:
            # A request without a definite response may still have created a topic.
            topic = self._request_once({
                "@type": "createForumTopic",
                "chat_id": chat_id,
                "name": name,
                "is_name_implicit": False,
                "icon": {"@type": "forumTopicIcon", "color": 0x6FB9F0, "custom_emoji_id": "0"},
            }, timeout=30, cancel_token=self._target_session_unavailable, use_upload_stop=False)
        except TimeoutError as error:
            raise RuntimeError(unconfirmed) from error
        except (TDLibCancelled, TDLibSessionClosed) as error:
            if getattr(error, "submitted", None) is False:
                raise RuntimeError("Telegram 会话当前不可用，请连接后再创建话题。") from error
            raise RuntimeError(unconfirmed) from error
        except TDLibError as error:
            if error.code == 403 or error.message in {
                "Not enough rights to create a topic", "CHAT_ADMIN_REQUIRED", "CHAT_WRITE_FORBIDDEN",
            }:
                raise RuntimeError("当前账号没有权限在此群组创建话题。") from error
            if error.code >= 500:
                raise RuntimeError(unconfirmed) from error
            raise RuntimeError(f"Telegram 未能创建话题（{error}）。") from error

        topic_id = topic.get("forum_topic_id")
        if topic.get("@type") != "forumTopicInfo" or topic.get("chat_id") != chat_id:
            raise RuntimeError(unconfirmed)
        if type(topic_id) is not int or topic_id <= 0:
            raise RuntimeError(unconfirmed)
        return topic_id, str(topic.get("name") or name)

    def _request_once(self, query: dict, timeout: int | float | None = None, *, preliminary_generation=None,
                      cancel_token=None, use_upload_stop=True):
        task_stop = getattr(self, "_upload_work_cancelled", None) if use_upload_stop else None
        preliminary_start = query.get("@type") == "preliminaryUploadFile" and preliminary_generation is not None

        def check_cancelled():
            self._raise_if_cancelled()
            if (task_stop is not None and task_stop.is_set()) or (cancel_token is not None and cancel_token()):
                raise TDLibCancelled("上传任务已立即停止")

        try:
            check_cancelled()
        except TDLibCancelled as error:
            error.submitted = False
            raise
        if timeout is None:
            timeout = self.config.TDLIB_REQUEST_TIMEOUT
        prefix = "req:"
        if preliminary_start:
            # Encode the lease so a late reply can clean up its own upload
            # without retaining a separate registry after the waiter leaves.
            prefix = f"{_PRELIMINARY_REQUEST_PREFIX}{preliminary_generation}:"
        extra = prefix + uuid.uuid4().hex
        payload = dict(query)
        payload["@extra"] = extra
        waiter: queue.Queue = queue.Queue(maxsize=1)
        with self.pending_lock:
            if self.closed_event.is_set():
                raise TDLibSessionClosed(submitted=False)
            self.pending[extra] = waiter
        try:
            if preliminary_generation is None:
                self.send_raw(payload)
            else:
                with self._upload_work_lock:
                    if preliminary_generation != self.preliminary_generation:
                        raise TDLibCancelled("预上传任务已结束")
                    check_cancelled()
                    self.send_raw(payload)
        except Exception:
            with self.pending_lock:
                self.pending.pop(extra, None)
            raise
        deadline = time.monotonic() + float(timeout)
        poll_interval = 0.05 if cancel_token is not None else 0.2
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"TDLib 请求超时：{query.get('@type')}")
                try:
                    response = waiter.get(timeout=min(poll_interval, remaining))
                    if response is None:
                        check_cancelled()
                        if self.closed_event.is_set():
                            raise TDLibSessionClosed(submitted=True)
                        continue
                    break
                except queue.Empty:
                    check_cancelled()
        except (TimeoutError, TDLibCancelled, TDLibSessionClosed):
            late_response = None
            with self.pending_lock:
                self.pending.pop(extra, None)
                if preliminary_start:
                    # The receiver may have queued the reply at the timeout
                    # boundary. Check under the same lock as reply delivery.
                    try:
                        late_response = waiter.get_nowait()
                    except queue.Empty:
                        pass
            if late_response is not None:
                self._cancel_preliminary_reply(extra, late_response)
            raise
        if response.get("@type") == "error":
            raise TDLibError(
                response.get("code", 0), response.get("message", "unknown error"), response_received=True
            )
        return response

    def _cancel_preliminary_reply(self, extra, response):
        if not isinstance(extra, str) or not extra.startswith(_PRELIMINARY_REQUEST_PREFIX):
            return
        file_id = response.get("id")
        if response.get("@type") != "file" or type(file_id) is not int or file_id <= 0:
            return
        generation, _, _ = extra[len(_PRELIMINARY_REQUEST_PREFIX):].partition(":")
        if generation.isdecimal():
            self.cancel_preliminary_upload_file(file_id, generation=int(generation))

    def _deliver_request_reply(self, extra, response):
        with self.pending_lock:
            waiter = self.pending.pop(extra, None)
            if waiter is not None:
                try:
                    waiter.put_nowait(response)
                except queue.Full:
                    pass
                return
        self._cancel_preliminary_reply(extra, response)

    def add_update_callback(self, callback):
        self.update_callbacks.append(callback)

    def remove_update_callback(self, callback):
        try:
            self.update_callbacks.remove(callback)
        except ValueError:
            pass

    def _receiver_loop(self):
        while not self.stop_event.is_set():
            try:
                raw = tdjson.td_receive(1.0)
                if not raw:
                    continue
                obj = self._decode(raw)
                if not isinstance(obj, dict):
                    continue
                client_id = obj.get("@client_id")
                if client_id is not None and client_id != self.client_id:
                    continue

                extra = obj.get("@extra")
                if extra is not None:
                    self._deliver_request_reply(extra, obj)

                kind = obj.get("@type")
                if kind == "updateAuthorizationState":
                    state = obj.get("authorization_state")
                    if state:
                        self.authorization_ready = state.get("@type") == "authorizationStateReady"
                        self.auth_queue.put(state)
                        if state.get("@type") == "authorizationStateClosed":
                            self.stop_event.set()
                            with self.send_condition:
                                self.closed_event.set()
                                self.send_condition.notify_all()
                            self._wake_pending_requests()
                elif kind == "updateConnectionState":
                    self.connection_state = (obj.get("state") or {}).get("@type")
                elif kind in {"updateMessageSendSucceeded", "updateMessageSendFailed"}:
                    old_id = obj.get("old_message_id")
                    chat_id = (obj.get("message") or {}).get("chat_id")
                    if chat_id and old_id:
                        with self.send_condition:
                            self.send_events[chat_id, old_id] = obj
                            self.send_condition.notify_all()
                for callback in list(self.update_callbacks):
                    try:
                        callback(obj)
                    except Exception:
                        pass
            except Exception as exc:
                self.ui.warning(f"TDLib receiver 异常：{type(exc).__name__}: {exc}")
                self.stop_event.wait(1.0)

    def _configured_proxy(self) -> dict:
        """Build the TDLib proxy object from the optional local config."""
        proxy_type = self.config.PROXY_TYPE
        if proxy_type == "socks5":
            type_payload = {
                "@type": "proxyTypeSocks5",
                "username": self.config.PROXY_USERNAME,
                "password": self.config.PROXY_PASSWORD,
            }
        elif proxy_type == "http":
            type_payload = {
                "@type": "proxyTypeHttp",
                "username": self.config.PROXY_USERNAME,
                "password": self.config.PROXY_PASSWORD,
                "http_only": self.config.PROXY_HTTP_ONLY,
            }
        elif proxy_type == "mtproto":
            type_payload = {
                "@type": "proxyTypeMtproto",
                "secret": self.config.PROXY_SECRET,
            }
        else:
            # app_config validates this, but keep the client defensive when
            # tests or an embedding application provide a custom config.
            raise RuntimeError(f"不支持的代理类型：{proxy_type}")
        return {
            "@type": "proxy",
            "server": self.config.PROXY_SERVER,
            "port": int(self.config.PROXY_PORT),
            "type": type_payload,
        }

    def _configure_proxy(self):
        """Apply the independent proxy setting before authentication."""
        if not self.config.PROXY_ENABLED:
            # A previous run may have enabled a proxy in TDLib's database.
            # Explicitly disable it so the unchecked setting always means a
            # direct connection.
            self.request({"@type": "disableProxy"}, timeout=30)
            self.ui.info("代理未启用，使用直连。")
            return

        proxy_payload = self._configured_proxy()
        proxies_response = self.request({"@type": "getProxies"}, timeout=30)
        existing = None
        for entry in proxies_response.get("proxies", []):
            configured = entry.get("proxy") or {}
            configured_type = (configured.get("type") or {}).get("@type")
            if (
                configured.get("server") == proxy_payload["server"]
                and int(configured.get("port", -1)) == proxy_payload["port"]
                and configured_type == proxy_payload["type"]["@type"]
            ):
                existing = entry
                break

        if existing is not None and isinstance(existing.get("id"), int):
            self.request({
                "@type": "editProxy",
                "proxy_id": existing["id"],
                "proxy": proxy_payload,
                "enable": True,
            }, timeout=30)
        else:
            self.request({
                "@type": "addProxy",
                "proxy": proxy_payload,
                "enable": True,
            }, timeout=30)

        labels = {"socks5": "SOCKS5", "http": "HTTP", "mtproto": "MTProto"}
        self.ui.info(
            f"代理已启用：{labels.get(self.config.PROXY_TYPE, self.config.PROXY_TYPE)} "
            f"{self.config.PROXY_SERVER}:{self.config.PROXY_PORT}"
        )

    def _qr_login_enabled(self) -> bool:
        mode = getattr(getattr(self, "ui", None), "qr_mode", None)
        if mode is None:
            return bool(getattr(self.config, "LOGIN_QR_ENABLED", True))
        if isinstance(mode, str):
            return mode.strip().lower() in {"qr", "true", "1", "yes"}
        return bool(mode)

    def _auth_deadline(self) -> float:
        return time.monotonic() + (300 if self._qr_login_enabled() else 120)

    def _hide_qr(self):
        hide = getattr(getattr(self, "ui", None), "hide_qr", None)
        if callable(hide):
            hide()

    def _request_qr_code(self):
        self.request({"@type": "requestQrCodeAuthentication", "other_user_ids": []}, timeout=20)
        self.ui.info("已生成扫码登录二维码，请使用已登录 Telegram 的设备扫码确认。")

    def login(self):
        try:
            self.request({"@type": "getOption", "name": "version"}, timeout=30)
        except Exception:
            pass

        proxy_configured = False
        auth_deadline = self._auth_deadline()
        qr_waiting = False
        qr_link_shown = ""
        qr_refreshes = 0
        qr_mode_switch_tried = False
        while True:
            self._raise_if_cancelled()
            if self._safe_stop_before_retry():
                raise TDLibCancelled("等待 Telegram 登录时已停止")
            if qr_waiting and not self._qr_login_enabled():
                # The user chose "改用手机号登录" in the QR dialog.
                self._hide_qr()
                qr_waiting = False
                qr_link_shown = ""
                self.ui.info("已切换为手机号登录。")
                if not qr_mode_switch_tried:
                    qr_mode_switch_tried = True
                    phone = self._prompt(
                        "请输入 Telegram 手机号（国际格式，例如 +491234...）："
                    )
                    try:
                        self.request({"@type": "setAuthenticationPhoneNumber", "phone_number": phone})
                    except Exception:
                        # TDLib may still hold the QR confirmation state; wait for
                        # authorizationStateWaitPhoneNumber before submitting.
                        self.ui.warning("等待 Telegram 切换到手机号验证状态，请稍候…")
                    auth_deadline = self._auth_deadline()
                    continue
            remaining = auth_deadline - time.monotonic()
            if remaining <= 0:
                self._hide_qr()
                raise TimeoutError("等待 TDLib 授权状态超时")
            try:
                state = self.auth_queue.get(timeout=min(1, remaining))
            except queue.Empty:
                continue

            state_type = state.get("@type")
            if state_type == "authorizationStateWaitTdlibParameters":
                self.ui.info("正在初始化 TDLib…")
                self.request(build_tdlib_parameters(self.device_model, self.config))
                if not proxy_configured:
                    self._configure_proxy()
                    proxy_configured = True
            elif not proxy_configured:
                # Existing TDLib databases can resume at a later auth state,
                # so configure the network path on the first state we see.
                self._configure_proxy()
                proxy_configured = True

            if state_type == "authorizationStateWaitPhoneNumber":
                if self._qr_login_enabled() and not qr_mode_switch_tried:
                    if qr_waiting:
                        self._hide_qr()
                        qr_waiting = False
                        qr_link_shown = ""
                        qr_refreshes += 1
                        if qr_refreshes <= 3:
                            self.ui.info("二维码已过期，正在自动刷新…")
                            self._request_qr_code()
                            qr_waiting = True
                            auth_deadline = self._auth_deadline()
                            continue
                        self.ui.warning("扫码登录多次过期，已切换为手机号登录。")
                    else:
                        self._request_qr_code()
                        qr_waiting = True
                        qr_refreshes = 0
                        auth_deadline = self._auth_deadline()
                        continue
                else:
                    self._hide_qr()
                    qr_waiting = False
                    qr_link_shown = ""
                qr_mode_switch_tried = False
                phone = self._prompt(
                    "请输入 Telegram 手机号（国际格式，例如 +491234...）："
                )
                self.request({"@type": "setAuthenticationPhoneNumber", "phone_number": phone})
            elif state_type == "authorizationStateWaitCode":
                self._hide_qr()
                qr_waiting = False
                code = self._prompt("请输入 Telegram 登录验证码：")
                self.request({"@type": "checkAuthenticationCode", "code": code})
            elif state_type == "authorizationStateWaitPassword":
                self._hide_qr()
                qr_waiting = False
                password = self._prompt("请输入 Telegram 两步验证密码：", password=True)
                self.request({"@type": "checkAuthenticationPassword", "password": password})
            elif state_type == "authorizationStateWaitEmailAddress":
                self._hide_qr()
                qr_waiting = False
                email = self._prompt("请输入 Telegram 要求的邮箱地址：")
                self.request({"@type": "setAuthenticationEmailAddress", "email_address": email})
            elif state_type == "authorizationStateWaitEmailCode":
                self._hide_qr()
                qr_waiting = False
                code = self._prompt("请输入邮箱验证码：")
                self.request({
                    "@type": "checkAuthenticationEmailCode",
                    "code": {"@type": "emailAddressAuthenticationCode", "code": code},
                })
            elif state_type == "authorizationStateWaitOtherDeviceConfirmation":
                link = str(state.get("link") or "")
                if not qr_waiting:
                    self.ui.warning("请在已经登录 Telegram 的设备确认此次登录：")
                    if link:
                        self.ui.log(link)
                else:
                    self.ui.warning("请使用已登录 Telegram 的设备扫码确认此次登录：")
                    if link and link != qr_link_shown:
                        self.ui.log(link)
                if link and link != qr_link_shown:
                    show = getattr(self.ui, "show_qr", None)
                    if callable(show):
                        show(link)
                qr_link_shown = link
                qr_waiting = True
                qr_refreshes = 0
            elif state_type == "authorizationStateReady":
                self._hide_qr()
                self.ui.success("TDLib 登录成功。")
                return
            elif state_type == "authorizationStateClosed":
                self._hide_qr()
                raise RuntimeError("TDLib 已关闭。")
            # User input time does not consume the next network-state timeout.
            auth_deadline = self._auth_deadline()

    def _prompt(self, text: str, *, password: bool = False) -> str:
        prompt = getattr(self.ui, "prompt", None)
        if callable(prompt):
            value = prompt(text, password=password)
        elif password:
            value = getpass.getpass(text)
        else:
            value = input(text)
        value = str(value)
        if not password:
            value = value.strip()
        if not value:
            self._raise_if_cancelled()
            if self._safe_stop_before_retry():
                raise TDLibCancelled("等待 Telegram 验证时已停止")
        return value

    def _try_get_chat(self, chat_id: int):
        try:
            return self.request({"@type": "getChat", "chat_id": int(chat_id)})
        except TDLibError as exc:
            if exc.code == 400:
                return None
            raise

    def _load_chat_list_until_found(self, chat_id, chat_list, label: str, max_rounds: int = 100):
        self.ui.info(f"正在加载 Telegram {label}，以定位目标群…")
        for index in range(1, max_rounds + 1):
            chat = self._try_get_chat(chat_id)
            if chat is not None:
                self.ui.success(f"已在{label}中找到目标聊天。")
                return chat
            try:
                self.request({
                    "@type": "loadChats",
                    "chat_list": chat_list,
                    "limit": 100,
                }, timeout=60)
            except TDLibError as exc:
                if exc.code == 404:
                    return self._try_get_chat(chat_id)
                raise
            if self.cancel_event.wait(0.05):
                self._raise_if_cancelled()
            chat = self._try_get_chat(chat_id)
            if chat is not None:
                self.ui.success(f"已在{label}中找到目标聊天（第 {index} 批）。")
                return chat
        return None

    def ensure_target_chat(self, chat_id):
        chat = self._try_get_chat(chat_id)
        if chat is not None:
            return chat
        self.ui.info("当前 TDLib 数据库尚未加载目标聊天，开始加载聊天列表。")
        chat = self._load_chat_list_until_found(chat_id, None, "主聊天列表")
        if chat is not None:
            return chat
        chat = self._load_chat_list_until_found(chat_id, {"@type": "chatListArchive"}, "归档聊天列表")
        if chat is not None:
            return chat
        if chat_id <= -1000000000001:
            supergroup_id = -int(chat_id) - 1000000000000
            try:
                return self.request({
                    "@type": "createSupergroupChat",
                    "supergroup_id": supergroup_id,
                    "force": True,
                })
            except TDLibError:
                pass
        raise RuntimeError(
            "找不到目标聊天。请确认登录账号仍在目标群组/频道中，且 config.toml 中的 chat_id 正确。"
        )

    def validate_target(self, *, target=None, media_kinds=(), cancelled=None):
        from .targets import TargetDirectory, TargetRejected

        target = validate_send_target(dict(target) if target is not None else self._target_identity())
        chat_id, topic_id = target["chat_id"], target["forum_topic_id"]
        directory = TargetDirectory(lambda query: self.request_target_info(query, cancelled=cancelled))
        check = directory.check(target, media_kinds, chat=self.ensure_target_chat(chat_id))
        if not check.verified:
            raise TargetRejected("无法确认当前账号的 Telegram 发送权限，请核对账号权限后重新验证任务")
        self.ui.target(check.chat_title, check.topic_name, chat_id, topic_id or None)
        return check

    def set_fast_options(self):
        for name, value in (("use_quick_ack", True), ("online", True)):
            try:
                self.request({
                    "@type": "setOption",
                    "name": name,
                    "value": {"@type": "optionValueBoolean", "value": value},
                })
            except Exception:
                pass

    def wait_for_send_results(self, messages, timeout: int | None = None, *, on_result=None,
                              chat_id=None, on_messages=None, resend_file_references=True):
        from .send_result import map_send_result

        self._raise_if_cancelled()
        timeout = self.config.TDLIB_MESSAGE_SEND_TIMEOUT if timeout is None else timeout
        deadline = time.monotonic() + timeout
        messages = list(messages)
        updates = {}
        last_payload = None
        retried = set()
        resend_rejections = {}
        closed = getattr(self, "closed_event", None)
        while True:
            with self.send_condition:
                receipt_keys = [(chat_id if chat_id is not None else message.get("chat_id"), message.get("id"))
                                for message in messages]
                for key in receipt_keys:
                    update = self.send_events.pop(key, None)
                    if update is not None:
                        updates[key[1]] = update
            result = map_send_result(messages, updates.values())
            payload = result.as_dict()
            for row in payload.get("item_results", []):
                rejection = resend_rejections.get(row["index"])
                if rejection is not None:
                    row["error_code"] = rejection.code
                    row["error"] = str(rejection)
                    row["retry_after"] = max(row["retry_after"], rejection.retry_after or 0)
            failures = []
            for value in (*messages, *updates.values()):
                error = _send_failure_text(value)
                if error:
                    failures.append({"message_id": value.get("old_message_id", value.get("id")), "error": error})
            if failures:
                payload["failed_errors"] = failures
            if on_result is not None and payload != last_payload:
                on_result(payload)
                last_payload = payload

            retryable = [row for row in result.item_results
                         if row["status"] == "failed" and row["can_retry"]
                         and (resend_file_references or not is_file_reference_rejection(
                             row.get("error_code"), row.get("error") or ""))
                         and not row["requires_action"] and row["index"] not in retried]
            can_resend = False
            if result.status.value == FAILED and retryable and chat_id is not None and not self._safe_stop_before_retry():
                try:
                    can_resend = self._wait_for_retry(max(row["retry_after"] for row in retryable)) is not False
                except TDLibCancelled as error:
                    raise SendResultUnknown(str(error), payload) from error
            if can_resend and not self._safe_stop_before_retry():
                order = sorted(retryable, key=lambda row: row["message_id"] or row["old_message_id"])
                originals = {}
                for row in order:
                    index = row["index"]
                    old_id = messages[index]["id"]
                    originals[index] = (messages[index], updates.pop(old_id, None))
                    retried.add(index)
                    # Persist retry intent before calling TDLib: a lost resend
                    # response must never look like a definitely failed file.
                    messages[index] = {"id": row["message_id"] or old_id,
                                       "sending_state": {"@type": "messageSendingStatePending"}}
                retry_payload = map_send_result(messages, updates.values()).as_dict()
                if on_result is not None:
                    on_result(retry_payload)
                try:
                    response = self.request({
                        "@type": "resendMessages", "chat_id": chat_id,
                        "message_ids": [messages[row["index"]]["id"] for row in order],
                        "quote": None, "paid_message_star_count": 0,
                    })
                except Exception as error:
                    if isinstance(error, TDLibError) or getattr(error, "submitted", None) is False:
                        for index, (message, update) in originals.items():
                            messages[index] = message
                            if update is not None:
                                updates[message["id"]] = update
                        if isinstance(error, TDLibError):
                            # Keep the original failed message IDs and preserve
                            # the latest rejection for whole-Album eligibility.
                            resend_rejections.update(dict.fromkeys(originals, error))
                            self.ui.warning(f"重发失败：{error}")
                            continue
                        retry_payload = map_send_result(messages, updates.values()).as_dict()
                    raise SendResultUnknown(f"重发结果未确认：{error}", retry_payload) from error
                resent = response.get("messages", [])
                if len(resent) != len(order):
                    raise SendResultUnknown("Telegram 返回的重发消息数量不完整", retry_payload)
                for row, message in zip(order, resent):
                    index = row["index"]
                    if message is None:
                        original, update = originals[index]
                        messages[index] = original
                        if update is not None:
                            updates[original["id"]] = update
                    else:
                        messages[index] = message
                if on_messages is not None:
                    on_messages(messages)
                deadline = time.monotonic() + timeout
                continue

            if not result.pending_ids:
                if result.status.value == UNKNOWN:
                    raise SendResultUnknown("Telegram 返回的消息确认不完整", payload)
                return payload
            if self.cancel_event.is_set():
                # Updates already dispatched by TDLib may arrive just after the
                # stop request. Give them a short grace window before declaring
                # the delivery unknown and blocking the queue for manual review.
                settle_deadline = time.monotonic() + 1.5
                while settle_deadline > time.monotonic():
                    with self.send_condition:
                        for key in receipt_keys:
                            update = self.send_events.pop(key, None)
                            if update is not None:
                                updates[key[1]] = update
                    result = map_send_result(messages, updates.values())
                    if not result.pending_ids:
                        payload = result.as_dict()
                        if on_result is not None:
                            on_result(payload)
                        return payload
                    self.send_condition.wait(0.1)
                raise SendResultUnknown("上传在 Telegram 状态确认前被取消", payload)
            with self.send_condition:
                # A confirmation can arrive while the result callback writes
                # the journal. Consume queued updates before waiting again.
                if any(key in self.send_events for key in receipt_keys):
                    continue
                if closed is not None and closed.is_set():
                    raise SendResultUnknown("Telegram 会话在发送确认前关闭", payload)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SendResultUnknown("等待 Telegram 确认发送成功超时", payload)
                self.send_condition.wait(min(1, remaining))

    @staticmethod
    def _item_source(item):
        """Get the original local source path from a media item when present."""

        if isinstance(item, dict):
            value = item.get("path")
        else:
            value = item
        return Path(value) if value else None

    def _diagnose_upload_failure(self, contents, items, exc) -> None:
        """Persist source-file health details for otherwise opaque TDLib errors."""

        records = []
        for index, item in enumerate(items or [], 1):
            path = self._item_source(item)
            if path is None:
                records.append(f"媒体 {index}: 未提供本地源路径")
                continue
            snapshot = snapshot_file(path)
            if snapshot is None:
                records.append(f"媒体 {index}: 源文件不存在或不可 stat · {path}")
                continue
            try:
                probe_readable(path, snapshot=snapshot, probe_bytes=4096)
                state = "源文件可读取"
            except Exception as probe_error:
                state = f"源文件读取失败：{type(probe_error).__name__}: {probe_error}"
            # Keep this comparison defensive for legacy callers that pass
            # tuples/Path objects instead of scanner item dictionaries.
            if isinstance(item, dict):
                expected_size = item.get("scan_size")
                expected_mtime_ns = item.get("scan_mtime_ns")
                if expected_size is not None and expected_mtime_ns is not None and (
                    int(expected_size), int(expected_mtime_ns)
                ) != snapshot.as_tuple():
                    state += "；相对扫描快照已发生变化"
            records.append(
                f"媒体 {index}: {state} · {path}"
                f" (size={snapshot.size}, mtime_ns={snapshot.mtime_ns}, id={stable_path(path)})"
            )
        detail = "\n".join(records) or "未提供媒体列表，无法检查本地源文件"
        payload_rows = self._payload_diagnostic_lines(contents, items)
        payload_detail = "\n".join(payload_rows) or "<无媒体 payload>"
        request_type = getattr(self, "_active_request_type", None)
        if not request_type:
            request_type = "sendMessage" if len(contents or []) == 1 else "sendMessageAlbum"
        message = (
            f"TDLib 上传失败源诊断：{type(exc).__name__}: {exc}\n"
            f"request_type={request_type}\n"
            f"{detail}\n"
            "TDLib payload:\n"
            f"{payload_detail}"
        )
        write_app_log("ERROR", message, source="upload")
        warning = getattr(self.ui, "warning", None)
        if callable(warning):
            try:
                warning("TDLib 上传失败，已记录源文件诊断；请查看运行日志。")
            except Exception:
                pass

    def refresh_account_limits(self) -> tuple[bool | None, int | None]:
        """Read account Premium and caption limits from the active TDLib."""

        premium = None
        caption_limit = None
        try:
            value = self.request({"@type": "getOption", "name": "is_premium"}, timeout=30)
            if isinstance(value, dict) and value.get("@type") == "optionValueBoolean":
                raw = value.get("value")
                if isinstance(raw, bool):
                    premium = raw
        except Exception:
            pass  # Keep the option unknown if TDLib cannot read it.
        for option_name in ("message_caption_length_max", "message_caption_length_maximum"):
            try:
                value = self.request({"@type": "getOption", "name": option_name}, timeout=30)
            except Exception:
                continue
            if not isinstance(value, dict) or value.get("@type") != "optionValueInteger":
                continue
            try:
                limit = int(value.get("value"))
            except (TypeError, ValueError, OverflowError):
                continue
            if limit > 0:
                caption_limit = limit
                break
        self.is_premium, self.caption_length_limit = premium, caption_limit
        return premium, caption_limit

    def _safe_diagnose_upload_failure(self, contents, items, exc) -> None:
        """Never let diagnostics hide the original upload exception."""

        try:
            self._diagnose_upload_failure(contents, items, exc)
        except Exception as diagnostic_error:
            write_exception(
                "TDLib 上传失败源诊断自身失败",
                diagnostic_error,
                source="upload",
            )

    def send_contents(
        self,
        contents,
        progress=None,
        items=None,
        *,
        album_key: str | None = None,
        kind: str | None = None,
        journal_items=None,
        target=None,
        on_submitted=None,
        on_delivery=None,
        prepared_media=None,
        retry_rate_limit=True,
    ):
        attempted = False
        work_lock = getattr(self, "_upload_work_lock", None)

        def request_started():
            nonlocal attempted
            if work_lock is not None:
                with work_lock:
                    if self._upload_work_cancelled.is_set():
                        error = TDLibCancelled("上传任务已立即停止")
                        error.submitted = False
                        raise error
                    self._message_send_active = True
            attempted = True

        try:
            return self._send_contents(
                contents, progress=progress, items=items, album_key=album_key,
                kind=kind, journal_items=journal_items, target=target,
                on_submitted=on_submitted, on_delivery=on_delivery,
                prepared_media=prepared_media, _request_started=request_started,
                retry_rate_limit=retry_rate_limit,
            )
        except Exception as error:
            if not hasattr(error, "submitted"):
                error.submitted = attempted
            raise
        finally:
            if attempted and work_lock is not None:
                with work_lock:
                    self._message_send_active = False

    def send_text_message(self, content, *, target=None, timeout=None) -> int:
        """Send one prepared ``inputMessageText`` and confirm its delivery.

        Returns the confirmed message id.  A definite refusal raises
        :class:`SendRequestRejected`; an ambiguous outcome raises
        :class:`SendResultUnknown` so callers never retry blindly.
        """
        from .send_result import SendRequestRejected

        validate_message_text_content(content)
        send_target = validate_send_target(dict(target) if target is not None else self._target_identity())
        send_topic = None if send_target["target_mode"] == "channel" else {
            "@type": "messageTopicForum", "forum_topic_id": send_target["forum_topic_id"]}
        self._raise_if_cancelled()
        try:
            message = self.request({
                "@type": "sendMessage",
                "chat_id": int(send_target["chat_id"]),
                "topic_id": send_topic,
                "reply_to": None,
                "options": None,
                "reply_markup": None,
                "input_message_content": content,
            })
        except TDLibError as exc:
            detail = str(exc.message).lower()
            if any(marker in detail for marker in (
                "chat_write_forbidden", "not enough rights", "rights_required",
                "have no rights", "can't send", "can't write", "forbidden", "permission",
            )):
                raise SendRequestRejected(
                    exc.code, "当前账号没有在该频道、超级群或话题发送消息的权限。", None
                ) from exc
            if exc.code == 400 and "topic" in detail:
                raise SendRequestRejected(
                    exc.code, "目标话题不存在或已关闭，请重新选择发送目标。", None
                ) from exc
            if exc.code in {400, 404}:
                raise SendRequestRejected(
                    exc.code, "找不到目标聊天，请确认当前账号仍在该频道或超级群中。", None
                ) from exc
            raise
        message_id = message.get("id") if isinstance(message, dict) else None
        if type(message_id) is not int or message_id <= 0:
            raise SendResultUnknown("Telegram 未返回消息编号，发送结果未知。", {
                "succeeded": [], "failed": [], "pending": [],
            })
        try:
            result = call_supported(
                self.wait_for_send_results, ([message],),
                chat_id=int(send_target["chat_id"]), timeout=timeout,
            )
        except SendResultUnknown as exc:
            error = SendResultUnknown(
                f"消息 {message_id} 的发送结果未确认，请先到目标聊天核对，避免重复发送。", exc.result,
            )
            error.message_id = message_id
            raise error from exc
        if not isinstance(result, dict):
            result = {"succeeded": list(result or ()), "failed": [], "pending": []}
        succeeded = [
            value for value in (result.get("succeeded") or ())
            if type(value) is int and value > 0
        ]
        if result.get("status", CONFIRMED) == CONFIRMED and len(succeeded) == 1:
            # TDLib confirms a single message with the server message id in
            # updateMessageSendSucceeded; that id differs from the temporary
            # id returned by sendMessage.  Return the confirmed id so callers
            # build links from the real message.
            return succeeded[0]
        detail = _send_failure_summary(result)
        error = SendResultUnknown(
            f"消息 {message_id} 的发送结果未确认" + (f"：{detail}" if detail else "")
            + "。请先到目标聊天核对，避免重复发送。",
            result,
        )
        error.message_id = message_id
        raise error

    @staticmethod
    def _infer_upload_kind(contents) -> str:
        kinds = set()
        for content in contents or []:
            content_type = str((content or {}).get("@type", ""))
            if "Photo" in content_type:
                kinds.add("image")
            elif "Video" in content_type:
                kinds.add("video")
        if len(kinds) == 1:
            return next(iter(kinds))
        if len(kinds) > 1:
            return "mixed"
        return "unknown"

    def _validate_caption_length(self, contents) -> None:
        """Reject an over-limit user caption before preparing a journal.

        Uploaders normally build captions with the same limit, but keeping
        this guard in the shared sender protects direct integrations and
        ensures a user-authored caption can never be silently truncated or
        turn into an UNKNOWN send attempt.
        """

        raw_limit = getattr(self, "caption_length_limit", None)
        try:
            limit = int(raw_limit) if raw_limit is not None else 0
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            return
        for content in contents or []:
            caption = (content or {}).get("caption")
            if not isinstance(caption, dict):
                continue
            text = caption.get("text", "")
            if text is None:
                continue
            if len(str(text)) > limit:
                raise ValueError(
                    f"标题超过 Telegram Caption 限制（{len(str(text))}/{limit} 字符）"
                )

    @staticmethod
    def _iter_local_input_paths(value):
        """Yield every ``inputFileLocal`` path contained in a TDLib payload."""

        if isinstance(value, dict):
            if value.get("@type") == "inputFileLocal":
                yield value.get("path")
                return
            for nested in value.values():
                yield from TDJsonClient._iter_local_input_paths(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                yield from TDJsonClient._iter_local_input_paths(nested)

    def _validate_local_input_paths(self, contents) -> None:
        """Fail before a TDLib request when a generated local input vanished.

        A staging or compression artifact can disappear between content
        construction and request dispatch.  Checking the exact recursive
        ``inputFileLocal`` paths here avoids submitting an Album that TDLib
        cannot read and keeps the in-flight journal clean.
        """

        missing = []
        for raw_path in self._iter_local_input_paths(contents):
            if not raw_path:
                missing.append("<empty path>")
                continue
            try:
                exists = Path(raw_path).is_file()
            except (OSError, TypeError, ValueError):
                exists = False
            if not exists:
                missing.append(str(raw_path))
        if missing:
            preview = ", ".join(missing[:5])
            if len(missing) > 5:
                preview += f" …（另有 {len(missing) - 5} 个）"
            raise FileNotFoundError(
                f"TDLib 本地输入文件不存在或不可读取：{preview}"
            )

    @staticmethod
    def _input_file_diagnostic(value):
        """Return a compact InputFile diagnostic without exposing credentials."""

        if not isinstance(value, dict):
            return repr(value)
        file_type = value.get("@type")
        if file_type == "inputFileLocal":
            raw_path = value.get("path")
            try:
                path = Path(raw_path) if raw_path else None
                exists = bool(path and path.is_file())
                size = path.stat().st_size if exists else None
            except (OSError, TypeError, ValueError):
                exists, size = False, None
            return (
                f"type=inputFileLocal path={raw_path!s} "
                f"exists={exists} size={size}"
            )
        if file_type in {"inputFileId", "inputFileRemote"}:
            return f"type={file_type} id={value.get('id')!r}"
        if file_type == "inputFileGenerated":
            return (
                "type=inputFileGenerated "
                f"original_path={value.get('original_path')!r} "
                f"conversion={value.get('conversion')!r}"
            )
        return f"type={file_type!r} value={_safe_payload_summary(value)!r}"

    def _payload_diagnostic_lines(self, contents, items=None) -> list[str]:
        """Describe every media content for opaque TDLib request failures."""

        rows = []
        for index, content in enumerate(contents or [], 1):
            item = (
                items[index - 1]
                if isinstance(items, (list, tuple)) and index <= len(items)
                else None
            )
            source = item.get("path") if isinstance(item, dict) else item
            content_type = content.get("@type") if isinstance(content, dict) else None
            media_field = "photo" if content_type == "inputMessagePhoto" else "video"
            media = content.get(media_field) if isinstance(content, dict) else None
            fields = media if isinstance(media, dict) else {}
            line = (
                f"[{index}] source={source!s} content={content_type!s} "
                f"{media_field}={self._input_file_diagnostic(fields.get(media_field))}"
            )
            if fields:
                thumbnail = fields.get("thumbnail")
                if thumbnail is None:
                    line += " thumbnail=None"
                elif isinstance(thumbnail, dict):
                    line += (
                        " thumbnail="
                        f"type={thumbnail.get('@type')!s} "
                        f"file={self._input_file_diagnostic(thumbnail.get('thumbnail'))}"
                    )
                else:
                    line += f" thumbnail={thumbnail!r}"
                if content_type == "inputMessageVideo":
                    cover = fields.get("cover")
                    line += (
                        " cover="
                        f"{self._input_file_diagnostic(cover) if cover is not None else 'None'}"
                    )
            rows.append(line)
        return rows

    def _target_identity(self) -> dict:
        """Capture the effective Telegram destination for journal scoping."""

        return normalize_target({
            "target_mode": getattr(self.config, "TARGET_MODE", "forum_topic"),
            "chat_id": getattr(self.config, "CHAT_ID", 0),
            "forum_topic_id": getattr(self.config, "FORUM_TOPIC_ID", 0),
            "channel_chat_id": getattr(self.config, "CHANNEL_CHAT_ID", 0),
        })

    def _validate_outgoing_media(self, contents, items, prepared_media):
        self._validate_caption_length(contents)
        # Validate the complete InputMessageContent shape before PREPARED is
        # persisted.  Path validation remains separate so a disappearing
        # temporary artifact keeps its actionable FileNotFoundError class.
        try:
            validate_input_message_contents(contents, items=items)
            self._validate_local_input_paths(contents)
            if prepared_media is not None:
                prepared_media.validate()
        except Exception as exc:
            self._safe_diagnose_upload_failure(contents, items, exc)
            raise
        main_files = (content["photo"]["photo"] if content["@type"] == "inputMessagePhoto"
                      else content["video"]["video"] for content in contents)
        return any(file["@type"] == "inputFileId" for file in main_files)

    def _send_contents(
        self,
        contents,
        progress=None,
        items=None,
        *,
        album_key=None,
        kind=None,
        journal_items=None,
        target=None,
        on_submitted=None,
        on_delivery=None,
        prepared_media=None,
        _request_started=None,
        retry_rate_limit=True,
    ):
        """Send media and persist PREPARED/SUBMITTED/UNKNOWN transitions."""
        journal = getattr(self, "inflight_journal", None)
        selected_kind = kind or self._infer_upload_kind(contents)
        journal_active = bool(album_key and journal is not None)
        send_target = validate_send_target(dict(target) if target is not None else self._target_identity())
        send_topic = None if send_target["target_mode"] == "channel" else {
            "@type": "messageTopicForum", "forum_topic_id": send_target["forum_topic_id"]}
        journal_target = send_target if journal_active else None
        submitted = False
        journal_terminal = False
        self._active_request_type = (
            "sendMessage"
            if isinstance(contents, (list, tuple)) and len(contents) == 1
            else "sendMessageAlbum"
        )
        if journal_active:
            unresolved = journal.unresolved(selected_kind, album_key, target=journal_target)
            if unresolved is not None:
                message = (
                    "发送状态未知，为避免重复未自动重试："
                    f"{selected_kind} Album {album_key}。请在 Telegram 中确认后再手动处理。"
                )
                warning = getattr(self.ui, "warning", None)
                if callable(warning):
                    warning(message)
                raise UploadUnknownError(message)
        has_file_ids = self._validate_outgoing_media(contents, items, prepared_media)
        if journal_active:
            journal.prepare(
                selected_kind,
                album_key,
                items if journal_items is None else journal_items,
                target=journal_target,
            )
        def submit(query):
            try:
                if retry_rate_limit:
                    return self.request(query)
                return call_supported(self.request, (query,), retry_rate_limit=False)
            except TDLibError as error:
                if not error.response_received:
                    raise
                # Classify the direct send response only. An error during
                # message reconciliation cannot establish non-submission.
                raise SendRequestRejected(error.code, str(error), error.retry_after) from error

        try:
            if prepared_media is not None:
                prepared_media.validate()
            if _request_started is not None:
                _request_started()
            submitted = True
            if len(contents) == 1:
                message = submit({
                    "@type": "sendMessage",
                    "chat_id": int(send_target["chat_id"]),
                    "topic_id": send_topic,
                    "reply_to": None,
                    "options": None,
                    "reply_markup": None,
                    "input_message_content": contents[0],
                })
                messages = [message]
            else:
                response = submit({
                    "@type": "sendMessageAlbum",
                    "chat_id": int(send_target["chat_id"]),
                    "topic_id": send_topic,
                    "reply_to": None,
                    "options": None,
                    "input_message_contents": contents,
                })
                messages = response.get("messages", [])
            # The request has reached TDLib even when one item is already in
            # a failed sending state. Record the whole message set so a mixed
            # success/failure outcome can never be mistaken for a clean retry.
            if journal_active:
                journal.submitted(
                    selected_kind,
                    album_key,
                    [message.get("id") for message in messages],
                    target=journal_target,
                )
            if on_submitted is not None:
                on_submitted([message.get("id") for message in messages])
            if len(messages) != len(contents):
                raise SendResultUnknown(
                    f"TDLib 返回消息数量异常：{len(messages)}/{len(contents)}",
                    result={"succeeded": [], "failed": [],
                            "pending": [message.get("id") for message in messages]},
                )
            if progress is not None and items is not None:
                progress.register_messages(messages, items)
            def persist_delivery(value):
                if journal_active:
                    # Still inside the UNRESOLVED protection set, so a crash can
                    # never cause a blind duplicate send, but an in-flight
                    # attempt is not yet an "unknown / do not auto retry" result.
                    journal.update(
                        selected_kind, album_key, SUBMITTED,
                        message_ids=value.get("message_ids"),
                        succeeded_ids=value.get("succeeded", []),
                        failed_ids=value.get("failed", []),
                        pending_ids=value.get("pending", []),
                        item_results=value.get("item_results"), target=journal_target,
                    )
                if on_delivery is not None:
                    on_delivery(value)

            result = call_supported(
                self.wait_for_send_results, (messages,), on_result=persist_delivery,
                chat_id=send_target["chat_id"],
                on_messages=(lambda values: progress.register_messages(values, items))
                            if progress is not None and items is not None else None,
                resend_file_references=not has_file_ids,
            )
            if not isinstance(result, dict):
                result = {"succeeded": list(result or []), "failed": [], "pending": []}
            succeeded = list(result.get("succeeded", []))
            failed = list(result.get("failed", []))
            pending = list(result.get("pending", []))
            # A custom waiter can bypass the native result mapper.
            def complete_ids(ids):
                return (
                    len(ids) == len(messages)
                    and all(type(value) is int and value != 0 for value in ids)
                    and len(set(ids)) == len(messages)
                )

            valid_confirmation = result.get("status", CONFIRMED) == CONFIRMED and complete_ids(succeeded)
            if failed or pending or not valid_confirmation:
                failure_detail = _send_failure_summary(result)
                all_failed = (
                    result.get("status") == FAILED and not succeeded and not pending and complete_ids(failed)
                )
                if journal_active:
                    status = FAILED if all_failed else UNKNOWN
                    journal_error = (
                        "Album 内消息全部失败"
                        if status == FAILED
                        else "Album 内消息结果不完整"
                    )
                    if failure_detail:
                        journal_error += f"：{failure_detail}"
                    journal.update(
                        selected_kind,
                        album_key,
                        status,
                        message_ids=result.get("message_ids", succeeded + failed + pending),
                        succeeded_ids=succeeded,
                        failed_ids=failed,
                        pending_ids=pending,
                        item_results=result.get("item_results"),
                        error=journal_error,
                        target=journal_target,
                    )
                    journal_terminal = True
                if all_failed:
                    message = "Album 内消息全部发送失败"
                    if failure_detail:
                        message += f"：{failure_detail}"
                    raise SendResultFailed(message, result)
                raise SendResultUnknown(
                    "Album 仅部分消息确认，已标记 UNKNOWN，暂不自动重试。", result
                )
            if journal_active:
                journal.update(
                    selected_kind,
                    album_key,
                    CONFIRMED,
                    message_ids=succeeded,
                    succeeded_ids=succeeded,
                    item_results=result.get("item_results"),
                    target=journal_target,
                )
                journal_terminal = True
            return succeeded
        except SendResultUnknown as exc:
            if journal_active and not journal_terminal:
                delivery = exc.result if isinstance(exc.result, dict) else {}
                journal.update(
                    selected_kind,
                    album_key,
                    UNKNOWN,
                    message_ids=(delivery.get("succeeded", []) + delivery.get("failed", []) + delivery.get("pending", [])),
                    succeeded_ids=delivery.get("succeeded", []),
                    failed_ids=delivery.get("failed", []),
                    pending_ids=delivery.get("pending", []),
                    item_results=delivery.get("item_results"),
                    error=str(exc),
                    target=journal_target,
                )
            self._safe_diagnose_upload_failure(contents, items, exc)
            raise
        except SendRequestRejected as exc:
            if journal_active:
                journal.update(selected_kind, album_key, FAILED, error=str(exc),
                               request_rejection=exc.as_dict(), target=journal_target)
            self._safe_diagnose_upload_failure(contents, items, exc.__cause__)
            error_text = str(exc).lower()
            forbidden = any(
                marker in error_text
                for marker in (
                    "permission",
                    "forbidden",
                    "write_forbidden",
                    "not enough rights",
                    "rights_required",
                )
            )
            if getattr(self.config, "TARGET_MODE", "forum_topic") == "channel" and forbidden:
                raise SendRequestRejected(
                    exc.error_code, "当前账号没有在该频道发布内容的权限。", None
                ) from exc
            raise
        except (TimeoutError, TDLibCancelled, TDLibSessionClosed) as exc:
            if journal_active:
                # A request that was submitted but never fully observed is
                # always UNKNOWN, including cancellation after submission.
                if getattr(exc, "submitted", None) is False:
                    journal.failed(selected_kind, album_key, str(exc), target=journal_target)
                else:
                    journal.unknown(selected_kind, album_key, str(exc), target=journal_target)
            self._safe_diagnose_upload_failure(contents, items, exc)
            raise
        except Exception as exc:
            if journal_active:
                if journal_terminal:
                    pass
                elif submitted:
                    journal.unknown(selected_kind, album_key, str(exc), target=journal_target)
                else:
                    journal.failed(selected_kind, album_key, str(exc), target=journal_target)
            self._safe_diagnose_upload_failure(contents, items, exc)
            raise

    def close(self, timeout: float = 30.0):
        """Keep receiving until TDLib has flushed and closed its databases."""
        self._send_close_now()
        if not self.closed_event.wait(max(0.0, float(timeout))):
            # The receiver remains alive so a delayed Closed can still arrive.
            # Surface this failure instead of permitting silent teardown.
            raise TimeoutError("TDLib 尚未确认关闭数据库，请等待后再退出或重试。")
        self.stop_event.set()
        with self.send_condition:
            self.send_condition.notify_all()
        if self.receiver_thread.is_alive():
            self.receiver_thread.join(timeout=3)
