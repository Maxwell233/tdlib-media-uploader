from pathlib import Path

import pytest

from tdlib_media_uploader.core import self_test


def test_binding_and_native_match_both_dependency_lists():
    binding, native = self_test.check_tdjson()
    assert native == binding.split(".post")[0]
    for name in ("requirements.txt", "requirements-lock.txt"):
        lines = (Path(__file__).resolve().parents[1] / name).read_text().splitlines()
        assert [line for line in lines if line.startswith("tdjson")] == [f"tdjson=={binding}"]


def test_wrong_native_library_is_reported(monkeypatch):
    import tdjson

    monkeypatch.setattr(tdjson, "td_execute", lambda _: b'{"@type":"optionValueString","value":"1.0"}')
    with pytest.raises(RuntimeError, match="TDLib 1.0"):
        self_test.check_tdjson()
