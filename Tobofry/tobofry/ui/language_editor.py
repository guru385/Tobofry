"""Language Editor: a separate window for line-by-line language review with approve / reject,
paraphrasing, dictionary, synonyms and antonyms. Works fully offline."""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QTextEdit,
                               QToolBar, QVBoxLayout, QWidget)

from ..services import language as L

CAT_COLOURS = {"Spelling": "#e53935", "Grammar": "#fb8c00", "Punctuation": "#8e24aa", "Word choice": "#d81b60",
               "Conciseness": "#1e88e5", "Clarity": "#00897b", "Tone": "#6d4c41", "Style": "#757575",
               "Numbers & units": "#3949ab", "Consistency": "#43a047"}
CATEGORIES = list(CAT_COLOURS)


def read_paragraphs(path):
    """Paragraph texts in Word order (body paragraphs), or extracted paragraphs for PDF/text."""
    path = Path(path)
    if path.suffix.lower() == ".docx":
        from docx import Document
        return [p.text for p in Document(str(path)).paragraphs]
    from ..core.extract import read_manuscript
    return [p.text for p in read_manuscript(path).paras]


def save_tracked(src, out, original, current, author="Tobofry Language Editor", new_refs=(), ref_anchor=None):
    """Write every changed paragraph into a copy of the Word file as native tracked changes, and add new reference
    entries after paragraph `ref_anchor` (or at the end) as tracked insertions.
    Paragraphs containing fields (EndNote, Zotero, Mendeley) are left unchanged and reported."""
    from docx import Document
    from ..core.outputs import _Ids, _date, _mark, _mark_paragraph, _new_para_after, _run, _first_rpr, tracked_replace
    doc = Document(str(src))
    ids, changed, skipped = _Ids(), 0, []
    paras = list(doc.paragraphs)
    if new_refs:
        anchor = paras[ref_anchor] if ref_anchor is not None and ref_anchor < len(paras) else paras[-1]
        el, date = anchor._p, _date()
        rpr = _first_rpr(anchor._p)
        for text in new_refs:
            p = _new_para_after(el, anchor._p)
            ins = _mark("w:ins", ids, author, date)
            ins.append(_run(text, rpr))
            p.append(ins)
            _mark_paragraph(p, "w:ins", ids, author, date)
            el = p
    for i, p in enumerate(paras):
        if i >= len(current) or current[i] == original[i]:
            continue
        xml = p._p.xml
        if "w:fldChar" in xml or "w:instrText" in xml or "w:fldSimple" in xml:
            skipped.append(i + 1)
            continue
        tracked_replace(p._p, p.text, current[i], ids, author=author)
        changed += 1
    doc.save(str(out))
    return changed, skipped


def save_clean(out, current, title=""):
    from docx import Document
    doc = Document()
    for t in current:
        doc.add_paragraph(t)
    doc.save(str(out))


class _BgSig(QObject):
    done = Signal(object)
    failed = Signal(str)


def _bg(owner, fn, on_done, on_fail=None):
    """Run fn() in a background thread and deliver the result on the GUI thread (never blocks the window)."""
    import threading
    sig = _BgSig(owner)
    sig.done.connect(on_done)
    if on_fail:
        sig.failed.connect(on_fail)

    def run():
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001
            try:
                sig.failed.emit(str(e) or e.__class__.__name__)
            except RuntimeError:
                pass
            return
        try:
            sig.done.emit(r)
        except RuntimeError:
            pass          # window closed meanwhile
    threading.Thread(target=run, daemon=True).start()
    return sig


class LanguageEditor(QMainWindow):
    def __init__(self, app, path, project=None):
        super().__init__(app)
        self.app, self.path, self.project = app, Path(path), project
        self.setWindowTitle(f"Language Editor - {self.path.name} - Tobofry")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1400, 860)
        self.original = read_paragraphs(path)
        self.current = list(self.original)
        self.issues: list[L.Issue] = []
        self.rejected = set()          # (para, text, rule) never shown again
        self.log = []                  # approved changes: (line, before, after, reason)
        self.lines = []                # (para, start, end) for every sentence
        self.pos = 0
        self.dirty = False
        cfg = app.cfg
        self.user_words = set(cfg.get("user_dictionary", []))
        self._build()
        self._load_text()
        QTimer.singleShot(50, self.run_check)

    # ------------------------------------------------------------------ UI
    def _build(self):
        tb = QToolBar("Language")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.variety = QComboBox()
        self.variety.addItems(["Auto (UK/US)", "UK English", "US English"])
        self.variety.setCurrentIndex({"UK": 1, "US": 2}.get(self.app.cfg.get("lang_variety", ""), 0))
        for text, cb, key in (("Check again", self.run_check, "F7"), ("Save as tracked-changes version", self.save, "Ctrl+S"),
                              ("Export clean copy", self.export_clean, None), ("Export change log", self.export_log, None)):
            a = QAction(text, self)
            a.triggered.connect(cb)
            if key:
                a.setShortcut(QKeySequence(key))
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" English: "))
        tb.addWidget(self.variety)
        self.variety.currentIndexChanged.connect(self.run_check)
        tb.addSeparator()
        self.use_lt = QCheckBox("LanguageTool offline pack")
        self.use_lt.setToolTip("Thousands of extra grammar and style rules, running on this computer")
        self.use_lt.setChecked(bool(self.app.cfg.get("lang_use_lt", True)))
        self.use_lt.toggled.connect(self._lt_toggled)
        tb.addWidget(self.use_lt)
        a = QAction("Offline pack...", self)
        a.triggered.connect(self.manage_pack)
        tb.addAction(a)
        self.stats_lbl = QLabel("")
        tb.addSeparator()
        tb.addWidget(self.stats_lbl)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(split)
        # --- document
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)
        lv.addWidget(QLabel("Manuscript (you can type directly; colours mark open suggestions; select a word for the "
                            "dictionary, or a sentence to paraphrase):"))
        self.doc = QTextEdit()
        self.doc.setAcceptRichText(False)
        self.doc.setFont(QFont("Georgia", 11))
        self.doc.textChanged.connect(self._doc_edited)
        self.doc.cursorPositionChanged.connect(self._cursor_moved)
        lv.addWidget(self.doc, 1)
        split.addWidget(left)
        # --- right side
        self.tabs = QTabWidget()
        split.addWidget(self.tabs)
        split.setSizes([820, 580])
        self.tabs.addTab(self._review_tab(), "Line-by-line review")
        self.tabs.addTab(self._list_tab(), "All suggestions")
        self.tabs.addTab(self._evidence_tab(), "Evidence && references")
        self.tabs.addTab(self._para_tab(), "Paraphrase")
        self.tabs.addTab(self._dict_tab(), "Dictionary")
        self.tabs.addTab(self._read_tab(), "Readability")
        for key, cb in (("Alt+A", self.approve), ("Alt+R", self.reject), ("Alt+N", self.next_line),
                        ("Alt+P", self.prev_line), ("Alt+L", self.approve_line)):
            QShortcut(QKeySequence(key), self, activated=cb)
        self.statusBar().showMessage("Shortcuts: Alt+A approve · Alt+R reject · Alt+L approve whole line · "
                                     "Alt+N next line · Alt+P previous line · F7 check again · Ctrl+S save")

    def _review_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.progress = QLabel("")
        self.progress.setStyleSheet("font-weight: bold;")
        v.addWidget(self.progress)
        self.line_view = QTextBrowser()
        self.line_view.setMaximumHeight(150)
        v.addWidget(QLabel("Current line:"))
        v.addWidget(self.line_view)
        v.addWidget(QLabel("Suggestions in this line:"))
        self.line_issues = QListWidget()
        self.line_issues.currentRowChanged.connect(self._issue_selected)
        v.addWidget(self.line_issues, 1)
        self.issue_msg = QLabel("")
        self.issue_msg.setWordWrap(True)
        v.addWidget(self.issue_msg)
        h = QHBoxLayout()
        h.addWidget(QLabel("Replace with:"))
        self.choice = QComboBox()
        self.choice.setEditable(True)
        self.choice.setMinimumWidth(260)
        h.addWidget(self.choice, 1)
        v.addLayout(h)
        h = QHBoxLayout()
        for text, cb, prim in (("Approve", self.approve, True), ("Reject", self.reject, False),
                               ("Approve all in line", self.approve_line, False),
                               ("Add word to dictionary", self.add_word, False)):
            b = QPushButton(text)
            b.clicked.connect(cb)
            if prim:
                b.setObjectName("primary")
            h.addWidget(b)
        v.addLayout(h)
        h = QHBoxLayout()
        for text, cb in (("◀ Previous line", self.prev_line), ("Next line ▶", self.next_line),
                         ("Paraphrase this line", self.paraphrase_line)):
            b = QPushButton(text)
            b.clicked.connect(cb)
            h.addWidget(b)
        v.addLayout(h)
        self.only_issues = QCheckBox("Show only lines with suggestions")
        self.only_issues.setChecked(True)
        self.only_issues.toggled.connect(lambda *_: self._goto_line(0))
        v.addWidget(self.only_issues)
        cats = QHBoxLayout()
        self.cat_boxes = {}
        grid = QWidget()
        gl = QVBoxLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        row = None
        on = set(self.app.cfg.get("lang_categories", [c for c in CATEGORIES if c != "Style"]))
        for i, c in enumerate(CATEGORIES):
            if i % 5 == 0:
                row = QHBoxLayout()
                gl.addLayout(row)
            cb = QCheckBox(c.replace("&", "&&"))
            cb.setChecked(c in on)
            cb.setStyleSheet(f"color: {CAT_COLOURS[c]};")
            cb.toggled.connect(self._cats_changed)
            self.cat_boxes[c] = cb
            row.addWidget(cb)
        cats.addWidget(grid)
        v.addWidget(QLabel("Check for:"))
        v.addLayout(cats)
        return w

    def _list_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Line", "Category", "Text", "Suggestion", "Problem", "Decision"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self._table_jump)
        v.addWidget(self.table, 1)
        h = QHBoxLayout()
        self.bulk_cat = QComboBox()
        self.bulk_cat.addItems(CATEGORIES)
        b1 = QPushButton("Approve all open in category")
        b1.clicked.connect(lambda: self._bulk(self.bulk_cat.currentText(), True))
        b2 = QPushButton("Reject all open in category")
        b2.clicked.connect(lambda: self._bulk(self.bulk_cat.currentText(), False))
        h.addWidget(self.bulk_cat)
        h.addWidget(b1)
        h.addWidget(b2)
        v.addLayout(h)
        v.addWidget(QLabel("Bulk approval only applies suggestions that have a replacement. Spelling is safest "
                           "reviewed one by one."))
        return w

    def _evidence_tab(self):
        from PySide6.QtWidgets import QSpinBox
        from ..services import evidence as EV
        self.ev_items, self.ev_pos, self.new_refs, self.ev_numbering = [], 0, [], None
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Checks statements against the literature: missing references, outdated or contradicted "
                           "claims, retracted papers, overstated wording. Suggests verified new references (DOI "
                           "checked with Crossref) and a draft revised statement. Needs the internet to find new "
                           "papers; offline it uses the project's saved literature."))
        h = QHBoxLayout()
        self.ev_scope = QComboBox()
        self.ev_scope.addItems(["Whole manuscript", "Current paragraph"])
        self.ev_years = QSpinBox()
        self.ev_years.setRange(1, 30)
        self.ev_years.setValue(int(self.app.cfg.get("ev_years", 5)))
        self.ev_years.setSuffix(" years")
        self.ev_max = QSpinBox()
        self.ev_max.setRange(5, 300)
        self.ev_max.setValue(int(self.app.cfg.get("ev_max", 40)))
        self.ev_ai = QCheckBox("Use AI to draft revised statements")
        self.ev_ai.setChecked(bool(self.app.cfg.get("ev_ai", True)))
        h.addWidget(QLabel("Scope:"))
        h.addWidget(self.ev_scope)
        h.addWidget(QLabel("Newer than:"))
        h.addWidget(self.ev_years)
        h.addWidget(QLabel("Max statements:"))
        h.addWidget(self.ev_max)
        v.addLayout(h)
        h = QHBoxLayout()
        h.addWidget(self.ev_ai)
        self.ev_run = QPushButton("Run evidence review")
        self.ev_run.setObjectName("primary")
        self.ev_run.clicked.connect(self.run_evidence)
        h.addWidget(self.ev_run)
        self.ev_stop = QPushButton("Stop")
        self.ev_stop.clicked.connect(lambda: setattr(self, "_ev_cancel", True))
        h.addWidget(self.ev_stop)
        v.addLayout(h)
        self.ev_list = QListWidget()
        self.ev_list.setMaximumHeight(150)
        self.ev_list.currentRowChanged.connect(self._ev_show)
        v.addWidget(self.ev_list)
        self.ev_view = QTextBrowser()
        self.ev_view.setOpenExternalLinks(True)
        v.addWidget(self.ev_view, 1)
        v.addWidget(QLabel("Revised statement (edit before approving; [C1], [C2] become citations in your style):"))
        self.ev_edit = QPlainTextEdit()
        self.ev_edit.setMaximumHeight(80)
        self.ev_edit.textChanged.connect(self._ev_preview)
        v.addWidget(self.ev_edit)
        h = QHBoxLayout()
        for text, cb, prim in (("Approve revision + add references", self.ev_approve, True),
                               ("Add references only", self.ev_refs_only, False),
                               ("Delete statement", self.ev_delete, False), ("Reject", self.ev_reject, False),
                               ("◀", lambda: self._ev_move(-1), False), ("▶", lambda: self._ev_move(1), False)):
            b = QPushButton(text)
            b.clicked.connect(cb)
            if prim:
                b.setObjectName("primary")
            h.addWidget(b)
        v.addLayout(h)
        self.ev_status = QLabel("")
        v.addWidget(self.ev_status)
        return w

    def run_evidence(self):
        from ..services import evidence as EV
        from .pages2 import Worker
        if getattr(self, "_evw", None) and self._evw.busy():
            return
        self.app.cfg.update(ev_years=self.ev_years.value(), ev_max=self.ev_max.value(), ev_ai=self.ev_ai.isChecked())
        client = None
        if self.ev_ai.isChecked():
            try:
                client = self.app.make_client(confidential=bool(self.project and self.project["confidential"]))
            except Exception as e:
                self.ev_status.setText(f"AI not available ({e}); using built-in rules.")
        scope = None
        if self.ev_scope.currentIndex() == 1 and self.lines:
            scope = {self.lines[self.pos][0]}
        paras = list(self.current)
        db, pid = self.app.db, (self.project["id"] if self.project else None)
        years, mx = self.ev_years.value(), self.ev_max.value()
        self._ev_cancel = False
        self.ev_list.clear()
        self.ev_view.setHtml("<p>Working... statements are checked one by one (about 2-5 seconds each).</p>")

        def job():
            return EV.review(paras, client=client, db=db, project_id=pid, years_back=years, max_claims=mx,
                             scope=scope, log=lambda m: self._evw.sig.log.emit(m),
                             cancel=lambda: getattr(self, "_ev_cancel", False))
        self._evw = Worker(self, self._ev_done)
        self._evw.sig.log.connect(lambda m: self.ev_status.setText(str(m)[:160]))
        self._evw.start(job)

    def _ev_done(self, items):
        from ..services import evidence as EV
        self.ev_items = items
        if self.ev_numbering is None:
            refs, _ = EV.reference_entries(self.current)
            self.ev_numbering = {f"__existing{n}": n for n in refs}
        self.ev_list.clear()
        counts = {}
        for g in items:
            counts[g.severity] = counts.get(g.severity, 0) + 1
            it = QListWidgetItem(f"[{g.severity.upper()}] {EV.ACTIONS.get(g.action, g.action)} - "
                                 f"para {g.para + 1}: {g.original[:70]}")
            it.setForeground(QColor(EV.SEV_COLOUR[g.severity]))
            self.ev_list.addItem(it)
        summary = " · ".join(f"{k}: {counts[k]}" for k in EV.SEVERITY if k in counts) or "nothing to change"
        self.ev_status.setText(f"Evidence review finished - {summary}. Most critical first.")
        self._highlight()
        if items:
            self.ev_list.setCurrentRow(0)
        else:
            self.ev_view.setHtml("<p>No statements needing revision were found.</p>")

    def _ev_cur(self):
        r = self.ev_list.currentRow()
        return self.ev_items[r] if 0 <= r < len(self.ev_items) else None

    def _ev_move(self, d):
        r = self.ev_list.currentRow() + d
        if 0 <= r < self.ev_list.count():
            self.ev_list.setCurrentRow(r)

    def _ev_show(self, row):
        from ..services import evidence as EV
        g = self._ev_cur()
        if not g:
            return
        self._loading_ev = True
        prefill = g.revised
        if not prefill and g.refs and g.action not in ("delete", "retracted"):
            from ..services import evidence as _EV
            prefill = _EV._with_marker(g.original, 1)    # starting point for the author's own rewrite
        self.ev_edit.setPlainText(prefill)
        self._loading_ev = False
        self._ev_render(g)
        # jump the document to the statement
        c = QTextCursor(self.doc.document())
        c.setPosition(self._block_offset(g.para) + min(g.start, len(self.current[g.para])))
        self.doc.setTextCursor(c)
        self.doc.ensureCursorVisible()
        self._highlight()

    def _ev_render(self, g):
        from ..services import evidence as EV
        col, bg = EV.SEV_COLOUR[g.severity], EV.SEV_BG[g.severity]
        rev = self.ev_edit.toPlainText().strip()
        h = [f"<div style='background:{bg};padding:6px;border-left:6px solid {col}'><b style='color:{col}'>"
             f"{g.severity.upper()}</b> &nbsp;·&nbsp; <b>{EV.ACTIONS.get(g.action, g.action)}</b>"
             f" &nbsp;·&nbsp; {'AI-drafted, checked by Tobofry' if g.source == 'ai' else 'Built-in rules'}"
             f" &nbsp;·&nbsp; status: <b>{g.status}</b><br>{_esc(g.reason)}</div>"]
        h.append(f"<p><b>Original (paragraph {g.para + 1}):</b><br>{_esc(g.original)}</p>")
        if not g.revised and g.action not in ("delete", "retracted"):
            h.append("<p style='color:#ef6c00'><b>No automatic rewrite for this one.</b> Edit the statement in the box "
                     "below (it starts as the original with a citation marker); the preview updates as you type.</p>")
        if rev and rev != g.original:
            h.append("<p><b>Revision preview</b> (<span style='color:#c62828'>deleted</span> / "
                     f"<span style='color:#2e7d32'>added</span>):<br>{EV.diff_html(g.original, rev)}</p>")
        elif g.action == "delete":
            h.append("<p><b>Suggested:</b> delete this statement.</p>")
        if g.refs:
            h.append("<p><b>Suggested new references:</b></p><ol>")
            for i, r in enumerate(g.refs, 1):
                auth = r.get("authors") or []
                auth = ", ".join(auth[:3]) + (" et al." if len(auth) > 3 else "") if isinstance(auth, list) else auth
                ok = "✔ DOI verified with Crossref" if r.get("verified") else "⚠ not verified (offline?)"
                h.append(f"<li>[C{i}] <b>{_esc(r.get('title', ''))}</b><br>{_esc(auth)} ({r.get('year', '')}). "
                         f"<i>{_esc(r.get('journal', ''))}</i>. <a href='https://doi.org/{r.get('doi', '')}'>"
                         f"https://doi.org/{r.get('doi', '')}</a> &nbsp; <span style='color:#2e7d32'>{ok}</span>"
                         + (f"<br><span style='color:#555'>{_esc((r.get('abstract') or '')[:350])}…</span>"
                            if r.get("abstract") else "") + "</li>")
            h.append("</ol>")
        others = [c for c in g.candidates if c not in g.refs][:4]
        if others:
            h.append("<p><b>Other recent papers found</b> (not cited in the draft):</p><ul>")
            for r in others:
                h.append(f"<li>{_esc(r.get('title', ''))} ({r.get('year', '')}) - "
                         f"<a href='https://doi.org/{r.get('doi', '')}'>doi:{r.get('doi', '')}</a></li>")
            h.append("</ul>")
        h.append("<p style='color:#777'>Read the cited papers before approving. Tobofry checks that the references "
                 "exist and match; only you can judge that they support the statement.</p>")
        self.ev_view.setHtml("".join(h))

    def _ev_preview(self):
        if getattr(self, "_loading_ev", False):
            return
        g = self._ev_cur()
        if g:
            self._ev_render(g)

    def _ev_locate(self, g):
        t = self.current[g.para]
        k = t.find(g.original)
        if k < 0:
            QMessageBox.information(self, "Tobofry", "This statement was changed after the review. Run the evidence "
                                    "review again for it.")
            return None
        return k, k + len(g.original)

    def _ev_replace(self, g, new_text, how):
        loc = self._ev_locate(g)
        if not loc:
            return False
        s, e = loc
        fake = L.Issue(g.para, s, e, "Clarity", f"Evidence: {g.reason[:80]}", [new_text], "evidence")
        self.issues.append(fake)
        self._apply(fake, new_text, how)
        self._recheck([g.para])
        return True

    def _ev_new_text(self, g, text):
        from ..services import evidence as EV
        style = EV.citation_style(self.current)
        return EV.resolve_markers(text, g.refs, style, self.ev_numbering)

    def _queue_refs(self, g, text_with_markers):
        from ..services import evidence as EV
        used = sorted({int(m) for m in re.findall(r"\[C(\d+)\]", text_with_markers)})
        for i in used:
            if 1 <= i <= len(g.refs):
                r = g.refs[i - 1]
                num = self.ev_numbering.get(r.get("doi", "").lower()) if EV.citation_style(self.current) == "numeric" else None
                entry = EV.format_new_reference(r, num)
                if entry not in self.new_refs:
                    self.new_refs.append(entry)
        self.dirty = True

    def ev_approve(self):
        g = self._ev_cur()
        if not g or g.status != "open":
            return
        text = self.ev_edit.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "Tobofry", "There is no draft revision. Edit the statement in the box, or "
                                    "use 'Add references only' or 'Delete statement'.")
            return
        final = self._ev_new_text(g, text)
        if self._ev_replace(g, final, "approved"):
            self._queue_refs(g, text)
            g.status = "approved"
            self._ev_after()

    def ev_refs_only(self):
        g = self._ev_cur()
        if not g or g.status != "open" or not g.refs:
            QMessageBox.information(self, "Tobofry", "No verified references to add for this statement.")
            return
        from ..services import evidence as EV
        text = EV._with_marker(g.original, 1)
        for i in range(2, len(g.refs) + 1):
            text = text.replace(f"[C{i - 1}]", f"[C{i - 1}][C{i}]")
        final = self._ev_new_text(g, text)
        if self._ev_replace(g, final, "approved"):
            self._queue_refs(g, text)
            g.status = "approved"
            self._ev_after()

    def ev_delete(self):
        g = self._ev_cur()
        if not g or g.status != "open":
            return
        if QMessageBox.question(self, "Tobofry", "Delete this statement from the manuscript? (Saved as a tracked "
                                "deletion, so it can be restored in Word.)") != QMessageBox.StandardButton.Yes:
            return
        if self._ev_replace(g, "", "approved"):
            g.status = "deleted"
            self._ev_after()

    def ev_reject(self):
        g = self._ev_cur()
        if g and g.status == "open":
            g.status = "rejected"
            self._ev_after()

    def _ev_after(self):
        r = self.ev_list.currentRow()
        it = self.ev_list.item(r)
        g = self.ev_items[r]
        it.setText(f"[{g.status.upper()}] " + it.text().split("] ", 1)[-1])
        it.setForeground(QColor("#9e9e9e"))
        self.ev_status.setText(f"{sum(1 for x in self.ev_items if x.status == 'open')} open · "
                               f"{len(self.new_refs)} new references will be added to the reference list on save.")
        for k in range(r + 1, len(self.ev_items)):
            if self.ev_items[k].status == "open":
                self.ev_list.setCurrentRow(k)
                return
        self._ev_render(g)

    def _para_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Select a sentence in the manuscript (or use 'Paraphrase this line'). Numbers, symbols, "
                           "citations, acronyms and technical terms are kept unchanged. Built-in paraphrasing works "
                           "offline; always check that the meaning is unchanged."))
        self.para_src = QPlainTextEdit()
        self.para_src.setMaximumHeight(90)
        v.addWidget(self.para_src)
        h = QHBoxLayout()
        b = QPushButton("Suggest alternatives (offline)")
        b.setObjectName("primary")
        b.clicked.connect(self.paraphrase)
        h.addWidget(b)
        self.ai_btn = QPushButton("AI alternatives (uses your AI setting)")
        self.ai_btn.clicked.connect(self.ai_paraphrase)
        h.addWidget(self.ai_btn)
        v.addLayout(h)
        self.para_list = QListWidget()
        self.para_list.setWordWrap(True)
        v.addWidget(self.para_list, 1)
        b = QPushButton("Approve: replace the sentence with the selected alternative")
        b.clicked.connect(self.use_paraphrase)
        v.addWidget(b)
        return w

    def _dict_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.dq = QLineEdit()
        self.dq.setPlaceholderText("Type a word, or select one in the manuscript")
        self.dq.returnPressed.connect(self.lookup)
        b = QPushButton("Look up")
        b.clicked.connect(self.lookup)
        h.addWidget(self.dq, 1)
        h.addWidget(b)
        v.addLayout(h)
        self.dict_out = QTextBrowser()
        self.dict_out.setOpenLinks(False)
        self.dict_out.anchorClicked.connect(self._dict_link)
        v.addWidget(self.dict_out, 1)
        v.addWidget(QLabel("Click a synonym or antonym to put it in place of the selected word. Dictionary: "
                           "WordNet 3.0 (Princeton University), offline."))
        return w

    def _read_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.read_out = QTextBrowser()
        v.addWidget(self.read_out)
        return w

    # ------------------------------------------------------------------ document
    def _load_text(self):
        self._loading = True
        self.doc.setPlainText("\n".join(self.current))
        self._loading = False

    def _doc_edited(self):
        if getattr(self, "_loading", False):
            return
        blocks = self.doc.toPlainText().split("\n")
        if len(blocks) != len(self.current):
            # keep one block per Word paragraph: undo the extra line break
            self._loading = True
            cur = self.doc.textCursor()
            pos = cur.position()
            self.doc.setPlainText("\n".join(self.current))
            cur = self.doc.textCursor()
            cur.setPosition(min(pos, len(self.doc.toPlainText())))
            self.doc.setTextCursor(cur)
            self._loading = False
            self.statusBar().showMessage("New paragraphs are not added here - add them in Word. Line breaks were undone.",
                                         5000)
            return
        changed = [i for i, (a, b) in enumerate(zip(self.current, blocks)) if a != b]
        for i in changed:
            last = self.log[-1] if self.log else None
            if last and last[0] == i + 1 and last[3] == "Edited by hand":
                self.log[-1] = (i + 1, last[1], blocks[i], "Edited by hand")   # one entry per editing burst
            else:
                self.log.append((i + 1, self.current[i], blocks[i], "Edited by hand"))
            self.current[i] = blocks[i]
        if changed:
            self.dirty = True
            self.issues = [x for x in self.issues if x.para not in changed]
            if not hasattr(self, "_retimer"):
                self._retimer = QTimer(self)
                self._retimer.setSingleShot(True)
                self._retimer.timeout.connect(self._recheck_dirty)
            self._pending = set(getattr(self, "_pending", set())) | set(changed)
            self._retimer.start(900)

    def _recheck_dirty(self):
        paras = sorted(getattr(self, "_pending", set()))
        self._pending = set()
        self._recheck(paras)

    def _cursor_moved(self):
        cur = self.doc.textCursor()
        sel = cur.selectedText().strip()
        if sel and " " not in sel and len(sel) < 40:
            self.dq.setText(re.sub(r"[^\w\-']", "", sel))
        elif sel and len(sel.split()) >= 4:
            self.para_src.setPlainText(sel.replace("\u2029", " "))

    def _block_offset(self, para):
        blk = self.doc.document().findBlockByNumber(para)
        return blk.position() if blk.isValid() else sum(len(t) + 1 for t in self.current[:para])

    def _highlight(self):
        sels = []
        for it in self.issues:
            if it.status != "open" or not self.cat_boxes[it.category].isChecked():
                continue
            c = QTextCursor(self.doc.document())
            base = self._block_offset(it.para)
            c.setPosition(base + it.start)
            c.setPosition(base + max(it.end, it.start + 1), QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            fmt.setUnderlineColor(QColor(CAT_COLOURS.get(it.category, "#e53935")))
            if it is getattr(self, "_current_issue", None):
                fmt.setBackground(QColor("#fff59d"))
            sel = QTextEdit.ExtraSelection()
            sel.cursor, sel.format = c, fmt
            sels.append(sel)
        from ..services import evidence as EV
        for g in getattr(self, "ev_items", []):
            if g.status != "open" or g.para >= len(self.current):
                continue
            k = self.current[g.para].find(g.original)
            if k < 0:
                continue
            c = QTextCursor(self.doc.document())
            base = self._block_offset(g.para)
            c.setPosition(base + k)
            c.setPosition(base + k + len(g.original), QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(EV.SEV_BG[g.severity] if g is not self._ev_cur() else "#fff59d"))
            sel = QTextEdit.ExtraSelection()
            sel.cursor, sel.format = c, fmt
            sels.insert(0, sel)
        self.doc.setExtraSelections(sels)

    # ------------------------------------------------------------------ checking
    def _checker(self):
        var = {1: "UK", 2: "US"}.get(self.variety.currentIndex(), "auto")
        self.app.cfg["lang_variety"] = {"UK": "UK", "US": "US"}.get(var, "")
        return L.Checker(self.user_words, variety=var)

    def run_check(self):
        """Check the whole manuscript in the background; the window stays usable."""
        self._gen = getattr(self, "_gen", 0) + 1
        gen, snapshot, ck = self._gen, list(self.current), self._checker()
        self.statusBar().showMessage("Checking in the background... you can keep reading and editing.")
        self._busy(True)

        def done(iss):
            self._busy(False)
            if gen != self._gen:
                return                       # a newer check was started
            if snapshot != self.current:     # edited meanwhile: keep results for unchanged paragraphs, recheck the rest
                changed = {i for i, (a, b) in enumerate(zip(snapshot, self.current)) if a != b}
                iss = [i for i in iss if i.para not in changed]
                QTimer.singleShot(0, lambda: self._recheck(sorted(changed)))
            self.issues = [i for i in iss if (i.para, self.current[i.para][i.start:i.end], i.rule) not in self.rejected]
            self._index_lines()
            self._refresh_all()
            self._goto_line(0)
            n = sum(1 for i in self.issues if self.cat_boxes[i.category].isChecked())
            self.statusBar().showMessage(f"{n} suggestions found. Review them line by line, or in 'All suggestions'.", 8000)
            self._run_lt()

        _bg(self, lambda: ck.check(snapshot), done, self._bg_failed)

    def wait_checked(self, timeout=60):
        """Process events until background checks finish (for scripts and tests)."""
        import time
        from PySide6.QtWidgets import QApplication
        end = time.time() + timeout
        while time.time() < end:
            QApplication.processEvents()
            if not getattr(self, "_running", 0):
                return True
            time.sleep(0.01)
        return False

    def _bg_failed(self, msg):
        self._busy(False)
        self.statusBar().showMessage("The check stopped: " + msg, 10000)

    def _busy(self, on):
        self._running = max(0, getattr(self, "_running", 0) + (1 if on else -1))
        on = self._running > 0
        if not hasattr(self, "_spin"):
            from PySide6.QtWidgets import QProgressBar
            self._spin = QProgressBar()
            self._spin.setRange(0, 0)
            self._spin.setMaximumWidth(140)
            self.statusBar().addPermanentWidget(self._spin)
        self._spin.setVisible(bool(on))

    # ------------------------------------------------------------------ LanguageTool offline pack
    def _lt_toggled(self, on):
        self.app.cfg["lang_use_lt"] = bool(on)
        if on:
            from ..services import ltpack
            if not ltpack.installed():
                self.manage_pack()
            else:
                self._run_lt()

    def _run_lt(self, paras=None):
        from ..services import ltpack
        if not self.use_lt.isChecked() or not ltpack.installed():
            return
        from .pages2 import Worker
        lang = {1: "en-GB", 2: "en-US"}.get(self.variety.currentIndex(), "en-US")
        snapshot = list(self.current)
        only = set(paras) if paras else None
        text = [t if (only is None or i in only) else "" for i, t in enumerate(snapshot)]
        self.statusBar().showMessage("LanguageTool offline pack is checking (starting it the first time takes up to "
                                     "a minute)...")

        def job():
            ltpack.start()
            return ltpack.check_paragraphs(text, lang)

        def done(found):
            if any(snapshot[i] != self.current[i] for i in (only or range(len(snapshot))) if i < len(self.current)):
                return       # text changed meanwhile; the next check catches up
            ck = self._checker()
            keep = []
            for it in found:
                frag = self.current[it.para][it.start:it.end]
                if (it.para, frag, it.rule) in self.rejected:
                    continue
                if it.category == "Spelling" and frag and all(ck.known(x) for x in re.split(r"[-']", frag) if x):
                    continue          # our dictionary knows it (scientific terms, British spelling, your words)
                if any(o.para == it.para and not (it.end <= o.start or it.start >= o.end) for o in self.issues
                       if o.status == "open"):
                    continue          # already covered by a built-in suggestion
                keep.append(it)
            self.issues = sorted(self.issues + keep, key=lambda i: (i.para, i.start))
            self._index_lines()
            self._refresh_all(keep_line=True)
            self._show_line()
            self.statusBar().showMessage(f"LanguageTool added {len(keep)} more suggestions.", 8000)

        def failed(msg):
            self.statusBar().showMessage(f"LanguageTool offline pack not available: {msg}", 10000)
        self._ltw = Worker(self, done, on_fail=failed)
        self._ltw.start(job)

    def manage_pack(self):
        from ..services import ltpack
        if ltpack.installed():
            ans = QMessageBox.question(self, "LanguageTool offline pack",
                                       f"The offline pack is installed ({ltpack.size_text()}). Remove it?")
            if ans == QMessageBox.StandardButton.Yes:
                ltpack.remove()
                self.use_lt.setChecked(False)
            return
        if QMessageBox.question(self, "LanguageTool offline pack",
                                "Download the LanguageTool offline pack now? This is a one-time download of about "
                                "300 MB (LanguageTool open-source engine, plus a Java runtime if needed). After that "
                                "grammar checking works completely offline.") != QMessageBox.StandardButton.Yes:
            self.use_lt.setChecked(False)
            return
        from .pages2 import Worker
        self.statusBar().showMessage("Downloading the offline pack...")

        def job():
            return ltpack.install(progress=lambda f, m: None)

        def done(size):
            QMessageBox.information(self, "Tobofry", f"Offline pack installed ({size}). Checking now...")
            self.use_lt.setChecked(True)
            self._run_lt()

        def failed(m):
            QMessageBox.warning(self, "Tobofry", f"The download failed: {m}\n\nCheck the internet connection and "
                                "try again. The built-in checker keeps working.")
            self.use_lt.setChecked(False)
        self._pkw = Worker(self, done, on_fail=failed)
        self._pkw.start(job)

    def _recheck(self, paras):
        if not paras:
            return
        ck = self._checker()
        paras = set(paras)
        snapshot = list(self.current)
        sub = [snapshot[i] if i in paras else "" for i in range(len(snapshot))]

        self._busy(True)

        def done(found):
            self._busy(False)
            if any(snapshot[i] != self.current[i] for i in paras if i < len(self.current)):
                return       # still typing: the next timer run checks again
            new = [i for i in found if i.para in paras and
                   (i.para, self.current[i.para][i.start:i.end], i.rule) not in self.rejected]
            self.issues = [i for i in self.issues if i.para not in paras] + new
            self.issues.sort(key=lambda i: (i.para, i.start))
            self._index_lines()
            self._refresh_all(keep_line=True)
            self._run_lt(sorted(paras))

        _bg(self, lambda: ck.check(sub), done, self._bg_failed)

    def _index_lines(self):
        self.lines = []
        for pi, t in enumerate(self.current):
            for s, e in L.sentences(t):
                if t[s:e].strip():
                    self.lines.append((pi, s, e))

    def _visible(self, it):
        return it.status == "open" and self.cat_boxes[it.category].isChecked()

    def _line_issues(self, k):
        pi, s, e = self.lines[k]
        by = getattr(self, "_by_para", None)
        if by is None or getattr(self, "_by_para_src", None) is not self.issues or len(self.issues) != self._by_para_n:
            by = {}
            for i in self.issues:
                by.setdefault(i.para, []).append(i)
            self._by_para, self._by_para_src, self._by_para_n = by, self.issues, len(self.issues)
        return [i for i in by.get(pi, ()) if s <= i.start < e and self._visible(i)]

    def _cats_changed(self):
        self.app.cfg["lang_categories"] = [c for c, b in self.cat_boxes.items() if b.isChecked()]
        self._refresh_all(keep_line=True)

    def _refresh_all(self, keep_line=False):
        self._highlight()
        self._fill_table()
        self._show_line()
        self._readability()

    # ------------------------------------------------------------------ line-by-line
    def _goto_line(self, k, direction=1):
        if not self.lines:
            self.pos = 0
            self._show_line()
            return
        k = max(0, min(k, len(self.lines) - 1))
        if self.only_issues.isChecked():
            i = k
            while 0 <= i < len(self.lines) and not self._line_issues(i):
                i += direction
            if not (0 <= i < len(self.lines)):
                i = k
                while 0 <= i < len(self.lines) and not self._line_issues(i):
                    i -= direction
            k = i if 0 <= i < len(self.lines) else k
        self.pos = k
        self._show_line()

    def next_line(self):
        self._goto_line(self.pos + 1, 1)

    def prev_line(self):
        self._goto_line(self.pos - 1, -1)

    def _show_line(self):
        open_n = sum(1 for i in self.issues if self._visible(i))
        done = sum(1 for i in self.issues if i.status != "open")
        self.stats_lbl.setText(f"  Open: {open_n} · Decided: {done} · Changes: {len(self.log)}  ")
        self.line_issues.clear()
        if not self.lines:
            self.progress.setText("No text.")
            self.line_view.clear()
            return
        pi, s, e = self.lines[self.pos]
        t = self.current[pi]
        iss = self._line_issues(self.pos)
        self.progress.setText(f"Line {self.pos + 1} of {len(self.lines)} (paragraph {pi + 1}) · "
                              f"{len(iss)} suggestion(s) here · {open_n} open in total"
                              + ("  ✔ All done!" if open_n == 0 else ""))
        html, last = [], s
        for it in sorted(iss, key=lambda x: x.start):
            if it.start < last:
                continue
            html.append(_esc(t[last:it.start]))
            html.append(f"<span style='background:#fff3c4;border-bottom:2px solid {CAT_COLOURS.get(it.category)};'>"
                        f"{_esc(t[it.start:it.end]) or '&nbsp;'}</span>")
            last = it.end
        html.append(_esc(t[last:e]))
        self.line_view.setHtml(f"<div style='font-family:Georgia;font-size:12pt;'>{''.join(html)}</div>")
        for it in iss:
            frag = t[it.start:it.end]
            sug = (" → " + (it.replacements[0] if it.replacements[0] else "(delete)")) if it.replacements else ""
            li = QListWidgetItem(f"[{it.category}] '{frag[:50]}'{sug}")
            li.setForeground(QColor(CAT_COLOURS.get(it.category)))
            li.setData(Qt.ItemDataRole.UserRole, id(it))
            self.line_issues.addItem(li)
        if iss:
            self.line_issues.setCurrentRow(0)
        else:
            self._current_issue = None
            self.issue_msg.setText("No suggestions in this line." if open_n else "All suggestions decided. Save your "
                                   "work with 'Save as tracked-changes version'.")
            self.choice.clear()
        # scroll the document to the line
        c = QTextCursor(self.doc.document())
        c.setPosition(self._block_offset(pi) + s)
        self.doc.setTextCursor(c)
        self.doc.ensureCursorVisible()

    def _issue_selected(self, row):
        iss = self._line_issues(self.pos)
        if not (0 <= row < len(iss)):
            return
        it = iss[row]
        self._current_issue = it
        self.issue_msg.setText(f"<b style='color:{CAT_COLOURS.get(it.category)}'>{it.category}</b>: {_esc(it.message)}")
        self.choice.clear()
        frag = self.current[it.para][it.start:it.end]
        opts = [r if r else "" for r in it.replacements] or [frag]
        for o in opts:
            self.choice.addItem(o if o else "(delete)", o)
        self._highlight()

    def _apply(self, it, new_text, how):
        pi = it.para
        t = self.current[pi]
        before = t[it.start:it.end]
        self.current[pi] = t[:it.start] + new_text + t[it.end:]
        delta = len(new_text) - (it.end - it.start)
        it.status, it.chosen = how, new_text
        # shift other issues in the same paragraph; drop overlapping ones (they will be rechecked)
        keep = []
        for o in self.issues:
            if o is it or o.para != pi:
                keep.append(o)
                continue
            if o.end <= it.start:
                keep.append(o)
            elif o.start >= it.end:
                o.start += delta
                o.end += delta
                keep.append(o)
        self.issues = keep
        self.log.append((pi + 1, before, new_text, f"{it.category}: {it.message}"))
        self.dirty = True
        self._loading = True
        blk = self.doc.document().findBlockByNumber(pi)
        c = QTextCursor(blk)
        c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(self.current[pi])
        self._loading = False
        self._index_lines()

    def approve(self):
        it = getattr(self, "_current_issue", None)
        if not it or it.status != "open":
            return
        val = self.choice.currentText()
        data = self.choice.currentData()
        if val == "(delete)":
            val = ""
        elif data is not None and val == (data or "(delete)"):
            val = data
        frag = self.current[it.para][it.start:it.end]
        if val == frag and it.replacements:
            self.reject()
            return
        if val == frag and not it.replacements:
            QMessageBox.information(self, "Tobofry", "There is no automatic replacement for this one. Type your "
                                    "wording in 'Replace with', or edit the manuscript directly, or click Reject.")
            return
        self._apply(it, val, "approved" if val in it.replacements else "edited")
        self._tidy_after_delete(it)
        self._after_decision()

    def _tidy_after_delete(self, it):
        if it.chosen == "":
            pi = it.para
            t = self.current[pi]
            t2 = re.sub(r"\s{2,}", " ", t).replace(" ,", ",").replace(" .", ".")
            t2 = re.sub(r"^(\s*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t2)
            t2 = re.sub(r"([.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t2)
            if t2 != t:
                self.current[pi] = t2
                self._loading = True
                self.doc.setPlainText("\n".join(self.current))
                self._loading = False
                self._recheck([pi])

    def reject(self):
        it = getattr(self, "_current_issue", None)
        if not it or it.status != "open":
            return
        it.status = "rejected"
        self.rejected.add((it.para, self.current[it.para][it.start:it.end], it.rule))
        self._after_decision()

    def approve_line(self):
        iss = [i for i in self._line_issues(self.pos) if i.replacements]
        if not iss:
            QMessageBox.information(self, "Tobofry", "No suggestions with a replacement in this line.")
            return
        for it in sorted(iss, key=lambda x: -x.start):
            if it.status == "open":
                self._apply(it, it.replacements[0], "approved")
        self._tidy_after_delete(iss[0])
        self._after_decision()

    def _after_decision(self):
        self._current_issue = None
        remaining = self._line_issues(self.pos)
        self._highlight()
        self._fill_table()
        if remaining:
            self._show_line()
        else:
            self.next_line()

    def add_word(self):
        it = getattr(self, "_current_issue", None)
        if not it:
            return
        w = self.current[it.para][it.start:it.end].strip()
        if not w:
            return
        self.user_words.add(w.lower())
        self.app.cfg["user_dictionary"] = sorted(self.user_words)
        from .. import config
        config.save_config(self.app.cfg)
        for o in self.issues:
            if o.category == "Spelling" and self.current[o.para][o.start:o.end].lower() == w.lower():
                o.status = "rejected"
        self.statusBar().showMessage(f"'{w}' added to your dictionary.", 5000)
        self._after_decision()

    # ------------------------------------------------------------------ table
    def _fill_table(self):
        rows = [i for i in self.issues if self.cat_boxes[i.category].isChecked()]
        self._table_rows = rows
        t = self.table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(rows))
        for r, it in enumerate(rows):
            frag = self.current[it.para][it.start:it.end] if it.status == "open" else it.chosen
            vals = [str(it.para + 1), it.category, frag[:60], (it.replacements[0] if it.replacements else ""),
                    it.message, {"open": "", "approved": "Approved", "edited": "Approved (edited)",
                                 "rejected": "Rejected"}[it.status]]
            for c, v in enumerate(vals):
                x = QTableWidgetItem(v)
                if c == 1:
                    x.setForeground(QColor(CAT_COLOURS.get(it.category)))
                t.setItem(r, c, x)
        if not getattr(self, "_table_sized", False) and rows:
            t.resizeColumnsToContents()
            for c in range(t.columnCount()):
                t.setColumnWidth(c, min(t.columnWidth(c), 320))
            self._table_sized = True
        t.setUpdatesEnabled(True)

    def _table_jump(self, row, col):
        it = self._table_rows[row]
        if it.status != "open":
            return
        for k, (pi, s, e) in enumerate(self.lines):
            if pi == it.para and s <= it.start < e:
                self.only_issues.setChecked(True)
                self.pos = k
                self._show_line()
                self.tabs.setCurrentIndex(0)
                iss = self._line_issues(k)
                if it in iss:
                    self.line_issues.setCurrentRow(iss.index(it))
                return

    def _bulk(self, cat, approve):
        todo = [i for i in self.issues if i.status == "open" and i.category == cat and (i.replacements or not approve)]
        if not todo:
            QMessageBox.information(self, "Tobofry", f"No open '{cat}' suggestions" +
                                    (" with a replacement." if approve else "."))
            return
        verb = "Approve" if approve else "Reject"
        if QMessageBox.question(self, "Tobofry", f"{verb} all {len(todo)} open '{cat}' suggestions?") != \
                QMessageBox.StandardButton.Yes:
            return
        for it in sorted(todo, key=lambda x: (x.para, -x.start)):
            if approve:
                if it.status == "open":
                    self._apply(it, it.replacements[0], "approved")
            else:
                it.status = "rejected"
                self.rejected.add((it.para, self.current[it.para][it.start:it.end], it.rule))
        self._loading = True
        self.doc.setPlainText("\n".join(self.current))
        self._loading = False
        self._refresh_all()
        self._goto_line(self.pos)

    # ------------------------------------------------------------------ paraphrase
    def paraphrase_line(self):
        if self.lines:
            pi, s, e = self.lines[self.pos]
            self._para_target = (pi, s, e)
            self.para_src.setPlainText(self.current[pi][s:e].strip())
            self.tabs.setCurrentIndex(3)
            self.paraphrase()

    def _find_sentence(self, text):
        for pi, t in enumerate(self.current):
            k = t.find(text)
            if k >= 0:
                return pi, k, k + len(text)
        return None

    def paraphrase(self):
        src = self.para_src.toPlainText().strip()
        if not src:
            QMessageBox.information(self, "Tobofry", "Select a sentence in the manuscript, or click 'Paraphrase this "
                                    "line' in the review tab.")
            return
        self._para_target = self._find_sentence(src)
        self.para_list.clear()
        alts = L.paraphrase(src, n=8, user_words=self.user_words)
        if not alts:
            self.para_list.addItem("No built-in alternatives for this sentence. Try 'AI alternatives', or edit it "
                                   "directly.")
            return
        for a in alts:
            it = QListWidgetItem(f"{a['text']}\n   ({a['how']})")
            it.setData(Qt.ItemDataRole.UserRole, a["text"])
            self.para_list.addItem(it)
        self.para_list.setCurrentRow(0)

    def ai_paraphrase(self):
        src = self.para_src.toPlainText().strip()
        if not src:
            return
        try:
            client = self.app.make_client(confidential=bool(self.project and self.project["confidential"]))
        except Exception as e:
            QMessageBox.information(self, "Tobofry", f"{e}\n\nThe built-in offline alternatives do not need an AI.")
            return
        from .. import config as _cfg
        if self.app.cfg["provider"] not in _cfg.LOCAL_PROVIDERS and QMessageBox.question(
                self, "Tobofry", f"This sends the sentence to {self.app.cfg['provider']} over the internet. Continue?") \
                != QMessageBox.StandardButton.Yes:
            return
        from .pages2 import Worker
        from ..core.providers import chat_json
        self._para_target = self._find_sentence(src)

        def job():
            return chat_json(client, "You are an expert academic language editor.",
                             "Give 5 alternative phrasings of this sentence from a research manuscript. Keep the exact "
                             "meaning, all numbers, units, citations, gene/species names and technical terms. Return "
                             'JSON {"alternatives": [{"text": str, "how": str}]}.\n\nSENTENCE: ' + src)

        def done(r):
            self.para_list.clear()
            for a in (r or {}).get("alternatives", []):
                it = QListWidgetItem(f"{a.get('text', '')}\n   (AI: {a.get('how', '')})")
                it.setData(Qt.ItemDataRole.UserRole, a.get("text", ""))
                self.para_list.addItem(it)
        self._aiw = Worker(self, done)
        self._aiw.start(job)

    def use_paraphrase(self):
        it = self.para_list.currentItem()
        tgt = getattr(self, "_para_target", None)
        if not it or not it.data(Qt.ItemDataRole.UserRole):
            QMessageBox.information(self, "Tobofry", "Choose an alternative first.")
            return
        if not tgt:
            QMessageBox.information(self, "Tobofry", "The original sentence was not found in the manuscript (it may "
                                    "have been edited). Select it again.")
            return
        pi, s, e = tgt
        old = self.current[pi][s:e]
        new = it.data(Qt.ItemDataRole.UserRole)
        if old.endswith(" ") and not new.endswith(" "):
            new += " "
        fake = L.Issue(pi, s, e, "Clarity", "Paraphrased", [new], "paraphrase")
        self.issues.append(fake)
        self._apply(fake, new, "approved")
        self._recheck([pi])
        self.statusBar().showMessage("Sentence replaced. It will be saved as a tracked change.", 5000)
        self._para_target = None

    # ------------------------------------------------------------------ dictionary
    def lookup(self):
        w = self.dq.text().strip()
        if not w:
            return
        d = L.lookup(w)
        h = [f"<h2>{_esc(w)}</h2>"]
        if not d["senses"]:
            h.append("<p>Not found in the dictionary.</p>")
            from spellchecker import SpellChecker
            c = SpellChecker().candidates(w.lower()) or []
            if c - {w.lower()}:
                h.append("<p>Did you mean: " + ", ".join(f"<a href='look:{x}'>{x}</a>" for x in sorted(c)[:8]) + "</p>")
        for i, s in enumerate(d["senses"][:14], 1):
            h.append(f"<p><b>{i}. ({s['pos']})</b> {_esc(s['definition'])}" +
                     (f" <span style='color:gray'>— {_esc(s['source'])}</span>" if s.get("source") else ""))
            if s["examples"]:
                h.append(f"<br><i>e.g. {_esc(s['examples'][0])}</i>")
            if s["synonyms"]:
                h.append("<br>Synonyms: " + ", ".join(f"<a href='use:{x}'>{_esc(x)}</a>" for x in s["synonyms"][:10]))
            h.append("</p>")
        for key, label in (("antonyms", "Antonyms"), ("broader", "Broader terms"), ("narrower", "Narrower terms"),
                           ("related", "Related forms")):
            if d[key]:
                h.append(f"<p><b>{label}:</b> " + ", ".join(f"<a href='use:{x}'>{_esc(x)}</a>" for x in d[key]) + "</p>")
        self.dict_out.setHtml("".join(h))
        self.tabs.setCurrentIndex(4)

    def _dict_link(self, url):
        s = url.toString()
        if s.startswith("look:"):
            self.dq.setText(s[5:])
            self.lookup()
            return
        word = s[4:] if s.startswith("use:") else ""
        cur = self.doc.textCursor()
        if not word or not cur.hasSelection():
            QMessageBox.information(self, "Tobofry", "Select the word to replace in the manuscript first.")
            return
        old = cur.selectedText()
        word = word[0].upper() + word[1:] if old[:1].isupper() else word
        cur.insertText(word)
        self.statusBar().showMessage(f"Replaced '{old}' with '{word}' (saved as a tracked change).", 5000)

    def _readability(self):
        r = L.readability("\n".join(self.current))
        if not r.get("words"):
            return
        ease = r["flesch_reading_ease"]
        verdict = ("very difficult" if ease < 30 else "difficult" if ease < 50 else "fairly difficult" if ease < 60
                   else "standard" if ease < 70 else "easy")
        self.read_out.setHtml(
            f"<h3>Readability</h3><table cellpadding=4>"
            f"<tr><td>Words</td><td><b>{r['words']:,}</b></td></tr><tr><td>Sentences</td><td>{r['sentences']:,}</td></tr>"
            f"<tr><td>Average sentence length</td><td>{r['avg_sentence_length']} words</td></tr>"
            f"<tr><td>Sentences over 35 words</td><td>{r['long_sentences']}</td></tr>"
            f"<tr><td>Flesch Reading Ease</td><td>{ease} ({verdict}; research papers are usually 20-50)</td></tr>"
            f"<tr><td>Flesch-Kincaid grade</td><td>{r['flesch_kincaid_grade']}</td></tr>"
            f"<tr><td>Gunning Fog index</td><td>{r['gunning_fog']}</td></tr>"
            f"<tr><td>Passive constructions (estimate)</td><td>{r['passive_estimate']}</td></tr></table>"
            "<p>Aim for an average of 15-25 words per sentence in most journals.</p>")

    # ------------------------------------------------------------------ saving
    def _out_dir(self):
        if self.project:
            d = Path(self.project["folder"]) / "language"
        else:
            d = self.path.parent
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save(self):
        if self.current == self.original and not getattr(self, "new_refs", None):
            QMessageBox.information(self, "Tobofry", "No changes to save yet.")
            return
        stamp = f"{_dt.datetime.now():%Y%m%d_%H%M%S}"
        if self.path.suffix.lower() == ".docx":
            out = self._out_dir() / f"{stamp}_{self.path.stem}_language_tracked.docx"
            from ..services import evidence as EV
            _, anchor = EV.reference_entries(self.original)
            n, skipped = save_tracked(self.path, out, self.original, self.current,
                                      new_refs=list(getattr(self, "new_refs", [])), ref_anchor=anchor)
            if getattr(self, "new_refs", None):
                msg_refs = f"\n{len(self.new_refs)} new references added to the reference list (tracked)."
            else:
                msg_refs = ""
            msg = f"{n} paragraphs changed, saved as native Word tracked changes." + msg_refs
            if skipped:
                msg += (f"\n\nParagraphs {', '.join(map(str, skipped[:20]))} contain reference-manager fields and were "
                        "left unchanged - edit those in Word.")
        else:
            out = self._out_dir() / f"{stamp}_{self.path.stem}_language_edited.docx"
            save_clean(out, self.current)
            msg = "The original was not a Word file, so a clean Word copy was saved."
        self.dirty = False
        self.app.db.audit("language editor saved", {"file": str(out), "changes": len(self.log)},
                          self.project["id"] if self.project else None, "Language Editor")
        if self.project and QMessageBox.question(self, "Tobofry", msg + "\n\nAdd it to the project as a new manuscript "
                                                 "version?") == QMessageBox.StandardButton.Yes:
            uid = self.app.db.add_upload(self.project["id"], out)
            if hasattr(self.app, "set_current_version"):
                self.app.set_current_version(uid)
            self.app.refresh_all()
        elif not self.project:
            QMessageBox.information(self, "Tobofry", msg + f"\n\nSaved: {out}")
        from .widgets import open_path
        open_path(out)

    def export_clean(self):
        out, _ = QFileDialog.getSaveFileName(self, "Clean copy", str(self._out_dir() / f"{self.path.stem}_clean.docx"),
                                             "Word (*.docx)")
        if out:
            save_clean(out, self.current)
            self.statusBar().showMessage(f"Saved {out}", 5000)

    def export_log(self):
        if not self.log:
            QMessageBox.information(self, "Tobofry", "No changes yet.")
            return
        from docx import Document
        out = self._out_dir() / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_language_change_log.docx"
        d = Document()
        d.add_heading("Language editing change log", 0)
        d.add_paragraph(f"{self.path.name} · {len(self.log)} changes · Tobofry Language Editor")
        t = d.add_table(rows=1, cols=4)
        t.style = "Table Grid"
        for c, h in zip(t.rows[0].cells, ("Paragraph", "Before", "After", "Reason")):
            c.text = h
        for para, before, after, why in self.log:
            r = t.add_row().cells
            r[0].text, r[1].text, r[2].text, r[3].text = str(para), before[:300], after[:300], why
        d.save(str(out))
        from .widgets import open_path
        open_path(out)

    def closeEvent(self, e):
        from .. import config
        config.save_config(self.app.cfg)
        if self.dirty and self.current != self.original:
            ans = QMessageBox.question(self, "Tobofry", "You have approved changes that are not saved. Save them as a "
                                       "tracked-changes version before closing?",
                                       QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                       QMessageBox.StandardButton.Cancel)
            if ans == QMessageBox.StandardButton.Cancel:
                e.ignore()
                return
            if ans == QMessageBox.StandardButton.Save:
                self.save()
        e.accept()


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
