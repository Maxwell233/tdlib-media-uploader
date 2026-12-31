# -*- coding: utf-8 -*-
"""Active Telegram login status monitoring and interactive re-login support.

The legacy GUI only observed passive connection updates, so an authorization
conflict (``406 AUTH_KEY_DUPLICATED``) or a stalled difference sync left the UI
stuck on "正在同步 Telegram" with no way to recover.  This monitor periodically
verifies authorization with ``getAuthorizationState`` / ``getMe``, resolves the
account profile and avatar, and offers a one-click re-login path that resets the
local TDLib authorization database (keeping a backup) before prompting again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import queue
import shutil
import threading
import time

from PySide6.QtCore import QThread, Signal

from ..config.paths import DATA_DIR
from ..core.logging import write_app_log
from ..telegram.tdlib_common import TDJsonClient, TDLibCancelled, TDLibError
from .target_lookup import has_telegram_credentials

_DEVICE_MODEL = "TDLib Login Status"
_CONFLICT_MARKERS = ("AUTH_KEY_DUPLICATED", "AUTH_KEY_INVALID", "AUTH_KEY_UNREGISTERED")
_UPDATING_STALL_SECONDS = 20.0


@dataclass
class LoginStatus:
    """Snapshot rendered in the bottom-left account card."""

    state: str = "disconnected"  # ready|authorization_required|conflict|error|connecting|unconfigured|disconnected
    label: str = "Telegram 未连接"
    tone: str = "neutral"  # success|warning|danger|neutral
    connected: bool = False
    needs_login: bool = False
    needs_relogin: bool = False
    user_id: int | None = None
    display_name: str = ""
    username: str = ""
    first_name: str = ""
    last_name: str = ""
    avatar_path: str = ""
    detail: str = ""
    auth_state: str = ""
    connection_state: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def tooltip(self) -> str:
        lines = []
        if self.display_name:
            lines.append(f"昵称：{self.display_name}")
        if self.user_id:
            lines.append(f"ID：{self.user_id}")
        if self.username:
            lines.append(f"用户名：@{self.username}")
        lines.append(f"登录状态：{self.label}")
        if self.detail:
            lines.append(self.detail)
        if self.needs_relogin:
            lines.append("点击「重新登录」可清除本地授权并重新验证手机号。")
        elif self.needs_login:
            lines.append("点击「登录 Telegram」开始验证。")
        return "\n".join(lines)


def _is_auth_conflict(error: BaseException) -> bool:
    text = str(error)
    code = getattr(error, "code", None)
    if code == 406 and any(marker in text for marker in _CONFLICT_MARKERS):
        return True
    return any(marker in text for marker in _CONFLICT_MARKERS)


def _load_avatar(client, user_id: int) -> str:
    """Download the small profile photo once and cache it under ``data/cache``."""
    try:
        user = client.request({"@type": "getUser", "user_id": user_id}, timeout=10)
        photo = (user.get("profile_photo") or {}) if isinstance(user, dict) else {}
        small = photo.get("small") or {}
        file_id = small.get("id")
        if not file_id:
            return ""
        cache_dir = Path(DATA_DIR) / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f"avatar_{user_id}_{file_id}.jpg"
        if target.is_file() and target.stat().st_size > 0:
            return str(target)
        try:
            response = client.request({
                "@type": "downloadFile",
                "file_id": file_id,
                "priority": 1,
                "offset": 0,
                "limit": 0,
                "synchronous": True,
            }, timeout=20)
        except (TDLibError, TypeError):
            response = client.request({
                "@type": "downloadFile",
                "file_id": file_id,
                "priority": 1,
                "offset": 0,
                "limit": 0,
            }, timeout=10)
        local_path = (response.get("local") or {}).get("path") if isinstance(response, dict) else ""
        if local_path and Path(local_path).is_file():
            shutil.copyfile(local_path, target)
            return str(target)
    except Exception:
        # Avatar is decorative; never block login or status reporting on it.
        return ""
    return ""


def _status_from_account(info: dict, *, state: str, label: str, tone: str,
                         connected: bool, connection_state: str, avatar_path: str = "") -> LoginStatus:
    return LoginStatus(
        state=state,
        label=label,
        tone=tone,
        connected=connected,
        user_id=info.get("id"),
        display_name=info.get("display_name", ""),
        username=info.get("username", ""),
        first_name=info.get("first_name", ""),
        last_name=info.get("last_name", ""),
        avatar_path=avatar_path,
        connection_state=connection_state,
        auth_state="authorizationStateReady",
    )


class LoginStatusMonitor(QThread):
    """Background poller that keeps the account card accurate and recoverable."""

    status_changed = Signal(object)

    def __init__(self, session, ui, config_provider, *, parent=None):
        super().__init__(parent)
        self.setObjectName("loginStatusMonitor")
        self._session = session
        self._ui = ui
        self._config_provider = config_provider
        self._commands: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._login_cancelled = False
        self._updating_since: float | None = None
        self._last_status: LoginStatus | None = None
        self._last_profile: dict = {}

    def request_poll(self):
        self._commands.put("poll")

    def request_relogin(self):
        self._login_cancelled = False
        self._updating_since = None
        reset = getattr(self._ui, "reset_stop", None)
        if callable(reset):
            reset()
        self._commands.put("relogin")

    def allow_login(self):
        """Explicit user request to show the login prompts again."""
        self._login_cancelled = False
        reset = getattr(self._ui, "reset_stop", None)
        if callable(reset):
            reset()
        self._commands.put("poll")

    def stop_monitor(self):
        self._stop.set()
        self._ui.request_safe_stop()
        self._commands.put("stop")

    def _emit(self, status: LoginStatus):
        # Keep the last known profile visible while reporting auth problems so
        # the user always knows which account needs re-authentication.
        if self._last_profile and status.state in {"conflict", "error", "connecting"}:
            for key in (
                "user_id", "display_name", "username", "first_name", "last_name", "avatar_path"
            ):
                if not getattr(status, key):
                    setattr(status, key, self._last_profile.get(key, ""))
        if self._last_status is not None and self._last_status == status:
            return
        self._last_status = status
        self.status_changed.emit(status)

    def run(self):
        while not self._stop.is_set():
            try:
                command = self._commands.get(timeout=2.0)
            except queue.Empty:
                command = "poll"
            if command == "stop":
                break
            if self._stop.is_set():
                break
            try:
                if command == "relogin":
                    self._perform_relogin()
                self._check_status()
            except Exception as exc:
                write_app_log("WARNING", f"登录状态检查异常：{type(exc).__name__}: {exc}", source="login-status")
                self._emit(LoginStatus(
                    state="error",
                    label="登录状态检查失败",
                    tone="warning",
                    needs_relogin=True,
                    detail=f"{type(exc).__name__}: {exc}",
                ))
            # Debounce rapid state callbacks without busy looping.
            self.msleep(400)

    # -- status inspection -------------------------------------------
    def _check_status(self):
        config = self._config_provider()
        if not has_telegram_credentials(config):
            self._emit(LoginStatus(
                state="unconfigured",
                label="未配置 Telegram API",
                tone="neutral",
                needs_login=False,
                detail="请先在「设置与诊断」填写 API ID 与 API Hash。",
            ))
            return

        state = self._session.connection_state
        if state == "authorization_required":
            self._updating_since = None
            self._emit(LoginStatus(
                state="authorization_required",
                label="需要登录 Telegram",
                tone="warning",
                needs_login=True,
                connection_state=state,
                auth_state="authorizationStateWaitPhoneNumber",
            ))
            return

        if state == "connectionStateUpdating":
            now = time.monotonic()
            if self._updating_since is None:
                self._updating_since = now
            stalled = now - self._updating_since >= _UPDATING_STALL_SECONDS
            if not stalled and not self._last_profile:
                client = self._session.target_client(config)
                if client is not None:
                    try:
                        self._cache_profile(client)
                    except Exception:
                        pass
        else:
            self._updating_since = None
            stalled = False

        if stalled:
            self._emit(LoginStatus(
                state="conflict",
                label="授权冲突",
                tone="danger",
                needs_relogin=True,
                connection_state=state,
                detail="长时间无法完成差异同步，通常是其他程序仍在使用同一登录密钥。请点击「重新登录」获取新授权。",
            ))
            return

        if state == "connectionStateReady":
            client = self._session.target_client(config)
            if client is None:
                self._emit(LoginStatus(
                    state="connecting",
                    label="已连接 · 正在读取账号",
                    tone="success",
                    connection_state=state,
                ))
                return
            self._probe_client(client, state)
            return

        if state == "disconnected":
            if self._login_cancelled:
                self._emit(LoginStatus(
                    state="authorization_required",
                    label="未登录 · 等待登录",
                    tone="warning",
                    needs_login=True,
                    detail="已取消登录验证，点击「登录 Telegram」可重新开始。",
                ))
                return
            if self._session.lease_active:
                self._emit(LoginStatus(state="connecting", label="正在连接 Telegram", tone="warning"))
                return
            try:
                with self._session.acquire(self._ui, _DEVICE_MODEL, config=config, factory=TDJsonClient) as client:
                    self._probe_client(client, self._session.connection_state)
            except TDLibCancelled:
                self._login_cancelled = True
                write_app_log("INFO", "用户取消 Telegram 登录验证", source="login-status")
                self._emit(LoginStatus(
                    state="authorization_required",
                    label="未登录 · 已取消登录",
                    tone="warning",
                    needs_login=True,
                ))
            except Exception as exc:
                self._handle_probe_error(exc, state)
            return

        labels = {
            "closing": "正在关闭 Telegram",
            "connecting": "正在连接 Telegram",
            "connectionStateWaitingForNetwork": "等待网络恢复",
            "connectionStateConnectingToProxy": "正在连接代理",
            "connectionStateUpdating": "正在同步 Telegram",
        }
        status = self._session.account
        label = labels.get(state, "正在连接 Telegram")
        if status:
            self._emit(_status_from_account(status, state="connecting", label=f"{label} · {status.get('display_name', '')}",
                                            tone="warning", connected=False, connection_state=state))
        else:
            self._emit(LoginStatus(
                state="connecting",
                label=label,
                tone="warning",
                connection_state=state,
                needs_relogin=state == "connectionStateUpdating",
            ))

    def _cache_profile(self, client):
        """Fetch and cache nickname/ID/avatar even while difference sync is running."""
        if self._last_profile.get("user_id"):
            return
        me = client.request({"@type": "getMe"}, timeout=10)
        if not isinstance(me, dict) or not me.get("id"):
            return
        info = {
            "id": me.get("id"),
            "display_name": " ".join(filter(None, (
                str(me.get("first_name") or "").strip(),
                str(me.get("last_name") or "").strip(),
            ))) or f"Telegram 用户 {me.get('id', '')}",
            "first_name": str(me.get("first_name") or "").strip(),
            "last_name": str(me.get("last_name") or "").strip(),
            "username": str(((me.get("usernames") or {}).get("active_usernames") or [me.get("username") or ""])[0]).strip(),
        }
        info["user_id"] = info["id"]
        info["avatar_path"] = _load_avatar(client, info["id"])
        self._last_profile = info

    def _probe_client(self, client, connection_state: str):
        auth_state = ""
        try:
            auth = client.request({"@type": "getAuthorizationState"}, timeout=10)
            auth_state = (auth.get("authorization_state") or {}).get("@type", "")
        except Exception:
            pass
        if auth_state and auth_state != "authorizationStateReady":
            self._emit(LoginStatus(
                state="authorization_required",
                label="需要登录 Telegram",
                tone="warning",
                needs_login=True,
                auth_state=auth_state,
                connection_state=connection_state,
            ))
            return
        try:
            self._cache_profile(client)
        except Exception as exc:
            self._handle_probe_error(exc, connection_state)
            return
        if not self._last_profile.get("user_id"):
            self._handle_probe_error(TDLibError(500, "getMe 未返回账号信息"), connection_state)
            return
        info = self._last_profile
        self._emit(_status_from_account(
            info,
            state="ready",
            label="已连接",
            tone="success",
            connected=True,
            connection_state=connection_state,
            avatar_path=info.get("avatar_path", ""),
        ))

    def _handle_probe_error(self, exc: BaseException, connection_state: str):
        if isinstance(exc, TDLibCancelled):
            self._login_cancelled = True
            self._emit(LoginStatus(
                state="authorization_required",
                label="未登录 · 已取消登录",
                tone="warning",
                needs_login=True,
                connection_state=connection_state,
            ))
            return
        if _is_auth_conflict(exc):
            write_app_log("WARNING", "检测到 Telegram 授权冲突（AUTH_KEY_DUPLICATED），提示重新登录", source="login-status")
            self._emit(LoginStatus(
                state="conflict",
                label="授权冲突",
                tone="danger",
                needs_relogin=True,
                connection_state=connection_state,
                detail="其他程序正在使用同一 Telegram 登录密钥，或本地授权已失效。点击「重新登录」生成新授权即可恢复。",
            ))
            return
        self._emit(LoginStatus(
            state="error",
            label="授权验证失败",
            tone="danger",
            needs_relogin=True,
            connection_state=connection_state,
            detail=f"{type(exc).__name__}: {exc}",
        ))

    # -- re-login -----------------------------------------------------
    def _perform_relogin(self):
        write_app_log("INFO", "用户请求重新登录：关闭当前 Telegram 会话并重置本地授权", source="login-status")
        try:
            self._session.disconnect(timeout=5.0)
        except RuntimeError as exc:
            raise RuntimeError(f"请先停止正在进行的 Telegram 任务：{exc}") from exc
        except Exception as exc:
            write_app_log("WARNING", f"关闭旧会话时出错：{exc}", source="login-status")

        deadline = time.monotonic() + 5.0
        while TDJsonClient.unclosed_instance() is not None and time.monotonic() < deadline:
            time.sleep(0.1)
        active = TDJsonClient.unclosed_instance()
        if active is not None:
            raise RuntimeError("旧 Telegram 会话尚未关闭，请稍后重试")

        database_dir = Path(DATA_DIR) / "telegram" / "database"
        if database_dir.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = Path(DATA_DIR) / "telegram" / f"database_inactive_{stamp}"
            suffix = 1
            while backup.exists():
                backup = Path(DATA_DIR) / "telegram" / f"database_inactive_{stamp}_{suffix}"
                suffix += 1
            shutil.move(str(database_dir), str(backup))
            write_app_log("INFO", f"已备份旧授权数据库至 {backup.name}", source="login-status")

        self._login_cancelled = False
        self._updating_since = None
        self._last_status = None
        self._last_profile = {}
        reset = getattr(self._ui, "reset_stop", None)
        if callable(reset):
            reset()
        self._emit(LoginStatus(
            state="authorization_required",
            label="正在启动重新登录…",
            tone="warning",
            needs_login=True,
        ))


__all__ = ["LoginStatus", "LoginStatusMonitor"]
