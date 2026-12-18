"""Offline end-to-end test with a fake AI provider. Run:  python -m pytest -q"""
import json
import re
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402

from tobofry.core.pipeline import Pipeline  # noqa: E402
from tobofry.core.updater import is_newer  # noqa: E402
from tobofry.core.providers import parse_json  # noqa: E402


class FakeClient:
    def describe(self):
        return "fake/test-model"

    def chat(self, system, user, json_mode=True):
        if "TASK: analyze" in user:
            return json.dumps({"title": "Test", "field": "Microbiology", "manuscript_type": "original research article",
                               "summary": "A test.", "keywords": ["biofilm"], "search_queries": ["biofilm antibiotics"]})
        if "TASK: revise" in user:
            ids = [int(x) for x in re.findall(r"<<P(\d+) \|", user)]
            texts = dict(re.findall(r"<<P(\d+) \| section=\w+>>\n(.*?)(?=\n\n<<P|\n\nReturn JSON|\Z)", user, re.S))
            edits, issues = [], []
            for i in ids:
                t = texts[str(i)].strip()
                if "is very important" in t:
                    edits.append({"id": i, "revised_text": t.replace("is very important", "is clinically important"),
                                  "category": "clarity", "issue": "wordy", "change": "removed 'very'",
                                  "reason": "concision", "evidence": "language"})
                if "45%" in t:  # attempt to change a Results number -> must be rejected
                    edits.append({"id": i, "revised_text": t.replace("45%", "54%"), "category": "accuracy",
                                  "issue": "x", "change": "y", "reason": "z", "evidence": "none"})
                if "fake doi" in t:
                    edits.append({"id": i, "revised_text": t + " See 10.9999/made.up.", "category": "update",
                                  "issue": "x", "change": "y", "reason": "z", "evidence": "none"})
            return json.dumps({"edits": edits,
                               "claims": [{"id": ids[0], "claim": "Biofilms tolerate antibiotics", "status": "Verified",
                                           "basis": "model knowledge", "note": "", "source": ""}],
                               "issues": issues})
        if "TASK: global_checks" in user:
            return "```json\n" + json.dumps({"consistency": [{"claim": "Abstract says 45%", "location": "Abstract",
                                                             "status": "Verified", "basis": "manuscript-internal", "note": ""}],
                                            "figures_tables": [{"item": "Table 1", "checks": "values", "status": "ok?",
                                                                "note": "fine", "suggested_fix": ""}]}) + "\n```"
        return "{}"


def make_docx(path):
    d = Document()
    d.add_heading("Biofilm tolerance study", 0)
    d.add_heading("Abstract", 1)
    d.add_paragraph("Biofilm tolerance is very important. We observed 45% survival [1].")
    d.add_heading("Introduction", 1)
    d.add_paragraph("Antibiotic tolerance in biofilms is very important for chronic infection [1, 2].")
    d.add_paragraph("This sentence mentions a fake doi to trigger the guard.")
    d.add_heading("Results", 1)
    d.add_paragraph("Survival was 45% after treatment (Table 1, Figure 1).")
    d.add_paragraph("Table 1. Survival by treatment.")
    d.add_paragraph("Figure 2. Never cited figure.")
    d.add_heading("Conclusion", 1)
    d.add_paragraph("Tolerance is very important and deserves study.")
    d.add_heading("References", 1)
    d.add_paragraph("[1] Smith J, Doe A. Biofilms and tolerance. J Microbiol. 2019;12:1-10. doi:10.1234/abc.1")
    d.add_paragraph("[2] Lee K. Persister cells. Nat Rev. 2020;5:100-110.")
    d.add_paragraph("[3] Uncited R. Something. 2018.")
    d.save(path)


def test_end_to_end(tmp_path):
    src = tmp_path / "manuscript.docx"
    make_docx(src)
    before = src.read_bytes()
    cfg = {"verify_references": True, "search_recent": True, "max_new_refs": 5, "chunk_chars": 300,
           "protect_field_paragraphs": True}
    out = Pipeline(FakeClient(), "Revise.", cfg, log=lambda *a: None, offline=True).run(src, tmp_path / "out")
    assert src.read_bytes() == before
    names = sorted(p.name for p in out.iterdir())
    for expected in ["01_original_manuscript.docx", "02_revised_manuscript_clean.docx",
                     "03_revised_manuscript_tracked_changes.docx", "04_change_log.xlsx",
                     "05_verification_evidence_report.docx", "06_corrected_reference_list.docx",
                     "07_figures_tables_review.docx", "08_unresolved_issues_and_actions.docx", "run.json"]:
        assert expected in names, names
    clean = "\n".join(p.text for p in Document(out / "02_revised_manuscript_clean.docx").paragraphs)
    assert "is very important" not in clean
    assert "45%" in clean and "54%" not in clean          # Results number protected
    assert "10.9999/made.up" not in clean                  # unverified DOI rejected
    xml = zipfile.ZipFile(out / "03_revised_manuscript_tracked_changes.docx").read("word/document.xml").decode()
    assert "<w:ins " in xml and "<w:del " in xml and "w:delText" in xml
    run = json.loads((out / "run.json").read_text())
    assert any("Not applied" in r["status"] for r in run["changelog"])
    # re-revision
    out2 = Pipeline(FakeClient(), "Revise.", cfg, log=lambda *a: None, offline=True).run(src, tmp_path / "out", previous_run=out)
    assert (out2 / "00_draft_comparison_tracked.docx").exists()


def test_version_compare():
    assert is_newer("v1.2.0", "1.1.9")
    assert not is_newer("1.0.0", "1.0.0")
    assert is_newer("1.10.0", "1.9.3")


def test_parse_json():
    assert parse_json("Sure! ```json\n{\"a\": 1}\n```") == {"a": 1}


def test_reference_verifier_with_simulated_crossref():
    from tobofry.core.references import RefVerifier

    record = {"DOI": "10.1234/abc.1", "title": ["Biofilms and tolerance"], "container-title": ["Journal of Microbiology"],
              "short-container-title": ["J Microbiol"], "volume": "12", "page": "1-10",
              "author": [{"family": "Smith", "given": "John"}, {"family": "Doe", "given": "Ann"}],
              "issued": {"date-parts": [[2019]]}}
    retracted = dict(record, DOI="10.1234/ret", title=["Bad paper"], **{"updated-by": [{"type": "retraction"}]})

    class V(RefVerifier):
        def _get(self, url, params=None):
            if "openalex" in url:
                return {"is_retracted": "ret" in url}
            if url.endswith("10.1234/abc.1"):
                return {"message": record}
            if url.endswith("10.1234/ret"):
                return {"message": retracted}
            if "query.bibliographic" in (params or {}):
                return {"message": {"items": [record]}}
            return None

    v = V()
    ok = v.verify(1, 0, "[1] Smith J, Doe A. Biofilms and tolerance. J Microbiol. 2019;12:1-10. doi:10.1234/abc.1")
    assert ok.status == "Verified", ok.issues
    wrong = v.verify(2, 1, "[2] Smith J, Doe A. Biofilms and tolerance. J Microbiol. 2017;13:1-10. doi:10.1234/abc.1")
    assert wrong.status == "Partially verified" and any("Year" in i for i in wrong.issues)
    nodoi = v.verify(3, 2, "[3] Smith J, Doe A. Biofilms and tolerance. J Microbiol. 2019;12:1-10.")
    assert any("DOI missing" in i for i in nodoi.issues)
    ret = v.verify(4, 3, "[4] Smith J. Bad paper. J Microbiol. 2019;12:1-10. doi:10.1234/ret")
    assert ret.retracted and ret.status == "Incorrect"


def test_new_reference_insertion(tmp_path, monkeypatch):
    import tobofry.core.pipeline as pl

    lit = [{"lid": "L1", "doi": "10.5555/new.2025", "title": "New biofilm tolerance mechanisms", "year": 2025,
            "authors": ["Ana Garcia", "Bo Chen", "C Diaz"], "journal": "Microbiome", "volume": "13", "issue": "2",
            "pages": "45-60", "abstract": "We show ...", "url": "https://doi.org/10.5555/new.2025", "query": "q"}]
    monkeypatch.setattr(pl, "search_recent", lambda *a, **k: lit)

    class C(FakeClient):
        def chat(self, system, user, json_mode=True):
            if "TASK: revise" in user and "chronic infection" in user:
                i = int(re.search(r"<<P(\d+) \| section=introduction>>\nAntibiotic", user).group(1))
                return json.dumps({"edits": [{"id": i, "revised_text": "Antibiotic tolerance in biofilms is very "
                                              "important for chronic infection [1, 2], and new mechanisms were recently described [[L1]]. [[L9]]",
                                              "category": "update", "issue": "outdated", "change": "added 2025 evidence",
                                              "reason": "update", "evidence": "L1"}], "claims": [], "issues": []})
            return super().chat(system, user, json_mode)

    src = tmp_path / "m.docx"
    make_docx(src)
    out = Pipeline(C(), "Revise.", {"max_new_refs": 5, "chunk_chars": 5000}, log=lambda *a: None, offline=True).run(src, tmp_path / "o")
    clean = [p.text for p in Document(out / "02_revised_manuscript_clean.docx").paragraphs]
    joined = "\n".join(clean)
    assert "recently described [4]." in joined and "[[L" not in joined
    assert clean[-1].startswith("[4] Garcia A, Chen B, Diaz C (2025). New biofilm tolerance mechanisms")
    xml = zipfile.ZipFile(out / "03_revised_manuscript_tracked_changes.docx").read("word/document.xml").decode()
    assert "Garcia A" in xml
