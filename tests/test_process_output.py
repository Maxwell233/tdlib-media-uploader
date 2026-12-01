import sys

import pytest

from tdlib_media_uploader.processes import run_cancellable_process


def _capture(stdout, stderr, limit, errors):
    script = f"import sys; sys.stdout.buffer.write({stdout!r}); sys.stderr.buffer.write({stderr!r})"
    return run_cancellable_process(
        [sys.executable, "-c", script],
        capture_output=True, encoding="utf-8", errors=errors, max_output_bytes=limit,
    )


@pytest.mark.parametrize("limit", [1, 8])
def test_incomplete_utf8_at_eof_uses_requested_error_handler(limit):
    with pytest.raises(UnicodeDecodeError):
        _capture(b"\xc3", b"", limit, "strict")


def test_byte_limit_applies_to_each_pipe_before_decoding():
    result = _capture("é".encode(), b"\xc3", 1, "replace")
    assert result.stdout == ""
    assert result.stderr == "\ufffd"
