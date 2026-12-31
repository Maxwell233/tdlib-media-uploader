# -*- coding: utf-8 -*-
"""Regression tests for multi-file upload selection and preview skip checkboxes."""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt

from tdlib_media_uploader.core.filesystem import stable_path
from tdlib_media_uploader.core.models import AlbumPlan, FileSnapshot, MediaItem, ScanResult
from tdlib_media_uploader.gui import integration
from tdlib_media_uploader.gui.pages.upload import UploadPage, UploadPageServices, VideoPage
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.upload.queue import UploadTask

from conftest import TARGET, media


def _services(tmp_path, *, file_dialog_class=None):
    return UploadPageServices(
        config_getter=lambda _name, default=None: default,
        target_getter=lambda _kind: dict(TARGET),
        path_text=lambda value: str(value or ""),
        project_dir=tmp_path,
        file_dialog_class=file_dialog_class,
    )


def test_browse_files_selects_multiple_and_resets_on_directory(qt_app, tmp_path):
    root = tmp_path / "media"
    root.mkdir()
    files = [root / f"clip_{i}.mp4" for i in range(3)]
    for path in files:
        path.write_bytes(b"dummy")
    calls = []

    class FakeFileDialog:
        @staticmethod
        def getOpenFileNames(*args, **kwargs):
            calls.append("files")
            return ([str(path) for path in files], "")

        @staticmethod
        def getExistingDirectory(*args, **kwargs):
            calls.append("dir")
            return str(root)

    page = VideoPage(services=_services(tmp_path, file_dialog_class=FakeFileDialog),
                     preferences=UiPreferences(tmp_path / "prefs.json"))
    emitted = []
    page.files_selected.connect(lambda kind, paths: emitted.append((kind, list(paths))))
    page.files_button.click()

    assert calls == ["files"]
    assert emitted == [("video", [str(path) for path in files])]
    assert page.source_edit.text() == str(root)
    assert page.scan_button.text() == "扫描选中文件"
    page.scan_button.click()
    assert len(emitted) == 2

    page.browse_button.click()
    assert calls == ["files", "dir"]
    assert page._selected_files == ()
    assert page.scan_button.text() == "扫描目录"
    page.close()


def test_scan_v2_filters_unselected_items(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    first, second = root / "a.mp4", root / "b.mp4"
    for path in (first, second):
        path.write_bytes(b"dummy")
    items = tuple(
        MediaItem(path, root, "video", FileSnapshot(str(path), 5, 1))
        for path in (first, second)
    )
    captured = {}

    class FakeStrategy:
        def scan(self, source_root, *, cancel_token, event_sink):
            return ScanResult(items=items)

        def build_plans(self, scan_result, *, target, state=None):
            captured["items"] = tuple(scan_result.items)
            return ()

    monkeypatch.setattr(integration, "_strategy", lambda *_args, **_kwargs: FakeStrategy())
    monkeypatch.setattr(
        integration, "_load_pipeline",
        lambda *_args, **_kwargs: SimpleNamespace(
            UploadState=lambda **_kwargs: SimpleNamespace(path="")
        ),
    )
    bundle = integration.scan_v2(
        "video", source_root=root, target=dict(TARGET), selected_files=[first]
    )
    assert captured["items"] == (items[0],)
    assert bundle.scan_result.items == (items[0],)


def _check_index(page, row):
    source = page._preview_model.createIndex(row.position, 4, row)
    return page._preview_filter.mapFromSource(source)


def _preview_result(tmp_path, *, count=3):
    root = tmp_path / "src"
    root.mkdir()
    paths = [root / f"photo_{idx}.jpg" for idx in range(count)]
    for path in paths:
        path.write_bytes(b"dummy")
    items = tuple(media(path, root, "image") for path in paths)
    plan = AlbumPlan("alb-1", "image", root, "group", 1, items, items, "组标题", TARGET)
    return {
        "kind": "image",
        "source_dir": str(root),
        "target": dict(TARGET),
        "plans": (plan,),
        "groups": ({
            "label": "group",
            "date_group": False,
            "items": [{"path": str(path)} for path in paths],
            "album_plans": [{
                "key": plan.key,
                "number": plan.number,
                "caption": {"text": plan.caption, "base_label": plan.caption, "custom_text": ""},
                "items": [{"path": str(path), "scan_size": 5, "scan_mtime_ns": 1} for path in paths],
                "pending_items": [{"path": str(path), "scan_size": 5, "scan_mtime_ns": 1} for path in paths],
            }],
        },),
    }


def test_preview_select_all_none_and_single_file_skip(qt_app, tmp_path):
    page = UploadPage("image", services=_services(tmp_path),
                      preferences=UiPreferences(tmp_path / "prefs.json"))
    result = _preview_result(tmp_path)
    page.set_result(result)
    assert page.result["pending_files"] == 3
    assert page.start_button.isEnabled()
    assert page.select_all_button.isEnabled() and page.select_none_button.isEnabled()
    assert page.tree.model().columnCount() == 5
    assert page.tree.model().headerData(4, Qt.Orientation.Horizontal) == "选择"

    page.select_none_button.click()
    assert page.result["pending_files"] == 0
    assert page.result["skipped_files"] == 3
    assert len(page.result["skipped_file_keys"]) == 3
    assert not page.start_button.isEnabled()
    album_idx = _check_index(page, page._album_rows["alb-1"])
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked

    page.select_all_button.click()
    assert page.result["pending_files"] == 3
    assert page.result["skipped_file_keys"] == ()
    assert page.start_button.isEnabled()
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked

    page.tree.expandAll()
    file_row = page._file_rows[stable_path(result["source_dir"] + "/photo_1.jpg")]
    file_idx = _check_index(page, file_row)
    assert file_idx.model().setData(
        file_idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 2
    assert page.result["skipped_file_keys"] == (stable_path(result["source_dir"] + "/photo_1.jpg"),)
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.PartiallyChecked

    config = SimpleNamespace(IMAGE_ALBUM_SIZE=10, API_HASH="private")
    task = UploadTask.from_preview("image", page.result, config)
    assert len(task.plans) == 1
    assert len(task.plans[0].pending_items) == 2
    assert all("photo_1.jpg" not in str(item.path) for item in task.plans[0].pending_items)
    page.close()


def test_no_legacy_skip_group_button_or_context_action(qt_app, tmp_path, monkeypatch):
    """「跳过该组」已由「选择」勾选列取代，工具栏与右键菜单不再提供重复入口。"""
    page = UploadPage("image", services=_services(tmp_path),
                      preferences=UiPreferences(tmp_path / "prefs.json"))
    page.set_result(_preview_result(tmp_path))
    assert not hasattr(page, "toggle_skip_button")

    seen_actions = []

    class FakeMenu:
        def __init__(self, _parent=None):
            self._actions = []

        def addAction(self, text):
            action = SimpleNamespace(text=lambda: text, setEnabled=lambda _value: None)
            self._actions.append(action)
            return action

        def addSeparator(self):
            return None

        def exec(self, _pos):
            seen_actions.extend(action.text() for action in self._actions)
            return None

    monkeypatch.setattr("tdlib_media_uploader.gui.pages.upload.QMenu", FakeMenu)
    album_row = page._album_rows["alb-1"]
    idx = page._preview_filter.mapFromSource(page._preview_model.index_for_row(album_row))
    page.tree.setCurrentIndex(idx)
    page._show_tree_context_menu(page.tree.visualRect(idx).center())
    assert "编辑标题" in seen_actions
    assert not any("跳过" in text or "恢复此 Album" in text for text in seen_actions)
    page.close()


def test_group_checkbox_and_selection_share_one_state(qt_app, tmp_path):
    """整组勾选 / 全选全不选 / 文件复选框必须共享同一套跳过状态，不得互相覆盖。"""
    page = UploadPage("image", services=_services(tmp_path),
                      preferences=UiPreferences(tmp_path / "prefs.json"))
    result = _preview_result(tmp_path)
    page.set_result(result)
    album_row = page._album_rows["alb-1"]
    album_idx = _check_index(page, album_row)

    page.select_none_button.click()
    assert page.result["pending_files"] == 0
    assert page.result["skipped_album_keys"] == ("alb-1",)
    assert len(page.result["skipped_file_keys"]) == 3
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked

    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 3
    assert page.result["skipped_album_keys"] == ()
    assert page.result["skipped_file_keys"] == ()
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked

    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 0
    assert page.result["skipped_album_keys"] == ("alb-1",)
    assert len(page.result["skipped_file_keys"]) == 3
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked

    page.select_all_button.click()
    assert page.result["pending_files"] == 3
    assert page.result["skipped_album_keys"] == ()
    assert page.result["skipped_file_keys"] == ()
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    page.close()


def test_partial_file_skip_and_group_checkbox_compatible(qt_app, tmp_path):
    """部分文件跳过后再整组跳过/恢复，不得残留文件级跳过。"""
    page = UploadPage("image", services=_services(tmp_path),
                      preferences=UiPreferences(tmp_path / "prefs.json"))
    result = _preview_result(tmp_path)
    page.set_result(result)
    album_row = page._album_rows["alb-1"]
    album_idx = _check_index(page, album_row)
    page.tree.expandAll()
    file_row = page._file_rows[stable_path(result["source_dir"] + "/photo_1.jpg")]
    assert _check_index(page, file_row).model().setData(
        _check_index(page, file_row), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 2
    assert page.result["skipped_album_keys"] == ()
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.PartiallyChecked

    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 0
    assert page.result["skipped_album_keys"] == ("alb-1",)
    assert len(page.result["skipped_file_keys"]) == 3

    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 3
    assert page.result["skipped_album_keys"] == ()
    assert page.result["skipped_file_keys"] == ()
    assert album_idx.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    page.close()


def test_album_checkbox_cascades_to_files_and_restores(qt_app, tmp_path):
    page = UploadPage("image", services=_services(tmp_path),
                      preferences=UiPreferences(tmp_path / "prefs.json"))
    result = _preview_result(tmp_path)
    page.set_result(result)
    album_idx = _check_index(page, page._album_rows["alb-1"])
    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 0
    assert page.result["skipped_albums"] == 1
    assert page.result["skipped_files"] == 3
    assert not page.start_button.isEnabled()

    assert album_idx.model().setData(
        album_idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
    )
    assert page.result["pending_files"] == 3
    assert page.result["skipped_albums"] == 0
    assert page.start_button.isEnabled()
    page.close()
