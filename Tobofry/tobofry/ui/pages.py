"""Module pages: Home, Project Manager, Manuscript Studio, Settings & Security, and planned modules."""
from __future__ import annotations

import json
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFileSystemModel, QInputDialog, QTabWidget, QTreeView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
                               QWidget)

from .library import pick_file, pick_files
from .. import config
from ..core.extract import read_manuscript
from ..core.pipeline import Cancelled, Pipeline
from ..core.providers import PRESETS
from .modules import MODULES
from .widgets import Card, context_menu, open_path, page
from ..services.trash import trash

OUTPUT_LABELS = {
    "00_": "Draft comparison (tracked)", "01_": "Original (unchanged)", "02_": "Revised manuscript - clean",
    "03_": "Revised manuscript - tracked changes", "04_": "Change log (Excel)", "05_": "Verification and evidence report",
    "06_": "Corrected reference list", "07_": "Tables and figures review", "08_": "Unresolved issues and actions",
}


def _table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.horizontalHeader().setStretchLastSection(True)
    t.setAlternatingRowColors(False)
    return t


def _fill(t, rows, data=None):
    t.setRowCount(0)
    for i, r in enumerate(rows):
        t.insertRow(i)
        for j, v in enumerate(r):
            it = QTableWidgetItem("" if v is None else str(v))
            if data is not None and j == 0:
                it.setData(Qt.ItemDataRole.UserRole, data[i])
            t.setItem(i, j, it)
    t.resizeColumnsToContents()
    t.horizontalHeader().setStretchLastSection(True)


# ======================================================================= Home
class HomePage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        w, v = page("Home", "Your projects, open tasks and alerts at a glance. Drag a manuscript anywhere onto this "
                            "window to start a project.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w)
        cards = QHBoxLayout()
        self.c_proj, self.c_ms = Card("Projects"), Card("Manuscripts uploaded")
        self.c_rev, self.c_task = Card("Verified revisions"), Card("Open tasks")
        for c in (self.c_proj, self.c_ms, self.c_rev, self.c_task):
            cards.addWidget(c)
        v.addLayout(cards)
        actions = QHBoxLayout()
        b1 = QPushButton("New project")
        b1.setObjectName("primary")
        b1.clicked.connect(app.new_project_dialog)
        b2 = QPushButton("Revise a manuscript...")
        b2.clicked.connect(app.pick_and_add_files)
        actions.addWidget(b1)
        actions.addWidget(b2)
        actions.addStretch(1)
        v.addLayout(actions)
        grid = QGridLayout()
        g1 = QGroupBox("Recent projects")
        l1 = QVBoxLayout(g1)
        self.recent = QListWidget()
        self.recent.itemDoubleClicked.connect(lambda it: app.open_project(it.data(Qt.ItemDataRole.UserRole)))
        l1.addWidget(self.recent)
        g2 = QGroupBox("Open tasks (tick when done; right-click to edit or delete)")
        l2 = QVBoxLayout(g2)
        self.tasks = QListWidget()
        self.tasks.itemChanged.connect(self._task_changed)
        l2.addWidget(self.tasks)
        ta = QPushButton("Add task")
        ta.clicked.connect(self._add_task)
        l2.addWidget(ta)
        context_menu(self.tasks, [("Edit task...", self._edit_task), ("Delete task", self._del_task)])
        g3 = QGroupBox("Alerts (right-click to delete)")
        l3 = QVBoxLayout(g3)
        self.alerts = QListWidget()
        l3.addWidget(self.alerts)
        ca = QPushButton("Clear all alerts")
        ca.clicked.connect(lambda: (app.db.clear_notifications(), app.refresh_all()))
        l3.addWidget(ca)
        context_menu(self.alerts, [("Delete alert", self._del_alert)])
        grid.addWidget(g1, 0, 0)
        grid.addWidget(g2, 0, 1)
        grid.addWidget(g3, 1, 0, 1, 2)
        v.addLayout(grid, 1)

    def refresh(self):
        s = self.app.db.stats()
        self.c_proj.set(s["projects"])
        self.c_ms.set(s["manuscripts"])
        self.c_rev.set(s["revisions"])
        self.c_task.set(s["open_tasks"])
        self.recent.clear()
        for p in self.app.db.list_projects():
            it = QListWidgetItem(f"{p['name']}    — {p['field'] or 'field not set'} · updated {p['updated'][:16]}")
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.recent.addItem(it)
        self.tasks.blockSignals(True)
        self.tasks.clear()
        for t in self.app.db.list_tasks(status="open"):
            it = QListWidgetItem(f"{t['title']}   [{t['project'] or ''}]")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, t["id"])
            self.tasks.addItem(it)
        self.tasks.blockSignals(False)
        self.alerts.clear()
        for n in self.app.db.list_notifications():
            it = QListWidgetItem(f"{n['created'][:16]}   {n['text']}")
            it.setData(Qt.ItemDataRole.UserRole, n["id"])
            self.alerts.addItem(it)

    def _add_task(self):
        if not self.app.current_pid:
            QMessageBox.information(self, "Tobofry", "Open a project first.")
            return
        t, ok = QInputDialog.getText(self, "New task", "Task:")
        if ok and t.strip():
            self.app.db.add_task(self.app.current_pid, t.strip(), "manual")
            self.app.refresh_all()

    def _edit_task(self):
        it = self.tasks.currentItem()
        if it:
            old = it.text().rsplit("   [", 1)[0]
            t, ok = QInputDialog.getText(self, "Edit task", "Task:", text=old)
            if ok and t.strip():
                self.app.db.update_task(it.data(Qt.ItemDataRole.UserRole), t.strip())
                self.app.refresh_all()

    def _del_task(self):
        it = self.tasks.currentItem()
        if it:
            self.app.db.delete_task(it.data(Qt.ItemDataRole.UserRole))
            self.app.refresh_all()

    def _del_alert(self):
        it = self.alerts.currentItem()
        if it:
            self.app.db.delete_notification(it.data(Qt.ItemDataRole.UserRole))
            self.app.refresh_all()

    def _task_changed(self, it):
        if it.checkState() == Qt.CheckState.Checked:
            self.app.db.set_task_status(it.data(Qt.ItemDataRole.UserRole), "done")
            self.app.refresh_all()


# ======================================================================= Projects
class ProjectsPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        w, v = page("Project Manager", "Each project keeps its own folder, upload history (originals are stored "
                                       "read-only) and revision runs.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w)
        split = QSplitter(Qt.Orientation.Horizontal)
        v.addWidget(split, 1)
        # left: search + list
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search projects by name, topic or field...")
        self.search.textChanged.connect(self.refresh)
        lv.addWidget(self.search)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda it: app.open_project(it.data(Qt.ItemDataRole.UserRole)))
        lv.addWidget(self.list, 1)
        row = QHBoxLayout()
        b = QPushButton("New project")
        b.setObjectName("primary")
        b.clicked.connect(app.new_project_dialog)
        b2 = QPushButton("Open in tab")
        b2.clicked.connect(lambda: self.pid and app.open_project(self.pid))
        row.addWidget(b)
        row.addWidget(b2)
        lv.addLayout(row)
        split.addWidget(left)
        # right: details
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 0, 0, 0)
        form = QFormLayout()
        self.f_name, self.f_topic, self.f_field = QLineEdit(), QLineEdit(), QLineEdit()
        self.f_desc = QPlainTextEdit()
        self.f_desc.setFixedHeight(54)
        self.f_conf = QCheckBox("Confidential: use a local AI model only (Ollama / LM Studio)")
        form.addRow("Name", self.f_name)
        form.addRow("Topic", self.f_topic)
        form.addRow("Field", self.f_field)
        form.addRow("Description / objectives", self.f_desc)
        form.addRow("", self.f_conf)
        rv.addLayout(form)
        brow = QHBoxLayout()
        bs = QPushButton("Save details")
        bs.clicked.connect(self._save)
        bu = QPushButton("Upload manuscript...")
        bu.clicked.connect(self._upload)
        bf = QPushButton("Open project folder")
        bf.clicked.connect(lambda: self.pid and open_path(self.app.db.get_project(self.pid)["folder"]))
        bd = QPushButton("Delete project")
        bd.clicked.connect(self._del_project)
        for x in (bs, bu, bf, bd):
            brow.addWidget(x)
        brow.addStretch(1)
        rv.addLayout(brow)
        inner = QSplitter(Qt.Orientation.Horizontal)
        col = QTabWidget()
        up = QGroupBox("Manuscript versions (select to preview)")
        ul = QVBoxLayout(up)
        self.uploads = _table(["Version", "File", "Uploaded", "Body words", "Total words", "SHA-256"])
        self.uploads.itemSelectionChanged.connect(self._preview)
        ul.addWidget(self.uploads)
        col.addTab(up, "Manuscript versions")
        rg = QGroupBox("Revision runs (double-click to open)")
        rl = QVBoxLayout(rg)
        self.runs = _table(["Run", "File", "Started", "Status", "Model", "Open items"])
        self.runs.itemDoubleClicked.connect(self._open_run)
        rl.addWidget(self.runs)
        col.addTab(rg, "Revision runs")
        fg = QWidget()
        fl = QVBoxLayout(fg)
        self.fs = QFileSystemModel()
        self.tree = QTreeView()
        self.tree.setModel(self.fs)
        self.tree.setColumnWidth(0, 300)
        self.tree.doubleClicked.connect(lambda ix: open_path(self.fs.filePath(ix)))
        fl.addWidget(QLabel("Every file in the project (double-click to open; right-click to rename or delete):"))
        fl.addWidget(self.tree)
        col.addTab(fg, "All project files")
        inner.addWidget(col)
        context_menu(self.uploads, [("Open file", self._open_upload), ("Show in folder", self._upload_folder), None,
                                    ("Delete this version", self._del_upload)])
        context_menu(self.runs, [("Open output folder", lambda: self._open_run(self.runs.currentItem())), None,
                                 ("Delete this run", self._del_run)])
        context_menu(self.tree, [("Open", lambda: self._file_op("open")), ("Rename...", lambda: self._file_op("rename")),
                                 ("New folder...", lambda: self._file_op("mkdir")), None,
                                 ("Delete (to Recycle Bin)", lambda: self._file_op("delete"))])
        pv = QGroupBox("Document preview")
        pl = QVBoxLayout(pv)
        self.preview = QTextBrowser()
        pl.addWidget(self.preview)
        inner.addWidget(pv)
        inner.setSizes([520, 420])
        rv.addWidget(inner, 1)
        split.addWidget(right)
        split.setSizes([300, 800])
        self.pid = None

    def refresh(self):
        keep = self.pid or self.app.current_pid
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.app.db.list_projects(self.search.text().strip()):
            it = QListWidgetItem(("\U0001F512 " if p["confidential"] else "") + p["name"])
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.list.addItem(it)
            if p["id"] == keep:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        cur = self.list.currentItem()
        if cur is None and self.list.count():
            self.list.setCurrentRow(0)
            cur = self.list.currentItem()
        self._show(cur)

    def _show(self, it, _prev=None):
        self.pid = it.data(Qt.ItemDataRole.UserRole) if it else None
        p = self.app.db.get_project(self.pid) if self.pid else None
        self.f_name.setText(p["name"] if p else "")
        self.f_topic.setText(p["topic"] if p else "")
        self.f_field.setText(p["field"] if p else "")
        self.f_desc.setPlainText(p["description"] if p else "")
        self.f_conf.setChecked(bool(p and p["confidential"]))
        ups = self.app.db.list_uploads(self.pid) if p else []
        _fill(self.uploads, [[f"v{u['version']}", u["filename"], u["uploaded"][:16], u["words_body"], u["words_total"],
                              u["sha256"][:16] + "..."] for u in ups], [u["id"] for u in ups])
        runs = self.app.db.list_runs(self.pid) if p else []
        rows = []
        for r in runs:
            s = json.loads(r["summary"] or "{}")
            rows.append([r["id"], r["filename"], (r["started"] or "")[:16], r["status"], r["model"], s.get("open_items", "")])
        _fill(self.runs, rows, [r["out_dir"] for r in runs])
        self.preview.clear()
        if p:
            root = self.fs.setRootPath(p["folder"])
            self.tree.setRootIndex(root)
        if ups:
            self.uploads.selectRow(0)

    def _save(self):
        if not self.pid:
            return
        self.app.db.update_project(self.pid, name=self.f_name.text().strip() or "Untitled",
                                   topic=self.f_topic.text().strip(), field=self.f_field.text().strip(),
                                   description=self.f_desc.toPlainText().strip(),
                                   confidential=int(self.f_conf.isChecked()))
        self.app.refresh_all()
        self.app.status("Project details saved.")

    def _upload(self):
        if not self.pid:
            QMessageBox.information(self, "Tobofry", "Create or select a project first.")
            return
        files, _ = pick_files(self, "Upload manuscript", "", "Manuscripts (*.docx *.pdf *.txt *.md)")
        if files:
            if self.app.current_pid != self.pid:
                self.app.open_project(self.pid, switch=False)
            self.app.add_files(files)

    def _preview(self):
        rows = self.uploads.selectionModel().selectedRows()
        if not rows:
            return
        uid = self.uploads.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        u = self.app.db.get_upload(uid)
        try:
            ms = read_manuscript(u["stored_path"])
            html = [f"<p style='color:gray'>{len(ms.paras)} paragraphs · {len(ms.tables)} tables · "
                    f"{len(ms.captions)} figure/table captions · sections detected: "
                    f"{', '.join(sorted({p.section for p in ms.paras}))}</p>"]
            for p in ms.paras:
                t = (p.text or "").replace("&", "&amp;").replace("<", "&lt;")
                if not t.strip():
                    continue
                html.append(f"<h3>{t}</h3>" if p.is_heading else f"<p>{t}</p>")
            self.preview.setHtml("".join(html))
        except Exception as e:
            self.preview.setPlainText(f"Preview not available: {e}")

    def _sel_id(self, table):
        r = table.currentRow()
        return table.item(r, 0).data(Qt.ItemDataRole.UserRole) if r >= 0 and table.item(r, 0) else None

    def _confirm(self, text):
        return (not self.app.cfg.get("confirm_deletes", True) or
                QMessageBox.question(self, "Tobofry", text) == QMessageBox.StandardButton.Yes)

    def _open_upload(self):
        uid = self._sel_id(self.uploads)
        if uid:
            open_path(self.app.db.get_upload(uid)["stored_path"])

    def _upload_folder(self):
        uid = self._sel_id(self.uploads)
        if uid:
            open_path(Path(self.app.db.get_upload(uid)["stored_path"]).parent)

    def _del_upload(self):
        uid = self._sel_id(self.uploads)
        if not uid:
            QMessageBox.information(self, "Tobofry", "Click a version in the list first.")
            return
        self.app.delete_version(uid, ask=self.app.cfg.get("confirm_deletes", True))

    def _del_run(self):
        out = self._sel_id(self.runs)
        row = self.runs.currentRow()
        if row < 0 or not self._confirm("Delete this revision run and its output folder (to the Recycle Bin)?"):
            return
        rid = int(self.runs.item(row, 0).text())
        if out and Path(out).exists():
            trash(out)
        self.app.db.delete_run(rid)
        self.app.refresh_all()

    def _del_project(self):
        if not self.pid:
            return
        p = self.app.db.get_project(self.pid)
        if QMessageBox.question(self, "Tobofry", f"Delete the project '{p['name']}'? Its folder goes to the "
                                                 "Recycle Bin, so files can still be restored from there.") \
                != QMessageBox.StandardButton.Yes:
            return
        trash(p["folder"])
        self.app.db.delete_project(self.pid)
        self.app.close_project_tab(self.pid)
        self.pid = None
        self.app.refresh_all()

    def _file_op(self, op):
        ix = self.tree.currentIndex()
        path = Path(self.fs.filePath(ix)) if ix.isValid() else None
        if op == "open" and path:
            open_path(path)
        elif op == "rename" and path:
            name, ok = QInputDialog.getText(self, "Rename", "New name:", text=path.name)
            if ok and name.strip() and name != path.name:
                path.rename(path.with_name(name.strip()))
        elif op == "mkdir":
            base = path if path and path.is_dir() else (path.parent if path else
                                                       Path(self.app.db.get_project(self.pid)["folder"]))
            name, ok = QInputDialog.getText(self, "New folder", "Folder name:")
            if ok and name.strip():
                (base / name.strip()).mkdir(exist_ok=True)
        elif op == "delete" and path and self._confirm(f"Move '{path.name}' to the Recycle Bin?"):
            trash(path)

    def _open_run(self, it):
        out = self.runs.item(it.row(), 0).data(Qt.ItemDataRole.UserRole)
        if out and Path(out).exists():
            open_path(out)


# ======================================================================= Manuscript Studio
class _Signals(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    done = Signal(str, dict)
    failed = Signal(str)
    cancelled = Signal()


class StudioPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        w, v = page("Manuscript Studio", "Verified revision: clean and native Word tracked-changes manuscript, change "
                                         "log, evidence report, corrected references, figure/table review and "
                                         "unresolved issues. Uses the prompt in Settings & Security.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w)
        top = QGroupBox("Manuscript")
        tf = QFormLayout(top)
        self.proj_label = QLabel("-")
        self.upload_cb = QComboBox()
        self.upload_cb.currentIndexChanged.connect(self._update_wordcount)
        add = QPushButton("Add manuscript...")
        add.clicked.connect(self._add)
        r = QHBoxLayout()
        r.addWidget(self.upload_cb, 1)
        r.addWidget(add)
        self.limit = QSpinBox()
        self.limit.setRange(0, 100000)
        self.limit.setSingleStep(500)
        self.limit.setSpecialValueText("no limit")
        self.limit.valueChanged.connect(self._update_wordcount)
        self.wc = QLabel("")
        lr = QHBoxLayout()
        lr.addWidget(self.limit)
        lr.addWidget(self.wc, 1)
        tf.addRow("Project", self.proj_label)
        tf.addRow("Version to revise", r)
        tf.addRow("Journal word limit", lr)
        v.addWidget(top)
        opt = QGroupBox("Options")
        ofv = QVBoxLayout(opt)
        of = QHBoxLayout()
        of2 = QHBoxLayout()
        ofv.addLayout(of)
        ofv.addLayout(of2)
        cfg = app.cfg
        self.o_verify = QCheckBox("Verify references online")
        self.o_verify.setToolTip("Check every reference against Crossref and OpenAlex, including retractions")
        self.o_verify.setChecked(cfg["verify_references"])
        self.o_recent = QCheckBox("Add recent literature from")
        self.o_recent.setChecked(cfg["search_recent"])
        self.o_from, self.o_to = QSpinBox(), QSpinBox()
        for s, val in ((self.o_from, cfg["recent_from_year"]), (self.o_to, cfg["recent_to_year"])):
            s.setRange(1990, 2100)
            s.setValue(val)
        self.o_prev = QComboBox()
        self.o_prev.addItem("New revision (no previous run)", None)
        for x in (self.o_verify, self.o_recent, self.o_from, QLabel("to"), self.o_to):
            of.addWidget(x)
        of.addStretch(1)
        of2.addWidget(QLabel("Compare with:"))
        of2.addWidget(self.o_prev, 1)
        self.o_prev.setMinimumContentsLength(20)
        self.o_prev.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.upload_cb.setMinimumContentsLength(20)
        self.upload_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        v.addWidget(opt)
        run = QHBoxLayout()
        self.b_start = QPushButton("Start verified revision")
        self.b_start.setObjectName("primary")
        self.b_start.clicked.connect(self.start)
        self.b_cancel = QPushButton("Cancel")
        self.b_cancel.setEnabled(False)
        self.b_cancel.clicked.connect(self.cancel)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.stage = QLabel("Ready")
        run.addWidget(self.b_start)
        run.addWidget(self.b_cancel)
        run.addWidget(self.bar, 1)
        run.addWidget(self.stage)
        v.addLayout(run)
        split = QSplitter(Qt.Orientation.Horizontal)
        lg = QGroupBox("Activity log")
        ll = QVBoxLayout(lg)
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        ll.addWidget(self.logbox)
        rg = QGroupBox("Results (double-click to open)")
        rl = QVBoxLayout(rg)
        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        rl.addWidget(self.results)
        bo = QPushButton("Open output folder")
        bo.clicked.connect(lambda: self.out_dir and open_path(self.out_dir))
        rl.addWidget(bo)
        split.addWidget(lg)
        split.addWidget(rg)
        split.setSizes([600, 420])
        v.addWidget(split, 1)
        self.sig = _Signals()
        self.sig.log.connect(self._log)
        self.sig.progress.connect(self._progress)
        self.sig.done.connect(self._done)
        self.sig.failed.connect(self._failed)
        self.sig.cancelled.connect(self._cancelled)
        self.cancel_ev = threading.Event()
        self.worker = None
        self.out_dir = None
        self.run_id = None

    # ---------------------------------------------------------------
    def refresh(self, select_upload=None):
        pid = self.app.current_pid
        p = self.app.db.get_project(pid) if pid else None
        self.proj_label.setText((p["name"] + ("   (confidential: local AI only)" if p["confidential"] else ""))
                                if p else "No project open - create one or drop a manuscript on the window")
        self.upload_cb.blockSignals(True)
        self.upload_cb.clear()
        for u in (self.app.db.list_uploads(pid) if p else []):
            self.upload_cb.addItem(f"v{u['version']}  {u['filename']}  ({u['uploaded'][:16]})", u["id"])
        if select_upload is not None:
            i = self.upload_cb.findData(select_upload)
            if i >= 0:
                self.upload_cb.setCurrentIndex(i)
        self.upload_cb.blockSignals(False)
        self.o_prev.clear()
        self.o_prev.addItem("New revision (no previous run)", None)
        for r in (self.app.db.list_runs(pid) if p else []):
            if r["status"] == "finished" and r["out_dir"] and (Path(r["out_dir"]) / "run.json").exists():
                self.o_prev.addItem(f"Re-revise: compare with run {r['id']} of {r['filename']} ({r['started'][:16]})",
                                    r["out_dir"])
        self._update_wordcount()

    def _update_wordcount(self):
        uid = self.upload_cb.currentData()
        u = self.app.db.get_upload(uid) if uid else None
        if not u or u["words_body"] is None:
            self.wc.setText("")
            return
        lim = self.limit.value()
        txt = f"Main text: {u['words_body']:,} words (total incl. references: {u['words_total']:,})"
        if lim:
            over = u["words_body"] - lim
            txt += f"  —  {'OVER by ' + format(over, ',') if over > 0 else 'within limit'}"
            self.wc.setStyleSheet("color:#c0392b; font-weight:600" if over > 0 else "color:#2e7d32")
        else:
            self.wc.setStyleSheet("")
        self.wc.setText(txt)

    def _add(self):
        files, _ = pick_files(self, "Add manuscript", "", "Manuscripts (*.docx *.pdf *.txt *.md)")
        if files:
            self.app.add_files(files)

    def _log(self, m):
        self.logbox.appendPlainText(str(m).rstrip())

    def _progress(self, f, m):
        self.bar.setValue(int(f * 1000))
        if m:
            self.stage.setText(m)

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        pid = self.app.current_pid
        uid = self.upload_cb.currentData()
        if not pid or not uid:
            QMessageBox.information(self, "Tobofry", "Open a project and add a manuscript first.")
            return
        proj = self.app.db.get_project(pid)
        try:
            client = self.app.make_client(confidential=bool(proj["confidential"]))
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", str(e))
            self.app.goto("settings")
            return
        u = self.app.db.get_upload(uid)
        cfg = dict(self.app.cfg)
        cfg.update(reference_style=proj.get("ref_style") or "",
                   verify_references=self.o_verify.isChecked(), search_recent=self.o_recent.isChecked(),
                   recent_from_year=self.o_from.value(), recent_to_year=self.o_to.value())
        self.logbox.clear()
        if proj["confidential"] and cfg["search_recent"] and cfg.get("confidential_skip_search", True):
            cfg["search_recent"] = False  # search terms would reveal the unpublished topic
            self._log("Confidential project: recent-literature search skipped (reference checks still run).")
        prev = self.o_prev.currentData()
        prompt = config.load_prompt()
        out_root = Path(proj["folder"]) / "runs"
        self.run_id = self.app.db.start_run(pid, uid, "re-revision" if prev else "revision", client.describe())
        self.results.clear()
        self.cancel_ev.clear()
        self.b_start.setEnabled(False)
        self.b_cancel.setEnabled(True)
        self._log(f"Revising {u['filename']} (v{u['version']}) with {client.describe()}")
        sig = self.sig

        def work():
            try:
                pipe = Pipeline(client, prompt, cfg, log=sig.log.emit,
                                progress=lambda f, m="": sig.progress.emit(float(f), m or ""), cancel=self.cancel_ev,
                                offline=getattr(self.app, "offline", False) or __import__(
                                    "tobofry.services.net", fromlist=["x"]).is_offline())
                out = pipe.run(u["stored_path"], out_root, previous_run=prev)
                run = json.loads((Path(out) / "run.json").read_text(encoding="utf-8"))
                summary = {"open_items": len(run.get("unresolved", [])),
                           "edits": sum(1 for r in run.get("changelog", []) if r.get("status") == "Applied"),
                           "field": run.get("analysis", {}).get("field", ""),
                           "type": run.get("analysis", {}).get("manuscript_type", "")}
                sig.done.emit(str(out), summary)
            except Cancelled:
                sig.cancelled.emit()
            except Exception as e:
                sig.log.emit(traceback.format_exc())
                sig.failed.emit(str(e))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def cancel(self):
        self.cancel_ev.set()
        self._log("Cancelling after the current step...")

    def _finish_ui(self):
        self.b_start.setEnabled(True)
        self.b_cancel.setEnabled(False)

    def _done(self, out, summary):
        self._finish_ui()
        self.out_dir = out
        db, pid = self.app.db, self.app.current_pid
        db.finish_run(self.run_id, "finished", out, summary)
        p = db.get_project(pid)
        if summary.get("field") and not p["field"]:
            db.update_project(pid, field=summary["field"], manuscript_type=summary.get("type", ""))
        if summary["open_items"]:
            db.add_task(pid, f"Review {summary['open_items']} open items from revision run {self.run_id}",
                        "Manuscript Studio")
        db.add_task(pid, f"Review and accept/reject {summary['edits']} tracked changes (run {self.run_id})",
                    "Manuscript Studio")
        self.app.notify(f"Revision finished for '{p['name']}': {summary['edits']} edits, "
                        f"{summary['open_items']} open items.", "success", pid)
        for f in sorted(Path(out).iterdir()):
            if f.name.startswith("run.json"):
                continue
            label = next((v for k, v in OUTPUT_LABELS.items() if f.name.startswith(k)), f.name)
            it = QListWidgetItem(label)
            it.setToolTip(f.name)
            it.setData(Qt.ItemDataRole.UserRole, str(f))
            self.results.addItem(it)
        self.stage.setText("Finished")
        self.app.refresh_all()

    def _failed(self, msg):
        self._finish_ui()
        self.app.db.finish_run(self.run_id, "failed", "", {"error": msg[:300]})
        self.app.notify(f"Revision failed: {msg[:120]}", "error", self.app.current_pid)
        self.stage.setText("Error")
        QMessageBox.warning(self, "Tobofry", f"The revision stopped:\n{msg}")

    def _cancelled(self):
        self._finish_ui()
        self.app.db.finish_run(self.run_id, "cancelled")
        self.stage.setText("Cancelled")


# ======================================================================= Settings
class SettingsPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        w, v = page("Settings & Security", "AI engine, literature lookups, appearance, updates, revision prompt and "
                                           "the audit log of every action Tobofry has taken.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w)
        cfg = app.cfg
        split = QSplitter(Qt.Orientation.Horizontal)
        v.addWidget(split, 1)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        ai = QGroupBox("AI engine")
        af = QFormLayout(ai)
        self.provider = QComboBox()
        self.provider.addItems(list(PRESETS))
        self.provider.setCurrentText(cfg["provider"])
        self.provider.currentTextChanged.connect(self._provider_changed)
        self.base, self.model = QLineEdit(cfg["base_url"]), QLineEdit(cfg["model"])
        self.key = QLineEdit(config.get_api_key(cfg, cfg["provider"]))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.temp = QDoubleSpinBox()
        self.temp.setRange(0, 1)
        self.temp.setSingleStep(0.1)
        self.temp.setValue(cfg["temperature"])
        af.addRow("Provider", self.provider)
        af.addRow("API base URL", self.base)
        af.addRow("Model", self.model)
        af.addRow("API key", self.key)
        af.addRow("Temperature", self.temp)
        self.pace = QDoubleSpinBox()
        self.pace.setRange(-1, 120)
        self.pace.setSingleStep(1)
        self.pace.setDecimals(1)
        self.pace.setSpecialValueText("Auto")
        self.pace.setSuffix(" s")
        self.pace.setValue(float(cfg.get("ai_min_interval", -1)))
        self.pace.setToolTip("Free AI plans allow only a few requests per minute. Auto: Gemini 4.5 s (6.5 s for 'pro' "
                             "models), OpenRouter free models 4 s, Groq 2.5 s, others no pause. If you see HTTP 429, "
                             "set a longer pause.")
        af.addRow("Pause between AI requests", self.pace)
        lm = QPushButton("List models")
        lm.setToolTip("Ask the provider which models your key can use, and pick one")
        lm.clicked.connect(self._list_models)
        af.addRow("", lm)
        tb = QPushButton("Test connection")
        tb.clicked.connect(self._test)
        af.addRow("", tb)
        lv.addWidget(ai)
        from .grammarpacks import GrammarPacks
        self.gpacks = GrammarPacks(self.app)
        lv.addWidget(self.gpacks)
        from .voicebox import VoiceBox
        self.voicebox = VoiceBox(self.app)
        lv.addWidget(self.voicebox)
        lit = QGroupBox("Literature and safety")
        lf = QFormLayout(lit)
        self.email = QLineEdit(cfg["contact_email"])
        self.maxrefs = QSpinBox()
        self.maxrefs.setRange(0, 100000)
        self.maxrefs.setSpecialValueText("no limit")
        self.maxrefs.setValue(int(cfg.get("max_new_refs") or 0))
        self.ctx = QSpinBox()
        self.ctx.setRange(0, 10_000_000)
        self.ctx.setSingleStep(10000)
        self.ctx.setSpecialValueText("no limit")
        self.ctx.setValue(int(cfg.get("context_chars") or 0))
        self.protect = QCheckBox("Protect EndNote/Zotero/Mendeley fields")
        self.protect.setToolTip("Paragraphs containing reference-manager fields get suggestions as comments instead of rewrites")
        self.protect.setChecked(cfg["protect_field_paragraphs"])
        lf.addRow("Your e-mail", self.email)
        lf.addRow("Max. new references", self.maxrefs)
        lf.addRow("AI text limit (characters)", self.ctx)
        lf.addRow("", self.protect)
        lv.addWidget(lit)
        app_g = QGroupBox("Appearance, storage and updates")
        gf = QFormLayout(app_g)
        self.theme = QComboBox()
        self.theme.addItems(["light", "dark"])
        self.theme.setCurrentText(cfg["theme"])
        self.theme.currentTextChanged.connect(app.apply_theme)
        self.root = QLineEdit(cfg["projects_root"])
        self.repo = QLineEdit(cfg["update_repo"])
        self.auto = QCheckBox("Check for updates at start-up")
        self.auto.setChecked(cfg["auto_check_updates"])
        self.wmode = QComboBox()
        self.wmode.addItems(["auto", "normal", "maximized", "fullscreen"])
        self.wmode.setCurrentText(cfg.get("window_mode", "auto"))
        self.scale_sp = QSpinBox()
        self.scale_sp.setRange(70, 200)
        self.scale_sp.setSingleStep(10)
        self.scale_sp.setSuffix(" %")
        self.scale_sp.setValue(int(cfg.get("ui_scale", 100)))
        self.scale_sp.valueChanged.connect(lambda v: app.set_scale(v / 100))
        self.accent = QComboBox()
        from .theme import ACCENTS
        self.accent.addItems(list(ACCENTS))
        self.accent.setCurrentText(cfg.get("accent", "Blue"))
        self.accent.currentTextChanged.connect(lambda a: (app.cfg.__setitem__("accent", a),
                                                          app.apply_theme(app.cfg.get("theme", "light"), save=True)))
        gf.addRow("Theme", self.theme)
        gf.addRow("App scale (zoom)", self.scale_sp)
        gf.addRow("Colour theme", self.accent)
        gf.addRow("Start window as", self.wmode)
        gf.addRow("Projects folder*", self.root)
        gf.addRow("Update repository", self.repo)
        gf.addRow("", self.auto)
        lv.addWidget(app_g)
        opt = QGroupBox("Optional checks and confirmations (switch off any you don't want)")
        ol = QVBoxLayout(opt)
        self.flags = {}
        for k, label in (("protect_results_numbers", "Block AI changes to numbers in Results"),
                         ("check_unverified_dois", "Block DOIs the app could not look up"),
                         ("check_new_citations", "Block new citation numbers the AI invents"),
                         ("confidential_skip_search", "Skip literature search for confidential projects"),
                         ("confirm_external_search", "Ask before searching outside for confidential projects"),
                         ("confirm_scripts", "Ask before running R/Python scripts"),
                         ("confirm_deletes", "Ask before deleting anything")):
            cb = QCheckBox(label)
            cb.setChecked(cfg.get(k, True))
            self.flags[k] = cb
            ol.addWidget(cb)
        note = QLabel("A switched-off check still records a warning in the change log and unresolved issues.")
        note.setWordWrap(True)
        note.setObjectName("pageSub")
        ol.addWidget(note)
        lv.addWidget(opt)
        ng = QGroupBox("Internet connection")
        nf = QFormLayout(ng)
        self.netmode = QComboBox()
        self.netmode.addItems(["Automatic", "Work offline"])
        self.netmode.setCurrentText(cfg.get("network_mode", "Automatic"))
        self.proxymode = QComboBox()
        self.proxymode.addItems(["System proxy", "No proxy", "Manual proxy"])
        self.proxymode.setCurrentText(cfg.get("proxy_mode", "System proxy"))
        self.proxyurl = QLineEdit(cfg.get("proxy_url", ""))
        self.proxyurl.setPlaceholderText("http://user:password@proxy.university.ac.in:8080")
        self.certs = QCheckBox("Use the Windows certificate store (institutional networks)")
        self.certs.setChecked(cfg.get("use_windows_certificates", True))
        self.bnet = QPushButton("Test internet connection")
        self.bnet.clicked.connect(self._test_net)
        nf.addRow("Mode", self.netmode)
        nf.addRow("Proxy", self.proxymode)
        nf.addRow("Proxy address", self.proxyurl)
        nf.addRow("", self.certs)
        nf.addRow("", self.bnet)
        from ..services import http as _wh
        n, size = _wh.cache_size()
        self.cache_lbl = QLabel(f"{n} saved look-ups ({size / 1e6:.1f} MB) - reused automatically when offline")
        bclr = QPushButton("Clear offline cache")
        bclr.clicked.connect(self._clear_cache)
        nf.addRow("Offline cache", self.cache_lbl)
        nf.addRow("", bclr)
        lv.addWidget(ng)
        sb = QPushButton("Save settings")
        sb.setObjectName("primary")
        sb.clicked.connect(self.save)
        lv.addWidget(sb)
        lv.addStretch(1)
        split.addWidget(left)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 0, 0, 0)
        pg = QGroupBox("Revision prompt (used by Manuscript Studio)")
        pl = QVBoxLayout(pg)
        self.prompt = QPlainTextEdit(config.load_prompt())
        pl.addWidget(self.prompt)
        pr = QHBoxLayout()
        ps = QPushButton("Save prompt")
        ps.clicked.connect(self._save_prompt)
        pd = QPushButton("Reset to default")
        pd.clicked.connect(lambda: self.prompt.setPlainText(config.default_prompt()))
        plf = QPushButton("Load from file...")
        plf.clicked.connect(self._load_prompt)
        for b in (ps, pd, plf):
            pr.addWidget(b)
        pr.addStretch(1)
        pl.addLayout(pr)
        rv.addWidget(pg, 3)
        ag = QGroupBox("Audit log (every action Tobofry took)")
        al = QVBoxLayout(ag)
        self.audit = _table(["Time", "Project", "Module", "Action", "Detail"])
        al.addWidget(self.audit)
        rv.addWidget(ag, 2)
        split.addWidget(right)
        split.setSizes([460, 640])

    def refresh(self):
        rows = [[a["ts"], a["project"] or "", a["module"], a["action"], (a["detail"] or "")[:160]]
                for a in self.app.db.list_audit()]
        _fill(self.audit, rows)

    def _provider_changed(self, name):
        pr = PRESETS[name]
        self.base.setText(pr["base_url"])
        self.model.setText(pr["model"])
        self.key.setText(config.get_api_key(self.app.cfg, name))

    def collect(self):
        c = self.app.cfg
        c.update(provider=self.provider.currentText(), base_url=self.base.text().strip(), model=self.model.text().strip(),
                 temperature=self.temp.value(), ai_min_interval=self.pace.value(),
                 contact_email=self.email.text().strip(), max_new_refs=self.maxrefs.value(),
                 context_chars=self.ctx.value(),
                 protect_field_paragraphs=self.protect.isChecked(), theme=self.theme.currentText(),
                 projects_root=self.root.text().strip() or c["projects_root"], update_repo=self.repo.text().strip(),
                 auto_check_updates=self.auto.isChecked(), window_mode=self.wmode.currentText(),
                 network_mode=self.netmode.currentText(), proxy_mode=self.proxymode.currentText(),
                 proxy_url=self.proxyurl.text().strip(), use_windows_certificates=self.certs.isChecked(),
                 **{k: cb.isChecked() for k, cb in self.flags.items()})
        return c

    def save(self):
        c = self.collect()
        where = config.set_api_key(c, c["provider"], self.key.text().strip())
        config.save_config(c)
        from .. import core as _core
        from ..services import net
        _core.CONTEXT_CHARS = int(c.get("context_chars") or 0) or None
        net.apply_settings(c)
        self.app.check_net()
        self.app.db.audit("settings saved", {"provider": c["provider"], "model": c["model"], "key_store": where},
                          module="Settings & Security")
        self.app.status(f"Settings saved (API key in {where}).")
        self.app.refresh_all()

    def _test(self):
        self.collect()
        try:
            client = self.app.make_client(key=self.key.text().strip())
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", str(e))
            return
        def ok(r):
            if QMessageBox.question(self, "Tobofry", f"Connection OK. {client.describe()} replied: {r[:80]}\n\n"
                                    "Save these settings now so Tobofry uses this provider next time?") == \
                    QMessageBox.StandardButton.Yes:
                self.save()
        self._bg(lambda: client.test(), ok, "Testing the AI provider...")

    def _list_models(self):
        from PySide6.QtWidgets import QInputDialog
        from ..core.providers import list_models
        prov, base, key = self.provider.currentText(), self.base.text().strip(), self.key.text().strip()
        if PRESETS.get(prov, {}).get("type") == "none":
            QMessageBox.information(self, "Tobofry", "'No AI' does not use a model.")
            return
        if PRESETS.get(prov, {}).get("key", True) and not key:
            QMessageBox.information(self, "Tobofry", "Paste the API key first.")
            return

        def pick(names):
            if not names:
                QMessageBox.information(self, "Tobofry", "The provider returned no models. Type the model name from "
                                                         "the provider's documentation.")
                return
            cur = self.model.text().strip()
            m, ok = QInputDialog.getItem(self, "Choose a model", f"Models available to your {prov} key:", names,
                                         names.index(cur) if cur in names else 0, False)
            if ok and m:
                self.model.setText(m)
                self.app.status(f"Model set to {m} - click Save settings to keep it.")
        self._bg(lambda: list_models(prov, base, key), pick, "Asking the provider for its models...")

    def _test_net(self):
        from ..services import net
        self.collect()
        net.apply_settings(self.app.cfg)
        try:
            client = self.app.make_client(key=self.key.text().strip())
        except Exception:
            client = None

        def show(rows):
            ok = sum(1 for _, good, _ in rows if good)
            txt = "\n".join(f"{'OK  ' if good else 'FAIL'}  {name}: {detail}" for name, good, detail in rows)
            QMessageBox.information(self, "Internet connection test", f"{ok} of {len(rows)} services reachable.\n\n{txt}")
            self.app.check_net()
        self._bg(lambda: net.full_test(client), show, "Testing the internet connection...")

    def _clear_cache(self):
        from ..services import http as _wh
        if QMessageBox.question(self, "Tobofry", "Delete all saved web look-ups? Offline searches will need the "
                                                 "internet again.") != QMessageBox.StandardButton.Yes:
            return
        _wh.clear_cache()
        self.cache_lbl.setText("0 saved look-ups (0.0 MB)")
        self.app.status("Offline cache cleared.")

    def _bg(self, fn, done, msg):
        """Run fn in the background with a busy cursor; never freezes the window."""
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        from .pages2 import Worker
        if not hasattr(self, "_workers"):
            self._workers = []
        w = Worker(self, done)
        self._workers.append(w)
        self.app.status(msg)
        w.start(fn)
        _ = (QCursor, QApplication)

    def _save_prompt(self):
        b = config.save_prompt(self.prompt.toPlainText().rstrip() + "\n")
        self.app.db.audit("prompt saved", {"backup": b.name if b else ""}, module="Settings & Security")
        self.app.status("Prompt saved" + (f"; previous version kept as {b.name}" if b else "."))

    def _load_prompt(self):
        f, _ = pick_file(self, "Load prompt", "", "Text (*.txt *.md)")
        if f:
            self.prompt.setPlainText(Path(f).read_text(encoding="utf-8", errors="replace"))
