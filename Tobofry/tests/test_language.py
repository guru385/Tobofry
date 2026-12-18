"""Offline language editor: checker, paraphraser, dictionary and the review window."""
import os
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tobofry.services import language as L
from test_app import env  # noqa: F401

TEXT = ["In order to evaluate biofilm formation, Pseudomonas aeruginosa was grown at 37°C for 24h.",
        "The the data is shown in Fig. 2 and it's clear that a increase of 45% occured (p < 0.05).",
        "We analysed the samples, et al reported similar past history."]


def _found(issues, para, text):
    return [i for i in issues if i.para == para and TEXT[para][i.start:i.end] == text]


def test_checker_finds_real_problems_without_false_alarms():
    iss = L.Checker().check(TEXT)
    assert _found(iss, 0, "In order to")[0].replacements == ["To"]
    assert _found(iss, 0, "37°C") and _found(iss, 0, "24h")
    assert _found(iss, 1, "The the") and _found(iss, 1, "data is") and _found(iss, 1, "it's")
    assert _found(iss, 1, "occured")[0].replacements[0] == "occurred"
    assert _found(iss, 1, "a")[0].replacements == ["an"]
    assert _found(iss, 2, "past history") and _found(iss, 2, "et al")
    spelled = {TEXT[i.para][i.start:i.end] for i in iss if i.category == "Spelling"}
    assert spelled == {"occured"}          # biofilm, aeruginosa, analysed are fine


def test_variety_and_user_words():
    t = ["We analysed and characterized the colour of the tumour samples. The organization was randomised."]
    uk = [t[0][i.start:i.end] for i in L.Checker(variety="UK").check(t) if i.category == "Consistency"]
    assert "characterized" in uk and "organization" in uk and "analysed" not in uk
    assert not [i for i in L.Checker(user_words={"zqxkin"}).check(["The zqxkin assay."]) if i.category == "Spelling"]


def test_paraphrase_keeps_numbers_and_citations():
    alts = L.paraphrase("Due to the fact that 45% of isolates were resistant [12], it is important to note that the "
                        "treatment showed an increase in efficacy.")
    assert alts and all("45%" in a["text"] and "[12]" in a["text"] for a in alts)
    assert any(a["how"] == "Concise" and a["text"].startswith("Because") for a in alts)


def test_dictionary():
    d = L.lookup("increase")
    assert d["senses"] and "decrease" in d["antonyms"]
    assert "significant" in L.lookup("significant")["word"] and "insignificant" in L.lookup("significant")["antonyms"]
    assert L.readability(" ".join(TEXT))["words"] > 30


def test_apply_to_text():
    it = L.Issue(0, 0, 11, "Conciseness", "", ["To"], "x", status="approved", chosen="To")
    assert L.apply_to_text(TEXT[0], [it]).startswith("To evaluate")


def test_editor_window_review_and_save(env, monkeypatch):
    from docx import Document
    from PySide6.QtWidgets import QApplication, QMessageBox
    from tobofry.ui.language_editor import LanguageEditor
    from tobofry.ui.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    import tobofry.ui.widgets as wdg
    monkeypatch.setattr(wdg, "open_path", lambda *a: None)
    app = QApplication.instance() or QApplication([])
    src = env / "ms.docx"
    d = Document()
    for t in TEXT:
        d.add_paragraph(t)
    d.save(str(src))
    w = MainWindow(offline=True)
    ed = LanguageEditor(w, src, None)
    ed.run_check()
    assert ed.wait_checked()
    assert ed.issues and ed.lines
    # approve the first suggestion on the current line, reject the next
    first = ed._current_issue
    assert first is not None
    ed.approve()
    assert ed.log and first.status in ("approved", "edited")
    ed.line_issues.setCurrentRow(0)
    nxt = ed._current_issue
    if nxt:
        ed.reject()
        assert nxt.status == "rejected"
    # approve a whole line, paraphrase, dictionary
    ed._goto_line(1)
    ed.approve_line()
    assert "occurred" in ed.current[1] and "data are" in ed.current[1]
    ed.para_src.setPlainText(ed.current[2].split(",")[0] if False else ed.current[2])
    ed.paraphrase()
    ed.dq.setText("robust")
    ed.lookup()
    assert "sturdy" in ed.dict_out.toPlainText().lower()
    ed.save()
    outs = list(src.parent.glob("*_language_tracked.docx"))
    assert outs
    xml = "".join(p._p.xml for p in Document(str(outs[0])).paragraphs)
    assert "w:ins" in xml and "w:del" in xml and "occurred" in xml
    ed.dirty = False
    ed.close()
    _ = app


def test_languagetool_pack_merge(env, monkeypatch):
    """LanguageTool findings merge into the review; known scientific words are filtered out."""
    import time as _t
    from docx import Document
    from PySide6.QtWidgets import QApplication, QMessageBox
    from tobofry.services import connectors, ltpack
    from tobofry.ui.language_editor import LanguageEditor
    from tobofry.ui.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(ltpack, "installed", lambda: True)
    monkeypatch.setattr(ltpack, "start", lambda timeout=90: "http://localhost:8765")
    text = "Their is a difference between the biofilm groups."

    def fake_lt(t, language="en-US", base_url="", **k):
        out = []
        i = t.find("Their is")
        if i >= 0:
            out.append({"offset": i, "length": 5, "message": "Did you mean 'There'?", "replacements": ["There"],
                        "category": "Grammar", "category_id": "GRAMMAR", "rule": "THEIR_IS", "context": "",
                        "ctx_offset": 0, "ctx_length": 0, "short": ""})
        j = t.find("biofilm")
        if j >= 0:
            out.append({"offset": j, "length": 7, "message": "Possible spelling mistake", "replacements": ["bio film"],
                        "category": "Possible Typo", "category_id": "TYPOS", "rule": "MORFOLOGIK", "context": "",
                        "ctx_offset": 0, "ctx_length": 0, "short": ""})
        return out
    monkeypatch.setattr(connectors, "languagetool", fake_lt)
    app = QApplication.instance() or QApplication([])
    src = env / "lt.docx"
    d = Document()
    d.add_paragraph("Intro paragraph here.")
    d.add_paragraph(text)
    d.save(str(src))
    w = MainWindow(offline=True)
    ed = LanguageEditor(w, src, None)
    ed.use_lt.setChecked(True)
    ed.run_check()
    assert ed.wait_checked()
    for _ in range(100):
        app.processEvents()
        if any(i.rule == "lt:THEIR_IS" for i in ed.issues):
            break
        _t.sleep(0.05)
    lt = [i for i in ed.issues if i.rule.startswith("lt:")]
    assert [i.rule for i in lt] == ["lt:THEIR_IS"] and lt[0].para == 1 and lt[0].category == "Grammar"
    ed.dirty = False
    ed.close()
