"""Stage 2: systematic review, meta-analysis, PDF library, version comparison, lab tools."""
import json
import os
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tobofry.services import lab, meta
from test_app import env  # noqa: F401


def _db(tmp_path):
    from tobofry.db import ProjectDB
    from tobofry.store2 import Store2
    db = ProjectDB(tmp_path / "t.db", tmp_path / "P")
    pid = db.create_project("SR test")
    return db, Store2(db), pid


# ---------------------------------------------------------------- meta-analysis
def test_meta_matches_hand_calculation():
    S = [meta.Study("A", -0.8893, 0.3256), meta.Study("B", -1.5854, 0.1946), meta.Study("C", -1.3481, 0.4154),
         meta.Study("D", -1.4416, 0.0200), meta.Study("E", -0.2175, 0.0512)]
    r = meta.pool(S, "random", "RR")
    assert round(r["estimate"], 3) == -1.066 and round(r["tau2"], 3) == 0.423 and round(r["I2"]) == 82
    assert abs(sum(r["weights"]) - 100) < 1e-6 and r["pi"] is not None
    f = meta.pool(S, "fixed", "RR")
    assert f["tau2"] >= 0 and f["estimate"] != r["estimate"]
    assert meta.egger(S)["k"] == 5


def test_effect_sizes():
    g, v = meta.effect("SMD", {"m1": 10, "sd1": 2, "n1": 20, "m2": 8, "sd2": 2, "n2": 20})
    assert round(g, 3) == 0.980
    y, v = meta.effect("OR", {"e1": 10, "n1": 50, "e2": 5, "n2": 50})
    assert round(y, 3) == 0.811 and round(v, 3) == 0.347
    y, v = meta.effect("RR", {"e1": 0, "n1": 20, "e2": 3, "n2": 20})          # zero cell corrected
    assert v > 0
    y, v = meta.effect("GEN", {"est": 2.0, "lo": 1.2, "hi": 3.33, "log": "yes"})
    assert round(y, 3) == round(__import__("math").log(2), 3)


def test_plots(tmp_path):
    S = [meta.Study(f"S{i}", 0.2 + 0.1 * i, 0.04 + 0.01 * i) for i in range(6)]
    r = meta.pool(S, "random", "SMD")
    assert meta.forest_plot(S, r, "SMD", tmp_path / "f.png").exists()
    assert meta.funnel_plot(S, r, "SMD", tmp_path / "u.png").exists()
    c = {"identified": 120, "duplicates": 20, "screened": 100, "excluded_ta": 80, "sought": 20, "not_retrieved": 2,
         "assessed": 18, "excluded_ft": {"Wrong outcome": 5}, "included": 13}
    assert meta.prisma_diagram(c, tmp_path / "p.png").exists()
    assert "Hedges" in meta.summary_text(r, "SMD", meta.egger(S))


# ---------------------------------------------------------------- systematic review storage
def test_sr_dedupe_screening_prisma(tmp_path):
    db, st, pid = _db(tmp_path)
    recs = [{"title": "Phage therapy trial", "doi": "10.1/a", "year": 2024, "abstract": "x"},
            {"title": "Phage Therapy Trial.", "doi": "", "year": 2024},             # duplicate by title
            {"title": "Other study", "doi": "10.1/b"}, {"title": "Third", "doi": "https://doi.org/10.1/A"}]  # dup DOI
    added, dups = st.sr_add(pid, recs)
    assert (added, dups) == (2, 2)
    a, b = st.sr_list(pid, "unique")
    st.sr_update(a["id"], ta_decision="include")
    st.sr_update(b["id"], ta_decision="exclude")
    st.sr_update(a["id"], ft_decision="include")
    c = st.prisma_counts(pid)
    assert c["identified"] == 4 and c["duplicates"] == 2 and c["included"] == 1 and c["excluded_ta"] == 1
    st.sr_protocol(pid, {"question": "Q", "fields": "N, Country"})
    assert st.sr_protocol(pid)["fields"] == "N, Country"


# ---------------------------------------------------------------- PDF library
def test_pdf_library_search(tmp_path):
    db, st, pid = _db(tmp_path)
    did = st.pdf_add(pid, tmp_path / "a.pdf", "Phage paper", ["Intro text about wounds.",
                                                             "The MIC of ciprofloxacin was 2 mg/L against PAO1."])
    st.pdf_add(pid, tmp_path / "b.pdf", "Other", ["Nothing relevant here."])
    hits = st.pdf_search(pid, "What was the MIC of ciprofloxacin?")
    assert hits and hits[0]["doc_id"] == did and hits[0]["page"] == 2 and "2 mg/L" in hits[0]["passage"]
    st.pdf_delete(did)
    assert not st.pdf_search(pid, "ciprofloxacin")


# ---------------------------------------------------------------- notebook chain
def test_eln_tamper_evident(tmp_path):
    db, st, pid = _db(tmp_path)
    st.eln_add(pid, "Dr. G", "MIC assay", "Plate 1 results")
    st.eln_add(pid, "Dr. G", "Repeat", "Plate 2", attachments=[{"name": "raw.csv", "sha256": "ab" * 32}])
    assert st.eln_verify() == (True, None)
    db._x("UPDATE eln SET body='changed' WHERE title='MIC assay'")
    ok, bad = st.eln_verify()
    assert not ok and bad == 1


def test_protocols_inventory(tmp_path):
    import datetime as dt
    db, st, pid = _db(tmp_path)
    p = st.proto_save("MIC", ["Dilute [10:00]", "Incubate [24:00:00]"])
    st.proto_save("MIC", ["Dilute [10:00]"], pid=p)
    assert st.proto_list()[0]["version"] == 2
    soon = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    st.inv_save({"name": "Ciprofloxacin", "quantity": "1", "min_qty": "2", "expiry": soon, "unit": "g"})
    msgs = [m for _, m in st.inv_alerts()]
    assert any("expires in 10 days" in m for m in msgs) and any("low stock" in m for m in msgs)


# ---------------------------------------------------------------- lab calculations
def test_power_matches_gpower():
    assert lab.sample_size("Two independent means (t-test)", d=0.5)["n"] == 64
    assert lab.sample_size("Paired means (paired t-test)", d=0.5)["n"] == 34
    assert lab.sample_size("One-way ANOVA (k groups)", f=0.25, k=3)["n"] == 53
    assert lab.sample_size("Correlation", r=0.3)["n"] in (84, 85)
    r = lab.sample_size("Two independent means (t-test)", d=0.5, dropout=0.2)
    assert r["n_with_dropout"] == 80
    assert abs(lab.detectable_effect("Two independent means (t-test)", 64) - 0.5) < 0.01


def test_plate_reader_and_layout(tmp_path):
    rows = [",1,2,3,4,5,6,7,8,9,10,11,12"] + [f"{r}," + ",".join(str(0.1 * (i + 1) + (1 if r == 'B' else 0))
                                                              for i in range(12)) for r in "ABCDEFGH"]
    f = tmp_path / "plate.csv"
    f.write_text("Plate reader export\n\n" + "\n".join(rows))
    df = lab.plate_to_long(f)
    assert len(df) == 96 and df[df["well"] == "B3"]["value"].iloc[0] == pytest.approx(1.3)
    full, summ, blank = lab.apply_layout(df, {"A1": "Blank", "A2": "Blank", "B1": "Treated", "B2": "Treated"})
    assert blank == pytest.approx(0.15) and summ[summ["group"] == "Treated"]["mean"].iloc[0] == pytest.approx(1.0)


def test_qpcr_ddct(tmp_path):
    f = tmp_path / "q.csv"
    f.write_text("Run info\nWell,Sample Name,Target Name,CT\n" + "\n".join([
        "A1,C1,GAPDH,20", "A2,C1,IL6,25", "A3,C2,GAPDH,20", "A4,C2,IL6,25",
        "B1,T1,GAPDH,20", "B2,T1,IL6,23", "B3,T2,GAPDH,20", "B4,T2,IL6,23"]))
    df = lab.qpcr_from_file(f)
    df["group"] = df["sample"].map(lambda s: "Control" if s.startswith("C") else "Treated")
    det, summ = lab.ddct(df.to_dict("records"), "GAPDH", "Control")
    tr = summ[(summ["gene"] == "IL6") & (summ["group"] == "Treated")]["mean"].iloc[0]
    assert tr == pytest.approx(4.0)                      # 2^-(-2)


def test_whisper_json_parse(tmp_path):
    j = {"result": {"language": "en"}, "transcription": [
        {"offsets": {"from": 0, "to": 2500}, "text": " Hello lab."}, {"offsets": {"from": 2500, "to": 5000}, "text": " Next."}]}
    r = lab.parse_whisper_json(j)
    assert r["language"] == "en" and r["segments"][1]["start"] == 2.5 and r["duration"] == 5.0
    assert lab.transcript_docx(r, tmp_path / "t.docx", "Rec").exists()


# ---------------------------------------------------------------- GUI
def test_stage2_pages(env, monkeypatch):
    from docx import Document
    from PySide6.QtWidgets import QApplication, QMessageBox
    import tobofry.ui.pages5 as p5
    from tobofry.ui.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(p5, "open_path", lambda *a: None)
    from tobofry.services import http
    monkeypatch.setattr(http, "OFFLINE", True)                 # no live literature lookups from these pages
    from tobofry.services import net
    monkeypatch.setattr(net, "apply_settings", lambda cfg: None)    # saving Settings must not switch it back on
    app = QApplication.instance() or QApplication([])
    w = MainWindow(offline=True)
    for i, txt in enumerate(["Intro: biofilms matter.", "Results: MIC was 2 mg/L [1]."]):
        d = Document()
        d.add_paragraph(txt)
        d.add_paragraph("Changed paragraph." if i else "Original paragraph.")
        f = env / f"v{i}.docx"
        d.save(str(f))
        w.add_files([str(f)])
    pid = w.current_pid
    # systematic review: records, screening, meta-analysis, report
    sr = w.pages["systematic"]
    st = p5.store(w)
    st.sr_add(pid, [{"title": f"Trial {k}", "authors": [f"Author{k}, A"], "year": 2020 + k, "abstract": "a"}
                    for k in range(3)])
    sr.pr["question"].setPlainText("Does X work?")
    sr.save_protocol()
    sr.tabs.setCurrentIndex(2)
    for _ in range(3):
        sr.ta_decide("include")
    sr.tabs.setCurrentIndex(3)
    sr.ft.selectAll()
    sr.ft_decide("include")
    assert st.prisma_counts(pid)["included"] == 3
    sr.tabs.setCurrentIndex(6)
    sr.measure.setCurrentIndex(0)                       # MD
    sr.ma_load()
    from PySide6.QtWidgets import QTableWidgetItem
    for i, vals in enumerate([(10, 2, 30, 8, 2, 30), (11, 3, 25, 9, 3, 25), (9, 2, 40, 8.5, 2, 40)]):
        for j, v in enumerate(vals, 2):
            sr.ma.setItem(i, j, QTableWidgetItem(str(v)))
    sr.run_meta()
    assert sr.last_meta and sr.last_meta[1]["k"] == 3
    sr.tabs.setCurrentIndex(7)
    sr.report()
    assert list((pathlib.Path(w.db.get_project(pid)["folder"]) / "systematic_review").glob("*report.docx"))
    # comparison
    cp = w.pages["compare"]
    cp.refresh()
    _msgs = []
    from PySide6.QtWidgets import QMessageBox as _MB
    _orig_warn = _MB.warning
    _MB.warning = staticmethod(lambda *a, **k: _msgs.append(a[2] if len(a) > 2 else ""))
    cp.compare()
    import time as _t
    from PySide6.QtWidgets import QApplication as _QA
    end = _t.time() + 30
    while cp.w.busy() and _t.time() < end:
        _QA.processEvents()
        _t.sleep(0.01)
    for _ in range(5):
        _QA.processEvents()
    _MB.warning = _orig_warn
    _msgs = [m for m in _msgs if not str(m).startswith("HTTP ")]   # a look-up left running by an earlier test
    assert not _msgs, _msgs
    assert "Changed" in cp.out.toPlainText() or "changed" in cp.out.toPlainText()
    # lab tools
    lt = w.pages["lab"]
    lt.pw_n()
    assert "n = 64" in lt.pw_out.toPlainText()
    lt.eln_title.setText("Test entry")
    lt.eln_body.setPlainText("Did a thing")
    lt.eln_save()
    assert lt.eln_list.count() == 1
    _ = app
