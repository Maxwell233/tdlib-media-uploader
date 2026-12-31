"""Qt event bridges used by the migration-period GUI workers."""

from __future__ import annotations

from ..i18n import tr

import threading
from typing import Callable

from ..core.logging import write_app_log
from PySide6.QtCore import QObject, Signal


class AuthBridge(QObject):
    """Bridge authentication prompts from a worker thread to the GUI."""

    requested = Signal(str, bool)
    qr_changed = Signal(str)
    phone_requested = Signal()
    supports_qr = False

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._event: threading.Event | None = None
        self._value = ""

    def ask(self, prompt: str, password: bool = False, *, stopped=None) -> str:
        event = threading.Event()
        with self._lock:
            if stopped is not None and stopped.is_set():
                return ""
            self._event = event
            self._value = ""
        if self.supports_qr and prompt == "__login_method__":
            self.phone_requested.emit()
        else:
            self.requested.emit(prompt, password)
        event.wait(3600)
        with self._lock:
            value = self._value
            self._event = None
        return value

    def answer(self, value: str):
        with self._lock:
            self._value = value
            event = self._event
        if event is not None:
            event.set()


class GuiConsoleUI(QObject):
    """Translate backend callbacks into Qt signals without importing pages."""

    message_added = Signal(str, str)
    progress_changed = Signal(object)
    album_changed = Signal(object)
    album_attempt_changed = Signal(object)
    album_settled_changed = Signal(object)
    preliminary_progress_changed = Signal(object)
    target_changed = Signal(object)
    rate_limit_changed = Signal(int)

    def __init__(
        self,
        auth_bridge: AuthBridge,
        kind: str = "",
        *,
        target_mode_provider: Callable[[], str] | None = None,
    ):
        super().__init__()
        self.auth_bridge = auth_bridge
        self.kind = kind
        self.target_mode_provider = target_mode_provider
        self._client = None
        self._client_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._stop_after_current = threading.Event()

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested.is_set()

    @property
    def cancel_event(self):
        """Expose the shared event to scan/media helpers."""

        return self._stop_requested

    @property
    def stop_after_current_event(self):
        """Expose the cooperative stop marker to the V2 upload engine."""

        return self._stop_after_current

    @property
    def safe_stop_requested(self) -> bool:
        return self._stop_after_current.is_set()

    def register_client(self, client):
        with self._client_lock:
            self._client = client
            if self._stop_requested.is_set():
                self._cancel_client(client)

    def unregister_client(self, client):
        with self._client_lock:
            if self._client is client:
                self._client = None

    @staticmethod
    def _cancel_client(client):
        stop = getattr(client, "cancel_upload_work", None)
        if stop is None:
            stop = client.cancel
        stop()

    def request_safe_stop(self):
        """Finish the current Album, then stop at the next Album boundary."""

        self._stop_after_current.set()
        self.auth_bridge.answer("")

    def request_immediate_stop(self):
        """Abort the current transport and preserve an ambiguous send."""

        self._stop_requested.set()
        self._stop_after_current.set()
        self.auth_bridge.answer("")
        with self._client_lock:
            if self._client is not None:
                self._cancel_client(self._client)

    def prompt(self, text: str, *, password: bool = False) -> str:
        value = self.auth_bridge.ask(text, password, stopped=self._stop_after_current)
        if not value and not self.safe_stop_requested and not self.stop_requested:
            self.request_immediate_stop()
        return value

    def _message(self, level: str, text):
        message = str(text)
        level_name = {
            "log": "INFO",
            "info": "INFO",
            "success": "INFO",
            "warning": "WARNING",
            "error": "ERROR",
        }.get(level, "INFO")
        write_app_log(level_name, message, source=f"gui/{self.kind or 'app'}")
        self.message_added.emit(level, message)

    def log(self, text=""):
        self._message("log", text)

    def info(self, text):
        self._message("info", text)

    def success(self, text):
        self._message("success", text)

    def warning(self, text):
        self._message("warning", text)

    def error(self, text):
        self._message("error", text)

    def target(self, chat_title, topic_name, chat_id, topic_id):
        target_mode = "forum_topic"
        if self.target_mode_provider is not None:
            try:
                target_mode = str(self.target_mode_provider() or target_mode)
            except Exception:
                pass
        payload = {
            "kind": self.kind,
            "target_mode": target_mode,
            "chat_title": chat_title or tr("(未命名)"),
            "topic_name": topic_name or "",
            "chat_id": chat_id,
            "topic_id": topic_id,
        }
        self.target_changed.emit(payload)
        suffix = f" / {payload['topic_name']}" if payload["topic_name"] else tr("（频道）")
        self._message("success", tr('Telegram 目标：{0}{1}').format(payload['chat_title'], suffix))

    def album(self, *, kind, title, subtitle="", rows=None, album_key: str = ""):
        self.album_changed.emit({
            "kind": kind,
            "title": title,
            "subtitle": subtitle,
            "rows": list(rows or []),
            "album_key": album_key,
        })

    def album_attempt(self, event):
        self.album_attempt_changed.emit(event)

    def album_settled(self, event):
        self.album_settled_changed.emit(event)

    def progress(self, **kwargs):
        self.progress_changed.emit(dict(kwargs))

    def rate_limit(self, seconds: int):
        self.rate_limit_changed.emit(seconds)

    def preliminary_progress(self, event):
        self.preliminary_progress_changed.emit(event)

    def finish(self):
        return None


__all__ = ["AuthBridge", "GuiConsoleUI"]
