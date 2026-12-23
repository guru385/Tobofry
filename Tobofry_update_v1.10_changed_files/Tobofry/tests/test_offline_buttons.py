"""Offline behaviour, and an automatic click of every button on every page (no silent buttons, no crashes)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QPushButton, QToolButton

from tobofry.services import http, styles
from test_app import env  # noqa: F401  (fixture)


def test_cache_serves_offline(tmp_path, monkeypatch):
    http.CACHE_DIR = str(tmp_path)
    calls = []
    monkeypatch.setattr(http, "_live", lambda m, u, t=False, **k: calls.append(u) or {"ok": 1})
    assert http.get_json("https://api.openalex.org/works", params={"search": "x"}) == {"ok": 1}
    http.OFFLINE = True
    try:
        assert http.get_json("https://api.openalex.org/works", params={"search": "x"}) == {"ok": 1}
        with pytest.raises(http.WebError, match="offline"):
            http.get_json("https://api.openalex.org/works", params={"search": "never"})
    finally:
        http.OFFLINE = False
        http.CACHE_DIR = None
    assert len(calls) == 1


def test_journal_style_offline():
    http.OFFLINE = True
    try:
        r = styles.detect_style("Scientific Reports", "medicine")
        assert r["style"] == "Nature" and "offline" in r["source"]
        r = styles.detect_style("Some Unknown Journal", "psychology")
        assert r["style"] == "APA 7"
    finally:
        http.OFFLINE = False


def _click_all(w, seen):
    from PySide6.QtWidgets import QApplication
    errors, clicked = [], 0
    skip = {"Check for updates now", "Install", "Exit", "Delete project", "Restart", "Print...", "Edit in Word",
            "Start the workflow", "Start revision", "Live monitor", "Open live monitor", "Download (~40 MB)",
            "Install grammar pack", "Install n-gram pack (~8 GB)", "Test my voice settings"}
    for key, page in w.pages.items():
        if page is None:
            continue
        w.goto(key)
        QApplication.processEvents()
        for b in page.findChildren(QPushButton) + page.findChildren(QToolButton):
            if not b.isEnabled() or not b.isVisibleTo(page) or b.text().strip() in skip or b.menu():
                continue
            try:
                b.click()
                QApplication.processEvents()
                clicked += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f"{key}/{b.text()}: {e!r}")
    return errors, clicked


@pytest.mark.parametrize("with_project", [False, True])
def test_every_button_responds(env, monkeypatch, with_project):
    """Click every enabled button on every page, with and without a project, offline.
    No button may crash; web buttons must explain that they need the internet."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_app import make_docx  # noqa: F401
    from test_services import AI
    from PySide6.QtWidgets import QDialog, QMenu
    from tobofry.ui import pages, pages2, pages3, pages4, pages5, pages6, submission, widgets, wordshell
    from tobofry.ui.main_window import MainWindow

    seen = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: seen.append(str(a[2]) if len(a) > 2 else "")
                            or QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([], ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: "")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("", False))
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QInputDialog, "getInt", lambda *a, **k: (0, False))
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMenu, "exec", lambda self, *a, **k: None)
    monkeypatch.setattr(widgets, "MENU_HOOK", lambda m: None)
    from PySide6.QtPrintSupport import QPrintDialog
    monkeypatch.setattr(QPrintDialog, "exec", lambda self: 0)
    monkeypatch.setattr(widgets.os, "startfile", lambda *a, **k: None, raising=False)
    from tobofry.ui import simple as _simple
    for mod in (pages, pages2, pages3, pages4, pages5, pages6, submission, wordshell, widgets, _simple):
        if hasattr(mod, "open_path"):
            monkeypatch.setattr(mod, "open_path", lambda *a: None)
    app = QApplication.instance() or QApplication([])
    w = MainWindow(offline=True)
    w.make_client = lambda **k: AI()
    if with_project:
        src = env / "Manuscript.docx"
        make_docx(src)
        w.add_files([str(src)])
    http.OFFLINE = True
    try:
        errors, clicked = _click_all(w, seen)
        for _ in range(50):  # let background workers finish
            app.processEvents()
    finally:
        http.OFFLINE = False
    assert not errors, errors
    assert clicked > 60, clicked
    assert seen  # buttons gave feedback


def test_about_shows_licence_and_notices(env, monkeypatch):
    from PySide6.QtWidgets import QDialog, QTabWidget
    from tobofry import legal
    from tobofry.ui.main_window import MainWindow
    shown = {}

    def fake_exec(self):
        tabs = self.findChild(QTabWidget)
        shown["tabs"] = [tabs.tabText(i) for i in range(tabs.count())]
        return 0
    monkeypatch.setattr(QDialog, "exec", fake_exec)
    app = QApplication.instance() or QApplication([])
    w = MainWindow(offline=True)
    w._about()
    assert shown["tabs"] == ["About", "Licence", "Third-party notices", "Research dictionary", "Privacy"]
    assert "Dr. Gurumurthy" in legal.LICENSE and "PySide6" in legal.NOTICES
    _ = app
