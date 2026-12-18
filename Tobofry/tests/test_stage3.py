"""Stage 3 (version 1.4): revision workflow, change tracking by type, reference engine, guidelines/PRISMA,
journal submission package, file library, web search sources, open-access similarity, responsiveness."""
import os
import pathlib
import sys
import time
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from test_app import env  # noqa: F401
from tobofry.services import guidelines as G
from tobofry.services import http, refman, submission as SB, workflow as W
from tobofry.services.tracker import ChangeTracker

REFS = ["1. Smith J, Brown K. Phage therapy in wounds. J Wound Care. 2015;24:100-110. doi:10.1000/jwc.1",
        "2. Kumar A, Rao B. Bacteriophages for chronic infection. Lancet Infect Dis. 2018;18:200-210.",
        "3. Lee C. Antibiotic failure in diabetic foot. Diabetes Care. 2016;39:50-55.",
        "4. Patel D, Singh E, Chen F. Pseudomonas in ulcers. Wound Repair Regen. 2019;27:10-20.",
        "5. Old G. Resistance trends. BMJ. 2010;340:c100.",
        "6. Unused H. Never cited paper. Nature. 2012;480:1-2."]


def make_ms(path, image=False):
    from docx import Document
    from docx.shared import Inches
    d = Document()
    d.add_paragraph("Phage therapy for diabetic foot ulcers: a randomised pilot study")
    d.add_heading("Abstract", 1)
    d.add_paragraph("Diabetic foot ulcers infected with Staphylococcus aureus are difficult to treat and recieve "
                    "limited benefit from antibiotics [3]. We tested a phage cocktail in 40 patients and found that "
                    "wounds healed faster.")
    d.add_paragraph("Keywords: phage therapy; diabetic foot; wound healing")
    d.add_heading("Introduction", 1)
    p = d.add_paragraph("Bacteriophage therapy have been used for chronic wounds in many centres [2]. The organism ")
    r = p.add_run("Pseudomonas aeruginosa")
    r.italic = True
    p.add_run(" is common in such wounds and an unique challenge for clinicians [1, 4].")
    d.add_paragraph("It is important to note that the the resistance to antibiotics is increasing worldwide [5].")
    d.add_heading("Methods", 1)
    d.add_paragraph("Forty patients were randomised 1:1. The results was analysed using a t test, t(38) = 2.10, "
                    "p = 0.04, and the mean score was 3.47 (n = 20).")
    d.add_heading("Results", 1)
    d.add_paragraph("Wound area decreased by 42% in the phage group compared with 18% in controls [2, 3].")
    if image:
        from PIL import Image
        img = path.parent / "fig.png"
        Image.new("RGB", (1400, 900), "#88aadd").save(img)
        d.add_paragraph().add_run().add_picture(str(img), width=Inches(3))
        d.add_paragraph("Figure 1. Wound area over 28 days.")
        d.add_paragraph("Table 1. Baseline characteristics.")
        t = d.add_table(rows=2, cols=2)
        t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Group", "n", "Phage", "20"
    d.add_heading("References", 1)
    for t in REFS:
        d.add_paragraph(t)
    d.save(str(path))
    return path


@pytest.fixture(autouse=True)
def offline():
    http.OFFLINE = True
    yield
    http.OFFLINE = False


# ---------------------------------------------------------------- change tracker
def test_tracker_labels_and_outputs(tmp_path):
    from docx import Document
    src = make_ms(tmp_path / "m.docx")
    paras = [p.text for p in Document(str(src)).paragraphs]
    tr = ChangeTracker(paras)
    k = next(i for i, t in enumerate(paras) if t.startswith("Bacteriophage"))
    s = tr.slots[k]
    assert tr.set_text(s, s.text.replace("have been", "has been"), "grammar", "Word")
    assert tr.set_text(s, s.text.replace("an unique", "a unique"), "grammar", "Word")
    assert tr.set_text(s, s.text.replace("many centres", "several specialist centres"), "content", "AI")
    tr.insert_after(s, "A new sentence about recent studies [7].", "citation", "Lit")
    tr.delete(tr.slots[-1], "reference", "Refs")
    c = tr.counts()
    assert c["grammar"] and c["content"] and c["citation"] and c["reference"]
    for mode in ("clean", "colour", "tracked"):
        out = tmp_path / f"{mode}.docx"
        tr.write_docx(src, out, mode)
        assert out.exists()
    clean = Document(str(tmp_path / "clean.docx"))
    para = next(p for p in clean.paragraphs if p.text.startswith("Bacteriophage"))
    assert "has been used for chronic wounds in several specialist centres" in para.text
    assert any(r.italic and "aeruginosa" in r.text for r in para.runs)       # italics kept
    assert not any("Never cited" in p.text for p in clean.paragraphs)         # deleted paragraph gone
    x = zipfile.ZipFile(tmp_path / "tracked.docx").read("word/document.xml").decode()
    assert "Tobofry - Grammar and punctuation" in x and "Tobofry - Content / scientific revision" in x
    col = Document(str(tmp_path / "colour.docx"))
    assert col.paragraphs[0].text.startswith("Final version - all changes colour-coded")


# ---------------------------------------------------------------- references
def test_refman_renumber_delete_and_convert(tmp_path):
    from docx import Document
    texts = [p.text for p in Document(str(make_ms(tmp_path / "m.docx"))).paragraphs]
    r = refman.process(texts)
    body = "\n".join(r.body.values())
    assert "[1]" in body and "[3,4]" in body and len(r.entries) == 5          # [3]->[1]; uncited 6 removed
    assert r.entries[0].startswith("1. Lee C") and any("Unused" in x.text for x in r.removed)
    r2 = refman.process(texts, delete={5})                                    # delete Old 2010
    assert len(r2.entries) == 4 and not any("[5]" in t for t in r2.body.values())
    apa = refman.process(texts, "APA 7")
    assert any("(Lee, 2016)" in t for t in apa.body.values())
    assert apa.entries[0].startswith("Kumar, A., & Rao, B. (2018)") and "18, 200–210" in apa.entries[0]
    files = refman.export(apa, tmp_path / "refs")
    assert {f.suffix for f in files} == {".ris", ".bib", ".xml", ".json", ".docx", ".txt"}
    back = refman.process([t if i not in apa.body else apa.body[i] for i, t in enumerate(texts)][:texts.index(
        "References")] + ["References"] + apa.entries, "Vancouver")
    assert any("[1]" in t for t in back.body.values())                        # author-date -> numeric again


# ---------------------------------------------------------------- guidelines
def test_document_types_and_prisma():
    assert G.detect_type(["Antibiotics for X: a systematic review and meta-analysis", "Abstract"])[0] == "systematic"
    assert G.detect_type(["Project title", "Specific aims", "Work plan", "Budget justification"])[0] == "proposal"
    assert G.detect_type(["A rare infection: a case report", "Case presentation"])[0] == "case"
    assert G.guideline_for("research", ["Male mice were used", "Methods"]) == "ARRIVE Essential 10"
    texts = ["The searches identified 1,250 records. After removal of 250 duplicates, 1000 records were screened. "
             "In total 80 full-text articles were assessed and 12 studies were included."]
    c = G.prisma_numbers(texts)
    assert (c["identified"], c["duplicates"], c["screened"], c["assessed"], c["included"]) == (1250, 250, 1000, 80, 12)
    assert not G.prisma_problems(c)
    para = G.prisma_paragraph(c)
    assert "1,250 records" in para and "12 studies" in para
    rows = G.check("PRISMA 2020", texts)
    assert len(rows) == 27 and any(r["found"] for r in rows)


# ---------------------------------------------------------------- workflow
def test_workflow_offline_auto(tmp_path):
    from docx import Document
    src = make_ms(tmp_path / "m.docx")
    evs = []
    wf = W.Workflow(src, tmp_path / "wf", {}, events=evs.append)
    out = wf.run()
    final = [p.text for p in Document(str(wf.final)).paragraphs]
    joined = "\n".join(final)
    for fixed in ("receive", "has been used", "a unique", "The results were", "the resistance"[4:]):
        assert fixed in joined
    assert "[1]" in joined and not any("Unused" in t for t in final)
    for name in ("change_log_all_steps.xlsx", "workflow_report.docx", "workflow.json"):
        assert (out / name).exists()
    assert wf.coloured.exists() and wf.tracked.exists()
    st = W.load_state(out)
    assert st["status"] == "awaiting approval" and st["counts"]
    assert any(e["kind"] == "change" for e in evs) and any(e["kind"] == "step" and e["status"] == "done" for e in evs)


def test_workflow_manual_approval(tmp_path):
    src = make_ms(tmp_path / "m.docx")
    asked = []

    def ask(step, props):
        asked.append((step, len(props)))
        return props[:1]             # approve only the first proposal
    opts = W.default_options()
    opts["steps"]["word"]["mode"] = "manual"
    wf = W.Workflow(src, tmp_path / "wf", {}, options=opts, ask=ask)
    wf.run()
    assert asked and asked[0][0] == "word" and asked[0][1] > 1
    word_changes = [e for e in wf.tracker.log if e["step"].startswith("Word level")]
    assert len(word_changes) == 1


def test_approve_adds_version(tmp_path, env):
    from tobofry.db import ProjectDB
    db = ProjectDB(env / "t.db", env / "Projects")
    pid = db.create_project("WF")
    wf = W.Workflow(make_ms(tmp_path / "m.docx"), tmp_path / "wf", {})
    out = wf.run()
    st = W.approve(out, db, pid)
    assert st["status"] == "approved" and len(db.list_uploads(pid)) == 1


# ---------------------------------------------------------------- submission package
def test_submission_package_elsevier_and_plos(tmp_path):
    from docx import Document
    wf = W.Workflow(make_ms(tmp_path / "m.docx", image=True), tmp_path / "wf", {})
    wf.run()
    r = SB.build(wf.final, tmp_path / "sub", "Heliyon", dict(SB.PROFILES["Elsevier"]), {"title": "Phage"})
    names = {f.name for f in r["files"]}
    for n in ("Highlights.docx", "Graphical_abstract.tif", "Cover_letter.docx", "Declarations.docx",
              "Submission_checklist.docx", "Figure_legends.docx", "Table_1.docx"):
        assert n in names, n
    assert any(n.startswith("Figure_1") for n in names)
    hl = [p.text for p in Document(str(r["folder"] / "Highlights.docx")).paragraphs[1:]]
    assert 3 <= len(hl) <= 5 and all(len(h) <= 85 for h in hl)
    from PIL import Image
    assert Image.open(r["folder"] / "Graphical_abstract.tif").size == (1328, 531)
    man = Document(str(r["files"][0]))
    sect = man.sections[0]._sectPr.xml
    assert "lnNumType" in sect
    assert not man.inline_shapes                                   # figures taken out of the manuscript
    assert r["zip"].exists()
    decl = "\n".join(p.text for p in Document(str(r["folder"] / "Declarations.docx")).paragraphs)
    assert "generative AI" in decl
    r2 = SB.build(wf.final, tmp_path / "sub", "PLOS ONE", dict(SB.PROFILES["PLOS"]), {"title": "Phage"})
    assert ("Abstract length", "ok") in [c[:2] for c in r2["checks"]]
    assert any(c[0] == "Figure 1 resolution" for c in r2["checks"])      # 1400 x 900 px flagged as small


def test_journal_profiles():
    assert SB.profile_for("PLOS ONE")[0] == "PLOS"
    assert SB.profile_for("Some journal", "Elsevier B.V.")[0] == "Elsevier"
    assert SB.PROFILES["Elsevier"]["highlight_chars"] == 85 and SB.PROFILES["MDPI"]["abstract_max"] == 200


# ---------------------------------------------------------------- file library, web search, open-access check
def test_file_library(env, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog
    from tobofry.ui import library as LB
    QApplication.instance() or QApplication([])
    a, b = tmp_path / "a.docx", tmp_path / "b.csv"
    a.write_text("x")
    b.write_text("y")
    LB.remember(a)
    LB.remember(b)
    assert [x["name"] for x in LB.recent()] == ["b.csv", "a.docx"]
    assert [x["name"] for x in LB.recent("Documents (*.docx)")] == ["a.docx"]

    def fake_exec(self):
        self.chosen = [self.rows[0]["path"]]
        return 1
    monkeypatch.setattr(LB.LibraryDialog, "exec", fake_exec)
    path, _ = LB.pick_file(None, "Choose", "", "Documents (*.docx)")
    assert path == str(a)
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)


def test_web_sources_without_ai(monkeypatch):
    from tobofry.services import lit
    http.OFFLINE = False

    def fake(url, params=None, headers=None, timeout=30):
        if "wikipedia" in url:
            return {"query": {"search": [{"title": "Phage therapy", "snippet": "<b>Phage</b> therapy is"}]}}
        if "search.brave.com" in url:
            assert headers["X-Subscription-Token"] == "k"
            return {"web": {"results": [{"title": "T", "url": "https://x.org", "description": "d"}]}}
        if "localhost" in url:
            return {"results": [{"title": "S", "url": "https://s.org", "content": "c"}]}
        return {}
    monkeypatch.setattr(http, "get_json", fake)
    recs, rep = lit.search("phage therapy", ["Wikipedia", "Web (Brave)", "Web (SearXNG)"], 2020, 2026, 5,
                           {"brave_key": "k", "searxng_url": "http://localhost:8888"})
    assert rep == {"Wikipedia": 1, "Web (Brave)": 1, "Web (SearXNG)": 1}
    assert recs[0]["abstract"] == "Phage therapy is"
    recs, rep = lit.search("x", ["Web (Google via SerpAPI)"], 2020, 2026, 5, {})
    assert "error" in str(rep["Web (Google via SerpAPI)"])


def test_open_access_similarity(monkeypatch):
    from tobofry.services import oasim
    http.OFFLINE = False
    text = ("Bacteriophage therapy has been used for chronic wounds in many specialised centres around the world for "
            "decades now. ") * 2 + "A completely different sentence about statistics and sample sizes in clinical work."
    monkeypatch.setattr(http, "get_json", lambda url, params=None, **k: (
        {"resultList": {"result": [{"id": "1", "source": "MED", "pmcid": "PMC1", "title": "Phage", "pubYear": "2020"}]}}
        if "europepmc" in url else ({"results": []} if "openalex" in url else {"query": {"search": []}})))
    monkeypatch.setattr(http, "get_text", lambda url, **k: "<p>Bacteriophage therapy has been used for chronic wounds "
                                                           "in many specialised centres around the world.</p>")
    r = oasim.check(text, 5)
    assert r["overall"] > 10 and r["sources"][0]["url"].startswith("https://europepmc.org")


# ---------------------------------------------------------------- language speed / responsiveness
def test_checker_is_fast_and_grammar_rules():
    from tobofry.services import language as L
    paras = ["Bacteriophage therapy have been used widely. The results was clear and an unique finding emerged."] * 150
    t = time.time()
    L.Checker(set()).check(paras)
    L.Checker(set()).check(paras)
    assert time.time() - t < 20
    found = {(i.rule, i.replacements[0]) for i in L.Checker(set()).check(paras[:1]) if i.replacements}
    assert ("agree_sing", "has") in found and ("agree_plur", "were") in found and ("a_an_sound", "a") in found


# ---------------------------------------------------------------- GUI: run, monitor, approve, package
def test_workflow_page_end_to_end(env, monkeypatch):
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    from tobofry.ui import pages6
    from tobofry.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(pages6.ApprovalDialog, "exec", lambda self: 1)      # manual steps: apply ticked
    w = MainWindow(offline=True)
    w.cfg["provider"] = "No AI (checks only)"
    src = make_ms(env / "Manuscript.docx", image=True)
    w.add_files([str(src)])
    w.goto("workflow")
    pg = w.pages["workflow"]
    pg.file.refresh()
    assert pg.file.path()
    pg.start()
    end = time.time() + 120
    while pg.thread is not None and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(10):
        app.processEvents()
    assert pg.state and pg.state["status"] == "awaiting approval"
    assert pg.monitor is not None and pg.monitor.table.rowCount() > 3
    n_before = len(w.db.list_uploads(w.current_pid))
    pg.approve_final()
    assert pg.state["status"] == "approved" and len(w.db.list_uploads(w.current_pid)) == n_before + 1
    assert pg.b_submit.isEnabled()
    from tobofry.ui.submission import SubmissionDialog
    d = SubmissionDialog(w, pg.state["final"], pg.out)
    d.journal.setCurrentText("PLOS ONE")
    assert d.profile.currentText() == "PLOS" and d.abs_max.value() == 300
    d.build()
    end = time.time() + 120
    while d.res is None and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    assert d.res and d.res["zip"].exists()
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
