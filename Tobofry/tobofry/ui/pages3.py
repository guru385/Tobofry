"""Prompt Library, AI Assistant & Commands, and the Ctrl+K command palette."""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QSplitter, QVBoxLayout, QWidget, QCheckBox)

from .library import pick_file, pick_files
from .. import config
from ..core.extract import read_manuscript
from ..services import prompts as P
from ..services import refs, stats
from .pages2 import Worker, _btn, _Page, _row
from .widgets import open_path

SYSTEM = ("You are Tobofry's research assistant, working for an academic researcher. Follow the user's prompt and "
          "command exactly. Use the supplied material; never invent data, references, DOIs, authors or quotations; "
          "say clearly when something cannot be verified. Answer in clear Markdown with headings and lists.")


def _confirm(page, text):
    if not page.app.cfg.get("confirm_deletes", True):
        return True
    return QMessageBox.question(page, "Tobofry", text) == QMessageBox.StandardButton.Yes


# ======================================================================= Prompt Library
class PromptLibraryPage(_Page):
    title = "Prompt Library"
    sub = ("Every prompt and instruction you have given Tobofry, ready to reuse. Add, edit, duplicate, delete "
           "(recoverable), restore earlier versions, import and export. Run any prompt from the AI Assistant.")

    def build(self):
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search prompts...")
        self.search.textChanged.connect(self.refresh)
        self.view = QComboBox()
        self.view.addItems(["Active prompts", "Deleted prompts"])
        self.view.currentIndexChanged.connect(self.refresh)
        self.v.addLayout(_row(self.search, self.view, _btn("New prompt", self.new, True),
                              _btn("Duplicate", self.duplicate), _btn("Delete", self.delete),
                              _btn("Restore", self.restore), _btn("Delete permanently", self.purge), stretch=False))
        sp = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.show)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        sp.addWidget(self.list)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        f = QFormLayout()
        self.name, self.cat = QLineEdit(), QComboBox()
        self.cat.setEditable(True)
        f.addRow("Name", self.name)
        f.addRow("Category", self.cat)
        rl.addLayout(f)
        self.text = QPlainTextEdit()
        rl.addWidget(self.text, 1)
        self.vers = QComboBox()
        rl.addLayout(_row(_btn("Save changes", self.save, True), _btn("Run in AI Assistant", self.run),
                          _btn("Use for Manuscript Studio", self.use_studio), QLabel("Earlier versions:"), self.vers,
                          _btn("Restore version", self.restore_version)))
        rl.addLayout(_row(_btn("Import prompts...", self.imp), _btn("Export all...", self.exp),
                          _btn("Restore all built-in prompts", self.reseed)))
        sp.addWidget(right)
        sp.setSizes([330, 700])
        self.v.addWidget(sp, 1)
        self.cur = None

    def refresh(self):
        deleted = self.view.currentIndex() == 1
        keep = self.cur
        self.list.blockSignals(True)
        self.list.clear()
        cats = set()
        for p in self.app.db.list_prompts(deleted, self.search.text().strip()):
            cats.add(p["category"])
            it = QListWidgetItem(f"{p['category']} \u203a {p['name']}" + ("" if p["builtin"] else "   (yours)"))
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.list.addItem(it)
            if p["id"] == keep:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        txt = self.cat.currentText()
        self.cat.clear()
        self.cat.addItems(sorted(cats | {"My prompts"}))
        self.cat.setCurrentText(txt)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self.show(self.list.currentItem())

    def show(self, it, _=None):
        self.cur = it.data(Qt.ItemDataRole.UserRole) if it else None
        p = self.app.db.get_prompt(self.cur) if self.cur else None
        self.name.setText(p["name"] if p else "")
        self.cat.setCurrentText(p["category"] if p else "")
        self.text.setPlainText(p["text"] if p else "")
        self.vers.clear()
        for v in (self.app.db.prompt_versions(self.cur) if p else []):
            self.vers.addItem(v["saved"], v["text"])

    def menu(self, pos):
        m = QMenu(self)
        for label, fn in (("Run in AI Assistant", self.run), ("Duplicate", self.duplicate), ("Rename", self.rename),
                          ("Delete", self.delete), ("Restore", self.restore)):
            a = QAction(label, m)
            a.triggered.connect(fn)
            m.addAction(a)
        m.exec(self.list.mapToGlobal(pos))

    def new(self):
        name, ok = QInputDialog.getText(self, "New prompt", "Name:")
        if ok and name.strip():
            self.cur = self.app.db.add_prompt(name.strip(), "My prompts", "Write your instructions here.")
            self.view.setCurrentIndex(0)
            self.refresh()

    def save(self):
        if self.cur:
            self.app.db.update_prompt(self.cur, self.name.text().strip() or "Untitled",
                                      self.cat.currentText().strip() or "My prompts", self.text.toPlainText())
            self.app.status("Prompt saved (previous version kept).")
            self.refresh()

    def rename(self):
        if self.cur:
            name, ok = QInputDialog.getText(self, "Rename prompt", "Name:", text=self.name.text())
            if ok and name.strip():
                self.name.setText(name.strip())
                self.save()

    def duplicate(self):
        if self.cur:
            p = self.app.db.get_prompt(self.cur)
            self.cur = self.app.db.add_prompt(p["name"] + " (copy)", p["category"], p["text"])
            self.refresh()

    def delete(self):
        if self.cur and _confirm(self, "Move this prompt to Deleted prompts? You can restore it later."):
            self.app.db.delete_prompt(self.cur)
            self.cur = None
            self.refresh()

    def restore(self):
        if self.cur:
            self.app.db.restore_prompt(self.cur)
            self.refresh()

    def purge(self):
        if self.cur and QMessageBox.question(self, "Tobofry", "Delete this prompt and its versions permanently? "
                                                              "This cannot be undone.") == QMessageBox.StandardButton.Yes:
            self.app.db.delete_prompt(self.cur, permanent=True)
            self.cur = None
            self.refresh()

    def restore_version(self):
        if self.vers.currentData() is not None:
            self.text.setPlainText(self.vers.currentData())
            self.app.status("Earlier version loaded into the editor; click Save changes to keep it.")

    def run(self):
        if self.cur:
            self.app.goto("assistant")
            self.app.pages["assistant"].select_prompt(self.cur)

    def use_studio(self):
        config.save_prompt(self.text.toPlainText())
        self.app.status("Manuscript Studio will use this prompt from now on.")

    def imp(self):
        f, _ = pick_file(self, "Import prompts", "", "Prompts (*.json *.md *.txt)")
        if not f:
            return
        p = Path(f)
        if p.suffix.lower() == ".json":
            for x in json.loads(p.read_text(encoding="utf-8")):
                self.app.db.add_prompt(x["name"], x.get("category", "Imported"), x["text"])
        else:
            self.app.db.add_prompt(p.stem, "Imported", p.read_text(encoding="utf-8", errors="replace"))
        self.refresh()

    def exp(self):
        f, _ = QFileDialog.getSaveFileName(self, "Export prompts", "tobofry_prompts.json", "JSON (*.json)")
        if f:
            data = [{"name": p["name"], "category": p["category"], "text": p["text"]} for p in self.app.db.list_prompts()]
            Path(f).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            self.app.status(f"Exported {len(data)} prompts.")

    def reseed(self):
        n = self.app.db.seed_prompts(P.builtin_prompts(), force=True)
        self.app.status(f"Built-in prompts restored ({n} re-added).")
        self.refresh()


# ======================================================================= AI Assistant & Commands
class AssistantPage(_Page):
    title = "AI Assistant & Commands"
    sub = ("Choose a prompt from the library or type any command, pick what the AI should read, and run it. "
           "Results can be edited, continued, saved as Word or Markdown, and stay in the project's history.")

    def build(self):
        self.prompt_cb = QComboBox()
        self.prompt_cb.setEditable(False)
        self.prompt_cb.setMinimumContentsLength(30)
        self.prompt_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmd = QPlainTextEdit()
        self.cmd.setPlaceholderText("Type any command or extra instruction, e.g. 'Rewrite the discussion for a "
                                    "general audience' or 'List all statistical tests used and check them'.")
        self.cmd.setMaximumHeight(90)
        g = QGroupBox("Material the AI should read (all optional)")
        gl = QVBoxLayout(g)
        self.ver = self.version_combo()
        self.use_ms = QCheckBox("Manuscript version")
        self.use_ms.setChecked(True)
        self.use_refs = QCheckBox("Reference library")
        self.use_lit = QCheckBox("Saved literature")
        self.use_issues = QCheckBox("Open issues from the latest revision")
        gl.addLayout(_row(self.use_ms, self.ver, self.use_refs, self.use_lit, self.use_issues))
        self.files = QListWidget()
        self.files.setMaximumHeight(70)
        gl.addLayout(_row(QLabel("Extra files:"), _btn("Add files...", self.add_files),
                          _btn("Remove selected", lambda: [self.files.takeItem(self.files.row(i))
                                                           for i in self.files.selectedItems()])))
        gl.addWidget(self.files)
        self.v.addLayout(_row(QLabel("Prompt"), self.prompt_cb, _btn("Edit in library", self.edit_prompt), stretch=True))
        self.v.addWidget(self.cmd)
        self.v.addWidget(g)
        self.brun = _btn("Run", self.run, True)
        self.bfollow = _btn("Follow-up on this result", self.follow)
        self.v.addLayout(_row(self.brun, self.bfollow, _btn("Save as Word", self.save_docx),
                              _btn("Save as Markdown", self.save_md), _btn("Save edits to history", self.save_edit),
                              _btn("Clear", self.clear)))
        sp = QSplitter(Qt.Orientation.Horizontal)
        hist = QWidget()
        hl = QVBoxLayout(hist)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(QLabel("History (right-click to delete)"))
        self.hist = QListWidget()
        self.hist.currentItemChanged.connect(self.show_hist)
        self.hist.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.hist.customContextMenuRequested.connect(self.hist_menu)
        hl.addWidget(self.hist)
        sp.addWidget(hist)
        self.out = QPlainTextEdit()
        self.out.setPlaceholderText("The result appears here. You can edit it before saving.")
        sp.addWidget(self.out)
        sp.setSizes([260, 760])
        self.v.addWidget(sp, 1)
        self.state = QLabel("")
        self.v.addWidget(self.state)
        self.run_id = None
        self.w = Worker(self, self._done, button=self.brun)

    def refresh(self):
        cur = self.prompt_cb.currentData()
        self.prompt_cb.clear()
        self.prompt_cb.addItem("(no prompt - use my command only)", None)
        for p in self.app.db.list_prompts():
            self.prompt_cb.addItem(f"{p['category']} \u203a {p['name']}", p["id"])
        i = self.prompt_cb.findData(cur)
        if i >= 0:
            self.prompt_cb.setCurrentIndex(i)
        self.fill_versions(self.ver)
        self.hist.clear()
        if self.app.current_pid:
            for r in self.app.db.list_assistant_runs(self.app.current_pid):
                it = QListWidgetItem(f"{r['created'][:16]}  {r['prompt'] or r['command'][:40]}")
                it.setData(Qt.ItemDataRole.UserRole, r["id"])
                self.hist.addItem(it)

    def select_prompt(self, pid):
        self.refresh()
        i = self.prompt_cb.findData(pid)
        if i >= 0:
            self.prompt_cb.setCurrentIndex(i)

    def edit_prompt(self):
        pid = self.prompt_cb.currentData()
        self.app.goto("prompts")
        if pid:
            lib = self.app.pages["prompts"]
            lib.cur = pid
            lib.refresh()

    def add_files(self):
        fs, _ = pick_files(self, "Files for the AI", "",
                                             "Documents and data (*.docx *.pdf *.txt *.md *.csv *.xlsx *.tsv)")
        for f in fs:
            it = QListWidgetItem(Path(f).name)
            it.setData(Qt.ItemDataRole.UserRole, f)
            self.files.addItem(it)

    def _material(self):
        parts, used = [], []
        pid = self.app.current_pid
        if self.use_ms.isChecked() and self.ver.currentData():
            ms = read_manuscript(self.ver.currentData())
            parts.append("MANUSCRIPT:\n" + "\n".join(p.text for p in ms.paras if p.text.strip()))
            used.append(self.ver.currentText())
        if self.use_refs.isChecked() and pid:
            lib = self.app.db.list_references(pid)
            parts.append("REFERENCE LIBRARY:\n" + "\n".join(refs.citation(r) for r in lib))
            used.append(f"{len(lib)} references")
        if self.use_lit.isChecked() and pid:
            lit = self.app.db.list_lit(pid)
            parts.append("SAVED LITERATURE:\n" + "\n\n".join(
                f"{', '.join(r['authors'][:3])} ({r.get('year')}). {r['title']}. {r.get('journal')}. "
                f"doi:{r.get('doi')}\n{r.get('abstract', '')}" for r in lit))
            used.append(f"{len(lit)} saved papers")
        if self.use_issues.isChecked() and pid:
            for r in self.app.db.list_runs(pid):
                rj = Path(r["out_dir"] or "") / "run.json"
                if rj.exists():
                    un = json.loads(rj.read_text(encoding="utf-8")).get("unresolved", [])
                    parts.append("OPEN ISSUES FROM THE LATEST REVISION:\n" +
                                 "\n".join(f"- {u['location']}: {u['issue']}" for u in un))
                    used.append(f"{len(un)} open issues")
                    break
        for i in range(self.files.count()):
            f = self.files.item(i).data(Qt.ItemDataRole.UserRole)
            try:
                if f.lower().endswith((".csv", ".xlsx", ".tsv")):
                    txt = stats.load_table(f).to_csv(index=False)
                else:
                    txt = "\n".join(p.text for p in read_manuscript(f).paras if p.text.strip())
            except Exception as e:
                txt = f"(could not read: {e})"
            parts.append(f"FILE {Path(f).name}:\n{txt}")
            used.append(Path(f).name)
        return parts, used

    def _go(self, extra_context=""):
        client = self.ai()
        if not client:
            return
        if client.describe().startswith("No AI"):
            QMessageBox.information(self, "Tobofry", "The AI Assistant needs an AI provider. Choose one in Settings "
                                                     "& Security (a free local model with Ollama works too).")
            return
        pid = self.prompt_cb.currentData()
        prompt = self.app.db.get_prompt(pid) if pid else None
        cmd = self.cmd.toPlainText().strip()
        if not prompt and not cmd:
            QMessageBox.information(self, "Tobofry", "Choose a prompt or type a command.")
            return
        try:
            parts, used = self._material()
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"Could not read the material:\n{e}")
            return
        from ..core import cut

        msg = ((f"PROMPT: {prompt['name']}\n{prompt['text']}\n\n" if prompt else "") +
               (f"COMMAND FROM THE USER:\n{cmd}\n\n" if cmd else "") + extra_context +
               cut("\n\n".join(parts)))
        name = prompt["name"] if prompt else ""
        self.state.setText(f"Running with {client.describe()} on: {', '.join(used) or 'no attached material'} ...")
        self.w.start(lambda: (name, cmd, used, client.describe(), client.chat(SYSTEM, msg, json_mode=False)))

    def run(self):
        self._go()

    def follow(self):
        prev = self.out.toPlainText().strip()
        if not prev:
            return
        self._go("PREVIOUS RESULT (continue from it):\n" + prev + "\n\n")

    def _done(self, r):
        name, cmd, used, model, out = r
        self.out.setPlainText(out)
        if self.app.current_pid:
            self.run_id = self.app.db.add_assistant_run(self.app.current_pid, name, cmd, used, out, model)
        self.state.setText("Done. Edit the result if needed, then save it.")
        self.refresh()

    def show_hist(self, it, _=None):
        if not it:
            return
        rid = it.data(Qt.ItemDataRole.UserRole)
        r = next((x for x in self.app.db.list_assistant_runs(self.app.current_pid) if x["id"] == rid), None)
        if r:
            self.run_id = rid
            self.out.setPlainText(r["output"] or "")
            self.cmd.setPlainText(r["command"] or "")
            self.state.setText(f"{r['created']} \u00b7 {r['model']} \u00b7 read: {', '.join(json.loads(r['inputs'] or '[]'))}")

    def hist_menu(self, pos):
        it = self.hist.itemAt(pos)
        if not it:
            return
        m = QMenu(self)
        a = QAction("Delete this result", m)
        a.triggered.connect(lambda: self._del_hist(it.data(Qt.ItemDataRole.UserRole)))
        m.addAction(a)
        m.exec(self.hist.mapToGlobal(pos))

    def _del_hist(self, rid):
        if _confirm(self, "Delete this result from the history?"):
            self.app.db.delete_assistant_run(rid)
            self.out.clear()
            self.refresh()

    def save_edit(self):
        if self.run_id:
            self.app.db.update_assistant_output(self.run_id, self.out.toPlainText())
            self.app.status("Edited result saved to the history.")

    def _name(self):
        base = self.prompt_cb.currentText().split("\u203a")[-1].strip() or "assistant"
        return f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9]+', '_', base)[:50]}"

    def save_docx(self):
        if not self.out.toPlainText().strip() or not self.need_project():
            return
        out = self.folder("documents") / f"{self._name()}.docx"
        P.markdown_to_docx(self.out.toPlainText(), out, self.prompt_cb.currentText().split("\u203a")[-1].strip())
        self.app.status(f"Saved {out.name} in the project's documents folder.")
        open_path(out)

    def save_md(self):
        if not self.out.toPlainText().strip() or not self.need_project():
            return
        out = self.folder("documents") / f"{self._name()}.md"
        out.write_text(self.out.toPlainText(), encoding="utf-8")
        self.app.status(f"Saved {out.name}")

    def clear(self):
        self.out.clear()
        self.cmd.clear()
        self.files.clear()
        self.run_id = None


# ======================================================================= Command palette
class CommandPalette(QDialog):
    """Ctrl+K: type to find any module, action or prompt and run it."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setWindowTitle("Command palette")
        self.resize(640, 460)
        v = QVBoxLayout(self)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Type a command, module or prompt name...")
        self.list = QListWidget()
        v.addWidget(self.q)
        v.addWidget(self.list, 1)
        self.items = []
        from .modules import MODULES

        for key, name, desc in MODULES:
            self.items.append((f"Go to {name}", lambda k=key: app.goto(k)))
        acts = [("New project", app.new_project_dialog), ("Upload manuscript", app.pick_and_add_files),
                ("Start verified revision", app._ribbon_revise), ("Toggle full screen", app.toggle_fullscreen),
                ("Light theme", lambda: app.apply_theme("light", save=True)),
                ("Dark theme", lambda: app.apply_theme("dark", save=True)),
                ("Show notifications", app.toggle_notifications), ("About Tobofry", app._about)]
        self.items += acts
        for p in app.db.list_prompts():
            self.items.append((f"Run prompt: {p['name']}",
                               lambda pid=p["id"]: (app.goto("assistant"), app.pages["assistant"].select_prompt(pid))))
        self.q.textChanged.connect(self.fill)
        self.q.returnPressed.connect(self.run)
        self.list.itemActivated.connect(lambda *_: self.run())
        self.fill()

    def fill(self):
        t = self.q.text().lower().split()
        self.list.clear()
        self.visible = [(label, fn) for label, fn in self.items if all(w in label.lower() for w in t)]
        for label, _ in self.visible:
            self.list.addItem(label)
        if self.list.count():
            self.list.setCurrentRow(0)

    def run(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.visible):
            fn = self.visible[row][1]
            self.accept()
            fn()


# ======================================================================= Search everything
class SearchDialog(QDialog):
    def __init__(self, app, text=""):
        super().__init__(app)
        from ..services import search as S
        from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem

        self.S, self.app = S, app
        self.QTableWidgetItem = QTableWidgetItem
        self.setWindowTitle("Search everything")
        self.resize(980, 620)
        v = QVBoxLayout(self)
        self.q = QLineEdit(text)
        self.q.setPlaceholderText("Search projects, prompts, references, literature, tasks, notes, AI results, files...")
        self.q.returnPressed.connect(self.go)
        v.addLayout(_row(self.q, _btn("Search", self.go, True), stretch=False))
        opts = QGroupBox("Search options")
        ol = QVBoxLayout(opts)
        self.kinds = {k: QCheckBox(k) for k in S.KINDS}
        for c in self.kinds.values():
            c.setChecked(True)
        ol.addLayout(_row(*list(self.kinds.values())[:5]))
        ol.addLayout(_row(*list(self.kinds.values())[5:]))
        self.case, self.whole, self.regex = QCheckBox("Match case"), QCheckBox("Whole words"), QCheckBox("Regular expression")
        self.scope = QComboBox()
        self.scope.addItems(["All projects", "Current project only"])
        ol.addLayout(_row(self.case, self.whole, self.regex, QLabel("Scope"), self.scope,
                          _btn("Select all", lambda: [c.setChecked(True) for c in self.kinds.values()]),
                          _btn("Clear", lambda: [c.setChecked(False) for c in self.kinds.values()])))
        v.addWidget(opts)
        self.tab = QTableWidget(0, 4)
        self.tab.setHorizontalHeaderLabels(["Type", "Title", "Project", "Match"])
        self.tab.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tab.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tab.horizontalHeader().setStretchLastSection(True)
        self.tab.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tab.itemDoubleClicked.connect(lambda *_: self.open_sel())
        v.addWidget(self.tab, 1)
        self.st = QLabel("Double-click a result to open it.")
        v.addWidget(self.st)
        self.rows = []
        if text:
            self.go()

    def go(self):
        kinds = [k for k, c in self.kinds.items() if c.isChecked()]
        pid = self.app.current_pid if self.scope.currentIndex() == 1 else None
        try:
            self.rows = self.S.search_all(self.app.db, self.q.text(), kinds, self.case.isChecked(),
                                          self.whole.isChecked(), self.regex.isChecked(), pid)
        except re.error as e:
            self.st.setText(f"Invalid regular expression: {e}")
            return
        self.tab.setRowCount(0)
        for i, r in enumerate(self.rows):
            self.tab.insertRow(i)
            for j, val in enumerate((r["kind"], r["title"], r["project"], r["detail"])):
                self.tab.setItem(i, j, self.QTableWidgetItem(str(val)))
        self.tab.resizeColumnsToContents()
        self.tab.setColumnWidth(1, min(320, self.tab.columnWidth(1)))
        self.st.setText(f"{len(self.rows)} results. Double-click to open.")

    def open_sel(self):
        i = self.tab.currentRow()
        if i < 0:
            return
        r, app = self.rows[i], self.app
        if r["project_id"] and r["kind"] != "Prompt":
            app.open_project(r["project_id"], switch=False)
        k = r["kind"]
        if k == "Project":
            app.goto("projects")
        elif k == "Prompt":
            app.goto("prompts")
            app.pages["prompts"].cur = r["target"]
            app.pages["prompts"].refresh()
        elif k == "Reference":
            app.goto("references")
            app.pages["references"].search.setText(r["title"][:40])
        elif k == "Literature":
            app.goto("literature")
        elif k in ("Task", "Alert"):
            app.goto("home")
        elif k == "Daily note":
            app.goto("monitor")
        elif k == "Shared note":
            app.goto("collab")
        elif k == "AI result":
            app.goto("assistant")
            pg = app.pages["assistant"]
            for j in range(pg.hist.count()):
                if pg.hist.item(j).data(Qt.ItemDataRole.UserRole) == r["target"]:
                    pg.hist.setCurrentRow(j)
        elif k == "File":
            open_path(r["target"])
        self.close()
