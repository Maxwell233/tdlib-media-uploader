"""Immutable file-stat checks shared by preparation and transport."""

from ..i18n import tr
from pathlib import Path
from stat import S_ISREG


class SourceChanged(OSError):
    """Content changed before submission and requires a fresh scan."""
    submitted = False


def capture_snapshot(path):
    path = Path(path)
    stat = path.stat()
    return path, stat.st_size, stat.st_mtime_ns


def validate_snapshots(snapshots):
    for path, size, mtime in snapshots:
        try:
            stat = path.stat()
            if not S_ISREG(stat.st_mode) or (stat.st_size, stat.st_mtime_ns) != (size, mtime):
                raise OSError(tr("文件已变化"))
        except OSError as exc:
            raise SourceChanged(tr('准备期间文件变化或不可读取，请重新扫描：{0}').format(path)) from exc
