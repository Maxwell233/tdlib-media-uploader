# -*- coding: utf-8 -*-
"""QR login flow and upload auto-reconcile on/off option."""

from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

from tdlib_media_uploader.gui.dialogs.qr_login_dialog import render_qr_pixmap
from tdlib_media_uploader.gui.events import AuthBridge, GuiConsoleUI
from tdlib_media_uploader.gui.settings.advanced_panel import AdvancedPanel
from tdlib_media_uploader.gui.settings.telegram_panel import TelegramPanel
from tdlib_media_uploader.telegram.tdlib_common import TDJsonClient


class _FakeUI:
    def __init__(self, *, qr_mode=None, answers=None):
        self.qr_mode = qr_mode
        self._answers = list(answers or [])
        self.cancel_event = threading.Event()
        self.stop_after_current_event = threading.Event()
        self.requests = []
        self.qr_links = []
        self.hide_calls = 0
        self.prompts = []
        self.messages = []

    def _msg(self, text):
        self.messages.append(text)

    log = info = warning = error = success = _msg

    def prompt(self, text, *, password=False):
        self.prompts.append((text, password))
        return self._answers.pop(0) if self._answers else ""

    def show_qr(self, link):
        self.qr_links.append(link)

    def hide_qr(self):
        self.hide_calls += 1


def _make_client(ui, states):
    client = object.__new__(TDJsonClient)
    client.ui = ui
    client._config = SimpleNamespace(LOGIN_QR_ENABLED=True)
    client.device_model = "test-device"
    client.auth_queue = queue.Queue()
    for state in states:
        client.auth_queue.put(state)
    client.cancel_event = ui.cancel_event
    client.requests = []
    client._configure_proxy = lambda: None
    client.request = lambda query, timeout=None: client.requests.append(query) or {}
    return client


def test_qr_login_requests_code_shows_link_and_hides_on_password():
    ui = _FakeUI(answers=["password123"])
    states = [
        {"@type": "authorizationStateWaitPhoneNumber"},
        {"@type": "authorizationStateWaitOtherDeviceConfirmation", "link": "tg://login?token=abc"},
        {"@type": "authorizationStateWaitPassword"},
        {"@type": "authorizationStateReady"},
    ]
    client = _make_client(ui, states)

    client.login()

    assert sum(q["@type"] == "requestQrCodeAuthentication" for q in client.requests) == 1
    assert ui.qr_links == ["tg://login?token=abc"]
    assert ui.prompts == [("请输入 Telegram 两步验证密码：", True)]
    assert any(q["@type"] == "checkAuthenticationPassword" for q in client.requests)
    assert ui.hide_calls >= 2


def test_qr_login_refreshes_expired_code():
    ui = _FakeUI()
    states = [
        {"@type": "authorizationStateWaitPhoneNumber"},
        {"@type": "authorizationStateWaitPhoneNumber"},
        {"@type": "authorizationStateWaitOtherDeviceConfirmation", "link": "tg://login?token=fresh"},
        {"@type": "authorizationStateReady"},
    ]
    client = _make_client(ui, states)

    client.login()

    assert sum(q["@type"] == "requestQrCodeAuthentication" for q in client.requests) == 2
    assert ui.qr_links == ["tg://login?token=fresh"]


def test_phone_login_mode_skips_qr_request():
    ui = _FakeUI(qr_mode="phone", answers=["+49123456789"])
    states = [
        {"@type": "authorizationStateWaitPhoneNumber"},
        {"@type": "authorizationStateReady"},
    ]
    client = _make_client(ui, states)

    client.login()

    assert not any(q["@type"] == "requestQrCodeAuthentication" for q in client.requests)
    assert any(q.get("@type") == "setAuthenticationPhoneNumber" for q in client.requests)
    assert ui.qr_links == []


def test_auth_bridge_exposes_qr_signals_and_phone_switch(qt_app):
    bridge = AuthBridge()
    ui = GuiConsoleUI(bridge)
    seen = []
    bridge.qr_requested.connect(seen.append)
    ui.show_qr("tg://login?token=xyz")
    assert seen == ["tg://login?token=xyz"]
    bridge.switch_to_phone()
    assert ui.qr_mode == "phone"


def test_qr_pixmap_renders_offline(qt_app):
    pixmap = render_qr_pixmap("tg://login?token=offline-check")
    assert pixmap is not None and not pixmap.isNull()
    assert pixmap.width() > 0 and pixmap.height() > 0


def test_settings_panels_expose_new_options(qt_app):
    telegram_panel = TelegramPanel()
    telegram_panel.load()
    values = telegram_panel.collect_values()
    assert values[("login", "qr_enabled")] is True
    telegram_panel.radio_phone_login.setChecked(True)
    assert telegram_panel.collect_values()[("login", "qr_enabled")] is False

    advanced_panel = AdvancedPanel()
    advanced_panel.load()
    assert advanced_panel.collect_values()[("upload_retry", "auto_reconcile")] is True
    advanced_panel.auto_reconcile.setChecked(False)
    assert advanced_panel.collect_values()[("upload_retry", "auto_reconcile")] is False
