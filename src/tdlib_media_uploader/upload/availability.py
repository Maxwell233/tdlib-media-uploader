"""Wait only before submission, and only for an unavailable source root."""

from time import sleep
from ..i18n import label


def wait_for_volume(root, retries, stopped, warn, *, pause=sleep):
    for attempt in range(retries):
        if stopped():
            return False
        if root.is_dir():
            return True
        delay = min(300, 10 * 2 ** min(attempt, 5))
        warn(label("来源离线，等待恢复", "Waiting for offline volume") + f" · {delay}s")
        for _ in range(delay * 4):
            if stopped():
                return False
            pause(0.25)
    if stopped():
        return False
    if not root.is_dir():
        raise FileNotFoundError(label("来源仍离线，请恢复连接后重试", "Source still offline. Reconnect and retry."))
    return True
