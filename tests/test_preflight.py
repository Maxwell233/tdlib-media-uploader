from tdlib_media_uploader.upload import PreflightStatus, preflight_items

from conftest import media


def test_mapping_checker_classifies_boolean_and_enum_decisions(tmp_path):
    results = [
        {"ready": True, "reason": "stable"},
        {"ready": False, "reason": "busy"},
        {"status": PreflightStatus.FAILED, "reason": "unreadable"},
    ]
    items = []
    for index in range(len(results)):
        path = tmp_path / f"{index}.jpg"
        path.write_bytes(b"photo")
        items.append(media(path, tmp_path, "image"))

    choices = dict(zip((item.path for item in items), results, strict=True))
    result = preflight_items(items, lambda item: choices[item.path])
    assert result.ready_items == (items[0],)
    assert result.deferred_items == (items[1],)
    assert result.failed_items == (items[2],)
    assert result.reasons == tuple((str(path), value["reason"]) for path, value in choices.items())


def test_checker_cancellation_does_not_classify_source_as_busy_or_failed(tmp_path):
    from tdlib_media_uploader.upload.engine import UploadCancelled

    path = tmp_path / "source.jpg"
    path.write_bytes(b"photo")
    item = media(path, tmp_path, "image")

    def cancel_during_check(item):
        raise UploadCancelled("cancel during preflight")

    result = preflight_items((item,), cancel_during_check)
    assert result.cancelled
    assert result.original_items == (item,)
    assert not (result.ready_items or result.failed_items or result.deferred_items or result.reasons)
