"""Word-style screens: the document view (pages, navigation, suggestions, comments, workflow) and the File screen."""
from __future__ import annotations

import datetime as _dt
import html
import json
import os
import re
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton,
                               QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..services import trackdoc as TD
from ..services.tracker import TYPES
from .widgets import open_path

VIEWS = [("colour", "Colour-coded changes"), ("tracked", "Word markup"), ("final", "Final (all accepted)"),
         ("original", "Original (all rejected)")]


def _btn(text, cb, primary=False, tip=""):
    b = QPushButton(text)
    b.clicked.connect(cb)
    if primary:
        b.setObjectName("primary")
    if tip:
        b.setToolTip(tip)
    return b


# ======================================================================= document view
class DocumentPage(QWidget):
    """The manuscript as pages, like Word: headings on the left, suggestions / comments / workflow on the right."""
    title = "Document"

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.path, self.decisions, self.changes, self.cur = None, {}, [], None
        self._outline = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(10, 6, 10, 6)
        self.doc_cb = QComboBox()
        self.doc_cb.setMinimumContentsLength(42)
        self.doc_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.doc_cb.activated.connect(lambda *_: self.load(self.doc_cb.currentData()))
        self.view_cb = QComboBox()
        for k, n in VIEWS:
            self.view_cb.addItem(n, k)
        self.view_cb.currentIndexChanged.connect(lambda *_: self.render())
        top.addWidget(QLabel("Document:"))
        top.addWidget(self.doc_cb, 1)
        top.addWidget(QLabel("  Show:"))
        top.addWidget(self.view_cb)
        top.addWidget(_btn("Edit in Word", self.edit_in_word, tip="Type and format in Microsoft Word; then click "
                                                                   "'Bring back from Word'"))
        top.addWidget(_btn("Bring back from Word", self.bring_back))
        v.addLayout(top)
        split = QSplitter(Qt.Orientation.Horizontal)
        # navigation pane
        nav = QWidget()
        nv = QVBoxLayout(nav)
        nv.setContentsMargins(10, 6, 6, 10)
        nv.addWidget(QLabel("<b>Navigation</b>"))
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search document")
        self.find.returnPressed.connect(self.find_next)
        nv.addWidget(self.find)
        self.nav = QListWidget()
        self.nav.itemClicked.connect(lambda it: self.view.scrollToAnchor(it.data(Qt.ItemDataRole.UserRole)))
        nv.addWidget(self.nav, 1)
        self.wc = QLabel("")
        self.wc.setStyleSheet("color:gray")
        nv.addWidget(self.wc)
        split.addWidget(nav)
        # pages
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setStyleSheet("QTextBrowser{background:#e9edf2;border:0}")
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)
        self.view.anchorClicked.connect(self._change_clicked)
        self.view.viewport().installEventFilter(self)     # double-click a paragraph to edit it
        self.view.setToolTip("Click a coloured change to accept, reject or edit it. Double-click a paragraph to "
                             "edit it. Right-click for more.")
        split.addWidget(self.view)
        # task pane
        self.pane = QTabWidget()
        self.guided = GuidedPanel(self)
        from PySide6.QtWidgets import QScrollArea
        gs = QScrollArea()
        gs.setWidgetResizable(True)
        gs.setFrameShape(QScrollArea.Shape.NoFrame)
        gs.setWidget(self.guided)
        self.guided.setMinimumHeight(640)
        self.pane.addTab(gs, "Guided review")
        self.pane.addTab(self._suggestions_tab(), "Suggestions")
        self.pane.addTab(self._comments_tab(), "Comments")
        self.pane.addTab(self._workflow_tab(), "Workflow")
        split.addWidget(self.pane)
        split.setSizes([230, 760, 360])
        split.setStretchFactor(1, 1)
        self.split = split
        v.addWidget(split, 1)

    # ------------------------------------------------------------------ panes
    def _suggestions_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.counts = QLabel("")
        self.counts.setWordWrap(True)
        v.addWidget(self.counts)
        self.slist = QListWidget()
        self.slist.setWordWrap(True)
        self.slist.currentRowChanged.connect(self._select)
        v.addWidget(self.slist, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        v.addWidget(self.detail)
        row = QHBoxLayout()
        self.b_acc = _btn("Accept", self.accept, True)
        self.b_rej = _btn("Reject", self.reject)
        row.addWidget(self.b_acc)
        row.addWidget(self.b_rej)
        row.addWidget(_btn("Edit...", self.edit_change, tip="Accept with your own wording"))
        row.addWidget(_btn("‹ Previous", self.prev))
        row.addWidget(_btn("Next ›", self.next))
        v.addLayout(row)
        row = QHBoxLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItem("All types", None)
        for k, (n, _, _) in TYPES.items():
            self.type_cb.addItem(n, k)
        row.addWidget(self.type_cb, 1)
        row.addWidget(_btn("Accept all", lambda: self.decide_all("accept")))
        row.addWidget(_btn("Reject all", lambda: self.decide_all("reject")))
        v.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(_btn("Save as new version", self.save_version, tip="Your decisions are written into a new "
                                                                        "version; undecided changes stay tracked"))
        self.b_approve = _btn("Approve final", self.approve, True, tip="Accept all undecided changes and approve "
                                                                       "this as the final version")
        row.addWidget(self.b_approve)
        v.addLayout(row)
        return w

    def _comments_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.clist = QListWidget()
        self.clist.setWordWrap(True)
        self.clist.itemClicked.connect(lambda it: it.data(Qt.ItemDataRole.UserRole) is not None and
                                       self.view.scrollToAnchor(f"p{it.data(Qt.ItemDataRole.UserRole)}"))
        v.addWidget(self.clist, 1)
        v.addWidget(_btn("New comment...", self.new_comment, tip="Adds a Word comment to the paragraph of the selected "
                                                                  "change or heading"))
        return w

    def _workflow_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.wf_lbl = QLabel("Run the Revision Workflow on this document: every step works on the clean result of the "
                             "previous one and comes back here as suggestions you accept or reject.")
        self.wf_lbl.setWordWrap(True)
        v.addWidget(self.wf_lbl)
        self.wf_bar = QProgressBar()
        self.wf_bar.setRange(0, 1000)
        v.addWidget(self.wf_bar)
        self.wf_steps = QListWidget()
        v.addWidget(self.wf_steps, 1)
        row = QHBoxLayout()
        row.addWidget(_btn("Start revision", self.start_workflow, True))
        row.addWidget(_btn("Settings...", lambda: self.app.goto("workflow")))
        row.addWidget(_btn("Live monitor", lambda: self.app.pages["workflow"].show_monitor()))
        v.addLayout(row)
        return w

    # ------------------------------------------------------------------ documents
    def _sources(self):
        out = []
        pid = self.app.current_pid
        if not pid:
            return out
        p = self.app.db.get_project(pid)
        root = Path(p["folder"]) / "workflow"
        if root.exists():
            for f in sorted(root.glob("*_workflow_*/workflow.json"), reverse=True)[:8]:
                try:
                    st = json.loads(f.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                if st.get("tracked") and Path(st["tracked"]).exists():
                    when = f.parent.name.rsplit("_workflow_", 1)[-1]
                    when = f"{when[6:8]}/{when[4:6]} {when[9:11]}:{when[11:13]}" if len(when) >= 13 else when
                    tag = "approved" if st.get("status") == "approved" else "to review"
                    out.append((f"Revision {when} - changes {tag}", st["tracked"]))
        for u in reversed(self.app.db.list_uploads(pid)):
            if u["stored_path"].lower().endswith(".docx"):
                out.append((f"v{u['version']}  {u['filename']}", u["stored_path"]))
        return out

    def close_document(self):
        """Forget the open file (it was deleted or replaced)."""
        self.path, self.decisions, self.changes, self.cur = None, {}, [], None
        self.view.setHtml("")
        self.slist.clear()
        self.nav.clear()

    def refresh(self):
        cur = self.path if self.path and os.path.exists(self.path) else None
        if cur is None and hasattr(self.app, "current_doc"):
            cur = self.app.current_doc()
            if cur:
                self.decisions, self.cur = {}, None
        self.doc_cb.blockSignals(True)
        self.doc_cb.clear()
        for label, p in self._sources():
            self.doc_cb.addItem(label, p)
        if cur and os.path.exists(cur) and self.doc_cb.findData(cur) < 0:
            self.doc_cb.insertItem(0, Path(cur).name, cur)
        self.doc_cb.blockSignals(False)
        if cur and self.doc_cb.findData(cur) >= 0:
            self.doc_cb.setCurrentIndex(self.doc_cb.findData(cur))
            if cur != self.path:
                self.load(cur)
        elif self.doc_cb.count():
            self.doc_cb.setCurrentIndex(0)
            self.load(self.doc_cb.currentData())
        else:
            self.path = None
            self.view.setHtml("<div style='font-family:Segoe UI;color:#56627a;padding:60px;font-size:13pt'>"
                              "<b>No document yet.</b><br><br>Use <b>File › Open</b>, or drag a Word file onto "
                              "this window.</div>")
            self.slist.clear()
            self.nav.clear()

    def load(self, path, view=None):
        if not path:
            return
        if path != self.path:
            self.decisions, self.cur = {}, None
        self.path = path
        k = self.doc_cb.findData(path)
        if k < 0:
            self.doc_cb.insertItem(0, Path(path).name, path)
            k = 0
        self.doc_cb.setCurrentIndex(k)
        if view:
            self.view_cb.setCurrentIndex([x for x, _ in VIEWS].index(view))
        try:
            self.comments = TD.comments(path)
        except Exception:  # noqa: BLE001
            self.comments = []
        self.render()
        self._fill_lists()

    def render(self, keep_scroll=True):
        if not self.path:
            return
        sb = self.view.verticalScrollBar().value()
        try:
            page, outline, ch = TD.render(self.path, self.view_cb.currentData(), self.decisions, self.cur)
        except Exception as e:  # noqa: BLE001
            self.view.setHtml(f"<p style='padding:40px'>This file could not be shown: {html.escape(str(e))}</p>")
            return
        self.changes, self._outline = ch, outline
        self.view.setHtml(page)
        if keep_scroll:
            self.view.verticalScrollBar().setValue(sb)
        self.nav.clear()
        for pi, text, lvl in outline:
            it = QListWidgetItem(("    " if lvl > 1 else "") + text[:60])
            it.setData(Qt.ItemDataRole.UserRole, f"p{pi}")
            self.nav.addItem(it)
        try:
            words = len(self.view.toPlainText().split())
            self.wc.setText(f"{words:,} words · {len(ch)} changes")
            self.app.set_doc_status(words, len(ch))
        except Exception:  # noqa: BLE001
            pass

    def _fill_lists(self):
        self.slist.blockSignals(True)
        self.slist.clear()
        counts = {}
        for c in self.changes:
            counts[c.type] = counts.get(c.type, 0) + 1
            d = self.decisions.get(c.id)
            mark = {"accept": "✔ ", "reject": "✖ "}.get(d, "")
            name, col, bg = TYPES.get(c.type, TYPES["manual"])
            what = describe_change(c)
            it = QListWidgetItem(f"{mark}{name} · ¶{c.para + 1}\n{what}")
            it.setBackground(QColor("#" + bg))
            it.setForeground(QColor("#" + col))
            self.slist.addItem(it)
        self.slist.blockSignals(False)
        chips = " ".join(f"<span style='background:#{TYPES[k][2]};color:#{TYPES[k][1]}'>&nbsp;{TYPES[k][0]} {n}&nbsp;</span>"
                         for k, n in counts.items() if k in TYPES)
        done = len(self.decisions)
        self.counts.setText((chips or "No tracked changes in this document.") +
                            (f"<br>{done} of {len(self.changes)} decided" if self.changes else ""))
        self.clist.clear()
        for c in self.comments:
            it = QListWidgetItem(f"{c['author']} · {c['date']}" + (f" · ¶{c['para'] + 1}" if c["para"] is not None
                                                                  else "") + f"\n{c['text']}")
            it.setData(Qt.ItemDataRole.UserRole, c["para"])
            self.clist.addItem(it)
        self.pane.setTabText(1, f"Suggestions ({len(self.changes) - done})")
        self.pane.setTabText(2, f"Comments ({len(self.comments)})")

    # ------------------------------------------------------------------ decisions
    def _select(self, row):
        if not (0 <= row < len(self.changes)):
            return
        c = self.changes[row]
        self.cur = c.id
        name = TYPES.get(c.type, TYPES["manual"])[0]
        self.detail.setText(f"<b>{html.escape(name)}</b> · paragraph {c.para + 1} · by {html.escape(c.author or '?')}"
                            f"<br><span style='color:gray'>{html.escape(c.context[:220])}</span>")
        self.render()
        self.view.scrollToAnchor(f"c{c.id}")

    def _need(self, changes=True):
        if not self.path:
            QMessageBox.information(self, "Tobofry", "Open a document first: File > Open, or Home > Add manuscript.")
            return False
        if changes and not self.changes:
            QMessageBox.information(self, "Tobofry", "This document has no tracked changes to accept or reject.\n\n"
                                    "Use Review > Start revision, or the Guided review tab, to get suggestions.")
            return False
        return True

    def _decide(self, how):
        if not self._need():
            return
        row = self.slist.currentRow()
        if not (0 <= row < len(self.changes)):
            self.pane.setCurrentIndex(1)
            QMessageBox.information(self, "Tobofry", "Select a suggestion in the list first.")
            return
        self.decisions[self.changes[row].id] = how
        self.render()
        self._fill_lists()
        self.slist.setCurrentRow(min(row + 1, len(self.changes) - 1))

    def accept(self):
        self._decide("accept")

    def reject(self):
        self._decide("reject")

    def next(self):
        if not self._need():
            return
        self.pane.setCurrentIndex(1)
        self.slist.setCurrentRow(min(self.slist.currentRow() + 1, self.slist.count() - 1))

    def prev(self):
        if not self._need():
            return
        self.pane.setCurrentIndex(1)
        self.slist.setCurrentRow(max(self.slist.currentRow() - 1, 0))

    def edit_change(self):
        """Accept the selected suggestion with your own wording."""
        if not self._need():
            return
        row = self.slist.currentRow()
        if not (0 <= row < len(self.changes)):
            QMessageBox.information(self, "Tobofry", "Select a suggestion in the list first.")
            return
        c = self.changes[row]
        if c.kind in ("del", "del_para"):
            QMessageBox.information(self, "Tobofry", "This suggestion only removes text: Accept or Reject it, or use "
                                    "'Edit paragraph' (right-click the text) to write your own wording.")
            return
        cur = self.decisions.get(c.id)
        start = cur[1] if isinstance(cur, tuple) else c.after
        d = EditDialog(self, "Edit this change", start)
        ok, text = bool(d.exec()), d.text()
        if ok and text.strip():
            self.decisions[c.id] = ("edit", text.strip())
            self.render()
            self._fill_lists()
            self.slist.setCurrentRow(min(row + 1, len(self.changes) - 1))

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if obj is self.view.viewport() and e.type() == QEvent.Type.MouseButtonDblClick:
            if not self.view.anchorAt(e.position().toPoint()):
                self.edit_paragraph_at(e.position().toPoint())
                return True
        return super().eventFilter(obj, e)

    def _change_at(self, pos):
        href = self.view.anchorAt(pos) if pos is not None else ""
        if href.startswith("chg:"):
            cid = int(href[4:])
            return next((i for i, c in enumerate(self.changes) if c.id == cid), None)
        return None

    def _change_clicked(self, url):
        s = url.toString()
        if not s.startswith("chg:"):
            return
        cid = int(s[4:])
        row = next((i for i, c in enumerate(self.changes) if c.id == cid), None)
        if row is None:
            return
        self.pane.setCurrentIndex(1)
        self.slist.setCurrentRow(row)
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addSection(describe_change(self.changes[row])[:80])
        m.addAction("Accept", self.accept)
        m.addAction("Reject", self.reject)
        if self.changes[row].kind not in ("del", "del_para"):
            m.addAction("Edit the wording...", self.edit_change)
        _popup(m, QCursor.pos())

    def _paragraph_at(self, pos):
        """(paragraph number in the file with your decisions applied, its text) for a point in the page."""
        import difflib
        import tempfile
        cur = self.view.cursorForPosition(pos) if pos is not None else self.view.textCursor()
        block = cur.block().text().strip()
        if not block:
            return None, ""
        from docx import Document
        tmp = Path(tempfile.mkdtemp()) / "decided.docx"
        TD.apply(self.path, tmp, self.decisions)
        texts = [p.text for p in Document(str(tmp)).paragraphs]
        best = max(range(len(texts)), key=lambda i: difflib.SequenceMatcher(None, texts[i][:400], block[:400]).ratio())
        return best, texts[best]

    def edit_paragraph_at(self, pos=None):
        """Double-click or right-click > Edit this paragraph: your own wording, saved as a tracked change."""
        if not self._need(changes=False):
            return
        if not self.app.current_pid:
            QMessageBox.information(self, "Tobofry", "Add this file to a paper first (1 Paper > Add new version).")
            return
        best, text0 = self._paragraph_at(pos)
        if best is None:
            QMessageBox.information(self, "Tobofry", "Double-click inside a paragraph to edit it.")
            return
        d = EditDialog(self, f"Edit paragraph {best + 1}", text0)
        if not d.exec() or d.text() == text0.strip():
            return
        out = self._out("edited")
        try:
            TD.edit_paragraph(self.path, out, best, d.text(), self.decisions)
            stored = self._store(out)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Tobofry", f"The edit could not be saved: {e}")
            return
        self.decisions = {}
        self.app.refresh_all()
        self.load(stored)
        self.app.status("Saved as a new version; your edit shows as a tracked change (grey: your own edits).")

    def _context_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        row = self._change_at(pos)
        if row is not None:
            self.slist.setCurrentRow(row)
            m.addSection(describe_change(self.changes[row])[:80])
            m.addAction("Accept this change", self.accept)
            m.addAction("Reject this change", self.reject)
            if self.changes[row].kind not in ("del", "del_para"):
                m.addAction("Edit its wording...", self.edit_change)
            m.addSeparator()
        m.addAction("Edit this paragraph...  (double-click)", lambda: self.edit_paragraph_at(pos))
        m.addAction("Add a comment here...", self.new_comment)
        m.addAction("Review from here, one by one", lambda: self.app.goto("review"))
        m.addSeparator()
        if self.view.textCursor().hasSelection():
            m.addAction("Copy", self.view.copy)
        m.addAction("Select all", self.view.selectAll)
        if self.changes:
            m.addSeparator()
            m.addAction("Accept all changes", lambda: self.decide_all("accept"))
            m.addAction("Reject all changes", lambda: self.decide_all("reject"))
        _popup(m, self.view.viewport().mapToGlobal(pos))

    def decide_all(self, how):
        if not self._need():
            return
        t = self.type_cb.currentData()
        for c in self.changes:
            if t is None or c.type == t:
                self.decisions[c.id] = how
        self.render()
        self._fill_lists()

    def _store(self, out):
        """Saves a file as the newest version of the paper and makes it the version every screen uses."""
        uid = self.app.db.add_upload(self.app.current_pid, out)
        if hasattr(self.app, "set_current_version"):
            self.app.set_current_version(uid)
        return self.app.db.get_upload(uid)["stored_path"]

    def _out(self, suffix):
        p = self.app.db.get_project(self.app.current_pid)
        folder = Path(p["folder"]) / "documents"
        folder.mkdir(parents=True, exist_ok=True)
        stem = Path(self.path).stem.replace("_tracked_changes_by_type", "")
        return folder / f"{stem}_{suffix}_{_dt.datetime.now():%Y%m%d_%H%M}.docx"

    def save_version(self):
        if not self._need(changes=False):
            return
        if not self.path or not self.app.current_pid:
            return
        if not self.decisions:
            QMessageBox.information(self, "Tobofry", "Nothing to save yet: accept, reject or edit some suggestions "
                                    "first (or use 'Approve final' to accept everything).")
            return
        out = self._out("reviewed")
        n = TD.apply(self.path, out, self.decisions)
        new = self._store(out)
        self.app.status(f"Saved as a new version: {n['accepted']} accepted, {n['rejected']} rejected, {n['kept']} "
                        "still tracked.")
        self.app.refresh_all()
        self.decisions = {}
        self.load(new)

    def approve(self):
        if not self._need(changes=False):
            return
        if not self.path or not self.app.current_pid:
            QMessageBox.information(self, "Tobofry", "Open a project and a document first.")
            return
        left = len(self.changes) - len(self.decisions)
        if QMessageBox.question(self, "Tobofry", f"Approve this as the final version?\n\n{left} undecided change(s) "
                                "will be accepted. The result is added to the project as a new version and is used for "
                                "the journal submission package.") != QMessageBox.StandardButton.Yes:
            return
        out = self._out("approved_final")
        TD.apply(self.path, out, self.decisions, rest="accept")
        stored = self._store(out)
        wf = Path(self.path).parent / "workflow.json"
        if wf.exists():                              # a workflow result: mark that run approved too
            try:
                st = json.loads(wf.read_text(encoding="utf-8"))
                st.update(status="approved", final=stored, approved=_dt.datetime.now().isoformat(timespec="seconds"),
                          decisions={str(k): v for k, v in self.decisions.items()})
                wf.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
                self.app.pages["workflow"]._load(wf.parent)
                self.app.pages["workflow"]._enable()
            except Exception:  # noqa: BLE001
                pass
        self.app.db.audit("final version approved", {"file": stored}, self.app.current_pid, "Document")
        self.app.refresh_all()
        self.load(stored, view="final")
        self.app.status("Approved. Next: Submit › Prepare journal submission.")

    # ------------------------------------------------------------------ Word round trip, comments, search
    def edit_in_word(self):
        if not self._need(changes=False):
            return
        if not self.path or not self.app.current_pid:
            return
        p = self.app.db.get_project(self.app.current_pid)
        folder = Path(p["folder"]) / "editing"
        folder.mkdir(parents=True, exist_ok=True)
        self.edit_copy = folder / f"{Path(self.path).stem}_edit.docx"
        if self.decisions:
            TD.apply(self.path, self.edit_copy, self.decisions)
        else:
            shutil.copy2(self.path, self.edit_copy)
        open_path(self.edit_copy)
        self.app.status("Opened in Word. Save there, then click 'Bring back from Word'.")

    def bring_back(self):
        f = getattr(self, "edit_copy", None)
        if not f or not Path(f).exists():
            QMessageBox.information(self, "Tobofry", "Click 'Edit in Word' first, make your changes in Word and save.")
            return
        stored = self._store(f)
        self.app.refresh_all()
        self.load(stored)
        self.app.status("Your Word edits were added as a new version.")

    def new_comment(self):
        if not self._need(changes=False):
            return
        if not self.path or not self.app.current_pid:
            return
        para = None
        row = self.slist.currentRow()
        if 0 <= row < len(self.changes):
            para = self.changes[row].para
        elif self.nav.currentItem() is not None:
            para = int(self.nav.currentItem().data(Qt.ItemDataRole.UserRole)[1:])
        if para is None:
            QMessageBox.information(self, "Tobofry", "Select a change or a heading first: the comment is attached to "
                                    "that paragraph.")
            return
        text, ok = QInputDialog.getMultiLineText(self, "New comment", f"Comment on paragraph {para + 1}:")
        if not ok or not text.strip():
            return
        out = self._out("commented")
        TD.add_comment(self.path, out, para, text.strip())
        stored = self._store(out)
        self.app.refresh_all()
        self.load(stored)
        self.pane.setCurrentIndex(2)

    def find_next(self):
        if not self.view.find(self.find.text()):
            c = self.view.textCursor()
            c.movePosition(c.MoveOperation.Start)
            self.view.setTextCursor(c)
            self.view.find(self.find.text())

    # ------------------------------------------------------------------ workflow from here
    def start_workflow(self):
        pg = self.app.pages["workflow"]
        if self.path:
            pg.file.refresh(select=self.path)
        self.wf_steps.clear()
        pg.start()

    def on_workflow_event(self, ev):
        k = ev.get("kind")
        if k == "step":
            mark = {"running": "▶", "done": "✔", "skipped": "–", "failed": "✖"}.get(ev["status"], "○")
            text = f"{mark} {ev['name']}" + (f" ({ev.get('changes')} changes)" if ev["status"] == "done" else "")
            for i in range(self.wf_steps.count()):
                if self.wf_steps.item(i).data(Qt.ItemDataRole.UserRole) == ev["step"]:
                    self.wf_steps.item(i).setText(text)
                    break
            else:
                it = QListWidgetItem(text)
                it.setData(Qt.ItemDataRole.UserRole, ev["step"])
                self.wf_steps.addItem(it)
        elif k == "progress":
            self.wf_bar.setValue(int(1000 * float(ev.get("fraction") or 0)))
            self.wf_lbl.setText(ev.get("message", ""))
            self.pane.setCurrentIndex(3)
        elif k == "__done__":
            st = json.loads((Path(ev["folder"]) / "workflow.json").read_text(encoding="utf-8"))
            self.refresh()
            self.load(st["tracked"], view="colour")
            self.pane.setCurrentIndex(1)
            self.wf_lbl.setText("Finished. Review each suggestion, then click 'Approve final'.")


# ======================================================================= File screen
class BackstagePage(QWidget):
    """Like Word's File screen: New, Open (file library), Save As, Export, Print, Projects, Settings, About."""
    title = "File"

    def __init__(self, app):
        super().__init__()
        self.app = app
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.menu = QListWidget()
        self.menu.setObjectName("backstageMenu")
        self.menu.setFixedWidth(240)
        for t in ("‹  Back to document", "New", "Open", "Save As", "Export", "Print", "Projects", "Settings & AI",
                  "Help & updates", "About"):
            self.menu.addItem(t)
        self.menu.currentRowChanged.connect(self._menu)
        h.addWidget(self.menu)
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.stack.addWidget(self._open())
        self.stack.addWidget(self._export())
        self.stack.addWidget(self._new())

    def _panel(self, title):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(36, 26, 36, 26)
        t = QLabel(title)
        t.setStyleSheet("font-size:24pt;font-weight:600")
        v.addWidget(t)
        return w, v

    def _open(self):
        w, v = self._panel("Open")
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search by name, folder or project")
        self.q.textChanged.connect(self.fill)
        self.kind = QComboBox()
        self.kind.addItems(["Manuscripts", "All files", "Data", "References", "Images"])
        self.kind.currentIndexChanged.connect(self.fill)
        row.addWidget(self.q, 1)
        row.addWidget(self.kind)
        v.addLayout(row)
        self.t = QTableWidget(0, 4)
        self.t.setHorizontalHeaderLabels(["Name", "Folder", "Project / note", "Last used"])
        self.t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.t.doubleClicked.connect(lambda *_: self.open_sel())
        self.t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.t.customContextMenuRequested.connect(self._file_menu)
        v.addWidget(self.t, 1)
        row = QHBoxLayout()
        row.addWidget(_btn("Open", self.open_sel, True))
        row.addWidget(_btn("Browse this PC...", self.browse))
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _export(self):
        w, v = self._panel("Save As / Export")
        v.addWidget(QLabel("Save the document shown in the Document view (with the decisions you made so far)."))
        for text, cb in (("Word document (.docx)...", lambda: self.save_as("docx")),
                         ("PDF (.pdf) - final text...", lambda: self.save_as("pdf")),
                         ("Print...", self.print_doc),
                         ("Journal submission package...", lambda: self.app.word_action("submit"))):
            b = _btn(text, cb)
            b.setMinimumHeight(44)
            v.addWidget(b)
        v.addStretch(1)
        return w

    def _new(self):
        w, v = self._panel("New")
        for text, cb in (("New project...", self.app.new_project_dialog),
                         ("Add a manuscript to the current project...", self.app.pick_and_add_files)):
            b = _btn(text, cb)
            b.setMinimumHeight(44)
            v.addWidget(b)
        v.addStretch(1)
        return w

    def refresh(self):
        if self.menu.currentRow() < 0:
            self.menu.blockSignals(True)
            self.menu.setCurrentRow(2)
            self.menu.blockSignals(False)
        self.fill()

    def _menu(self, row):
        name = self.menu.item(row).text() if row >= 0 else ""
        if name.startswith("‹"):
            self.app.goto("document")
        elif name == "Open":
            self.stack.setCurrentIndex(0)
            self.fill()
        elif name in ("Save As", "Export", "Print"):
            self.stack.setCurrentIndex(1)
        elif name == "New":
            self.stack.setCurrentIndex(2)
        elif name == "Projects":
            self.app.goto("projects")
        elif name == "Settings & AI":
            self.app.goto("settings")
        elif name == "Help & updates":
            self.app.word_action("update")
        elif name == "About":
            self.app._about()

    def fill(self):
        from . import library as LB
        kinds = {"Manuscripts": "*.docx *.pdf *.txt *.md", "All files": "", "Data": " ".join(LB.KINDS["Data"]),
                 "References": " ".join(LB.KINDS["References"]), "Images": " ".join(LB.KINDS["Images"])}
        rows, seen = [], set()
        for p, note in LB._project_files(self.app):
            rows.append({"path": p, "name": Path(p).name, "project": note, "used": ""})
            seen.add(p)
        for x in LB.recent(kinds[self.kind.currentText()]):
            if x["path"] not in seen:
                rows.append(x)
        q = self.q.text().strip().lower()
        if q:
            rows = [r for r in rows if q in (r["path"] + r.get("project", "")).lower()]
        flt = LB._patterns(kinds[self.kind.currentText()])
        import fnmatch
        rows = [r for r in rows if flt == ["*"] or any(fnmatch.fnmatch(r["name"].lower(), x) for x in flt)]
        self.rows = rows
        self.t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, val in enumerate([r["name"], str(Path(r["path"]).parent), r.get("project") or "",
                                     (r.get("used") or "")[:16].replace("T", " ")]):
                self.t.setItem(i, c, QTableWidgetItem(val))
        self.t.resizeColumnToContents(0)

    def _file_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        idx = self.t.indexAt(pos)
        m = QMenu(self)
        if idx.isValid():
            self.t.selectRow(idx.row())
            f = self.rows[idx.row()]["path"]
            m.addAction("Open in Tobofry", self.open_sel)
            m.addAction("Open in Word / its own program", lambda: open_path(f))
            m.addAction("Show in folder", lambda: open_path(Path(f).parent))
            m.addAction("Copy file path", lambda: __import__("PySide6.QtWidgets", fromlist=["QApplication"])
                        .QApplication.clipboard().setText(f))
            m.addSeparator()
        m.addAction("Browse this PC...", self.browse)
        _popup(m, self.t.viewport().mapToGlobal(pos))

    def open_sel(self):
        rows = sorted({i.row() for i in self.t.selectedIndexes()})
        if rows:
            self.open_file(self.rows[rows[0]]["path"])
        elif self.rows:
            QMessageBox.information(self, "Tobofry", "Click a file in the list first (or double-click it to open).")
        else:
            self.browse()

    def browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open", "", "Documents (*.docx *.pdf *.txt *.md);;All files (*.*)")
        if f:
            self.open_file(f)

    def open_file(self, f):
        from .library import remember
        remember(f)
        ups = {u["stored_path"] for u in self.app.db.list_uploads(self.app.current_pid)} if self.app.current_pid else set()
        if f not in ups and not ("workflow" in Path(f).parts and f.lower().endswith(".docx")):
            if f.lower().endswith((".docx", ".pdf", ".txt", ".md")):
                uid = self.app.add_files([f])
                if uid is None:
                    return
                f = self.app.db.get_upload(uid)["stored_path"]
            else:
                open_path(f)
                return
        self.app.goto("document")
        if f.lower().endswith(".docx"):
            self.app.pages["document"].load(f)

    def save_as(self, fmt):
        dp = self.app.pages["document"]
        if not dp.path:
            QMessageBox.information(self, "Tobofry", "Open a document first.")
            return
        ext = ".pdf" if fmt == "pdf" else ".docx"
        f, _ = QFileDialog.getSaveFileName(self, "Save As", str(Path.home() / (Path(dp.path).stem + ext)),
                                           f"*{ext}")
        if not f:
            return
        if fmt == "docx":
            TD.apply(dp.path, f, dp.decisions)
        else:
            from PySide6.QtGui import QPageSize, QTextDocument
            from PySide6.QtPrintSupport import QPrinter
            page, _, _ = TD.render(dp.path, "final", dp.decisions)
            doc = QTextDocument()
            doc.setHtml(page)
            pr = QPrinter(QPrinter.PrinterMode.HighResolution)
            pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            pr.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            pr.setOutputFileName(f)
            doc.print_(pr)
        from .library import remember
        remember(f)
        self.app.status(f"Saved {Path(f).name}")

    def print_doc(self):
        dp = self.app.pages["document"]
        if not dp.path:
            return
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        pr = QPrinter(QPrinter.PrinterMode.HighResolution)
        if QPrintDialog(pr, self).exec():
            dp.view.document().print_(pr)


def _popup(menu, pos):
    from .widgets import popup
    return popup(menu, pos)


class EditDialog(QDialog):
    """A roomy editor for one paragraph or sentence (Ctrl+Enter saves, Esc cancels)."""

    def __init__(self, parent, title, text):
        super().__init__(parent)
        from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit
        from PySide6.QtGui import QFont
        self.setWindowTitle(title)
        self.resize(820, 420)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Change the text as you like. Your edit is kept as a tracked change you can still accept "
                           "or reject. <b>Ctrl+Enter</b> saves."))
        self.box = QPlainTextEdit()
        self.box.setPlainText(text.strip())
        f = QFont("Cambria")
        f.setPointSize(13)
        self.box.setFont(f)
        v.addWidget(self.box, 1)
        self.count = QLabel("")
        self.count.setStyleSheet("color:gray")
        v.addWidget(self.count)
        self.box.textChanged.connect(lambda: self.count.setText(f"{len(self.box.toPlainText().split())} words"))
        self.box.textChanged.emit()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        from PySide6.QtGui import QKeySequence, QShortcut
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.accept)
        self.box.setFocus()

    def text(self):
        return " ".join(self.box.toPlainText().split())


def _show(t, n=40):
    """Visible text for a change: spaces and line breaks are named instead of looking blank."""
    if t == "":
        return "(nothing)"
    if not t.strip():
        return {" ": "a space", "  ": "two spaces", "\t": "a tab", "\n": "a line break"}.get(t, f"{len(t)} spaces")
    t = t.strip()
    return t[:n] + ("…" if len(t) > n else "")


def describe_change(c):
    """One readable line for a tracked change (never a blank 'remove:')."""
    ctx = getattr(c, "near", "") or ""
    near = f"  after '…{ctx.strip()[-30:]}'" if ctx.strip() else ""
    if c.kind == "replace":
        if c.before.strip() == c.after.strip():
            return f"spacing: '{c.before}' → '{c.after}'{near}"
        return f"{_show(c.before)} → {_show(c.after)}"
    if c.kind == "ins":
        return f"add {_show(c.after, 70)}" + (near if not c.after.strip() else "")
    if c.kind == "del":
        return f"remove {_show(c.before, 70)}" + (near if not c.before.strip() or len(c.before.strip()) < 3 else "")
    if c.kind == "ins_para":
        return f"new paragraph: {_show(c.after, 60)}"
    return f"remove paragraph: {_show(c.before, 60)}"


# ======================================================================= guided review panel
class GuidedPanel(QWidget):
    """Sentence by sentence from the start: word suggestions first, then the whole sentence (clarity, latest research,
    outdated statements, new citations). Approve, edit or reject each; approved changes appear in the page at once."""

    def __init__(self, page):
        super().__init__()
        self.page, self.app, self.g = page, page.app, None
        self.items = []
        v = QVBoxLayout(self)
        self.intro = QLabel("Sentence by sentence: <b>words</b> first (click a word for alternatives), then the "
                            "<b>whole sentence</b> (clarity, latest research, new citations).")
        self.intro.setWordWrap(True)
        v.addWidget(self.intro)
        row = QHBoxLayout()
        self.b_start = _btn("Start from the beginning", self.start, True)
        row.addWidget(self.b_start)
        row.addWidget(_btn("‹ Sentence", lambda: self.move(-1)))
        row.addWidget(_btn("Sentence ›", lambda: self.move(1)))
        v.addLayout(row)
        from PySide6.QtWidgets import QCheckBox
        self.auto_clarity = QCheckBox("Suggest clearer wording for every sentence")
        self.auto_clarity.setChecked(True)
        self.auto_research = QCheckBox("Check the latest research for every sentence (online, slower)")
        v.addWidget(self.auto_clarity)
        v.addWidget(self.auto_research)
        self.where = QLabel("")
        self.where.setStyleSheet("color:gray")
        v.addWidget(self.where)
        self.sent = QTextBrowser()
        self.sent.setOpenLinks(False)
        self.sent.anchorClicked.connect(self._word_clicked)
        self.sent.setMaximumHeight(100)
        v.addWidget(self.sent)
        self.alts = QListWidget()
        self.alts.setMaximumHeight(110)
        self.alts.itemDoubleClicked.connect(self._use_alternative)
        self.alts.hide()
        v.addWidget(self.alts)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.currentRowChanged.connect(self._select)
        v.addWidget(self.list, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setOpenExternalLinks(True)
        v.addWidget(self.detail)
        from PySide6.QtWidgets import QPlainTextEdit
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("The wording that will be applied - you can change it before approving.")
        self.edit.setMaximumHeight(64)
        v.addWidget(self.edit)
        row = QHBoxLayout()
        self.b_ok = _btn("Approve", self.approve, True)
        row.addWidget(self.b_ok)
        row.addWidget(_btn("Reject", self.reject))
        row.addWidget(_btn("Approve all word fixes", self.approve_words))
        v.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(_btn("Clearer wording", self.load_clarity))
        row.addWidget(_btn("Latest research", self.load_research))
        row.addWidget(_btn("Edit sentence myself", self.edit_myself))
        v.addLayout(row)
        row = QHBoxLayout()
        self.count = QLabel("")
        row.addWidget(self.count, 1)
        row.addWidget(_btn("Finish and save", self.finish, True, tip="References are renumbered with the new citations; "
                                                                      "the result opens as a tracked version"))
        v.addLayout(row)
        from .pages2 import Worker
        self.w = Worker(self, self._sentence_done, on_fail=lambda m: self.where.setText("Could not check: " + m))

    # ------------------------------------------------------------------
    def start(self):
        dp = self.page
        if not dp._need(changes=False) or not self.app.current_pid:
            return
        from ..services import guided as GD
        src = dp.path
        if dp.changes:
            undecided = len(dp.changes) - len(dp.decisions)
            if undecided and QMessageBox.question(
                    self, "Tobofry", f"This document still has {undecided} undecided tracked change(s). Accept them and "
                    "start the guided review on the result?") != QMessageBox.StandardButton.Yes:
                return
            src = dp._out("before_guided_review")
            TD.apply(dp.path, src, dp.decisions, rest="accept")
        p = self.app.db.get_project(self.app.current_pid)
        client = None
        if self.app.cfg.get("provider") != "No AI (checks only)":
            try:
                client = self.app.make_client(confidential=bool(p["confidential"]))
            except Exception:  # noqa: BLE001
                client = None
        self.g = GD.GuidedReview(src, Path(p["folder"]) / "workflow", dict(self.app.cfg), client, self.app.db,
                                 self.app.current_pid, log=self.app.status)
        if client is None:
            self.auto_clarity.setText("Suggest clearer wording for every sentence (offline rules - no AI set)")
        self.show_sentence()

    def move(self, step):
        if self.g is None:
            self.start()
            return
        self.g.move(step)
        self.show_sentence()

    def show_sentence(self):
        g = self.g
        cur = g.current() if g else None
        if cur is None:
            self.where.setText("No sentences to review.")
            return
        self.where.setText(f"Sentence {cur['index']} of {cur['total']} · paragraph {cur['paragraph']}")
        from ..services import guided as GD
        words = GD.word_spans(cur["text"], cur["start"])
        h, last = [], cur["start"]
        t = cur["para_text"]
        for a, b, w in words:
            h.append(html.escape(t[last:a]))
            h.append(f"<a href='w:{a}:{b}' style='color:#1d3f6e;text-decoration:none'>{html.escape(w)}</a>")
            last = b
        h.append(html.escape(t[last:cur["end"]]))
        self.sent.setHtml(f"<div style=\"font-family:'Cambria',Georgia,serif;font-size:12pt\">{''.join(h)}</div>"
                          "<div style='color:gray;font-size:9pt'>Click a word for alternatives</div>")
        self.alts.hide()
        self.items = g.word_items()
        self._fill()
        self._render_doc()
        if (self.auto_clarity.isChecked() or self.auto_research.isChecked()) and not self.w.busy():
            clar, res = self.auto_clarity.isChecked(), self.auto_research.isChecked()
            self.where.setText(self.where.text() + " · checking the whole sentence...")
            self.w.start(lambda: (g.clarity_items() if clar else []) + (g.research_items() if res else []))

    def _sentence_done(self, extra):
        cur = self.g.current() if self.g else None
        self.items += [x for x in extra if x["slot"] is (cur or {}).get("slot") and x["original"] == cur["text"]]
        self._fill()
        if cur:
            self.where.setText(f"Sentence {cur['index']} of {cur['total']} · paragraph {cur['paragraph']}")

    def load_clarity(self):
        if self.g is None:
            return self.start()
        if self.w.busy():
            return self.app.status("Still checking this sentence - please wait.")
        self.where.setText("Writing a clearer version...")
        self.w.start(self.g.clarity_items)

    def load_research(self):
        if self.g is None:
            return self.start()
        if self.w.busy():
            return self.app.status("Still checking this sentence - please wait.")
        self.where.setText("Searching recent research for this sentence...")
        self.w.start(self.g.research_items)

    def _fill(self):
        self.list.blockSignals(True)
        self.list.clear()
        for it in self.items:
            name, col, bg = TYPES.get(it["type"], TYPES["content"])
            head = {"word": "WORD", "clarity": "SENTENCE · clarity", "evidence": "SENTENCE · research",
                    "discovery": "NEW STUDY (adds a sentence)", "info": "NOTE", "manual": "YOUR EDIT"}[it["kind"]]
            what = self._word_view(it) if it["kind"] == "word" else ""
            text = f"{head} · {it['category'] if it['kind'] == 'word' else name}\n" + (what + "\n" if what else "") + \
                it["reason"][:220]
            x = QListWidgetItem(text)
            x.setBackground(QColor("#" + bg))
            x.setForeground(QColor("#" + col))
            self.list.addItem(x)
        self.list.blockSignals(False)
        if self.items:
            self.list.setCurrentRow(0)
        else:
            self.detail.setText("No word-level problems in this sentence." +
                                (" Use 'Clearer wording' or 'Latest research', or go to the next sentence."))
            self.edit.clear()
        g = self.g
        self.count.setText(f"Approved {g.approved} · rejected {g.rejected} · new citations {len(g.wf.new_refs)}"
                           if g else "")

    def _word_view(self, it):
        """'time.Its → time. Its': the change shown with the letters around it, so spaces and stops are visible."""
        t = it["slot"].text if it["slot"].text[it["start"]:it["end"]] == it["original"] else None
        orig, rep = it["original"], it.get("proposal")
        if len(orig) > 60:
            return ""
        if t is not None and len(orig.strip()) <= 3:
            a, b = it["start"], it["end"]
            left = re.search(r"\S{0,12}$", t[:a]).group(0)
            right = re.match(r"\S{0,12}", t[b:]).group(0)
            if not orig[:1].isspace():
                left = re.search(r"\S{0,12}\s?$", t[:a]).group(0)
            orig, rep = left + orig + right, (left + rep + right) if rep is not None else None
        return f"{orig.strip()} → {rep.strip()}" if rep is not None else orig.strip()

    def _select(self, row):
        if not (0 <= row < len(self.items)):
            return
        it = self.items[row]
        src = "".join(f"<br>• {html.escape(s)}" for s in it.get("sources") or [])
        alts = it.get("alternatives") or []
        self.detail.setText(f"<b>{html.escape(it['reason'][:400])}</b>" +
                            (f"<br>Alternatives: {html.escape(', '.join(alts))}" if len(alts) > 1 else "") + src)
        self.edit.setPlainText(it.get("proposal") or (it["original"] if it["kind"] in ("evidence",) else ""))
        self.b_ok.setEnabled(it.get("editable", True))

    def approve(self):
        row = self.list.currentRow()
        if self.g is None or not (0 <= row < len(self.items)):
            QMessageBox.information(self, "Tobofry", "Start the guided review and select a suggestion first.")
            return
        it = self.items[row]
        text = self.edit.toPlainText()
        if it["kind"] == "word" and it.get("proposal") is None and text == "":
            QMessageBox.information(self, "Tobofry", "This is a hint without an automatic fix. Type your wording in the "
                                    "box, or use 'Edit sentence myself'.")
            return
        if it["kind"] == "evidence" and text.strip() == it["original"].strip():
            QMessageBox.information(self, "Tobofry", "Change the sentence in the box first (or Reject this hint).")
            return
        ok = self.g.apply(it, text if text != (it.get("proposal") or "") else None)
        if not ok:
            QMessageBox.information(self, "Tobofry", "This suggestion no longer matches the text (an earlier change "
                                    "touched it). It was skipped.")
        self._after_change(row)

    def reject(self):
        row = self.list.currentRow()
        if self.g is None or not (0 <= row < len(self.items)):
            return
        self.g.reject(self.items[row])
        self.items.pop(row)
        self._fill()
        self._next_if_empty()

    def approve_words(self):
        if self.g is None:
            return self.start()
        for it in sorted([i for i in self.items if i["kind"] == "word" and i.get("proposal") is not None],
                         key=lambda i: -i["start"]):
            self.g.apply(it)
        self.items = [i for i in self.items if i["kind"] != "word" or i.get("proposal") is None]
        self._refresh_after_edit()

    def _after_change(self, row):
        self.items.pop(row)
        self._refresh_after_edit()

    def _refresh_after_edit(self):
        # positions changed: recompute word items for this sentence, keep sentence-level ones that still match
        g = self.g
        keep = [i for i in self.items if i["level"] == "sentence"]
        cur = g.current()
        self.items = g.word_items() + [i for i in keep if cur and i["original"] == cur["text"]]
        if cur:
            self.show_words_only(cur)
        self._fill()
        self._render_doc()
        self._next_if_empty()

    def show_words_only(self, cur):
        self.where.setText(f"Sentence {cur['index']} of {cur['total']} · paragraph {cur['paragraph']}")

    def _next_if_empty(self):
        if not self.items and self.g and not self.g.at_end():
            self.where.setText(self.where.text() + " · done - moving to the next sentence")
            self.move(1)

    def edit_myself(self):
        if self.g is None:
            return self.start()
        cur = self.g.current()
        text, ok = QInputDialog.getMultiLineText(self, "Edit sentence", "Your wording:", cur["text"].strip())
        if ok and text.strip() and text.strip() != cur["text"].strip():
            self.g.edit_sentence(text.strip())
            self._refresh_after_edit()

    def _word_clicked(self, url):
        s = url.toString()
        if not s.startswith("w:") or self.g is None:
            return
        _, a, b = s.split(":")
        a, b = int(a), int(b)
        word = self.g.current()["para_text"][a:b]
        d = self.g.alternatives(word)
        self.alts.clear()
        self.alts.show()
        self._alt_span = (a, b)
        head = QListWidgetItem(f"Alternatives for '{word}' - double-click one to suggest it")
        head.setFlags(Qt.ItemFlag.NoItemFlags)
        self.alts.addItem(head)
        for kind in ("synonyms", "broader", "narrower", "antonyms"):
            for x in (d.get(kind) or [])[:12]:
                it = QListWidgetItem(f"{x}   ({'opposite' if kind == 'antonyms' else kind[:-1] if kind == 'synonyms' else kind})")
                it.setData(Qt.ItemDataRole.UserRole, x)
                self.alts.addItem(it)
        senses = d.get("senses") or []
        shown = [s for s in senses if not s.get("source")][:1] + [s for s in senses if s.get("source")][:2]
        for sn in shown or senses[:1]:
            it = QListWidgetItem("Meaning: " + sn["definition"] + (f"  ({sn['source']})" if sn.get("source") else ""))
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            it.setToolTip(sn["definition"])
            self.alts.addItem(it)
        if self.alts.count() == 1:
            self.alts.addItem("(no alternatives in the dictionary)")

    def _use_alternative(self, item):
        w = item.data(Qt.ItemDataRole.UserRole)
        if not w or self.g is None:
            return
        a, b = self._alt_span
        it = self.g.word_choice_item(a, b, w)
        self.items.insert(0, it)
        self._fill()
        self.list.setCurrentRow(0)
        self.alts.hide()

    def _render_doc(self):
        if self.g is None:
            return
        self.page.view.setHtml(self.g.html())
        self.page.view.scrollToAnchor("cur")

    def finish(self):
        if self.g is None:
            QMessageBox.information(self, "Tobofry", "Start the guided review first.")
            return
        if not self.g.approved:
            QMessageBox.information(self, "Tobofry", "Nothing was approved yet - there is nothing to save.")
            return
        out = self.g.finish()
        st = json.loads((Path(out) / "workflow.json").read_text(encoding="utf-8"))
        self.app.db.audit("guided review", {"folder": str(out), "approved": self.g.approved}, self.app.current_pid,
                          "Document")
        self.g = None
        self.page.refresh()
        self.page.load(st["tracked"], view="colour")
        self.page.pane.setCurrentIndex(1)
        self.app.status("Saved. Your approved changes are shown as tracked changes - check them and click "
                        "'Approve final' when ready.")
