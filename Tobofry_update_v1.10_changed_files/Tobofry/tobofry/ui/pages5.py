"""Stage 2: Systematic Review & Meta-analysis, PDF Library, Version Comparison, Lab Tools."""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QScrollArea, QSpinBox, QSplitter, QTabWidget, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from .library import pick_file, pick_files
from .. import config
from ..services import lab, lit, meta
from ..store2 import Store2
from .pages2 import Worker, _btn, _ok, _Page, _row
from .widgets import context_menu, open_path


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def store(app):
    if not hasattr(app, "_store2"):
        app._store2 = Store2(app.db)
    return app._store2


def _table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.horizontalHeader().setStretchLastSection(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return t


def _w(layout):
    w = QWidget()
    w.setLayout(layout)
    return w


# ======================================================================= Systematic review
ROB_TOOLS = {
    "RoB 2 (randomised trials)": ["Randomisation process", "Deviations from intended interventions",
                                  "Missing outcome data", "Measurement of the outcome", "Selection of the reported result"],
    "ROBINS-I (non-randomised)": ["Confounding", "Selection of participants", "Classification of interventions",
                                  "Deviations from intended interventions", "Missing data", "Measurement of outcomes",
                                  "Selection of the reported result"],
    "Newcastle-Ottawa (cohort / case-control)": ["Selection", "Comparability", "Outcome / Exposure"],
    "QUADAS-2 (diagnostic accuracy)": ["Patient selection", "Index test", "Reference standard", "Flow and timing"],
}
ROB_LEVELS = ["", "Low", "Some concerns", "High", "No information"]
ROB_COL = {"Low": "#2e7d32", "Some concerns": "#f9a825", "High": "#c62828", "No information": "#9e9e9e"}
FT_REASONS = ["Wrong population", "Wrong intervention", "Wrong comparator", "Wrong outcome", "Wrong study design",
              "Not peer reviewed / abstract only", "Duplicate data", "Language", "Full text not available", "Other"]
MEASURE_COLS = {"MD": ["m1", "sd1", "n1", "m2", "sd2", "n2"], "SMD": ["m1", "sd1", "n1", "m2", "sd2", "n2"],
                "OR": ["e1", "n1", "e2", "n2"], "RR": ["e1", "n1", "e2", "n2"], "RD": ["e1", "n1", "e2", "n2"],
                "GEN": ["est", "lo", "hi", "se", "log"]}
COL_HELP = {"m1": "Mean (intervention)", "sd1": "SD (intervention)", "n1": "N (intervention)", "m2": "Mean (control)",
            "sd2": "SD (control)", "n2": "N (control)", "e1": "Events (intervention)", "e2": "Events (control)",
            "est": "Estimate", "lo": "95% CI lower", "hi": "95% CI upper", "se": "SE (optional)",
            "log": "Ratio? (yes/no)"}


class SystematicReviewPage(_Page):
    title = "Systematic Review & Meta-analysis"
    sub = "Protocol, search and import, de-duplication, title/abstract and full-text screening, PRISMA 2020 diagram, " \
          "data extraction, risk of bias, meta-analysis with forest and funnel plots, and a Word report."

    def build(self):
        self.tabs = QTabWidget()
        self.v.addWidget(self.tabs, 1)
        self.tabs.addTab(self._protocol(), "1. Protocol")
        self.tabs.addTab(self._search(), "2. Search && import")
        self.tabs.addTab(self._screen(), "3. Title/abstract screening")
        self.tabs.addTab(self._fulltext(), "4. Full-text screening")
        self.tabs.addTab(self._extract(), "5. Data extraction")
        self.tabs.addTab(self._rob(), "6. Risk of bias")
        self.tabs.addTab(self._meta(), "7. Meta-analysis")
        self.tabs.addTab(self._prisma(), "8. PRISMA && report")
        self.tabs.currentChanged.connect(lambda *_: self.refresh())
        self.w = Worker(self, lambda r: None)

    # ---------------------------------------------------------------- protocol
    def _protocol(self):
        w = QWidget()
        f = QFormLayout(w)
        self.pr = {}
        for k, label, ph in (("question", "Review question", "e.g. In adults with diabetic foot ulcers, does phage "
                                                             "therapy improve healing compared with standard care?"),
                             ("population", "Population (P)", ""), ("intervention", "Intervention / exposure (I)", ""),
                             ("comparator", "Comparator (C)", ""), ("outcomes", "Outcomes (O)", ""),
                             ("designs", "Study designs", "e.g. randomised controlled trials"),
                             ("include", "Inclusion criteria", ""), ("exclude", "Exclusion criteria", ""),
                             ("fields", "Data extraction fields (comma-separated)",
                              "Country, Design, N, Age, Intervention, Comparator, Follow-up, Outcome, Funding"),
                             ("registration", "Registration (PROSPERO ID)", "")):
            e = QPlainTextEdit() if k in ("question", "include", "exclude") else QLineEdit()
            if isinstance(e, QPlainTextEdit):
                e.setMaximumHeight(60)
                e.setPlaceholderText(ph)
            else:
                e.setPlaceholderText(ph)
            self.pr[k] = e
            f.addRow(label, e)
        f.addRow(_w(_row(_btn("Save protocol", self.save_protocol, True),
                         _btn("Draft PICO with AI from the question", self.ai_pico))))
        return w

    def _protocol_data(self):
        return {k: (e.toPlainText() if isinstance(e, QPlainTextEdit) else e.text()) for k, e in self.pr.items()}

    def save_protocol(self):
        p = self.need_project()
        if p:
            store(self.app).sr_protocol(p["id"], self._protocol_data())
            self.app.status("Protocol saved.")

    def ai_pico(self):
        q = self.pr["question"].toPlainText().strip()
        if not self.need(q, "Write the review question first."):
            return
        client = self.ai()
        if not client:
            return
        from ..core.providers import chat_json

        def job():
            return chat_json(client, "You are a systematic review methodologist.",
                             "From this review question draft PICO elements, study designs, inclusion and exclusion "
                             "criteria, and data extraction fields. Return JSON {population, intervention, comparator, "
                             "outcomes, designs, include, exclude, fields} (strings).\n\nQUESTION: " + q)

        def done(d):
            for k, e in self.pr.items():
                if d.get(k) and not (e.toPlainText() if isinstance(e, QPlainTextEdit) else e.text()).strip():
                    (e.setPlainText if isinstance(e, QPlainTextEdit) else e.setText)(str(d[k]))
            self.app.status("PICO drafted - check and edit it, then save.")
        self.wp = Worker(self, done)
        self.wp.start(job)

    # ---------------------------------------------------------------- search / import
    def _search(self):
        w = QWidget()
        v = QVBoxLayout(w)
        f = QFormLayout()
        self.sq = QLineEdit()
        self.sq.setPlaceholderText('e.g. (phage OR bacteriophage) AND ("diabetic foot" OR "foot ulcer")')
        self.src = {}
        sw = QHBoxLayout()
        for s in ("openalex", "pubmed", "europepmc", "crossref", "semanticscholar"):
            cb = QCheckBox(s)
            cb.setChecked(s in ("pubmed", "openalex", "europepmc"))
            self.src[s] = cb
            sw.addWidget(cb)
        self.y0, self.y1 = QSpinBox(), QSpinBox()
        for sb, v0 in ((self.y0, 2000), (self.y1, _dt.date.today().year)):
            sb.setRange(1900, 2100)
            sb.setValue(v0)
        self.per = QSpinBox()
        self.per.setRange(10, 2000)
        self.per.setValue(200)
        f.addRow("Search string", self.sq)
        f.addRow("Databases", _w(sw))
        f.addRow("Years", _w(_row(self.y0, QLabel("to"), self.y1)))
        f.addRow("Max records per database", self.per)
        v.addLayout(f)
        self.bsearch = _btn("Search and add records", self.search, True)
        v.addLayout(_row(self.bsearch, _btn("Import RIS / BibTeX / CSV file...", self.import_file),
                         _btn("Delete all records...", self.delete_all)))
        self.search_log = QPlainTextEdit()
        self.search_log.setReadOnly(True)
        v.addWidget(QLabel("Search log (keep this for your methods section):"))
        v.addWidget(self.search_log, 1)
        return w

    def search(self):
        p = self.need_project()
        q = self.sq.text().strip()
        srcs = [s for s, cb in self.src.items() if cb.isChecked()]
        if not p or not self.need(q, "Type a search string.") or not self.need(srcs, "Tick a database."):
            return
        y0, y1, per = self.y0.value(), self.y1.value(), self.per.value()

        def job():
            recs, rep = lit.search(q, srcs, y0, y1, per_source=per)
            added, dups = store(self.app).sr_add(p["id"], recs, source=",".join(srcs))
            return rep, added, dups

        def done(r):
            rep, added, dups = r
            self.search_log.appendPlainText(f"{_dt.datetime.now():%Y-%m-%d %H:%M} | '{q}' | years {y0}-{y1} | " +
                                            "; ".join(f"{k}: {v}" for k, v in rep.items()) +
                                            f" | added {added}, duplicates {dups}")
            self.refresh()
        self.ws = Worker(self, done, button=self.bsearch)
        self.ws.start(job)

    def import_file(self):
        p = self.need_project()
        if not p:
            return
        f, _ = pick_file(self, "Records file", "", "Records (*.ris *.txt *.bib *.nbib *.csv)")
        if not f:
            return
        from ..services import refs
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        if f.lower().endswith(".bib"):
            recs = refs.from_bibtex(text)
        elif f.lower().endswith(".csv"):
            import csv
            import io
            recs = []
            for r in csv.DictReader(io.StringIO(text)):
                low = {k.lower().strip(): v for k, v in r.items() if k}
                recs.append({"title": low.get("title", ""), "abstract": low.get("abstract", ""),
                             "authors": low.get("authors", low.get("author", "")),
                             "year": low.get("year", low.get("publication year", "")),
                             "journal": low.get("journal", low.get("source title", "")), "doi": low.get("doi", "")})
        else:
            recs = refs.from_ris(text)
        added, dups = store(self.app).sr_add(p["id"], recs, source=Path(f).name)
        self.search_log.appendPlainText(f"{_dt.datetime.now():%Y-%m-%d %H:%M} | imported {Path(f).name} | "
                                        f"added {added}, duplicates {dups}")
        self.refresh()

    def delete_all(self):
        p = self.need_project()
        if p and _ok(self, "Delete ALL screening records of this project?"):
            for r in store(self.app).sr_list(p["id"]):
                store(self.app).sr_delete(r["id"])
            self.refresh()

    # ---------------------------------------------------------------- title/abstract screening
    def _screen(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.ta_prog = QLabel("")
        self.ta_prog.setStyleSheet("font-weight:bold;")
        v.addWidget(self.ta_prog)
        self.ta_view = QTextBrowser()
        v.addWidget(self.ta_view, 1)
        self.ta_reason = QLineEdit()
        self.ta_reason.setPlaceholderText("Reason (optional for title/abstract exclusions)")
        v.addWidget(self.ta_reason)
        v.addLayout(_row(_btn("Include (I)", lambda: self.ta_decide("include"), True),
                         _btn("Exclude (E)", lambda: self.ta_decide("exclude")),
                         _btn("Maybe (M)", lambda: self.ta_decide("maybe")),
                         _btn("◀ Back", lambda: self.ta_move(-1)), _btn("Skip ▶", lambda: self.ta_move(1)),
                         _btn("AI suggestions for undecided", self.ai_screen)))
        self.ta_only = QCheckBox("Show only undecided records")
        self.ta_only.setChecked(True)
        self.ta_only.toggled.connect(lambda *_: self.ta_load())
        v.addWidget(self.ta_only)
        v.addWidget(QLabel("AI suggestions are hints only: every decision is yours. Keyboard: I, E, M."))
        self.ta_rows, self.ta_i = [], 0
        for key, dec in (("I", "include"), ("E", "exclude"), ("M", "maybe")):
            from PySide6.QtGui import QKeySequence, QShortcut
            QShortcut(QKeySequence(key), w, activated=lambda d=dec: self.ta_decide(d))
        return w

    def ta_load(self):
        p = self.app.current_pid
        rows = store(self.app).sr_list(p, "ta") if p else []
        self.ta_all = rows
        self.ta_rows = [r for r in rows if not self.ta_only.isChecked() or r["ta_decision"] in ("", "maybe")]
        self.ta_i = min(self.ta_i, max(0, len(self.ta_rows) - 1))
        self.ta_show()

    def ta_show(self):
        done = sum(1 for r in getattr(self, "ta_all", []) if r["ta_decision"] in ("include", "exclude"))
        tot = len(getattr(self, "ta_all", []))
        if not self.ta_rows:
            self.ta_prog.setText(f"{done} of {tot} records decided." + (" All done!" if tot else
                                                                        " Add records in '2. Search & import'."))
            self.ta_view.clear()
            return
        r = self.ta_rows[self.ta_i]
        self.ta_prog.setText(f"Record {self.ta_i + 1} of {len(self.ta_rows)} shown · {done} of {tot} decided · "
                             f"current decision: {r['ta_decision'] or 'none'}")
        hint = ""
        if r["ai_hint"]:
            try:
                h = json.loads(r["ai_hint"])
                col = {"include": "#2e7d32", "exclude": "#c62828"}.get(h.get("decision"), "#f9a825")
                hint = f"<p style='color:{col}'><b>AI hint: {h.get('decision', '')}</b> - {_esc(h.get('reason', ''))}</p>"
            except ValueError:
                pass
        crit = store(self.app).sr_protocol(self.app.current_pid)
        crit_h = (f"<p style='color:#555;font-size:9pt'><b>Include:</b> {_esc(crit.get('include', ''))}<br>"
                  f"<b>Exclude:</b> {_esc(crit.get('exclude', ''))}</p>") if crit else ""
        self.ta_view.setHtml(f"<h3>{_esc(r['title'])}</h3><p><i>{_esc(r['authors'][:200])}</i> ({r['year']}) "
                             f"{_esc(r['journal'])} {('· doi:' + r['doi']) if r['doi'] else ''}</p>{hint}"
                             f"<p style='font-size:11pt'>{_esc(r['abstract'] or '(no abstract)')}</p>{crit_h}")

    def ta_move(self, d):
        if self.ta_rows:
            self.ta_i = max(0, min(len(self.ta_rows) - 1, self.ta_i + d))
            self.ta_show()

    def ta_decide(self, dec):
        if not self.ta_rows or self.tabs.currentIndex() != 2:
            return
        r = self.ta_rows[self.ta_i]
        store(self.app).sr_update(r["id"], ta_decision=dec, ta_reason=self.ta_reason.text().strip())
        self.ta_reason.clear()
        keep = self.ta_i
        self.ta_load()
        if not self.ta_only.isChecked():
            self.ta_i = min(keep + 1, len(self.ta_rows) - 1)
        self.ta_show()

    def ai_screen(self):
        p = self.need_project()
        if not p:
            return
        crit = store(self.app).sr_protocol(p["id"])
        if not self.need(crit.get("include") or crit.get("question"), "Save the protocol (question and criteria) first."):
            return
        client = self.ai()
        if not client:
            return
        rows = [r for r in store(self.app).sr_list(p["id"], "ta") if not r["ta_decision"] and not r["ai_hint"]]
        if not self.need(rows, "No undecided records without a hint."):
            return
        from ..core.providers import chat_json
        st = store(self.app)

        def job():
            n = 0
            for i in range(0, len(rows), 10):
                batch = rows[i:i + 10]
                items = "\n\n".join(f"ID {r['id']}: {r['title']}\n{(r['abstract'] or '')[:1500]}" for r in batch)
                d = chat_json(client, "You screen records for a systematic review. Be inclusive when unsure.",
                              f"QUESTION: {crit.get('question', '')}\nINCLUDE: {crit.get('include', '')}\nEXCLUDE: "
                              f"{crit.get('exclude', '')}\n\nRECORDS:\n{items}\n\nFor each record return JSON "
                              '{"records":[{"id":int,"decision":"include|exclude|maybe","reason":str}]}')
                for x in d.get("records", []):
                    if any(r["id"] == x.get("id") for r in batch):
                        st.sr_update(x["id"], ai_hint=json.dumps({"decision": x.get("decision"),
                                                                  "reason": x.get("reason", "")}))
                        n += 1
                self.wa.sig.log.emit(f"{min(i + 10, len(rows))} of {len(rows)} records")
            return n
        self.wa = Worker(self, lambda n: (self.app.status(f"AI hints added to {n} records."), self.ta_load()))
        self.wa.sig.log.connect(lambda m: self.app.status("AI screening: " + m))
        self.wa.start(job)

    # ---------------------------------------------------------------- full-text screening
    def _fulltext(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.ft = _table(["Title", "Year", "Retrieved", "Decision", "Reason", "DOI"])
        self.ft.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ft.doubleClicked.connect(lambda *_: self.ft_open())
        v.addWidget(self.ft, 1)
        self.ft_reason = QComboBox()
        self.ft_reason.addItems(FT_REASONS)
        self.ft_reason.setEditable(True)
        v.addLayout(_row(_btn("Include", lambda: self.ft_decide("include"), True), QLabel("Exclude reason:"),
                         self.ft_reason, _btn("Exclude", lambda: self.ft_decide("exclude")),
                         _btn("Mark not retrieved", self.ft_notret), _btn("Open DOI / full text", self.ft_open)))
        return w

    def ft_load(self):
        p = self.app.current_pid
        self.ft_rows = store(self.app).sr_list(p, "ft") if p else []
        t = self.ft
        t.setRowCount(len(self.ft_rows))
        for i, r in enumerate(self.ft_rows):
            for j, val in enumerate([r["title"], r["year"], "yes" if r["retrieved"] else "NO", r["ft_decision"],
                                     r["ft_reason"], r["doi"]]):
                t.setItem(i, j, QTableWidgetItem(str(val or "")))
        t.resizeColumnsToContents()
        t.setColumnWidth(0, 420)

    def _ft_sel(self):
        return [self.ft_rows[i.row()] for i in self.ft.selectionModel().selectedRows()] if hasattr(self, "ft_rows") else []

    def ft_decide(self, dec):
        sel = self._ft_sel()
        if not self.need(sel, "Select one or more records."):
            return
        for r in sel:
            store(self.app).sr_update(r["id"], ft_decision=dec, retrieved=1,
                                      ft_reason=self.ft_reason.currentText() if dec == "exclude" else "")
        self.ft_load()

    def ft_notret(self):
        for r in self._ft_sel():
            store(self.app).sr_update(r["id"], retrieved=0, ft_decision="", ft_reason="")
        self.ft_load()

    def ft_open(self):
        import webbrowser
        for r in self._ft_sel()[:3]:
            webbrowser.open(f"https://doi.org/{r['doi']}" if r["doi"] else
                            f"https://scholar.google.com/scholar?q={r['title']}")

    # ---------------------------------------------------------------- extraction
    def _extract(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("One row per included study. Columns come from the protocol's extraction fields. "
                           "Type directly in the cells; changes are saved automatically."))
        self.ex = QTableWidget(0, 1)
        self.ex.itemChanged.connect(self._ex_changed)
        v.addWidget(self.ex, 1)
        v.addLayout(_row(_btn("AI pre-fill empty cells from abstracts", self.ai_extract),
                         _btn("Export to Excel", self.ex_export)))
        return w

    def _fields(self):
        p = store(self.app).sr_protocol(self.app.current_pid) if self.app.current_pid else {}
        f = [x.strip() for x in (p.get("fields") or "Country, Design, N, Intervention, Comparator, Outcome").split(",")]
        return [x for x in f if x]

    def ex_load(self):
        p = self.app.current_pid
        self.ex_rows = store(self.app).sr_list(p, "included") if p else []
        fields = self._fields()
        self._ex_loading = True
        t = self.ex
        t.setColumnCount(len(fields) + 1)
        t.setHorizontalHeaderLabels(["Study"] + fields)
        t.setRowCount(len(self.ex_rows))
        for i, r in enumerate(self.ex_rows):
            data = json.loads(r["extraction"] or "{}")
            it = QTableWidgetItem(_study_label(r))
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            t.setItem(i, 0, it)
            for j, f in enumerate(fields, 1):
                t.setItem(i, j, QTableWidgetItem(str(data.get(f, ""))))
        t.resizeColumnsToContents()
        self._ex_loading = False

    def _ex_changed(self, item):
        if getattr(self, "_ex_loading", False) or item.column() == 0:
            return
        r = self.ex_rows[item.row()]
        data = json.loads(r["extraction"] or "{}")
        data[self.ex.horizontalHeaderItem(item.column()).text()] = item.text()
        r["extraction"] = json.dumps(data)
        store(self.app).sr_update(r["id"], extraction=r["extraction"])

    def ai_extract(self):
        client = self.ai()
        rows = getattr(self, "ex_rows", [])
        if not client or not self.need(rows, "No included studies yet (finish full-text screening)."):
            return
        fields = self._fields()
        from ..core.providers import chat_json
        st = store(self.app)

        def job():
            for r in rows:
                data = json.loads(r["extraction"] or "{}")
                missing = [f for f in fields if not str(data.get(f, "")).strip()]
                if not missing or not r["abstract"]:
                    continue
                d = chat_json(client, "You extract data for a systematic review. Use only the text given; write "
                                      "'NR' when not reported.",
                              f"FIELDS: {', '.join(missing)}\nTITLE: {r['title']}\nABSTRACT: {r['abstract']}\n"
                              'Return JSON {"values": {field: value}}')
                for f in missing:
                    v = (d.get("values") or {}).get(f)
                    if v not in (None, ""):
                        data[f] = f"{v} (AI, check)"
                st.sr_update(r["id"], extraction=json.dumps(data))
            return True
        self.wx = Worker(self, lambda _: self.ex_load())
        self.wx.start(job)

    def ex_export(self):
        rows = getattr(self, "ex_rows", [])
        if not self.need(rows, "No included studies yet."):
            return
        import pandas as pd
        fields = self._fields()
        df = pd.DataFrame([{"Study": _study_label(r), "DOI": r["doi"], **{f: json.loads(r["extraction"] or "{}").get(f, "")
                                                                          for f in fields}} for r in rows])
        out = self.folder("systematic_review") / f"{_dt.datetime.now():%Y%m%d_%H%M}_extraction.xlsx"
        df.to_excel(out, index=False)
        open_path(out)

    # ---------------------------------------------------------------- risk of bias
    def _rob(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.rob_tool = QComboBox()
        self.rob_tool.addItems(list(ROB_TOOLS))
        self.rob_tool.currentTextChanged.connect(lambda *_: self.rob_load())
        v.addLayout(_row(QLabel("Tool:"), self.rob_tool, _btn("Traffic-light and summary plots", self.rob_plot)))
        self.rob = QTableWidget(0, 1)
        v.addWidget(self.rob, 1)
        v.addWidget(QLabel("Choose a judgement in each cell. Overall = worst domain (you can override it)."))
        return w

    def rob_load(self):
        p = self.app.current_pid
        self.rob_rows = store(self.app).sr_list(p, "included") if p else []
        doms = ROB_TOOLS[self.rob_tool.currentText()] + ["Overall"]
        t = self.rob
        t.clear()
        t.setColumnCount(len(doms) + 1)
        t.setHorizontalHeaderLabels(["Study"] + doms)
        t.setRowCount(len(self.rob_rows))
        for i, r in enumerate(self.rob_rows):
            data = json.loads(r["rob"] or "{}").get(self.rob_tool.currentText(), {})
            t.setItem(i, 0, QTableWidgetItem(_study_label(r)))
            for j, d in enumerate(doms, 1):
                cb = QComboBox()
                cb.addItems(ROB_LEVELS)
                cb.setCurrentText(data.get(d, ""))
                cb.currentTextChanged.connect(lambda val, row=i, dom=d: self._rob_set(row, dom, val))
                t.setCellWidget(i, j, cb)
        t.resizeColumnsToContents()

    def _rob_set(self, row, dom, val):
        r = self.rob_rows[row]
        allr = json.loads(r["rob"] or "{}")
        tool = self.rob_tool.currentText()
        cur = allr.get(tool, {})
        cur[dom] = val
        if dom != "Overall":
            doms = ROB_TOOLS[tool]
            vals = [cur.get(d, "") for d in doms]
            worst = "High" if "High" in vals else ("Some concerns" if "Some concerns" in vals else
                                                  ("Low" if all(v == "Low" for v in vals) else ""))
            if worst:
                cur["Overall"] = worst
                cb = self.rob.cellWidget(row, len(doms) + 1)
                if cb:
                    cb.blockSignals(True)
                    cb.setCurrentText(worst)
                    cb.blockSignals(False)
        allr[tool] = cur
        r["rob"] = json.dumps(allr)
        store(self.app).sr_update(r["id"], rob=r["rob"])

    def rob_plot(self):
        rows = getattr(self, "rob_rows", [])
        if not self.need(rows, "No included studies yet."):
            return
        tool = self.rob_tool.currentText()
        out = self.folder("systematic_review") / f"{_dt.datetime.now():%Y%m%d_%H%M}_risk_of_bias.png"
        rob_plot(rows, tool, out)
        open_path(out)

    # ---------------------------------------------------------------- meta-analysis
    def _meta(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.measure = QComboBox()
        for k, d in meta.MEASURES.items():
            self.measure.addItem(f"{k} - {d}", k)
        self.measure.currentIndexChanged.connect(lambda *_: self.ma_load())
        self.model = QComboBox()
        self.model.addItems(["random", "fixed"])
        self.outcome = QLineEdit()
        self.outcome.setPlaceholderText("Outcome name (e.g. Complete healing at 12 weeks)")
        v.addLayout(_row(QLabel("Effect measure:"), self.measure, QLabel("Model:"), self.model, self.outcome))
        self.ma = QTableWidget(0, 1)
        self.ma.setMinimumHeight(140)
        self.ma_out = QTextBrowser()
        self.ma_img = QLabel()
        self.ma_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sc = QScrollArea()
        sc.setWidget(self.ma_img)
        sc.setWidgetResizable(True)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.ma_out)
        split.addWidget(sc)
        split.setSizes([380, 820])
        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.addWidget(self.ma)
        vsplit.addWidget(split)
        vsplit.setSizes([220, 420])
        v.addWidget(vsplit, 1)
        v.addLayout(_row(_btn("Add a row", self.ma_add), _btn("Run meta-analysis", self.run_meta, True),
                         _btn("Open plots folder", lambda: self.need_project() and open_path(self.folder("systematic_review")))))
        return w

    def ma_load(self):
        p = self.app.current_pid
        rows = store(self.app).sr_list(p, "included") if p else []
        m = self.measure.currentData()
        cols = MEASURE_COLS[m]
        t = self.ma
        old = self._ma_values() if t.rowCount() and getattr(self, "_ma_measure", None) == m else {}
        t.clear()
        t.setColumnCount(len(cols) + 2)
        t.setHorizontalHeaderLabels(["Study", "Subgroup"] + [COL_HELP[c] for c in cols])
        names = [_study_label(r) for r in rows] or list(old) or [""]
        t.setRowCount(len(names))
        for i, n in enumerate(names):
            t.setItem(i, 0, QTableWidgetItem(n))
            vals = old.get(n, {})
            t.setItem(i, 1, QTableWidgetItem(vals.get("subgroup", "")))
            for j, c in enumerate(cols, 2):
                t.setItem(i, j, QTableWidgetItem(str(vals.get(c, ""))))
        t.resizeColumnsToContents()
        self._ma_measure = m

    def ma_add(self):
        self.ma.setRowCount(self.ma.rowCount() + 1)

    def _ma_values(self):
        m = getattr(self, "_ma_measure", self.measure.currentData())
        cols = MEASURE_COLS[m]
        out = {}
        for i in range(self.ma.rowCount()):
            name = self.ma.item(i, 0).text().strip() if self.ma.item(i, 0) else ""
            if not name:
                continue
            row = {"subgroup": self.ma.item(i, 1).text() if self.ma.item(i, 1) else ""}
            for j, c in enumerate(cols, 2):
                it = self.ma.item(i, j)
                row[c] = it.text().strip() if it else ""
            out[name] = row
        return out

    def run_meta(self):
        if not self.need_project():
            return
        m = self.measure.currentData()
        studies, skipped = [], []
        for name, row in self._ma_values().items():
            try:
                yi, vi = meta.effect(m, row)
                if vi <= 0:
                    raise ValueError
                studies.append(meta.Study(name, yi, vi, row.get("subgroup", "")))
            except Exception:
                skipped.append(name)
        if not self.need(len(studies) >= 2, "Enter data for at least two studies."):
            return
        res = meta.pool(studies, self.model.currentText(), m)
        eg = meta.egger(studies)
        d = self.folder("systematic_review")
        stamp = f"{_dt.datetime.now():%Y%m%d_%H%M%S}"
        fp = meta.forest_plot(studies, res, m, d / f"{stamp}_forest.png", self.outcome.text().strip())
        meta.funnel_plot(studies, res, m, d / f"{stamp}_funnel.png")
        self.last_meta = (studies, res, m, eg, fp, d / f"{stamp}_funnel.png", self.outcome.text().strip())
        txt = meta.summary_text(res, m, eg)
        subs = {}
        for s in studies:
            if s.subgroup:
                subs.setdefault(s.subgroup, []).append(s)
        sub_txt = ""
        if len(subs) >= 2:
            sub_txt = "<h4>Subgroups</h4><ul>" + "".join(
                f"<li><b>{_esc(g)}</b>: {meta.summary_text(meta.pool(ss, self.model.currentText(), m), m)}</li>"
                for g, ss in subs.items() if len(ss) >= 2) + "</ul>"
        self.ma_out.setHtml(f"<h3>Result</h3><p>{_esc(txt)}</p>{sub_txt}" +
                            (f"<p style='color:#c62828'>Skipped (incomplete data): {_esc(', '.join(skipped))}</p>"
                             if skipped else "") +
                            "<p style='color:#555'>Check the effect direction labels on the plot. For ratios, estimates "
                            "are shown back-transformed.</p>")
        self.ma_img.setPixmap(QPixmap(str(fp)).scaledToWidth(max(600, self.ma_img.parent().width() - 20),
                                                              Qt.TransformationMode.SmoothTransformation))

    # ---------------------------------------------------------------- PRISMA / report
    def _prisma(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.pc = QTextBrowser()
        v.addWidget(self.pc)
        v.addLayout(_row(_btn("Draw PRISMA 2020 diagram", self.draw_prisma, True),
                         _btn("Create Word report (methods, PRISMA, tables, plots)", self.report)))
        self.p_img = QLabel()
        sc = QScrollArea()
        sc.setWidget(self.p_img)
        sc.setWidgetResizable(True)
        v.addWidget(sc, 2)
        return w

    def prisma_load(self):
        p = self.app.current_pid
        if not p:
            self.pc.setHtml("<p>Open a project first.</p>")
            return
        c = store(self.app).prisma_counts(p)
        self.pc.setHtml(
            f"<p>Identified <b>{c['identified']}</b> · duplicates {c['duplicates']} · screened {c['screened']} "
            f"(undecided {c['undecided_ta']}) · excluded at title/abstract {c['excluded_ta']} · sought {c['sought']} · "
            f"not retrieved {c['not_retrieved']} · assessed {c['assessed']} · excluded at full text "
            f"{sum(c['excluded_ft'].values())} · <b>included {c['included']}</b></p>")

    def draw_prisma(self):
        p = self.need_project()
        if not p:
            return
        out = self.folder("systematic_review") / f"{_dt.datetime.now():%Y%m%d_%H%M}_PRISMA.png"
        meta.prisma_diagram(store(self.app).prisma_counts(p["id"]), out)
        self.p_img.setPixmap(QPixmap(str(out)).scaledToWidth(640, Qt.TransformationMode.SmoothTransformation))
        return out

    def report(self):
        p = self.need_project()
        if not p:
            return
        out = write_sr_report(self.app, p, self.draw_prisma(), getattr(self, "last_meta", None),
                              self.search_log.toPlainText(), self.rob_tool.currentText())
        self.app.status(f"Saved {out.name}")
        open_path(out)

    # ---------------------------------------------------------------- refresh
    def refresh(self):
        if not self.app.current_pid:
            return
        p = store(self.app).sr_protocol(self.app.current_pid)
        for k, e in self.pr.items():
            val = p.get(k, "")
            cur = e.toPlainText() if isinstance(e, QPlainTextEdit) else e.text()
            if val and not cur:
                (e.setPlainText if isinstance(e, QPlainTextEdit) else e.setText)(val)
        i = self.tabs.currentIndex()
        if i == 2:
            self.ta_load()
        elif i == 3:
            self.ft_load()
        elif i == 4:
            self.ex_load()
        elif i == 5:
            self.rob_load()
        elif i == 6 and not self.ma.rowCount():
            self.ma_load()
        elif i == 7:
            self.prisma_load()


def _study_label(r):
    a = (r.get("authors") or "").split(";")[0].strip()
    fam = a.split(",")[0] if "," in a else (a.split()[-1] if a.split() else "Study")
    return f"{fam} {r.get('year') or ''}".strip() + (f" #{r['id']}" if not r.get("year") else "")


def rob_plot(rows, tool, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    doms = ROB_TOOLS[tool] + ["Overall"]
    fig, axes = plt.subplots(1, 2, figsize=(12, 1.5 + 0.35 * len(rows)), dpi=180,
                             gridspec_kw={"width_ratios": [1.3, 1]})
    ax = axes[0]
    for i, r in enumerate(rows):
        data = json.loads(r["rob"] or "{}").get(tool, {})
        y = len(rows) - i
        ax.text(-0.5, y, _study_label(r), ha="right", va="center", fontsize=8)
        for j, d in enumerate(doms):
            v = data.get(d, "")
            ax.scatter(j, y, s=180, color=ROB_COL.get(v, "#e0e0e0"), edgecolor="#555")
            ax.text(j, y, {"Low": "+", "Some concerns": "-", "High": "x", "No information": "?"}.get(v, ""),
                    ha="center", va="center", color="white", fontsize=8, fontweight="bold")
    ax.set_xticks(range(len(doms)))
    ax.set_xticklabels([f"D{k + 1}" if d != "Overall" else "Overall" for k, d in enumerate(doms)], fontsize=8)
    ax.set_yticks([])
    ax.set_xlim(-0.6, len(doms) - 0.4)
    ax.set_ylim(0.3, len(rows) + 0.7)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_title(f"{tool}: traffic-light plot", fontsize=9)
    ax2 = axes[1]
    for k, d in enumerate(doms):
        vals = [json.loads(r["rob"] or "{}").get(tool, {}).get(d, "") for r in rows]
        left = 0
        for lev in ("Low", "Some concerns", "High", "No information"):
            share = vals.count(lev) / max(1, len(vals)) * 100
            ax2.barh(len(doms) - k, share, left=left, color=ROB_COL[lev], edgecolor="white")
            left += share
    ax2.set_yticks(range(len(doms), 0, -1))
    ax2.set_yticklabels([f"D{k + 1} {d}" if d != "Overall" else d for k, d in enumerate(doms)], fontsize=7)
    ax2.set_xlim(0, 100)
    ax2.set_xlabel("% of studies", fontsize=8)
    ax2.set_title("Summary", fontsize=9)
    from matplotlib.patches import Patch
    ax2.legend(handles=[Patch(color=c, label=l) for l, c in ROB_COL.items()], fontsize=7, loc="lower right")
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


def write_sr_report(app, project, prisma_png, last_meta, search_log, rob_tool):
    from docx import Document
    from docx.shared import Inches
    st = store(app)
    pr = st.sr_protocol(project["id"])
    c = st.prisma_counts(project["id"])
    inc = st.sr_list(project["id"], "included")
    d = Document()
    d.add_heading(f"Systematic review report - {project['name']}", 0)
    d.add_paragraph(f"Created by Tobofry on {_dt.date.today():%d %B %Y}. Check all text, numbers and judgements before use.")
    d.add_heading("Protocol", 1)
    for k, lab_ in (("question", "Question"), ("population", "Population"), ("intervention", "Intervention"),
                    ("comparator", "Comparator"), ("outcomes", "Outcomes"), ("designs", "Designs"),
                    ("include", "Inclusion criteria"), ("exclude", "Exclusion criteria"),
                    ("registration", "Registration")):
        if pr.get(k):
            d.add_paragraph(f"{lab_}: {pr[k]}")
    d.add_heading("Methods (draft)", 1)
    d.add_paragraph(f"Records were identified from bibliographic databases (search log below). After removing "
                    f"{c['duplicates']} duplicates, {c['screened']} records were screened by title and abstract and "
                    f"{c['assessed']} full-text reports were assessed for eligibility. Risk of bias was assessed with "
                    f"{rob_tool}. Meta-analysis used inverse-variance weighting"
                    + (f" with a {'DerSimonian-Laird random-effects' if last_meta and last_meta[1]['model'] == 'random' else 'fixed-effect'} model"
                       if last_meta else "") + "; heterogeneity was quantified with I² and τ².")
    if search_log.strip():
        d.add_heading("Search log", 2)
        for line in search_log.splitlines():
            d.add_paragraph(line, style="List Bullet")
    d.add_heading("Study selection (PRISMA 2020)", 1)
    d.add_paragraph(f"{c['identified']} records identified; {c['duplicates']} duplicates removed; {c['screened']} "
                    f"screened; {c['excluded_ta']} excluded; {c['sought']} reports sought; {c['not_retrieved']} not "
                    f"retrieved; {c['assessed']} assessed; {sum(c['excluded_ft'].values())} excluded "
                    f"({'; '.join(f'{k}: {v}' for k, v in c['excluded_ft'].items()) or 'none'}); {c['included']} included.")
    if prisma_png and Path(prisma_png).exists():
        d.add_picture(str(prisma_png), width=Inches(5.8))
    if inc:
        d.add_heading("Characteristics of included studies", 1)
        fields = [x.strip() for x in (pr.get("fields") or "").split(",") if x.strip()][:7]
        t = d.add_table(rows=1, cols=len(fields) + 1)
        t.style = "Table Grid"
        for cell, h in zip(t.rows[0].cells, ["Study"] + fields):
            cell.text = h
        for r in inc:
            data = json.loads(r["extraction"] or "{}")
            row = t.add_row().cells
            row[0].text = _study_label(r)
            for j, f in enumerate(fields, 1):
                row[j].text = str(data.get(f, ""))
        rp = Path(project["folder"]) / "systematic_review" / "_rob_for_report.png"
        rp.parent.mkdir(parents=True, exist_ok=True)
        rob_plot(inc, rob_tool, rp)
        d.add_heading("Risk of bias", 1)
        d.add_picture(str(rp), width=Inches(6.3))
    if last_meta:
        studies, res, m, eg, fp, fun, outcome = last_meta
        d.add_heading(f"Meta-analysis{': ' + outcome if outcome else ''}", 1)
        d.add_paragraph(meta.summary_text(res, m, eg))
        d.add_picture(str(fp), width=Inches(6.3))
        d.add_picture(str(fun), width=Inches(4.2))
    out = Path(project["folder"]) / "systematic_review" / f"{_dt.datetime.now():%Y%m%d_%H%M}_systematic_review_report.docx"
    d.save(str(out))
    return out


# ======================================================================= PDF Library
class PDFLibraryPage(_Page):
    title = "PDF Library"
    sub = "Keep the project's papers in one place, search inside every page, and ask questions answered from the " \
          "papers with page numbers. Search works offline; AI answers use your AI setting."

    def build(self):
        split = QSplitter(Qt.Orientation.Horizontal)
        self.v.addWidget(split, 1)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addLayout(_row(_btn("Add PDFs...", self.add, True), _btn("Add a folder...", self.add_folder),
                          _btn("Find full text...", self.find_full_text)))
        self.docs = QListWidget()
        self.docs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.docs.itemDoubleClicked.connect(lambda it: open_path(it.data(Qt.ItemDataRole.UserRole)["path"]))
        context_menu(self.docs, [("Open", lambda: self._cur() and open_path(self._cur()["path"])),
                                 ("Rename title...", self.rename), ("Remove from library", self.remove)])
        lv.addWidget(QLabel("Papers (select some to limit questions to them):"))
        lv.addWidget(self.docs, 1)
        split.addWidget(left)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Ask a question or type search words, e.g. 'What MIC values were reported for "
                                  "ciprofloxacin?'")
        self.q.returnPressed.connect(self.ask)
        rv.addWidget(self.q)
        rv.addLayout(_row(_btn("Search pages", self.search), _btn("Ask (answer with page citations)", self.ask, True)))
        self.ans = QTextBrowser()
        self.ans.setOpenLinks(False)
        self.ans.anchorClicked.connect(self._open_link)
        rv.addWidget(self.ans, 1)
        split.addWidget(right)
        split.setSizes([360, 800])
        self.w = Worker(self, self._answer)

    def refresh(self):
        self.docs.clear()
        if not self.app.current_pid:
            return
        for d in store(self.app).pdf_list(self.app.current_pid):
            it = QListWidgetItem(f"{d['title']}  ({d['pages']} pages)")
            it.setData(Qt.ItemDataRole.UserRole, d)
            self.docs.addItem(it)

    def _cur(self):
        it = self.docs.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _sel_ids(self):
        return [it.data(Qt.ItemDataRole.UserRole)["id"] for it in self.docs.selectedItems()]

    def add(self):
        fs, _ = pick_files(self, "PDFs", "", "PDF (*.pdf)")
        self._add(fs)

    def find_full_text(self):
        from PySide6.QtWidgets import QInputDialog
        txt, ok = QInputDialog.getText(self, "Find full text", "DOI or title of the paper:")
        if ok and txt.strip():
            from .fulltext_dialog import find_full_text
            ref = {"doi": txt.strip()} if txt.strip().lower().startswith(("10.", "doi:", "https://doi.org")) else \
                {"title": txt.strip()}
            self._ftd = find_full_text(self.app, ref, self)
            self._ftd.finished.connect(lambda *_: self.refresh())

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder with PDFs")
        if d:
            self._add([str(p) for p in Path(d).rglob("*.pdf")])

    def _add(self, files):
        p = self.need_project()
        if not p or not files:
            return
        dest = self.folder("pdf_library")
        st = store(self.app)

        def job():
            import shutil
            from pypdf import PdfReader
            n = 0
            for f in files:
                try:
                    tgt = dest / Path(f).name
                    if not tgt.exists():
                        shutil.copy2(f, tgt)
                    rd = PdfReader(str(tgt))
                    pages = [(pg.extract_text() or "") for pg in rd.pages]
                    title = (rd.metadata.title if rd.metadata and rd.metadata.title else "") or Path(f).stem
                    doi = re.search(r"10\.\d{4,9}/[^\s\"<>]+", " ".join(pages[:2]))
                    st.pdf_add(p["id"], tgt, title.strip()[:200], pages, doi.group(0).rstrip(".,;)") if doi else "")
                    n += 1
                    self.wadd.sig.log.emit(f"Added {Path(f).name} ({len(pages)} pages)")
                except Exception as e:
                    self.wadd.sig.log.emit(f"Could not read {Path(f).name}: {e}")
            return n
        self.wadd = Worker(self, lambda n: (self.app.status(f"{n} PDFs added."), self.refresh()))
        self.wadd.sig.log.connect(self.app.status)
        self.wadd.start(job)

    def rename(self):
        d = self._cur()
        if d:
            t, ok = QInputDialog.getText(self, "Title", "Title:", text=d["title"])
            if ok and t.strip():
                self.app.db._x("UPDATE pdf_docs SET title=? WHERE id=?", (t.strip(), d["id"]))
                self.refresh()

    def remove(self):
        d = self._cur()
        if d and _ok(self, f"Remove '{d['title']}' from the library? (The PDF file stays in the project folder.)"):
            store(self.app).pdf_delete(d["id"])
            self.refresh()

    def search(self):
        p = self.need_project()
        q = self.q.text().strip()
        if not p or not self.need(q, "Type search words or a question."):
            return
        hits = store(self.app).pdf_search(p["id"], q, self._sel_ids() or None)
        self.ans.setHtml(self._hits_html(hits, "Matching pages") if hits else "<p>No matching pages.</p>")

    def _hits_html(self, hits, title):
        h = [f"<h3>{title}</h3>"]
        for i, x in enumerate(hits, 1):
            h.append(f"<p><b>[{i}] <a href='open:{x['doc_id']}:{x['page']}'>{_esc(x['title'])}, p. {x['page']}</a></b>"
                     f"<br>{_esc(x['passage'])}</p>")
        return "".join(h)

    def ask(self):
        p = self.need_project()
        q = self.q.text().strip()
        if not p or not self.need(q, "Type a question."):
            return
        hits = store(self.app).pdf_search(p["id"], q, self._sel_ids() or None, limit=8)
        if not self.need(hits, "No pages in the library match this question. Add PDFs or rephrase."):
            return
        try:
            client = self.app.make_client(confidential=bool(p["confidential"]))
        except Exception:
            client = None
        if client is None:
            self.ans.setHtml("<p><b>No AI is set up</b>, so here are the most relevant passages (offline):</p>"
                             + self._hits_html(hits, "Relevant passages"))
            return
        from ..core.providers import chat_json
        ctx = "\n\n".join(f"[{i}] ({x['title']}, p. {x['page']}): {x['passage']}" for i, x in enumerate(hits, 1))

        def job():
            d = chat_json(client, "You answer questions using ONLY the numbered passages from research papers. Cite "
                                  "passages like [1], [2]. If the passages do not contain the answer, say so.",
                          f"QUESTION: {q}\n\nPASSAGES:\n{ctx}\n\nReturn JSON {{\"answer\": str, \"used\": [int]}}")
            return d, hits
        self.ans.setHtml("<p>Thinking...</p>")
        self.w.start(job)

    def _answer(self, res):
        d, hits = res
        ans = _esc(d.get("answer", ""))
        ans = re.sub(r"\[(\d+)\]", lambda m: (f"<a href='open:{hits[int(m.group(1)) - 1]['doc_id']}:"
                                              f"{hits[int(m.group(1)) - 1]['page']}'>[{m.group(1)}]</a>"
                                              if 0 < int(m.group(1)) <= len(hits) else m.group(0)), ans)
        self.ans.setHtml(f"<h3>Answer</h3><p style='font-size:11pt'>{ans}</p><hr>" +
                         self._hits_html(hits, "Sources (check the answer against them)"))

    def _open_link(self, url):
        s = url.toString()
        if s.startswith("open:"):
            _, did, page = s.split(":")
            d = next((x for x in store(self.app).pdf_list(self.app.current_pid) if x["id"] == int(did)), None)
            if d:
                open_path(d["path"])
                self.app.status(f"Opened {d['title']} - go to page {page}.")


# ======================================================================= Version Comparison
class ComparePage(_Page):
    title = "Version Comparison"
    sub = "Compare any two versions of a manuscript: what changed, by how much, and a Word file with tracked changes."

    def build(self):
        self.a, self.b = self.version_combo(), self.version_combo()
        f = QFormLayout()
        f.addRow("Older version", self.a)
        f.addRow("Newer version", self.b)
        self.v.addLayout(f)
        self.v.addLayout(_row(_btn("Compare", self.compare, True), _btn("Save tracked-changes comparison (Word)",
                                                                        self.save_docx),
                              _btn("Compare two files...", self.compare_files)))
        self.out = QTextBrowser()
        self.v.addWidget(self.out, 1)
        self.files = None
        self.w = Worker(self, self._shown)
        self.ws = Worker(self, open_path)

    def _shown(self, html):
        self.out.setHtml(html)
        self.app.status("Comparison ready.")

    def refresh(self):
        self.fill_versions(self.a)
        self.fill_versions(self.b)
        if self.a.count() > 1:
            self.a.setCurrentIndex(1)

    def _paths(self):
        if self.files:
            return self.files
        return self.a.currentData(), self.b.currentData()

    def compare_files(self):
        fa, _ = pick_file(self, "Older file", "", "Documents (*.docx *.pdf *.txt)")
        fb, _ = pick_file(self, "Newer file", "", "Documents (*.docx *.pdf *.txt)") if fa else ("", "")
        if fa and fb:
            self.files = (fa, fb)
            self.compare()
            self.files = None

    def compare(self):
        a, b = self._paths()
        if not self.need(a and b, "Choose two versions (a project needs at least two uploads), or use 'Compare two "
                                  "files'.") or not self.need(a != b, "Choose two different versions."):
            return
        self.out.setHtml("<p>Comparing in the background...</p>")
        self.w.start(lambda: compare_html(a, b))

    def save_docx(self):
        a, b = self._paths()
        if not self.need(a and b and a != b, "Choose two different versions.") or not self.need_project():
            return
        from ..core.outputs import write_comparison_docx
        from ..ui.language_editor import read_paragraphs
        out = self.folder("documents") / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_comparison_tracked.docx"
        self.app.status("Writing the tracked-changes comparison in the background...")

        def job():
            write_comparison_docx(read_paragraphs(a), read_paragraphs(b), out)
            return out
        self.ws.start(job)


def compare_html(a, b):
    from difflib import SequenceMatcher
    from ..services.connectors import compare_versions
    from ..services.evidence import diff_html
    from ..ui.language_editor import read_paragraphs
    pa, pb = [x for x in read_paragraphs(a) if x.strip()], [x for x in read_paragraphs(b) if x.strip()]
    sm = SequenceMatcher(None, pa, pb, autojunk=False)
    rows, changed, added, removed = [], 0, 0, 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        if op == "replace":
            for k in range(max(i2 - i1, j2 - j1)):
                x = pa[i1 + k] if i1 + k < i2 else ""
                y = pb[j1 + k] if j1 + k < j2 else ""
                rows.append(diff_html(x, y))
                changed += 1
        elif op == "delete":
            for x in pa[i1:i2]:
                rows.append(f"<span style='color:#c62828;text-decoration:line-through'>{_esc(x)}</span>")
                removed += 1
        else:
            for y in pb[j1:j2]:
                rows.append(f"<span style='color:#2e7d32;background:#e8f5e9'>{_esc(y)}</span>")
                added += 1
    c = compare_versions(a, b)
    wa, wb = c["words_before"], c["words_after"]
    warn = "".join(f"<li><b>{lab}</b> removed: {_esc(', '.join(c[k]['removed'][:30]))}</li>"
                   for k, lab in (("citations", "Citations"), ("dois", "DOIs"), ("numbers", "Numbers"))
                   if c[k]["removed"])
    sim = sm.ratio() * 100
    return (f"<h3>{Path(a).name} → {Path(b).name}</h3><p>Words {wa:,} → {wb:,} ({wb - wa:+,}) · paragraphs changed "
            f"{changed}, added {added}, removed {removed} · {sim:.0f}% of paragraphs unchanged</p>"
            + (f"<p style='color:#c62828'><b>Check these:</b></p><ul>{warn}</ul>" if warn else "")
            + "<hr>" + "".join(f"<p>{r}</p>" for r in rows[:600])
            + ("<p>No differences in the text.</p>" if not rows else ""))


# ======================================================================= Lab Tools
class LabToolsPage(_Page):
    title = "Lab Tools"
    sub = "Sample size and power, tamper-evident lab notebook, protocols with timers, inventory with expiry alerts, " \
          "plate reader and qPCR import, and offline transcription."

    def build(self):
        self.tabs = QTabWidget()
        self.v.addWidget(self.tabs, 1)
        self.tabs.addTab(self._power(), "Sample size && power")
        self.tabs.addTab(self._eln(), "Lab notebook")
        self.tabs.addTab(self._proto(), "Protocols")
        self.tabs.addTab(self._inv(), "Inventory")
        self.tabs.addTab(self._plate(), "Plate reader")
        self.tabs.addTab(self._qpcr(), "qPCR (ΔΔCt)")
        self.tabs.addTab(self._speech(), "Transcription")

    def refresh(self):
        self.eln_load()
        self.proto_load()
        self.inv_load()

    # ---------------------------------------------------------------- power
    def _power(self):
        w = QWidget()
        v = QVBoxLayout(w)
        f = QFormLayout()
        self.design = QComboBox()
        self.design.addItems(list(lab.DESIGNS))
        self.design.currentTextChanged.connect(self._pw_fields)
        self.alpha = QDoubleSpinBox()
        self.alpha.setDecimals(3)
        self.alpha.setRange(0.001, 0.2)
        self.alpha.setValue(0.05)
        self.target = QDoubleSpinBox()
        self.target.setRange(0.5, 0.99)
        self.target.setValue(0.80)
        self.sides = QComboBox()
        self.sides.addItems(["two-sided", "one-sided"])
        self.drop = QDoubleSpinBox()
        self.drop.setRange(0, 0.6)
        self.drop.setSingleStep(0.05)
        self.drop.setSuffix(" (dropout)")
        f.addRow("Design", self.design)
        self.pw_form = QFormLayout()
        f.addRow(_w(self.pw_form))
        f.addRow("α (significance)", self.alpha)
        f.addRow("Power", self.target)
        f.addRow("Test", self.sides)
        f.addRow("Expected dropout", self.drop)
        v.addLayout(f)
        v.addLayout(_row(_btn("Calculate sample size", self.pw_n, True), _btn("Power for a given n...", self.pw_p),
                         _btn("Smallest detectable effect for n...", self.pw_e)))
        self.pw_out = QTextBrowser()
        v.addWidget(self.pw_out, 1)
        self.pw_inputs = {}
        self._pw_fields(self.design.currentText())
        return w

    def _pw_fields(self, design):
        while self.pw_form.rowCount():
            self.pw_form.removeRow(0)
        self.pw_inputs = {}
        d = lab.DESIGNS[design]
        spec = {"two_means": [("d", "Effect size d (difference / SD)", 0.5)], "paired": [("d", "Effect size dz", 0.5)],
                "two_props": [("p1", "Proportion group 1", 0.5), ("p2", "Proportion group 2", 0.65)],
                "corr": [("r", "Correlation r", 0.3)], "anova": [("f", "Effect size f", 0.25), ("k", "Groups", 3)],
                "chisq": [("w", "Effect size w", 0.3), ("df", "Degrees of freedom", 1)]}[d]
        for key, label, val in spec:
            sb = QDoubleSpinBox()
            sb.setDecimals(3)
            sb.setRange(0.001, 100)
            sb.setValue(val)
            self.pw_inputs[key] = sb
            self.pw_form.addRow(label, sb)
        if d == "two_means":
            h = QLabel("Tip: d = (mean1 − mean2) / SD. 0.2 small, 0.5 medium, 0.8 large.")
            h.setStyleSheet("color:gray")
            self.pw_form.addRow(h)

    def _pw_args(self):
        e = {k: sb.value() for k, sb in self.pw_inputs.items()}
        return self.design.currentText(), e, self.alpha.value(), 2 if self.sides.currentIndex() == 0 else 1

    def pw_n(self):
        d, e, a, s = self._pw_args()
        try:
            r = lab.sample_size(d, self.target.value(), a, s, self.drop.value(), **e)
        except Exception as ex:
            QMessageBox.information(self, "Tobofry", str(ex))
            return
        self.pw_out.setHtml(f"<h2>n = {r['n']} {r['unit']}</h2>" +
                            (f"<p>With {self.drop.value() * 100:.0f}% dropout: <b>{r['n_with_dropout']} {r['unit']}</b></p>"
                             if self.drop.value() else "") +
                            f"<p>Achieved power {r['achieved_power'] * 100:.1f}%.</p><p><b>For your methods:</b> "
                            f"{_esc(lab.methods_sentence(d, r, a, self.target.value(), s, **e))}</p>")

    def pw_p(self):
        n, ok = QInputDialog.getInt(self, "Power", "Sample size (per group / pairs / total):", 30, 3, 10_000_000)
        if ok:
            d, e, a, s = self._pw_args()
            self.pw_out.setHtml(f"<h2>Power = {lab.power(d, n, a, s, **e) * 100:.1f}%</h2><p>with n = {n}.</p>")

    def pw_e(self):
        n, ok = QInputDialog.getInt(self, "Detectable effect", "Sample size:", 30, 3, 10_000_000)
        if not ok:
            return
        d, e, a, s = self._pw_args()
        if lab.DESIGNS[d] == "two_props":
            QMessageBox.information(self, "Tobofry", "For two proportions, change p2 and use 'Power for a given n'.")
            return
        x = lab.detectable_effect(d, n, self.target.value(), a, s, **e)
        self.pw_out.setHtml(f"<h2>Smallest detectable effect = {x:.3f}</h2><p>with n = {n} and "
                            f"{self.target.value() * 100:.0f}% power.</p>")

    # ---------------------------------------------------------------- lab notebook
    def _eln(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Every entry is time-stamped and chained with SHA-256 fingerprints: any later change to an "
                           "entry breaks the chain, which 'Verify' detects. Entries cannot be edited - add an "
                           "amendment instead. Useful as dated evidence (for example for patents)."))
        split = QSplitter(Qt.Orientation.Horizontal)
        self.eln_list = QListWidget()
        self.eln_list.currentRowChanged.connect(self._eln_show)
        split.addWidget(self.eln_list)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.eln_view = QTextBrowser()
        rv.addWidget(self.eln_view, 1)
        self.eln_title = QLineEdit()
        self.eln_title.setPlaceholderText("Title (e.g. MIC assay, plate 3)")
        self.eln_body = QPlainTextEdit()
        self.eln_body.setPlaceholderText("What you did, observations, results, deviations...")
        self.eln_files = []
        rv.addWidget(self.eln_title)
        rv.addWidget(self.eln_body, 1)
        rv.addLayout(_row(_btn("Attach files...", self.eln_attach), _btn("Save entry", self.eln_save, True),
                          _btn("Amend selected", self.eln_amend), _btn("Verify notebook", self.eln_verify),
                          _btn("Export PDF-ready Word", self.eln_export)))
        split.addWidget(right)
        split.setSizes([320, 800])
        v.addWidget(split, 1)
        return w

    def eln_load(self):
        self.eln_rows = store(self.app).eln_list(self.app.current_pid) if self.app.current_pid else store(self.app).eln_list()
        self.eln_list.clear()
        for r in self.eln_rows:
            self.eln_list.addItem(f"{r['ts'][:16].replace('T', ' ')}  {r['title']}" + ("  (amendment)" if r["amends"] else ""))

    def _eln_show(self, i):
        if not (0 <= i < len(getattr(self, "eln_rows", []))):
            return
        r = self.eln_rows[i]
        att = json.loads(r["attachments"] or "[]")
        self.eln_view.setHtml(f"<h3>{_esc(r['title'])}</h3><p style='color:#555'>{r['ts']} · {_esc(r['author'])}"
                              + (f" · amends entry #{r['amends']}" if r["amends"] else "") + "</p>"
                              f"<p style='white-space:pre-wrap'>{_esc(r['body'])}</p>"
                              + ("<p><b>Attachments:</b><br>" + "<br>".join(f"{_esc(a['name'])} (SHA-256 {a['sha256'][:16]}…)"
                                                                           for a in att) + "</p>" if att else "")
                              + f"<p style='color:#999;font-size:8pt'>Entry fingerprint {r['hash']}</p>")

    def eln_attach(self):
        fs, _ = pick_files(self, "Attach files")
        import hashlib
        import shutil
        dest = self.folder("notebook") if self.app.current_pid else config.app_dir() / "notebook"
        dest.mkdir(parents=True, exist_ok=True)
        for f in fs:
            h = hashlib.sha256(Path(f).read_bytes()).hexdigest()
            tgt = dest / f"{h[:8]}_{Path(f).name}"
            shutil.copy2(f, tgt)
            self.eln_files.append({"name": tgt.name, "sha256": h})
        self.app.status(f"{len(self.eln_files)} files attached to the new entry.")

    def eln_save(self, amends=None):
        t, b = self.eln_title.text().strip(), self.eln_body.toPlainText().strip()
        if not self.need(t and b, "Write a title and the entry text."):
            return
        author = self.app.cfg.get("ip_profile", {}).get("name") or "Dr. Gurumurthy"
        store(self.app).eln_add(self.app.current_pid, author, t, b, self.eln_files, amends if amends else None)
        self.eln_title.clear()
        self.eln_body.clear()
        self.eln_files = []
        self.eln_load()
        self.app.status("Entry saved and sealed.")

    def eln_amend(self):
        i = self.eln_list.currentRow()
        if not self.need(i >= 0, "Select the entry to amend, write the amendment, then click Amend."):
            return
        r = self.eln_rows[i]
        if not self.eln_title.text().strip():
            self.eln_title.setText(f"Amendment to: {r['title']}")
        self.eln_save(amends=r["id"])

    def eln_verify(self):
        ok, bad = store(self.app).eln_verify()
        QMessageBox.information(self, "Tobofry", "Notebook verified: no entry has been changed since it was saved."
                                if ok else f"WARNING: entry #{bad} (or one before it) has been changed after saving.")

    def eln_export(self):
        rows = getattr(self, "eln_rows", [])
        if not self.need(rows, "No entries yet."):
            return
        from docx import Document
        d = Document()
        d.add_heading("Laboratory notebook", 0)
        ok, bad = store(self.app).eln_verify()
        d.add_paragraph(f"Exported {_dt.datetime.now():%d %b %Y %H:%M} by Tobofry. Chain verification: "
                        f"{'intact' if ok else 'BROKEN at entry ' + str(bad)}.")
        for r in reversed(rows):
            d.add_heading(f"{r['ts'].replace('T', ' ')} - {r['title']}", 2)
            d.add_paragraph(r["body"])
            for a in json.loads(r["attachments"] or "[]"):
                d.add_paragraph(f"Attachment: {a['name']} (SHA-256 {a['sha256']})", style="List Bullet")
            d.add_paragraph(f"Author: {r['author']} · fingerprint {r['hash']}").runs[0].italic = True
        out = (self.folder("notebook") if self.app.current_pid else config.app_dir()) / \
            f"{_dt.datetime.now():%Y%m%d}_lab_notebook.docx"
        d.save(str(out))
        open_path(out)

    # ---------------------------------------------------------------- protocols
    def _proto(self):
        w = QWidget()
        v = QVBoxLayout(w)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.plist = QListWidget()
        self.plist.currentRowChanged.connect(self._proto_show)
        split.addWidget(self.plist)
        right = QWidget()
        rv = QVBoxLayout(right)
        self.p_title = QLineEdit()
        self.p_title.setPlaceholderText("Protocol title")
        self.p_steps = QPlainTextEdit()
        self.p_steps.setPlaceholderText("One step per line. Add a timer with [mm:ss] or [h:mm:ss], e.g.\n"
                                        "Incubate plates at 37 °C [24:00:00]\nCentrifuge 5000 g [10:00]")
        self.p_notes = QLineEdit()
        self.p_notes.setPlaceholderText("Notes / safety")
        rv.addWidget(self.p_title)
        rv.addWidget(self.p_steps, 1)
        rv.addWidget(self.p_notes)
        rv.addLayout(_row(_btn("Save", self.proto_save, True), _btn("New", self.proto_new),
                          _btn("Delete", self.proto_del), _btn("Run with timers", self.proto_run)))
        self.run_list = QListWidget()
        self.run_list.itemDoubleClicked.connect(self._start_timer)
        rv.addWidget(QLabel("Running (double-click a step with a timer to start it; tick steps as you finish them):"))
        rv.addWidget(self.run_list, 1)
        split.addWidget(right)
        split.setSizes([300, 800])
        v.addWidget(split, 1)
        self.timers = {}
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._timer_tick)
        self._tick.start(1000)
        return w

    def proto_load(self):
        self.protos = store(self.app).proto_list()
        self.plist.clear()
        for p in self.protos:
            self.plist.addItem(f"{p['title']}  (v{p['version']})")

    def _proto_show(self, i):
        if 0 <= i < len(self.protos):
            p = self.protos[i]
            self.p_title.setText(p["title"])
            self.p_steps.setPlainText("\n".join(p["steps"]))
            self.p_notes.setText(p["notes"] or "")

    def proto_new(self):
        self.plist.clearSelection()
        self.plist.setCurrentRow(-1)
        self.p_title.clear()
        self.p_steps.clear()
        self.p_notes.clear()

    def proto_save(self):
        t = self.p_title.text().strip()
        steps = [s for s in self.p_steps.toPlainText().splitlines() if s.strip()]
        if not self.need(t and steps, "Write a title and at least one step."):
            return
        i = self.plist.currentRow()
        pid = self.protos[i]["id"] if 0 <= i < len(self.protos) and self.protos[i]["title"] == t else None
        store(self.app).proto_save(t, steps, self.p_notes.text(), pid)
        self.proto_load()

    def proto_del(self):
        i = self.plist.currentRow()
        if self.need(i >= 0, "Select a protocol.") and _ok(self, "Delete this protocol?"):
            store(self.app).proto_delete(self.protos[i]["id"])
            self.proto_load()

    def proto_run(self):
        steps = [s for s in self.p_steps.toPlainText().splitlines() if s.strip()]
        if not self.need(steps, "Open or write a protocol first."):
            return
        self.run_list.clear()
        self.timers = {}
        for s in steps:
            it = QListWidgetItem(s)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            self.run_list.addItem(it)

    def _start_timer(self, it):
        m = re.search(r"\[(?:(\d+):)?(\d+):(\d+)\]", it.text())
        if not m:
            return
        secs = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        self.timers[id(it)] = (it, _dt.datetime.now() + _dt.timedelta(seconds=secs), it.text())

    def _timer_tick(self):
        now = _dt.datetime.now()
        for k, (it, end, base) in list(self.timers.items()):
            left = (end - now).total_seconds()
            if left <= 0:
                it.setText(base + "   ⏰ DONE")
                del self.timers[k]
                self.app.tray_message("Tobofry timer", base) if hasattr(self.app, "tray_message") else None
                QMessageBox.information(self, "Timer finished", base)
            else:
                h, r = divmod(int(left), 3600)
                mi, se = divmod(r, 60)
                it.setText(f"{base}   ⏱ {h:d}:{mi:02d}:{se:02d}")

    # ---------------------------------------------------------------- inventory
    def _inv(self):
        w = QWidget()
        v = QVBoxLayout(w)
        from ..store2 import Store2
        self.inv_cols = list(Store2.INV)
        self.inv = _table([c.replace("_", " ").title() for c in self.inv_cols])
        self.inv.itemChanged.connect(self._inv_changed)
        v.addWidget(self.inv, 1)
        self.inv_alert = QLabel("")
        self.inv_alert.setWordWrap(True)
        v.addWidget(self.inv_alert)
        v.addLayout(_row(_btn("Add item", self.inv_add, True), _btn("Delete selected", self.inv_del),
                         _btn("Export to Excel", self.inv_export)))
        v.addWidget(QLabel("Type directly in the cells. Expiry as YYYY-MM-DD. Tobofry warns 30 days before expiry and "
                           "when quantity falls to the minimum."))
        return w

    def inv_load(self):
        self._inv_loading = True
        self.inv_rows = store(self.app).inv_list()
        t = self.inv
        t.setRowCount(len(self.inv_rows))
        for i, r in enumerate(self.inv_rows):
            for j, c in enumerate(self.inv_cols):
                t.setItem(i, j, QTableWidgetItem(str(r.get(c) or "")))
        t.resizeColumnsToContents()
        self._inv_loading = False
        al = store(self.app).inv_alerts()
        self.inv_alert.setText(("<b style='color:#c62828'>Alerts:</b> " + "; ".join(f"{r['name']}: {m}" for r, m in al))
                               if al else "")

    def _inv_changed(self, item):
        if getattr(self, "_inv_loading", False):
            return
        r = self.inv_rows[item.row()]
        r[self.inv_cols[item.column()]] = item.text()
        store(self.app).inv_save(r, r["id"])
        al = store(self.app).inv_alerts()
        self.inv_alert.setText(("<b style='color:#c62828'>Alerts:</b> " + "; ".join(f"{x['name']}: {m}" for x, m in al))
                               if al else "")

    def inv_add(self):
        n, ok = QInputDialog.getText(self, "Inventory", "Item name:")
        if ok and n.strip():
            store(self.app).inv_save({"name": n.strip()})
            self.inv_load()

    def inv_del(self):
        rows = sorted({i.row() for i in self.inv.selectedIndexes()})
        if self.need(rows, "Select items.") and _ok(self, f"Delete {len(rows)} items?"):
            for i in rows:
                store(self.app).inv_delete(self.inv_rows[i]["id"])
            self.inv_load()

    def inv_export(self):
        import pandas as pd
        out = config.app_dir() / f"inventory_{_dt.date.today()}.xlsx"
        pd.DataFrame(store(self.app).inv_list()).to_excel(out, index=False)
        open_path(out)

    # ---------------------------------------------------------------- plate reader
    def _plate(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Load a plate reader export (CSV/Excel: a 96/384-well grid or a Well/Value list). Name the "
                           "wells: one line per group, e.g.  Blank: A1-A3   Control: B1-B6   Drug 10 µM: C1-C6"))
        self.layout_txt = QPlainTextEdit()
        self.layout_txt.setMaximumHeight(90)
        v.addWidget(self.layout_txt)
        v.addLayout(_row(_btn("Load plate file...", self.plate_load, True), _btn("Apply layout", self.plate_apply),
                         _btn("Send to Data Lab", self.plate_to_lab)))
        self.plate_out = QTextBrowser()
        v.addWidget(self.plate_out, 1)
        return w

    def plate_load(self):
        f, _ = pick_file(self, "Plate file", "", "Data (*.csv *.txt *.tsv *.xlsx *.xls)")
        if not f:
            return
        try:
            self.plate_df = lab.plate_to_long(f)
        except Exception as e:
            QMessageBox.information(self, "Tobofry", str(e))
            return
        self.plate_out.setHtml(f"<p>{len(self.plate_df)} wells read from {_esc(Path(f).name)} "
                               f"({self.plate_df['plate'].nunique()} plate(s)).</p>" +
                               _grid_html(self.plate_df))

    def _layout(self):
        lay = {}
        for line in self.layout_txt.toPlainText().splitlines():
            if ":" not in line:
                continue
            name, spec = line.split(":", 1)
            for part in re.split(r"[,\s]+", spec.strip()):
                m = re.fullmatch(r"([A-Pa-p])(\d{1,2})(?:-([A-Pa-p])?(\d{1,2}))?", part)
                if not m:
                    continue
                r1, c1 = m.group(1).upper(), int(m.group(2))
                r2, c2 = (m.group(3) or r1).upper(), int(m.group(4) or c1)
                for r in range(ord(r1), ord(r2) + 1):
                    for c in range(c1, c2 + 1):
                        lay[f"{chr(r)}{c}"] = name.strip()
        return lay

    def plate_apply(self):
        if not self.need(getattr(self, "plate_df", None) is not None, "Load a plate file first."):
            return
        lay = self._layout()
        if not self.need(lay, "Write the layout (for example  Control: B1-B6)."):
            return
        df, summ, blank = lab.apply_layout(self.plate_df, lay)
        self.plate_res = df
        rows = "".join(f"<tr><td>{_esc(r['group'])}</td><td>{int(r['count'])}</td><td>{r['mean']:.4f}</td>"
                       f"<td>{(r['std'] if r['std'] == r['std'] else 0):.4f}</td></tr>" for _, r in summ.iterrows())
        self.plate_out.setHtml(f"<p>Blank mean subtracted: {blank:.4f}</p><table border=1 cellpadding=4 cellspacing=0>"
                               f"<tr><th>Group</th><th>n</th><th>Mean</th><th>SD</th></tr>{rows}</table>")

    def plate_to_lab(self):
        df = getattr(self, "plate_res", None)
        if not self.need(df is not None, "Apply a layout first."):
            return
        self.app.current_df = df[df["group"] != ""][["group", "well", "value", "corrected"]].reset_index(drop=True)
        self.app.current_df_path = "plate.csv"
        self.app.goto("data")
        dl = self.app.pages.get("data")
        if dl and hasattr(dl, "set_df"):
            dl.set_df(self.app.current_df, "plate")

    # ---------------------------------------------------------------- qPCR
    def _qpcr(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Load a qPCR export (QuantStudio, CFX, LightCycler... with Sample, Target and Ct/Cq columns). "
                           "Then assign each sample to a group and choose the reference gene and control group."))
        self.q_tab = _table(["Sample", "Group", "Gene", "Ct"])
        v.addWidget(self.q_tab, 1)
        self.ref_gene, self.ctrl = QComboBox(), QComboBox()
        self.ref_gene.setEditable(True)
        self.ctrl.setEditable(True)
        v.addLayout(_row(_btn("Load qPCR file...", self.q_load, True), QLabel("Reference gene:"), self.ref_gene,
                         QLabel("Control group:"), self.ctrl, _btn("Calculate 2^-ΔΔCt", self.q_calc)))
        self.q_out = QTextBrowser()
        v.addWidget(self.q_out, 1)
        return w

    def q_load(self):
        f, _ = pick_file(self, "qPCR file", "", "Data (*.csv *.txt *.xlsx *.xls)")
        if not f:
            return
        try:
            df = lab.qpcr_from_file(f)
        except Exception as e:
            QMessageBox.information(self, "Tobofry", str(e))
            return
        t = self.q_tab
        t.setRowCount(len(df))
        for i, r in df.iterrows():
            for j, c in enumerate(("sample", "group", "gene", "ct")):
                t.setItem(i, j, QTableWidgetItem(str(r[c])))
        self.ref_gene.clear()
        self.ref_gene.addItems(sorted(df["gene"].astype(str).unique()))
        for g in ("GAPDH", "ACTB", "18S", "B2M", "16S", "gyrB", "rpoD"):
            if self.ref_gene.findText(g) >= 0:
                self.ref_gene.setCurrentText(g)
        self.q_out.setHtml("<p>Fill the Group column (e.g. Control / Treated), then calculate.</p>")

    def q_calc(self):
        rows = []
        for i in range(self.q_tab.rowCount()):
            vals = [self.q_tab.item(i, j).text() if self.q_tab.item(i, j) else "" for j in range(4)]
            rows.append(dict(zip(("sample", "group", "gene", "ct"), vals)))
        if not self.need(rows, "Load a qPCR file first."):
            return
        groups = sorted({r["group"] for r in rows if r["group"]})
        if not self.need(groups, "Fill the Group column first."):
            return
        if self.ctrl.findText(self.ctrl.currentText()) < 0 or not self.ctrl.currentText():
            self.ctrl.clear()
            self.ctrl.addItems(groups)
        try:
            det, summ = lab.ddct(rows, self.ref_gene.currentText(), self.ctrl.currentText())
        except Exception as e:
            QMessageBox.information(self, "Tobofry", str(e))
            return
        self.q_res = det
        tr = "".join(f"<tr><td>{_esc(r['gene'])}</td><td>{_esc(r['group'])}</td><td>{int(r['count'])}</td>"
                     f"<td>{r['mean']:.3f}</td><td>{(r['std'] if r['std'] == r['std'] else 0):.3f}</td></tr>"
                     for _, r in summ.iterrows())
        self.q_out.setHtml(f"<h3>Relative expression (2^-ΔΔCt), reference {_esc(self.ref_gene.currentText())}, "
                           f"control {_esc(self.ctrl.currentText())}</h3><table border=1 cellpadding=4 cellspacing=0>"
                           f"<tr><th>Gene</th><th>Group</th><th>n</th><th>Mean fold change</th><th>SD</th></tr>{tr}"
                           "</table><p>Assumes ~100% primer efficiency (Livak method). Use 'Send to Data Lab' style "
                           "analysis for statistics on ΔCt values.</p>")

    # ---------------------------------------------------------------- transcription
    def _speech(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Offline speech-to-text for interviews, lectures and dictation (Whisper, open source). "
                           "One-time download of the speech pack; after that no internet is used and recordings "
                           "never leave this computer. Audio: WAV, MP3, FLAC or OGG."))
        self.sp_model = QComboBox()
        for k, d in lab.SPEECH_MODELS.items():
            self.sp_model.addItem(f"{k} - {d}", k)
        self.sp_lang = QComboBox()
        self.sp_lang.addItems(["auto", "en", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu", "pa", "ur", "fr", "de",
                               "es"])
        v.addLayout(_row(QLabel("Model:"), self.sp_model, QLabel("Language:"), self.sp_lang,
                         _btn("Install speech pack", self.sp_install), _btn("Transcribe a recording...",
                                                                            self.sp_go, True)))
        self.sp_out = QPlainTextEdit()
        v.addWidget(self.sp_out, 1)
        return w

    def sp_install(self):
        size = self.sp_model.currentData()
        if lab.speech_installed(size):
            QMessageBox.information(self, "Tobofry", "The speech pack is already installed.")
            return
        if QMessageBox.question(self, "Tobofry", f"Download the speech engine and the '{size}' model now "
                                f"({lab.SPEECH_MODELS[size]})?") != QMessageBox.StandardButton.Yes:
            return
        self.wsi = Worker(self, lambda ok: QMessageBox.information(self, "Tobofry", "Speech pack installed."))
        self.sp_out.setPlainText("Downloading the speech pack...")
        self.wsi.start(lambda: lab.install_speech(size))

    def sp_go(self):
        size = self.sp_model.currentData()
        if not lab.speech_installed(size):
            QMessageBox.information(self, "Tobofry", "Install the speech pack first (one-time download).")
            return
        f, _ = pick_file(self, "Recording", "", "Audio (*.wav *.mp3 *.flac *.ogg)")
        if not f:
            return
        lang = self.sp_lang.currentText()

        def job():
            res = lab.transcribe(f, size, lang)
            d = self.folder("transcripts") if self.app.current_pid else config.app_dir()
            out = lab.transcript_docx(res, Path(d) / f"{Path(f).stem}_transcript.docx", Path(f).name)
            return res, out

        def done(r):
            res, out = r
            self.sp_out.setPlainText("\n".join(f"[{lab._ts(s['start'])}] {s['text']}" for s in res["segments"]))
            self.app.status(f"Transcript saved: {out.name}")
            open_path(out)
        self.sp_out.setPlainText("Transcribing... this can take as long as the recording on a normal PC.")
        self.wsg = Worker(self, done)
        self.wsg.start(job)


def _grid_html(df):
    p1 = df[df["plate"] == df["plate"].min()]
    rows = sorted(p1["row"].unique())
    cols = sorted(p1["col"].unique())
    look = {(r, c): v for r, c, v in zip(p1["row"], p1["col"], p1["value"])}
    vmax = max(p1["value"].max(), 1e-9)
    h = ["<table border=1 cellspacing=0 cellpadding=2 style='font-size:8pt'><tr><th></th>"]
    h += [f"<th>{c}</th>" for c in cols] + ["</tr>"]
    for r in rows:
        h.append(f"<tr><th>{r}</th>")
        for c in cols:
            v = look.get((r, c))
            shade = int(255 - 155 * (v / vmax)) if v is not None and v > 0 else 255
            h.append(f"<td style='background:rgb({shade},{shade},255)'>{'' if v is None else f'{v:.3g}'}</td>")
        h.append("</tr>")
    return "".join(h) + "</table>"
