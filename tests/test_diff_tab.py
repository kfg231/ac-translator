import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ac_translator.core import snapshot
from ac_translator.ui.diff_tab import DiffTab


def test_old_version_follows_new_save(monkeypatch):
    app = QApplication.instance() or QApplication([])
    shots = [snapshot.Snapshot(n, n, n, "full") for n in ("A", "B")]
    monkeypatch.setattr(snapshot, "list_snapshots", lambda: list(shots))
    tab = DiffTab(lambda: None)
    tab.reload_versions()
    assert tab.old_box.currentData() == "A"

    shots.append(snapshot.Snapshot("C", "C", "C", "full"))
    tab.reload_versions()
    assert tab.old_box.currentData() == "B"

    tab.old_box.setCurrentIndex(0)  # 版が増えなければ、選んだものを保つ
    tab.reload_versions()
    assert tab.old_box.currentData() == "A"
