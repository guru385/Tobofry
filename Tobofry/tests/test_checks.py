"""5 Check (quick, official report, paid checks) and Find full text by legal routes."""
import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from docx import Document

from tobofry.services import fulltext as FT, http, similarity as SIM


def _paper(p):
    d = Document()
    d.add_paragraph("Introduction", style="Heading 1")
    d.add_paragraph("Space debris threatens satellites. As Kessler wrote, \u201cthe density of objects in low orbit "
                    "will eventually lead to a cascade of collisions that makes some orbits unusable for generations\u201d.")
    d.add_paragraph("We studied mitigation strategies in India and elsewhere.")
    d.add_paragraph("References", style="Heading 1")
    d.add_paragraph("1. Kessler DJ, Cour-Palais BG (1978) Collision frequency of artificial satellites. J Geophys Res "
                    "83:2637-2646. doi:10.1029/JA083iA06p02637")
    d.add_paragraph("2. Liou JC (2011) An active debris removal parametric study. Adv Space Res 47:1865-1876.")
    d.add_paragraph("Appendix A", style="Heading 1")
    d.add_paragraph("Table of objects.")
    d.save(p)
    return p


def _pdf(path, text):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams["pdf.fonttype"] = 42
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(6, 3))
    fig.text(0.05, 0.5, text)
    fig.savefig(path)
    plt.close(fig)
    return path


def test_clean_copy_removes_references_and_quotes(tmp_path):
    text, info = SIM.paper_text(_paper(tmp_path / "p.docx"))
    assert info["reference_list_removed"] and info["quotes_removed"] == 1
    assert "Kessler DJ" not in text and "cascade of collisions" not in text
    assert "Appendix A" in text and "mitigation strategies" in text
    out, info2 = SIM.clean_copy(tmp_path / "p.docx", tmp_path / "sim")
    assert out.exists() and "Liou" not in " ".join(p.text for p in Document(str(out)).paragraphs)


@pytest.mark.parametrize("txt,pct", [("DrillBit Similarity Report  Similarity 7 %", 7.0),
                                     ("Turnitin Originality Report  Similarity Index 12%", 12.0),
                                     ("iThenticate  Overall Similarity 23%", 23.0)])
def test_read_report_pdf(tmp_path, txt, pct):
    r = SIM.read_report(_pdf(tmp_path / "r.pdf", txt))
    assert r["percent"] == pct
    assert r["service"] in txt


def test_read_report_html(tmp_path):
    f = tmp_path / "r.html"
    f.write_text("<html><b>Copyleaks</b> report: <span>4.5% overall similar</span></html>")
    assert SIM.read_report(f) == {"percent": 4.5, "service": "Copyleaks", "pages": 0}


class _R:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, json.dumps(data)

    def json(self):
        return self._d


def test_winston_and_plagcheck(monkeypatch):
    sent = {}

    def post(url, json=None, data=None, headers=None, timeout=0):
        sent["url"], sent["headers"] = url, headers
        if "gowinston" in url:
            sent["body"] = json
            return _R(200, {"result": {"score": 18}, "credits_used": 200, "credits_remaining": 1800,
                            "sources": [{"url": "https://a.org/x", "title": "A paper", "score": 12,
                                         "plagiarismFound": [{"sequence": "space debris threatens satellites"}]}],
                            "attackDetected": {"zero_width_space": False, "homoglyph_attack": False}})
        return _R(200, {"success": True, "data": {"text": {"id": 77}}})
    calls = {"n": 0}

    def get(url, headers=None, timeout=0):
        if url.endswith("/77") and "/report/" not in url:
            calls["n"] += 1
            return _R(200, {"data": {"state": 5 if calls["n"] > 1 else 2}})
        return _R(200, {"data": {"report": {"percent": "9.50"},
                                 "report_data": {"sources": [{"link": "https://b.org", "plagiarism_percent": 6}]}}})
    monkeypatch.setattr(SIM.requests, "post", post)
    monkeypatch.setattr(SIM.requests, "get", get)
    monkeypatch.setattr(SIM.time, "sleep", lambda s: None)
    monkeypatch.setattr(http, "OFFLINE", False)
    r = SIM.winston("some text " * 60, "KEY")
    assert r["overall"] == 18 and r["sources"][0]["url"] == "https://a.org/x" and r["credits_remaining"] == 1800
    assert sent["headers"]["Authorization"] == "Bearer KEY" and "file" not in sent["body"]
    r = SIM.plagcheck("some text " * 60, "TOK")
    assert r["overall"] == 9.5 and r["sources"][0]["url"] == "https://b.org" and calls["n"] == 2
    assert sent["headers"] == {"X-API-TOKEN": "TOK"}
    assert SIM.estimate_credits("w " * 1000, "winston") == 2000 and SIM.estimate_credits("w " * 1000, "plagcheck") == 4


def test_fulltext_legal_routes_only(monkeypatch, tmp_path):
    def gj(url, params=None, headers=None, timeout=0):
        if "unpaywall" in url:
            return {"best_oa_location": {"url_for_pdf": "https://repo.univ.edu/paper.pdf", "host_type": "repository",
                                         "url_for_landing_page": "https://repo.univ.edu/paper"},
                    "oa_locations": [{"url_for_pdf": "https://sci-hub.se/10.1/x", "host_type": "repository"}]}
        if "openalex" in url:
            return {"best_oa_location": {"is_oa": True, "pdf_url": "https://libgen.rs/x.pdf"},
                    "open_access": {"oa_url": "https://journal.org/oa"}}
        return {"resultList": {"result": [{"pmcid": "PMC123", "isOpenAccess": "Y"}]}}
    monkeypatch.setattr(http, "get_json", gj)
    c = FT.candidates("https://doi.org/10.1/x")
    urls = [x["url"] for x in c]
    assert urls[0] == "https://repo.univ.edu/paper.pdf"
    assert not any("sci-hub" in u or "libgen" in u for u in urls)
    assert "https://europepmc.org/articles/PMC123?pdf=render" in urls

    class G:
        def __init__(self, url):
            self.status_code, self.url = 200, url
            self.content = b"%PDF-1.4 fake" if "repo" in url else b"<html>"
    monkeypatch.setattr(FT.requests, "get", lambda url, **k: G(url))
    monkeypatch.setattr(http, "OFFLINE", False)
    f, src = FT.download_pdf(c, tmp_path, "My paper: a study")
    assert f.exists() and f.read_bytes().startswith(b"%PDF") and src.startswith("Unpaywall")
    assert FT.proxy_link("https://ezproxy.x.ac.in/login?url=", "10.1/x") == \
        "https://ezproxy.x.ac.in/login?url=https://doi.org/10.1/x"
    assert FT.proxy_link("https://x.idm.oclc.org/login?qurl={url}", "10.1/x").endswith("https%3A%2F%2Fdoi.org%2F10.1%2Fx")
    assert FT.ill_link("https://lib.x/ill?t={title}&d={doi}", {"title": "A B", "doi": "10.1/x"}) == \
        "https://lib.x/ill?t=A%20B&d=10.1%2Fx"
    subj, body = FT.author_request({"title": "Debris", "authors": ["Kessler, D. J."], "doi": "10.1/x"}, "Dr. G")
    assert "Dear Dr. Kessler" in body and "https://doi.org/10.1/x" in body and subj.startswith("Request")
    assert FT.mailto("a@b.c", "S", "B x").startswith("mailto:a%40b.c?subject=S&body=B%20x")


@pytest.fixture()
def win(tmp_path, monkeypatch):
    (tmp_path / "a" / "Tobofry").mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "a"))
    (tmp_path / "a" / "Tobofry" / "settings.json").write_text(json.dumps(
        {"auto_check_updates": False, "projects_root": str(tmp_path / "P"), "provider": "No AI (checks only)",
         "use_languagetool": False, "ui_layout": "simple"}))
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(http, "OFFLINE", True)
    from tobofry.ui import simple, widgets
    monkeypatch.setattr(simple, "open_path", lambda *a: None)
    monkeypatch.setattr(widgets, "open_path", lambda *a: None)
    from tobofry.ui.main_window import MainWindow
    w = MainWindow(offline=True)
    w.add_files([str(_paper(tmp_path / "Paper.docx"))])

    def wait(page):
        end = time.time() + 30
        while page.w.busy() and time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        for _ in range(5):
            app.processEvents()
    return w, tmp_path, wait


def test_check_page(win, monkeypatch):
    w, tmp, wait = win
    w.goto("check")
    cp = w.pages["check"]
    assert "version 1" in cp.which.text()
    cp.quick()
    wait(cp)
    assert "similarity" in cp.out.toPlainText() and cp.hist.count() == 1
    out = cp.clean()
    assert out.exists()
    from PySide6.QtWidgets import QFileDialog
    rep = _pdf(tmp / "drillbit.pdf", "DrillBit Similarity Report  Similarity 6 %")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(rep), ""))
    cp.add_report()
    assert cp.hist.count() == 2 and "6%" in cp.out.toPlainText() and "acceptable" in cp.out.toPlainText()
    from tobofry.ui.simple import progress
    assert "check" in progress(w, w.current_pid)            # 6% -> offered to mark step 5 done (answered yes)
    monkeypatch.setattr(SIM, "winston", lambda text, key: {"service": "Winston AI", "overall": 31.0, "sources": [
        {"source": "Web page", "url": "https://x.org", "percent": 20.0, "sentences": ["abc"]}]})
    cp.paid.setCurrentIndex(cp.paid.findData("winston"))
    cp.key.setText("KEY")
    from tobofry import config
    monkeypatch.setattr(config, "set_api_key", lambda cfg, name, key: "memory")
    cp.paid_check()
    wait(cp)
    assert "31%" in cp.out.toPlainText() and "needs revision" in cp.out.toPlainText() and cp.hist.count() == 3


def test_full_text_dialog(win, monkeypatch):
    w, tmp, wait = win
    from tobofry.ui import fulltext_dialog as FD
    monkeypatch.setattr(FT, "candidates", lambda doi, title, email: [{"url": "https://repo.x/p.pdf",
                                                                        "source": "Unpaywall", "pdf": True}])
    pdf = _pdf(tmp / "found.pdf", "Debris removal results")

    def dl(c, dest, name):
        Path(dest).mkdir(parents=True, exist_ok=True)
        f = Path(dest) / "found.pdf"
        f.write_bytes(pdf.read_bytes())
        return f, "Unpaywall"
    monkeypatch.setattr(FT, "download_pdf", dl)
    opened = []
    monkeypatch.setattr(FD.webbrowser, "open", lambda u: opened.append(u))
    d = FD.find_full_text(w, {"title": "Debris removal", "doi": "10.1/x", "journal": "ASR", "year": 2011})
    wait(d)
    assert "Found and saved" in d.out.toPlainText()
    from tobofry.ui.pages5 import store
    assert any("Debris" in (x.get("title") or "") for x in store(w).pdf_list(w.current_pid))
    d.proxy.setText("https://ezproxy.x.ac.in/login?url=")
    d.via_library()
    assert opened[-1] == "https://ezproxy.x.ac.in/login?url=https://doi.org/10.1/x"
    assert w.cfg["library_proxy"] == "https://ezproxy.x.ac.in/login?url="
    d.ill_form.setText("https://lib.x/ill?d={doi}")
    d.ill()
    assert opened[-1] == "https://lib.x/ill?d=10.1%2Fx"
    d.close()
