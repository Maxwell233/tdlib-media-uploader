"""Tray integration with a simulated desktop notification area."""

from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMessageBox, QSystemTrayIcon

from test_ui_refresh_regressions import window as window
from tdlib_media_uploader.gui.preferences import UiPreferences


@pytest.fixture
def tray(window, monkeypatch):
    tray = window.tray
    monkeypatch.setattr(tray, "available", lambda: True)
    icon = Mock()
    icon.isVisible.return_value = True
    monkeypatch.setattr(tray, "icon", icon)
    yield tray
    tray.shutdown()


def test_background_keeps_worker_and_schedule(window, tray):
    worker = Mock()
    window.queue.worker = worker
    try:
        tray.button.click()
        assert tray.background and not window.isVisible()
        assert window.queue.timer.isActive() and not window.queue.closing
        worker.request_safe_stop.assert_not_called()
        tray.activated(QSystemTrayIcon.ActivationReason.Trigger)
        assert window.isVisible() and not tray.background
        assert window.queue.worker is worker
    finally:
        window.queue.worker = None


def test_persist_close_and_explicit_exit(window, tray):
    assert not tray.on_close.isChecked()
    tray.on_close.trigger()
    assert UiPreferences(tray.preferences.path).close_to_tray
    assert not window.close()
    assert tray.background and not window.queue.closing
    tray.menu.actions()[-1].trigger()
    assert window.queue.closing and not tray.background
    assert not window.isVisible() and not tray.watch.isActive()


def test_tray_loss_and_minimize_fallback(window, tray, monkeypatch):
    tray.button.click()
    monkeypatch.setattr(tray, "available", lambda: False)
    tray.check_tray()
    assert window.isVisible() and not tray.background
    tray.button.click()
    assert window.isVisible()
    tray.on_close.trigger()
    window.close()
    assert window.isMinimized() and not window.queue.closing


def test_tray_pause_and_resume(window, tray):
    tray.button.click()
    before = window.queue.store.paused
    tray.toggle.trigger()
    assert window.queue.store.paused != before
    tray.toggle.trigger()
    assert window.queue.store.paused == before and tray.background


def test_cancel_exit_does_not_disable_background(window, tray, monkeypatch):
    worker = Mock()
    window.queue.worker = worker
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No
    )
    try:
        tray.on_close.trigger()
        window.close()
        window.request_exit()
        assert not window.queue.closing and window.isVisible()
        worker.request_safe_stop.assert_not_called()
        window.close()
        assert tray.background
    finally:
        window.queue.worker = None


def test_auto_exit_bypasses_tray(window, tray):
    tray.on_close.trigger()
    window.task_page.quit_when_done.setChecked(True)
    window.close()
    window._exit_if_finished()
    assert window.queue.closing and not tray.background


def test_binding_reveals_window(window, tray, monkeypatch):
    tray.button.click()

    def confirm(*_):
        assert window.isVisible()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    assert window.queue.confirm_binding(123)


def test_failed_preference_write_restores_choice(tray, monkeypatch):
    monkeypatch.setattr(
        "tdlib_media_uploader.gui.preferences.atomic_write_json",
        Mock(side_effect=OSError("disk full")),
    )
    tray.on_close.trigger()
    assert not tray.on_close.isChecked() and not tray.preferences.close_to_tray
