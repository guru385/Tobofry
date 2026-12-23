"""Voice assistant: phrases, wake word, follow-up listening, review screen by voice, app navigation by voice."""
import json
import os
import time
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tobofry.services import voice_intents as VI


@pytest.mark.parametrize("said,action,text,number", [
    ("accept it", "accept", "", 0), ("yes please", "accept", "", 0), ("cite it", "accept", "", 0),
    ("reject it", "reject", "", 0), ("skip", "reject", "", 0), ("no", "reject", "", 0),
    ("change it to reduce", "edit", "reduce", 0), ("replace with Mitigate", "edit", "Mitigate", 0),
    ("say lessen instead", "edit", "lessen", 0), ("other words for mitigate", "alternatives", "mitigate", 0),
    ("synonyms", "alternatives", "", 0), ("use the second one", "choose", "", 2), ("number three", "choose", "", 3),
    ("read the sentence", "read", "sentence", 0), ("read the abstract", "read", "abstract", 0), ("why", "read", "", 0),
    ("any new findings", "research", "", 0), ("are there any recent studies on this", "research", "", 0),
    ("make it clearer", "clarity", "", 0), ("open references", "open", "references", 0),
    ("go to the settings page", "open", "settings", 0), ("accept all easy fixes", "accept_all", "", 0),
    ("undo", "undo", "", 0), ("finish and save", "finish", "", 0), ("what does ferroptosis mean", "define", "ferroptosis", 0),
    ("what is the capital of India", "chat", "what is the capital of India", 0), ("stop listening", "sleep", "", 0),
    ("what can I say", "help", "", 0), ("next sentence", "next_sentence", "", 0), ("go back", "previous", "", 0),
    ("how has debris policy changed since 2020", "chat", "how has debris policy changed since 2020", 0),
])
def test_phrases(said, action, text, number):
    i = VI.parse(said)
    assert (i.action, i.text, i.number) == (action, text, number)


def test_wake_word():
    assert VI.strip_wake("computer accept it", ["computer"]) == (True, "accept it")
    assert VI.strip_wake("hey computer, open references", ["computer"]) == (True, "open references")
    assert VI.strip_wake("accept it", ["computer"]) == (False, "accept it")
    assert VI.parse("open the moon page").action == "chat"      # not a page: free talk


def test_model_unpacking(tmp_path, monkeypatch):
    from tobofry.services import voice as V
    monkeypatch.setattr(V, "_voice_dir", lambda: tmp_path / "voice")
    monkeypatch.setattr(V, "_data_dir", lambda: tmp_path / "data")
    (tmp_path / "voice").mkdir()
    assert V.model_dir("en-in") is None
    (tmp_path / "data" / "voice").mkdir(parents=True)
    name = V.MODELS["en-in"][1]
    with zipfile.ZipFile(tmp_path / "data" / "voice" / f"{name}.zip", "w") as z:
        z.writestr(f"{name}/conf/model.conf", "x")
        z.writestr(f"{name}/am/final.mdl", "x")
    d = V.model_dir("en-in")
    assert d is not None and (d / "conf" / "model.conf").exists()
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(RuntimeError):
        V._unzip(bad, tmp_path / "voice")


def test_audio_conversion():
    import array
    from PySide6.QtMultimedia import QAudioFormat
    from tobofry.services import voice as V
    f = QAudioFormat()
    f.setChannelCount(2)
    f.setSampleFormat(QAudioFormat.SampleFormat.Float)
    data = array.array("f", [0.5, -0.5, -1.0, 1.0]).tobytes()
    out = array.array("h")
    out.frombytes(V._to_mono16(data, f))
    assert list(out) == [16383, -32767]


@pytest.fixture()
def app_window(tmp_path, monkeypatch):
    (tmp_path / "a" / "Tobofry").mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "a"))
    (tmp_path / "a" / "Tobofry" / "settings.json").write_text(json.dumps(
        {"auto_check_updates": False, "projects_root": str(tmp_path / "P"), "provider": "No AI (checks only)",
         "use_languagetool": False}))
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    from tobofry.services import http
    monkeypatch.setattr(http, "OFFLINE", True)
    from tobofry.ui.main_window import MainWindow
    from tobofry.services import voice as V
    w = MainWindow(offline=True)
    from docx import Document
    p = tmp_path / "Paper.docx"
    d = Document()
    d.add_paragraph("India has launched 104 satellites in a single mission in 2017 , which was a world record at the "
                    "time.Its space agency aims to achieve debris free missions by 2030.")
    d.add_paragraph("The results was compared with earlier work, and the agreement was good.")
    d.save(p)
    w.add_files([str(p)])
    said = []
    va = V.VoiceAssistant(w.cfg, w)
    w.voice = va
    va.state_changed.connect(w._voice_state)
    va.heard.connect(w._voice_heard)
    va.command.connect(w._voice_command)
    va.speaker.say = lambda t: said.append(t)
    va._set("sleeping", "")

    def talk(text):
        said.clear()
        va.feed_text(text)
        rp = w.pages["review"]
        end = time.time() + 20
        while rp.w.busy() and time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        for _ in range(5):
            app.processEvents()
        return list(said)
    return w, va, talk


def test_review_by_voice(app_window):
    w, va, talk = app_window
    assert talk("accept it") == []                         # no wake word: not for us
    assert talk("computer") == ["Yes?"]
    talk("start review")
    rp = w.pages["review"]
    assert w.current_page_key() == "review" and rp.g is not None
    rp.o_clarity.setChecked(False)
    first = rp.current_item()
    assert first is not None and first["kind"] == "word"
    out = talk("accept it")
    assert out[0] == "Done." and rp.counts["accepted"] == 1
    talk("skip")
    assert rp.counts["skipped"] == 1
    out = talk("other words for launched")
    assert out and out[0].startswith("Other words for launched")
    talk("use the first one")
    assert "launched" not in rp.g.current()["para_text"]
    talk("undo")
    assert "launched" in rp.g.current()["para_text"]
    talk("accept all easy fixes")
    text = rp.g.current()["para_text"]
    assert "debris-free" in text and "2017," in text
    talk("next sentence")
    talk("change it to The results were compared with earlier work.")
    assert "results were" in rp.g.current()["para_text"]
    assert talk("open references")[0].startswith("Opening")
    assert w.current_page_key() == "references"
    talk("finish and save")                               # goes back to the review and saves
    assert w.current_page_key() == "document" and w.pages["document"].changes


def test_follow_up_and_sleep(app_window):
    w, va, talk = app_window
    talk("computer open settings")
    assert w.current_page_key() == "settings"
    talk("open references")                               # follow-up without the wake word
    assert w.current_page_key() == "references"
    talk("stop listening")
    assert va.state == "sleeping"
    talk("open settings")
    assert w.current_page_key() == "references"           # asleep: needs the wake word again
    out = talk("computer what does apoptosis mean")
    assert out and "cell" in out[0]
    out = talk("computer how has debris policy changed")
    assert out and "AI provider" in out[0]                # free talk needs an AI provider


def test_voice_settings_box(app_window):
    w, va, talk = app_window
    box = w.pages["settings"].voicebox
    box.wake.setCurrentText("assistant")
    assert w.cfg["voice_wake"] == "assistant"
    assert va.wake_words()[0] == "assistant"
    box.speak.setChecked(False)
    assert w.cfg["voice_speak"] is False
