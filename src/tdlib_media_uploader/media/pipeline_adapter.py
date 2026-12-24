"""Typed call boundary for native media pipelines and older injected providers."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..core.compat import call_supported


class PipelineAdapter:
    def __init__(self, module: Any, kind: str):
        self.module = module
        self.kind = kind
        self.native = f"{__package__}.{kind}_pipeline"

    def _invoke(self, fn: Callable, args: tuple, **kwargs):
        if getattr(fn, "__module__", None) == self.native:
            return fn(*args, **kwargs)
        return call_supported(fn, args, **kwargs)

    def scan(self, root: Path, cancel_event, *, photo_dates=None):
        fn = getattr(
            self.module,
            {
                "image": "scan_images",
                "video": "scan_videos",
                "mixed": "scan_mixed_groups",
            }[self.kind],
        )
        opts = {"cancel_event": cancel_event}
        if self.kind == "image":
            opts["photo_dates"] = photo_dates
        elif self.kind == "video" and getattr(fn, "__module__", None) != self.native:
            opts["source_root"] = root
        return self._invoke(fn, (), **opts)

    def plans(self, items: Sequence, *, state, **kwargs) -> Sequence[dict]:
        return self._invoke(
            self.module.build_album_plans, (items,), state=state, **kwargs
        )

    def preflight(
        self, items: Sequence, *, ui, cancel_event, executor
    ) -> Sequence[dict]:
        name = {
            "image": "preflight_images",
            "video": "preflight_videos",
            "mixed": "preflight_mixed",
        }[self.kind]
        fn = getattr(self.module, name, None)
        if not callable(fn):
            return ()
        return self._invoke(
            fn, (items,), ui=ui, cancel_event=cancel_event, executor=executor
        )

    def build(self, items: Sequence, caption: str, *, ui, cancel_event, **options):
        fn = getattr(self.module, f"build_{self.kind}_contents")
        return self._invoke(
            fn, (items, caption), ui=ui, cancel_event=cancel_event, **options
        )
