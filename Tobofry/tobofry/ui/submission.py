"""Journal submission package window."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from ..services import styles as S
from ..services import submission as SB
from .library import FilePicker
from .widgets import open_path


class SubmissionDialog(QDialog):
    def __init__(self, app, final_docx, out_dir):
        super().__init__(app)
        self.app, self.final, self.out_dir = app, final_docx, out_dir
        self.setWindowTitle("Prepare journal submission - Tobofry")
        self.resize(1100, 820)
        outer = QVBoxLayout(self)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        inner = QWidget()
        v = QVBoxLayout(inner)
        sc.setWidget(inner)
        outer.addWidget(sc, 1)

        g = QGroupBox("Journal")
        f = QFormLayout(g)
        self.journal = QComboBox()
        self.journal.setEditable(True)
        names = SB.all_journals(getattr(app, "db", None))
        self.journal.addItems(names)
        comp = QCompleter(names)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.journal.setCompleter(comp)
        self.journal.setCurrentText("")
        self.journal.currentTextChanged.connect(self._journal_changed)
        f.addRow("Journal (type to search)", self.journal)
        self.profile = QComboBox()
        self.profile.addItems(list(SB.PROFILES))
        self.profile.currentTextChanged.connect(lambda k: self._apply(SB.PROFILES[k]))
        f.addRow("Publisher rules", self.profile)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        f.addRow(self.notes)
        v.addWidget(g)

        g = QGroupBox("Layout and files (filled in from the rules; change anything)")
        f = QFormLayout(g)
        self.style = QComboBox()
        self.style.addItem("Keep the manuscript's citation style", None)
        for k in S.STYLES:
            self.style.addItem(k, k)
        f.addRow("Citation style", self.style)
        self.spacing = QComboBox()
        self.spacing.addItems(["double", "1.5", "single"])
        f.addRow("Line spacing", self.spacing)
        self.font = QLineEdit()
        self.size = QSpinBox()
        self.size.setRange(8, 16)
        row = QHBoxLayout()
        row.addWidget(self.font, 1)
        row.addWidget(QLabel("size"))
        row.addWidget(self.size)
        f.addRow("Font", row)
        self.lines = QCheckBox("Continuous line numbers")
        self.pages = QCheckBox("Page numbers")
        f.addRow(self.lines)
        f.addRow(self.pages)
        self.figs = QComboBox()
        self.figs.addItems(["separate", "in text"])
        f.addRow("Figures", self.figs)
        self.ffmt = QComboBox()
        self.ffmt.addItems(["TIFF", "PNG", "original"])
        f.addRow("Figure file format", self.ffmt)
        self.dpi = QSpinBox()
        self.dpi.setRange(72, 1200)
        f.addRow("Figure resolution (dpi)", self.dpi)
        self.legends = QCheckBox("Figure legends after the references")
        f.addRow(self.legends)
        self.tables = QComboBox()
        self.tables.addItems(["end", "separate", "in text"])
        f.addRow("Tables", self.tables)
        self.titlepage = QComboBox()
        self.titlepage.addItems(["in manuscript", "separate"])
        f.addRow("Title page (separate = anonymous review)", self.titlepage)
        self.abs_max = QSpinBox()
        self.abs_max.setRange(0, 1000)
        self.abs_max.setSpecialValueText("no limit")
        f.addRow("Abstract word limit", self.abs_max)
        self.kw_lo, self.kw_hi = QSpinBox(), QSpinBox()
        for w in (self.kw_lo, self.kw_hi):
            w.setRange(0, 20)
        row = QHBoxLayout()
        row.addWidget(self.kw_lo)
        row.addWidget(QLabel("to"))
        row.addWidget(self.kw_hi)
        row.addWidget(QLabel("(0 to 0 = no check)"))
        f.addRow("Keywords", row)
        self.hl = QCheckBox("Highlights")
        self.hl_lo, self.hl_hi, self.hl_chars = QSpinBox(), QSpinBox(), QSpinBox()
        self.hl_lo.setRange(1, 10)
        self.hl_hi.setRange(1, 10)
        self.hl_chars.setRange(40, 300)
        row = QHBoxLayout()
        for w in (self.hl, QLabel("bullets"), self.hl_lo, QLabel("to"), self.hl_hi, QLabel("max characters"),
                  self.hl_chars):
            row.addWidget(w)
        f.addRow(row)
        self.ga = QCheckBox("Graphical abstract")
        self.ga_w, self.ga_h = QSpinBox(), QSpinBox()
        for w in (self.ga_w, self.ga_h):
            w.setRange(100, 6000)
        row = QHBoxLayout()
        for w in (self.ga, QLabel("width"), self.ga_w, QLabel("height"), self.ga_h, QLabel("px")):
            row.addWidget(w)
        f.addRow(row)
        self.ga_src = FilePicker(app, "Images (*.png *.jpg *.jpeg *.tif *.tiff)", optional=True)
        f.addRow("Picture for the graphical abstract (optional)", self.ga_src)
        v.addWidget(g)

        g = QGroupBox("Cover letter and declarations")
        f = QFormLayout(g)
        self.meta = {}
        for k, lab in (("title", "Title"), ("article_type", "Article type"), ("editor", "Editor's name"),
                       ("corresponding", "Corresponding author"), ("affiliation", "Affiliation"), ("email", "Email"),
                       ("reviewers", "Suggested reviewers"), ("funding", "Funding"), ("coi", "Competing interests"),
                       ("ethics", "Ethics approval"), ("data", "Data availability"), ("ai_use", "AI use declaration")):
            e = QLineEdit()
            self.meta[k] = e
            f.addRow(lab, e)
        self.meta["article_type"].setText("original research article")
        v.addWidget(g)
        self.result = QTextBrowser()
        self.result.setMinimumHeight(180)
        v.addWidget(self.result)

        row = QHBoxLayout()
        b = QPushButton("Save as 'my journal'")
        b.clicked.connect(self.save_journal)
        row.addWidget(b)
        row.addStretch(1)
        self.b_open = QPushButton("Open package folder")
        self.b_open.setEnabled(False)
        self.b_open.clicked.connect(lambda: open_path(self.res["folder"]))
        row.addWidget(self.b_open)
        self.b_build = QPushButton("Build submission package")
        self.b_build.setDefault(True)
        self.b_build.clicked.connect(self.build)
        row.addWidget(self.b_build)
        b = QPushButton("Close")
        b.clicked.connect(self.reject)
        row.addWidget(b)
        outer.addLayout(row)
        self.res = None
        self._apply(SB.PROFILES[self.profile.currentText()])

    # ------------------------------------------------------------------
    def _journal_changed(self, name):
        key, rules = SB.profile_for(name.strip())
        if key in SB.PROFILES:
            self.profile.blockSignals(True)
            self.profile.setCurrentText(key)
            self.profile.blockSignals(False)
        self._apply(rules)
        if not rules.get("style") and name.strip():
            try:
                st = S.detect_style(name.strip())
                k = self.style.findData(st.get("style"))
                if k >= 0:
                    self.style.setCurrentIndex(k)
                    self.notes.setText(self.notes.text() + f"<br>Citation style: {html.escape(st['style'])} "
                                       f"({html.escape(st.get('source', ''))}).")
            except Exception:  # noqa: BLE001
                pass

    def _apply(self, r):
        self.notes.setText(html.escape(r.get("notes", "")))
        k = self.style.findData(r.get("style"))
        self.style.setCurrentIndex(max(0, k))
        self.spacing.setCurrentText(str(r.get("spacing") or "double"))
        self.font.setText(r.get("font") or "Times New Roman")
        self.size.setValue(int(r.get("size") or 12))
        self.lines.setChecked(bool(r.get("line_numbers")))
        self.pages.setChecked(bool(r.get("page_numbers", True)))
        self.figs.setCurrentText(r.get("figures") or "separate")
        self.ffmt.setCurrentText(r.get("figure_format") or "TIFF")
        self.dpi.setValue(int(r.get("dpi") or 300))
        self.legends.setChecked(bool(r.get("legends_after_refs")))
        self.tables.setCurrentText(r.get("tables") or "end")
        self.titlepage.setCurrentText(r.get("title_page") or "in manuscript")
        self.abs_max.setValue(int(r.get("abstract_max") or 0))
        lo, hi = r.get("keywords") or (0, 0)
        self.kw_lo.setValue(lo)
        self.kw_hi.setValue(hi)
        h = r.get("highlights")
        self.hl.setChecked(bool(h))
        self.hl_lo.setValue((h or (3, 5))[0])
        self.hl_hi.setValue((h or (3, 5))[1])
        self.hl_chars.setValue(int(r.get("highlight_chars") or 85))
        ga = r.get("graphical_abstract")
        self.ga.setChecked(bool(ga))
        self.ga_w.setValue((ga or {}).get("w", 1328))
        self.ga_h.setValue((ga or {}).get("h", 531))
        self._ai_decl = bool(r.get("ai_declaration"))
        self._cl_pages = r.get("cover_letter_pages")

    def rules(self):
        return {"style": self.style.currentData(), "spacing": self.spacing.currentText(), "font": self.font.text(),
                "size": self.size.value(), "line_numbers": self.lines.isChecked(), "page_numbers": self.pages.isChecked(),
                "figures": self.figs.currentText(), "figure_format": self.ffmt.currentText(), "dpi": self.dpi.value(),
                "legends_after_refs": self.legends.isChecked(), "tables": self.tables.currentText(),
                "title_page": self.titlepage.currentText(), "abstract_max": self.abs_max.value() or None,
                "keywords": (self.kw_lo.value(), self.kw_hi.value()) if self.kw_hi.value() else None,
                "highlights": (self.hl_lo.value(), self.hl_hi.value()) if self.hl.isChecked() else None,
                "highlight_chars": self.hl_chars.value(),
                "graphical_abstract": {"w": self.ga_w.value(), "h": self.ga_h.value(), "dpi": self.dpi.value()}
                if self.ga.isChecked() else None,
                "ai_declaration": getattr(self, "_ai_decl", False), "cover_letter_pages": getattr(self, "_cl_pages", None),
                "notes": self.notes.text()}

    def save_journal(self):
        name = self.journal.currentText().strip()
        if not name:
            self.result.setHtml("<p>Type the journal's name first.</p>")
            return
        SB.save_user_journal(name, self.rules())
        self.result.setHtml(f"<p>Saved '{html.escape(name)}' to your journals. Next time its rules fill in by "
                            "themselves.</p>")

    def build(self):
        journal = self.journal.currentText().strip() or "Journal"
        meta = {k: e.text().strip() for k, e in self.meta.items()}
        client = None
        if self.app.cfg.get("provider") != "No AI (checks only)":
            try:
                p = self.app.db.get_project(self.app.current_pid) if self.app.current_pid else None
                client = self.app.make_client(confidential=bool(p and p["confidential"]))
            except Exception:  # noqa: BLE001
                client = None
        rules, ga = self.rules(), self.ga_src.path() or None
        self.result.setHtml("<p>Building the package...</p>")
        self.b_build.setEnabled(False)
        from .pages2 import Worker
        self._w = Worker(self, self._done, on_fail=self._failed)
        self._w.start(lambda: SB.build(self.final, self.out_dir, journal, rules, meta, client, ga_source=ga))

    def _failed(self, msg):
        self.b_build.setEnabled(True)
        self.result.setHtml(f"<p style='color:#b00'>The package could not be built: {html.escape(msg)}</p>")

    def _done(self, res):
        self.res = res
        self.b_build.setEnabled(True)
        self.b_open.setEnabled(True)
        col = {"ok": "#2e7d32", "fix": "#c62828", "check": "#ef6c00", "info": "#555"}
        rows = "".join(f"<tr><td>{html.escape(i)}</td><td style='color:{col[s]}'><b>{s.upper()}</b></td>"
                       f"<td>{html.escape(d)}</td></tr>" for i, s, d in res["checks"])
        files = "".join(f"<li>{html.escape(f.name)}</li>" for f in res["files"])
        self.result.setHtml(f"<p><b>Package ready:</b> {html.escape(str(res['folder']))} (also as a .zip)</p>"
                            f"<table cellpadding=3>{rows}</table><ul>{files}</ul>")
        try:
            self.app.db.audit("submission package", {"folder": str(res["folder"])}, self.app.current_pid,
                              "Revision Workflow")
        except Exception:  # noqa: BLE001
            pass
