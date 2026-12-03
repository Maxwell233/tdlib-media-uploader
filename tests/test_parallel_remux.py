from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import threading

import pytest

from tdlib_media_uploader.media import video_prepare as video
from tdlib_media_uploader.media.video_probe import VideoMediaInfo


SOURCE_INFO = VideoMediaInfo("matroska", "h264", "aac", 320, 240, 1, 25, True, "remux")


def prepare(source, **kwargs):
    return video.prepare_video_for_telegram(source, info=SOURCE_INFO, generate_thumbnail=False, **kwargs)


@pytest.fixture
def group(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "VIDEO_PROCESSED_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(video, "probe_video", lambda *a, **kw: replace(SOURCE_INFO, container="mp4"))
    directory = tmp_path / "cache" / "default"
    directory.mkdir(parents=True)
    return directory


@pytest.mark.parametrize("names", [("foo.ts", "foo.mkv"), ("foo.ts", "bar.mkv")])
def test_parallel_remux_preserves_each_source_and_reuses_both_outputs(tmp_path, group, monkeypatch, names):
    sources = [tmp_path / name for name in names]
    for source in sources:
        source.write_bytes(source.name.encode())
    together = threading.Barrier(2)

    def remux(source, output, **kwargs):
        together.wait(timeout=5)
        output.write_bytes(source.read_bytes())
        return output

    monkeypatch.setattr(video, "remux_video_lossless", remux)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(prepare, sources))
    paths = [result.upload_path for result in results]
    assert len(set(paths)) == 2
    assert [path.read_bytes() for path in paths] == [source.read_bytes() for source in sources]
    outputs = json.loads((group / "manifest.json").read_text())["outputs"]
    assert {output.name for output in paths} == outputs.keys()
    assert paths[0].name == "foo.mp4" or paths[1].name == "foo.mp4"
    monkeypatch.setattr(video, "remux_video_lossless", lambda *a, **kw: pytest.fail("cache miss"))
    assert [prepare(source).upload_path for source in sources] == paths


def test_remux_rebuilds_ambiguous_v2_and_preserves_unowned_files(tmp_path, group, monkeypatch):
    source = tmp_path / "foo.ts"
    source.write_bytes(b"right")
    old = group / "foo.mp4"
    old.write_bytes(b"wrong")
    unowned = group / "foo.ts.mp4"
    unowned.write_bytes(b"unowned")
    entry = {"source_path": video.stable_path(source), "policy": "remux-v2",
             "size": source.stat().st_size, "mtime_ns": source.stat().st_mtime_ns}
    (group / "manifest.json").write_text(json.dumps({"outputs": {old.name: entry}}))

    def remux(source, output, **kwargs):
        output.write_bytes(source.read_bytes())
        return output

    monkeypatch.setattr(video, "remux_video_lossless", remux)
    result = prepare(source)
    assert result.upload_path.read_bytes() == b"right"
    assert old.read_bytes() == b"wrong"
    assert unowned.read_bytes() == b"unowned"


def test_cancel_after_remux_cleans_unpublished_output(tmp_path, group, monkeypatch):
    source = tmp_path / "foo.ts"
    source.write_bytes(b"source")
    stop = threading.Event()

    def remux(source, output, **kwargs):
        output.write_bytes(source.read_bytes())
        stop.set()
        return output

    monkeypatch.setattr(video, "remux_video_lossless", remux)
    with pytest.raises(TimeoutError):
        prepare(source, cancel_event=stop)
    assert not list(group.iterdir())
