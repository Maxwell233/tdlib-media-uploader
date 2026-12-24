"""Validate generated TDLib input and summarize malformed requests."""

from ..i18n import tr
import json
from pathlib import Path


class InvalidTDLibInputPayload(ValueError):
    """A generated InputMessageContent does not match TDLib's schema."""


def _iter_local_input_paths(value):
    """Yield every ``inputFileLocal`` path contained in a TDLib payload."""

    if isinstance(value, dict):
        if value.get("@type") == "inputFileLocal":
            yield value.get("path")
            return
        for nested in value.values():
            yield from _iter_local_input_paths(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _iter_local_input_paths(nested)


_TDLIB_INPUT_FILE_TYPES = frozenset(
    {
        "inputFileLocal",
        "inputFileId",
        "inputFileRemote",
        "inputFileGenerated",
    }
)


def _safe_payload_summary(value, *, _depth: int = 0):
    """Return a bounded, secret-free summary suitable for application logs."""

    if _depth > 8:
        return "<nested payload truncated>"
    if isinstance(value, dict):
        result = {}
        payload_type = value.get("@type")
        if payload_type is not None:
            result["@type"] = str(payload_type)
        for key, nested in value.items():
            if key == "@type":
                continue
            if key in {"path", "original_path", "conversion"}:
                if isinstance(nested, (str, Path)):
                    text = str(nested)
                    if key == "path":
                        try:
                            source = Path(text)
                            exists = source.is_file()
                            result[key] = {
                                "value": text,
                                "exists": exists,
                                "size": source.stat().st_size if exists else None,
                            }
                        except (OSError, TypeError, ValueError):
                            result[key] = {"value": text, "exists": False, "size": None}
                    else:
                        result[key] = text
                else:
                    result[key] = repr(nested)
            elif key == "caption" and isinstance(nested, dict):
                text = nested.get("text", "")
                result[key] = {
                    "@type": nested.get("@type"),
                    "length": len(str(text)) if text is not None else 0,
                    "entities": len(nested.get("entities") or []),
                }
            elif isinstance(nested, (dict, list, tuple)):
                result[key] = _safe_payload_summary(nested, _depth=_depth + 1)
            elif isinstance(nested, (str, int, float, bool)) or nested is None:
                result[key] = nested
            else:
                result[key] = repr(nested)
        return result
    if isinstance(value, (list, tuple)):
        return [_safe_payload_summary(item, _depth=_depth + 1) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def _payload_source_label(items, index: int, content) -> str:
    """Get a useful source filename without assuming a particular item shape."""

    if isinstance(items, (list, tuple)) and index < len(items):
        item = items[index]
        raw = item.get("path") if isinstance(item, dict) else item
        if raw:
            return str(raw)
    for raw_path in _iter_local_input_paths(content):
        if raw_path:
            return str(raw_path)
    return tr("<未提供源文件>")


def _invalid_payload(
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    actual,
    content,
) -> InvalidTDLibInputPayload:
    summary = json.dumps(
        _safe_payload_summary(content),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return InvalidTDLibInputPayload(
        tr('TDLib InputMessageContent 无效：content index={0}, content_type={1}, source={2}, field={3}, actual={4}, summary={5}').format(index + 1, content_type or '<missing>', source, field, f'{actual!r}', summary)
    )


def _validate_input_file(
    value,
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    content,
) -> None:
    if not isinstance(value, dict):
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=field,
            actual=value,
            content=content,
        )
    file_type = value.get("@type")
    if file_type not in _TDLIB_INPUT_FILE_TYPES:
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=f"{field}.@type",
            actual=file_type,
            content=content,
        )
    if file_type == "inputFileLocal":
        path = value.get("path")
        if not isinstance(path, (str, Path)) or not str(path).strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.path",
                actual=path,
                content=content,
            )
    elif file_type == "inputFileId":
        file_id = value.get("id")
        if isinstance(file_id, bool) or not isinstance(file_id, int):
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.id",
                actual=file_id,
                content=content,
            )
    elif file_type == "inputFileRemote":
        remote_id = value.get("id")
        if not isinstance(remote_id, str) or not remote_id.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.id",
                actual=remote_id,
                content=content,
            )
    elif file_type == "inputFileGenerated":
        original_path = value.get("original_path")
        conversion = value.get("conversion")
        if not isinstance(original_path, str) or not original_path.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.original_path",
                actual=original_path,
                content=content,
            )
        if not isinstance(conversion, str) or not conversion.strip():
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.conversion",
                actual=conversion,
                content=content,
            )


def _validate_input_thumbnail(
    value,
    *,
    index: int,
    content_type: str,
    source: str,
    field: str,
    content,
) -> None:
    if not isinstance(value, dict) or value.get("@type") != "inputThumbnail":
        raise _invalid_payload(
            index=index,
            content_type=content_type,
            source=source,
            field=f"{field}.@type",
            actual=value,
            content=content,
        )
    _validate_input_file(
        value.get("thumbnail"),
        index=index,
        content_type=content_type,
        source=source,
        field=f"{field}.thumbnail",
        content=content,
    )
    for dimension in ("width", "height"):
        raw = value.get(dimension)
        if raw is not None and (isinstance(raw, bool) or not isinstance(raw, int) or raw < 0):
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{field}.{dimension}",
                actual=raw,
                content=content,
            )


def validate_input_message_contents(contents, *, items=None) -> None:
    """Validate generated photo/video content before any journal/request.

    This checks the TDLib object shape and required InputFile types.  Local
    path existence is checked separately by ``_validate_local_input_paths`` so
    a disappearing file keeps its more actionable FileNotFoundError and can be
    diagnosed as a source race.
    """

    if not isinstance(contents, (list, tuple)) or not contents:
        raise InvalidTDLibInputPayload(
            tr("TDLib InputMessageContent 无效：contents 必须是非空列表")
        )
    for index, content in enumerate(contents):
        content_type = content.get("@type") if isinstance(content, dict) else ""
        source = _payload_source_label(items, index, content)
        if content_type not in {"inputMessagePhoto", "inputMessageVideo"}:
            raise _invalid_payload(
                index=index,
                content_type=str(content_type or ""),
                source=source,
                field="@type",
                actual=content_type,
                content=content,
            )
        media_field, media_type = (
            ("photo", "inputPhoto") if content_type == "inputMessagePhoto" else ("video", "inputVideo")
        )
        media = content.get(media_field)
        if not isinstance(media, dict) or media.get("@type") != media_type:
            raise _invalid_payload(
                index=index,
                content_type=content_type,
                source=source,
                field=f"{media_field}.@type",
                actual=media,
                content=content,
            )
        _validate_input_file(
            media.get(media_field),
            index=index,
            content_type=content_type,
            source=source,
            field=f"{media_field}.{media_field}",
            content=content,
        )
        thumbnail = media.get("thumbnail")
        if thumbnail is not None:
            _validate_input_thumbnail(
                thumbnail,
                index=index,
                content_type=content_type,
                source=source,
                field=f"{media_field}.thumbnail",
                content=content,
            )
        if content_type == "inputMessageVideo":
            cover = media.get("cover")
            if cover is not None:
                _validate_input_file(
                    cover,
                    index=index,
                    content_type=content_type,
                    source=source,
                    field="video.cover",
                    content=content,
                )
