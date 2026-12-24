"""Language selection, translation completeness and stable persisted values."""

import ast
from collections import Counter
import os
from pathlib import Path
import re
import subprocess
import sys
import pytest

from conftest import task_for
from tdlib_media_uploader import i18n
from tdlib_media_uploader.english import ENGLISH
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.upload.queue import UploadTask


def test_catalog_preserves_fields():
    for source, translation in ENGLISH.items():
        assert translation.strip(), source
        assert Counter(re.findall(r"{[0-9]+}", source)) == Counter(
            re.findall(r"{[0-9]+}", translation)
        ), source
    for path in Path(i18n.__file__).parent.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "tr"
                and isinstance(node.args[0], ast.Constant)
            ):
                assert node.args[0].value in ENGLISH, (path, node.lineno)


def test_persistence_and_queue_language(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "_language", "zh_CN")
    settings = UiPreferences(tmp_path / "prefs.json")
    assert i18n.select_language(settings.language, "zh-Hans") == "zh_CN"
    task = task_for(tmp_path / "文件", caption="已完成")
    settings.save_language("en")
    settings.save_close_to_tray(True)
    again = UiPreferences(settings.path)
    assert i18n.select_language(again.language, "zh_CN") == "en"
    assert i18n.tr("已完成") == "Completed"
    assert UploadTask.from_record(task.to_record()) == task
    assert task.plans[0].caption == "已完成"
    again.save_language("auto")
    assert UiPreferences(settings.path).language == "auto"
    assert i18n.select_language("auto", "de_DE") == "en"
    assert i18n.select_language("zh_CN", "en_US") == "zh_CN"
    with pytest.raises(ValueError):
        settings.save_language("invalid")


def test_english_ui_in_fresh_process(tmp_path):
    # Load module-level display labels after selecting English, as the frozen app does.
    script = r"""
from pathlib import Path
import sys
from tdlib_media_uploader.i18n import select_language
from tdlib_media_uploader.config import paths
paths.DATA_DIR=Path(sys.argv[1])
paths.CONFIG_PATH=paths.DATA_DIR/"config.toml"
paths.HISTORY_PATH=paths.DATA_DIR/"history.json"
select_language("en","zh_CN")
from PySide6.QtWidgets import QApplication,QMessageBox
from tdlib_media_uploader.gui.main_window import MainWindow
from tdlib_media_uploader.gui.preferences import UiPreferences
from tdlib_media_uploader.gui.theme import initialize_theme
app=QApplication([])
prefs=UiPreferences()
initialize_theme(app,prefs)
w=MainWindow(preferences=prefs)
w.show()
for index in set(w.sidebar_rows.values()):
    w.sidebar.setCurrentRow(index)
    app.processEvents()
assert w.tray.button.text()=="Hide to tray"
assert w.nav_sidebar.NAV_ITEMS[0][0]=="Overview"
page=w.messages_page
assert page.kind.currentText()=="All media" and page._settings()["kind"]=="全部媒体"
page.kind.setCurrentIndex(1)
page.policy.setCurrentIndex(1)
page.heading.setText("视频")
page._save_settings()
saved=page.records.list("settings")[0]
assert saved["kind"]=="视频" and saved["policy"]=="追加" and saved["heading"]=="视频"
page._load_settings(saved)
assert page.kind.currentText()=="Video" and page.policy.currentText()=="Append"
QMessageBox.information=lambda *a:None
w.language_menu.actions()[-1].trigger()
assert UiPreferences().language=="zh_CN"
w.request_exit()
app.processEvents()
"""
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        PYTHONPATH=str(Path(i18n.__file__).parents[1]),
    )
    subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)], env=env, check=True, timeout=90
    )
