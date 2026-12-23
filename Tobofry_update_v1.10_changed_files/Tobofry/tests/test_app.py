"""Project database + full GUI workflow, headless (QT_QPA_PLATFORM=offscreen) with a fake AI provider."""
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_engine import FakeClient, make_docx  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    (appdata / "Tobofry").mkdir(parents=True)
    (appdata / "Tobofry" / "settings.json").write_text(json.dumps({
        "projects_root": str(tmp_path / "Projects"), "auto_check_updates": False,
        "verify_references": False, "search_recent": False}))
    return tmp_path


def test_project_db(env):
    from tobofry.db import ProjectDB

    db = ProjectDB(env / "t.db", env / "Projects")
    pid = db.create_project("Biofilm study", "objectives", confidential=True)
    src = env / "m.docx"
    make_docx(src)
    uid = db.add_upload(pid, src)
    u = db.get_upload(uid)
    assert Path(u["stored_path"]).exists() and u["version"] == 1
    assert not os.stat(u["stored_path"]).st_mode & stat.S_IWUSR       # original stored read-only
    assert u["words_body"] and u["words_total"] > u["words_body"]      # references excluded from body count
    db.add_task(pid, "check refs")
    assert db.stats() == {"projects": 1, "manuscripts": 1, "revisions": 0, "open_tasks": 1}
    assert [a["action"] for a in db.list_audit()][:2] == ["manuscript uploaded", "project created"]
    assert db.list_projects("biofilm")[0]["confidential"] == 1


def test_gui_full_workflow(env):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from tobofry.ui.main_window import MainWindow

    w = MainWindow(offline=True)
    w.show()
    app.processEvents()
    assert w.sidebar.count() == 35
    # drop a manuscript with no project open -> project is created automatically
    src = env / "Biofilm manuscript.docx"
    make_docx(src)
    w.add_files([str(src)])
    assert w.current_pid and w.ptabs.count() == 1
    assert w.stack.currentWidget() is w.scrolls["document"]      # a new Word file opens in the Document view
    # confidential project refuses a cloud provider
    w.db.update_project(w.current_pid, confidential=1)
    with pytest.raises(RuntimeError):
        w.make_client(confidential=True)
    w.db.update_project(w.current_pid, confidential=0)
    w.make_client = lambda **k: FakeClient()
    st = w.pages["studio"]
    st.refresh()
    st.limit.setValue(50)
    assert "OVER" in st.wc.text()
    st.start()
    t0 = time.time()
    while st.worker.is_alive() and time.time() - t0 < 60:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(20):
        app.processEvents()
    assert st.stage.text() == "Finished", st.logbox.toPlainText()
    assert st.results.count() >= 8
    runs = w.db.list_runs(w.current_pid)
    assert runs[0]["status"] == "finished" and json.loads(runs[0]["summary"])["edits"] >= 1
    assert w.db.stats()["revisions"] == 1 and w.db.stats()["open_tasks"] >= 1
    assert w.db.get_project(w.current_pid)["field"] == "Microbiology"
    # re-revision is offered for the finished run
    st.refresh()
    assert st.o_prev.count() == 2
    # every module page opens
    for i in range(w.sidebar.count()):
        w.sidebar.setCurrentRow(i)
        app.processEvents()
    w.apply_theme("dark")
    w.apply_theme("light")
    w.close()


def test_every_module_page_works(env, monkeypatch):
    """Drive each new module page through its main action (web + AI simulated)."""
    import numpy as np
    import pandas as pd
    from PySide6.QtWidgets import QApplication, QMessageBox

    from test_services import AI, fake_web
    from tobofry.ui import pages2
    from tobofry.ui.main_window import MainWindow

    fake_web(monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2])))
    monkeypatch.setattr(pages2, "open_path", lambda *a: None)
    app = QApplication.instance() or QApplication([])
    w = MainWindow(offline=True)
    w.make_client = lambda **k: AI()

    def wait(worker, t=60):
        t0 = time.time()
        while worker.busy() and time.time() - t0 < t:
            app.processEvents()
            time.sleep(0.02)
        for _ in range(10):
            app.processEvents()

    for i in range(w.sidebar.count()):
        assert not isinstance(w.pages[w.sidebar.item(i).data(Qt.ItemDataRole.UserRole)], pages2.__class__)
    src = env / "Biofilm.docx"
    make_docx(src)
    w.add_files([str(src)])
    pid = w.current_pid
    # Literature
    lp = w.pages["literature"]
    lp.q.setText("biofilm persister")
    lp.search()
    wait(lp.w)
    assert lp.res.rowCount() == 1
    lp.res.selectRow(0)
    lp.save_sel()
    lp.ref_sel()
    lp.watch()
    assert w.db.list_lit(pid) and w.db.list_search_log(pid) and w.db.list_watches(pid)
    # References
    rp = w.pages["references"]
    rp.refresh()
    rp.verify.setChecked(False)
    rp.extract()
    wait(rp.w)
    assert len(w.db.list_references(pid)) >= 4
    # Data lab + figures
    csv = env / "d.csv"
    pd.DataFrame({"g": ["a", "b"] * 20, "y": np.r_[np.linspace(1, 3, 20), np.linspace(2, 4, 20)]}).to_csv(csv, index=False)
    dp = w.pages["data"]
    dp.load_path(str(csv))
    dp.out_cb.setCurrentText("y")
    dp.grp_cb.setCurrentIndex(dp.grp_cb.findData("g"))
    dp.recommend()
    dp.run()
    assert dp.res and dp.res["p"] is not None
    dp.save()
    assert list((Path(w.db.get_project(pid)["folder"]) / "analyses").glob("*/analysis.py"))
    fp = w.pages["figures"]
    fp.use_lab()
    fp.kind.setCurrentText("Box plot")
    fp.y.setCurrentIndex(fp.y.findData("y"))
    fp.g.setCurrentIndex(fp.g.findData("g"))
    fp.draw()
    fp.export()
    assert list((Path(w.db.get_project(pid)["folder"]) / "figures").glob("*.svg"))
    # Editorial
    ep = w.pages["editorial"]
    ep.refresh()
    ep.letter.setPlainText("Reviewer 1: The introduction overstates importance. Please report exact survival.")
    ep.start()
    wait(ep.w)
    assert ep.tab.rowCount() == 3 and (Path(ep.out) / "response_to_reviewers.docx").exists()
    # Proposal & IP and Presentation
    ip = w.pages["ip"]
    ip.refresh()
    ip.target.setCurrentText("Patent application draft")
    ip.gen()
    wait(ip.w)
    pp = w.pages["presentation"]
    pp.refresh()
    pp.ppt()
    wait(pp.w)
    docs = list((Path(w.db.get_project(pid)["folder"]) / "documents").iterdir())
    assert any(d.suffix == ".pptx" for d in docs) and any("Patent" in d.name for d in docs)
    # Bioinformatics
    bp = w.pages["bioinfo"]
    bp.db_cb.setCurrentText("UniProt (proteins)")
    bp.q.setText("TP53")
    bp.go()
    wait(bp.w)
    assert bp.tab.rowCount() == 1
    # Monitor
    mp = w.pages["monitor"]
    mp.run_now()
    wait(mp.w)
    mp.refresh()
    assert mp.notes.count() == 1
    # Collaboration
    cp = w.pages["collab"]
    cp.shared.setText(str(env / "shared"))
    (env / "shared").mkdir()
    cp.author.setText("Guru")
    cp.note.setText("Check Table 1")
    cp.add_note()
    cp.publish()
    wait(cp.wc)
    cp.refresh()
    assert cp.pk.count() == 1
    w.close()
