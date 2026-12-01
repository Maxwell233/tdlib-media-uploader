"""Background requests for the target picker and enqueue validation."""

from threading import Event

from PySide6.QtCore import QThread

from ..telegram.targets import TargetDirectory


def has_telegram_credentials(config):
    api_id = getattr(config, "API_ID", 0)
    api_hash = str(getattr(config, "API_HASH", "") or "").strip()
    return api_id not in {0, 12345678, None} and api_hash not in {"", "YOUR_API_HASH"}


class TargetLookupWorker(QThread):
    def __init__(self, operation, parent, *, login_ui=None):
        super().__init__(parent)
        self.operation = operation
        self.login_ui = login_ui
        self.cancelled = Event()
        self.result = None
        self.error = None

    def request_stop(self):
        self.cancelled.set()
        if self.login_ui is not None:
            self.login_ui.request_immediate_stop()

    def run(self):
        try:
            if not self.cancelled.is_set():
                self.result = self.operation(self.cancelled.is_set)
        except Exception as error:
            self.error = error

    @staticmethod
    def directory(client, cancelled):
        return TargetDirectory(lambda query: client.request_target_info(query, cancelled=cancelled))
