# -*- coding: utf-8 -*-
"""Enhanced v1.0: refreshed shell, three-step upload flow and transfer progress."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QFrame

from conftest import task_for
from tdlib_media_uploader.gui import theme
from tdlib_media_uploader.gui.components.sidebar import (
    COLLAPSED_WIDTH,
    EXPANDED_WIDTH,
    NavigationSidebar,
)
from tdlib_media_uploader.gui.components.steps import StepRail
from tdlib_media_uploader.gui.integration import GuiUploadProgress
from tdlib_media_uploader.gui.models import plan_dict
from tdlib_media_uploader.gui.pages.home import HomePage
from tdlib_media_uploader.gui.pages.task import TaskPage
from tdlib_media_uploader.gui.pages.upload import ImagePage
from tdlib_media_uploader.gui.preferences import UiPreferences


def test_theme_tokens_refreshed():
    assert theme.RADIUS["sm"] == 8 and theme.RADIUS["lg"] == 14
    assert theme.CONTROL_HEIGHT["md"] == 34
    assert theme.DARK_PALETTE.bg_base == "#0e1017"
    assert theme.DARK_PALETTE.bg_sidebar == "#12151f"
    assert theme.DARK_PALETTE.accent_fill == "#285fe0"
    stylesheet = theme.build_stylesheet(theme.DARK_PALETTE)
    assert "QFrame#sidebarRail" not in stylesheet
    assert "QFrame#topBar" not in stylesheet


def test_sidebar_is_narrower_and_rail_paints(qt_app, tmp_path):
    sidebar = NavigationSidebar(preferences=UiPreferences(tmp_path / "theme.json"))
    # Expanded 192px mode was retired: rail starts at 72px and stays 72px.
    assert EXPANDED_WIDTH == 192
    assert COLLAPSED_WIDTH == 72 and sidebar.width() == COLLAPSED_WIDTH
    sidebar.set_collapsed(True)
    assert sidebar.width() == COLLAPSED_WIDTH
    sidebar.resize(COLLAPSED_WIDTH, 620)
    sidebar.show()
    qt_app.processEvents()
    assert not sidebar.grab().isNull()
    sidebar.set_collapsed(False)
    sidebar.resize(EXPANDED_WIDTH, 620)
    sidebar.setCurrentRow(1)
    qt_app.processEvents()
    assert sidebar.width() == COLLAPSED_WIDTH and sidebar.is_collapsed()


def test_overview_quick_actions_and_new_header(qt_app):
    page = HomePage()
    page.resize(1000, 720)
    page.show()
    qt_app.processEvents()
    actions = []
    page.open_upload.connect(lambda: actions.append("upload"))
    page.open_inflight.connect(lambda: actions.append("inflight"))
    page.open_history.connect(lambda: actions.append("history"))
    page.open_settings.connect(lambda: actions.append("settings"))
    page.upload_button.click()
    page.inflight_button.click()
    page.history_button.click()
    page.settings_button.click()
    assert actions == ["upload", "inflight", "history", "settings"]
    assert isinstance(page.progress_row, QFrame)
    assert not page.progress_row.isVisible()
    page.set_task_running("video")
    assert page.progress_row.isVisible()


def _media_plan(tmp_path):
    task = task_for(tmp_path / "source")
    plan = plan_dict(task.plans[0], "image")
    return {
        "source_dir": str(task.source_root),
        "total_files": 1,
        "groups": [{"label": "sample", "items": plan["items"], "album_plans": [plan]}],
    }


def test_step_rail_widget_renders_all_states(qt_app):
    rail = StepRail([("一", "h1"), ("二", "h2"), ("三", "h3")])
    rail.resize(640, 56)
    rail.show()
    rail.set_current(0)
    assert [rail.state_text(i) for i in range(3)] == ["active", "todo", "todo"]
    rail.set_current(2, ["a", "b", "c"])
    qt_app.processEvents()
    assert [rail.state_text(i) for i in range(3)] == ["done", "done", "active"]
    assert not rail.grab().isNull()


def test_step_rail_connector_never_crosses_text(qt_app):
    rail = StepRail([
        ("选择目录", "BFG100000(@bfg100000)"),
        ("扫描预览", "扫描目录后在此预览"),
        ("确认入队", "加入队列后前往任务中心上传"),
    ])
    rail.resize(880, rail.sizeHint().height())
    centers, titles, hints, radius = rail._layout(QRectF(rail.rect()), 3)
    assert rail.height() == rail.sizeHint().height() == 86
    for center, title, hint in zip(centers, titles, hints):
        assert center.y() + radius < title.top()
        assert title.bottom() <= hint.top()
        assert hint.bottom() <= rail.height()
    for index in range(2):
        assert centers[index].y() == centers[index + 1].y()
        assert centers[index].x() + radius + 6 < centers[index + 1].x() - radius - 6


def test_toc_and_title_action_cards_are_pinned_outside_scroll(qt_app):
    from tdlib_media_uploader.gui.pages.toc import TocPage
    from tdlib_media_uploader.gui.pages.title_editor import TitlePage

    for page, button_name in ((TocPage(), "send_button"), (TitlePage(), "apply_button")):
        page.resize(1000, 520)
        page.show()
        qt_app.processEvents()
        button = getattr(page, button_name)
        assert button.isVisible()
        widget = button
        while widget is not None and widget is not page:
            assert widget is not page.scroll and widget is not page.scroll.widget()
            widget = widget.parentWidget()
        assert widget is page
        # The action button sits below the scroll viewport even in a short window.
        button_y = button.mapTo(page, button.rect().center()).y()
        assert button_y > page.scroll.height()


def test_upload_page_step_flow_tracks_source_scan_and_ready(qt_app, tmp_path):
    page = ImagePage()
    page.resize(1000, 720)
    page.show()
    qt_app.processEvents()
    page.source_edit.setText("")
    qt_app.processEvents()
    assert page.step_rail.state_text(0) == "active"

    page.source_edit.setText(str(tmp_path / "media"))
    qt_app.processEvents()
    assert page.step_rail.state_text(0) == "done"
    assert page.step_rail.state_text(1) == "active"

    page.set_scanning(True)
    qt_app.processEvents()
    assert page.step_rail.state_text(1) == "active"
    assert "扫描" in page.step_rail._hints[1]

    page.set_scanning(False)
    page.set_result(_media_plan(tmp_path))
    qt_app.processEvents()
    assert page.start_button.isEnabled()
    assert page.step_rail.state_text(0) == "done"
    assert page.step_rail.state_text(1) == "done"
    assert page.step_rail.state_text(2) == "active"

    page.clear_scan_result()
    qt_app.processEvents()
    assert page.step_rail.state_text(2) != "active"


def test_percent_payload_and_task_page_without_file_rows(qt_app, tmp_path):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"\0" * 100)
    payloads = []

    class Ui:
        def progress(self, **kwargs):
            payloads.append(kwargs)

        def album(self, **_kwargs):
            pass

        def finish(self):
            pass

    progress = GuiUploadProgress("video", ui=Ui())
    plan = SimpleNamespace(key="album-1", number=1, group_label="G", caption="", pending_items=[])
    items = [{"path": str(media), "scan_size": 100, "media_kind": "video"}]
    progress.begin_album(items, plan, 1)
    progress.handle_update({
        "@type": "updateFile",
        "file": {"id": 7, "local": {"path": str(media)}, "remote": {"uploaded_size": 50}},
    })
    progress.draw(force=True)
    payload = payloads[-1]
    entry = payload["files"][0]
    assert entry["name"] == "clip.mp4"
    assert entry["ratio"] == pytest.approx(0.5)
    assert entry["state"] == "uploading"

    page = TaskPage()
    page.resize(980, 720)
    page.show()
    assert not hasattr(page, "file_progress_panel")
    page.show_progress(payload)
    qt_app.processEvents()
    assert page.progress.value() == 500
    assert "速度" in page.metrics.text()

    progress.handle_update({
        "@type": "updateFile",
        "file": {"id": 7, "local": {"path": str(media)},
                 "remote": {"uploaded_size": 100, "is_uploading_completed": True}},
    })
    progress.draw(force=True)
    page.show_progress(payloads[-1])
    qt_app.processEvents()
    assert page.progress.value() == 1000
    assert payloads[-1]["files"][0]["state"] == "done"

    page.show_progress({"ratio": 1.0, "files": []})
    assert not hasattr(page, "file_progress_panel")
