"""Wait only before submission, and only for an unavailable source root."""

from time import sleep
from ..i18n import label


def wait_for_volume(root, retries, stopped, warn, *, pause=sleep):
    for attempt in range(retries):
        if stopped() or root.is_dir():
            break
        delay = min(300, 10 * 2 ** min(attempt, 5))
        warn(label("来源离线，等待恢复", "Waiting for offline volume") + f" · {delay}s")
        for _ in range(delay * 4):
            if stopped():
                return False
            pause(0.25)
    return not stopped()
