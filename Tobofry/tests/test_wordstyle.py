"""Version 1.5: Word-style layout, document view, accept/reject of tracked changes, approve, File screen."""
import os
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from test_app import env  # noqa: F401
from test_stage3 import make_ms
from tobofry.services import http, trackdoc as TD, workflow as W


@pytest.fixture(autouse=True)
def offline():
    http.OFFLINE = True
    yield
    http.OFFLINE = False


def _wf(tmp_path):
    src = make_ms(tmp_path / "m.docx")
    wf = W.Workflow(src, tmp_path / "wf", {})
    wf.run()
    return src, wf


def test_track_changes_engine(tmp_path):
    from docx import Document
    src, wf = _wf(tmp_path)
    ch = TD.list_changes(wf.tracked)
    kinds = {c.kind for c in ch}
    assert "replace" in kinds and "ins_para" in kinds and "del_para" in kinds
    sp = next(c for c in ch if c.type == "spelling")
    assert (sp.before, sp.after) == ("recieve", "receive")
    # one edit = one change (no word-by-word fragments)
    st = [c for c in ch if c.type == "style" and c.kind == "del"]
    assert any("It is important to note that" in c.before for c in st)
    TD.apply(wf.tracked, tmp_path / "a.docx", {}, rest="accept")
    TD.apply(wf.tracked, tmp_path / "r.docx", {}, rest="reject")
    txt = lambda p: [x.text for x in Document(str(p)).paragraphs]  # noqa: E731
    assert txt(tmp_path / "a.docx") == txt(wf.final)
    assert txt(tmp_path / "r.docx") == txt(src)
    # mixed: reject only the spelling fix
    TD.apply(wf.tracked, tmp_path / "m.docx", {sp.id: "reject"}, rest="accept")
    joined = "\n".join(txt(tmp_path / "m.docx"))
    assert "recieve" in joined and "has been used" in joined
    # undecided changes stay tracked
    n = TD.apply(wf.tracked, tmp_path / "k.docx", {sp.id: "accept"})
    assert n["accepted"] == 1 and n["kept"] == len(ch) - 1 and len(TD.list_changes(tmp_path / "k.docx")) == len(ch) - 1


def test_render_and_comments(tmp_path):
    src, wf = _wf(tmp_path)
    page, outline, ch = TD.render(wf.tracked, "colour")
    assert "line-through" in page and [t for _, t, _ in outline][:3] == ["Abstract", "Introduction", "Methods"]
    fin, _, _ = TD.render(wf.tracked, "final")
    assert "line-through" not in fin and "recieve" not in fin
    TD.add_comment(wf.final, tmp_path / "c.docx", 3, "Check this claim")
    cs = TD.comments(tmp_path / "c.docx")
    assert cs and cs[0]["text"] == "Check this claim" and cs[0]["para"] == 3


def test_word_layout_review_and_approve(env, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from tobofry.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    w = MainWindow(offline=True)
    w.cfg["provider"] = "No AI (checks only)"
    assert w.word_mode and w.file_btn.isVisibleTo(w) and not w.sidebar.isVisibleTo(w)
    w.add_files([str(make_ms(env / "Manuscript.docx"))])
    w.goto("document")
    dp = w.pages["document"]
    assert dp.path and dp.changes == []
    dp.start_workflow()
    pg = w.pages["workflow"]
    end = time.time() + 120
    while pg.thread is not None and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(10):
        app.processEvents()
    assert "workflow" in dp.path and len(dp.changes) > 5                       # results came back as suggestions
    dp.slist.setCurrentRow(0)
    dp.reject()                                                                # keep 'recieve'? no: rejected spelling
    dp.accept()
    assert len(dp.decisions) == 2 and dp.slist.currentRow() == 2
    n_before = len(w.db.list_uploads(w.current_pid))
    dp.approve()
    assert len(w.db.list_uploads(w.current_pid)) == n_before + 1
    assert pg.state["status"] == "approved"
    final_text = dp.view.toPlainText()
    assert "recieve" in final_text and "line-through" not in dp.view.toHtml()
    # tools open with a Back bar; File screen hides the ribbon
    w.goto("literature")
    assert w.back_bar.isVisibleTo(w)
    w.goto("backstage")
    assert not w.ribbon.isVisibleTo(w)
    w.goto("document")
    assert w.ribbon.isVisibleTo(w) and not w.back_bar.isVisibleTo(w)
    # layout switch both ways
    w.set_layout("classic")
    assert not w.word_mode and w.sidebar.isVisibleTo(w) and "Help" in [w.ribbon.tabText(i) for i in
                                                                      range(w.ribbon.count())]
    w.set_layout("word")
    assert [w.ribbon.tabText(i) for i in range(w.ribbon.count())][:3] == ["Home", "Review", "References"]


def test_backstage_open_and_export(env, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QFileDialog
    from tobofry.ui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    w = MainWindow(offline=True)
    src = make_ms(tmp_path / "Other.docx")
    bs = w.pages["backstage"]
    bs.open_file(str(src))                                       # adds to a project and shows it
    assert w.pages["document"].path and w.current_pid
    out = tmp_path / "out.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    bs.save_as("pdf")
    assert out.exists() and out.stat().st_size > 1000
    out2 = tmp_path / "out.docx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out2), ""))
    bs.save_as("docx")
    assert out2.exists()
    bs.refresh()
    assert bs.t.rowCount() >= 1


# ---------------------------------------------------------------- AI usage limits (HTTP 429)
class _Resp:
    def __init__(self, code, text="", headers=None, data=None):
        self.status_code, self.text, self.headers, self._d = code, text, headers or {}, data

    def json(self):
        return self._d


def test_rate_limit_handling(monkeypatch):
    from tobofry.core import providers as P
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    ok = _Resp(200, data={"choices": [{"message": {"content": "{\"a\": 1}"}}]})
    seq = [_Resp(429, '{"error":{"details":[{"retryDelay":"7s"}],"message":"per minute"}}'), ok]
    monkeypatch.setattr(P.requests, "post", lambda *a, **k: seq.pop(0))
    c = P.LLMClient("Google Gemini", "", "gemini-2.5-flash", "k")
    assert c.min_interval == 4.5
    assert c.chat("s", "u") == '{"a": 1}' and c.min_interval >= 6.75      # waited, then slowed down
    # daily allowance: no endless retries, clear advice
    monkeypatch.setattr(P.requests, "post", lambda *a, **k: _Resp(
        429, '{"error":{"message":"Quota exceeded for metric generate_content_free_tier_requests, limit: per day"}}'))
    with pytest.raises(P.RateLimited) as e:
        P.LLMClient("Google Gemini", "", "gemini-2.5-pro", "k").chat("s", "u")
    assert e.value.kind == "daily" and "resets the next day" in str(e.value) and "network" in str(e.value)
    # OpenAI account without credit
    monkeypatch.setattr(P.requests, "post", lambda *a, **k: _Resp(
        429, '{"error":{"code":"insufficient_quota","message":"You exceeded your current quota, please check your plan '
             'and billing details."}}'))
    with pytest.raises(P.RateLimited) as e:
        P.LLMClient("OpenAI", "", "gpt-4.1-mini", "k").chat("s", "u")
    assert e.value.kind == "no_credit" and "Billing" in str(e.value)
    assert P.PRESETS["Google Gemini"]["model"] == "gemini-2.5-flash"


def test_workflow_continues_after_ai_limit(tmp_path):
    from tobofry.core.providers import RateLimited

    class Limited:
        provider, model = "Google Gemini", "x"

        def describe(self):
            return "Gemini"

        def chat(self, *a, **k):
            raise RateLimited("daily", "per day", provider="Google Gemini")
    src = make_ms(tmp_path / "m.docx")
    evs = []
    wf = W.Workflow(src, tmp_path / "wf", {"search_recent": False, "verify_references": False}, client=Limited(),
                    events=evs.append, prompt="Revise.")
    out = wf.run()
    assert wf.client is None and any(e["kind"] == "ai_limit" for e in evs)
    assert (out / "workflow.json").exists() and wf.tracker.counts().get("spelling")      # offline steps still ran


def test_guided_review_panel(env, monkeypatch):
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    from tobofry.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    msgs = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: msgs.append(a[2]) or QMessageBox.StandardButton.Ok)
    w = MainWindow(offline=True)
    w.cfg["provider"] = "No AI (checks only)"
    w.cfg["use_languagetool"] = False
    dp = w.pages["document"]
    # buttons say why they do nothing when there is no document
    for fn in (dp.accept, dp.next, dp.save_version, dp.new_comment):
        fn()
    assert len(msgs) >= 4 and "Open a document" in msgs[0]
    w.add_files([str(make_ms(env / "Manuscript.docx"))])
    w.goto("document")
    gp = dp.guided
    gp.auto_clarity.setChecked(False)
    gp.start()
    assert gp.g is not None and "Sentence 1 of" in gp.where.text()
    # walk until a sentence has word suggestions, approve them all
    for _ in range(30):
        if any(i.get("proposal") is not None for i in gp.items):
            break
        gp.move(1)
    n = len(gp.items)
    gp.approve_words()
    assert gp.g.approved >= 1 and len(gp.items) < n or gp.g.approved >= 1
    # your own edit of a sentence
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *a, **k: ("A sentence I wrote myself here.", True))
    gp.edit_myself()
    assert "A sentence I wrote myself here." in " ".join(gp.g.tracker.texts())
    gp.finish()
    for _ in range(5):
        app.processEvents()
    assert "workflow" in str(dp.path) and dp.changes and any(c.type == "manual" for c in dp.changes)
    # Edit... on a suggestion: accept with your own wording
    row = next(i for i, c in enumerate(dp.changes) if c.kind in ("replace", "ins") and c.after.strip())
    dp.slist.setCurrentRow(row)
    from tobofry.ui import wordshell as _ws
    monkeypatch.setattr(_ws.EditDialog, "exec", lambda self: True)
    monkeypatch.setattr(_ws.EditDialog, "text", lambda self: "MYWORD")
    dp.edit_change()
    assert dp.decisions[dp.changes[row].id] == ("edit", "MYWORD")
    assert "MYWORD" in dp.view.toPlainText()
