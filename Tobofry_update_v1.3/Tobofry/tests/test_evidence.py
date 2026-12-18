"""Evidence review: claims, verified new references, AI guard rails, severity, and saving references."""
import json
import os
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tobofry.services import evidence as EV, http, lit
from test_app import env  # noqa: F401

PARAS = ["Introduction",
         "Biofilm infections are a leading cause of chronic wound failure worldwide. To date, no study has examined "
         "phage therapy in diabetic foot biofilms [1]. Antibiotics always cure chronic biofilm infections in diabetic patients.",
         "Methods",
         "Samples were collected from 40 patients.",
         "References",
         "[1] Smith J (2012). Old biofilm paper. J Wound. https://doi.org/10.1/old"]

CAND = {"title": "Phage therapy for diabetic foot biofilm infections: a randomised trial", "year": 2025,
        "journal": "Lancet Infect Dis", "authors": ["Kumar, A", "Rao, B", "Lee, C"], "doi": "10.1016/new.2025",
        "abstract": "Phage therapy reduced biofilm burden in 62% of diabetic foot wounds."}


def _mock(monkeypatch):
    monkeypatch.setattr(http, "OFFLINE", False)
    monkeypatch.setattr(lit, "search", lambda q, s, y0, y1, per_source=5, log=None: ([dict(CAND)], {}))

    def gj(url, params=None, **k):
        if "filter" in (params or {}):
            return {"message": {"items": []}}
        return {"message": {"title": [CAND["title"]], "DOI": CAND["doi"], "author": [{"family": "Kumar", "given": "A"}],
                            "container-title": ["Lancet Infect Dis"], "issued": {"date-parts": [[2025]]}}}
    monkeypatch.setattr(http, "get_json", gj)


def test_claims_and_structure():
    cl = EV.find_claims(PARAS)
    texts = [c["text"] for c in cl]
    assert any("leading cause" in t for t in texts) and any("To date" in t for t in texts)
    assert not any("Samples were collected" in t for t in texts)        # Methods skipped
    assert EV.reference_entries(PARAS)[1] == 5 and EV.citation_style(PARAS) == "numeric"


def test_rules_without_ai(monkeypatch):
    _mock(monkeypatch)
    res = EV.review(PARAS)
    acts = {(g.action, g.severity) for g in res}
    assert ("add_citation", "Major") in acts            # unsupported 'leading cause' claim
    assert ("outdated", "Major") in acts                # 'to date' with a 2012 reference
    assert any(g.action == "overstated" for g in res)   # 'always cure'
    g = next(g for g in res if g.action == "add_citation")
    assert g.refs and g.refs[0]["verified"] and "[C1]" in g.revised
    assert [x.rank for x in res] == sorted(x.rank for x in res)


class FakeAI:
    def __init__(self, payload):
        self.payload = payload

    def chat(self, system, user, json_mode=True):
        return json.dumps(self.payload)


def test_ai_guard_rails(monkeypatch):
    _mock(monkeypatch)
    claim = EV.find_claims(PARAS)[0]
    good = FakeAI({"suggestions": [{"action": "update", "severity": "Critical", "reason": "Newer trial",
                                    "revised_text": "A 2025 trial found phage therapy reduced biofilm burden in 62% of "
                                                    "wounds [C1].", "cite": ["C1"]}]})
    g = EV.ai_suggestions(good, claim, [dict(CAND)])[0]
    assert g.severity == "Critical" and "62%" in g.revised and g.refs[0]["doi"] == CAND["doi"]
    bad = FakeAI({"suggestions": [{"action": "update", "severity": "Major", "reason": "x",
                                   "revised_text": "Phage therapy cured 97% of wounds [C1] [C7].", "cite": ["C1"]}]})
    g = EV.ai_suggestions(bad, claim, [dict(CAND)])[0]
    assert g.revised == "" and "97" in g.reason            # invented number -> draft removed


def test_markers_and_diff():
    num = {"__existing1": 1}
    t = EV.resolve_markers("Text [C1][C2].", [CAND, dict(CAND, doi="10.1/x")], "numeric", num)
    assert t == "Text [2, 3]."
    assert EV.resolve_markers("Text [C1].", [CAND], "author-year", {}) == "Text (Kumar et al., 2025)."
    assert "line-through" in EV.diff_html("old words here", "new words here")


def test_window_approve_adds_reference(env, monkeypatch):
    import time as _t
    from docx import Document
    from PySide6.QtWidgets import QApplication, QMessageBox
    import tobofry.ui.widgets as wdg
    from tobofry.ui.language_editor import LanguageEditor
    from tobofry.ui.main_window import MainWindow
    _mock(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(wdg, "open_path", lambda *a: None)
    app = QApplication.instance() or QApplication([])
    src = env / "ev.docx"
    d = Document()
    for t in PARAS:
        d.add_paragraph(t)
    d.save(str(src))
    w = MainWindow(offline=True)
    ed = LanguageEditor(w, src, None)
    ed.use_lt.setChecked(False)
    ed.ev_ai.setChecked(False)
    ed.run_evidence()
    for _ in range(200):
        app.processEvents()
        if ed.ev_items:
            break
        _t.sleep(0.05)
    assert ed.ev_items and ed.ev_items[0].severity in ("Major", "Critical")
    k = next(i for i, g in enumerate(ed.ev_items) if g.action == "add_citation")
    ed.ev_list.setCurrentRow(k)
    ed.ev_approve()
    assert "[2]" in ed.current[1] and ed.new_refs and ed.new_refs[0].startswith("[2]")
    ed.save()
    out = list(src.parent.glob("*_language_tracked.docx"))[0]
    doc = Document(str(out))
    import re as _re
    texts = ["".join(_re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p._p.xml)) for p in doc.paragraphs]
    assert any(t.startswith("[2]") and "10.1016/new.2025" in t for t in texts)
    assert texts.index(next(t for t in texts if t.startswith("[2]"))) == 6     # right after reference [1]
    xml = "".join(p._p.xml for p in doc.paragraphs)
    assert xml.count("<w:ins ") >= 2
    ed.dirty = False
    ed.close()
