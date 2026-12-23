"""Settings > Voice: wake word, voice model, read-aloud."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QSlider, QVBoxLayout)
from PySide6.QtCore import Qt

from .. import config


class _Sig(QObject):
    progress = Signal(float, str)
    done = Signal(str)


class VoiceBox(QGroupBox):
    def __init__(self, app, parent=None):
        super().__init__("Voice assistant (offline)", parent)
        self.app = app
        v = QVBoxLayout(self)
        intro = QLabel("Press <b>F2</b> or the <b>Voice</b> button, say the wake word, then talk: <i>accept it, reject "
                       "it, read it, other words for…, use the second one, change it to…, any new findings, cite it, "
                       "open references, what can I say</i>. Speech is recognised on your PC.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        f = QFormLayout()
        self.wake = QComboBox()
        self.wake.setEditable(True)
        self.wake.addItems(["computer", "assistant", "toby"])
        self.wake.setCurrentText(app.cfg.get("voice_wake", "computer"))
        self.wake.currentTextChanged.connect(lambda t: self._set("voice_wake", t.strip().lower() or "computer"))
        f.addRow("Wake word", self.wake)
        from ..services import voice as V
        self.model = QComboBox()
        for k, (label, _, _) in V.MODELS.items():
            self.model.addItem(label, k)
        self.model.setCurrentIndex(max(0, self.model.findData(app.cfg.get("voice_model", "en-in"))))
        self.model.currentIndexChanged.connect(lambda _: (self._set("voice_model", self.model.currentData()),
                                                          self.update_state()))
        mrow = QHBoxLayout()
        mrow.addWidget(self.model, 1)
        self.b_inst = QPushButton("")
        self.b_inst.clicked.connect(self.install)
        mrow.addWidget(self.b_inst)
        f.addRow("Voice model", mrow)
        self.speak = QCheckBox("Answer out loud (Windows voices)")
        self.speak.setChecked(bool(app.cfg.get("voice_speak", True)))
        self.speak.toggled.connect(lambda on: self._set("voice_speak", bool(on)))
        f.addRow("", self.speak)
        self.rate = QSlider(Qt.Orientation.Horizontal)
        self.rate.setRange(-5, 5)
        self.rate.setValue(int(float(app.cfg.get("voice_rate", 0.0)) * 5))
        self.rate.valueChanged.connect(lambda x: self._set("voice_rate", x / 5))
        f.addRow("Speaking speed", self.rate)
        self.auto = QCheckBox("Turn voice on when Tobofry starts")
        self.auto.setChecked(bool(app.cfg.get("voice_autostart", False)))
        self.auto.toggled.connect(lambda on: self._set("voice_autostart", bool(on)))
        f.addRow("", self.auto)
        v.addLayout(f)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        v.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        row = QHBoxLayout()
        self.b_test = QPushButton("Test my voice settings")
        self.b_test.clicked.connect(self.test)
        row.addWidget(self.b_test)
        row.addStretch(1)
        v.addLayout(row)
        self.sig = _Sig()
        self.sig.progress.connect(lambda f_, m: (self.bar.setValue(int(f_ * 1000)), self.bar.setFormat(m),
                                                 self.bar.setTextVisible(True)))
        self.sig.done.connect(self._done)
        self.thread = None
        self.update_state()

    def _set(self, key, val):
        self.app.cfg[key] = val
        config.save_config(self.app.cfg)

    def update_state(self):
        from ..services import voice as V
        lang = self.model.currentData()
        have = V.model_dir(lang) is not None if V.engine_available() else False
        if not V.engine_available():
            self.state.setText("The speech engine is not in this copy of Tobofry (it is included in the downloaded "
                               "Tobofry.exe).")
        else:
            self.state.setText(f"{V.MODELS[lang][0]} voice model: " + ("ready." if have else "not installed yet."))
        self.b_inst.setText("Remove" if have and V.model_dir(lang) and "voice" in str(V.model_dir(lang)) and
                            not _builtin(lang) else ("Ready" if have else "Download (~40 MB)"))
        self.b_inst.setEnabled(not have or not _builtin(lang))

    def install(self):
        from ..services import voice as V
        lang = self.model.currentData()
        if V.model_dir(lang) is not None:
            if not _builtin(lang) and QMessageBox.question(self, "Tobofry", "Remove this voice model?") == \
                    QMessageBox.StandardButton.Yes:
                if self.app.voice_on():
                    self.app.toggle_voice()
                V.remove_model(lang)
                self.update_state()
            return
        if self.thread is not None and self.thread.is_alive():
            return
        from ..services import http
        if http.OFFLINE:
            QMessageBox.information(self, "Tobofry", "You are offline. Connect to the internet to download the voice "
                                    "model (one time, about 40 MB).")
            return
        if QMessageBox.question(self, "Tobofry", f"Download the {V.MODELS[lang][0]} voice model now (about 40 MB, one "
                                "time)? It runs on your PC only.") != QMessageBox.StandardButton.Yes:
            return
        self.bar.show()
        self.b_inst.setEnabled(False)

        def work():
            try:
                V.install_model(lang, progress=lambda f_, m: self.sig.progress.emit(f_, m))
                self.sig.done.emit("ok")
            except Exception as e:  # noqa: BLE001
                self.sig.done.emit(str(e).splitlines()[0] if str(e) else type(e).__name__)
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def _done(self, msg):
        self.bar.hide()
        self.update_state()
        if msg == "ok":
            QMessageBox.information(self, "Tobofry", "The voice model is ready. Press F2 to talk to Tobofry.")
        else:
            QMessageBox.warning(self, "Tobofry", f"The download did not finish: {msg}")

    def test(self):
        from ..services import voice as V
        sp = V.Speaker(self.app.cfg)
        self._sp = sp
        sp.say(f"Hello. Say {self.app.cfg.get('voice_wake', 'computer')}, then accept it, to accept a suggestion.")
        try:
            from PySide6.QtMultimedia import QMediaDevices
            mic = QMediaDevices.defaultAudioInput()
            micname = mic.description() if not mic.isNull() else "none found"
        except Exception:  # noqa: BLE001
            micname = "unknown"
        self.state.setText(self.state.text().split("\nMicrophone")[0] + f"\nMicrophone: {micname}. Speaker: " +
                           ("Windows voices" if sp.tts is not None or __import__("sys").platform.startswith("win")
                            else "none"))


def _builtin(lang):
    from ..services import voice as V
    return (V._data_dir() / "voice" / f"{V.MODELS[lang][1]}.zip").exists()
