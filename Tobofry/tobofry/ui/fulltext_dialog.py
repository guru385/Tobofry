"""Find full text: free legal copy -> your library's access -> ask the author -> interlibrary loan."""
from __future__ import annotations

import html
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QTextBrowser, QVBoxLayout)

from .. import config
from ..services import fulltext as FT


class FullTextDialog(QDialog):
    def __init__(self, app, ref, parent=None):
        super().__init__(parent or app)
        self.app, self.ref = app, dict(ref)
        self.setWindowTitle("Find full text")
        self.resize(760, 620)
        v = QVBoxLayout(self)
        t = html.escape(self.ref.get("title") or self.ref.get("doi") or "this paper")
        v.addWidget(QLabel(f"<b style='font-size:12pt'>{t}</b><br><span style='color:#4b5563'>"
                           f"{html.escape(str(self.ref.get('journal') or ''))} {html.escape(str(self.ref.get('year') or ''))}"
                           f"{' · doi:' + html.escape(FT.clean_doi(self.ref.get('doi'))) if self.ref.get('doi') else ''}"
                           "</span>"))
        self.out = QTextBrowser()
        self.out.setOpenExternalLinks(True)
        v.addWidget(self.out, 1)
        steps = QVBoxLayout()
        self.b1 = QPushButton("1   Find a free legal copy")
        self.b1.clicked.connect(self.find_free)
        self.b2 = QPushButton("2   Open through my institution's library")
        self.b2.clicked.connect(self.via_library)
        self.b3 = QPushButton("3   Ask the author for a copy...")
        self.b3.clicked.connect(self.ask_author)
        self.b4 = QPushButton("4   Interlibrary loan request")
        self.b4.clicked.connect(self.ill)
        for b in (self.b1, self.b2, self.b3, self.b4):
            b.setMinimumHeight(38)
            steps.addWidget(b)
        v.addLayout(steps)
        f = QFormLayout()
        self.proxy = QLineEdit(app.cfg.get("library_proxy", ""))
        self.proxy.setPlaceholderText("e.g. https://ezproxy.youruniversity.ac.in/login?url=   (ask your librarian)")
        self.ill_form = QLineEdit(app.cfg.get("ill_form", ""))
        self.ill_form.setPlaceholderText("Your library's request form link (optional; {title} {doi} are filled in)")
        self.me = QLineEdit(app.cfg.get("my_name", ""))
        self.me.setPlaceholderText("Your name and post, for the request to the author")
        for w, k in ((self.proxy, "library_proxy"), (self.ill_form, "ill_form"), (self.me, "my_name")):
            w.editingFinished.connect(lambda w=w, k=k: self._save(k, w.text().strip()))
        f.addRow("Library access link", self.proxy)
        f.addRow("Interlibrary loan form", self.ill_form)
        f.addRow("Your name", self.me)
        v.addLayout(f)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        self.out.setHtml("<p>Tobofry looks for a free <b>legal</b> copy first (Unpaywall, OpenAlex, Europe PMC, PubMed "
                         "Central, arXiv). If there is none, open it through your institution's subscription, ask the "
                         "author, or request it from your library.</p>")
        from .pages2 import Worker
        self.w = Worker(self, self._found, on_fail=lambda m: self.out.setHtml(f"<p>Search failed: {html.escape(m)}</p>"))

    def _save(self, k, val):
        self.app.cfg[k] = val
        config.save_config(self.app.cfg)

    # ------------------------------------------------------------------ 1 free legal copy
    def find_free(self):
        if self.w.busy():
            return
        ref, email = self.ref, self.app.cfg.get("email", "")
        pid = self.app.current_pid
        dest = (Path(self.app.db.get_project(pid)["folder"]) / "pdf_library") if pid else Path.home() / "Downloads"

        def job():
            c = FT.candidates(ref.get("doi"), ref.get("title"), email)
            f, src = FT.download_pdf(c, dest, ref.get("title") or FT.clean_doi(ref.get("doi")) or "paper")
            return c, f, src
        self.out.setHtml("<p>Searching free legal copies...</p>")
        self.w.start(job)

    def _found(self, res):
        cands, f, src = res
        h = []
        if f:
            h.append(f"<p style='color:#15803d;font-size:12pt'><b>Found and saved</b> from {html.escape(src)}: "
                     f"{html.escape(Path(f).name)}</p>")
            self._add_to_library(f)
        elif cands:
            h.append("<p><b>Free legal versions found</b> (open in your browser; some are author manuscripts):</p>")
        else:
            h.append("<p style='color:#b45309'><b>No free legal copy found.</b> Try step 2 (your library), 3 (the "
                     "author) or 4 (interlibrary loan).</p>")
        h += [f"<p>\u2022 <a href='{html.escape(c['url'])}'>{html.escape(c['source'])}</a>"
              f"{' (PDF)' if c['pdf'] else ''}</p>" for c in cands[:8]]
        self.out.setHtml("".join(h))
        self.found_file = f

    def _add_to_library(self, f):
        try:
            from .pages5 import store
            from pypdf import PdfReader
            rd = PdfReader(str(f))
            pages = [(pg.extract_text() or "") for pg in rd.pages]
            store(self.app).pdf_add(self.app.current_pid, Path(f), (self.ref.get("title") or Path(f).stem)[:200],
                                    pages, FT.clean_doi(self.ref.get("doi")))
            self.app.status("Added to this paper's PDF library.")
        except Exception as e:  # noqa: BLE001
            self.app.status(f"Saved, but not added to the PDF library: {e}")

    # ------------------------------------------------------------------ 2 library
    def via_library(self):
        proxy = self.proxy.text().strip()
        if not proxy:
            QMessageBox.information(self, "Tobofry", "Enter your library's access link first (below). Your university "
                                    "library gives it, e.g. https://ezproxy.youruniversity.ac.in/login?url=\n\nIt opens "
                                    "the publisher's page with your institution's subscription.")
            self.proxy.setFocus()
            return
        self._save("library_proxy", proxy)
        link = FT.proxy_link(proxy, self.ref.get("doi"), self.ref.get("url", ""))
        if not link:
            QMessageBox.information(self, "Tobofry", "This reference has no DOI or link to open.")
            return
        webbrowser.open(link)

    # ------------------------------------------------------------------ 3 author
    def ask_author(self):
        name = self.me.text().strip()
        self._save("my_name", name)
        subject, body = FT.author_request(self.ref, name)
        d = QDialog(self)
        d.setWindowTitle("Request a copy from the author")
        d.resize(640, 480)
        dv = QVBoxLayout(d)
        dv.addWidget(QLabel("Check and change the message, add the author's email (it is on the article page), then "
                            "open it in your email app to send it yourself."))
        to = QLineEdit(self.ref.get("email", ""))
        to.setPlaceholderText("author's email address")
        subj = QLineEdit(subject)
        box = QPlainTextEdit(body)
        fl = QFormLayout()
        fl.addRow("To", to)
        fl.addRow("Subject", subj)
        dv.addLayout(fl)
        dv.addWidget(box, 1)
        row = QHBoxLayout()
        b = QPushButton("Open in my email app")
        b.clicked.connect(lambda: (webbrowser.open(FT.mailto(to.text().strip(), subj.text(), box.toPlainText())),
                                   d.accept()))
        c = QPushButton("Copy message")
        c.clicked.connect(lambda: __import__("PySide6.QtWidgets", fromlist=["QApplication"]).QApplication.clipboard()
                          .setText(box.toPlainText()))
        x = QPushButton("Cancel")
        x.clicked.connect(d.reject)
        row.addWidget(b)
        row.addWidget(c)
        row.addStretch(1)
        row.addWidget(x)
        dv.addLayout(row)
        d.exec()

    # ------------------------------------------------------------------ 4 interlibrary loan
    def ill(self):
        form = self.ill_form.text().strip()
        if not form:
            QMessageBox.information(self, "Tobofry", "Enter your library's interlibrary-loan (document delivery) form "
                                    "link below. In India many university libraries offer document delivery, for "
                                    "example through DELNET; your librarian can give the link.")
            self.ill_form.setFocus()
            return
        self._save("ill_form", form)
        webbrowser.open(FT.ill_link(form, self.ref))


def find_full_text(app, ref, parent=None):
    d = FullTextDialog(app, ref, parent)
    d.setWindowModality(Qt.WindowModality.ApplicationModal)
    d.show()
    d.find_free()
    return d
