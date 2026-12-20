"""Simple layout, adding and deleting files, right-click menus everywhere, editing that sticks."""
import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from docx import Document


def _doc(p, extra=""):
    d = Document()
    d.add_paragraph("Introduction", style="Heading 1")
    d.add_paragraph("India has launched 104 satellites in a single mission in 2017 , which was a world record at the "
                    "time.Its space agency aims to achieve debris free missions by 2030." + extra)
    d.add_paragraph("The results was compared with earlier work, and the agreement was good.")
    d.save(p)
    return p


@pytest.fixture()
def win(tmp_path, monkeypatch):
    (tmp_path / "a" / "Tobofry").mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "a"))
    (tmp_path / "a" / "Tobofry" / "settings.json").write_text(json.dumps(
        {"auto_check_updates": False, "projects_root": str(tmp_path / "P"), "provider": "No AI (checks only)",
         "use_languagetool": False, "ui_layout": "simple"}))
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    msgs, menus = [], []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: msgs.append(a[2]) or QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: msgs.append(a[2]) or QMessageBox.StandardButton.Ok)
    from tobofry.ui import widgets

    def hook(menu):
        acts = []
        for a in menu.actions():
            if a.menu() is not None:
                acts += [x.text() for x in a.menu().actions()]
            if a.text():
                acts.append(a.text())
        menus.append(acts)
    monkeypatch.setattr(widgets, "MENU_HOOK", hook)
    from tobofry.services import http
    monkeypatch.setattr(http, "OFFLINE", True)
    from tobofry.ui.main_window import MainWindow
    w = MainWindow(offline=True)

    def pe(n=8):
        for _ in range(n):
            app.processEvents()
    return w, tmp_path, msgs, menus, pe


def test_layout_and_steps(win):
    w, tmp, msgs, menus, pe = win
    assert w.simple_mode and w.paper_bar.isVisible() is False or w.paper_bar.isVisibleTo(w)
    assert w.current_page_key() == "start"
    assert "Add your paper" in w.pages["start"].next_title.text()
    w.add_files([str(_doc(tmp / "Space.docx"))])
    assert w.current_page_key() == "document" and w.pages["document"].path
    w.goto("start")
    assert "Review your paper" in w.pages["start"].next_title.text()
    for i, (key, _) in enumerate(__import__("tobofry.ui.simple", fromlist=["STEPS"]).STEPS):
        w.paper_bar.steps[i].click()
        assert w.current_page_key() == key
    w.pages["start"]._toggle_done("review")
    w.goto("start")
    assert "references" in w.pages["start"].next_title.text().lower()
    w.goto("tools")
    w.goto("data")
    assert w.back_bar.isVisibleTo(w) and "More tools" in w.back_btn.text()
    w.set_layout("word")
    assert not w.paper_bar.isVisibleTo(w) and w.ribbon.isVisibleTo(w)
    w.set_layout("simple")
    assert w.paper_bar.isVisibleTo(w)


def test_add_delete_add_never_clashes(win):
    w, tmp, msgs, menus, pe = win
    a = _doc(tmp / "A.docx")
    b = _doc(tmp / "B.docx", " Extra.")
    u1 = w.add_files([str(a)])
    u2 = w.add_files([str(b)])
    u3 = w.add_files([str(a)])
    assert w.current_uid() == u3
    dp = w.pages["document"]
    assert Path(dp.path) == Path(w.db.get_upload(u3)["stored_path"])
    assert w.delete_version(u2)
    assert not any(u["id"] == u2 for u in w.db.list_uploads(w.current_pid))
    u4 = w.add_files([str(b)])
    ups = w.db.list_uploads(w.current_pid)
    paths = [u["stored_path"] for u in ups]
    assert len(set(paths)) == len(paths) == 3                       # no two versions share a file
    assert w.db.get_upload(u4)["version"] == 4
    # deleting the version that is open closes it and falls back to the newest remaining
    assert w.delete_version(u4)
    assert dp.path is None or Path(dp.path).exists()
    w.goto("document")
    assert dp.path and Path(dp.path).exists()
    w.add_files([str(tmp / "notes.xyz")])
    assert any("Word files" in m for m in msgs)
    assert u1


def test_drop_anywhere(win):
    w, tmp, msgs, menus, pe = win
    from PySide6.QtCore import QMimeData, QPointF, QUrl, Qt
    from PySide6.QtGui import QDropEvent
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(_doc(tmp / "Dropped.docx")))])
    ev = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md, Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier)
    target = w.pages["start"].next_btn
    assert w.eventFilter(target, ev) is True
    pe()
    assert any(u["filename"] == "Dropped.docx" for p in w.db.list_projects() for u in w.db.list_uploads(p["id"]))


def test_papers_page_and_menus(win, monkeypatch):
    w, tmp, msgs, menus, pe = win
    w.add_files([str(_doc(tmp / "A.docx"))])
    w.add_files([str(_doc(tmp / "B.docx", " Second."))])
    w.goto("papers")
    pp = w.pages["papers"]
    assert pp.vers.rowCount() == 2
    pp.version_menu(pp.vers.visualItemRect(pp.vers.item(1, 1)).center())
    assert "Delete..." in menus[-1] and "Work on this version" in menus[-1]
    pp.paper_menu(pp.papers.visualItemRect(pp.papers.item(0)).center())
    assert "Delete paper..." in menus[-1]
    pp.vers.selectRow(1)
    pp.use_selected()
    assert w.db.get_upload(w.current_uid())["filename"] == "A.docx"
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("First draft", True))
    pp.vers.selectRow(1)
    pp.rename()
    assert any(u["filename"] == "First draft" for u in w.db.list_uploads(w.current_pid))
    pp.vers.selectAll()
    pp.delete()
    assert w.db.list_uploads(w.current_pid) == []
    w.paper_bar.paper_menu()
    assert any("Start a new paper" in t for t in menus[-1])


def test_editing_sticks_and_right_click(win, monkeypatch):
    w, tmp, msgs, menus, pe = win
    w.add_files([str(_doc(tmp / "A.docx"))])
    w.resize(1300, 850)
    w.show()
    pe(20)
    dp = w.pages["document"]
    from tobofry.ui import wordshell
    monkeypatch.setattr(wordshell.EditDialog, "exec", lambda self: True)
    monkeypatch.setattr(wordshell.EditDialog, "text", lambda self: "The results were compared with earlier work.")
    # find the paragraph on the page and edit it as a double-click would
    doc = dp.view.document()
    block = next(b for b in _blocks(doc) if "results was" in b.text())
    pos = dp.view.cursorRect(_cursor_at(dp.view, block.position() + 3)).center()
    before = len(w.db.list_uploads(w.current_pid))
    dp.edit_paragraph_at(pos)
    ups = w.db.list_uploads(w.current_pid)
    assert len(ups) == before + 1, msgs
    assert Path(dp.path) == Path(ups[0]["stored_path"])              # the NEW version is shown (not the oldest)
    assert w.current_uid() == ups[0]["id"]
    assert any(c.type == "manual" for c in dp.changes)
    assert "were compared" in dp.view.toPlainText()
    # a change is clickable: Accept / Reject / Edit
    c = dp.changes[0]
    from PySide6.QtCore import QUrl
    dp._change_clicked(QUrl(f"chg:{c.id}"))
    assert "Accept" in menus[-1] and "Reject" in menus[-1]
    dp._context_menu(pos)
    assert "Edit this paragraph...  (double-click)" in menus[-1] and "Add a comment here..." in menus[-1]
    w.goto("backstage")
    bs = w.pages["backstage"]
    bs.fill()
    bs._file_menu(bs.t.visualItemRect(bs.t.item(0, 0)).center())
    assert "Show in folder" in menus[-1]


def test_review_checklist_and_card_menu(win):
    w, tmp, msgs, menus, pe = win
    w.add_files([str(_doc(tmp / "A.docx"))])
    w.goto("review")
    rp = w.pages["review"]
    rp.o_clarity.setChecked(False)
    rp.set_view(2)
    assert rp.g is not None and len(rp.check.items) >= 4
    rp.check.accept_ticked()
    text = " ".join(rp.g.tracker.texts())
    assert "2017," in text and "time. Its" in text and "debris-free" in text and "results were" in text
    assert "travtravel" not in text and "-." not in text
    rp.set_view(0)
    rp._sentence_menu(rp.sentence.rect().center())
    assert "Edit this sentence...  (double-click)" in menus[-1]
    rp.finish()
    assert w.current_page_key() == "document"
    from tobofry.ui.simple import progress
    assert "review" in progress(w, w.current_pid)


def _blocks(doc):
    b = doc.begin()
    while b.isValid():
        yield b
        b = b.next()


def _cursor_at(view, pos):
    from PySide6.QtGui import QTextCursor
    c = QTextCursor(view.document())
    c.setPosition(pos)
    return c
