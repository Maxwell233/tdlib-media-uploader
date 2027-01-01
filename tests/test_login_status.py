# -*- coding: utf-8 -*-
"""Active login status detection, account card and re-login recovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from tdlib_media_uploader.gui import login_status
from tdlib_media_uploader.gui.components.sidebar import NavigationSidebar
from tdlib_media_uploader.gui.login_status import LoginStatus, LoginStatusMonitor, _is_auth_conflict
from tdlib_media_uploader.telegram.tdlib_common import TDLibError


class _FakeSession:
    def __init__(self, state="disconnected"):
        self.connection_state = state
        self.lease_active = False
        self.disconnected = False

    def disconnect(self, timeout=0.0):
        self.disconnected = True


class _FakeClient:
    def __init__(self, me=None, error=None):
        self.me = me or {}
        self.error = error
        self.requests = []

    def request(self, query, timeout=None):
        self.requests.append(query)
        if query["@type"] == "getMe" and self.error is not None:
            raise self.error
        if query["@type"] == "getMe":
            return self.me
        if query["@type"] == "getAuthorizationState":
            return {"@type": "authorizationState", "authorization_state": {"@type": "authorizationStateReady"}}
        return {}


def test_auth_conflict_detection():
    assert _is_auth_conflict(TDLibError(406, "AUTH_KEY_DUPLICATED"))
    assert _is_auth_conflict(RuntimeError("Receive error: 406 AUTH_KEY_DUPLICATED"))
    assert not _is_auth_conflict(TDLibError(400, "Invalid request"))
    assert not _is_auth_conflict(RuntimeError("network unreachable"))


def test_account_card_shows_full_nickname_id_avatar_and_status(qt_app):
    sidebar = NavigationSidebar("2.5.30-workbuddy")
    status = LoginStatus(
        state="ready",
        label="已连接",
        tone="success",
        connected=True,
        user_id=1234567890,
        display_name="示例 群组",
        username="demo_user",
    )
    sidebar.set_login_status(status)
    assert sidebar.name_label.text() == "示例 群组"
    assert sidebar.username_label.text() == "@demo_user"
    assert not sidebar.username_label.isHidden()
    assert sidebar._account_column_widget.objectName() == "sidebarAccountColumn"
    from tdlib_media_uploader.gui.theme import THEME, build_stylesheet
    assert "QWidget#sidebarAccountColumn" in build_stylesheet(THEME)
    assert "QLabel#sidebarAccountUsername" in build_stylesheet(THEME)
    assert sidebar.id_label.text() == "ID 1234567890"
    assert sidebar.status_text.text() == "已连接"
    assert sidebar.login_button.isHidden()
    assert not sidebar.avatar_label.pixmap().isNull()
    assert "1234567890" in sidebar.status_box.toolTip()
    assert "示例 群组" in sidebar.status_box.toolTip()
    assert "@demo_user" in sidebar.status_box.toolTip()

    sidebar.set_collapsed(True)
    assert sidebar._account_column_widget.isHidden()
    assert not sidebar.avatar_label.isHidden()
    # Narrow-only rail: set_collapsed(False) keeps account column hidden.
    sidebar.set_collapsed(False)
    assert sidebar._account_column_widget.isHidden()
    assert not sidebar.avatar_label.isHidden()

    sidebar.set_login_status(LoginStatus(state="ready", label="已连接", tone="success", user_id=1))
    assert sidebar.username_label.text() == ""
    assert sidebar.username_label.isHidden()


def test_account_card_exposes_login_and_relogin_actions(qt_app):
    sidebar = NavigationSidebar("2.5.30-workbuddy")
    actions = []
    sidebar.login_action_requested.connect(actions.append)

    sidebar.set_login_status(LoginStatus(
        state="authorization_required", label="需要登录 Telegram", tone="warning", needs_login=True
    ))
    # Narrow-only rail keeps login button hidden; login CTA lives in the top header chip.
    assert sidebar.login_button.isHidden()
    assert sidebar.login_button.text() == "登录 Telegram"
    sidebar.login_button.click()
    assert actions == ["login"]

    sidebar.set_login_status(LoginStatus(
        state="conflict", label="授权冲突", tone="danger", needs_relogin=True
    ))
    assert sidebar.login_button.isHidden()
    assert sidebar.login_button.text() == "重新登录"
    sidebar.login_button.click()
    assert actions == ["login", "relogin"]


def test_monitor_probe_detects_duplicate_auth_key(qt_app):
    session = _FakeSession("connectionStateReady")
    monitor = LoginStatusMonitor(session, object(), lambda: None)
    captured = []
    monitor.status_changed.connect(captured.append)
    client = _FakeClient(error=TDLibError(406, "AUTH_KEY_DUPLICATED"))

    monitor._probe_client(client, "connectionStateReady")

    assert captured
    status = captured[-1]
    assert status.state == "conflict"
    assert status.needs_relogin
    assert status.tone == "danger"


def test_conflict_keeps_last_known_profile(qt_app):
    session = _FakeSession("connectionStateReady")
    monitor = LoginStatusMonitor(session, object(), lambda: None)
    captured = []
    monitor.status_changed.connect(captured.append)
    monitor._last_profile = {
        "user_id": 1234567890, "display_name": "示例 群组", "username": "demo_user",
        "first_name": "示例", "last_name": "群组", "avatar_path": "",
    }

    monitor._emit(LoginStatus(state="conflict", label="授权冲突", tone="danger", needs_relogin=True))

    status = captured[-1]
    assert status.user_id == 1234567890
    assert status.display_name == "示例 群组"
    assert status.needs_relogin


def test_monitor_probe_reads_profile(qt_app):
    session = _FakeSession("connectionStateReady")
    monitor = LoginStatusMonitor(session, object(), lambda: None)
    captured = []
    monitor.status_changed.connect(captured.append)
    client = _FakeClient(me={
        "id": 1234567890,
        "first_name": "示例",
        "last_name": "群组",
        "usernames": {"active_usernames": ["demo_user"]},
    })

    monitor._probe_client(client, "connectionStateReady")

    assert captured
    status = captured[-1]
    assert status.state == "ready"
    assert status.connected
    assert status.user_id == 1234567890
    assert status.display_name == "示例 群组"
    assert status.username == "demo_user"
    assert not status.needs_login
    assert not status.needs_relogin


def test_relogin_backs_up_local_authorization_database(qt_app, tmp_path, monkeypatch):
    monkeypatch.setattr(login_status, "DATA_DIR", tmp_path)
    monkeypatch.setattr(login_status.TDJsonClient, "unclosed_instance", staticmethod(lambda: None))
    database_dir = tmp_path / "telegram" / "database"
    database_dir.mkdir(parents=True)
    (database_dir / "td.binlog").write_bytes(b"old-auth-key")

    session = _FakeSession("disconnected")
    monitor = LoginStatusMonitor(session, object(), lambda: None)
    captured = []
    monitor.status_changed.connect(captured.append)

    monitor._perform_relogin()

    assert session.disconnected
    assert not database_dir.exists()
    backups = list((tmp_path / "telegram").glob("database_inactive_*"))
    assert len(backups) == 1
    assert (backups[0] / "td.binlog").read_bytes() == b"old-auth-key"
    assert any(item.state == "authorization_required" and item.needs_login for item in captured)
