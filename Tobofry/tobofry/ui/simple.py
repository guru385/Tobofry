"""Simple Tobofry: one paper at the top, six steps, a Home that says what to do next, and More tools.

1 Paper  ->  2 Read & edit  ->  3 Review  ->  4 References  ->  5 Check  ->  6 Submit
Every screen works on the paper and version shown in the paper bar, so a file is chosen once.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


from .widgets import open_path

STEPS = [("papers", "1  Paper"), ("document", "2  Read && edit"), ("review", "3  Review"),
         ("references", "4  References"), ("check", "5  Check"), ("journals", "6  Submit")]
STEP_OF_PAGE = {"papers": 0, "projects": 0, "backstage": 0, "document": 1, "language": 1, "studio": 1,
                "review": 2, "workflow": 2, "references": 3, "pdflib": 3, "literature": 3, "check": 4,
                "plagiarism": 4, "integrity": 4, "journals": 5, "writing": 5}
BLUE = "#1d3f6e"

BAR_CSS = f"""
QFrame#paperBar{{background:{BLUE}}}
QFrame#paperBar QLabel{{color:white}}
QPushButton#paperBtn{{background:rgba(255,255,255,0.14);color:white;border:0;border-radius:15px;padding:6px 14px;
  font-weight:600;text-align:left}}
QPushButton#paperBtn:hover{{background:rgba(255,255,255,0.24)}}
QPushButton#barBtn{{background:white;color:{BLUE};border:0;border-radius:15px;padding:6px 14px;font-weight:600}}
QPushButton#barLink{{background:transparent;color:white;border:0;padding:6px 8px;text-decoration:underline}}
QFrame#stepBar{{background:#ffffff;border-bottom:1px solid #e5e7eb}}
"""
STEP_OFF = "QPushButton{background:#f3f4f6;color:#374151;border:0;border-radius:9px;padding:9px 10px;font-weight:600}" \
           "QPushButton:hover{background:#e5e7eb}"
STEP_ON = f"QPushButton{{background:{BLUE};color:white;border:0;border-radius:9px;padding:9px 10px;font-weight:600}}"
STEP_DONE = "QPushButton{background:#dcfce7;color:#14532d;border:0;border-radius:9px;padding:9px 10px;font-weight:600}" \
            "QPushButton:hover{background:#bbf7d0}"
CARD = "QFrame#card{background:#ffffff;border-radius:14px;border:1px solid #e5e7eb}"
BIG_GREEN = "QPushButton{background:#15803d;color:white;border:0;border-radius:12px;font-size:13pt;font-weight:600;" \
            "padding:12px 28px}QPushButton:hover{background:#166534}"
PLAIN = "QPushButton{background:white;border:1px solid #d1d5db;border-radius:10px;padding:8px 16px;font-weight:600}" \
        "QPushButton:hover{background:#f3f4f6}"
LINK = "QPushButton{background:transparent;border:0;color:#1d4ed8;text-decoration:underline;padding:2px 0;" \
       "text-align:left}"


def pick_files(parent, title, start="", filters="Word files (*.docx);;All manuscripts (*.docx *.pdf *.txt *.md)"):
    """The normal Windows 'Open' window (several files allowed). Remembers the folder you used last."""
    from PySide6.QtWidgets import QFileDialog
    from .. import config
    from .library import remember
    app = parent.window()
    cfg = getattr(app, "cfg", None)
    start = start or (cfg.get("last_folder", "") if cfg else "") or str(Path.home() / "Documents")
    files, _ = QFileDialog.getOpenFileNames(parent, title, start, filters)
    if files and cfg is not None:
        cfg["last_folder"] = str(Path(files[0]).parent)
        config.save_config(cfg)
    for f in files:
        try:
            remember(f)
        except Exception:  # noqa: BLE001
            pass
    return files, ""


def _card():
    f = QFrame()
    f.setObjectName("card")
    f.setStyleSheet(CARD)
    v = QVBoxLayout(f)
    v.setContentsMargins(22, 18, 22, 18)
    v.setSpacing(8)
    return f, v


def _button(text, fn, style=PLAIN, tip=""):
    b = QPushButton(text)
    b.setStyleSheet(style)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda *_: fn())
    if tip:
        b.setToolTip(tip)
    return b


# ====================================================================== progress of each paper
def progress(app, pid):
    return dict((app.cfg.get("progress") or {}).get(str(pid)) or {})


def mark(app, pid, step, done=True):
    from .. import config
    allp = dict(app.cfg.get("progress") or {})
    p = dict(allp.get(str(pid)) or {})
    if done:
        p[step] = time.strftime("%Y-%m-%d %H:%M")
    else:
        p.pop(step, None)
    allp[str(pid)] = p
    app.cfg["progress"] = allp
    config.save_config(app.cfg)


# ====================================================================== the paper bar and the steps
class PaperBar(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setStyleSheet(BAR_CSS)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QFrame()
        top.setObjectName("paperBar")
        h = QHBoxLayout(top)
        h.setContentsMargins(18, 7, 18, 7)
        self.home = _button("Home", lambda: app.goto("start"), "QPushButton{background:transparent;color:white;"
                            "border:0;font-weight:700;font-size:12pt;padding:4px 10px}")
        h.addWidget(self.home)
        self.paper = QPushButton("Paper: (none yet)")
        self.paper.setObjectName("paperBtn")
        self.paper.setToolTip("Choose the paper and version every screen works on, add a new version, rename or delete")
        self.paper.clicked.connect(self.paper_menu)
        h.addWidget(self.paper)
        h.addStretch(1)
        self.voice = QPushButton("Voice  (F2)")
        self.voice.setObjectName("barBtn")
        self.voice.clicked.connect(lambda: app.toggle_voice())
        h.addWidget(self.voice)
        self.more = QPushButton("More tools")
        self.more.setObjectName("barBtn")
        self.more.clicked.connect(lambda: app.goto("tools"))
        h.addWidget(self.more)
        self.help = QPushButton("Help")
        self.help.setObjectName("barLink")
        self.help.clicked.connect(lambda: app.help_simple())
        h.addWidget(self.help)
        v.addWidget(top)
        steps = QFrame()
        steps.setObjectName("stepBar")
        sh = QHBoxLayout(steps)
        sh.setContentsMargins(18, 8, 18, 8)
        sh.setSpacing(8)
        self.steps = []
        for key, label in STEPS:
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(STEP_OFF)
            b.clicked.connect(lambda _=False, k=key: app.goto(k))
            sh.addWidget(b, 1)
            self.steps.append(b)
        v.addWidget(steps)

    def refresh(self, page_key=None):
        app = self.app
        pid = app.current_pid
        if pid:
            p = app.db.get_project(pid)
            uid = app.current_uid()
            u = app.db.get_upload(uid) if uid else None
            self.paper.setText(f"Paper:  {p['name'] if p else '?'}" + (f"   ·   version {u['version']}" if u else
                                                                        "   ·   no Word file yet") + "   \u25be")
        else:
            self.paper.setText("Paper:  none yet - click to add your Word file   \u25be")
        on = STEP_OF_PAGE.get(page_key if page_key is not None else app.current_page_key(), -1)
        prog = progress(app, pid) if pid else {}
        done = {0: bool(pid and app.current_uid()), 2: "review" in prog, 3: "references" in prog,
                4: "check" in prog, 5: "submit" in prog}
        for i, b in enumerate(self.steps):
            b.setStyleSheet(STEP_ON if i == on else (STEP_DONE if done.get(i) else STEP_OFF))
            b.setText(("\u2713 " if done.get(i) and i != on else "") + STEPS[i][1])
        self.voice.setText({"off": "Voice  (F2)", "error": "Voice: problem", "sleeping": "Voice on",
                            "attentive": "Listening..."}.get(getattr(app, "voice_state", "off"), "Voice on"))

    def paper_menu(self):
        app = self.app
        m = QMenu(self)
        pid = app.current_pid
        cur = app.current_uid()
        if pid:
            ups = app.db.list_uploads(pid)
            sub = m.addMenu("Versions of this paper")
            for u in ups:
                a = sub.addAction(("\u2713  " if u["id"] == cur else "     ") + f"v{u['version']}  {u['filename']}  "
                                  f"({(u['uploaded'] or '')[:10]})")
                a.triggered.connect(lambda _=False, x=u["id"]: self.use_version(x))
            if not ups:
                sub.addAction("(no files yet)").setEnabled(False)
            m.addAction("Add a new version (Word file)...", lambda: self.add_version())
            if cur:
                m.addAction("Open this version in Word", lambda: open_path(app.db.get_upload(cur)["stored_path"]))
                m.addAction("Rename this version...", lambda: app.rename_version(cur))
                m.addAction("Delete this version...", lambda: app.delete_version(cur))
            m.addSeparator()
        papers = app.db.list_projects()
        if papers:
            sub = m.addMenu("Switch to another paper")
            for p in papers:
                a = sub.addAction(("\u2713  " if p["id"] == pid else "     ") + p["name"])
                a.triggered.connect(lambda _=False, x=p["id"]: self.use_paper(x))
        m.addAction("Start a new paper (choose its Word file)...", lambda: self.new_paper())
        m.addAction("All papers and files...", lambda: app.goto("papers"))
        _popup(m, self.paper.mapToGlobal(self.paper.rect().bottomLeft()))

    def use_version(self, uid):
        self.app.set_current_version(uid)
        dp = self.app.pages.get("document")
        if dp is not None:
            dp.load(self.app.db.get_upload(uid)["stored_path"])
        self.app.refresh_all()

    def use_paper(self, pid):
        app = self.app
        app.open_project(pid, switch=False)
        dp = app.pages.get("document")
        if dp is not None:
            dp.close_document()
        app.refresh_all()
        app.status(f"Now working on '{app.db.get_project(pid)['name']}'.")

    def add_version(self):
        files, _ = pick_files(self, "Add a new version", "", "Word files (*.docx);;Manuscripts (*.docx *.pdf *.txt *.md)")
        if files:
            self.app.add_files(files)

    def new_paper(self):
        files, _ = pick_files(self, "Choose the Word file of your new paper", "",
                              "Word files (*.docx);;Manuscripts (*.docx *.pdf *.txt *.md)")
        if files:
            dp = self.app.pages.get("document")
            if dp is not None:
                dp.close_document()
            self.app.add_files(files[:1], new_paper=True)
            if len(files) > 1:
                self.app.add_files(files[1:])


# ====================================================================== Home
class _Count(QObject):
    done = Signal(object)


def _popup(menu, pos):
    from .widgets import popup
    return popup(menu, pos)


class StartPage(QWidget):
    """Where you are and what to do next."""
    title = "Home"

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setStyleSheet("QWidget#startPage{background:#f4f6f9}")
        self.setObjectName("startPage")
        self._sig = _Count()
        self._sig.done.connect(self._counted)
        self._counts = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(18)
        row = QHBoxLayout()
        row.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(16)
        self.next_card, nv = _card()
        self.next_kicker = QLabel("NEXT STEP")
        self.next_kicker.setStyleSheet("color:#1d4ed8;font-weight:700;letter-spacing:1px")
        self.next_title = QLabel("")
        self.next_title.setWordWrap(True)
        self.next_title.setStyleSheet("font-size:20pt;font-weight:700")
        self.next_text = QLabel("")
        self.next_text.setWordWrap(True)
        self.next_text.setStyleSheet("font-size:11pt;color:#374151")
        brow = QHBoxLayout()
        self.next_btn = _button("", self._do_next, BIG_GREEN)
        brow.addWidget(self.next_btn)
        self.next_hint = QLabel("")
        self.next_hint.setStyleSheet("color:#4b5563")
        brow.addWidget(self.next_hint)
        brow.addStretch(1)
        for w in (self.next_kicker, self.next_title, self.next_text):
            nv.addWidget(w)
        nv.addLayout(brow)
        left.addWidget(self.next_card)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.step_cards = {}
        for i, (key, title, opener) in enumerate((("review", "3  Review", "review"),
                                                   ("references", "4  References", "references"),
                                                   ("check", "5  Check", "check"), ("submit", "6  Submit", "journals"))):
            c, cv = _card()
            t = QLabel(f"<b style='font-size:12pt'>{title}</b>")
            s = QLabel("")
            s.setWordWrap(True)
            s.setStyleSheet("color:#374151")
            links = QHBoxLayout()
            links.addWidget(_button("Open \u203a", lambda k=opener: self.app.goto(k), LINK))
            done = _button("Mark as done", lambda k=key: self._toggle_done(k), LINK)
            links.addWidget(done)
            links.addStretch(1)
            cv.addWidget(t)
            cv.addWidget(s)
            cv.addLayout(links)
            grid.addWidget(c, i // 2, i % 2)
            self.step_cards[key] = (s, done)
        left.addLayout(grid)
        left.addStretch(1)
        row.addLayout(left, 3)
        right = QVBoxLayout()
        right.setSpacing(16)
        pc, pv = _card()
        pv.addWidget(QLabel("<b style='font-size:12pt'>Your papers</b>"))
        self.papers = QListWidget()
        self.papers.setStyleSheet("QListWidget{border:0}QListWidget::item{padding:6px 2px}")
        self.papers.itemActivated.connect(lambda it: self.app.paper_bar.use_paper(it.data(Qt.ItemDataRole.UserRole)))
        self.papers.itemClicked.connect(lambda it: self.app.paper_bar.use_paper(it.data(Qt.ItemDataRole.UserRole)))
        self.papers.setMinimumHeight(140)
        pv.addWidget(self.papers)
        drop = _button("+  New paper  (or drop a Word file anywhere)", lambda: self.app.paper_bar.new_paper(),
                       "QPushButton{background:white;border:1px dashed #9ca3af;border-radius:10px;padding:10px;"
                       "font-weight:600}QPushButton:hover{background:#f3f4f6}")
        pv.addWidget(drop)
        right.addWidget(pc)
        mc, mv = _card()
        mv.addWidget(QLabel("<b style='font-size:12pt'>More tools</b>"))
        lab = QLabel("Statistics, figures, literature search, PDF library, slides, proposals, lab notebook and more.")
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#374151")
        mv.addWidget(lab)
        mv.addWidget(_button("Open all tools \u203a", lambda: self.app.goto("tools"), LINK))
        right.addWidget(mc)
        right.addStretch(1)
        row.addLayout(right, 2)
        v.addLayout(row, 1)
        self._next = None

    # ------------------------------------------------------------------
    def refresh(self):
        app = self.app
        self.papers.clear()
        for p in app.db.list_projects()[:12]:
            it = QListWidgetItem(("\u2713  " if p["id"] == app.current_pid else "     ") + p["name"])
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.papers.addItem(it)
        pid = app.current_pid
        doc = app.current_doc() if pid else None
        prog = progress(app, pid) if pid else {}
        nrefs = len(app.db.list_references(pid)) if pid else 0
        s, b = self.step_cards["review"]
        cnt = self._counts.get(doc)
        if not doc:
            s.setText("Add your paper first.")
        elif "review" in prog:
            s.setText(f"Done on {prog['review']}.")
        else:
            s.setText("Counting suggestions..." if cnt is None else
                      f"{cnt} quick fixes found (spelling, grammar, punctuation, style), plus clearer sentences and "
                      "new research when you review.")
        s, b = self.step_cards["references"]
        s.setText((f"Done on {prog['references']}. " if "references" in prog else "") +
                  (f"{nrefs} references in this paper's library." if nrefs else
                   "No references imported yet: Tobofry reads them from your paper."))
        s, b = self.step_cards["check"]
        s.setText(f"Done on {prog['check']}." if "check" in prog else "Similarity and integrity checks not run yet.")
        s, b = self.step_cards["submit"]
        s.setText(f"Done on {prog['submit']}." if "submit" in prog else "Choose a journal and make the submission "
                  "files (cover letter, figures, tables, highlights).")
        for key, (s, b) in self.step_cards.items():
            b.setText("Mark as not done" if key in prog else "Mark as done")
            b.setEnabled(bool(pid))
        # the next step
        if not pid or not app.db.list_uploads(pid):
            self._set_next("Add your paper", "Choose your Word file (.docx), or drag it onto this window. Tobofry "
                           "keeps your original safe and works on a copy.", "Choose Word file",
                           lambda: self.app.paper_bar.new_paper(), "or drop a file anywhere")
        elif not doc:
            self._set_next("Add the Word version of your paper", "Reviewing works on Word files (.docx).",
                           "Choose Word file", lambda: self.app.paper_bar.add_version(), "")
        elif "review" not in prog:
            self._set_next("Review your paper" + (f": {cnt} quick fixes found" if cnt else ""),
                           "One suggestion at a time: accept, edit or skip. Then clearer sentences and new research "
                           "with citations. You approve everything at the end.", "Start reviewing",
                           lambda: self.app.goto("review"), "or say \u201cComputer, start review\u201d")
        elif "references" not in prog:
            self._set_next("Check your references", "Match every citation to a reference, find missing details and "
                           "choose the journal's citation style.", "Open references",
                           lambda: self.app.goto("references"), "")
        elif "check" not in prog:
            self._set_next("Run the final checks", "Similarity (plagiarism) and integrity checks before you submit.",
                           "Open checks", lambda: self.app.goto("check"), "")
        elif "submit" not in prog:
            self._set_next("Prepare the submission", "Choose the journal; Tobofry formats the paper and makes the "
                           "cover letter, figure and table files.", "Open submission",
                           lambda: self.app.goto("journals"), "")
        else:
            self._set_next("All steps are done", "You can start a new paper or add a revised version of this one.",
                           "New paper", lambda: self.app.paper_bar.new_paper(), "")
        if doc and cnt is None:
            self._count_async(doc)

    def _set_next(self, title, text, button, fn, hint):
        self.next_title.setText(title)
        self.next_text.setText(text)
        self.next_btn.setText(button)
        self._next = fn
        self.next_hint.setText(hint)

    def _do_next(self):
        if self._next:
            self._next()

    def _toggle_done(self, key):
        pid = self.app.current_pid
        if not pid:
            return
        mark(self.app, pid, key, key not in progress(self.app, pid))
        self.refresh()
        self.app._paper_bar_refresh()

    def _count_async(self, doc):
        if getattr(self, "_counting", None) == doc:
            return
        self._counting = doc
        cfg = dict(self.app.cfg)

        def work():
            n = 0
            try:
                from docx import Document
                from ..services import language as L
                texts = [p.text for p in Document(doc).paragraphs if p.text.strip()]
                issues = L.full_check(texts, cfg.get("user_dictionary", []), "auto",
                                      cfg.get("use_languagetool", True))
                n = sum(1 for i in issues if i.replacements)
            except Exception:  # noqa: BLE001
                n = 0
            self._sig.done.emit((doc, n))
        threading.Thread(target=work, daemon=True).start()

    def _counted(self, res):
        doc, n = res
        self._counts[doc] = n
        self._counting = None
        if self.isVisible():
            self.refresh()


# ====================================================================== 1 Paper: papers and their files
class PapersPage(QWidget):
    title = "My papers"
    own_drop = True

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setAcceptDrops(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 18, 24, 18)
        v.setSpacing(12)
        head = QLabel("<span style='font-size:18pt;font-weight:700'>1  Paper</span>   "
                      "<span style='color:#4b5563'>Your papers and every version of them. Drop Word files here to "
                      "add them.</span>")
        v.addWidget(head)
        sp = QSplitter(Qt.Orientation.Horizontal)
        lw = QWidget()
        lv = QVBoxLayout(lw)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("<b>Papers</b>"))
        self.papers = QListWidget()
        self.papers.currentItemChanged.connect(lambda *_: self.fill_versions())
        self.papers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.papers.customContextMenuRequested.connect(self.paper_menu)
        lv.addWidget(self.papers, 1)
        lv.addWidget(_button("+  New paper...", self.new_paper, BIG_GREEN.replace("13pt", "11pt")))
        sp.addWidget(lw)
        rw = QWidget()
        rv = QVBoxLayout(rw)
        rv.setContentsMargins(0, 0, 0, 0)
        self.vtitle = QLabel("<b>Versions</b>")
        rv.addWidget(self.vtitle)
        self.vers = QTableWidget(0, 4)
        self.vers.setHorizontalHeaderLabels(["Version", "Name", "Added", "Words"])
        self.vers.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.vers.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vers.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.vers.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vers.verticalHeader().setVisible(False)
        self.vers.doubleClicked.connect(lambda *_: self.open_in_tobofry())
        self.vers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.vers.customContextMenuRequested.connect(self.version_menu)
        rv.addWidget(self.vers, 1)
        row = QHBoxLayout()
        for text, fn, style in (("Add new version...", self.add_version, PLAIN),
                                ("Work on this version", self.use_selected, PLAIN),
                                ("Open in Tobofry", self.open_in_tobofry, PLAIN),
                                ("Open in Word", self.open_in_word, PLAIN),
                                ("Rename...", self.rename, PLAIN),
                                ("Show in folder", self.show_folder, PLAIN),
                                ("Delete", self.delete, PLAIN.replace("font-weight:600", "font-weight:600;color:#b91c1c"))):
            row.addWidget(_button(text, fn, style))
        row.addStretch(1)
        rv.addLayout(row)
        hint = QLabel("Tip: right-click a paper or a version for all actions. Deleted files go to the Recycle Bin.")
        hint.setStyleSheet("color:#6b7280")
        rv.addWidget(hint)
        sp.addWidget(rw)
        sp.setSizes([300, 800])
        v.addWidget(sp, 1)

    # ------------------------------------------------------------------ drops
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
        e.acceptProposedAction()
        pid = self._pid()
        if pid and pid != self.app.current_pid:
            self.app.open_project(pid, switch=False)
        self.app.add_files(files)
        self.app.goto("papers")

    # ------------------------------------------------------------------ lists
    def refresh(self):
        cur = self._pid() or self.app.current_pid
        self.papers.blockSignals(True)
        self.papers.clear()
        for p in self.app.db.list_projects():
            it = QListWidgetItem(p["name"])
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.papers.addItem(it)
            if p["id"] == cur:
                self.papers.setCurrentItem(it)
        self.papers.blockSignals(False)
        if self.papers.currentItem() is None and self.papers.count():
            self.papers.setCurrentRow(0)
        self.fill_versions()

    def _pid(self):
        it = self.papers.currentItem() if hasattr(self, "papers") else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def fill_versions(self):
        pid = self._pid()
        ups = self.app.db.list_uploads(pid) if pid else []
        cur = self.app.current_uid() if pid == self.app.current_pid else None
        p = self.app.db.get_project(pid) if pid else None
        self.vtitle.setText(f"<b>Versions of \u2018{p['name']}\u2019</b>" if p else "<b>Versions</b>")
        self.vers.setRowCount(len(ups))
        for i, u in enumerate(ups):
            vals = [("\u2713 " if u["id"] == cur else "") + f"v{u['version']}", u["filename"],
                    (u["uploaded"] or "")[:16].replace("T", " "), str(u["words_body"] or "")]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setData(Qt.ItemDataRole.UserRole, u["id"])
                if not Path(u["stored_path"]).exists():
                    it.setForeground(Qt.GlobalColor.gray)
                    it.setToolTip("This file is missing from the project folder.")
                self.vers.setItem(i, c, it)
        self.vers.resizeColumnToContents(0)
        self.vers.resizeColumnToContents(2)

    def _uids(self):
        rows = sorted({i.row() for i in self.vers.selectedIndexes()})
        return [self.vers.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows if self.vers.item(r, 0)]

    def _need_one(self):
        u = self._uids()
        if not u:
            QMessageBox.information(self, "Tobofry", "Click a version in the list first.")
            return None
        return u[0]

    # ------------------------------------------------------------------ actions
    def new_paper(self):
        self.app.paper_bar.new_paper()
        self.app.goto("papers")

    def add_version(self):
        pid = self._pid()
        if not pid:
            return self.new_paper()
        files, _ = pick_files(self, "Add a new version", "", "Word files (*.docx);;Manuscripts (*.docx *.pdf *.txt *.md)")
        if files:
            if pid != self.app.current_pid:
                self.app.open_project(pid, switch=False)
            self.app.add_files(files)
            self.app.goto("papers")

    def use_selected(self):
        uid = self._need_one()
        if uid:
            pid = self.app.db.get_upload(uid)["project_id"]
            if pid != self.app.current_pid:
                self.app.paper_bar.use_paper(pid)
            self.app.paper_bar.use_version(uid)
            self.fill_versions()
            self.app.status("Every screen now works on this version.")

    def open_in_tobofry(self):
        uid = self._need_one()
        if uid:
            self.use_selected()
            path = self.app.db.get_upload(uid)["stored_path"]
            if path.lower().endswith(".docx"):
                self.app.goto("document")
                self.app.pages["document"].load(path)
            else:
                open_path(path)

    def open_in_word(self):
        uid = self._need_one()
        if uid:
            open_path(self.app.db.get_upload(uid)["stored_path"])

    def show_folder(self):
        uid = self._uids()[0] if self._uids() else None
        pid = self._pid()
        if uid:
            open_path(Path(self.app.db.get_upload(uid)["stored_path"]).parent)
        elif pid:
            open_path(self.app.db.get_project(pid)["folder"])

    def rename(self):
        uid = self._need_one()
        if uid and self.app.rename_version(uid):
            self.fill_versions()

    def delete(self):
        uids = self._uids()
        if not uids:
            QMessageBox.information(self, "Tobofry", "Click one or more versions first (Ctrl+click for several).")
            return
        if len(uids) > 1:
            if QMessageBox.question(self, "Tobofry", f"Delete {len(uids)} versions? The files go to the Recycle Bin.") \
                    != QMessageBox.StandardButton.Yes:
                return
            n = sum(1 for u in uids if self.app.delete_version(u, ask=False))
            self.app.status(f"{n} versions moved to the Recycle Bin.")
        else:
            self.app.delete_version(uids[0])
        self.fill_versions()

    def delete_paper(self):
        pid = self._pid()
        if not pid:
            return
        p = self.app.db.get_project(pid)
        if QMessageBox.question(self, "Tobofry", f"Delete the paper \u2018{p['name']}\u2019 with all its versions and "
                                "results? Its folder goes to the Recycle Bin, so you can restore it from there.") \
                != QMessageBox.StandardButton.Yes:
            return
        from ..services.trash import trash
        dp = self.app.pages.get("document")
        if dp is not None and dp.path and str(p["folder"]) in str(dp.path):
            dp.close_document()
        try:
            if Path(p["folder"]).exists():
                trash(p["folder"])
        except Exception as e:  # noqa: BLE001
            from .main_window import _why
            QMessageBox.warning(self, "Tobofry", f"The paper's folder could not be deleted: {_why(e)}")
            return
        self.app.close_project_tab(pid)
        self.app.db.delete_project(pid)
        if self.app.current_pid == pid:
            rest = self.app.db.list_projects()
            self.app.current_pid = None
            if rest:
                self.app.open_project(rest[0]["id"], switch=False)
        self.app.refresh_all()
        self.app.status(f"\u2018{p['name']}\u2019 moved to the Recycle Bin.")

    def rename_paper(self):
        from PySide6.QtWidgets import QInputDialog
        pid = self._pid()
        if not pid:
            return
        p = self.app.db.get_project(pid)
        name, ok = QInputDialog.getText(self, "Rename paper", "Name:", text=p["name"])
        if ok and name.strip():
            self.app.db.update_project(pid, name=name.strip())
            self.app.refresh_all()

    # ------------------------------------------------------------------ right-click
    def paper_menu(self, pos):
        it = self.papers.itemAt(pos)
        if it is not None:
            self.papers.setCurrentItem(it)
        m = QMenu(self)
        if it is not None:
            m.addAction("Work on this paper", lambda: self.app.paper_bar.use_paper(self._pid()))
            m.addAction("Add a new version...", self.add_version)
            m.addAction("Rename paper...", self.rename_paper)
            m.addAction("Show its folder", self.show_folder)
            m.addSeparator()
            m.addAction("Delete paper...", self.delete_paper)
            m.addSeparator()
        m.addAction("New paper...", self.new_paper)
        _popup(m, self.papers.viewport().mapToGlobal(pos))

    def version_menu(self, pos):
        idx = self.vers.indexAt(pos)
        if idx.isValid() and not self.vers.item(idx.row(), 0).isSelected():
            self.vers.selectRow(idx.row())
        m = QMenu(self)
        if idx.isValid():
            m.addAction("Work on this version", self.use_selected)
            m.addAction("Open in Tobofry", self.open_in_tobofry)
            m.addAction("Open in Word", self.open_in_word)
            m.addAction("Rename...", self.rename)
            m.addAction("Show in folder", self.show_folder)
            m.addSeparator()
            m.addAction("Delete...", self.delete)
            m.addSeparator()
        m.addAction("Add new version...", self.add_version)
        _popup(m, self.vers.viewport().mapToGlobal(pos))


# ====================================================================== 5 Check
class CheckPage(QWidget):
    title = "Checks"

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(16)
        v.addWidget(QLabel("<span style='font-size:18pt;font-weight:700'>5  Check</span>   <span style='color:#4b5563'>"
                           "Before you submit.</span>"))
        row = QHBoxLayout()
        row.setSpacing(16)
        for title, text, key in (
                ("Similarity (plagiarism)", "Compares your paper with open-access papers on the web, or with Turnitin if "
                 "your institution's key is set.", "plagiarism"),
                ("Integrity", "Statistics that do not add up, retracted references, duplicated images, missing "
                 "declarations.", "integrity"),
                ("Language", "A final spelling, grammar and style pass over the whole paper.", "language")):
            c, cv = _card()
            cv.addWidget(QLabel(f"<b style='font-size:13pt'>{title}</b>"))
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#374151")
            cv.addWidget(lab)
            cv.addStretch(1)
            cv.addWidget(_button("Open \u203a", lambda k=key: self.app.goto(k), PLAIN))
            row.addWidget(c, 1)
        v.addLayout(row)
        self.done = _button("", self._toggle, BIG_GREEN.replace("13pt", "11pt"))
        v.addWidget(self.done, 0, Qt.AlignmentFlag.AlignLeft)
        v.addStretch(1)

    def refresh(self):
        pid = self.app.current_pid
        self.done.setText("Checks are done \u2713  (click to undo)" if pid and "check" in progress(self.app, pid)
                          else "Mark the checks as done")
        self.done.setEnabled(bool(pid))

    def _toggle(self):
        pid = self.app.current_pid
        if pid:
            mark(self.app, pid, "check", "check" not in progress(self.app, pid))
            self.refresh()
            self.app._paper_bar_refresh()


# ====================================================================== More tools
TOOL_GROUPS = [
    ("Writing", [("studio", "Manuscript Studio"), ("language", "Language Editor and dictionary"),
                 ("compare", "Version comparison"), ("assistant", "AI assistant"), ("prompts", "Prompt library"),
                 ("workflow", "Revision workflow (all steps at once)")]),
    ("Literature", [("literature", "Search papers and alerts"), ("pdflib", "PDF library"),
                    ("systematic", "Systematic review and PRISMA"), ("monitor", "Daily research monitor")]),
    ("Data and lab", [("data", "Statistics"), ("figures", "Figures and models"), ("lab", "Lab tools"),
                      ("bioinfo", "Bioinformatics and patents")]),
    ("Other documents", [("ip", "Proposals and grants"), ("presentation", "Presentations"),
                         ("editorial", "Peer review (as reviewer or editor)"), ("writing", "Writing and submission tools")]),
    ("Team and IP", [("collab", "Co-authors and tasks"), ("ipmanager", "IP manager"), ("projects", "Project details")]),
    ("Settings", [("settings", "Settings: AI, grammar packs, voice"), ("connectors", "Connections: databases"),
                  ("integrations", "Connections: Zotero, Turnitin, apps"), ("home", "Classic dashboard")]),
]


class ToolsPage(QWidget):
    title = "More tools"

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 20, 28, 20)
        v.setSpacing(14)
        row = QHBoxLayout()
        row.addWidget(QLabel("<span style='font-size:18pt;font-weight:700'>More tools</span>"))
        row.addStretch(1)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search tools...  (or say \u201cComputer, open statistics\u201d)")
        self.q.setMinimumWidth(320)
        self.q.textChanged.connect(self._filter)
        row.addWidget(self.q)
        v.addLayout(row)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.buttons = []
        for i, (group, tools) in enumerate(TOOL_GROUPS):
            c, cv = _card()
            cv.addWidget(QLabel(f"<b style='font-size:12pt'>{group}</b>"))
            for key, label in tools:
                b = _button(label, lambda k=key: self.app.goto(k), LINK)
                cv.addWidget(b)
                self.buttons.append((b, label.lower()))
            cv.addStretch(1)
            grid.addWidget(c, i // 3, i % 3)
        v.addLayout(grid)
        lay = QHBoxLayout()
        lay.addWidget(QLabel("Screen layout:"))
        for name, key in (("Simple (recommended)", "simple"), ("Like Word (ribbon)", "word"),
                          ("Classic (all tools in a sidebar)", "classic")):
            lay.addWidget(_button(name, lambda k=key: self.app.set_layout(k), LINK))
        lay.addStretch(1)
        v.addLayout(lay)
        v.addStretch(1)

    def _filter(self, text):
        t = text.strip().lower()
        for b, label in self.buttons:
            b.setVisible(not t or t in label)

    def refresh(self):
        pass


def help_text():
    return ("Tobofry in six steps:\n\n1  Paper: add your Word file (or drop it anywhere).\n2  Read & edit: read your "
            "paper; double-click a paragraph to change it.\n3  Review: one suggestion at a time - Accept, Edit or Skip "
            "(Enter, Ctrl+E, Delete).\n4  References: check citations and the reference list.\n5  Check: similarity "
            "and integrity.\n6  Submit: journal format, cover letter, figure and table files.\n\nThe paper bar at the "
            "top shows the paper and version every screen works on. Right-click lists and the page for more actions. "
            "F2 turns on voice: say \u201cComputer, what can I say\u201d.")

