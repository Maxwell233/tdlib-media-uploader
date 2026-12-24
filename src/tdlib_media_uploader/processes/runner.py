"""Bounded external-process execution with cooperative cancellation."""

from __future__ import annotations

from ..i18n import tr

import locale
import os
import signal
import subprocess
import threading
import time

from ..core.concurrency import CancellationRequested, is_cancelled


ProcessCancelled = CancellationRequested


def _truncate_output(value, limit: int | None):
    if limit is None or value is None:
        return value
    limit = max(0, int(limit))
    if isinstance(value, bytes):
        return value[:limit]
    return str(value)[:limit]


def run_cancellable_process(
    command,
    *,
    cancel_event=None,
    cancel_token=None,
    timeout=None,
    terminate_grace_seconds: float = 0.5,
    max_output_bytes: int | None = None,
    require_complete_stdout: bool = False,
    **kwargs,
):
    """Run *command* while draining pipes and observing cancellation.

    Without an output limit or cancellation this delegates to subprocess.run.
    Otherwise one worker owns communication for the complete child lifetime.
    Limited captures drain binary pipes concurrently into bounded buffers;
    unlimited captures use communicate. Both paths avoid full-pipe deadlocks.
    """

    if cancel_event is None and cancel_token is None and max_output_bytes is None:
        return subprocess.run(command, timeout=timeout, **kwargs)
    if is_cancelled(cancel_token, cancel_event):
        raise ProcessCancelled(tr("外部进程已取消"))

    input_data = kwargs.pop("input", None)
    check = bool(kwargs.pop("check", False))
    capture_output = bool(kwargs.pop("capture_output", False))
    if capture_output:
        if "stdout" in kwargs or "stderr" in kwargs:
            raise ValueError(tr("stdout/stderr 参数不能与 capture_output 同时使用"))
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
    if input_data is not None:
        if "stdin" in kwargs and kwargs["stdin"] is not subprocess.PIPE:
            raise ValueError(tr("stdin 参数不能与 input 同时使用"))
        kwargs.setdefault("stdin", subprocess.PIPE)

    # Give POSIX children a private process group so helpers they spawn do not
    # keep the parent's pipes open after cancellation.  An explicit caller
    # setting always wins.
    process_group_enabled = os.name != "nt" and kwargs.get("start_new_session", True)
    if os.name != "nt":
        kwargs.setdefault("start_new_session", True)
    output_encoding = None
    output_errors = None
    if max_output_bytes is not None:
        max_output_bytes = max(0, int(max_output_bytes))
        text_mode = kwargs.pop("text", None)
        universal = kwargs.pop("universal_newlines", None)
        if text_mode is not None and universal is not None and bool(text_mode) != bool(universal):
            raise subprocess.SubprocessError("text and universal_newlines disagree")
        encoding = kwargs.pop("encoding", None)
        output_errors = kwargs.pop("errors", None)
        if text_mode or universal or encoding or output_errors:
            output_encoding = encoding or locale.getencoding()
            if input_data is not None:
                input_data = input_data.encode(output_encoding, output_errors or "strict")
    process = subprocess.Popen(command, **kwargs)

    result_holder: dict[str, object] = {}
    overflow = []
    communication_done = threading.Event()

    def communicate_worker() -> None:
        try:
            if max_output_bytes is None:
                result_holder["result"] = process.communicate(input=input_data)
            else:
                from .output import bounded_communicate
                result_holder["result"] = bounded_communicate(process, input_data, max_output_bytes,
                    encoding=output_encoding, errors=output_errors, overflow=overflow)
        except BaseException as exc:  # propagate subprocess errors to caller
            result_holder["error"] = exc
        finally:
            communication_done.set()

    worker = threading.Thread(
        target=communicate_worker,
        name="tdlib-process-communicate",
        daemon=True,
    )
    worker.start()
    started = time.monotonic()
    stop_reason: str | None = None

    def stop_child() -> None:
        if process.poll() is not None and not process_group_enabled:
            return
        if process_group_enabled:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    process.terminate()
                except OSError:
                    pass
        else:
            try:
                process.terminate()
            except OSError:
                pass

        grace = max(0.0, float(terminate_grace_seconds))
        deadline = time.monotonic() + grace
        while process.poll() is None and time.monotonic() < deadline:
            communication_done.wait(min(0.05, max(0.0, deadline - time.monotonic())))
        if process.poll() is None or (process_group_enabled and not communication_done.is_set()):
            if process_group_enabled:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    try:
                        process.kill()
                    except OSError:
                        pass
            else:
                try:
                    process.kill()
                except OSError:
                    pass
        try:
            process.wait(timeout=max(1.0, grace + 1.0))
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass

    while not communication_done.wait(0.05):
        if is_cancelled(cancel_token, cancel_event):
            stop_reason = "cancelled"
            stop_child()
            break
        if timeout is not None and time.monotonic() - started >= float(timeout):
            stop_reason = "timeout"
            stop_child()
            break

    if stop_reason is not None:
        # terminate/kill is followed by a bounded join.  The communication
        # thread is the only owner of the pipes, so it is never concurrently
        # called a second time from this polling thread.
        worker.join(timeout=max(1.0, float(terminate_grace_seconds) + 1.0))
        stdout, stderr = result_holder.get("result", (None, None))
        stdout = _truncate_output(stdout, max_output_bytes)
        stderr = _truncate_output(stderr, max_output_bytes)
        if stop_reason == "cancelled":
            raise ProcessCancelled(tr("外部进程已取消"))
        error = subprocess.TimeoutExpired(command, timeout)
        error.output = stdout
        error.stderr = stderr
        raise error

    worker.join(timeout=1.0)
    if "error" in result_holder:
        stop_child()
        raise result_holder["error"]
    stdout, stderr = result_holder.get("result", (None, None))
    stdout = _truncate_output(stdout, max_output_bytes)
    stderr = _truncate_output(stderr, max_output_bytes)
    if overflow and overflow[0] and require_complete_stdout:
        raise subprocess.SubprocessError(tr('媒体工具输出超过 {0} 字节，已拒绝不完整结果').format(max_output_bytes))
    if overflow and overflow[1] and isinstance(stderr, str) and require_complete_stdout:
        stderr = stderr[:max(0, max_output_bytes - 24)] + tr("…[诊断已截断]")
    completed = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    if check and completed.returncode:
        raise subprocess.CalledProcessError(
            completed.returncode,
            command,
            output=stdout,
            stderr=stderr,
        )
    return completed


__all__ = [
    "ProcessCancelled",
    "run_cancellable_process",
]
