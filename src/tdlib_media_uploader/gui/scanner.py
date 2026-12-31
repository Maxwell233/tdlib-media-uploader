"""Connect the media strategy scan to the preview page."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ..config import paths as runtime_paths
from ..config.paths import check_media_source
from . import config_service
from .config_service import get_config, source_root_for, target_for
from .models import scan_result as preview_result
from .tools import require_kind


def scan_result(
    kind: str,
    progress_callback=None,
    cancel_event=None,
    *,
    config=None,
    source_root=None,
    target=None,
    selected_files: Sequence[Path | str] | None = None,
) -> dict:
    """Scan the configured source and render its Album plans."""
    kind = require_kind(kind)
    if config is None:
        config = get_config()
    if config is None:
        raise RuntimeError(config_service._CONFIG_ERROR or "配置不可用。")

    from .integration import scan_v2

    root = source_root_for(kind) if source_root is None else source_root
    check_media_source(root, getattr(config, "STAGING_DIR", None), resolve=True)
    bundle = scan_v2(
        kind,
        source_root=root,
        target=target_for(kind) if target is None else target,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
        config=config,
        runtime_paths=runtime_paths,
        selected_files=selected_files,
    )
    return preview_result(bundle, cancel_event=cancel_event)
