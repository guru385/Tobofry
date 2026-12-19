"""Grammar packs box: LanguageTool offline engine (used in every review when installed) and the optional n-gram data."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QCheckBox, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout)

from .. import config


class _Sig(QObject):
    progress = Signal(float, str)
    done = Signal(str)
    failed = Signal(str)


class GrammarPacks(QGroupBox):
    def __init__(self, app, parent=None):
        super().__init__("Grammar packs (offline, free)", parent)
        self.app = app
        self.thread, self._cancel = None, False
        v = QVBoxLayout(self)
        self.use = QCheckBox("Use the LanguageTool grammar pack in every review (word step, guided review, "
                             "language editor)")
        self.use.setChecked(bool(app.cfg.get("use_languagetool", True)))
        self.use.toggled.connect(self._save)
        v.addWidget(self.use)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        v.addWidget(self.state)
        row = QHBoxLayout()
        self.b_lt = QPushButton("")
        self.b_lt.clicked.connect(self.toggle_lt)
        self.b_ng = QPushButton("")
        self.b_ng.clicked.connect(self.toggle_ng)
        self.b_stop = QPushButton("Pause download")
        self.b_stop.clicked.connect(self.pause)
        self.b_stop.hide()
        for b in (self.b_lt, self.b_ng, self.b_stop):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        self.sig = _Sig()
        self.sig.progress.connect(self._progress)
        self.sig.done.connect(self._done)
        self.sig.failed.connect(self._failed)
        self.update_state()

    def _save(self, on):
        self.app.cfg["use_languagetool"] = bool(on)
        config.save_config(self.app.cfg)

    def update_state(self):
        from ..services import ltpack
        lt, ng = ltpack.installed(), ltpack.ngrams_installed()
        self.state.setText(
            ("<b>Grammar pack:</b> installed" + (f" ({ltpack.size_text()})" if lt else "") if lt else
             "<b>Grammar pack:</b> not installed - Tobofry's own checks are used. The pack (LanguageTool, open source, "
             "about 300 MB) adds thousands of grammar, punctuation and style rules, in British or American English.")
            + "<br>" +
            ("<b>n-gram pack:</b> installed - confused words (their/there, affect/effect, than/then) are caught too."
             if ng else "<b>n-gram pack (optional):</b> not installed. It catches commonly confused words; one-time "
             "download of about 8.3 GB, about 14 GB on disk (24 GB free needed while unpacking)."))
        self.b_lt.setText("Remove grammar pack" if lt else "Install grammar pack")
        self.b_ng.setText("Remove n-gram pack" if ng else "Install n-gram pack (~8 GB)")
        self.b_ng.setEnabled(lt or ng)
        self.b_ng.setToolTip("" if lt else "Install the grammar pack first")

    def _busy(self):
        if self.thread is not None and self.thread.is_alive():
            QMessageBox.information(self, "Tobofry", "A download is already running.")
            return True
        return False

    def _run(self, fn, can_pause=False):
        self._cancel = False
        self.bar.setValue(0)
        self.bar.show()
        self.b_stop.setVisible(can_pause)
        self.b_lt.setEnabled(False)
        self.b_ng.setEnabled(False)

        def work():
            try:
                fn()
                self.sig.done.emit("ok")
            except Exception as e:  # noqa: BLE001
                self.sig.failed.emit(str(e).splitlines()[0] if str(e) else type(e).__name__)
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def toggle_lt(self):
        from ..services import ltpack
        if self._busy():
            return
        if ltpack.installed():
            if QMessageBox.question(self, "Tobofry", "Remove the grammar pack (and the n-gram pack, if installed)?") \
                    == QMessageBox.StandardButton.Yes:
                ltpack.stop()
                ltpack.remove_ngrams()
                ltpack.remove()
                self.update_state()
            return
        if QMessageBox.question(self, "Tobofry", "Download the LanguageTool grammar pack now (about 300 MB, one time; "
                                "includes a Java runtime if your PC has none)? It runs on your PC only - your text "
                                "never leaves it.") != QMessageBox.StandardButton.Yes:
            return
        self._run(lambda: ltpack.install(progress=lambda f, m: self.sig.progress.emit(f, m)))

    def toggle_ng(self):
        from ..services import ltpack
        if self._busy():
            return
        if ltpack.ngrams_installed():
            if QMessageBox.question(self, "Tobofry", "Remove the n-gram pack (frees about 14 GB)?") \
                    == QMessageBox.StandardButton.Yes:
                ltpack.stop()
                ltpack.remove_ngrams()
                self.update_state()
            return
        if QMessageBox.question(self, "Tobofry", "Download the n-gram pack now? About 8.3 GB (one time), about 14 GB on "
                                "disk afterwards. You can pause and continue later; it resumes where it stopped.") \
                != QMessageBox.StandardButton.Yes:
            return
        self._run(lambda: ltpack.install_ngrams(progress=lambda f, m: self.sig.progress.emit(f, m),
                                                cancel=lambda: self._cancel), can_pause=True)

    def pause(self):
        self._cancel = True
        self.b_stop.setEnabled(False)

    def _progress(self, f, msg):
        self.bar.setValue(int(max(0.0, min(1.0, f)) * 1000))
        self.bar.setFormat(msg)
        self.bar.setTextVisible(True)

    def _end(self):
        self.bar.hide()
        self.b_stop.hide()
        self.b_stop.setEnabled(True)
        self.b_lt.setEnabled(True)
        self.update_state()

    def _done(self, _):
        self._end()
        QMessageBox.information(self, "Tobofry", "Installed. It is used in your next review.")

    def _failed(self, msg):
        self._end()
        QMessageBox.warning(self, "Tobofry", msg if "paused" in msg.lower() else f"The download did not finish: {msg}")
