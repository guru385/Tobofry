"""Pages for the research, analysis, conversion and collaboration modules."""
from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
import subprocess
import threading
import traceback
import webbrowser
import zipfile
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from .library import pick_file, pick_files
from .. import config
from ..services import bio, collab, convert, editorial, figs, journals, lit, monitor, refs, stats, styles
from .pages import _fill, _table
from .widgets import context_menu, open_path, page
from ..services.trash import trash


# ======================================================================= helpers
class _Sig(QObject):
    done = Signal(object)
    failed = Signal(str)
    log = Signal(str)
    progress = Signal(float, str)


class Worker:
    """Run fn() in a thread; deliver result/failure on the GUI thread."""

    def __init__(self, page, on_done, on_fail=None, logbox=None, button=None):
        self.sig = _Sig()
        self.sig.done.connect(lambda r: (self._end(), on_done(r)))
        self.sig.failed.connect(lambda m: (self._end(), (on_fail or self._fail)(m)))
        if logbox is not None:
            self.sig.log.connect(lambda m: logbox.appendPlainText(str(m)))
        self.page, self.button, self.thread = page, button, None

    def _fail(self, m):
        QMessageBox.warning(self.page, "Tobofry", m)

    def _end(self):
        from PySide6.QtWidgets import QApplication
        QApplication.restoreOverrideCursor()
        if self.button:
            self.button.setEnabled(True)

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, fn):
        if self.busy():
            QMessageBox.information(self.page, "Tobofry", "Still working on the previous request - please wait.")
            return
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BusyCursor))
        try:
            self.page.app.status("Working...")
        except Exception:
            pass
        if self.button:
            self.button.setEnabled(False)

        def emit(signal, *args):
            try:
                signal.emit(*args)
            except RuntimeError:  # window closed while the task was running
                pass

        def run():
            try:
                result = fn()
            except Exception as e:
                emit(self.sig.log, traceback.format_exc())
                emit(self.sig.failed, str(e))
                return
            emit(self.sig.done, result)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()


def _base(title, sub):
    w, v = page(title, sub)
    outer = QWidget()
    lay = QVBoxLayout(outer)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(w)
    return outer, v


def _btn(text, cb, primary=False):
    b = QPushButton(text)
    b.clicked.connect(cb)
    if primary:
        b.setObjectName("primary")
    return b


def _row(*widgets, stretch=True):
    h = QHBoxLayout()
    for w in widgets:
        if isinstance(w, int):
            h.addSpacing(w)
        else:
            h.addWidget(w)
    if stretch:
        h.addStretch(1)
    return h


def _ok(page, text):
    return (not page.app.cfg.get("confirm_deletes", True) or
            QMessageBox.question(page, "Tobofry", text) == QMessageBox.StandardButton.Yes)


def file_list_menu(page, lst, refresh):
    """Open / rename / delete for a list whose items carry a file path."""
    def cur():
        it = lst.currentItem()
        return Path(it.data(Qt.ItemDataRole.UserRole)) if it and it.data(Qt.ItemDataRole.UserRole) else None

    def rename():
        p = cur()
        if p:
            n, ok = QInputDialog.getText(page, "Rename", "New name:", text=p.name)
            if ok and n.strip():
                p.rename(p.with_name(n.strip()))
                refresh()

    def delete():
        p = cur()
        if p and _ok(page, f"Move '{p.name}' to the Recycle Bin?"):
            trash(p)
            refresh()
    context_menu(lst, [("Open", lambda: cur() and open_path(cur())), ("Rename...", rename), None,
                       ("Delete (to Recycle Bin)", delete)])


class RefDialog(QDialog):
    def __init__(self, parent, rec=None):
        super().__init__(parent)
        self.setWindowTitle("Reference")
        self.setMinimumWidth(560)
        rec = rec or refs.empty()
        f = QFormLayout(self)
        self.e = {}
        for k in ("authors", "title", "journal", "year", "volume", "issue", "pages", "doi", "pmid", "url", "note"):
            w = QLineEdit("; ".join(rec.get("authors", [])) if k == "authors" else str(rec.get(k) or ""))
            if k == "authors":
                w.setPlaceholderText("Family, Given; Family, Given; ...")
            self.e[k] = w
            f.addRow(k.capitalize() if k not in ("doi", "pmid", "url") else k.upper(), w)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.base = rec

    def value(self):
        r = dict(self.base)
        for k, w in self.e.items():
            r[k] = [a.strip() for a in w.text().split(";") if a.strip()] if k == "authors" else w.text().strip()
        return r


class _Page(QWidget):
    title, sub = "", ""

    def __init__(self, app):
        super().__init__()
        self.app = app
        outer, self.v = _base(self.title, self.sub)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(outer)
        self.build()

    def need_project(self):
        if not self.app.current_pid:
            QMessageBox.information(self, "Tobofry", "Open or create a project first: click 'New project' on the "
                                                     "Home ribbon, or drag a manuscript onto the window.")
            return None
        return self.app.db.get_project(self.app.current_pid)

    def need(self, cond, msg):
        """Tell the user what is missing instead of silently doing nothing."""
        if not cond:
            QMessageBox.information(self, "Tobofry", msg)
        return bool(cond)

    def need_version(self, path):
        return self.need(path, "Add a manuscript to this project first (Upload manuscript on the Home ribbon, or "
                               "drag a .docx/.pdf onto the window).")

    def folder(self, sub):
        p = Path(self.app.db.get_project(self.app.current_pid)["folder"]) / sub
        p.mkdir(parents=True, exist_ok=True)
        return p

    def version_combo(self):
        cb = QComboBox()
        cb.setMinimumContentsLength(24)
        cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        return cb

    def fill_versions(self, cb):
        cb.clear()
        if self.app.current_pid:
            for u in self.app.db.list_uploads(self.app.current_pid):
                cb.addItem(f"v{u['version']}  {u['filename']}", u["stored_path"])

    def ai(self):
        p = self.need_project()
        if not p:
            return None
        try:
            return self.app.make_client(confidential=bool(p["confidential"]))
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", str(e))
            return None

    def build(self):
        pass

    def refresh(self):
        pass


# ======================================================================= Literature
class LiteraturePage(_Page):
    title = "Literature Intelligence"
    sub = ("Search open databases at once, keep what matters in the project, and send papers to the Reference Manager. "
           "Every search is logged (database, date, query, results).")

    def build(self):
        self.q = QLineEdit()
        self.q.setPlaceholderText("e.g. persister cells biofilm antibiotic tolerance")
        self.q.returnPressed.connect(self.search)
        self.src = {s: QCheckBox(s) for s in lit.SOURCES}
        for s, c in self.src.items():
            c.setChecked(s in ("OpenAlex", "PubMed", "Europe PMC"))
        self.y0, self.y1, self.n = QSpinBox(), QSpinBox(), QSpinBox()
        for s, v in ((self.y0, 2024), (self.y1, _dt.date.today().year)):
            s.setRange(1000, 2100)
            s.setValue(v)
        self.n.setRange(1, 100000)
        self.n.setValue(25)
        self.bs = _btn("Search", self.search, True)
        self.v.addLayout(_row(QLabel("Query"), self.q, self.bs, stretch=False))
        self.v.addLayout(_row(*self.src.values(), 16, QLabel("Years"), self.y0, QLabel("to"), self.y1, 16,
                              QLabel("per database"), self.n))
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.res = _table(["Title", "Year", "Journal", "Database", "DOI / PMID"])
        self.res.itemSelectionChanged.connect(self.show_abs)
        self.res.itemDoubleClicked.connect(lambda *_: self.open_sel())
        sp.addWidget(self.res)
        self.abs = QTextBrowser()
        self.abs.setOpenExternalLinks(True)
        sp.addWidget(self.abs)
        sp.setSizes([700, 350])
        self.v.addWidget(sp, 2)
        self.v.addLayout(_row(_btn("Save selected to project", self.save_sel),
                              _btn("Add selected to references", self.ref_sel),
                              _btn("Open link", self.open_sel), _btn("Watch this query daily", self.watch),
                              _btn("Open in Google Scholar", lambda: webbrowser.open(
                                  "https://scholar.google.com/scholar?q=" + quote(self.q.text())))))
        g = QGroupBox("Saved in this project / search log (right-click to open or delete)")
        gl = QHBoxLayout(g)
        self.saved = QListWidget()
        self.slog = QListWidget()
        context_menu(self.saved, [("Open link", lambda: self.saved.currentItem() and webbrowser.open(
            self.saved.currentItem().data(Qt.ItemDataRole.UserRole + 1))), None, ("Delete", self._del_saved)])
        context_menu(self.slog, [("Clear search log", lambda: (self.app.db.clear_search_log(self.app.current_pid),
                                                                self.refresh()))])
        gl.addWidget(self.saved, 2)
        gl.addWidget(self.slog, 1)
        self.v.addWidget(g, 1)
        self.status = QLabel("")
        self.v.addWidget(self.status)
        self.recs = []
        self.w = Worker(self, self._done, button=self.bs)

    def _del_saved(self):
        it = self.saved.currentItem()
        if it and _ok(self, "Remove this paper from the project?"):
            self.app.db.delete_lit(it.data(Qt.ItemDataRole.UserRole))
            self.refresh()

    def search(self):
        q = self.q.text().strip()
        srcs = [s for s, c in self.src.items() if c.isChecked()]
        if not self.need(q, "Type what to search for.") or not self.need(srcs, "Tick at least one database."):
            return
        p = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
        if p and p["confidential"] and self.app.cfg.get("confirm_external_search", True) and QMessageBox.question(
                self, "Tobofry", "This project is confidential. Searching sends your query to outside databases. "
                                 "Continue?") != QMessageBox.StandardButton.Yes:
            return
        self.status.setText("Searching " + ", ".join(srcs) + " ...")
        keys, y0, y1, n = self.app.keys(), self.y0.value(), self.y1.value(), self.n.value()
        self.w.start(lambda: (q, srcs, *lit.search(q, srcs, y0, y1, n, keys)))

    def _done(self, r):
        q, srcs, recs, rep = r
        self.recs = recs
        _fill(self.res, [[x["title"], x["year"], x["journal"], x["source"], x["doi"] or x["pmid"]] for x in recs],
              list(range(len(recs))))
        self.res.setColumnWidth(0, 420)
        self.status.setText(f"{len(recs)} unique records. " + "; ".join(f"{k}: {v}" for k, v in rep.items()))
        self.app.db.log_search(self.app.current_pid, "Literature Intelligence", ",".join(srcs), q, len(recs))
        self.refresh()

    def _sel(self):
        return [self.recs[i.row()] for i in self.res.selectionModel().selectedRows()]

    def show_abs(self):
        s = self._sel()
        if s:
            r = s[0]
            link = r["url"] or (f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/" if r["pmid"] else "")
            self.abs.setHtml(f"<h3>{r['title']}</h3><p><i>{', '.join(r['authors'][:8])}</i></p>"
                             f"<p>{r['journal']} {r['year'] or ''} · {r['source']}</p>"
                             f"<p><a href='{link}'>{link}</a></p><p>{r['abstract'] or '(no abstract)'}</p>")

    def save_sel(self):
        if not self.need_project() or not self.need(self._sel(), "Select one or more results first."):
            return
        n = sum(self.app.db.save_lit(self.app.current_pid, r) for r in self._sel())
        self.app.status(f"{n} saved to the project.")
        self.refresh()

    def ref_sel(self):
        if not self.need_project() or not self.need(self._sel(), "Select one or more results first."):
            return
        n = 0
        for r in self._sel():
            rec = refs.empty() | {"title": r["title"], "authors": r["authors"], "year": str(r["year"] or ""),
                                  "journal": r["journal"], "doi": r["doi"], "pmid": r["pmid"], "url": r["url"],
                                  "note": f"From {r['source']} search"}
            n += self.app.db.add_reference(self.app.current_pid, rec)
        self.app.status(f"{n} added to the reference library.")

    def open_sel(self):
        if not self.need(self._sel(), "Select a result first."):
            return
        for r in self._sel()[:3]:
            if r["url"] or r["pmid"]:
                webbrowser.open(r["url"] or f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/")

    def watch(self):
        if self.need_project() and self.need(self.q.text().strip(), "Type a query first."):
            self.app.db.add_watch(self.app.current_pid, self.q.text().strip())
            self.app.status("Added to the Daily AI Monitor watch list.")

    def refresh(self):
        self.saved.clear()
        self.slog.clear()
        if self.app.current_pid:
            for r in self.app.db.list_lit(self.app.current_pid):
                it = QListWidgetItem(f"{r.get('year') or ''}  {r['title']}")
                it.setData(Qt.ItemDataRole.UserRole, r["_id"])
                it.setData(Qt.ItemDataRole.UserRole + 1, r.get("url") or "")
                self.saved.addItem(it)
            for s in self.app.db.list_search_log(self.app.current_pid):
                self.slog.addItem(f"{s['ts'][:16]}  {s['sources']}: \"{s['query']}\" → {s['results']}")


# ======================================================================= References
class ReferencesPage(_Page):
    title = "Reference Manager"
    sub = ("One library per project: extract and correct references from manuscripts, import RIS/BibTeX "
           "(including exports from Mendeley and EndNote), de-duplicate, export RIS, BibTeX or EndNote XML, "
           "and send references to Zotero.")

    def build(self):
        self.ver = self.version_combo()
        self.verify = QCheckBox("Correct against Crossref")
        self.verify.setChecked(True)
        self.bx = _btn("Extract from manuscript", self.extract, True)
        self.v.addLayout(_row(QLabel("Manuscript"), self.ver, self.verify, self.bx))
        self.v.addLayout(_row(_btn("Import RIS / BibTeX...", self.imp), _btn("Export RIS", lambda: self.exp("ris")),
                              _btn("Export BibTeX", lambda: self.exp("bib")),
                              _btn("Export EndNote XML", lambda: self.exp("xml")),
                              _btn("Add reference", self.add_ref), _btn("Edit selected", self.edit_ref),
                              _btn("Remove duplicates", self.dedupe), _btn("Delete selected", self.delete),
                              _btn("Send to Zotero", self.zotero), _btn("Find full text", self.full_text)))
        self.style_cb = QComboBox()
        self.style_cb.addItems(list(styles.STYLES))
        self.style_lbl = QLabel("")
        self.v.addLayout(_row(QLabel("Reference style"), self.style_cb, self.style_lbl,
                              _btn("Export formatted reference list (Word)", self.fmt_list)))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by author, title, journal, year or DOI...")
        self.search.textChanged.connect(self.refresh)
        self.v.addWidget(self.search)
        self.tab = _table(["Authors", "Year", "Title", "Journal", "DOI", "Note"])
        self.tab.itemDoubleClicked.connect(lambda *_: self.edit_ref())
        context_menu(self.tab, [("Find full text (legal sources)...", lambda: self.full_text()),
                                ("Edit...", self.edit_ref), ("Open DOI", lambda: self.open_doi(self.tab.currentItem())),
                                None, ("Delete", self.delete)])
        self.v.addWidget(self.tab, 1)
        self.info = QLabel("")
        self.v.addWidget(self.info)
        self.log = QPlainTextEdit()
        self.log.setMaximumHeight(90)
        self.log.setReadOnly(True)
        self.v.addWidget(self.log)
        self.w = Worker(self, self._extracted, logbox=self.log, button=self.bx)

    def refresh(self):
        self.fill_versions(self.ver)
        p = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
        if p and p.get("ref_style") in styles.STYLES:
            self.style_cb.setCurrentText(p["ref_style"])
            self.style_lbl.setText(f"set automatically from {p['journal']}" if p.get("journal") else "set manually")
        else:
            self.style_lbl.setText("(choose a journal in Journal Finder to set this automatically)")
        self.lib = self.app.db.list_references(self.app.current_pid) if self.app.current_pid else []
        f = self.search.text().lower()
        rows = [r for r in self.lib if not f or f in json.dumps(r).lower()]
        _fill(self.tab, [["; ".join(r.get("authors", [])[:3]) + (" et al." if len(r.get("authors", [])) > 3 else ""),
                          r.get("year"), r.get("title"), r.get("journal"), r.get("doi"), r.get("note")] for r in rows],
              [r["_id"] for r in rows])
        self.tab.setColumnWidth(2, 360)
        self.info.setText(f"{len(self.lib)} references in this project.")

    def extract(self):
        path = self.ver.currentData()
        if not self.need_project() or not self.need_version(path):
            return
        email, verify = self.app.cfg.get("contact_email", ""), self.verify.isChecked()
        offline = getattr(self.app, "offline", False)
        self.log.appendPlainText("Extracting references...")
        self.w.start(lambda: refs.extract_from_manuscript(path, email, verify, log=self.w.sig.log.emit, offline=offline))

    def _extracted(self, recs):
        n = sum(self.app.db.add_reference(self.app.current_pid, r) for r in recs)
        self.log.appendPlainText(f"{len(recs)} references read, {n} new added (duplicates skipped).")
        self.app.db.audit("references extracted", {"read": len(recs), "added": n}, self.app.current_pid,
                          "Reference Manager")
        self.refresh()

    def fmt_list(self):
        if not self.need_project() or not self.need(self.lib, "The reference library is empty."):
            return
        from docx import Document

        st = self.style_cb.currentText()
        doc = Document()
        p = self.app.db.get_project(self.app.current_pid)
        doc.add_heading("References", 1)
        doc.add_paragraph(f"Style: {st}" + (f" (journal: {p['journal']})" if p.get("journal") else ""))
        for line in styles.bibliography(self.lib, st):
            doc.add_paragraph(line)
        safe = re.sub(r"\W+", "_", st)
        out = self.folder("exports") / f"references_{safe}.docx"
        doc.save(str(out))
        self.app.status(f"Formatted {len(self.lib)} references in {st}: {out}")
        open_path(out)

    def imp(self):
        if not self.need_project():
            return
        f, _ = pick_file(self, "Import references", "", "References (*.ris *.bib *.txt)")
        if not f:
            return
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        recs = refs.from_bibtex(text) if f.lower().endswith(".bib") or text.lstrip().startswith("@") else refs.from_ris(text)
        n = sum(self.app.db.add_reference(self.app.current_pid, r) for r in recs)
        self.log.appendPlainText(f"Imported {len(recs)} from {Path(f).name}; {n} new.")
        self.refresh()

    def exp(self, kind):
        if not self.need(self.lib, "The reference library is empty: extract or import references first."):
            return
        ext = {"ris": "ris", "bib": "bib", "xml": "xml"}[kind]
        default = str(self.folder("exports") / f"references.{ext}")
        f, _ = QFileDialog.getSaveFileName(self, "Export references", default)
        if not f:
            return
        text = {"ris": refs.to_ris, "bib": refs.to_bibtex, "xml": refs.to_endnote_xml}[kind](self.lib)
        Path(f).write_text(text, encoding="utf-8")
        self.app.status(f"Exported {len(self.lib)} references to {f}")

    def dedupe(self):
        seen, removed = set(), 0
        for r in self.lib:
            k = refs.key(r)
            if k in seen:
                self.app.db.delete_reference(r["_id"])
                removed += 1
            seen.add(k)
        self.app.status(f"{removed} duplicates removed.")
        self.refresh()

    def add_ref(self):
        if not self.need_project():
            return
        d = RefDialog(self)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.app.db.add_reference(self.app.current_pid, d.value())
            self.refresh()

    def full_text(self):
        row = self.tab.currentRow()
        if not self.need(row >= 0, "Select a reference first."):
            return
        rid = self.tab.item(row, 0).data(Qt.ItemDataRole.UserRole)
        rec = next((r for r in self.lib if r["_id"] == rid), None)
        if rec:
            from .fulltext_dialog import find_full_text
            self._ftd = find_full_text(self.app, rec, self)

    def edit_ref(self):
        row = self.tab.currentRow()
        if not self.need(row >= 0, "Select a reference first."):
            return
        rid = self.tab.item(row, 0).data(Qt.ItemDataRole.UserRole)
        rec = next((r for r in self.lib if r["_id"] == rid), None)
        d = RefDialog(self, rec)
        if rec and d.exec() == QDialog.DialogCode.Accepted:
            self.app.db.update_reference(rid, d.value())
            self.refresh()

    def delete(self):
        rows = self.tab.selectionModel().selectedRows()
        if not self.need(rows, "Select one or more references first.") or not _ok(self, f"Delete {len(rows)} reference(s)?"):
            return
        for i in rows:
            self.app.db.delete_reference(self.tab.item(i.row(), 0).data(Qt.ItemDataRole.UserRole))
        self.refresh()

    def open_doi(self, it):
        if it is None:
            return
        d = self.tab.item(it.row(), 4).text()
        if d:
            webbrowser.open("https://doi.org/" + d)

    def zotero(self):
        uid = self.app.cfg.get("zotero_user", "")
        key = config.get_api_key(self.app.cfg, "zotero")
        if not uid or not key:
            QMessageBox.information(self, "Tobofry", "Add your Zotero user ID and a write-enabled API key on the "
                                                     "Integrations page (zotero.org/settings/keys).")
            return
        lib = list(self.lib)
        self.wz = Worker(self, lambda n: QMessageBox.information(self, "Tobofry", f"{n} references sent to Zotero."))
        self.wz.start(lambda: refs.zotero_push(lib, uid, key))


# ======================================================================= Data Lab
class DataLabPage(_Page):
    title = "Data & Statistics Lab"
    sub = ("Load a table (CSV, Excel, SPSS .sav, MATLAB .mat or a Word table). Tobofry recommends a test from your "
           "design and explains why, runs it, and saves data, script, package versions and results together.")

    def build(self):
        self.path = None
        self.df = None
        self.v.addLayout(_row(_btn("Load data file...", self.load, True), QLabel(""), stretch=True))
        self.file_lbl = self.v.itemAt(self.v.count() - 1).layout().itemAt(1).widget()
        self.prev = _table(["(no data)"])
        self.prev.setMaximumHeight(220)
        self.v.addWidget(self.prev)
        f = QFormLayout()
        self.out_cb, self.grp_cb = QComboBox(), QComboBox()
        self.paired = QCheckBox("Paired / repeated measurements")
        self.test_cb = QComboBox()
        self.test_cb.addItems(stats.TESTS)
        f.addRow("Outcome (dependent variable)", self.out_cb)
        f.addRow("Group or second variable", self.grp_cb)
        f.addRow("", self.paired)
        f.addRow("Test", self.test_cb)
        self.v.addLayout(f)
        self.v.addLayout(_row(_btn("Recommend a test", self.recommend), _btn("Run test", self.run, True),
                              _btn("Save analysis to project", self.save), _btn("Make a figure from this data",
                                                                               self.to_figs)))
        self.outp = QTextBrowser()
        self.v.addWidget(self.outp, 1)
        self.res, self.reasons = None, []

    def load(self):
        f, _ = pick_file(self, "Load data", "", "Data (*.csv *.tsv *.txt *.xlsx *.xls *.sav *.mat *.docx)")
        if f:
            self.load_path(f)

    def load_path(self, f):
        try:
            self.df = stats.load_table(f)
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"Could not read the file:\n{e}")
            return
        self.path = f
        self.app.current_df, self.app.current_df_path = self.df, f
        self.file_lbl.setText(f"{Path(f).name}: {len(self.df)} rows × {self.df.shape[1]} columns")
        cols = [str(c) for c in self.df.columns]
        self.prev.setColumnCount(len(cols))
        self.prev.setHorizontalHeaderLabels(cols)
        _fill(self.prev, self.df.astype(str).values.tolist())
        for cb in (self.out_cb, self.grp_cb):
            cb.clear()
        self.out_cb.addItems(cols)
        self.grp_cb.addItem("(none)", None)
        for c in cols:
            self.grp_cb.addItem(c, c)

    def _args(self):
        return self.out_cb.currentText(), self.grp_cb.currentData()

    def recommend(self):
        if not self.need(self.df is not None, "Load a data file first."):
            return
        y, g = self._args()
        t, self.reasons = stats.recommend(self.df, y, g, self.paired.isChecked())
        self.test_cb.setCurrentText(t)
        self.outp.setHtml(f"<h3>Recommended: {t}</h3><ul>" + "".join(f"<li>{r}</li>" for r in self.reasons) + "</ul>"
                          "<p>Check that this matches your study design before running it.</p>")

    def run(self):
        if not self.need(self.df is not None, "Load a data file first."):
            return
        y, g = self._args()
        try:
            self.res = stats.run(self.df, self.test_cb.currentText(), y, g)
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"The test could not run:\n{e}")
            return
        r = self.res
        html = f"<h3>{r['test']}</h3><p>{r['text']}</p>"
        if r.get("groups"):
            html += "<table border=1 cellpadding=4><tr><th>Group</th><th>n</th><th>mean</th><th>SD</th><th>median</th></tr>"
            for k, s in r["groups"].items():
                html += f"<tr><td>{k}</td><td>{s['n']}</td><td>{s['mean']:.4g}</td><td>{s['sd']:.4g}</td><td>{s['median']:.4g}</td></tr>"
            html += "</table>"
        if r.get("table") and r["test"] == "Descriptive statistics":
            html += "<pre>" + self.df.describe(include="all").to_string() + "</pre>"
        self.outp.setHtml(html)

    def save(self):
        if not self.need(self.res is not None, "Run a test first.") or not self.need_project():
            return
        name = re.sub(r"\W+", "_", f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{self.res['test']}")
        out = stats.save_analysis(self.folder("analyses") / name, self.df, self.path, self.res, self.reasons)
        self.app.db.audit("analysis saved", {"folder": str(out), "test": self.res["test"]}, self.app.current_pid,
                          "Data & Statistics Lab")
        self.app.status(f"Saved data, script and results in {out}")
        open_path(out)

    def to_figs(self):
        if self.need(self.df is not None, "Load a data file first."):
            self.app.goto("figures")


# ======================================================================= Figures
class FiguresPage(_Page):
    title = "Figures & Models Studio"
    sub = "Publication-quality figures from your data, exported as 300 dpi PNG, SVG and PDF into the project."

    def build(self):
        self.kind = QComboBox()
        self.kind.addItems(list(figs.KINDS))
        self.kind.currentTextChanged.connect(self._hint)
        self.x, self.y, self.g = QComboBox(), QComboBox(), QComboBox()
        self.title_e = QLineEdit()
        self.newick = QPlainTextEdit()
        self.newick.setPlaceholderText("Newick tree, e.g. ((A:0.1,B:0.2):0.3,C:0.4);")
        self.newick.setMaximumHeight(60)
        self.hint = QLabel("")
        f = QFormLayout()
        f.addRow("Figure type", self.kind)
        f.addRow("", self.hint)
        f.addRow("X / label / score / time", self.x)
        f.addRow("Y / value / p / event", self.y)
        f.addRow("Group / colour (optional)", self.g)
        f.addRow("Title", self.title_e)
        f.addRow("Newick (tree only)", self.newick)
        self.v.addLayout(_row(_btn("Load data file...", self.load), _btn("Use data from Data Lab", self.use_lab),
                              QLabel("")))
        self.data_lbl = self.v.itemAt(self.v.count() - 1).layout().itemAt(2).widget()
        sp = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(f)
        ll.addLayout(_row(_btn("Draw figure", self.draw, True), _btn("Export PNG + SVG + PDF", self.export)))
        ll.addStretch(1)
        sp.addWidget(left)
        self.img = QLabel("No figure yet.")
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setMinimumSize(320, 300)
        sp.addWidget(self.img)
        sp.setSizes([420, 560])
        self.v.addWidget(sp, 1)
        self.df, self.fig = None, None
        self._hint(self.kind.currentText())

    def _hint(self, k):
        self.hint.setText(f"Needs: {figs.KINDS[k][0]} — {figs.KINDS[k][1]}")

    def load(self):
        f, _ = pick_file(self, "Load data", "", "Data (*.csv *.tsv *.txt *.xlsx *.xls *.sav *.mat)")
        if f:
            try:
                self.set_df(stats.load_table(f), Path(f).name)
            except Exception as e:
                QMessageBox.warning(self, "Tobofry", str(e))

    def use_lab(self, quiet=False):
        if getattr(self.app, "current_df", None) is not None:
            self.set_df(self.app.current_df, Path(self.app.current_df_path).name)
        elif not quiet:
            QMessageBox.information(self, "Tobofry", "Load data in the Data & Statistics Lab first, or use "
                                                     "'Load data file...' here.")

    def set_df(self, df, name):
        self.df = df
        self.data_lbl.setText(f"{name}: {len(df)} rows")
        cols = [str(c) for c in df.columns]
        for cb in (self.x, self.y, self.g):
            cb.clear()
            cb.addItem("(none)", None)
            for c in cols:
                cb.addItem(c, c)

    def refresh(self):
        if self.df is None and getattr(self.app, "current_df", None) is not None:
            self.use_lab(quiet=True)

    def draw(self):
        k = self.kind.currentText()
        if self.df is None and k != "Phylogenetic tree":
            QMessageBox.information(self, "Tobofry", "Load data first.")
            return
        extra = {"newick": self.newick.toPlainText()}
        try:
            import matplotlib.pyplot as plt

            if self.fig is not None:
                plt.close(self.fig)
            self.fig = figs.make(self.df, k, self.x.currentData(), self.y.currentData(), self.g.currentData(),
                                 self.title_e.text(), extra)
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"Could not draw this figure:\n{e}\n\n{figs.KINDS[k][0]}")
            return
        tmp = config.app_dir() / "_preview.png"
        self.fig.savefig(tmp, dpi=110)
        self.img.setPixmap(QPixmap(str(tmp)).scaled(max(320, self.img.width()), max(300, self.img.height()),
                                                     Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))

    def export(self):
        if not self.need(self.fig is not None, "Draw a figure first.") or not self.need_project():
            return
        name = re.sub(r"\W+", "_", self.title_e.text() or self.kind.currentText()).strip("_")
        base = self.folder("figures") / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{name}"
        paths = figs.save(self.fig, str(base))
        self.app.db.audit("figure exported", {"files": paths}, self.app.current_pid, "Figures & Models Studio")
        self.app.status(f"Saved {len(paths)} files in the project's figures folder.")
        open_path(base.parent)


# ======================================================================= Editorial
class EditorialPage(_Page):
    title = "Editorial & Peer Review"
    sub = ("Load the decision letter or reviewer report. Tobofry splits it into numbered comments, finds the passages "
           "each refers to, revises them with tracked changes, and drafts a point-by-point response letter.")

    def build(self):
        self.ver = self.version_combo()
        self.letter = QPlainTextEdit()
        self.letter.setPlaceholderText("Paste the reviewer comments / decision letter here, or load a file...")
        self.letter.setMaximumHeight(140)
        self.v.addLayout(_row(QLabel("Manuscript version"), self.ver, _btn("Load letter file...", self.load_letter)))
        self.v.addWidget(self.letter)
        self.bs = _btn("Analyse comments and revise", self.start, True)
        self.filter = QComboBox()
        self.filter.addItems(["All comments", "Completed", "Pending (author)"])
        self.filter.currentIndexChanged.connect(self.show_rows)
        self.v.addLayout(_row(self.bs, QLabel("Show"), self.filter, _btn("Open outputs", self.open_out)))
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.tab = _table(["Comment", "Reviewer", "Type", "Status", "Action", "Changed passages"])
        self.tab.itemSelectionChanged.connect(self.detail)
        sp.addWidget(self.tab)
        self.det = QTextBrowser()
        sp.addWidget(self.det)
        sp.setSizes([620, 420])
        self.v.addWidget(sp, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        self.v.addWidget(self.log)
        self.rows, self.out = [], None
        self.w = Worker(self, self._done, logbox=self.log, button=self.bs)

    def refresh(self):
        self.fill_versions(self.ver)

    def load_letter(self):
        f, _ = pick_file(self, "Reviewer letter", "", "Letters (*.docx *.pdf *.txt *.md)")
        if f:
            self.letter.setPlainText(editorial.read_letter(f))

    def start(self):
        client = self.ai()
        path = self.ver.currentData()
        text = self.letter.toPlainText().strip()
        if not client or not self.need_version(path) or not self.need(
                len(text) >= 20, "Paste the reviewer comments or load the letter file first."):
            return
        self.out = self.folder("editorial") / f"{_dt.datetime.now():%Y%m%d_%H%M%S}"
        self.log.clear()
        out = self.out
        self.w.start(lambda: editorial.process(client, path, text, out, log=self.w.sig.log.emit))

    def _done(self, r):
        self.rows, split = r
        pend = sum(x["status"] != "completed" for x in self.rows)
        if pend:
            self.app.db.add_task(self.app.current_pid, f"Complete {pend} reviewer points marked for the authors",
                                 "Editorial & Peer Review")
        self.app.notify(f"Reviewer response drafted: {len(self.rows) - pend} done, {pend} need the authors.",
                        "success", self.app.current_pid)
        self.show_rows()

    def show_rows(self):
        f = self.filter.currentText()
        rows = [r for r in self.rows if f == "All comments" or (f == "Completed") == (r["status"] == "completed")]
        _fill(self.tab, [[r["id"], r.get("reviewer"), r.get("type"), r["status"], r.get("action"),
                          "; ".join(r.get("changes", []))] for r in rows], [self.rows.index(r) for r in rows])

    def detail(self):
        sel = self.tab.selectionModel().selectedRows()
        if sel:
            r = self.rows[self.tab.item(sel[0].row(), 0).data(Qt.ItemDataRole.UserRole)]
            todo = f"<p style='color:#c0392b'><b>Authors to do:</b> {r['author_todo']}</p>" if r.get("author_todo") else ""
            self.det.setHtml(f"<h3>{r['id']} — {r.get('reviewer')}</h3><p><i>{r['text']}</i></p>"
                             f"<p><b>Response:</b> {r.get('response', '')}</p>{todo}")

    def open_out(self):
        if self.need(self.out and Path(self.out).exists(), "Run 'Analyse comments and revise' first."):
            open_path(self.out)


# ======================================================================= Proposal & IP
class IPPage(_Page):
    title = "Proposal & IP Studio"
    sub = ("Convert a manuscript into a proposal, grant application, invention disclosure, patent draft and more. "
           "Patent and IP drafts carry 'Draft for patent attorney review - not filed' on every page.")

    def build(self):
        self.ver = self.version_combo()
        self.target = QComboBox()
        self.target.addItems([k for k in convert.TARGETS if k not in ("Video abstract script", "Graphical abstract plan")])
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Optional instructions, e.g. funder name, page limit, claim focus")
        self.bg = _btn("Generate document", self.gen, True)
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        f.addRow("Convert into", self.target)
        f.addRow("Instructions", self.notes)
        self.v.addLayout(f)
        self.v.addWidget(self.bg)
        pa = QGroupBox("Prior-art search (preliminary; not a patentability opinion)")
        pl = QHBoxLayout(pa)
        self.pq = QLineEdit()
        self.pq.setPlaceholderText("Key technical features, e.g. 'phage lysin biofilm wound dressing'")
        pl.addWidget(self.pq, 1)
        pl.addWidget(_btn("Search Lens.org", self.lens))
        for name in ("Espacenet", "Google Patents", "WIPO PATENTSCOPE"):
            pl.addWidget(_btn(name, lambda _=False, n=name: webbrowser.open(
                bio.BROWSER_LINKS[n].format(q=quote(self.pq.text())))))
        self.v.addWidget(pa)
        self.docs = QListWidget()
        self.docs.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        file_list_menu(self, self.docs, self.refresh)
        self.v.addWidget(QLabel("Generated documents (double-click to open):"))
        self.v.addWidget(self.docs, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.v.addWidget(self.log)
        self.w = Worker(self, self._done, logbox=self.log, button=self.bg)
        self.wl = Worker(self, self._lens_done, logbox=self.log)

    def refresh(self):
        self.fill_versions(self.ver)
        self.docs.clear()
        if self.app.current_pid:
            for f in sorted(self.folder("documents").glob("*.docx"), reverse=True):
                it = QListWidgetItem(f.name)
                it.setData(Qt.ItemDataRole.UserRole, str(f))
                self.docs.addItem(it)

    def gen(self):
        client, path, target = self.ai(), self.ver.currentData(), self.target.currentText()
        if not client or not self.need_version(path):
            return
        out = self.folder("documents") / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'\W+', '_', target)}.docx"
        notes = self.notes.text()
        self.log.appendPlainText(f"Generating {target} with {client.describe()} ...")

        def job():
            data = convert.convert(client, path, target, notes, log=self.w.sig.log.emit)
            return convert.write_docx(data, target, out)
        self.w.start(job)

    def _done(self, out):
        self.app.db.audit("document generated", {"file": str(out)}, self.app.current_pid, "Proposal & IP Studio")
        if "patent" in str(out).lower() or "invention" in str(out).lower():
            self.app.db.add_task(self.app.current_pid, f"Patent attorney review required: {Path(out).name}",
                                 "Proposal & IP Studio")
        self.log.appendPlainText(f"Saved {out}")
        self.refresh()

    def lens(self):
        q = self.pq.text().strip()
        if self.need(q, "Type the key technical features to search for."):
            keys = self.app.keys()
            self.wl.start(lambda: bio.lookup("Patents (Lens.org)", q, 100, keys))

    def _lens_done(self, rows):
        self.log.appendPlainText(f"{len(rows)} patent documents found:")
        for r in rows:
            self.log.appendPlainText(f"  {r['id']}  {r['name']}  {r['url']}")
        if self.app.current_pid:
            self.app.db.log_search(self.app.current_pid, "Proposal & IP Studio", "Lens.org", self.pq.text(), len(rows))


# ======================================================================= Presentation
class PresentationPage(_Page):
    title = "Presentation Studio"
    sub = "PowerPoint deck, graphical abstract and video abstract script from your manuscript."

    def build(self):
        self.ver = self.version_combo()
        self.n = QSpinBox()
        self.n.setRange(4, 40)
        self.n.setValue(12)
        self.aud = QComboBox()
        self.aud.addItems(["conference", "lab meeting", "thesis defence", "general public", "funders"])
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        f.addRow("Slides", self.n)
        f.addRow("Audience", self.aud)
        self.v.addLayout(f)
        self.b1 = _btn("Make PowerPoint", self.ppt, True)
        self.b2 = _btn("Graphical abstract", lambda: self.doc("Graphical abstract plan"))
        self.b3 = _btn("Video abstract script + storyboard", lambda: self.doc("Video abstract script"))
        self.v.addLayout(_row(self.b1, self.b2, self.b3))
        self.files = QListWidget()
        self.files.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        file_list_menu(self, self.files, self.refresh)
        self.v.addWidget(QLabel("Files (double-click to open; right-click to rename or delete):"))
        self.v.addWidget(self.files, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        self.v.addWidget(self.log)
        self.w = Worker(self, self._done, logbox=self.log)

    def refresh(self):
        self.fill_versions(self.ver)
        self.files.clear()
        if self.app.current_pid:
            d = self.folder("documents")
            for f in sorted([*d.glob("*.pptx"), *d.glob("*abstract*")], reverse=True):
                it = QListWidgetItem(f.name)
                it.setData(Qt.ItemDataRole.UserRole, str(f))
                self.files.addItem(it)

    def ppt(self):
        client, path = self.ai(), self.ver.currentData()
        if not client or not self.need_version(path):
            return
        out = self.folder("documents") / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_slides.pptx"
        n, aud = self.n.value(), self.aud.currentText()
        self.log.appendPlainText("Building slides...")
        self.w.start(lambda: convert.write_pptx(convert.slides(client, path, n, aud, log=self.w.sig.log.emit), out))

    def doc(self, target):
        client, path = self.ai(), self.ver.currentData()
        if not client or not self.need_version(path):
            return
        stamp = f"{_dt.datetime.now():%Y%m%d_%H%M%S}"
        d = self.folder("documents")

        def job():
            data = convert.convert(client, path, target, log=self.w.sig.log.emit)
            out = convert.write_docx(data, target, d / f"{stamp}_{re.sub(r'\W+', '_', target)}.docx")
            if target.startswith("Graphical"):
                convert.graphical_abstract_png(data, d / f"{stamp}_graphical_abstract.png")
            return out
        self.log.appendPlainText(f"Creating {target}...")
        self.w.start(job)

    def _done(self, out):
        self.log.appendPlainText(f"Saved {out}")
        self.app.db.audit("presentation file created", {"file": str(out)}, self.app.current_pid, "Presentation Studio")
        self.refresh()


# ======================================================================= Bioinformatics
class BioPage(_Page):
    title = "Bioinformatics & Patents"
    sub = "Look up genes, proteins, structures, pathways, interactions, variants, datasets, compounds and patents."

    def build(self):
        self.db_cb = QComboBox()
        self.db_cb.addItems(list(bio.DATABASES))
        self.nres = QSpinBox()
        self.nres.setRange(1, 100000)
        self.nres.setValue(50)
        self.q = QLineEdit()
        self.q.setPlaceholderText("e.g. TP53 human, P04637, aspirin, BRCA1 pathogenic")
        self.q.returnPressed.connect(self.go)
        self.bs = _btn("Search", self.go, True)
        self.v.addLayout(_row(self.db_cb, self.q, QLabel("results"), self.nres, self.bs, stretch=False))
        links = [_btn(n, lambda _=False, n=n: webbrowser.open(bio.BROWSER_LINKS[n].format(q=quote(self.q.text()))))
                 for n in bio.BROWSER_LINKS]
        self.v.addLayout(_row(QLabel("Open in browser:"), *links))
        self.tab = _table(["ID", "Name", "Details", "Link"])
        self.tab.itemDoubleClicked.connect(lambda it: webbrowser.open(self.tab.item(it.row(), 3).text()))
        self.v.addWidget(self.tab, 1)
        self.st = QLabel("")
        self.v.addWidget(self.st)
        self.w = Worker(self, self._done, button=self.bs)

    def go(self):
        q, d = self.q.text().strip(), self.db_cb.currentText()
        if self.need(q, "Type a gene, protein, compound, variant or keyword to look up."):
            keys = self.app.keys()
            self.st.setText(f"Searching {d}...")
            n = self.nres.value()
            self.w.start(lambda: (d, q, bio.lookup(d, q, n, keys)))

    def _done(self, r):
        d, q, rows = r
        _fill(self.tab, [[x["id"], x["name"], x["details"], x["url"]] for x in rows])
        self.tab.setColumnWidth(1, 320)
        self.st.setText(f"{len(rows)} results from {d}. Double-click a row to open it.")
        if self.app.current_pid:
            self.app.db.log_search(self.app.current_pid, "Bioinformatics & Patents", d, q, len(rows))


# ======================================================================= Daily monitor
class MonitorPage(_Page):
    title = "Daily AI Monitor"
    sub = ("Watch lists per project. Once a day Tobofry searches OpenAlex and PubMed for new papers and tools and "
           "writes a daily note: discovered, changed, completed, needs attention, new tools, next tasks.")

    def build(self):
        self.q = QLineEdit()
        self.q.setPlaceholderText("Add a watch query, e.g. 'Pseudomonas persister antibiotic tolerance'")
        self.v.addLayout(_row(self.q, _btn("Add to watch list", self.add), stretch=False))
        self.watch = _table(["Query", "Active", "Last checked"])
        self.watch.setMaximumHeight(160)
        self.v.addWidget(self.watch)
        self.brun = _btn("Run monitor now", self.run_now, True)
        context_menu(self.watch, [("Edit query...", self.edit_watch), ("Pause / resume", self.toggle), None,
                                  ("Delete", self.delete)])
        self.v.addLayout(_row(_btn("Edit selected", self.edit_watch), _btn("Pause / resume selected", self.toggle),
                              _btn("Delete selected", self.delete),
                              self.brun, _btn("Schedule daily 08:00 (Windows)", self.schedule)))
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.notes = QListWidget()
        self.notes.currentItemChanged.connect(self.show_note)
        context_menu(self.notes, [("Delete note", self._del_note)])
        sp.addWidget(self.notes)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        sp.addWidget(self.view)
        sp.setSizes([200, 700])
        self.v.addWidget(sp, 1)
        self.w = Worker(self, self._done, button=self.brun)

    def refresh(self):
        pid = self.app.current_pid
        ws = self.app.db.list_watches(pid) if pid else []
        _fill(self.watch, [[w["query"], "yes" if w["active"] else "paused", (w["last_run"] or "never")[:16]] for w in ws],
              [w["id"] for w in ws])
        self.watch.setColumnWidth(0, 420)
        self.notes.clear()
        for n in (self.app.db.list_notes(pid) if pid else []):
            it = QListWidgetItem(n["day"])
            it.setData(Qt.ItemDataRole.UserRole, n["text"])
            it.setData(Qt.ItemDataRole.UserRole + 1, n["id"])
            self.notes.addItem(it)
        if self.notes.count():
            self.notes.setCurrentRow(0)

    def _sel(self):
        return [self.watch.item(i.row(), 0).data(Qt.ItemDataRole.UserRole) for i in self.watch.selectionModel().selectedRows()]

    def add(self):
        if self.need_project() and self.need(self.q.text().strip(), "Type the watch query first."):
            self.app.db.add_watch(self.app.current_pid, self.q.text().strip())
            self.q.clear()
            self.refresh()

    def edit_watch(self):
        ids = self._sel()
        if not self.need(ids, "Select a watch query first."):
            return
        w = next(x for x in self.app.db.list_watches(self.app.current_pid) if x["id"] == ids[0])
        q, ok = QInputDialog.getText(self, "Edit watch query", "Query:", text=w["query"])
        if ok and q.strip():
            self.app.db.update_watch(w["id"], q.strip())
            self.refresh()

    def _del_note(self):
        it = self.notes.currentItem()
        if it and _ok(self, "Delete this daily note?"):
            self.app.db.delete_note(it.data(Qt.ItemDataRole.UserRole + 1))
            self.refresh()

    def toggle(self):
        if not self.need(self._sel(), "Select a watch query first."):
            return
        for wid in self._sel():
            w = next(x for x in self.app.db.list_watches(self.app.current_pid) if x["id"] == wid)
            self.app.db.set_watch_active(wid, not w["active"])
        self.refresh()

    def delete(self):
        if not self.need(self._sel(), "Select a watch query first.") or not _ok(self, "Delete the selected watch queries?"):
            return
        for wid in self._sel():
            self.app.db.delete_watch(wid)
        self.refresh()

    def run_now(self, quiet=False):
        if not self.app.db.list_watches(active_only=True):
            if not quiet:
                QMessageBox.information(self, "Tobofry", "Add a watch query first (type it above and click "
                                                         "'Add to watch list'), or use 'Watch this query daily' in "
                                                         "Literature Intelligence.")
            return
        db, keys = self.app.db, self.app.keys()
        self.w.start(lambda: monitor.run_once(db, keys, log=lambda *a: None))

    def _done(self, notes):
        self.app.status(f"Monitor finished: daily notes written for {len(notes)} project(s).")
        self.app.tray_message("Tobofry daily monitor", f"Daily notes ready for {len(notes)} project(s).")
        self.app.refresh_all()

    def show_note(self, it, _=None):
        if it:
            self.view.setMarkdown(it.data(Qt.ItemDataRole.UserRole))

    def schedule(self):
        try:
            out = monitor.schedule_windows_task("08:00")
            QMessageBox.information(self, "Tobofry", f"Scheduled in Windows Task Scheduler.\n{out}")
        except Exception as e:
            QMessageBox.information(self, "Tobofry", f"{e}\n\nWhile Tobofry is open it also checks once a day by itself.")


# ======================================================================= Collaboration
class CollabPage(_Page):
    title = "Collaboration"
    sub = ("Share projects with co-authors through a shared folder (OneDrive, Dropbox, Google Drive) or by sending a "
           "project package. Everything travels with the package: files, references, tasks and shared notes.")

    def build(self):
        self.shared = QLineEdit(self.app.cfg.get("shared_folder", ""))
        self.author = QLineEdit(self.app.cfg.get("author_name", ""))
        f = QFormLayout()
        f.addRow("Shared folder", self.shared)
        f.addRow("Your name (shown to co-authors)", self.author)
        self.v.addLayout(f)
        self.v.addLayout(_row(_btn("Choose shared folder...", self.choose),
                              _btn("Publish this project to the shared folder", self.publish, True),
                              _btn("Export package to a file...", self.export),
                              _btn("Import package...", self.imp)))
        self.v.addWidget(QLabel("Packages in the shared folder (double-click to import as a project):"))
        self.pk = QListWidget()
        self.pk.itemDoubleClicked.connect(lambda it: self._import(it.data(Qt.ItemDataRole.UserRole)))
        self.v.addWidget(self.pk, 1)
        g = QGroupBox("Shared notes for this project (travel with the package)")
        gl = QVBoxLayout(g)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Write a note for your co-authors and press Enter")
        self.note.returnPressed.connect(self.add_note)
        self.notes = QListWidget()
        gl.addWidget(self.note)
        gl.addWidget(self.notes)
        self.v.addWidget(g, 1)
        context_menu(self.notes, [("Edit note...", self._edit_note), ("Delete note", self._del_note)])
        context_menu(self.pk, [("Import as project", lambda: self.pk.currentItem() and self._import(
            self.pk.currentItem().data(Qt.ItemDataRole.UserRole))), None, ("Delete package", self._del_pkg)])

    def _edit_note(self):
        it = self.notes.currentItem()
        if it:
            t, ok = QInputDialog.getText(self, "Edit note", "Note:", text=it.data(Qt.ItemDataRole.UserRole + 1))
            if ok and t.strip():
                self.app.db.update_shared_note(it.data(Qt.ItemDataRole.UserRole), t.strip())
                self.refresh()

    def _del_note(self):
        it = self.notes.currentItem()
        if it and _ok(self, "Delete this note?"):
            self.app.db.delete_shared_note(it.data(Qt.ItemDataRole.UserRole))
            self.refresh()

    def _del_pkg(self):
        it = self.pk.currentItem()
        if it and _ok(self, "Move this package to the Recycle Bin?"):
            trash(it.data(Qt.ItemDataRole.UserRole))
            self.refresh()

    def _save_cfg(self):
        self.app.cfg["shared_folder"] = self.shared.text().strip()
        self.app.cfg["author_name"] = self.author.text().strip()
        config.save_config(self.app.cfg)

    def refresh(self):
        self.pk.clear()
        for p in collab.list_packages(self.shared.text().strip()):
            it = QListWidgetItem(f"{p.name}   ({_dt.datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M})")
            it.setData(Qt.ItemDataRole.UserRole, str(p))
            self.pk.addItem(it)
        self.notes.clear()
        if self.app.current_pid:
            for n in self.app.db.list_shared_notes(self.app.current_pid):
                it = QListWidgetItem(f"{n['created'][:16]}  {n['author']}: {n['text']}")
                it.setData(Qt.ItemDataRole.UserRole, n["id"])
                it.setData(Qt.ItemDataRole.UserRole + 1, n["text"])
                self.notes.addItem(it)

    def choose(self):
        d = QFileDialog.getExistingDirectory(self, "Shared folder (e.g. inside OneDrive)")
        if d:
            self.shared.setText(d)
            self._save_cfg()
            self.refresh()

    def publish(self):
        if not self.need_project() or not self.need(self.shared.text().strip(),
                                                    "Choose a shared folder first (e.g. inside OneDrive)."):
            return
        self._save_cfg()
        db, pid, dest, who = self.app.db, self.app.current_pid, self.shared.text().strip(), self.author.text()
        self.wc = Worker(self, lambda p: (self.app.status(f"Published {p.name}"), self.refresh()))
        self.wc.start(lambda: collab.export_package(db, pid, dest, who))

    def export(self):
        if not self.need_project():
            return
        d = QFileDialog.getExistingDirectory(self, "Save package in")
        if d:
            p = collab.export_package(self.app.db, self.app.current_pid, d, self.author.text())
            self.app.status(f"Saved {p}")

    def imp(self):
        f, _ = pick_file(self, "Import project package", "", "Tobofry package (*.tobofry.zip *.zip)")
        if f:
            self._import(f)

    def _import(self, f):
        try:
            pid = collab.import_package(self.app.db, f)
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"Import failed:\n{e}")
            return
        self.app.open_project(pid)

    def add_note(self):
        if self.need_project() and self.need(self.note.text().strip(), "Write the note first."):
            self._save_cfg()
            self.app.db.add_shared_note(self.app.current_pid, self.author.text() or "me", self.note.text().strip())
            self.note.clear()
            self.refresh()


# ======================================================================= Integrations
class IntegrationsPage(_Page):
    title = "Integrations"
    sub = ("Connections to other research software. Keys are stored in Windows Credential Manager. "
           "Mendeley, EndNote and Google Scholar exchange references through RIS/BibTeX files.")

    def build(self):
        c = self.app.cfg
        g = QGroupBox("Accounts and API keys")
        f = QFormLayout(g)
        self.z_user = QLineEdit(c.get("zotero_user", ""))
        self.keys = {}
        for name, label in (("zotero", "Zotero API key (write access)"), ("lens", "Lens.org patent API token"),
                            ("ncbi", "NCBI API key (optional, faster PubMed)"),
                            ("s2", "Semantic Scholar API key (optional)"), ("brave", "Brave Search API key"),
                            ("serpapi", "SerpAPI key (Google results)")):
            e = QLineEdit(config.get_api_key(c, name))
            e.setEchoMode(QLineEdit.EchoMode.Password)
            self.keys[name] = e
        f.addRow("Zotero user ID (zotero.org/settings/keys)", self.z_user)
        f.addRow("Zotero API key", self.keys["zotero"])
        f.addRow("Lens.org token", self.keys["lens"])
        f.addRow("NCBI API key", self.keys["ncbi"])
        f.addRow("Semantic Scholar key", self.keys["s2"])
        f.addRow(QLabel("<b>Web search without AI</b> - Wikipedia is free with no key. For the whole web: your own "
                        "SearXNG server (free), or a Brave Search or SerpAPI key (paid services with small free "
                        "allowances). Google's own Custom Search API no longer accepts new users."))
        self.searx = QLineEdit(c.get("searxng_url", ""))
        self.searx.setPlaceholderText("e.g. http://localhost:8888 (JSON output enabled)")
        f.addRow("SearXNG address", self.searx)
        f.addRow("Brave Search key", self.keys["brave"])
        f.addRow("SerpAPI key", self.keys["serpapi"])
        f.addRow("", _btn("Save keys", self.save, True))
        self.v.addWidget(g)
        g2 = QGroupBox("Software")
        gl = QVBoxLayout(g2)
        gl.addLayout(_row(_btn("Open project folder", lambda: self.need_project() and open_path(
            self.app.db.get_project(self.app.current_pid)["folder"])),
                          _btn("Open latest revised manuscript in Word", self.open_word),
                          _btn("Open latest change log in Excel", self.open_excel)))
        gl.addLayout(_row(_btn("Run an R script...", lambda: self.run_script("R")),
                          _btn("Run a Python script...", lambda: self.run_script("python")),
                          _btn("Overleaf: export BibTeX + open Overleaf", self.overleaf),
                          _btn("Open GitHub repository", lambda: webbrowser.open(
                              f"https://github.com/{self.app.cfg.get('update_repo') or ''}"))))
        gl.addLayout(_row(_btn("Prepare AJE editing package", self.aje),
                          _btn("Mendeley: how to exchange references", self.mendeley_help)))
        self.v.addWidget(g2)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.v.addWidget(self.out, 1)

    def save(self):
        self.app.cfg["zotero_user"] = self.z_user.text().strip()
        self.app.cfg["searxng_url"] = self.searx.text().strip()
        for name, e in self.keys.items():
            config.set_api_key(self.app.cfg, name, e.text().strip())
        config.save_config(self.app.cfg)
        self.app.db.audit("integration keys saved", {"services": [k for k, e in self.keys.items() if e.text().strip()]},
                          module="Integrations")
        self.app.status("Keys saved.")

    def _latest(self, prefix):
        if not self.need_project():
            return None
        for r in self.app.db.list_runs(self.app.current_pid):
            if r["out_dir"] and Path(r["out_dir"]).exists():
                for f in Path(r["out_dir"]).glob(prefix + "*"):
                    return f
        QMessageBox.information(self, "Tobofry", "No finished revision in this project yet.")
        return None

    def open_word(self):
        f = self._latest("03_")
        if f:
            open_path(f)

    def open_excel(self):
        f = self._latest("04_")
        if f:
            open_path(f)

    def run_script(self, kind):
        f, _ = pick_file(self, f"{kind} script", "", "R (*.R *.r)" if kind == "R" else "Python (*.py)")
        if not f:
            return
        exe = shutil.which("Rscript") if kind == "R" else (shutil.which("python") or shutil.which("py"))
        if not exe:
            QMessageBox.information(self, "Tobofry", f"{'R (Rscript)' if kind == 'R' else 'Python'} was not found on "
                                                     "this PC. Install it and make sure it is on the PATH.")
            return
        if self.app.cfg.get("confirm_scripts", True) and QMessageBox.question(
                self, "Tobofry", f"Run this script on your computer?\n{f}") != QMessageBox.StandardButton.Yes:
            return
        r = subprocess.run([exe, f], cwd=str(Path(f).parent), capture_output=True, text=True, timeout=3600)
        self.out.setPlainText(r.stdout + ("\n--- errors ---\n" + r.stderr if r.stderr else ""))
        self.app.db.audit("script run", {"script": f, "exit": r.returncode}, self.app.current_pid, "Integrations")

    def overleaf(self):
        if not self.need_project():
            return
        lib = self.app.db.list_references(self.app.current_pid)
        p = self.folder("exports") / "references.bib"
        p.write_text(refs.to_bibtex(lib), encoding="utf-8")
        self.out.setPlainText(f"Saved {len(lib)} references to {p}.\nIn Overleaf: Upload > choose references.bib, "
                              "then use \\bibliography{references}.")
        webbrowser.open("https://www.overleaf.com/project")
        open_path(p.parent)

    def aje(self):
        f3, f4 = self._latest("02_"), self._latest("04_")
        if not f3:
            return
        dest = self.folder("exports") / f"AJE_package_{_dt.datetime.now():%Y%m%d}.zip"
        with zipfile.ZipFile(dest, "w") as z:
            for f in (f3, f4):
                if f:
                    z.write(f, f.name)
        self.out.setPlainText(f"Created {dest} (clean manuscript + change log). Upload it on AJE's site; AJE offers no "
                              "public API for direct submission.")
        webbrowser.open("https://www.aje.com/")
        open_path(dest.parent)

    def mendeley_help(self):
        self.out.setPlainText("Mendeley Reference Manager: File > Export > RIS (or BibTeX), then Reference Manager > "
                              "Import RIS / BibTeX in Tobofry. To send Tobofry references to Mendeley, export RIS here "
                              "and use File > Import in Mendeley. Direct sync needs an app registered by you at "
                              "dev.mendeley.com, which a future version can use.")


# ======================================================================= Journal Finder
class JournalPage(_Page):
    title = "Journal Finder"
    sub = ("Search journals by name or subject, or let Tobofry suggest journals that publish work like yours. "
           "Choosing a journal sets the project's reference style automatically (from the journal's official "
           "Citation Style Language file when one exists).")

    def build(self):
        self.cur = QLabel("")
        self.cur.setWordWrap(True)
        self.v.addWidget(self.cur)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Journal name or subject, e.g. 'biofilms', 'Journal of Antimicrobial Chemotherapy'")
        self.q.returnPressed.connect(self.search)
        self.oa = QCheckBox("Open access only")
        self.bs = _btn("Search journals", self.search, True)
        self.bg = _btn("Suggest journals for this manuscript", self.suggest)
        self.v.addLayout(_row(self.q, self.oa, self.bs, self.bg, stretch=False))
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.tab = _table(["Journal", "Publisher", "ISSN", "Open access", "APC (USD)", "2-yr citedness", "h-index",
                           "Matching papers"])
        self.tab.itemSelectionChanged.connect(self.detail)
        sp.addWidget(self.tab)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.det = QTextBrowser()
        self.det.setOpenExternalLinks(True)
        rl.addWidget(self.det, 1)
        self.buse = _btn("Use this journal for the project", self.use, True)
        rl.addWidget(self.buse)
        self.style_cb = QComboBox()
        self.style_cb.addItems(list(styles.STYLES))
        rl.addLayout(_row(QLabel("Reference style"), self.style_cb, _btn("Set manually", self.set_manual)))
        sp.addWidget(right)
        sp.setSizes([700, 330])
        self.v.addWidget(sp, 1)
        self.st = QLabel("")
        self.v.addWidget(self.st)
        self.rows = []
        self.w = Worker(self, self._done)
        self.wu = Worker(self, self._used, button=self.buse)

    def refresh(self):
        p = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
        if p and p.get("journal"):
            self.cur.setText(f"<b>Target journal:</b> {p['journal']} ({p.get('journal_issn') or 'ISSN n/a'}) — "
                             f"<b>reference style:</b> {p.get('ref_style')} ({p.get('cite_format')}). "
                             f"<span style='color:gray'>{p.get('style_source') or ''}</span>")
            if p.get("ref_style") in styles.STYLES:
                self.style_cb.setCurrentText(p["ref_style"])
        else:
            self.cur.setText("No target journal set for this project. Choosing one is optional.")

    def search(self):
        q = self.q.text().strip()
        if q:
            oa = self.oa.isChecked()
            self.st.setText("Searching journals...")
            self.w.start(lambda: journals.search(q, oa))

    def suggest(self):
        p = self.need_project()
        if not p:
            return
        text0 = " ".join(x for x in (p.get("topic"), p.get("description")) if x)
        ups = self.app.db.list_uploads(p["id"])
        if not text0.strip() and not ups:
            QMessageBox.information(self, "Tobofry", "Add a manuscript or a project topic first.")
            return
        path = ups[0]["stored_path"] if ups else None
        oa = self.oa.isChecked()
        self.st.setText("Finding journals that publish similar work...")

        def job():
            text = text0
            if path:
                try:
                    from ..core.extract import read_manuscript
                    ms = read_manuscript(path)
                    text = " ".join([text] + [x.text for x in ms.paras[:6] if x.text.strip()])
                except Exception:
                    pass
            if not text.strip():
                raise RuntimeError("Add a manuscript or a project topic first.")
            return journals.suggest_for_topic(text, oa_only=oa)
        self.w.start(job)

    def _done(self, rows):
        self.rows = rows
        _fill(self.tab, [[r["name"], r["publisher"], r["issn"], "yes" if r["open_access"] else "no",
                          r["apc_usd"] if r["apc_usd"] is not None else "", _f(r["citedness_2yr"]), r["h_index"] or "",
                          r.get("matching_papers", "")] for r in rows], list(range(len(rows))))
        self.tab.setColumnWidth(0, 260)
        self.st.setText(f"{len(rows)} journals (OpenAlex). 2-yr citedness is OpenAlex's impact-factor-like measure, "
                        "not the official Journal Impact Factor.")

    def _sel(self):
        s = self.tab.selectionModel().selectedRows()
        return self.rows[self.tab.item(s[0].row(), 0).data(Qt.ItemDataRole.UserRole)] if s else None

    def detail(self):
        r = self._sel()
        if r:
            self.det.setHtml(f"<h3>{r['name']}</h3><p>{r['publisher']}<br>ISSN {r['issn']}</p>"
                             f"<p>Open access: {'yes' if r['open_access'] else 'no'}"
                             f"{' (in DOAJ)' if r['in_doaj'] else ''}; APC: "
                             f"{('USD ' + str(r['apc_usd'])) if r['apc_usd'] is not None else 'not listed'}</p>"
                             f"<p>Articles: {r['works'] or ''}; h-index: {r['h_index'] or ''}</p>"
                             f"<p>Topics: {r['topics']}</p>"
                             + (f"<p><a href='{r['homepage']}'>Journal homepage and author guidelines</a></p>"
                                if r["homepage"] else ""))

    def use(self):
        r = self._sel()
        if not r or not self.need_project():
            return
        field = self.app.db.get_project(self.app.current_pid).get("field") or ""
        self.st.setText(f"Finding the reference style of {r['name']}...")
        self.wu.start(lambda: (r, journals.reference_settings(r["name"], field)))

    def _used(self, res):
        r, st = res
        self.app.db.update_project(self.app.current_pid, journal=r["name"], journal_issn=r["issn"],
                                   ref_style=st["style"], cite_format=st["citation_format"], style_source=st["source"])
        self.app.status(f"Target journal set: {r['name']} — reference style {st['style']}.")
        self.st.setText(st["source"])
        self.refresh()

    def set_manual(self):
        if not self.need_project():
            return
        s = self.style_cb.currentText()
        self.app.db.update_project(self.app.current_pid, ref_style=s, cite_format=styles.STYLES[s][0],
                                   style_source="Set manually")
        self.refresh()


def _f(x):
    return f"{x:.2f}" if isinstance(x, (int, float)) else ""
