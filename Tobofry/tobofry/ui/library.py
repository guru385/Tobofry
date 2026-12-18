"""File library: every file you open, upload or create is remembered (newest first), so choosing a file anywhere in
Tobofry is one click. pick_file()/pick_files() replace the plain Windows file dialog everywhere: they show your
recent files and project files with search and type filters, and a Browse button for anything else."""
from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import os
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import config

MAX = 800
KINDS = {"Manuscripts": ("*.docx", "*.doc", "*.pdf", "*.txt", "*.md", "*.rtf", "*.odt", "*.tex"),
         "Data": ("*.csv", "*.xlsx", "*.xls", "*.tsv", "*.json", "*.sav", "*.txt"),
         "References": ("*.ris", "*.bib", "*.nbib", "*.enw", "*.xml", "*.json"),
         "Images": ("*.png", "*.jpg", "*.jpeg", "*.tif", "*.tiff", "*.gif", "*.bmp", "*.svg"),
         "Presentations": ("*.pptx",), "Audio": ("*.wav", "*.mp3", "*.m4a", "*.ogg", "*.flac")}


def _store() -> Path:
    return config.app_dir() / "file_library.json"


def load() -> list[dict]:
    try:
        return json.loads(_store().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def save(items):
    try:
        _store().write_text(json.dumps(items[:MAX], indent=1, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def remember(path, project="", note=""):
    """Add or move a file to the top of the library."""
    if not path:
        return
    p = str(Path(path))
    items = [x for x in load() if x.get("path") != p]
    items.insert(0, {"path": p, "name": Path(p).name, "project": project, "note": note,
                     "used": _dt.datetime.now().isoformat(timespec="seconds")})
    save(items)


def _patterns(filters: str):
    pats = re.findall(r"\*\.[A-Za-z0-9]+", filters or "")
    return [x.lower() for x in pats] or ["*"]


def recent(filters="", limit=None, existing=True):
    pats = _patterns(filters)
    out = []
    for x in load():
        n = x.get("name", "").lower()
        if pats != ["*"] and not any(fnmatch.fnmatch(n, p) for p in pats):
            continue
        if existing and not os.path.exists(x["path"]):
            continue
        out.append(x)
        if limit and len(out) >= limit:
            break
    return out


class LibraryDialog(QDialog):
    def __init__(self, parent, title="Choose a file", filters="", multi=False, extra=None):
        super().__init__(parent)
        self.setWindowTitle(f"{title} - Tobofry file library")
        self.resize(980, 560)
        self.filters, self.multi, self.chosen = filters, multi, []
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search by name, folder or project...")
        self.q.textChanged.connect(self.fill)
        self.kind = QComboBox()
        self.kind.addItems(["Matching this task", "All files"] + list(KINDS))
        self.kind.currentIndexChanged.connect(self.fill)
        top.addWidget(QLabel("Search:"))
        top.addWidget(self.q, 1)
        top.addWidget(self.kind)
        v.addLayout(top)
        self.t = QTableWidget(0, 5)
        self.t.setHorizontalHeaderLabels(["Name", "Folder", "Project / note", "Last used", "Size"])
        self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.t.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection if multi
                                else QAbstractItemView.SelectionMode.SingleSelection)
        self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.t.doubleClicked.connect(lambda *_: self.accept_sel())
        v.addWidget(self.t, 1)
        self.extra = extra or []        # project files offered on top: [(path, note)]
        row = QHBoxLayout()
        self.info = QLabel("Newest first. Double-click to choose.")
        row.addWidget(self.info, 1)
        for text, cb in (("Browse...", self.browse), ("Remove missing files", self.clean), ("Cancel", self.reject)):
            b = QPushButton(text)
            b.clicked.connect(cb)
            row.addWidget(b)
        ok = QPushButton("Choose")
        ok.setDefault(True)
        ok.clicked.connect(self.accept_sel)
        row.addWidget(ok)
        v.addLayout(row)
        self.fill()

    def _rows(self):
        k = self.kind.currentText()
        if k == "Matching this task":
            flt = self.filters
        elif k == "All files":
            flt = ""
        else:
            flt = " ".join(KINDS[k])
        seen, rows = set(), []
        for p, note in self.extra:
            if p and os.path.exists(p) and p not in seen:
                seen.add(p)
                rows.append({"path": p, "name": Path(p).name, "project": note, "used": ""})
        pats = _patterns(flt)
        for x in recent("", existing=True):
            if x["path"] in seen:
                continue
            if pats != ["*"] and not any(fnmatch.fnmatch(x["name"].lower(), p) for p in pats):
                continue
            seen.add(x["path"])
            rows.append(x)
        q = self.q.text().strip().lower()
        if q:
            rows = [r for r in rows if q in (r["path"] + " " + r.get("project", "")).lower()]
        return rows

    def fill(self):
        rows = self._rows()
        self.rows = rows
        self.t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            try:
                size = os.path.getsize(r["path"])
                size = f"{size / 1024:.0f} KB" if size < 1 << 20 else f"{size / (1 << 20):.1f} MB"
            except OSError:
                size = ""
            vals = [r["name"], str(Path(r["path"]).parent), r.get("project") or r.get("note", ""),
                    (r.get("used") or "")[:16].replace("T", " "), size]
            for c, val in enumerate(vals):
                self.t.setItem(i, c, QTableWidgetItem(val))
        self.t.resizeColumnToContents(0)
        if rows:
            self.t.selectRow(0)
        self.info.setText(f"{len(rows)} file(s), newest first. Double-click to choose, or Browse for another file.")

    def accept_sel(self):
        rows = sorted({i.row() for i in self.t.selectedIndexes()})
        self.chosen = [self.rows[r]["path"] for r in rows]
        if self.chosen:
            self.accept()

    def browse(self):
        start = str(Path(self.rows[0]["path"]).parent) if getattr(self, "rows", None) else ""
        if self.multi:
            fs, _ = QFileDialog.getOpenFileNames(self, self.windowTitle(), start, self.filters or "All files (*.*)")
        else:
            f, _ = QFileDialog.getOpenFileName(self, self.windowTitle(), start, self.filters or "All files (*.*)")
            fs = [f] if f else []
        if fs:
            self.chosen = fs
            self.accept()

    def clean(self):
        save([x for x in load() if os.path.exists(x["path"])])
        self.fill()


def _project_files(parent):
    """Versions of the open project, newest first, offered at the top of the list."""
    app = parent
    while app is not None and not hasattr(app, "db"):
        app = getattr(app, "app", None) or (app.parent() if hasattr(app, "parent") else None)
    out = []
    try:
        if app is not None and app.current_pid:
            for u in reversed(app.db.list_uploads(app.current_pid)):
                out.append((u["stored_path"], f"Project version v{u['version']}"))
    except Exception:  # noqa: BLE001
        pass
    return out


def _filtered(extra, filters):
    pats = _patterns(filters)
    return [(p, n) for p, n in extra if pats == ["*"] or any(fnmatch.fnmatch(Path(p).name.lower(), x) for x in pats)]


def pick_file(parent, title="Choose a file", start="", filters=""):
    """Drop-in for QFileDialog.getOpenFileName: returns (path, filter)."""
    extra = _filtered(_project_files(parent), filters)
    if not recent(filters, limit=1) and not extra:
        f, flt = QFileDialog.getOpenFileName(parent, title, start, filters)
        if f:
            remember(f)
        return f, flt
    d = LibraryDialog(parent, title, filters, multi=False, extra=extra)
    if d.exec() and d.chosen:
        remember(d.chosen[0])
        return d.chosen[0], filters
    return "", ""


def pick_files(parent, title="Choose files", start="", filters=""):
    """Drop-in for QFileDialog.getOpenFileNames: returns (paths, filter)."""
    extra = _filtered(_project_files(parent), filters)
    if not recent(filters, limit=1) and not extra:
        fs, flt = QFileDialog.getOpenFileNames(parent, title, start, filters)
        for f in fs:
            remember(f)
        return fs, flt
    d = LibraryDialog(parent, title, filters, multi=True, extra=extra)
    if d.exec() and d.chosen:
        for f in d.chosen:
            remember(f)
        return d.chosen, filters
    return [], ""


class FilePicker(QComboBox):
    """Drop-down of files: project versions and recent files (newest first), then 'File library...'."""

    def __init__(self, app, filters="Documents (*.docx *.pdf *.txt *.md)", parent=None, optional=False):
        super().__init__(parent)
        self.app, self.filters, self.optional = app, filters, optional
        self.setMinimumContentsLength(40)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.activated.connect(self._act)
        self.refresh()

    def refresh(self, select=None):
        cur = select or self.path()
        self.blockSignals(True)
        self.clear()
        seen = set()
        if self.optional:
            self.addItem("(none)", "")
        pats = _patterns(self.filters)
        for p, note in _project_files(self.app):
            if pats != ["*"] and not any(fnmatch.fnmatch(Path(p).name.lower(), x) for x in pats):
                continue
            self.addItem(f"{Path(p).name}   ({note})", p)
            seen.add(p)
        for x in recent(self.filters, limit=25):
            if x["path"] not in seen:
                self.addItem(f"{x['name']}   (recent, {Path(x['path']).parent.name})", x["path"])
                seen.add(x["path"])
        self.addItem("File library / browse...", "__library__")
        if cur:
            k = self.findData(cur)
            if k < 0 and os.path.exists(cur):
                self.insertItem(0, Path(cur).name, cur)
                k = 0
            self.setCurrentIndex(max(0, k))
        self.blockSignals(False)

    def path(self):
        d = self.currentData()
        return d if d and d != "__library__" else ""

    def _act(self, i):
        if self.itemData(i) == "__library__":
            f, _ = pick_file(self, "Choose a file", "", self.filters)
            self.refresh(select=f or None)
