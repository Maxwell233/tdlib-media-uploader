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
