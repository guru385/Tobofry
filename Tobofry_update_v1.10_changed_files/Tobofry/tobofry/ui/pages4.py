"""Writing & submission tools, integrity checks, plagiarism checks, connectors and the IP Manager."""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import webbrowser
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt
from PySide6.QtWidgets import (QSpinBox, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
                               QWidget)

from .library import pick_file, pick_files
from .. import config
from ..services import connectors as con, convert, integrity
from .pages2 import Worker, _btn, _ok, _Page, _row, file_list_menu
from .widgets import context_menu, open_path


def _html_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _ms_text(path):
    from ..core.extract import read_manuscript
    return read_manuscript(path).full_text()


def _save_report(folder, name, title, html_body):
    """Save an HTML report next to a Word copy, so it can be opened or shared."""
    from docx import Document
    stamp = f"{_dt.datetime.now():%Y%m%d_%H%M%S}"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{stamp}_{name}.docx"
    doc = Document()
    doc.add_heading(title, 0)
    doc.add_paragraph(f"Created by Tobofry on {_dt.datetime.now():%d %b %Y %H:%M}. Screening aid: check every "
                      "flagged item yourself before acting on it.")
    text = re.sub(r"<br\s*/?>", "\n", html_body)
    text = re.sub(r"</(p|h\d|li|tr)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    for line in text.splitlines():
        if line.strip():
            doc.add_paragraph(line.strip())
    doc.save(str(out))
    return out


# ======================================================================= Writing & Submission Tools
class WritingToolsPage(_Page):
    title = "Writing & Submission Tools"
    sub = "Submission pack, reviewer simulator, writing coach, titles and abstracts, outreach, AI-use statement " \
          "and reporting-guideline check."

    def build(self):
        self.ver = self.version_combo()
        self.tool = QComboBox()
        self.tool.addItems(list(convert.WRITING))
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Optional: target journal, word limits, anything the tool should know")
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        f.addRow("Tool", self.tool)
        f.addRow("Notes", self.notes)
        self.v.addLayout(f)
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet("color: gray;")
        self.tool.currentTextChanged.connect(lambda t: self.desc.setText(convert.WRITING.get(t, "")))
        self.desc.setText(convert.WRITING[self.tool.currentText()])
        self.v.addWidget(self.desc)
        self.b = _btn("Create", self.go, True)
        self.ball = _btn("Create the full submission set", self.go_all)
        self.v.addLayout(_row(self.b, self.ball))
        self.files = QListWidget()
        self.files.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        file_list_menu(self, self.files, self.refresh)
        self.v.addWidget(QLabel("Created files (double-click to open; right-click to rename or delete):"))
        self.v.addWidget(self.files, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        self.v.addWidget(self.log)
        self.w = Worker(self, self._done, logbox=self.log, button=self.b)

    def refresh(self):
        self.fill_versions(self.ver)
        self.files.clear()
        if self.app.current_pid:
            for f in sorted(self.folder("writing").glob("*.docx"), reverse=True):
                it = QListWidgetItem(f.name)
                it.setData(Qt.ItemDataRole.UserRole, str(f))
                self.files.addItem(it)

    def _run(self, tools):
        client, path = self.ai(), self.ver.currentData()
        if not client or not self.need_version(path):
            return
        d, notes = self.folder("writing"), self.notes.text().strip()

        def job():
            outs = []
            for t in tools:
                self.w.sig.log.emit(f"Creating {t}...")
                data = convert.convert(client, path, t, notes, log=self.w.sig.log.emit)
                outs.append(convert.write_docx(data, t, d / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_"
                                                          f"{re.sub(r'\W+', '_', t)}.docx"))
            return outs
        self.w.start(job)

    def go(self):
        self._run([self.tool.currentText()])

    def go_all(self):
        self._run(["Submission pack", "Abstract and title lab", "AI-use disclosure statement", "Reporting guideline check"])

    def _done(self, outs):
        for o in outs:
            self.log.appendPlainText(f"Saved {o}")
        self.app.db.audit("writing tool", {"files": [str(o) for o in outs]}, self.app.current_pid, self.title)
        self.refresh()


# ======================================================================= Integrity Checks
class IntegrityPage(_Page):
    title = "Integrity Checks"
    sub = "Statistics, retractions, figure images and journal safety. Screening aids: they show where to look, " \
          "they never prove an error or misconduct."

    def build(self):
        self.ver = self.version_combo()
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        self.v.addLayout(f)
        self.bs = _btn("Check statistics", self.stats, True)
        self.br = _btn("Check references for retractions", self.retractions)
        self.bi = _btn("Check figure images", self.images)
        self.v.addLayout(_row(self.bs, self.br, self.bi))
        self.jq = QLineEdit()
        self.jq.setPlaceholderText("Journal name or ISSN")
        self.bj = _btn("Check journal", self.journal)
        self.v.addLayout(_row(QLabel("Journal safety:"), self.jq, self.bj, stretch=False))
        self.out = QTextBrowser()
        self.out.setOpenExternalLinks(True)
        self.v.addWidget(self.out, 1)
        self.bsave = _btn("Save this report as Word", self.save)
        self.v.addLayout(_row(self.bsave))
        self.w = Worker(self, self._show)
        self.last = ("", "")

    def refresh(self):
        self.fill_versions(self.ver)

    def _show(self, res):
        name, html = res
        self.last = (name, html)
        self.out.setHtml(html)
        self.app.status("Check finished.")

    def stats(self):
        path = self.ver.currentData()
        if not self.need_project() or not self.need_version(path):
            return

        def job():
            text = _ms_text(path)
            rows, grim = integrity.check_statistics(text), integrity.check_grim(text)
            h = ["<h2>Statistics check</h2>"]
            if not rows and not grim:
                h.append("<p>No APA-style results such as <i>t(28) = 2.10, p = .045</i> were found. Results written "
                         "differently cannot be checked automatically.</p>")
            if rows:
                bad = sum(1 for r in rows if not r["consistent"])
                h.append(f"<p>{len(rows)} results found; <b>{bad}</b> inconsistent "
                         f"({sum(r['decision_error'] for r in rows)} change significance at p = .05).</p><table border=1 "
                         "cellpadding=4 cellspacing=0><tr><th>Result in text</th><th>Reported</th><th>Recomputed"
                         "</th><th>Verdict</th></tr>")
                for r in rows:
                    v = ("OK" if r["consistent"] else "<b style='color:#b00'>DECISION ERROR</b>" if r["decision_error"]
                         else "<b style='color:#c60'>Inconsistent</b>")
                    h.append(f"<tr><td>{_html_escape(r['text'])}</td><td>{r['reported']}</td><td>{r['computed']}</td>"
                             f"<td>{v}</td></tr>")
                h.append("</table><p>Recomputed as two-sided tests. One-sided tests, corrections for multiple testing "
                         "or rounding of the statistic can explain small differences.</p>")
            if grim:
                h.append("<h3>GRIM check (means of whole-number data)</h3><ul>")
                for g in grim:
                    h.append(f"<li>{_html_escape(g['text'])}: {'possible' if g['possible'] else '<b>not possible</b> - ' + g['note']}</li>")
                h.append("</ul>")
            return "statistics_check", "".join(h)
        self.w.start(job)

    def retractions(self):
        p = self.need_project()
        if not p:
            return
        dois = [r.get("doi") for r in self.app.db.list_references(p["id"]) if r.get("doi")]
        path = self.ver.currentData()

        def job():
            ds = list(dois)
            if path:
                ds += re.findall(r"10\.\d{4,9}/[^\s,;\]\)]+", _ms_text(path))
            if not ds:
                return "retraction_check", ("<h2>Retraction check</h2><p>No DOIs found. Add references in the "
                                            "Reference Manager (Extract from manuscript) first.</p>")
            res = integrity.check_retractions([d.rstrip(".") for d in ds], log=lambda m: None)
            serious = [r for r in res if r["serious"]]
            h = [f"<h2>Retraction check</h2><p>{len(res)} DOIs checked with Crossref; <b>{len(serious)}</b> retracted, "
                 "withdrawn or under an expression of concern.</p><table border=1 cellpadding=4 cellspacing=0>"
                 "<tr><th>DOI</th><th>Status</th><th>Notice</th></tr>"]
            for r in sorted(res, key=lambda r: (not r["serious"], r["status"] == "No notices found")):
                col = "#b00" if r["serious"] else ("#c60" if r["notes"] else "#333")
                notice = ", ".join(f"<a href='https://doi.org/{n['notice_doi']}'>{n['notice_doi']}</a>"
                                   for n in r["notes"] if n["notice_doi"])
                h.append(f"<tr><td><a href='https://doi.org/{r['doi']}'>{r['doi']}</a></td>"
                         f"<td style='color:{col}'><b>{_html_escape(r['status'])}</b></td><td>{notice}</td></tr>")
            h.append("</table><p>Crossref only knows about notices that publishers register. Also check Retraction "
                     "Watch for anything important.</p>")
            for r in serious:
                self.app.db.notify(f"Cited paper {r['doi']}: {r['status']}", "warning", p["id"])
            return "retraction_check", "".join(h)
        self.w.start(job)

    def images(self):
        path = self.ver.currentData()
        p = self.need_project()
        if not p or not self.need_version(path):
            return
        out_dir = self.folder("integrity")

        def job():
            imgs = integrity.extract_images(path)
            if not imgs:
                return "image_check", "<h2>Image check</h2><p>No images found inside this file.</p>"
            m = integrity.check_images(imgs)
            saved = integrity.mark_images(imgs, m, out_dir)
            h = [f"<h2>Image check</h2><p>{len(imgs)} images examined. <b>{len(m)}</b> pairs of near-identical "
                 "regions found (including flipped or rotated copies).</p>"]
            if m:
                h.append("<table border=1 cellpadding=4 cellspacing=0><tr><th>Region in</th><th>Matches region in"
                         "</th><th>How</th></tr>")
                for x in m[:200]:
                    h.append(f"<tr><td>{x['image_a']}, box {x['a_box']}</td><td>{x['image_b']}, box {x['b_box']}</td>"
                             f"<td>{x['kind']} ({x['blocks']} matching blocks)</td></tr>")
                h.append("</table><p>Marked copies (red = region, blue = its copy) saved in the project's <b>integrity</b> folder:</p><ul>")
                h += [f"<li><a href='file:///{s.as_posix()}'>{s.name}</a></li>" for s in saved]
                h.append("</ul><p>Repeated regions can be innocent (loading controls shown twice on purpose, "
                         "scale bars, uniform textures). Check each one against the original raw images.</p>")
            return "image_check", "".join(h)
        self.w.start(job)

    def journal(self):
        q = self.jq.text().strip()
        if not self.need(q, "Type a journal name or ISSN."):
            return

        def job():
            res = integrity.journal_safety(q)
            if not res:
                return "journal_check", f"<h2>Journal check</h2><p>No journal found for '{_html_escape(q)}'.</p>"
            h = ["<h2>Journal check</h2>"]
            for r in res:
                h.append(f"<h3>{_html_escape(r['name'])}</h3><p>ISSN {r['issn'] or '-'} · {_html_escape(r['publisher'])}"
                         f"<br>In DOAJ: <b>{'yes' if r['in_doaj'] else 'no'}</b> · Open access: "
                         f"{'yes' if r['open_access'] else 'no'} · Articles: {r['works']:,} · Citations: "
                         f"{r['citations']:,}" + (f" · APC: ${r['apc_usd']}" if r['apc_usd'] else "") + "</p>")
                h.append("<p>" + ("<b style='color:#c60'>Warning signs:</b> " + "; ".join(r["flags"]) if r["flags"]
                                  else "No automatic warning signs.") + "</p><p>Check also: " +
                         " · ".join(f"<a href='{u}'>{n}</a>" for n, u in r["links"].items()) + "</p>")
            h.append("<p>No automatic check can prove a journal is safe or predatory. Confirm indexing on the official "
                     "lists, and look at the editorial board, peer-review times and fees.</p>")
            return "journal_check", "".join(h)
        self.w.start(job)

    def save(self):
        name, html = self.last
        if not self.need(html, "Run a check first.") or not self.need_project():
            return
        out = _save_report(self.folder("integrity"), name, name.replace("_", " ").title(), html)
        self.app.status(f"Saved {out.name}")
        open_path(out)


# ======================================================================= Plagiarism Check
class PlagiarismPage(_Page):
    title = "Plagiarism Check"
    sub = "Built-in pre-check (free, offline), Turnitin / iThenticate with your institution's key, and hand-offs " \
          "to DrillBit (ShodhShuddhi) and Copyleaks."

    def build(self):
        self.ver = self.version_combo()
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        self.v.addLayout(f)
        tabs = QTabWidget()
        self.v.addWidget(tabs, 1)
        # --- pre-check
        a = QWidget()
        av = QVBoxLayout(a)
        self.c_lit = QCheckBox("Saved literature in this project (abstracts)")
        self.c_lit.setChecked(True)
        self.c_own = QCheckBox("My other manuscripts in all projects (self-plagiarism)")
        self.c_own.setChecked(True)
        self.extra = []
        self.bextra = _btn("Add comparison files...", self.add_extra)
        self.bpre = _btn("Run pre-check", self.precheck, True)
        av.addWidget(QLabel("Compares 8-word phrases with the sources below. It does not search the whole web or "
                            "publisher databases - use Turnitin or DrillBit for that."))
        av.addWidget(self.c_lit)
        av.addWidget(self.c_own)
        av.addLayout(_row(self.bextra, self.bpre))
        self.pre_out = QTextBrowser()
        av.addWidget(self.pre_out, 1)
        tabs.addTab(a, "Built-in pre-check")
        # --- free open-access check (online, no account)
        oa = QWidget()
        ov = QVBoxLayout(oa)
        ov.addWidget(QLabel("Free, no account: distinctive sentences are searched as exact phrases in Europe PMC "
                            "(open-access full texts), OpenAlex (abstracts) and Wikipedia; the documents found are "
                            "compared with your whole manuscript. It does not cover paywalled articles, theses or the "
                            "general web - use Turnitin/iThenticate or DrillBit (free for Indian universities through "
                            "ShodhShuddhi) for the official report."))
        self.oa_n = QSpinBox()
        self.oa_n.setRange(5, 100)
        self.oa_n.setValue(25)
        self.boa = _btn("Run free open-access check", self.oacheck, True)
        ov.addLayout(_row(QLabel("Sentences to search"), self.oa_n, self.boa))
        self.oa_out = QTextBrowser()
        self.oa_out.setOpenExternalLinks(True)
        ov.addWidget(self.oa_out, 1)
        tabs.addTab(oa, "Free open-access check (online)")
        # --- Turnitin
        b = QWidget()
        bf = QFormLayout(b)
        cfg = self.app.cfg
        self.t_url = QLineEdit(cfg.get("turnitin_url", ""))
        self.t_url.setPlaceholderText("https://yourinstitution.turnitin.com")
        self.t_key = QLineEdit(config.get_api_key(cfg, "Turnitin") or "")
        self.t_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.t_idx = QCheckBox("Add my paper to the Turnitin repository (not recommended for unpublished work)")
        bf.addRow(QLabel("Your institution's Turnitin administrator creates the API key (Turnitin Core API). "
                         "Ask your library or IQAC office."))
        bf.addRow("Turnitin URL", self.t_url)
        bf.addRow("API key", self.t_key)
        bf.addRow("", self.t_idx)
        self.bt_save = _btn("Save", self.t_save)
        self.bt_test = _btn("Test", self.t_test)
        self.bt_run = _btn("Run similarity check", self.t_run, True)
        bf.addRow(_row_widget(self.bt_save, self.bt_test, self.bt_run))
        self.t_out = QTextBrowser()
        self.t_out.setOpenExternalLinks(True)
        bf.addRow(self.t_out)
        tabs.addTab(b, "Turnitin / iThenticate")
        # --- hand-offs
        c = QWidget()
        cv = QVBoxLayout(c)
        cv.addWidget(QLabel("<b>DrillBit (ShodhShuddhi / INFLIBNET)</b>: for PhD theses and research papers through "
                            "your university account. Tobofry prepares the file and opens the DrillBit login; "
                            "afterwards add the report PDF here."))
        cv.addLayout(_row(_btn("Prepare file and open DrillBit", lambda: self.handoff(con.DRILLBIT_URL, "drillbit")),
                          _btn("Add DrillBit report...", lambda: self.add_report("DrillBit"))))
        cv.addWidget(QLabel("<b>Copyleaks</b>: with your own Copyleaks account. Tobofry prepares the file and opens "
                            "Copyleaks; afterwards add the report PDF here. (A direct connection needs a small web "
                            "server to receive Copyleaks' results - planned.)"))
        cv.addLayout(_row(_btn("Prepare file and open Copyleaks", lambda: self.handoff(con.COPYLEAKS_URL, "copyleaks")),
                          _btn("Add Copyleaks report...", lambda: self.add_report("Copyleaks"))))
        self.reports = QListWidget()
        self.reports.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        file_list_menu(self, self.reports, self.refresh)
        cv.addWidget(QLabel("Similarity reports in this project:"))
        cv.addWidget(self.reports, 1)
        tabs.addTab(c, "DrillBit / Copyleaks")
        self.w = Worker(self, self._pre_done, button=self.bpre)
        self.wt = Worker(self, self._t_done, button=self.bt_run)

    def refresh(self):
        self.fill_versions(self.ver)
        self.reports.clear()
        if self.app.current_pid:
            for f in sorted(self.folder("similarity").glob("*"), reverse=True):
                it = QListWidgetItem(f.name)
                it.setData(Qt.ItemDataRole.UserRole, str(f))
                self.reports.addItem(it)

    def add_extra(self):
        fs, _ = pick_files(self, "Comparison files", "", "Documents (*.docx *.pdf *.txt)")
        self.extra += fs
        self.app.status(f"{len(self.extra)} comparison files added.")

    def oacheck(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        from ..services import oasim
        n = self.oa_n.value()
        self.oa_out.setHtml("<p>Searching open-access sources... (about a minute)</p>")
        self._oaw = Worker(self, self._oa_done)
        self._oaw.start(lambda: oasim.check(_ms_text(path), n))

    def _oa_done(self, r):
        h = [f"<h2>{r['overall']:.1f}% of 8-word phrases also found in open-access sources</h2>"
             f"<p>{r['searched']} distinctive sentences searched; {len(r['sources'])} matching document(s).</p>"]
        for s in r["sources"][:30]:
            link = f" <a href='{_html_escape(s.get('url', ''))}'>open</a>" if s.get("url") else ""
            h.append(f"<h3>{_html_escape(s['source'])}: {s['percent']:.1f}%{link}</h3><ul>")
            h += [f"<li>{_html_escape(x)}</li>" for x in s["sentences"][:8]]
            h.append("</ul>")
        if not r["sources"]:
            h.append("<p style='color:#070'>No matching phrases were found in open-access sources.</p>")
        self.oa_out.setHtml("".join(h))

    def precheck(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        db, use_lit, use_own, extra = self.app.db, self.c_lit.isChecked(), self.c_own.isChecked(), list(self.extra)

        def job():
            from ..core.extract import read_manuscript
            text = _ms_text(path)
            src = []
            if use_lit:
                for r in db.list_lit(p["id"]):
                    if r.get("abstract"):
                        src.append((f"{r.get('title', '')[:90]} ({r.get('year', '')})", r["abstract"]))
            if use_own:
                for pr in db.list_projects(include_archived=True):
                    for u in db.list_uploads(pr["id"]):
                        if Path(u["stored_path"]).resolve() == Path(path).resolve():
                            continue
                        if pr["id"] == p["id"]:
                            continue   # earlier versions of the same paper are expected to match
                        try:
                            src.append((f"{pr['name']}: {u['filename']}", read_manuscript(u["stored_path"]).full_text()))
                        except Exception:
                            pass
            for f in extra:
                try:
                    src.append((Path(f).name, read_manuscript(f).full_text()))
                except Exception:
                    pass
            return integrity.similarity(text, src), len(src)
        self.w.start(job)

    def _pre_done(self, res):
        r, n = res
        h = [f"<h2>Pre-check: {r['overall']:.1f}% of 8-word phrases also found in {n} sources</h2>"]
        for s in r["sources"][:30]:
            h.append(f"<h3>{_html_escape(s['source'])}: {s['percent']:.1f}%</h3><ul>")
            h += [f"<li>{_html_escape(x)}</li>" for x in s["sentences"][:8]]
            h.append("</ul>")
        if not r["sources"]:
            h.append("<p>No overlapping passages found in the sources checked.</p>")
        h.append("<p>Overlap is not plagiarism by itself: quoted, cited and standard methods text often matches.</p>")
        self.pre_out.setHtml("".join(h))
        if self.app.current_pid:
            _save_report(self.folder("similarity"), "precheck", "Similarity pre-check", "".join(h))
            self.refresh()

    def t_save(self):
        self.app.cfg["turnitin_url"] = self.t_url.text().strip()
        where = config.set_api_key(self.app.cfg, "Turnitin", self.t_key.text().strip())
        config.save_config(self.app.cfg)
        self.app.status(f"Turnitin settings saved (key in {where}).")

    def _client(self):
        if not self.need(self.t_url.text().strip() and self.t_key.text().strip(),
                         "Enter your institution's Turnitin URL and API key."):
            return None
        return con.Turnitin(self.t_url.text().strip(), self.t_key.text().strip())

    def t_test(self):
        c = self._client()
        if c:
            self.wt2 = Worker(self, lambda r: QMessageBox.information(self, "Tobofry", "Turnitin connection OK."))
            self.wt2.start(c.test)

    def t_run(self):
        c, path, p = self._client(), self.ver.currentData(), self.need_project()
        if not c or not p or not self.need_version(path):
            return
        if not QMessageBox.question(self, "Tobofry", "Send this manuscript to your institution's Turnitin account "
                                    "for a similarity check?") == QMessageBox.StandardButton.Yes:
            return
        idx = self.t_idx.isChecked()
        self.t_out.setPlainText("Sending to Turnitin...")
        self.wt.start(lambda: c.check(path, Path(path).stem, log=lambda m: None, add_to_index=idx))

    def _t_done(self, r):
        h = (f"<h2>Turnitin similarity: {r['overall']}%</h2><p>Internet {r['internet']}% · Publications "
             f"{r['publication']}% · Submitted works {r['submitted']}%</p>" +
             (f"<p><a href='{r['viewer_url']}'>Open the full report in Turnitin</a> (link valid for a short time)</p>"
              if r["viewer_url"] else ""))
        self.t_out.setHtml(h)
        _save_report(self.folder("similarity"), "turnitin", "Turnitin similarity", h)
        self.app.db.audit("turnitin check", r, self.app.current_pid, self.title)
        self.refresh()

    def handoff(self, url, tag):
        path, p = self.ver.currentData(), self.need_project()
        if not p or not self.need_version(path):
            return
        out = con.copy_for_editing(path, p["folder"], tag)
        open_path(out.parent)
        webbrowser.open(url)
        self.app.status(f"File ready: {out.name} (folder opened). Upload it on the website.")

    def add_report(self, kind):
        f, _ = pick_file(self, f"{kind} report", "", "Reports (*.pdf *.docx *.html *.htm)")
        if f and self.need_project():
            import shutil
            dst = self.folder("similarity") / f"{_dt.datetime.now():%Y%m%d}_{kind}_{Path(f).name}"
            shutil.copy2(f, dst)
            self.refresh()


def _row_widget(*ws):
    w = QWidget()
    w.setLayout(_row(*ws))
    return w


# ======================================================================= Connectors
class ConnectorsPage(_Page):
    title = "Connectors"
    sub = "Grammarly and Paperpal through Word, AJE editing, LanguageTool grammar checking, and plug-ins."

    def build(self):
        self.ver = self.version_combo()
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        self.v.addLayout(f)
        tabs = QTabWidget()
        self.v.addWidget(tabs, 1)
        # --- Word round trip
        a = QWidget()
        av = QVBoxLayout(a)
        av.addWidget(QLabel("1. Click <b>Open in Word</b>. Your Grammarly and Paperpal add-ins (your own accounts) "
                            "work on the copy.<br>2. Accept their suggestions, <b>save</b> and close Word.<br>"
                            "3. Click <b>Bring back as new version</b>. Tobofry adds it to the project and checks that "
                            "no citations, numbers or DOIs were lost."))
        self.bw_open = _btn("Open in Word", self.word_open, True)
        self.bw_back = _btn("Bring back as new version", self.word_back)
        av.addLayout(_row(self.bw_open, self.bw_back))
        self.w_out = QTextBrowser()
        av.addWidget(self.w_out, 1)
        tabs.addTab(a, "Grammarly / Paperpal (Word)")
        self.edit_copy = None
        self.watch = QFileSystemWatcher(self)
        self.watch.fileChanged.connect(lambda p: self.app.status("Edited copy saved in Word - click 'Bring back as "
                                                                  "new version' when you are done."))
        # --- AJE
        b = QWidget()
        bv = QVBoxLayout(b)
        bv.addWidget(QLabel("AJE has no connection for individual accounts, so Tobofry prepares the upload and brings "
                            "the edited file back."))
        self.aje_notes = QPlainTextEdit("Please edit for English language, keeping all numbers, citations and "
                                        "technical terms unchanged. Return the file with Word tracked changes.")
        self.aje_notes.setMaximumHeight(80)
        bv.addWidget(QLabel("Notes for the editor:"))
        bv.addWidget(self.aje_notes)
        bv.addLayout(_row(_btn("Prepare AJE package and open AJE", self.aje_go, True),
                          _btn("Import edited file from AJE...", self.aje_back)))
        self.a_out = QTextBrowser()
        bv.addWidget(self.a_out, 1)
        tabs.addTab(b, "AJE")
        # --- LanguageTool
        c = QWidget()
        cv = QVBoxLayout(c)
        cfg = self.app.cfg
        lf = QFormLayout()
        self.lt_lang = QComboBox()
        self.lt_lang.addItems(["en-US", "en-GB", "en-AU", "en-CA", "en-NZ", "en-ZA", "de-DE", "fr", "es", "pt-PT",
                               "pt-BR", "nl", "it", "pl-PL", "ru-RU", "uk-UA", "ta-IN", "auto"])
        self.lt_lang.setCurrentText(cfg.get("lt_language", "en-US"))
        self.lt_url = QLineEdit(cfg.get("lt_url", ""))
        self.lt_url.setPlaceholderText("Empty = LanguageTool online. For offline/private: http://localhost:8081")
        self.lt_user = QLineEdit(cfg.get("lt_user", ""))
        self.lt_user.setPlaceholderText("Premium only: your LanguageTool account email")
        self.lt_key = QLineEdit(config.get_api_key(cfg, "LanguageTool") or "")
        self.lt_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.lt_key.setPlaceholderText("Premium only: API key from languagetool.org account settings")
        lf.addRow("Language", self.lt_lang)
        lf.addRow("Server", self.lt_url)
        lf.addRow("Premium user", self.lt_user)
        lf.addRow("Premium API key", self.lt_key)
        cv.addLayout(lf)
        from .grammarpacks import GrammarPacks
        cv.addWidget(GrammarPacks(self.app))
        self.blt = _btn("Check grammar and style", self.lt_go, True)
        self.blt_apply = _btn("Apply ticked suggestions as tracked changes", self.lt_apply)
        cv.addLayout(_row(_btn("Save settings", self.lt_save), self.blt, self.blt_apply))
        cv.addWidget(QLabel("Free online use has size and speed limits; confidential projects should use a local "
                            "server. Tick the suggestions to accept, then apply them."))
        self.lt_table = QTableWidget(0, 5)
        self.lt_table.setHorizontalHeaderLabels(["Use", "Text", "Suggestion", "Problem", "Category"])
        self.lt_table.horizontalHeader().setStretchLastSection(True)
        cv.addWidget(self.lt_table, 1)
        tabs.addTab(c, "LanguageTool")
        # --- plug-ins
        d = QWidget()
        dv = QVBoxLayout(d)
        dv.addWidget(QLabel("Plug-ins are small Python files in the Tobofry plugins folder. Only use plug-ins you "
                            "wrote yourself or fully trust: they run with the same rights as Tobofry."))
        self.plist = QListWidget()
        dv.addWidget(self.plist, 1)
        dv.addLayout(_row(_btn("Run selected", self.plug_run, True), _btn("Reload", self.plug_load),
                          _btn("Open plugins folder", lambda: open_path(con.plugins_dir()))))
        tabs.addTab(d, "Plug-ins")
        self.w_lt = Worker(self, self._lt_done, button=self.blt)
        self.lt_matches, self.lt_path = [], None
        self.plugins = []

    def refresh(self):
        self.fill_versions(self.ver)
        if not self.plugins:
            self.plug_load()

    # ---- Word
    def word_open(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        self.edit_copy = con.copy_for_editing(path, p["folder"], "polish")
        self.edit_from = path
        if self.watch.files():
            self.watch.removePaths(self.watch.files())
        self.watch.addPath(str(self.edit_copy))
        open_path(self.edit_copy)
        self.w_out.setHtml(f"<p>Opened <b>{self.edit_copy.name}</b> in Word. Edit, save and close it, then click "
                           "<b>Bring back as new version</b>.</p>")

    def word_back(self):
        if not self.need(self.edit_copy and Path(self.edit_copy).exists(), "Click 'Open in Word' first."):
            return
        self._import(self.edit_copy, self.edit_from, self.w_out, "Grammarly/Paperpal (Word)")

    def _import(self, new_file, old_file, box, source):
        pid = self.app.current_pid
        try:
            uid = self.app.db.add_upload(pid, new_file)
            if hasattr(self.app, "set_current_version"):
                self.app.set_current_version(uid)
        except Exception as e:
            QMessageBox.warning(self, "Tobofry", f"Could not add the file: {e}")
            return
        box.setHtml("<p>Added. Checking what changed...</p>")
        self.app.refresh_all()

        def done(cmp_):
            self._import_report(cmp_, box, source, new_file, pid)
        wk = Worker(self, done)
        self._import_worker = wk
        wk.start(lambda: con.compare_versions(old_file, new_file) if old_file else None)

    def _import_report(self, cmp_, box, source, new_file, pid):
        h = [f"<h3>Added as a new version ({source})</h3>"]
        if cmp_:
            h.append(f"<p>Words: {cmp_['words_before']} → {cmp_['words_after']}</p>")
            warn = False
            for k, label in (("citations", "Citations"), ("dois", "DOIs"), ("numbers", "Numbers")):
                rem = cmp_[k]["removed"]
                if rem:
                    warn = True
                    h.append(f"<p><b style='color:#b00'>{label} removed or changed:</b> {_html_escape(', '.join(rem[:40]))}</p>")
            if not warn:
                h.append("<p style='color:#070'>No citations, DOIs or numbers were lost.</p>")
            else:
                h.append("<p>Check these places before using the new version. Grammar tools sometimes change "
                         "numbers or citation formats.</p>")
        box.setHtml("".join(h))
        self.app.db.audit("connector import", {"source": source, "file": str(new_file)}, pid, self.title)

    # ---- AJE
    def aje_go(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        figs = [str(f) for f in self.folder("figures").glob("*") if f.is_file()]
        z = con.aje_package(path, p["folder"], self.aje_notes.toPlainText(), figs)
        self.aje_from = path
        open_path(z.parent)
        webbrowser.open(con.AJE_URL)
        self.a_out.setHtml(f"<p>Package ready: <b>{z.name}</b> (folder opened). Upload it on the AJE website. When AJE "
                           "returns the edited file, click <b>Import edited file from AJE</b>.</p>")

    def aje_back(self):
        if not self.need_project():
            return
        f, _ = pick_file(self, "Edited file from AJE", "", "Word (*.docx)")
        if f:
            self._import(f, getattr(self, "aje_from", None) or self.ver.currentData(), self.a_out, "AJE")

    # ---- LanguageTool
    def lt_save(self):
        c = self.app.cfg
        c.update(lt_language=self.lt_lang.currentText(), lt_url=self.lt_url.text().strip(),
                 lt_user=self.lt_user.text().strip())
        config.set_api_key(c, "LanguageTool", self.lt_key.text().strip())
        config.save_config(c)
        self.app.status("LanguageTool settings saved.")

    def lt_go(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        url = self.lt_url.text().strip()
        if p["confidential"] and not ("localhost" in url or "127.0.0.1" in url):
            QMessageBox.information(self, "Tobofry", "This project is confidential. Use a local LanguageTool server "
                                    "(Server: http://localhost:8081) so the text stays on this computer.")
            return
        args = dict(language=self.lt_lang.currentText(), base_url=url, username=self.lt_user.text().strip(),
                    api_key=self.lt_key.text().strip())
        self.lt_path = path
        self.w_lt.start(lambda: con.languagetool(_ms_text(path), **args))

    def _lt_done(self, matches):
        self.lt_matches = matches
        t = self.lt_table
        t.setRowCount(len(matches))
        for i, m in enumerate(matches):
            cb = QTableWidgetItem()
            cb.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            cb.setCheckState(Qt.CheckState.Unchecked)
            t.setItem(i, 0, cb)
            ctx = m["context"]
            t.setItem(i, 1, QTableWidgetItem(ctx[m["ctx_offset"]:m["ctx_offset"] + m["ctx_length"]]))
            t.setItem(i, 2, QTableWidgetItem(m["replacements"][0] if m["replacements"] else ""))
            t.setItem(i, 3, QTableWidgetItem(m["message"]))
            t.setItem(i, 4, QTableWidgetItem(m["category"]))
        t.resizeColumnsToContents()
        self.app.status(f"LanguageTool: {len(matches)} suggestions.")

    def lt_apply(self):
        fixes = []
        for i, m in enumerate(self.lt_matches):
            it = self.lt_table.item(i, 0)
            if it and it.checkState() == Qt.CheckState.Checked:
                old = self.lt_table.item(i, 1).text()
                new = self.lt_table.item(i, 2).text()
                if old and new and old != new:
                    fixes.append((old, new))
        if not self.need(fixes, "Tick at least one suggestion (with a replacement) first."):
            return
        if not self.need(str(self.lt_path).lower().endswith(".docx"), "Tracked changes need a Word (.docx) version."):
            return
        p = self.need_project()
        out = Path(p["folder"]) / "connectors" / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_LanguageTool_tracked.docx"
        out.parent.mkdir(parents=True, exist_ok=True)
        n = con.apply_corrections(self.lt_path, out, fixes)
        if QMessageBox.question(self, "Tobofry", f"{n} changes applied as tracked changes in {out.name}. Add it as a "
                                "new manuscript version?") == QMessageBox.StandardButton.Yes:
            uid = self.app.db.add_upload(p["id"], out)
            if hasattr(self.app, "set_current_version"):
                self.app.set_current_version(uid)
            self.app.refresh_all()
        open_path(out)

    # ---- plug-ins
    def plug_load(self):
        self.plugins = con.load_plugins()
        self.plist.clear()
        for pl in self.plugins:
            it = QListWidgetItem(f"{pl['name']} - {pl['description']}" + (f"  [error: {pl['error']}]" if pl["error"] else ""))
            self.plist.addItem(it)

    def plug_run(self):
        i = self.plist.currentRow()
        if not self.need(i >= 0, "Select a plug-in first."):
            return
        pl = self.plugins[i]
        if not self.need(pl["run"], f"This plug-in cannot run: {pl['error'] or 'no run() function'}"):
            return
        proj = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
        try:
            res = pl["run"](self.app, proj)
            QMessageBox.information(self, pl["name"], str(res) if res is not None else "Done.")
        except Exception as e:
            QMessageBox.warning(self, pl["name"], f"The plug-in failed: {e}")


# ======================================================================= IP Manager
IP_KINDS = ["Copyright - software", "Copyright - artistic (logo)", "Trade mark - word", "Trade mark - logo",
            "Design", "Patent - provisional", "Patent - complete", "Other"]
IP_STATUS = ["Planned", "Filed", "Formality check", "Examination", "Objection / reply due", "Published",
             "Opposed", "Registered / granted", "Abandoned"]
IP_FIELDS = ("kind", "title", "office", "app_no", "filed", "status", "next_action", "deadline", "notes")
PROFILE_FIELDS = [("name", "Full legal name"), ("address", "Address with PIN"), ("nationality", "Nationality"),
                  ("email", "Email"), ("phone", "Mobile"), ("agent", "Agent name and number (if any)"),
                  ("product", "Product / work title"), ("first_use", "Date of first use or publication")]


def _add_months(d, months):
    y, m = d.year + (d.month - 1 + months) // 12, (d.month - 1 + months) % 12 + 1
    import calendar
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def suggested_deadline(kind, filed):
    """Typical next deadline (check with your agent)."""
    try:
        d = _dt.date.fromisoformat(filed)
    except Exception:
        return "", ""
    if kind == "Patent - provisional":
        return _add_months(d, 12).isoformat(), "File the complete specification (12 months from provisional)"
    if kind.startswith("Trade mark"):
        return _add_months(d, 120).isoformat(), "Renew the trade mark (every 10 years from filing)"
    if kind == "Design":
        return _add_months(d, 120).isoformat(), "Extend design registration (10 years, extendable once by 5)"
    return "", ""


class IPDialog(QDialog):
    def __init__(self, parent, rec=None):
        super().__init__(parent)
        self.setWindowTitle("IP record")
        self.setMinimumWidth(560)
        rec = dict(rec or {})
        f = QFormLayout(self)
        self.kind = QComboBox()
        self.kind.addItems(IP_KINDS)
        self.kind.setCurrentText(rec.get("kind") or IP_KINDS[0])
        self.status = QComboBox()
        self.status.addItems(IP_STATUS)
        self.status.setCurrentText(rec.get("status") or "Planned")
        self.e = {k: QLineEdit(rec.get(k) or "") for k in ("title", "office", "app_no", "filed", "next_action",
                                                            "deadline")}
        self.e["office"].setPlaceholderText("e.g. Copyright Office, Trade Marks Registry, Patent Office Chennai")
        self.e["filed"].setPlaceholderText("YYYY-MM-DD")
        self.e["deadline"].setPlaceholderText("YYYY-MM-DD (Tobofry reminds you 30, 7 and 1 days before)")
        self.notes = QPlainTextEdit(rec.get("notes") or "")
        self.notes.setMaximumHeight(90)
        f.addRow("Type", self.kind)
        f.addRow("Title", self.e["title"])
        f.addRow("Office", self.e["office"])
        f.addRow("Application no.", self.e["app_no"])
        f.addRow("Filed on", self.e["filed"])
        f.addRow("Status", self.status)
        f.addRow("Next action", self.e["next_action"])
        f.addRow("Deadline", self.e["deadline"])
        f.addRow("Notes", self.notes)
        sug = _btn("Suggest deadline from filing date", self._suggest)
        f.addRow("", sug)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _suggest(self):
        d, act = suggested_deadline(self.kind.currentText(), self.e["filed"].text().strip())
        if d:
            self.e["deadline"].setText(d)
            self.e["next_action"].setText(act)
        else:
            QMessageBox.information(self, "Tobofry", "Enter the filing date (YYYY-MM-DD). For copyright and replies "
                                    "to examination reports, enter the deadline from the office's letter.")

    def _accept(self):
        for k in ("filed", "deadline"):
            t = self.e[k].text().strip()
            if t:
                try:
                    _dt.date.fromisoformat(t)
                except ValueError:
                    QMessageBox.information(self, "Tobofry", "Write dates as YYYY-MM-DD (for example 2027-03-31).")
                    return
        self.accept()

    def value(self):
        v = {k: w.text().strip() for k, w in self.e.items()}
        v.update(kind=self.kind.currentText(), status=self.status.currentText(), notes=self.notes.toPlainText())
        return v


class IPManagerPage(_Page):
    title = "IP Manager"
    sub = "Your copyright, trade mark, design and patent filings: numbers, status, deadlines and reminders, plus " \
          "draft forms filled from your details. Drafts are not legal advice."

    def build(self):
        tabs = QTabWidget()
        self.v.addWidget(tabs, 1)
        a = QWidget()
        av = QVBoxLayout(a)
        self.tab = QTableWidget(0, 7)
        self.tab.setHorizontalHeaderLabels(["Type", "Title", "Application no.", "Filed", "Status", "Next action",
                                            "Deadline"])
        self.tab.horizontalHeader().setStretchLastSection(True)
        self.tab.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tab.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tab.doubleClicked.connect(lambda *_: self.edit())
        context_menu(self.tab, [("Edit...", self.edit), ("Delete", self.delete)])
        av.addWidget(self.tab, 1)
        av.addLayout(_row(_btn("Add filing...", self.add, True), _btn("Edit...", self.edit), _btn("Delete", self.delete),
                          _btn("Add the standard Tobofry filings", self.seed)))
        tabs.addTab(a, "Filings and deadlines")
        b = QWidget()
        bv = QVBoxLayout(b)
        f = QFormLayout()
        prof = self.app.cfg.get("ip_profile", {})
        self.pf = {}
        for k, label in PROFILE_FIELDS:
            self.pf[k] = QLineEdit(prof.get(k, "Indian" if k == "nationality" else ("Tobofry" if k == "product" else "")))
            f.addRow(label, self.pf[k])
        bv.addLayout(f)
        bv.addLayout(_row(_btn("Save details", self.save_profile), _btn("Create draft forms (Word)", self.forms, True)))
        bv.addWidget(QLabel("Creates Copyright Form XIV (software) and Trade Mark TM-A (word mark) drafts filled with "
                            "these details. Check everything on the official portal and with your agent before "
                            "filing. Keep PAN/Aadhaar out of these files."))
        self.forms_list = QListWidget()
        self.forms_list.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)))
        file_list_menu(self, self.forms_list, self.refresh)
        bv.addWidget(self.forms_list, 1)
        tabs.addTab(b, "My details and draft forms")
        self.rows = []

    def _dir(self):
        d = config.app_dir() / "ip_drafts"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def refresh(self):
        self.rows = self.app.db.list_ip()
        t = self.tab
        t.setRowCount(len(self.rows))
        today = _dt.date.today()
        for i, r in enumerate(self.rows):
            vals = [r["kind"], r["title"], r["app_no"], r["filed"], r["status"], r["next_action"], r["deadline"]]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v or "")
                if j == 6 and v:
                    try:
                        days = (_dt.date.fromisoformat(v) - today).days
                        it.setText(f"{v}  ({days} days)" if days >= 0 else f"{v}  (OVERDUE)")
                        if days < 0 or days <= 7:
                            it.setForeground(Qt.GlobalColor.red)
                        elif days <= 30:
                            it.setForeground(Qt.GlobalColor.darkYellow)
                    except ValueError:
                        pass
                t.setItem(i, j, it)
        t.resizeColumnsToContents()
        self.forms_list.clear()
        for f in sorted(self._dir().glob("*.docx"), reverse=True):
            it = QListWidgetItem(f.name)
            it.setData(Qt.ItemDataRole.UserRole, str(f))
            self.forms_list.addItem(it)

    def _cur(self):
        i = self.tab.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def add(self):
        d = IPDialog(self)
        if d.exec():
            self.app.db.add_ip(**d.value())
            self.refresh()

    def edit(self):
        r = self._cur()
        if not self.need(r, "Select a filing first."):
            return
        d = IPDialog(self, r)
        if d.exec():
            self.app.db.update_ip(r["id"], **d.value())
            self.refresh()

    def delete(self):
        r = self._cur()
        if not self.need(r, "Select a filing first.") or not _ok(self, f"Delete '{r['title']}'?"):
            return
        self.app.db.delete_ip(r["id"])
        self.refresh()

    def seed(self):
        for kind, title in (("Copyright - software", "TOBOFRY software v1.0"), ("Trade mark - word", "TOBOFRY (Class 9)"),
                            ("Trade mark - logo", "Tobofry logo (Class 9)")):
            self.app.db.add_ip(kind=kind, title=title, status="Planned", next_action="Prepare and file")
        self.refresh()

    def save_profile(self):
        self.app.cfg["ip_profile"] = {k: w.text().strip() for k, w in self.pf.items()}
        config.save_config(self.app.cfg)
        self.app.status("Details saved.")

    def forms(self):
        self.save_profile()
        pr = self.app.cfg["ip_profile"]
        if not self.need(pr.get("name") and pr.get("address"), "Enter at least your full name and address."):
            return
        outs = write_ip_forms(pr, self._dir())
        self.refresh()
        self.app.status(f"Created {len(outs)} draft forms.")
        open_path(self._dir())


def write_ip_forms(pr, folder) -> list[Path]:
    from docx import Document
    from docx.shared import Pt
    folder = Path(folder)
    stamp = f"{_dt.datetime.now():%Y%m%d}"
    name, addr, nat = pr.get("name", ""), pr.get("address", ""), pr.get("nationality", "Indian")
    product, first = pr.get("product", "Tobofry"), pr.get("first_use", "[DD/MM/YYYY]")

    def base(title, sub):
        d = Document()
        d.styles["Normal"].font.name = "Arial"
        d.styles["Normal"].font.size = Pt(11)
        p = d.add_paragraph("DRAFT FOR REVIEW - NOT LEGAL ADVICE. Check the current form, fields and fee on the official "
                            "portal and with a registered agent before filing.")
        p.runs[0].italic = True
        d.add_heading(title, 0)
        d.add_paragraph(sub)
        return d

    def table(d, rows):
        t = d.add_table(rows=0, cols=3)
        t.style = "Table Grid"
        for r in rows:
            c = t.add_row().cells
            for i, v in enumerate(r):
                c[i].text = str(v)

    outs = []
    d = base("FORM XIV - Application for registration of copyright", "Statement of Particulars (Computer Software)")
    table(d, [("1", "Registration No.", "(office use)"),
              ("2", "Name, address and nationality of applicant", f"{name}, {addr}, {nat}"),
              ("3", "Nature of applicant's interest", "Author and owner of the copyright"),
              ("4", "Class and description of the work", f"Computer Software - {product}"),
              ("5", "Title of the work", product.upper()),
              ("6", "Language of the work", "Python 3 (source code); English (interface and documentation)"),
              ("7", "Name, address and nationality of the author", f"{name}, {addr}, {nat}"),
              ("8", "Published or unpublished", "Published"),
              ("9", "Year and country of first publication; publisher", f"{first}, India; {name} (self-published)"),
              ("11", "Owners of the rights; assignments and licences", f"{name} - all rights; none granted"),
              ("15", "Remarks", "Open-source third-party libraries are excluded from this claim; AI-assisted work "
                                "authored under the applicant's creative direction (evidence enclosed).")])
    d.add_paragraph("\nPlace: ____________   Date: ____________   Signature: ____________")
    p1 = folder / f"{stamp}_Copyright_Form_XIV_{re.sub(r'\W+', '_', product)}.docx"
    d.save(str(p1))
    outs.append(p1)
    d = base("FORM TM-A - Application for registration of a trade mark", "Word mark, Class 9")
    table(d, [("1", "Applicant", f"{name}, Individual, {nat}"),
              ("2", "Address", addr),
              ("3", "Agent", pr.get("agent") or "None"),
              ("4", "Type of mark", "Word mark"),
              ("5", "Mark", product.upper()),
              ("6", "Class", "9"),
              ("7", "Goods", "Downloadable computer software; downloadable application software for research project "
                             "management, manuscript editing and checking, literature search, reference management, "
                             "statistical analysis and data visualisation; AI software for research writing and review."),
              ("8", "Use", f"Used since {first} / Proposed to be used"),
              ("9", "Priority claim", "None")])
    d.add_paragraph("\nI claim to be the proprietor of the trade mark shown above and request that it be registered.")
    d.add_paragraph("Place: ____________   Date: ____________   Signature: ____________")
    p2 = folder / f"{stamp}_Trademark_TM-A_{re.sub(r'\W+', '_', product)}.docx"
    d.save(str(p2))
    outs.append(p2)
    return outs


def ip_reminders(db):
    """Daily: notify filings whose deadline is 30, 7 or 1 days away, or overdue (once per day)."""
    today = _dt.date.today()
    for r in db.list_ip():
        if not r["deadline"] or r["status"] in ("Registered / granted", "Abandoned") and not r["next_action"]:
            continue
        try:
            days = (_dt.date.fromisoformat(r["deadline"]) - today).days
        except ValueError:
            continue
        if days in (30, 7, 1, 0) or days < 0:
            when = "TODAY" if days == 0 else (f"in {days} days" if days > 0 else f"{-days} days OVERDUE")
            db.notify(f"IP deadline {when}: {r['title']} - {r['next_action'] or r['status']} ({r['deadline']})",
                      "warning")


# ======================================================================= Language Editor launcher
class LanguagePage(_Page):
    title = "Language Editor"
    sub = "Built-in, offline grammar, spelling, style, paraphrasing, dictionary, synonyms and antonyms. Opens in its " \
          "own window for line-by-line review: approve or reject every suggestion; saved as Word tracked changes."

    def build(self):
        self.ver = self.version_combo()
        f = QFormLayout()
        f.addRow("Manuscript version", self.ver)
        self.v.addLayout(f)
        self.v.addLayout(_row(_btn("Open Language Editor window", self.open_editor, True),
                              _btn("Open a file instead...", self.open_file)))
        info = QTextBrowser()
        info.setHtml("""<h3>What it checks (no internet needed)</h3><ul>
<li><b>Spelling</b> - English dictionary plus 150,000 WordNet words, British and American spellings, scientific terms,
species names, and your own dictionary.</li>
<li><b>Grammar</b> - repeated words, a/an, sentence capitals, commonly confused words (data is/are, fewer/less).</li>
<li><b>Punctuation</b> - spacing, et al., e.g./i.e.</li>
<li><b>Conciseness</b> - wordy phrases, redundancies, noun phrases that should be verbs.</li>
<li><b>Clarity &amp; style</b> - long sentences, passive voice (optional), hedging, informal words, contractions.</li>
<li><b>Numbers &amp; units</b> - number-unit spacing, sentences starting with numerals.</li>
<li><b>Consistency</b> - British or American spelling throughout.</li></ul>
<h3>Tools</h3><ul><li><b>Line-by-line review</b> with Approve / Reject / Edit for every suggestion
(Alt+A, Alt+R, Alt+N).</li><li><b>Paraphrase</b> - offline alternative wordings that keep numbers, citations and
technical terms; optional AI alternatives using your AI setting.</li><li><b>Dictionary</b> - definitions, examples,
synonyms, antonyms, broader and narrower terms (WordNet).</li><li><b>Readability</b> scores.</li>
<li>Saved as a new manuscript version with native Word <b>tracked changes</b>, plus a change log.</li></ul>""")
        self.v.addWidget(info, 1)
        self.windows = []

    def refresh(self):
        self.fill_versions(self.ver)

    def open_editor(self):
        p, path = self.need_project(), self.ver.currentData()
        if not p or not self.need_version(path):
            return
        self._open(path, p)

    def open_file(self):
        f, _ = pick_file(self, "Document", "", "Documents (*.docx *.pdf *.txt)")
        if f:
            proj = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
            self._open(f, proj)

    def _open(self, path, proj):
        from .language_editor import LanguageEditor
        w = LanguageEditor(self.app, path, proj)
        self.windows.append(w)
        w.show()
        w.raise_()
