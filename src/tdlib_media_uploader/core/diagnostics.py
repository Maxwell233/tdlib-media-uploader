"""Rate-limited reporting for optional callbacks outside the delivery path."""

from ..i18n import tr
import time
from threading import Lock

_deadlines: dict[tuple[str, str], float] = {}
_lock = Lock()


def report_callback(source: str, error: Exception) -> None:
    key = (source, type(error).__name__)
    now = time.monotonic()
    with _lock:
        if now < _deadlines.get(key, 0):
            return
        _deadlines[key] = now + 30
    try:
        from .logging import write_app_log
        write_app_log("WARNING", tr('界面事件回调异常 · {0}').format(key[1]), source=source)
    except (OSError, RuntimeError):
        return
