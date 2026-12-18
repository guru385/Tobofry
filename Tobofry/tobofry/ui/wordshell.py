"""Word-style screens: the document view (pages, navigation, suggestions, comments, workflow) and the File screen."""
from __future__ import annotations

import datetime as _dt
import html
import json
import os
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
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
        split.addWidget(self.view)
        # task pane
        self.pane = QTabWidget()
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

    def refresh(self):
        cur = self.path
        self.doc_cb.blockSignals(True)
        self.doc_cb.clear()
        for label, p in self._sources():
            self.doc_cb.addItem(label, p)
        if cur and os.path.exists(cur) and self.doc_cb.findData(cur) < 0:
            self.doc_cb.insertItem(0, Path(cur).name, cur)
        self.doc_cb.blockSignals(False)
        if cur and self.doc_cb.findData(cur) >= 0:
            self.doc_cb.setCurrentIndex(self.doc_cb.findData(cur))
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
            what = {"replace": f"{c.before.strip()[:40]} → {c.after.strip()[:40]}",
                    "ins": f"add: {c.after.strip()[:70]}", "del": f"remove: {c.before.strip()[:70]}",
                    "ins_para": f"new paragraph: {c.after.strip()[:60]}",
                    "del_para": f"remove paragraph: {c.before.strip()[:60]}"}[c.kind]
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
        self.pane.setTabText(0, f"Suggestions ({len(self.changes) - done})")
        self.pane.setTabText(1, f"Comments ({len(self.comments)})")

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

    def _decide(self, how):
        row = self.slist.currentRow()
        if not (0 <= row < len(self.changes)):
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
        self.slist.setCurrentRow(min(self.slist.currentRow() + 1, self.slist.count() - 1))

    def prev(self):
        self.slist.setCurrentRow(max(self.slist.currentRow() - 1, 0))

    def decide_all(self, how):
        t = self.type_cb.currentData()
        for c in self.changes:
            if t is None or c.type == t:
                self.decisions[c.id] = how
        self.render()
        self._fill_lists()

    def _out(self, suffix):
        p = self.app.db.get_project(self.app.current_pid)
        folder = Path(p["folder"]) / "documents"
        folder.mkdir(parents=True, exist_ok=True)
        stem = Path(self.path).stem.replace("_tracked_changes_by_type", "")
        return folder / f"{stem}_{suffix}_{_dt.datetime.now():%Y%m%d_%H%M}.docx"

    def save_version(self):
        if not self.path or not self.app.current_pid:
            return
        out = self._out("reviewed")
        n = TD.apply(self.path, out, self.decisions)
        self.app.db.add_upload(self.app.current_pid, out)
        self.app.status(f"Saved as a new version: {n['accepted']} accepted, {n['rejected']} rejected, {n['kept']} "
                        "still tracked.")
        self.app.refresh_all()
        new = self.app.db.list_uploads(self.app.current_pid)[-1]["stored_path"]
        self.load(new)

    def approve(self):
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
        self.app.db.add_upload(self.app.current_pid, out)
        stored = self.app.db.list_uploads(self.app.current_pid)[-1]["stored_path"]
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
        self.app.db.add_upload(self.app.current_pid, f)
        self.app.refresh_all()
        self.load(self.app.db.list_uploads(self.app.current_pid)[-1]["stored_path"])
        self.app.status("Your Word edits were added as a new version.")

    def new_comment(self):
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
        self.app.db.add_upload(self.app.current_pid, out)
        self.app.refresh_all()
        self.load(self.app.db.list_uploads(self.app.current_pid)[-1]["stored_path"])
        self.pane.setCurrentIndex(1)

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
            self.pane.setCurrentIndex(2)
        elif k == "__done__":
            st = json.loads((Path(ev["folder"]) / "workflow.json").read_text(encoding="utf-8"))
            self.refresh()
            self.load(st["tracked"], view="colour")
            self.pane.setCurrentIndex(0)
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

    def open_sel(self):
        rows = sorted({i.row() for i in self.t.selectedIndexes()})
        if rows:
            self.open_file(self.rows[rows[0]]["path"])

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
                self.app.add_files([f])
                f = self.app.db.list_uploads(self.app.current_pid)[-1]["stored_path"]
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
