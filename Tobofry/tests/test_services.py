"""Offline tests for every phase 2-4 module (web APIs and AI are simulated)."""
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_engine import make_docx  # noqa: E402

from tobofry.services import bio, collab, convert, editorial, figs, http, lit, monitor, refs, stats  # noqa: E402


@pytest.fixture
def db(tmp_path):
    from tobofry.db import ProjectDB

    return ProjectDB(tmp_path / "t.db", tmp_path / "Projects")


def fake_web(monkeypatch):
    def get_json(url, params=None, headers=None, timeout=30):
        if "openalex" in url:
            return {"results": [{"title": "Persister cells in biofilms", "doi": "https://doi.org/10.1/a",
                                 "publication_year": 2025, "authorships": [{"author": {"display_name": "Ana Garcia"}}],
                                 "primary_location": {"source": {"display_name": "Microbiome"}},
                                 "abstract_inverted_index": {"We": [0], "show": [1]}}]}
        if "esearch" in url:
            return {"esearchresult": {"idlist": ["111"]}}
        if "esummary" in url:
            return {"result": {"111": {"title": "Persister cells in biofilms", "pubdate": "2025 Jan",
                                       "authors": [{"name": "Garcia A"}], "fulljournalname": "Microbiome",
                                       "articleids": [{"idtype": "doi", "value": "10.1/A"}],
                                       "name": "TP53", "description": "tumor protein p53"}}}
        if "uniprot" in url:
            return {"results": [{"primaryAccession": "P04637", "organism": {"scientificName": "Homo sapiens"},
                                 "proteinDescription": {"recommendedName": {"fullName": {"value": "Cellular tumor antigen p53"}}},
                                 "genes": [{"geneName": {"value": "TP53"}}], "sequence": {"length": 393}}]}
        return None
    monkeypatch.setattr(http, "get_json", get_json)


def test_literature_search_dedupes(monkeypatch):
    fake_web(monkeypatch)
    recs, rep = lit.search("biofilm persister", ["OpenAlex", "PubMed"], 2024, 2026)
    assert rep == {"OpenAlex": 1, "PubMed": 1}
    assert len(recs) == 1 and recs[0]["doi"] == "10.1/a" and recs[0]["abstract"] == "We show"


def test_reference_formats_roundtrip():
    r = refs.empty() | {"title": "Biofilms and tolerance", "authors": ["Smith, John", "Doe, Ann"], "year": "2019",
                        "journal": "J Microbiol", "volume": "12", "pages": "1-10", "doi": "10.1234/abc.1"}
    dup = dict(r, note="dup")
    lib, n = refs.dedupe([r, dup, refs.empty() | {"title": "Other", "year": "2020"}])
    assert n == 1 and len(lib) == 2
    ris = refs.to_ris(lib)
    back = refs.from_ris(ris)
    assert back[0]["title"] == r["title"] and back[0]["authors"] == r["authors"] and back[0]["pages"] == "1-10"
    bib = refs.to_bibtex(lib)
    assert "@article{smith2019" in bib
    assert refs.from_bibtex(bib)[0]["doi"] == "10.1234/abc.1"
    ET.fromstring(refs.to_endnote_xml(lib))  # well-formed XML


def test_reference_extraction_offline(tmp_path):
    src = tmp_path / "m.docx"
    make_docx(src)
    lib = refs.extract_from_manuscript(src, offline=True)
    assert len(lib) == 3 and lib[0]["doi"] == "10.1234/abc.1" and lib[0]["year"] == "2019"


def _q(n):
    from scipy.stats import norm
    return norm.ppf((np.arange(1, n + 1) - 0.5) / n)


def test_stats_recommend_run_and_reproduce(tmp_path):
    rng = np.random.default_rng(1)
    df = pd.DataFrame({"group": ["A"] * 30 + ["B"] * 30,
                       "value": np.r_[10 + 2 * _q(30), 12 + 2 * _q(30)],
                       "x": np.arange(60), "cat": ["yes", "no"] * 30})
    test, reasons = stats.recommend(df, "value", "group")
    assert test == "Welch t-test" and reasons
    res = stats.run(df, test, "value", "group")
    assert res["p"] < 0.05 and res["effect"][0] == "Cohen's d"
    assert stats.recommend(df, "cat", "group")[0] in ("Chi-square", "Fisher exact")
    assert stats.recommend(df, "value", "x")[0] in ("Pearson correlation", "Spearman correlation")
    for t in stats.TESTS:
        if t in ("Paired t-test", "Wilcoxon signed-rank", "Mann-Whitney U", "Welch t-test", "One-way ANOVA", "Kruskal-Wallis"):
            stats.run(df, t, "value", "group")
    out = stats.save_analysis(tmp_path / "a1", df, None, res, reasons)
    for f in ("data.csv", "analysis.py", "results.json"):
        assert (out / f).exists()
    r = subprocess.run([sys.executable, "analysis.py"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0 and "pvalue" in r.stdout


def test_every_figure_type(tmp_path):
    rng = np.random.default_rng(2)
    n = 60
    df = pd.DataFrame({"g": ["ctrl", "trt"] * 30, "y": rng.normal(5, 1, n), "x": rng.normal(0, 1, n),
                       "fc": rng.normal(0, 2, n), "p": rng.uniform(1e-6, 1, n), "score": rng.uniform(0, 1, n),
                       "label": rng.integers(0, 2, n), "time": rng.uniform(1, 50, n), "event": rng.integers(0, 2, n),
                       "est": rng.uniform(0.5, 2, n), "lower": 0.3, "upper": 2.5, "name": [f"s{i}" for i in range(n)]})
    args = {"Bar (mean ± SD)": dict(y="y", group="g"), "Box plot": dict(y="y", group="g"),
            "Violin plot": dict(y="y", group="g"), "Scatter + fit": dict(x="x", y="y"), "Line": dict(x="x", y="y"),
            "Histogram": dict(y="y"), "Heatmap": dict(), "Correlation matrix": dict(),
            "Volcano": dict(x="fc", y="p", group="name"), "ROC curve": dict(x="score", y="label"),
            "Kaplan-Meier": dict(x="time", y="event", group="g"), "PCA": dict(group="g"),
            "Forest plot": dict(x="name", y="est"), "Phylogenetic tree": dict()}
    for kind in figs.KINDS:
        extra = {"newick": "((A:0.1,B:0.2):0.3,(C:0.2,D:0.1):0.2);"} if kind == "Phylogenetic tree" else {}
        d = df.head(8) if kind == "Forest plot" else df
        fig = figs.make(d, kind, title=kind, extra=extra, **args[kind])
        paths = figs.save(fig, str(tmp_path / re.sub(r"\W+", "_", kind)), formats=("png",), dpi=100)
        assert Path(paths[0]).stat().st_size > 1000, kind


class AI:
    def describe(self):
        return "fake"

    def chat(self, system, user, json_mode=True):
        if "Convert this manuscript into: Patent application draft" in user:
            return json.dumps({"title": "Anti-persister method", "sections": [{"heading": "Field", "paragraphs": ["x"]}],
                               "missing_information": ["Inventors"], "claims": [{"number": 1, "text": "A method.", "depends_on": None},
                                                                                {"number": 2, "text": "The method of claim 1.", "depends_on": 1}]})
        if "slide presentation" in user:
            return json.dumps({"title": "Talk", "subtitle": "s", "slides": [{"title": "Aim", "bullets": ["a", "b"], "notes": "n"}]})
        if "Split this decision letter" in user:
            return json.dumps({"decision": "major revision", "reviewers": [{"name": "Reviewer 1", "comments": [
                {"id": "R1.1", "text": "The introduction overstates importance.", "type": "major", "section_hint": "introduction"},
                {"id": "R1.2", "text": "Please report the exact survival value.", "type": "minor", "section_hint": "results"},
                {"id": "R1.3", "text": "Nice study.", "type": "praise"}]}]})
        if "PARAGRAPH INDEX" in user:
            intro = int(re.search(r"P(\d+) \[introduction\] Antibiotic", user).group(1))
            res = int(re.search(r"P(\d+) \[results\] Survival", user).group(1))
            return json.dumps({"map": {"R1.1": [intro], "R1.2": [res]}})
        if "Reviewer comment R1.1" in user:
            pid = int(re.search(r"<<P(\d+)", user).group(1))
            return json.dumps({"action": "revised", "response": "We toned this down.", "author_todo": "",
                               "edits": [{"id": pid, "revised_text": "Antibiotic tolerance in biofilms contributes to chronic infection [1, 2]."}]})
        if "Reviewer comment R1.2" in user:
            pid = int(re.search(r"<<P(\d+)", user).group(1))
            return json.dumps({"action": "revised", "response": "Changed.", "author_todo": "",
                               "edits": [{"id": pid, "revised_text": "Survival was 47% after treatment (Table 1, Figure 1)."}]})
        return "{}"


def test_convert_patent_and_slides(tmp_path):
    src = tmp_path / "m.docx"
    make_docx(src)
    data = convert.convert(AI(), src, "Patent application draft")
    out = convert.write_docx(data, "Patent application draft", tmp_path / "p.docx")
    from docx import Document

    d = Document(str(out))
    assert convert.IP_LABEL in d.sections[0].header.paragraphs[0].text
    assert any("depends on claim 1" in p.text for p in d.paragraphs)
    deck = convert.write_pptx(convert.slides(AI(), src), tmp_path / "t.pptx")
    from pptx import Presentation

    assert len(Presentation(str(deck)).slides) == 2
    assert Path(convert.graphical_abstract_png(data, tmp_path / "ga.png")).exists()


def test_editorial_workflow(tmp_path):
    src = tmp_path / "m.docx"
    make_docx(src)
    rows, split = editorial.process(AI(), src, "Reviewer 1: ... (letter text)", tmp_path / "ed", log=lambda *a: None)
    st = {r["id"]: r["status"] for r in rows}
    assert st["R1.1"] == "completed" and st["R1.3"] == "completed"
    assert st["R1.2"] == "pending (author)"   # number change in Results was blocked
    for f in ("revised_manuscript_tracked_changes.docx", "response_to_reviewers.docx", "revision_completion_report.xlsx"):
        assert (tmp_path / "ed" / f).exists()
    xml = zipfile.ZipFile(tmp_path / "ed" / "revised_manuscript_tracked_changes.docx").read("word/document.xml").decode()
    assert "<w:ins " in xml and "47%" not in xml


def test_bio_lookup(monkeypatch):
    fake_web(monkeypatch)
    rows = bio.lookup("UniProt (proteins)", "TP53 human")
    assert rows[0]["id"] == "P04637" and "TP53" in rows[0]["name"]
    assert bio.lookup("NCBI Gene", "TP53")[0]["id"] == "GeneID:111"
    with pytest.raises(RuntimeError):
        bio.lookup("Patents (Lens.org)", "biofilm")


def test_monitor_and_collaboration(db, tmp_path, monkeypatch):
    fake_web(monkeypatch)
    pid = db.create_project("Biofilm")
    src = tmp_path / "m.docx"
    make_docx(src)
    db.add_upload(pid, src)
    db.add_task(pid, "Check references")
    db.add_watch(pid, "biofilm persister")
    notes = monitor.run_once(db, log=lambda *a: None)
    text = Path(notes[pid]).read_text(encoding="utf-8")
    for h in ("What was discovered", "What changed", "What was completed", "What requires attention",
              "New tools", "next tasks"):
        assert h in text
    assert "Persister cells in biofilms" in text
    assert monitor.run_once(db, log=lambda *a: None)  # second run: nothing new, still writes a note
    assert db.list_search_log(pid)
    db.add_reference(pid, refs.empty() | {"title": "T", "doi": "10.1/x"})
    db.add_shared_note(pid, "Guru", "Please check Table 1")
    pkg = collab.export_package(db, pid, tmp_path, author="Guru")
    new = collab.import_package(db, pkg)
    assert db.list_uploads(new) and db.list_references(new) and db.list_shared_notes(new)
    assert Path(db.list_uploads(new)[0]["stored_path"]).exists()


CSL_DEP = """<?xml version="1.0" encoding="utf-8"?>
<style xmlns="http://purl.org/net/xbiblio/csl" version="1.0" default-locale="en-US">
  <info><title>Journal of Antimicrobial Chemotherapy</title>
    <link href="http://www.zotero.org/styles/oxford-university-press-scimed-numeric" rel="independent-parent"/>
    <category citation-format="numeric"/><category field="medicine"/></info></style>"""


def test_reference_styles_and_journal_detection(monkeypatch):
    from tobofry.services import journals, styles

    rec = {"authors": ["Smith, John", "Doe, Ann B"], "year": "2019", "title": "Biofilms and tolerance",
           "journal": "J Microbiol", "volume": "12", "issue": "3", "pages": "1-10", "doi": "10.1234/abc.1"}
    out = {s: styles.fmt_ref(rec, s, 1) for s in styles.STYLES}
    assert out["Vancouver"] == "1. Smith J, Doe AB. Biofilms and tolerance. J Microbiol. 2019;12(3):1-10. doi:10.1234/abc.1"
    assert out["APA 7"].startswith("Smith, J., & Doe, A. B. (2019). Biofilms and tolerance. J Microbiol, 12(3), 1–10.")
    assert out["IEEE"].startswith("[1] J. Smith and A. B. Doe, “Biofilms and tolerance,” J Microbiol, vol. 12")
    assert "(2019)" in out["Nature"] and "Smith, J. & Doe, A. B." in out["Nature"]
    assert styles.in_text(rec, "APA 7") == "(Smith & Doe, 2019)" and styles.in_text(rec, "Vancouver", 4) == "[4]"
    bib = styles.bibliography([rec, dict(rec, authors=["Adams, Zoe"])], "Harvard")
    assert bib[0].startswith("Adams")              # author-date lists are alphabetical

    def get_text(url, params=None, headers=None, timeout=30):
        return CSL_DEP if url.endswith("dependent/journal-of-antimicrobial-chemotherapy.csl") else None
    monkeypatch.setattr(http, "get_text", get_text)
    st = journals.reference_settings("Journal of Antimicrobial Chemotherapy")
    assert st["style"] == "Vancouver"
    assert st["citation_format"] == "numeric" and "oxford" in st["csl"]
    st2 = journals.reference_settings("Unknown Journal Of Nothing", "psychology")
    assert st2["style"] == "APA 7" and "No journal style file" in st2["source"]

    def get_json(url, params=None, headers=None, timeout=30):
        if url.endswith("/sources") and "openalex:" in (params or {}).get("filter", ""):
            return {"results": [{"id": "https://openalex.org/S1", "display_name": "Biofilm", "issn_l": "2590-2075",
                                 "host_organization_name": "Elsevier", "is_oa": True, "is_in_doaj": True,
                                 "apc_usd": 2000, "works_count": 500, "type": "journal",
                                 "summary_stats": {"2yr_mean_citedness": 5.1, "h_index": 30}}]}
        if url.endswith("/sources"):
            return {"results": [{"id": "https://openalex.org/S1", "display_name": "Biofilm", "is_oa": True,
                                 "summary_stats": {}, "type": "journal"}]}
        if url.endswith("/works"):
            return {"results": [{"primary_location": {"source": {"id": "https://openalex.org/S1",
                                                                  "display_name": "Biofilm", "type": "journal"}}}] * 3}
    monkeypatch.setattr(http, "get_json", get_json)
    assert journals.search("biofilm")[0]["name"] == "Biofilm"
    sug = journals.suggest_for_topic("persister cells in biofilms")
    assert sug[0]["matching_papers"] == 3 and sug[0]["apc_usd"] == 2000


def test_no_ai_mode_and_switchable_checks(tmp_path):
    from test_engine import FakeClient
    from tobofry.core.pipeline import Pipeline
    from tobofry.core.providers import make_llm

    src = tmp_path / "m.docx"
    make_docx(src)
    out = Pipeline(make_llm("No AI (checks only)", "", ""), "R", {}, log=lambda *a: None, offline=True).run(src, tmp_path / "o")
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert run["changelog"] == [] and (out / "05_verification_evidence_report.docx").exists()
    assert any("never cited" in u["issue"] for u in run["unresolved"])   # checks still ran
    cfg = {"protect_results_numbers": False, "check_unverified_dois": False, "chunk_chars": 300}
    out2 = Pipeline(FakeClient(), "R", cfg, log=lambda *a: None, offline=True).run(src, tmp_path / "o2")
    run2 = json.loads((out2 / "run.json").read_text(encoding="utf-8"))
    applied = [r for r in run2["changelog"] if r["status"] == "Applied"]
    assert any("54%" in r["revised"] and "Check switched off" in r["reason"] for r in applied)
    assert any("switched off" in u["issue"] for u in run2["unresolved"])
