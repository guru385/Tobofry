"""Revision Workflow page, live monitor window and the approval window."""
from __future__ import annotations

import html
import json
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from ..services import guidelines as G
from ..services import styles as S
from ..services import workflow as W
from ..services.tracker import TYPES
from .library import FilePicker, remember
from .pages2 import _btn, _Page, _row
from .widgets import open_path


def diff_html(a, b):
    from difflib import SequenceMatcher

    from ..services.tracker import tokens
    ta, tb = tokens(a), tokens(b)
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(html.escape("".join(ta[i1:i2])))
            continue
        if i2 > i1:
            out.append(f"<span style='background:#ffcdd2;text-decoration:line-through'>{html.escape(''.join(ta[i1:i2]))}"
                       "</span>")
        if j2 > j1:
            out.append(f"<span style='background:#c8e6c9'>{html.escape(''.join(tb[j1:j2]))}</span>")
    return "".join(out)


class _Sig(QObject):
    event = Signal(object)
    ask = Signal(object)


# ======================================================================= live monitor
class MonitorWindow(QMainWindow):
    """Separate window: what the workflow is doing right now, step by step and line by line."""

    def __init__(self, page):
        super().__init__(page.app)
        self.page = page
        self.setWindowTitle("Live revision monitor - Tobofry")
        self.resize(1250, 780)
        root = QSplitter(Qt.Orientation.Horizontal)
        self.setCentralWidget(root)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addWidget(QLabel("<b>Steps</b>"))
        self.steps = QListWidget()
        self.steps.setWordWrap(True)
        for k, name, _ in W.STEPS:
            it = QListWidgetItem(f"○  {name}")
            it.setData(Qt.ItemDataRole.UserRole, k)
            self.steps.addItem(it)
        lv.addWidget(self.steps, 1)
        self.doctype = QLabel("")
        self.doctype.setWordWrap(True)
        lv.addWidget(self.doctype)
        lv.addWidget(QLabel("<b>Colour key</b>"))
        for k, (name, col, bg) in TYPES.items():
            lab = QLabel(f"<span style='color:#{col};background:#{bg}'>&nbsp;{html.escape(name)}&nbsp;</span>")
            lv.addWidget(lab)
        self.b_cancel = QPushButton("Stop the workflow")
        self.b_cancel.clicked.connect(page.cancel)
        lv.addWidget(self.b_cancel)
        root.addWidget(left)
        right = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tv = QVBoxLayout(top)
        self.now = QLabel("Waiting to start...")
        self.now.setStyleSheet("font-size:13pt;font-weight:600;")
        tv.addWidget(self.now)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        tv.addWidget(self.bar)
        self.sub = QLabel("")
        tv.addWidget(self.sub)
        self.logl = QListWidget()
        tv.addWidget(self.logl, 1)
        right.addWidget(top)
        ch = QWidget()
        cv = QVBoxLayout(ch)
        cv.addWidget(QLabel("<b>Changes as they happen</b> (click one to see it word by word)"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time", "Step", "Type", "Paragraph", "Change"])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.currentCellChanged.connect(self._show)
        cv.addWidget(self.table, 2)
        self.view = QTextBrowser()
        cv.addWidget(self.view, 1)
        right.addWidget(ch)
        right.setSizes([300, 480])
        root.addWidget(right)
        root.setSizes([400, 850])
        self.changes = []

    def on_event(self, ev):
        k = ev.get("kind")
        if k == "log":
            self.logl.addItem(f"{ev['time']}  {ev['message']}")
            self.logl.scrollToBottom()
        elif k == "doctype":
            self.doctype.setText(f"Document type: <b>{html.escape(ev['name'])}</b><br>Checklist: {html.escape(ev['guideline'])}")
        elif k == "step":
            for i in range(self.steps.count()):
                it = self.steps.item(i)
                if it.data(Qt.ItemDataRole.UserRole) == ev["step"]:
                    mark = {"running": "▶", "done": "✔", "skipped": "–", "failed": "✖"}.get(ev["status"], "○")
                    extra = f"  ({ev.get('changes')} changes)" if ev["status"] == "done" else (
                        f"  ({ev.get('mode')})" if ev["status"] == "running" else "")
                    it.setText(f"{mark}  {ev['name']}{extra}")
                    it.setForeground(QColor({"running": "#1565c0", "done": "#2e7d32", "failed": "#c62828",
                                             "skipped": "#9e9e9e"}.get(ev["status"], "#000")))
            if ev["status"] == "running":
                self.now.setText(ev["name"])
        elif k == "progress":
            self.bar.setValue(int(1000 * float(ev.get("fraction") or 0)))
            if ev.get("message"):
                self.now.setText(ev["message"])
        elif k == "substep":
            self.sub.setText(ev.get("message", ""))
        elif k == "waiting":
            self.now.setText(f"Waiting for your approval: {ev['count']} proposed change(s)")
        elif k == "change":
            self.changes.append(ev)
            r = self.table.rowCount()
            self.table.insertRow(r)
            name, col, bg = TYPES.get(ev["type"], (ev["type"], "000000", "ffffff"))
            short = (ev["after"] or "(removed) " + ev["before"])[:140]
            for c, val in enumerate([ev["time"], ev["step"].split(":")[0], name, str(ev["paragraph"]), short]):
                x = QTableWidgetItem(val)
                if c == 2:
                    x.setBackground(QColor("#" + bg))
                    x.setForeground(QColor("#" + col))
                self.table.setItem(r, c, x)
            self.table.scrollToBottom()
        elif k == "finished":
            self.now.setText("Finished - review the final version and approve it on the Revision Workflow page.")
            self.bar.setValue(1000)
            self.b_cancel.setEnabled(False)

    def _show(self, row, *_):
        if 0 <= row < len(self.changes):
            ev = self.changes[row]
            self.view.setHtml(f"<p><b>{html.escape(ev['type_name'])}</b> - {html.escape(ev['step'])}, paragraph "
                              f"{ev['paragraph']}<br><i>{html.escape(ev.get('reason') or '')}</i></p>"
                              f"<div style='font-family:Georgia;font-size:11.5pt'>{diff_html(ev['before'], ev['after'])}</div>")


# ======================================================================= approval
class ApprovalDialog(QDialog):
    """Manual mode: every proposed change, with the word-by-word difference; approve, edit or reject each."""

    def __init__(self, parent, step, proposals):
        super().__init__(parent)
        self.setWindowTitle(f"Approve changes - {W.STEP_NAMES.get(step, step)}")
        self.resize(1200, 760)
        self.props = proposals
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"<b>{len(proposals)} proposed change(s).</b> Tick the ones to apply. Select a row to see "
                           "the difference and edit the wording before applying."))
        sp = QSplitter(Qt.Orientation.Vertical)
        self.t = QTableWidget(len(proposals), 5)
        self.t.setHorizontalHeaderLabels(["Apply", "Type", "Importance", "Action", "Why"])
        self.t.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for i, p in enumerate(proposals):
            c = QTableWidgetItem()
            c.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            c.setCheckState(Qt.CheckState.Checked if p.get("severity") in (None, "Critical", "Major")
                            else Qt.CheckState.Unchecked)
            self.t.setItem(i, 0, c)
            name, col, bg = TYPES.get(p["type"], (p["type"], "000000", "ffffff"))
            x = QTableWidgetItem(name)
            x.setBackground(QColor("#" + bg))
            self.t.setItem(i, 1, x)
            self.t.setItem(i, 2, QTableWidgetItem(p.get("severity") or ""))
            self.t.setItem(i, 3, QTableWidgetItem({"replace": "Revise", "insert_after": "Add paragraph",
                                                   "delete": "Remove"}.get(p["action"], p["action"])))
            self.t.setItem(i, 4, QTableWidgetItem(p.get("reason") or ""))
        self.t.currentCellChanged.connect(self._show)
        sp.addWidget(self.t)
        low = QWidget()
        lv = QVBoxLayout(low)
        self.diff = QTextBrowser()
        lv.addWidget(self.diff, 2)
        self.alts = QLabel("")
        self.alts.setWordWrap(True)
        lv.addWidget(self.alts)
        lv.addWidget(QLabel("Wording to apply (you can edit it):"))
        self.edit = QPlainTextEdit()
        self.edit.textChanged.connect(self._edited)
        lv.addWidget(self.edit, 1)
        sp.addWidget(low)
        sp.setSizes([330, 420])
        v.addWidget(sp, 1)
        row = QHBoxLayout()
        for text, cb in (("Tick all", lambda: self._all(True)), ("Untick all", lambda: self._all(False))):
            b = QPushButton(text)
            b.clicked.connect(cb)
            row.addWidget(b)
        row.addStretch(1)
        b = QPushButton("Reject all and continue")
        b.clicked.connect(self.reject)
        row.addWidget(b)
        b = QPushButton("Apply ticked changes and continue")
        b.setDefault(True)
        b.clicked.connect(self.accept)
        row.addWidget(b)
        v.addLayout(row)
        self._cur = -1
        if proposals:
            self.t.selectRow(0)

    def _all(self, on):
        for i in range(self.t.rowCount()):
            self.t.item(i, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _show(self, row, *_):
        self._cur = -1
        if not (0 <= row < len(self.props)):
            return
        p = self.props[row]
        src = "".join(f"<li>{html.escape(s)}</li>" for s in p.get("sources") or [])
        self.diff.setHtml(f"<div style='font-family:Georgia;font-size:11.5pt'>{diff_html(p['before'], p['after'])}</div>"
                          + (f"<p><b>Sources</b><ul>{src}</ul></p>" if src else ""))
        alts = p.get("alternatives") or {}
        self.alts.setText(("Alternatives: " + "; ".join(f"'{k}' → " + ", ".join(v) for k, v in alts.items() if v))
                          if alts else "")
        self.edit.blockSignals(True)
        self.edit.setPlainText(p["after"])
        self.edit.blockSignals(False)
        self._cur = row

    def _edited(self):
        if 0 <= self._cur < len(self.props):
            self.props[self._cur]["after"] = self.edit.toPlainText().strip()
            self.t.item(self._cur, 0).setCheckState(Qt.CheckState.Checked)

    def accepted_props(self):
        return [p for i, p in enumerate(self.props) if self.t.item(i, 0).checkState() == Qt.CheckState.Checked]


# ======================================================================= page
class WorkflowPage(_Page):
    title = "Revision Workflow"
    sub = ("One step, start to finish: word level → sentence level → content → recent literature → reporting "
           "guideline (PRISMA, CONSORT...) → references → integrity. Each step works on the clean result of the "
           "previous one. Every change is colour-coded by type, you can watch it live, and nothing is final until "
           "you approve it.")

    def build(self):
        g = QGroupBox("Manuscript")
        f = QFormLayout(g)
        self.file = FilePicker(self.app)
        f.addRow("Version or file", self.file)
        self.dtype = QComboBox()
        self.dtype.addItem("Detect automatically", "auto")
        for k, n in G.DOC_TYPES.items():
            self.dtype.addItem(n, k)
        f.addRow("Document type", self.dtype)
        self.style = QComboBox()
        self.style.addItem("Keep the manuscript's style (renumber only)", None)
        for k, (fmt, desc) in S.STYLES.items():
            self.style.addItem(f"{k}  ({fmt}; {desc})", k)
        f.addRow("Citation style of the result", self.style)
        self.v.addWidget(g)

        g = QGroupBox("Steps (Auto = apply; Manual = you approve each change)")
        sv = QVBoxLayout(g)
        self.step_on, self.step_mode = {}, {}
        for k, name, mode in W.STEPS:
            cb = QCheckBox(name)
            cb.setChecked(True)
            md = QComboBox()
            md.addItems(["Auto", "Manual"])
            md.setCurrentIndex(0 if mode == "auto" else 1)
            if k == "integrity":
                md.setEnabled(False)
            self.step_on[k], self.step_mode[k] = cb, md
            sv.addLayout(_row(cb, md))
        self.v.addWidget(g)

        g = QGroupBox("Options")
        f = QFormLayout(g)
        self.years = QSpinBox()
        self.years.setRange(1, 30)
        self.years.setValue(5)
        f.addRow("Recent literature: last N years", self.years)
        self.maxc = QSpinBox()
        self.maxc.setRange(3, 200)
        self.maxc.setValue(25)
        f.addRow("Key statements to check", self.maxc)
        self.show_del = QCheckBox("Show removed text (struck through) in the colour-coded copy")
        self.show_del.setChecked(True)
        self.keep_unc = QCheckBox("Keep references that are no longer cited")
        self.verify = QCheckBox("Match references online (Crossref) for clean re-formatting")
        self.verify.setChecked(True)
        for w in (self.show_del, self.keep_unc, self.verify):
            f.addRow(w)
        self.delete_refs = []
        self.b_del = _btn("References to delete...", self.choose_deletions)
        f.addRow(self.b_del)
        self.v.addWidget(g)

        self.b_start = _btn("Start the workflow", self.start, True)
        self.b_stop = _btn("Stop", self.cancel)
        self.b_stop.setEnabled(False)
        self.b_mon = _btn("Open live monitor", self.show_monitor)
        self.v.addLayout(_row(self.b_start, self.b_stop, self.b_mon))
        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.v.addWidget(self.status_lbl)

        g = QGroupBox("Result")
        rv = QVBoxLayout(g)
        self.result = QTextBrowser()
        self.result.setMinimumHeight(160)
        rv.addWidget(self.result)
        self.b_colour = _btn("Open colour-coded final", lambda: self._open("coloured"))
        self.b_tracked = _btn("Open tracked changes", lambda: self._open("tracked"))
        self.b_clean = _btn("Open clean final", lambda: self._open("final"))
        self.b_report = _btn("Open report", lambda: self._open_file("workflow_report.docx"))
        self.b_log = _btn("Open change log", lambda: self._open_file("change_log_all_steps.xlsx"))
        self.b_folder = _btn("Open folder", lambda: self.out and open_path(self.out))
        rv.addLayout(_row(self.b_colour, self.b_tracked, self.b_clean, self.b_report, self.b_log, self.b_folder))
        self.b_approve = _btn("Approve final version", self.approve_final, True)
        self.b_submit = _btn("Prepare journal submission...", self.prepare_submission)
        self.b_restyle = _btn("Change citation style of any version...", self.restyle)
        rv.addLayout(_row(self.b_approve, self.b_submit, self.b_restyle))
        self.v.addWidget(g)
        self.out, self.state, self.monitor, self.thread = None, None, None, None
        self.cancel_ev = threading.Event()
        self.sig = _Sig()
        self.sig.event.connect(self._event)
        self.sig.ask.connect(self._ask)
        self._enable()

    # ------------------------------------------------------------------ state
    def refresh(self):
        self.file.refresh()
        if self.out is None and self.app.current_pid:
            p = self.app.db.get_project(self.app.current_pid)
            root = Path(p["folder"]) / "workflow"
            runs = sorted(root.glob("*_workflow_*"), reverse=True) if root.exists() else []
            if runs:
                self._load(runs[0])
        self._enable()

    def _load(self, folder):
        self.out = Path(folder)
        self.state = W.load_state(folder)
        if not self.state:
            return
        c = self.state.get("counts", {})
        rows = "".join(f"<tr><td style='background:#{TYPES[k][2]};color:#{TYPES[k][1]}'>{TYPES[k][0]}</td>"
                       f"<td>{n}</td></tr>" for k, n in c.items() if k in TYPES)
        st = self.state.get("status")
        self.result.setHtml(
            f"<p><b>Status: {'APPROVED' if st == 'approved' else 'waiting for your approval'}</b> · "
            f"{html.escape(G.DOC_TYPES.get(self.state.get('doc_type'), ''))} · checklist "
            f"{html.escape(self.state.get('guideline', ''))} · {self.state.get('changes', 0)} changes</p>"
            f"<table cellpadding=3>{rows}</table><p>Folder: {html.escape(str(self.out))}</p>")

    def _enable(self):
        have = bool(self.state)
        running = self.thread is not None and self.thread.is_alive()
        for b in (self.b_colour, self.b_tracked, self.b_clean, self.b_report, self.b_log, self.b_folder):
            b.setEnabled(have)
        self.b_approve.setEnabled(have and self.state.get("status") != "approved" and not running)
        self.b_submit.setEnabled(have and self.state.get("status") == "approved" and not running)
        self.b_start.setEnabled(not running)
        self.b_stop.setEnabled(running)

    def _open(self, key):
        if self.state and self.state.get(key):
            open_path(self.state[key])

    def _open_file(self, name):
        if self.out and (self.out / name).exists():
            open_path(self.out / name)

    # ------------------------------------------------------------------ run
    def options(self):
        o = W.default_options()
        o["doc_type"] = self.dtype.currentData()
        o["target_style"] = self.style.currentData()
        o["steps"] = {k: {"on": self.step_on[k].isChecked(),
                          "mode": "manual" if self.step_mode[k].currentIndex() == 1 else "auto"} for k, _, _ in W.STEPS}
        o["years_back"], o["max_claims"] = self.years.value(), self.maxc.value()
        o["show_deleted"], o["keep_uncited"] = self.show_del.isChecked(), self.keep_unc.isChecked()
        o["verify_refs"] = self.verify.isChecked()
        o["delete_refs"] = list(self.delete_refs)
        return o

    def start(self):
        p = self.need_project()
        if not p:
            return
        path = self.file.path()
        if not self.need(path, "Choose the manuscript version or file to revise."):
            return
        client, note = None, ""
        if self.app.cfg.get("provider") != "No AI (checks only)":
            try:
                client = self.app.make_client(confidential=bool(p["confidential"]))
            except Exception as e:  # noqa: BLE001
                note = f"AI not used ({e}). Every step that can work without AI still runs."
        opts = self.options()
        if p["confidential"] and self.app.cfg.get("confidential_skip_search", True):
            opts["steps"]["literature"]["on"] = False
            note += " Confidential project: the literature search was switched off."
        from .. import config
        remember(path, p["name"])
        self.cancel_ev.clear()
        self.show_monitor()
        out_root = Path(p["folder"]) / "workflow"
        sig = self.sig
        self.status_lbl.setText("Running... watch it in the live monitor. " + note)
        wf = W.Workflow(path, out_root, dict(self.app.cfg), client=client, options=opts, events=sig.event.emit,
                        ask=self._ask_from_thread, cancel=self.cancel_ev, db=self.app.db, project_id=p["id"],
                        prompt=config.load_prompt())
        self._wf = wf

        def work():
            try:
                out = wf.run()
                sig.event.emit({"kind": "__done__", "folder": str(out)})
            except W.Cancelled:
                sig.event.emit({"kind": "__failed__", "message": "Stopped."})
            except Exception as e:  # noqa: BLE001
                sig.event.emit({"kind": "__failed__", "message": str(e)})
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        self._enable()

    def cancel(self):
        self.cancel_ev.set()
        hold = getattr(self, "_hold", None)
        if hold:
            hold["accepted"] = []
            hold["event"].set()
        self.status_lbl.setText("Stopping after the current item...")

    def show_monitor(self):
        if self.monitor is None:
            self.monitor = MonitorWindow(self)
        self.monitor.show()
        self.monitor.raise_()

    def _event(self, ev):
        k = ev.get("kind")
        dp = getattr(self.app, "pages", {}).get("document")
        if dp is not None and hasattr(dp, "on_workflow_event"):
            try:
                dp.on_workflow_event(ev) if k != "__done__" else None
            except Exception:  # noqa: BLE001
                pass
        if k == "__done__":
            self._load(ev["folder"])
            self.thread = None
            self.status_lbl.setText("Finished. Open the colour-coded final, check it, then click 'Approve final "
                                    "version'.")
            self.app.db.audit("revision workflow", {"folder": ev["folder"]}, self.app.current_pid, self.title)
            self.app.refresh_all()
            self._enable()
            if dp is not None and hasattr(dp, "on_workflow_event"):
                try:
                    dp.on_workflow_event(ev)
                except Exception:  # noqa: BLE001
                    pass
            return
        if k == "__failed__":
            self.thread = None
            self.status_lbl.setText("The workflow stopped: " + ev["message"])
            self._enable()
            return
        if self.monitor is not None:
            self.monitor.on_event(ev)
        if k == "progress":
            self.status_lbl.setText(f"{int(100 * float(ev.get('fraction') or 0))}% - {ev.get('message', '')}")

    # manual approval: the worker thread waits here while the window is open
    def _ask_from_thread(self, step, proposals):
        hold = {"step": step, "proposals": proposals, "accepted": [], "event": threading.Event()}
        self._hold = hold
        self.sig.ask.emit(hold)
        while not hold["event"].wait(0.2):
            if self.cancel_ev.is_set():
                return []
        return hold["accepted"]

    def _ask(self, hold):
        d = ApprovalDialog(self.monitor or self, hold["step"], hold["proposals"])
        ok = d.exec()
        hold["accepted"] = d.accepted_props() if ok else []
        hold["event"].set()

    # ------------------------------------------------------------------ after the run
    def approve_final(self):
        if not self.state:
            return
        if QMessageBox.question(self, "Tobofry", "Approve this final version? It is added to the project as a new "
                                "version and becomes the base for the journal submission package.") != \
                QMessageBox.StandardButton.Yes:
            return
        self.state = W.approve(self.out, self.app.db, self.app.current_pid)
        self._load(self.out)
        self.app.refresh_all()
        self._enable()
        self.status_lbl.setText("Approved. Next: 'Prepare journal submission...'.")

    def prepare_submission(self):
        from .submission import SubmissionDialog
        if not self.state or self.state.get("status") != "approved":
            QMessageBox.information(self, "Tobofry", "Approve the final version first.")
            return
        SubmissionDialog(self.app, self.state["final"], self.out).exec()

    def choose_deletions(self):
        path = self.file.path()
        if not self.need(path, "Choose the manuscript first."):
            return
        from ..services import refman
        from .language_editor import read_paragraphs
        texts = read_paragraphs(path)
        _, idxs = refman.find_reference_list(texts)
        if not self.need(idxs, "No reference list was found in this file (it looks for a 'References' heading)."):
            return
        d = QDialog(self)
        d.setWindowTitle("References to delete")
        d.resize(900, 600)
        v = QVBoxLayout(d)
        v.addWidget(QLabel("Tick references to delete. Their citations are removed from the text and the list is "
                           "renumbered."))
        lst = QListWidget()
        refs = refman.parse(texts, idxs)
        for k, r in enumerate(refs, 1):
            it = QListWidgetItem(r.text[:220])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            key = r.number if r.number is not None else k
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setCheckState(Qt.CheckState.Checked if key in self.delete_refs else Qt.CheckState.Unchecked)
            lst.addItem(it)
        v.addWidget(lst, 1)
        b = QPushButton("Done")
        b.clicked.connect(d.accept)
        v.addWidget(b)
        if d.exec():
            self.delete_refs = [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                                if lst.item(i).checkState() == Qt.CheckState.Checked]
            self.b_del.setText(f"References to delete... ({len(self.delete_refs)} chosen)")

    def restyle(self):
        """Convert the citation style of any version at any time (tracked + colour-coded copies)."""
        p = self.need_project()
        if not p:
            return
        path = self.file.path()
        if not self.need(path, "Choose the version first."):
            return
        from PySide6.QtWidgets import QInputDialog
        names = list(S.STYLES)
        st, ok = QInputDialog.getItem(self, "Change citation style", "New style:", names, 0, False)
        if not ok or not st:
            return
        opts = W.default_options()
        opts["steps"] = {k: {"on": k == "references", "mode": "auto"} for k, _, _ in W.STEPS}
        opts["target_style"] = st
        opts["verify_refs"] = self.verify.isChecked()
        wf = W.Workflow(path, Path(p["folder"]) / "workflow", dict(self.app.cfg), options=opts)
        from .pages2 import Worker
        self._rw = Worker(self, lambda out: (self._load(out), self._enable(),
                                             self.status_lbl.setText(f"Citation style changed to {st}.")))
        self._rw.start(wf.run)
