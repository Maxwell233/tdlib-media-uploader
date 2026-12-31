"""GUI-free directory discovery and immutable file snapshots."""

from __future__ import annotations

from ..i18n import tr

import errno
import ntpath
import os
import posixpath
import re
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Callable, Iterable

from .concurrency import (
    cancelable_sleep,
    io_worker_count as _bounded_io_worker_count,
    is_cancelled,
)
from .models import FileSnapshot
from ..processes.runner import run_cancellable_process
from .sorting import media_path_sort, relative_name


DISCOVERY_ATTEMPTS = 3
DISCOVERY_INITIAL_DELAY_SECONDS = 0.15
DISCOVERY_MAX_DELAY_SECONDS = 1.0

_LINUX_MOUNT_CACHE_LOCK = threading.Lock()
_LINUX_MOUNT_CACHE: tuple[float, tuple[tuple[str, str], ...]] | None = None
_MAC_MOUNT_CACHE_LOCK = threading.Lock()
_MAC_MOUNT_CACHE: tuple[float, tuple[tuple[str, str], ...]] | None = None


def _text(path: object) -> str:
    return os.fspath(path) if hasattr(path, "__fspath__") else str(path)


def _is_reparse_info(info) -> bool:
    if stat.S_ISLNK(getattr(info, "st_mode", 0)):
        return True
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    return bool(int(getattr(info, "st_file_attributes", 0)) & reparse_flag)


def is_link_or_junction(value) -> bool:
    """Return whether *value* is a symlink or Windows reparse junction."""

    try:
        if isinstance(value, os.DirEntry):
            if value.is_symlink():
                return True
            info = value.stat(follow_symlinks=False)
        else:
            info = os.lstat(_text(value))
    except (OSError, TypeError, ValueError):
        # An entry that cannot be inspected is handled by the walker's normal
        # error path; it is not safe to recurse into it here.
        return False
    return _is_reparse_info(info)


def _snapshot_from_info(path: object, info) -> tuple[FileSnapshot | None, str]:
    if _is_reparse_info(info):
        return None, "link_or_junction"
    if not stat.S_ISREG(info.st_mode):
        return None, "not_regular"
    if int(info.st_size) <= 0:
        return None, "empty"
    mtime_ns = getattr(info, "st_mtime_ns", None)
    if mtime_ns is None:
        mtime_ns = int(float(info.st_mtime) * 1_000_000_000)
    return FileSnapshot(_text(path), int(info.st_size), int(mtime_ns)), "ready"


def snapshot_file_with_code(path) -> tuple[FileSnapshot | None, str]:
    """Capture one non-following stat snapshot and a machine-readable code."""

    value = _text(path)
    try:
        info = os.lstat(value)
    except OSError:
        return None, "stat_failed"
    return _snapshot_from_info(value, info)


def snapshot_file(path) -> FileSnapshot | None:
    """Return one structured snapshot, or ``None`` when unavailable."""

    return snapshot_file_with_code(path)[0]


def file_snapshot(path):
    """Return the historical two-value snapshot tuple when available."""

    snapshot = snapshot_file(path)
    return snapshot.as_tuple() if snapshot is not None else None


def stable_path(path) -> str:
    """Return a non-resolving identity path suitable for dictionaries."""

    value = _text(path)
    if os.name == "nt":
        if is_unc_path(value):
            return ntpath.normcase(ntpath.normpath(value))
        return ntpath.normcase(ntpath.normpath(ntpath.abspath(value)))
    return os.path.normcase(os.path.normpath(os.path.abspath(value)))


def display_path(path) -> str:
    """Return a normalized path string suitable for a media-process input."""

    value = _text(path)
    if os.name == "nt" and is_unc_path(value):
        return ntpath.normpath(value)
    return str(Path(value).absolute())


def is_unc_path(path) -> bool:
    value = _text(path).replace("/", "\\")
    return value.startswith("\\\\")


def file_mtime(path, fallback: float = 0.0) -> float:
    try:
        return float(os.stat(path).st_mtime)
    except OSError:
        return fallback


def is_network_path(path) -> bool:
    """Detect common network-share paths without changing path semantics."""

    value = _text(path).replace("/", "\\")
    if is_unc_path(value):
        return True
    if os.name == "nt" and len(value) >= 3 and value[1] == ":":
        try:
            import ctypes

            return int(ctypes.windll.kernel32.GetDriveTypeW(value[:3])) == 4
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    posix_value = _text(path).replace("\\", "/")
    if not posix_value.startswith("/"):
        return False
    if sys.platform.startswith("linux"):
        filesystem_type = _linux_filesystem_type(posixpath.normpath(_text(path)))
        if filesystem_type in {"cifs", "smb3", "nfs", "nfs4", "9p", "ceph", "fuse.sshfs",
                               "fuse.gvfsd-fuse", "fuse.rclone", "davfs", "davfs2"}:
            return True
        if filesystem_type in {"ext2", "ext3", "ext4", "xfs", "btrfs", "exfat", "vfat",
                               "tmpfs", "zfs", "ntfs3", "f2fs"}:
            return False
    if sys.platform == "darwin":
        filesystem_type = _macos_filesystem_type(posix_value)
        if filesystem_type:
            network_types = {
                "smbfs",
                "nfs",
                "webdav",
                "afpfs",
                "sshfs",
                "cifs",
                "9p",
            }
            local_types = {
                "apfs",
                "hfs",
                "hfsplus",
                "exfat",
                "msdos",
                "ufs",
                "zfs",
            }
            normalized = filesystem_type.casefold()
            if normalized in network_types:
                return True
            if normalized in local_types:
                return False

    prefixes = (
        ("/Volumes", "/Network", "/net", "/mnt", "/run/mount")
        if sys.platform == "darwin"
        else ("/net", "/mnt", "/run/mount", "/Volumes", "/Network")
    )
    return any(
        posix_value == prefix or posix_value.startswith(prefix + "/")
        for prefix in prefixes
    )


def _linux_filesystem_type(path: str) -> str | None:
    """Read the process mount namespace without accessing remote directories."""
    global _LINUX_MOUNT_CACHE
    with _LINUX_MOUNT_CACHE_LOCK:
        now = time.monotonic()
        if _LINUX_MOUNT_CACHE is None or now - _LINUX_MOUNT_CACHE[0] >= 5.0:
            mounts = []
            try:
                with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as stream:
                    for line in stream:
                        fields, _, tail = line.partition(" - ")
                        parts, details = fields.split(), tail.split()
                        if len(parts) < 5 or not details:
                            continue
                        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), parts[4])
                        mounts.append((point, details[0]))
            except OSError:
                mounts = []
            _LINUX_MOUNT_CACHE = (now, tuple(mounts))
        mounts = _LINUX_MOUNT_CACHE[1]
    return _matching_mount_type(path, mounts)


def _macos_filesystem_type(path: str) -> str | None:
    if sys.platform != "darwin":
        return None
    now = time.monotonic()
    global _MAC_MOUNT_CACHE
    with _MAC_MOUNT_CACHE_LOCK:
        if _MAC_MOUNT_CACHE is None or now - _MAC_MOUNT_CACHE[0] >= 5.0:
            mounts: list[tuple[str, str]] = []
            try:
                # This diagnostic is bounded and does not depend on GUI or
                # TDLib.  Keep it local so ordinary path checks stay cheap.
                result = run_cancellable_process(
                    ["/sbin/mount"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2.0,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                result = None
            for raw_line in str(result.stdout if result is not None else "").splitlines():
                if " on " not in raw_line or "(" not in raw_line:
                    continue
                _source, mount_and_options = raw_line.split(" on ", 1)
                mount_point, options = mount_and_options.split("(", 1)
                mount_point = (
                    mount_point.strip()
                    .replace("\\040", " ")
                    .replace("\\011", "\t")
                )
                filesystem = options.split(",", 1)[0].strip().rstrip(")")
                if mount_point and filesystem:
                    mounts.append((mount_point, filesystem))
            _MAC_MOUNT_CACHE = (now, tuple(mounts))
        mounts = _MAC_MOUNT_CACHE[1]

    return _matching_mount_type(path, mounts)


def _matching_mount_type(path, mounts):
    best_mount = ""
    best_type = None
    for mount_point, filesystem in mounts:
        if path == mount_point or path.startswith(mount_point + "/"):
            if len(mount_point) >= len(best_mount):
                best_mount = mount_point
                best_type = filesystem
    return best_type


def io_worker_count(root, *, local: int = 4, network: int = 2) -> int:
    """Choose a bounded I/O worker count for local or network media."""

    return _bounded_io_worker_count(
        root,
        local=local,
        network=network,
        network_predicate=is_network_path,
    )


def _cancelled(cancel_token=None, cancel_event=None) -> bool:
    return is_cancelled(cancel_token, cancel_event)


def is_transient_fs_error(exc: BaseException) -> bool:
    """Classify errors for bounded retry; permanent errors fail immediately."""

    if not isinstance(exc, OSError):
        return False
    # Unknown platform-specific OSErrors remain retryable, but the caller's
    # attempt limit guarantees termination.
    return exc.errno not in {
        errno.EACCES, errno.EPERM, errno.EINVAL, errno.ENAMETOOLONG, errno.ENOTDIR,
    }


def retry_fs_operation(
    operation: Callable[[], object],
    *,
    attempts: int = DISCOVERY_ATTEMPTS,
    initial_delay: float = DISCOVERY_INITIAL_DELAY_SECONDS,
    max_delay: float = DISCOVERY_MAX_DELAY_SECONDS,
    cancel_event=None,
    cancel_token=None,
    retry_if: Callable[[BaseException], bool] | None = None,
):
    """Run a filesystem operation with bounded, cancellation-aware retries."""

    limit = max(1, int(attempts))
    delay = max(0.0, float(initial_delay))
    ceiling = max(0.0, float(max_delay))
    for attempt in range(1, limit + 1):
        if _cancelled(cancel_token, cancel_event):
            raise TimeoutError(tr("目录扫描已取消"))
        try:
            return operation()
        except OSError as exc:
            should_retry = retry_if(exc) if retry_if is not None else is_transient_fs_error(exc)
            if not should_retry or attempt >= limit:
                raise
            wait_seconds = min(ceiling, delay * (2 ** (attempt - 1)))
            if not cancelable_sleep(
                wait_seconds,
                cancel_event,
                cancel_token=cancel_token,
            ):
                raise TimeoutError(tr("目录扫描已取消")) from exc
    raise RuntimeError(tr("文件系统重试未返回结果"))


def _open_scandir(
    directory,
    *,
    attempts: int,
    initial_delay: float,
    max_delay: float,
    cancel_event=None,
    cancel_token=None,
):
    return retry_fs_operation(
        lambda: os.scandir(directory),
        attempts=attempts,
        initial_delay=initial_delay,
        max_delay=max_delay,
        cancel_event=cancel_event,
        cancel_token=cancel_token,
    )


def validate_scan_root(
    root,
    *,
    attempts: int = DISCOVERY_ATTEMPTS,
    initial_delay: float = DISCOVERY_INITIAL_DELAY_SECONDS,
    max_delay: float = DISCOVERY_MAX_DELAY_SECONDS,
    cancel_event=None,
    cancel_token=None,
):
    """Validate a scan root with the same retry policy as directory entries."""

    path = Path(root)
    try:
        info = retry_fs_operation(
            lambda: os.lstat(_text(path)),
            attempts=attempts,
            initial_delay=initial_delay,
            max_delay=max_delay,
            cancel_event=cancel_event,
            cancel_token=cancel_token,
        )
    except TimeoutError:
        raise
    except OSError as exc:
        raise RuntimeError(tr('目录不存在或暂时无法读取：{0}\n{1}').format(path, exc)) from exc
    if _is_reparse_info(info):
        raise RuntimeError(tr('目录不能是符号链接或 junction：{0}').format(path))
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError(tr('路径不是目录：{0}').format(path))
    return path


def iter_directory_entries_with_retry(
    directory,
    *,
    attempts: int = DISCOVERY_ATTEMPTS,
    initial_delay: float = DISCOVERY_INITIAL_DELAY_SECONDS,
    max_delay: float = DISCOVERY_MAX_DELAY_SECONDS,
    cancel_event=None,
    cancel_token=None,
):
    """Yield entries while reopening a directory after transient iteration errors."""

    seen: set[str] = set()
    limit = max(1, int(attempts))
    reopen_attempts = 0
    while True:
        if _cancelled(cancel_token, cancel_event):
            raise TimeoutError(tr("目录扫描已取消"))
        iterator = _open_scandir(
            directory,
            attempts=limit,
            initial_delay=initial_delay,
            max_delay=max_delay,
            cancel_event=cancel_event,
            cancel_token=cancel_token,
        )
        reopen = False
        try:
            with iterator as entries:
                entry_iterator = iter(entries)
                while True:
                    if _cancelled(cancel_token, cancel_event):
                        raise TimeoutError(tr("目录扫描已取消"))
                    try:
                        entry = next(entry_iterator)
                    except StopIteration:
                        return
                    except OSError as exc:
                        if not is_transient_fs_error(exc) or reopen_attempts >= limit:
                            raise
                        reopen_attempts += 1
                        delay = min(
                            max(0.0, float(max_delay)),
                            max(0.0, float(initial_delay))
                            * (2 ** (reopen_attempts - 1)),
                        )
                        if not cancelable_sleep(
                            delay,
                            cancel_event,
                            cancel_token=cancel_token,
                        ):
                            raise TimeoutError(tr("目录扫描已取消")) from exc
                        reopen = True
                        break
                    identity = stable_path(getattr(entry, "path", entry.name))
                    if identity in seen:
                        continue
                    seen.add(identity)
                    yield entry
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                try:
                    close()
                except OSError:
                    pass
        if not reopen:
            return


@dataclass
class DirectoryScanResult:
    """Paths, snapshots and diagnostics returned by directory discovery."""

    paths: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cancelled: bool = False
    snapshots: dict[str, FileSnapshot] = field(default_factory=dict)


def _entry_suffix(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:] if 0 < dot < len(name) - 1 else ""


selected_paths = ContextVar("selected_paths", default=None)


def _selected_entries(directory, **_):
    selected = selected_paths.get()
    if selected is None:
        yield from iter_directory_entries_with_retry(directory, **_)
        return
    seen = set()
    for path in selected:
        key = stable_path(path)
        if stable_path(path.parent) != stable_path(directory):
            raise ValueError("Selected files must share one source directory")
        if key not in seen:
            seen.add(key)
            yield SimpleNamespace(path=str(path), name=path.name, stat=path.stat)


def iter_files(
    root,
    extensions: Iterable[str] | str | None,
    cancel_event=None,
    *,
    cancel_token=None,
    discovery_attempts: int = DISCOVERY_ATTEMPTS,
    discovery_initial_delay: float = DISCOVERY_INITIAL_DELAY_SECONDS,
    discovery_max_delay: float = DISCOVERY_MAX_DELAY_SECONDS,
) -> DirectoryScanResult:
    """Walk a tree without following links and capture one file snapshot.

    ``extensions=None`` includes every non-empty regular file, preserving
    the unfiltered discovery contract used by directory inspection tools.
    """

    if isinstance(extensions, (str, bytes)):
        extensions = (extensions,)
    accepted = None if extensions is None else {str(ext).casefold() for ext in extensions}
    paths: list[Path] = []
    errors: list[str] = []
    warnings: list[str] = []
    snapshots: dict[str, FileSnapshot] = {}
    cancelled = False

    if is_link_or_junction(root):
        return DirectoryScanResult(
            paths,
            errors,
            [tr('跳过符号链接或 junction：{0}').format(root)],
            False,
            snapshots,
        )

    stack = [_text(root)]
    while stack:
        if _cancelled(cancel_token, cancel_event):
            cancelled = True
            break
        directory = stack.pop()
        if is_link_or_junction(directory):
            warnings.append(tr('跳过符号链接或 junction：{0}').format(directory))
            continue
        try:
            for entry in _selected_entries(
                directory,
                attempts=discovery_attempts,
                initial_delay=discovery_initial_delay,
                max_delay=discovery_max_delay,
                cancel_event=cancel_event,
                cancel_token=cancel_token,
            ):
                if _cancelled(cancel_token, cancel_event):
                    cancelled = True
                    break
                try:
                    # This is intentionally the only stat for a matching file
                    # during discovery.  It is both the type check and the
                    # immutable identity snapshot; no late stat is performed.
                    info = retry_fs_operation(
                        lambda entry=entry: entry.stat(follow_symlinks=False),
                        attempts=discovery_attempts,
                        initial_delay=discovery_initial_delay,
                        max_delay=discovery_max_delay,
                        cancel_event=cancel_event,
                        cancel_token=cancel_token,
                    )
                    if _is_reparse_info(info):
                        warnings.append(tr('跳过符号链接或 junction：{0}').format(entry.path))
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if selected_paths.get() is None:
                            stack.append(entry.path)
                        continue
                    if accepted is not None and _entry_suffix(entry.name).casefold() not in accepted:
                        continue
                    snapshot, _ = _snapshot_from_info(entry.path, info)
                    if snapshot is None:
                        continue
                    path = Path(entry.path)
                    paths.append(path)
                    snapshots[stable_path(path)] = snapshot
                except TimeoutError as exc:
                    if _cancelled(cancel_token, cancel_event):
                        cancelled = True
                        break
                    errors.append(f"{entry.path}: {exc}")
                except OSError as exc:
                    errors.append(f"{entry.path}: {exc}")
            if cancelled:
                break
        except TimeoutError as exc:
            if _cancelled(cancel_token, cancel_event):
                cancelled = True
                break
            errors.append(f"{directory}: {exc}")
        except OSError as exc:
            errors.append(f"{directory}: {exc}")

    return DirectoryScanResult(paths, errors, warnings, cancelled, snapshots)


def revalidate_file(path, *, expected_size=None, expected_mtime_ns=None) -> FileSnapshot:
    """Validate a file against the discovery snapshot immediately before use."""

    snapshot = snapshot_file(path)
    if snapshot is None:
        raise RuntimeError(tr('文件暂时不可读取或已被删除：{0}').format(path))
    if expected_size is not None and int(expected_size) != snapshot.size:
        raise RuntimeError(tr('文件在扫描后发生变化：{0}').format(path))
    if expected_mtime_ns is not None and int(expected_mtime_ns) != snapshot.mtime_ns:
        raise RuntimeError(tr('文件在扫描后发生变化：{0}').format(path))
    return snapshot


__all__ = [
    "DISCOVERY_ATTEMPTS",
    "DISCOVERY_INITIAL_DELAY_SECONDS",
    "DISCOVERY_MAX_DELAY_SECONDS",
    "DirectoryScanResult",
    "FileSnapshot",
    "display_path",
    "file_mtime",
    "file_snapshot",
    "io_worker_count",
    "is_link_or_junction",
    "is_network_path",
    "is_transient_fs_error",
    "iter_directory_entries_with_retry",
    "iter_files",
    "media_path_sort",
    "revalidate_file",
    "relative_name",
    "retry_fs_operation",
    "snapshot_file",
    "snapshot_file_with_code",
    "stable_path",
    "validate_scan_root",
]
