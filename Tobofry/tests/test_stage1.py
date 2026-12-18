"""Stage 1 features: integrity checks, connectors, plagiarism pre-check, IP Manager, model list, writing tools."""
import io
import os
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tobofry.services import connectors as con, convert, http, integrity
from test_app import env, make_docx  # noqa: F401


def test_statistics_check():
    text = ("Group A differed, t(28) = 2.10, p = .045. Another test F(2, 57) = 3.20, p = .048. "
            "Wrong one: t(20) = 1.20, p < .05. Correlation r(48) = .35, p = .013. Chi: χ2(1) = 4.10, p = .043.")
    rows = integrity.check_statistics(text)
    assert len(rows) == 5
    bad = [r for r in rows if not r["consistent"]]
    assert len(bad) == 1 and "1.20" in bad[0]["text"] and bad[0]["decision_error"]


def test_grim():
    assert integrity.grim(3.45, 20, 2) is True       # 69/20
    assert integrity.grim(3.47, 20, 2) is False      # impossible with n=20 integers
    g = integrity.check_grim("Scores were high (M = 3.47, SD = 1.1, n = 20).")
    assert g and g[0]["possible"] is False


def test_similarity():
    ms = ("Biofilms protect bacteria from antibiotics and the immune system in chronic wound infections. "
          "We measured biofilm biomass with crystal violet staining in ninety six well plates.")
    src = [("Paper A", "It is known that biofilms protect bacteria from antibiotics and the immune system in chronic "
                       "wound infections, as many studies show."), ("Paper B", "Unrelated text about rivers.")]
    r = integrity.similarity(ms, src)
    assert r["overall"] > 10 and r["sources"][0]["source"] == "Paper A" and len(r["sources"]) == 1


def test_image_duplicate_detected():
    import numpy as np
    from PIL import Image
    rng = np.random.default_rng(1)
    base = (rng.random((200, 300)) * 255).astype("uint8")
    a = base.copy()
    b = (rng.random((200, 300)) * 255).astype("uint8")
    b[40:160, 60:200] = a[40:160, 60:200][:, ::-1]        # flipped copy of a region
    imgs = []
    for name, arr in (("fig1.png", a), ("fig2.png", b)):
        bio = io.BytesIO()
        Image.fromarray(arr).save(bio, format="PNG")
        imgs.append((name, bio.getvalue()))
    m = integrity.check_images(imgs)
    assert any(x["kind"] == "flipped" and x["image_a"] != x["image_b"] for x in m)
    clean = integrity.check_images([imgs[0], ("fig3.png", imgs[1][1])][:1])
    assert clean == []


def test_retractions(monkeypatch):
    def fake(url, params=None, **k):
        if params and "updates:" in params.get("filter", ""):
            doi = params["filter"].split("updates:")[1]
            if doi == "10.1/bad":
                return {"message": {"items": [{"DOI": "10.1/notice", "update-to": [
                    {"DOI": "10.1/bad", "type": "retraction", "updated": {"date-parts": [[2025, 3, 1]]}}]}]}}
            return {"message": {"items": []}}
        return {"message": {"title": ["A paper"]}}
    monkeypatch.setattr(http, "get_json", fake)
    res = {r["doi"]: r for r in integrity.check_retractions(["https://doi.org/10.1/bad", "10.1/good"])}
    assert res["10.1/bad"]["serious"] and "RETRACTED" in res["10.1/bad"]["status"]
    assert not res["10.1/good"]["serious"] and res["10.1/good"]["status"] == "No notices found"


def test_journal_safety(monkeypatch):
    monkeypatch.setattr(http, "get_json", lambda url, params=None, **k: {"results": [
        {"display_name": "Journal X", "issn_l": "", "is_oa": True, "is_in_doaj": False, "works_count": 9000,
         "cited_by_count": 2000, "counts_by_year": []}]})
    r = integrity.journal_safety("journal x")[0]
    assert "No ISSN recorded" in r["flags"] and any("DOAJ" in f for f in r["flags"])


def test_languagetool_and_apply(monkeypatch, tmp_path):
    class R:
        status_code = 200

        def json(self):
            return {"matches": [{"offset": 4, "length": 3, "message": "Possible typo", "shortMessage": "",
                                 "replacements": [{"value": "the"}], "rule": {"id": "X", "category": {"name": "Typos"}},
                                 "context": {"text": "See teh results", "offset": 4, "length": 3}}]}
    monkeypatch.setattr(con.requests, "post", lambda *a, **k: R())
    m = con.languagetool("See teh results.", "en-US")
    assert m[0]["replacements"] == ["the"] and m[0]["category"] == "Typos"
    from docx import Document
    d = Document()
    d.add_paragraph("See teh results in Table 1.")
    src, out = tmp_path / "a.docx", tmp_path / "b.docx"
    d.save(str(src))
    assert con.apply_corrections(src, out, [("teh", "the")]) == 1
    xml = Document(str(out)).paragraphs[0]._p.xml
    assert "w:ins" in xml and "w:del" in xml


def test_compare_versions(tmp_path):
    from docx import Document
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    for path, txt in ((a, "Growth rose by 45% [3]. See 10.1000/xyz."), (b, "Growth rose by 54% [3].")):
        d = Document()
        d.add_paragraph(txt)
        d.save(str(path))
    c = con.compare_versions(a, b)
    assert "45%" in c["numbers"]["removed"] and "54%" in c["numbers"]["added"]
    assert c["dois"]["removed"] and not c["citations"]["removed"]


def test_aje_package_and_plugins(tmp_path, monkeypatch):
    from docx import Document
    d = Document()
    d.add_paragraph("x")
    v = tmp_path / "v.docx"
    d.save(str(v))
    z = con.aje_package(v, tmp_path, "notes")
    import zipfile
    assert set(zipfile.ZipFile(z).namelist()) >= {"v.docx", "notes_for_editor.txt"}
    from tobofry import config
    monkeypatch.setattr(config, "app_dir", lambda: tmp_path)
    pls = con.load_plugins()
    assert pls and pls[0]["run"] and not pls[0]["error"]


def test_turnitin_flow(monkeypatch, tmp_path):
    calls = []

    class R:
        def __init__(self, j):
            self._j, self.status_code, self.content = j, 200, b"{}"
            self.headers = {"content-type": "application/json"}
            self.text = ""

        def json(self):
            return self._j

    def fake(method, url, **kw):
        calls.append((method, url.split("/api/v1")[1], kw.get("json")))
        path = url.split("/api/v1")[1]
        if method == "POST" and path == "/submissions":
            return R({"id": "S1"})
        if method == "GET" and path == "/submissions/S1":
            return R({"status": "COMPLETE"})
        if method == "GET" and path.endswith("/similarity"):
            return R({"status": "COMPLETE", "overall_match_percentage": 12})
        if path.endswith("/viewer-url"):
            return R({"viewer_url": "https://x"})
        return R({})
    monkeypatch.setattr(con.requests, "request", fake)
    f = tmp_path / "m.docx"
    f.write_bytes(b"data")
    r = con.Turnitin("uni.turnitin.com", "KEY").check(f, "m", poll=0)
    assert r["overall"] == 12 and r["viewer_url"] == "https://x"
    sim = [c for c in calls if c[0] == "PUT" and c[1].endswith("/similarity")][0][2]
    assert sim["indexing_settings"]["add_to_index"] is False


def test_list_models(monkeypatch):
    from tobofry.core import providers

    class R:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "gpt-x-terra"}, {"id": "text-embedding-3"}, {"id": "whisper-1"}]}
    monkeypatch.setattr(providers.requests, "get", lambda *a, **k: R())
    assert providers.list_models("OpenAI", "", "k") == ["gpt-x-terra"]


def test_writing_targets():
    for t in ("Submission pack", "Reviewer simulator", "Reporting guideline check"):
        assert t in convert.TARGETS


def test_ip_manager_db_forms_reminders(env, tmp_path):
    import datetime as dt
    from tobofry.db import ProjectDB
    from tobofry.ui.pages4 import ip_reminders, suggested_deadline, write_ip_forms
    from tobofry import config
    db = ProjectDB(config.app_dir() / "ip_test.db", tmp_path / "P")
    soon = (dt.date.today() + dt.timedelta(days=7)).isoformat()
    db.add_ip(kind="Trade mark - word", title="TOBOFRY", status="Filed", deadline=soon, next_action="Reply")
    db.add_ip(kind="Copyright - software", title="Tobofry", status="Planned")
    assert len(db.list_ip()) == 2 and db.list_ip()[0]["deadline"] == soon
    ip_reminders(db)
    assert any("IP deadline in 7 days" in n["text"] for n in db.list_notifications())
    r = db.list_ip()[1]
    db.update_ip(r["id"], status="Filed")
    db.delete_ip(r["id"])
    assert len(db.list_ip()) == 1
    assert suggested_deadline("Patent - provisional", "2026-12-18")[0] == "2027-12-18"
    outs = write_ip_forms({"name": "Dr. Test", "address": "Bengaluru", "product": "Tobofry"}, tmp_path)
    assert len(outs) == 2 and all(o.exists() for o in outs)
