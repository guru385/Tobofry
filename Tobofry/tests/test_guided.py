"""Guided review, in-app editing, readable change descriptions, grammar packs box."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import os
import shutil
from pathlib import Path

import pytest
from docx import Document

from tobofry.services import guided as GD, http, trackdoc as TD, workflow as W


def _doc(tmp_path):
    p = tmp_path / "m.docx"
    d = Document()
    d.add_paragraph("Introduction", style="Heading 1")
    d.add_paragraph("India has launched 104 satellites in a single mission in 2017 , which was a world record at the "
                    "time.Its space agency aims to achieve debris free missions by 2030.")
    d.add_paragraph("The results was compared with earlier work , and the agreement was good.")
    d.add_paragraph("Spacecraft travelling at hypervelocity can be damaged by small fragments.")
    d.save(p)
    return p


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(http, "OFFLINE", True)


def test_word_fixes_do_not_garble(tmp_path):
    g = GD.GuidedReview(_doc(tmp_path), tmp_path / "w", {"use_languagetool": False})
    seen = []
    for _ in range(8):
        for it in sorted([i for i in g.word_items() if i["proposal"] is not None], key=lambda i: -i["start"]):
            g.apply(it)
        seen.append(g.current()["para_text"])
        if g.at_end():
            break
        g.move(1)
    text = " ".join(g.tracker.texts())
    assert "2017," in text and "time. Its" in text and "debris-free" in text and "results were" in text
    assert "travtravel" not in text and "hypervelocity" in text and "-." not in text


def test_edit_sentence_and_finish(tmp_path):
    g = GD.GuidedReview(_doc(tmp_path), tmp_path / "w", {"use_languagetool": False})
    while "hypervelocity" not in g.current()["text"]:
        g.move(1)
    assert g.edit_sentence("Spacecraft moving at hypervelocity can be damaged by very small fragments.")
    out = g.finish()
    clean = Document(str(next(Path(out).glob("FINAL_*clean.docx"))))
    assert any("moving at hypervelocity" in p.text for p in clean.paragraphs)
    tracked = next(Path(out).glob("FINAL_*tracked*.docx"))
    assert any(c.type == "manual" for c in TD.list_changes(tracked))


def test_discovery_citation_inserted(tmp_path):
    g = GD.GuidedReview(_doc(tmp_path), tmp_path / "w", {"use_languagetool": False})
    g.move(1)
    rec = {"title": "Debris removal outcomes", "year": 2025, "authors": ["Rao, P.", "Singh, K."],
           "journal": "Acta Astronautica", "doi": "10.1000/xyz", "abstract": "Removal reduced risk."}
    it = g._sent_item("discovery", "citation", "Rao and Singh reported lower collision risk [C1].", "New study")
    it["refs"], it["insert"] = [rec], True
    assert g.apply(it)
    para = g.current()["para_text"]
    assert "lower collision risk" in para and "[C1]" not in para and ("[1]" in para or "2025" in para)
    assert g.wf.new_refs


def test_alternatives_and_word_choice(tmp_path):
    g = GD.GuidedReview(_doc(tmp_path), tmp_path / "w", {"use_languagetool": False})
    cur = g.current()
    a = cur["para_text"].index("launched")
    it = g.word_choice_item(a, a + len("launched"), "sent")
    assert g.apply(it)
    assert "has sent 104" in g.current()["para_text"]
    words = GD.word_spans(cur["text"], cur["start"])
    assert all(w.lower() not in GD.STOP for _, _, w in words)


def test_edit_decision_and_paragraph_edit(tmp_path):
    src = _doc(tmp_path)
    wf = W.Workflow(src, tmp_path / "w2", {"use_languagetool": False}, options=W.default_options())
    out = wf.run()
    tracked = next(Path(out).glob("FINAL_*tracked*.docx"))
    ch = TD.list_changes(tracked)
    rep = next(c for c in ch if c.kind in ("replace", "ins"))
    dst = tmp_path / "e.docx"
    TD.apply(tracked, dst, {rep.id: ("edit", "EDITED")}, rest="accept")
    assert any("EDITED" in p.text for p in Document(str(dst)).paragraphs)
    dst2 = tmp_path / "p.docx"
    TD.edit_paragraph(tracked, dst2, ch[0].para, "A completely new paragraph written by me.", {})
    assert any(c.type == "manual" for c in TD.list_changes(dst2))


def test_readable_descriptions():
    from tobofry.ui.wordshell import describe_change
    c = TD.Change(0, 0, "del", "Tobofry - Grammar", "grammar", " ", "", "", [], "in 2017")
    d = describe_change(c)
    assert "a space" in d and "2017" in d
    c2 = TD.Change(1, 0, "replace", "x", "style", " ", "-")
    assert "a space" in describe_change(c2)


def test_grammar_packs_box(monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from tobofry.services import ltpack
    from tobofry.ui.grammarpacks import GrammarPacks

    class A:
        cfg = {"use_languagetool": True}
    monkeypatch.setattr(ltpack, "installed", lambda: False)
    monkeypatch.setattr(ltpack, "ngrams_installed", lambda: False)
    saved = {}
    from tobofry import config
    monkeypatch.setattr(config, "save_config", lambda c: saved.update(c))
    w = GrammarPacks(A())
    assert w.b_lt.text() == "Install grammar pack" and not w.b_ng.isEnabled()
    w.use.setChecked(False)
    assert saved["use_languagetool"] is False
