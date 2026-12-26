# -*- coding: utf-8 -*-
"""Tests for on-demand full EXIF metadata inspection and export."""

import csv
import io
import json
from types import SimpleNamespace

import pytest

from tdlib_media_uploader.gui.dialogs.metadata_dialog import MetadataDialog
from tdlib_media_uploader.gui.pages.home import HomePage
from tdlib_media_uploader.media import metadata


SAMPLE_ROWS = [
    {
        "SourceFile": "D:/media/clip.mp4",
        "File:FileName": "clip.mp4",
        "File:FileSize": "12 MB",
        "QuickTime:CreateDate": "2026-12-20 10:11:12+0800",
        "QuickTime:Duration": "00:00:15",
        "Video:ImageWidth": "1920",
        "Video:ImageHeight": "1080",
        "Composite:GPSPosition": "39.9 N, 116.4 E",
        "EXIF:Make": "Apple",
        "EXIF:Model": "iPhone 16 Pro",
    }
]


def _sample_result():
    entries = metadata.flatten_exif_rows(SAMPLE_ROWS)
    return {
        "path": "D:/media/clip.mp4",
        "rows": SAMPLE_ROWS,
        "entries": entries,
        "summary": metadata.summarize_metadata(entries),
        "error": None,
    }


def test_flatten_and_summarize_exif_rows():
    result = _sample_result()
    assert len(result["entries"]) == 9
    assert all("group" in item and "tag" in item and "value" in item for item in result["entries"])
    summary = dict(result["summary"])
    assert summary["文件名"] == "clip.mp4"
    assert summary["相机型号"] == "iPhone 16 Pro"
    assert summary["GPS 位置"] == "39.9 N, 116.4 E"
    assert summary["拍摄时间"] == "2026-12-20 10:11:12+0800"


def test_format_metadata_export_json_csv_txt():
    result = _sample_result()
    parsed = json.loads(metadata.format_metadata_export(result, fmt="json"))
    assert parsed["path"] == "D:/media/clip.mp4"
    assert len(parsed["tags"]) == 9
    csv_text = metadata.format_metadata_export(result, fmt="csv")
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0] == ["分组", "标签", "值"]
    assert len(rows) == 10
    txt = metadata.format_metadata_export(result, fmt="txt")
    assert "相机型号：iPhone 16 Pro" in txt
    assert "EXIF:Model = iPhone 16 Pro" in txt


def test_read_full_metadata_invokes_exiftool_with_all_tags(tmp_path, monkeypatch):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"fake")
    tool = tmp_path / "exiftool.exe"
    tool.write_bytes(b"fake")
    monkeypatch.setattr(metadata, "exiftool_path", lambda: tool)
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["stdin"] = kwargs.get("input")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(SAMPLE_ROWS, ensure_ascii=False),
            stderr="",
        )

    monkeypatch.setattr(metadata.subprocess, "run", fake_run)
    result = metadata.read_full_metadata(target)
    assert result["error"] is None
    assert dict(result["summary"])["文件名"] == "clip.mp4"
    assert "-time:all" not in captured["command"]
    assert "-a" in captured["command"] and "-G1" in captured["command"]
    assert captured["stdin"].strip() == str(target)


def test_read_full_metadata_reports_missing_tool_or_file(tmp_path, monkeypatch):
    monkeypatch.setattr(metadata, "exiftool_path", lambda: None)
    assert "找不到 ExifTool" in metadata.read_full_metadata(tmp_path / "a.mp4")["error"]
    tool = tmp_path / "exiftool.exe"
    tool.write_bytes(b"fake")
    monkeypatch.setattr(metadata, "exiftool_path", lambda: tool)
    assert "文件不存在" in metadata.read_full_metadata(tmp_path / "missing.mp4")["error"]


def test_metadata_dialog_populates_filters_and_exports(qt_app, tmp_path, monkeypatch):
    result = _sample_result()
    dialog = MetadataDialog(reader=lambda path: result)
    dialog.path_edit.setText("D:/media/clip.mp4")
    dialog._read()

    assert dialog.table.rowCount() == 9
    assert dialog.export_json_button.isEnabled()
    assert "iPhone 16 Pro" in dialog.status_label.text() or "9 项标签" in dialog.status_label.text()

    dialog.filter_edit.setText("GPSPosition")
    visible = [row for row in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(row)]
    assert len(visible) == 1
    dialog.filter_edit.setText("")
    assert dialog.count_label.text() == "9 / 9 项"

    target = tmp_path / "export.csv"
    monkeypatch.setattr(
        "tdlib_media_uploader.gui.dialogs.metadata_dialog.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(target), "CSV 文件 (*.csv)"),
    )
    dialog._export("csv")
    assert target.exists()
    assert "相机型号" not in target.read_text(encoding="utf-8-sig")
    assert "EXIF,Model,iPhone 16 Pro" in target.read_text(encoding="utf-8-sig")
    dialog.close()


def test_home_page_exposes_metadata_shortcut(qt_app):
    page = HomePage()
    assert hasattr(page, "metadata_button")
    called = []
    page.open_metadata.connect(lambda: called.append(True))
    page.metadata_button.click()
    assert called == [True]
    page.close()
