"""Common cancellation, transport and persistence adapters."""
from __future__ import annotations

from ..i18n import tr

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ..contracts import CancelToken, EventSink, UploadContext
from ..core.compat import call_supported as _call_supported
from ..core.models import (
    AlbumPlan,
    LogEvent,
    MediaItem,
)
from .planner import validate_plan
from .prefetch import _is_cancel_requested


class UploadCancelled(RuntimeError):
    """Cooperative cancellation before a send outcome is ambiguous."""

    cancelled = True


class _JournalProtectionError(RuntimeError):
    """An unsent attempt's protection could not be reliably removed."""


def _item_payload(item: MediaItem) -> dict[str, Any]:
    """Adapt a V2 item to the V1.9 state/journal dictionary boundary."""

    return {
        "path": item.path,
        "source_root": item.source_root,
        "scan_size": item.snapshot.size,
        "scan_mtime_ns": item.snapshot.mtime_ns,
        "media_kind": item.media_kind,
        "group_name": item.group_name,
        "month_key": item.month_key,
        "date_tag": item.date_tag,
        "capture_time": item.capture_time,
    }



def _is_cancel_error(error: BaseException, token: CancelToken) -> bool:
    return bool(getattr(error, "cancelled", False)) or _is_cancel_requested(token)


def _check_cancel(token: CancelToken) -> None:
    raiser = getattr(token, "raise_if_cancelled", None)
    if callable(raiser):
        try:
            raiser()
        except BaseException as error:
            if bool(getattr(error, "cancelled", False)) or _is_cancel_requested(token):
                raise UploadCancelled(str(error)) from error
            raise
    if _is_cancel_requested(token):
        raise UploadCancelled(tr("上传已取消"))


class UploadOperations:
    @staticmethod
    def _emit(sink: EventSink, event: Any) -> None:
        emit = getattr(sink, "emit", None)
        if callable(emit):
            try:
                emit(event)
            except Exception as error:
                from ..core.diagnostics import report_callback
                report_callback("upload", error)

    @staticmethod
    def _log(sink: EventSink, level: str, message: str) -> None:
        UploadOperations._emit(sink, LogEvent(level=level, message=message, source="upload-engine"))

    @staticmethod
    def _journal_call(
        journal: Any,
        method: str,
        *args: Any,
        target: Mapping[str, Any],
        **kwargs: Any,
    ) -> Any:
        function = getattr(journal, method)
        kwargs = dict(kwargs)
        kwargs["target"] = target
        return _call_supported(function, args, **kwargs)

    @staticmethod
    def _state_completed(state: Any, item: MediaItem) -> bool:
        function = getattr(state, "is_completed")
        return bool(_call_supported(function, (_item_payload(item),)))

    @staticmethod
    def _state_mark_completed(state: Any, items: Sequence[MediaItem], ids: Sequence[int]) -> None:
        function = getattr(state, "mark_album_completed")
        payloads = [_item_payload(item) for item in items]
        _call_supported(function, (payloads, ids))

    @staticmethod
    def _send(sender: Any, contents: Sequence[Mapping[str, Any]], plan: AlbumPlan, context: UploadContext, prepared_media=None) -> Any:
        function = getattr(sender, "send_contents", None)
        if not callable(function):
            function = getattr(sender, "send", None)
        if not callable(function) and callable(sender):
            function = sender
        if not callable(function):
            raise TypeError(tr("UploadEngine 需要 sender.send() 或 sender.send_contents()"))

        metadata = context.metadata
        rule = plan.filename_rule
        regenerate = rule and len(plan.pending_items) != rule[3]
        if regenerate:
            from ..core.album import caption_for_pending
            from ..core.caption_style import utf16_units
            new = caption_for_pending(plan)
            boundary = utf16_units(rule[0]) + int(bool(rule[0]))
            entities = []
            for item in plan.caption_entities:
                if item["offset"] < boundary:
                    entities.append(item)
                elif utf16_units(new) > boundary:
                    entities.append(dict(item, length=utf16_units(new) - boundary))
            plan = replace(plan, caption=new, caption_entities=tuple(entities))
        if (plan.caption_entities or regenerate) and contents:
            from ..telegram.rich_text import formatted

            # All three pipelines attach the frozen caption to the first actual media item.
            contents = ({**contents[0], "caption": formatted(plan.caption, plan.caption_entities)}, *contents[1:])
        return _call_supported(
            function,
            (tuple(contents),),
            target=context.target,
            plan=plan,
            context=context,
            caption_limit=metadata.get("caption_limit"),
            timeout=metadata.get("send_timeout"),
            prepared_media=prepared_media,
        )

    @staticmethod
    def _stage(stager: Any, plan: AlbumPlan, context: UploadContext) -> AlbumPlan:
        function = getattr(stager, "stage", None)
        if not callable(function):
            raise TypeError(tr("stager 必须提供 stage(plan) 方法"))
        staged = _call_supported(function, (plan,), context=context)
        effective = plan if staged is None else staged
        validate_plan(effective)
        if effective.key != plan.key or effective.kind != plan.kind:
            raise ValueError(tr("stager 不得改变 Album key 或媒体类型"))
        if len(effective.pending_items) != len(plan.pending_items):
            raise ValueError(tr("stager 不得改变 Album 项数"))
        return effective

    @staticmethod
    def _cleanup(
        stager: Any,
        plan: AlbumPlan,
        context: UploadContext,
        *,
        confirmed: bool,
    ) -> None:
        function = getattr(stager, "cleanup", None)
        if callable(function):
            _call_supported(function, (plan,), context=context, confirmed=confirmed)

    def _cleanup_unconfirmed_staging(
        self,
        plan: AlbumPlan,
        stager: Any,
        effective_plan: AlbumPlan | None,
        context: UploadContext,
        errors: list[str],
    ) -> None:
        if stager is None or effective_plan is None:
            return
        try:
            self._cleanup(stager, effective_plan, context, confirmed=False)
        except Exception as cleanup_error:
            errors.append(tr('Album {0} 暂存清理失败：{1}').format(plan.key, cleanup_error))

    def _cancel_prefetch(self, future, token, context):
        token.cancel()
        future.cancel()

        def cleanup(completed):
            if completed.cancelled():
                return
            try:
                unconsumed = completed.result()
            except Exception as error:
                self._log(context.event_sink, "WARNING", tr('清理未发送的预取 Album 失败：{0}').format(error))
                return
            try:
                if context.stager is not None and unconsumed.effective_plan is not None:
                    self._cleanup(context.stager, unconsumed.effective_plan, context, confirmed=False)
            except Exception as error:
                self._log(context.event_sink, "WARNING", tr('清理未发送的预取 Album 失败：{0}').format(error))
            try:
                if unconsumed.remote_album is not None:
                    unconsumed.remote_album.close()
            except Exception as error:
                self._log(context.event_sink, "WARNING", tr('取消未发送的预上传 Album 失败：{0}').format(error))

        future.add_done_callback(cleanup)
