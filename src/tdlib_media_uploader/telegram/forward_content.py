"""Build TDLib inputs for copied captions, text and authorized media re-uploads."""

from ..i18n import label as L
from .media_download import CONTENT_FILE_PATHS, media_file_info, fetch
from .rich_text import formatted


def destination(target):
    topic = target.get("forum_topic_id")
    return dict(
        chat_id=target["chat_id"],
        topic_id={"@type": "messageTopicForum", "forum_topic_id": topic}
        if topic
        else None,
    )


def caption(job, item, content):
    if "out" in item:
        return item["out"]
    if job.get("remove_caption"):
        return formatted("")
    return content.get("caption") or formatted("")


def spool_path(job, item):
    from ..config import paths
    from .media_download import sanitize_filename, CONTENT_EXTENSIONS
    import hashlib

    digest = hashlib.sha256(f"{job['id']}:{item['mid']}".encode()).hexdigest()[:24]
    name = item["name"] or str(item["mid"]) + CONTENT_EXTENSIONS.get(
        item["kind"], ".bin"
    )
    return paths.CACHE_DIR / "forward" / digest / sanitize_filename(name)


def stage(job, item, source, stop):
    # Keep an independent inputFileLocal until the asynchronous send settles.
    # TDLib's download cache can evict a file or assign it an unrelated filename.
    from ..media.artifact_cache import atomic_artifact
    from ..core.filesystem import is_link_or_junction

    path = spool_path(job, item)
    path.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(path.parent) or is_link_or_junction(path.parent.parent):
        raise OSError("Invalid forward cache directory")
    with atomic_artifact(path, suffix=".part") as temporary:
        with source.open("rb") as src, temporary.open("xb") as dst:
            while block := src.read(1024**2):
                if stop():
                    raise InterruptedError
                dst.write(block)
        if temporary.stat().st_size != (item["size"] or source.stat().st_size):
            raise OSError(L("文件大小已变化", "File size changed"))
    return path


def discard(job, item):
    if not job.get("fallback") or item["kind"] == "messageText":
        return
    from ..core.filesystem import is_link_or_junction

    path = spool_path(job, item)
    try:
        if (
            not path.parent.exists()
            or is_link_or_junction(path.parent)
            or is_link_or_junction(path.parent.parent)
        ):
            return
        path.unlink(missing_ok=True)
        path.parent.rmdir()
    except OSError:
        pass


def content_for(job, item, raw, mode, client, stop, report):
    content = raw["content"]
    kind = item["kind"]
    if kind == "messageText":
        return {
            "@type": "inputMessageText",
            "text": item.get("out") or content["text"],
            "link_preview_options": {
                "@type": "linkPreviewOptions",
                "is_disabled": True,
            },
        }
    text = caption(job, item, content)
    above = bool(content.get("show_caption_above_media"))
    if mode == "copy" and not item["album"] and not item.get("bundle"):
        return {
            "@type": "inputMessageForwarded",
            "from_chat_id": raw["chat_id"],
            "message_id": item["mid"],
            "copy_options": {
                "@type": "messageCopyOptions",
                "send_copy": True,
                "replace_caption": "out" in item or job.get("remove_caption", False),
                "new_caption": text,
                "new_show_caption_above_media": above,
            },
        }
    info = media_file_info(raw)
    if not info or not info["file_id"]:
        raise ValueError(
            L("此类消息无法重新上传", "Cannot re-upload this type of message")
        )
    if mode == "copy":
        source = {"@type": "inputFileId", "id": info["file_id"]}
    else:
        path = fetch(
            client,
            info,
            stop,
            report,
            lambda n: report(f"#{item['mid']} · {n / 2**20:.1f} MiB"),
            job=job, item=item,
        )
        path = stage(job, item, path, stop)
        source = {"@type": "inputFileLocal", "path": str(path)}
    # TDLib 1.8.72 uses nested inputPhoto, inputVideo, etc. in InputMessageContent.
    key = "photo" if kind == "messagePhoto" else CONTENT_FILE_PATHS[kind][0]
    media = {"@type": "input" + kind[7:], key: source}
    data = {"@type": "inputMessage" + kind[7:], key: media, "caption": text}
    descriptor = content[key]
    if kind == "messagePhoto":
        descriptor = max(
            descriptor["sizes"], key=lambda s: s.get("width", 0) * s.get("height", 0)
        )
    if kind in {"messageVideo", "messageAnimation", "messagePhoto"}:
        media.update(
            width=descriptor.get("width", 0),
            height=descriptor.get("height", 0),
            added_sticker_file_ids=[],
        )
        data.update(
            show_caption_above_media=above, has_spoiler=bool(content.get("has_spoiler"))
        )
    if kind not in {"messageDocument", "messagePhoto"}:
        media["duration"] = int(descriptor.get("duration") or 0)
    if kind == "messageVideo":
        media["supports_streaming"] = bool(descriptor.get("supports_streaming"))
    elif kind == "messageAudio":
        media.update(
            title=descriptor.get("title", ""), performer=descriptor.get("performer", "")
        )
    elif kind == "messageVoiceNote":
        media["waveform"] = descriptor.get("waveform", "")
    elif kind == "messageVideoNote":
        data.pop("caption")
        media["length"] = descriptor.get("length", 0)
    elif kind == "messageDocument":
        media["disable_content_type_detection"] = True
    return data


def build_request(client, job, batch, raws, mode, stop, report):
    dest = destination(job["target"])
    if mode == "forward" or mode == "copy" and not any("out" in i or i.get("bundle") for i in batch):
        return {
            "@type": "forwardMessages",
            **dest,
            "from_chat_id": job["source"]["chat_id"],
            "message_ids": [i["mid"] for i in batch],
            "send_copy": mode == "copy",
            "remove_caption": mode == "copy" and job.get("remove_caption", False),
        }
    if len(batch) > 1:
        kinds = {i["kind"] for i in batch}
        if (
            len(batch) > 10
            or not (batch[0]["album"] or batch[0].get("bundle"))
            or not (
                kinds <= {"messageVideo", "messagePhoto"}
                or kinds == {"messageDocument"}
                or kinds == {"messageAudio"}
            )
        ):
            raise ValueError(L("不能保持此相册的分组", "Cannot preserve this album"))
    payloads = [
        content_for(job, i, raw, mode, client, stop, report)
        for i, raw in zip(batch, raws)
    ]
    if len(payloads) == 1:
        return {"@type": "sendMessage", **dest, "input_message_content": payloads[0]}
    if all(i["kind"] in {"messageVideo", "messagePhoto"} for i in batch):
        above = any(p.get("show_caption_above_media") for p in payloads)
        for payload in payloads:
            payload["show_caption_above_media"] = above
    return {"@type": "sendMessageAlbum", **dest, "input_message_contents": payloads}
