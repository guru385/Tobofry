"""Tobofry's voice assistant: listens for the wake word, understands commands and answers out loud. Fully offline.

Listening: the free Vosk speech engine (Apache 2.0) with a small English model (Indian English built in; American
English can be downloaded). Microphone: Qt Multimedia. Speaking: the voices installed in Windows (Qt Text to Speech,
or Windows' own speech engine if Qt has none). Nothing you say leaves your PC unless a sentence is not a command and you
have set an online AI provider: then that sentence is sent to it, like a typed chat message.
"""
from __future__ import annotations

import json
import queue
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import voice_intents as VI

MODELS = {
    "en-in": ("Indian English", "vosk-model-small-en-in-0.4",
              "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip"),
    "en-us": ("American English", "vosk-model-small-en-us-0.15",
              "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"),
}
WAKE_WORDS = ("computer", "assistant", "tobofry", "toby")
FOLLOW_UP_SECONDS = 8
RATE = 16000


def _data_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return (Path(base) / "tobofry" / "data") if base else Path(__file__).resolve().parents[1] / "data"


def _voice_dir() -> Path:
    from .. import config
    d = config.app_dir() / "voice"
    d.mkdir(parents=True, exist_ok=True)
    return d


def engine_available() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("vosk") is not None
    except Exception:  # noqa: BLE001
        return False


def model_dir(lang="en-in") -> Path | None:
    """The unpacked model folder, unpacking the built-in copy on first use. None when there is no model yet."""
    name = MODELS[lang][1]
    d = _voice_dir() / name
    if (d / "conf").exists() or (d / "am").exists():
        return d
    for zp in (_data_dir() / "voice" / f"{name}.zip", _voice_dir() / f"{name}.zip"):
        if zp.exists():
            _unzip(zp, _voice_dir())
            if d.exists():
                return d
    return None


def _unzip(zp, dest):
    with zipfile.ZipFile(zp) as z:
        root = Path(dest).resolve()
        for m in z.infolist():
            target = (root / m.filename).resolve()
            if root not in target.parents and target != root:
                raise RuntimeError("unsafe file name in the voice model")
        z.extractall(dest)


def install_model(lang="en-in", progress=None):
    """One-time download of a voice model (about 40 MB)."""
    from .ltpack import _download
    label, name, url = MODELS[lang]
    zp = _voice_dir() / f"{name}.zip"
    tmp = zp.with_suffix(".part")
    _download(url, tmp, progress, f"{label} voice model")
    tmp.replace(zp)
    _unzip(zp, _voice_dir())
    zp.unlink(missing_ok=True)
    return model_dir(lang)


def remove_model(lang):
    shutil.rmtree(_voice_dir() / MODELS[lang][1], ignore_errors=True)


# ---------------------------------------------------------------------- speaking
class Speaker(QObject):
    finished = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.tts = None
        self.speaking = False
        self._proc = None
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
            t = QTextToSpeech(self)
            if t.availableEngines() or t.availableVoices():
                self.tts = t
                t.stateChanged.connect(self._state)
        except Exception:  # noqa: BLE001
            self.tts = None

    def _state(self, st):
        from PySide6.QtTextToSpeech import QTextToSpeech
        if st in (QTextToSpeech.State.Ready, QTextToSpeech.State.Error) and self.speaking:
            self.speaking = False
            self.finished.emit()

    def say(self, text):
        text = (text or "").strip()
        if not text or not self.cfg.get("voice_speak", True):
            self.finished.emit()
            return
        self.stop()
        self.speaking = True
        rate = float(self.cfg.get("voice_rate", 0.0))
        if self.tts is not None:
            self.tts.setRate(max(-1.0, min(1.0, rate)))
            self.tts.say(text)
            return
        if sys.platform.startswith("win"):
            # Windows' own speech engine (System.Speech), no extra package
            safe = text.replace("'", "''").replace("\n", " ")
            cmd = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                   f"$s.Rate = {int(rate * 5)}; $s.Speak('{safe}')")

            def run():
                try:
                    self._proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", cmd],
                                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self._proc.wait()
                finally:
                    self.speaking = False
                    QTimer.singleShot(0, self.finished.emit)
            threading.Thread(target=run, daemon=True).start()
            return
        self.speaking = False
        self.finished.emit()

    def stop(self):
        if self.tts is not None:
            try:
                self.tts.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self.speaking = False


# ---------------------------------------------------------------------- listening
class VoiceAssistant(QObject):
    """States: off, sleeping (waiting for the wake word), attentive (listening for a command), error."""
    state_changed = Signal(str, str)      # state, message
    heard = Signal(str)                   # final words recognised (shown to you)
    partial = Signal(str)                 # words as you speak
    command = Signal(object)              # voice_intents.Intent

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.speaker = Speaker(cfg)
        self.speaker.finished.connect(self._after_speaking)
        self.state = "off"
        self.review_mode = False          # talk without the wake word (while reviewing)
        self.attentive_until = 0.0
        self.last_said = ""
        self._source = self._io = None
        self._q = queue.Queue()
        self._thread = None
        self._rec = None
        self._model = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._results = queue.Queue()

    # -------------------------------------------------------------- settings
    def wake_words(self):
        w = (self.cfg.get("voice_wake") or "computer").strip().lower()
        return [w] + (["hey " + w] if not w.startswith("hey ") else [])

    def _set(self, st, msg=""):
        self.state = st
        self.state_changed.emit(st, msg)

    # -------------------------------------------------------------- start and stop
    def start(self):
        if self.state not in ("off", "error"):
            return True
        if not engine_available():
            self._set("error", "The speech engine (Vosk) is missing from this build.")
            return False
        lang = self.cfg.get("voice_model", "en-in")
        md = model_dir(lang)
        if md is None:
            self._set("error", f"No voice model yet: install the {MODELS[lang][0]} voice model in Settings > Voice.")
            return False
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
            dev = QMediaDevices.defaultAudioInput()
            if dev.isNull():
                self._set("error", "No microphone found. Plug one in or allow microphone access in Windows Settings > "
                                   "Privacy > Microphone.")
                return False
            fmt = QAudioFormat()
            fmt.setSampleRate(RATE)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not dev.isFormatSupported(fmt):
                fmt = dev.preferredFormat()
            self._fmt = fmt
            if self._model is None:
                import vosk
                vosk.SetLogLevel(-1)
                self._model = vosk.Model(str(md))
            self._source = QAudioSource(dev, fmt, self)
            self._io = self._source.start()
            self._io.readyRead.connect(self._read)
        except Exception as e:  # noqa: BLE001
            self._set("error", f"The microphone could not be opened: {e}")
            return False
        self._start_worker()
        self._timer.start(100)
        self._set("sleeping", f"Say \u201c{self.wake_words()[0].title()}\u201d, then your command.")
        return True

    def _start_worker(self):
        import vosk
        rate = self._fmt.sampleRate()
        self._rec = vosk.KaldiRecognizer(self._model, rate)
        self._q = queue.Queue()
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def stop(self):
        self._timer.stop()
        if self._source is not None:
            try:
                self._source.stop()
            except Exception:  # noqa: BLE001
                pass
        self._source = self._io = None
        self._q.put(None)
        self.speaker.stop()
        self._set("off", "Voice is off.")

    # -------------------------------------------------------------- audio
    def _read(self):
        if self._io is None:
            return
        data = bytes(self._io.readAll())
        if not data or self.speaker.speaking:
            return                       # never listen to our own voice
        data = _to_mono16(data, self._fmt)
        self._q.put(data)

    def _work(self):
        rec = self._rec
        while True:
            data = self._q.get()
            if data is None:
                return
            try:
                if rec.AcceptWaveform(data):
                    text = json.loads(rec.Result()).get("text", "")
                    if text:
                        self._results.put(("final", text))
                else:
                    p = json.loads(rec.PartialResult()).get("partial", "")
                    if p:
                        self._results.put(("partial", p))
            except Exception as e:  # noqa: BLE001
                self._results.put(("error", str(e)))

    def _tick(self):
        while True:
            try:
                kind, text = self._results.get_nowait()
            except queue.Empty:
                break
            if kind == "partial":
                self.partial.emit(text)
            elif kind == "final":
                self.feed_text(text)
            else:
                self._set("error", text)
        if self.state == "attentive" and not self.review_mode and time.time() > self.attentive_until:
            self._set("sleeping", f"Say \u201c{self.wake_words()[0].title()}\u201d to talk to me.")

    # -------------------------------------------------------------- understanding
    def feed_text(self, text):
        """One recognised phrase (also used by tests and by typing in the voice box)."""
        text = (text or "").strip()
        if not text or text in ("the", "a", "huh", "uh", "um"):
            return
        woke, rest = VI.strip_wake(text, self.wake_words())
        listening = self.review_mode or self.state == "attentive" or self.state == "typed"
        if not woke and not listening:
            return                                   # not talking to us
        self.heard.emit(text)
        if woke and not rest:
            self.attentive_until = time.time() + FOLLOW_UP_SECONDS
            self._set("attentive", "Listening...")
            self.say("Yes?")
            return
        intent = VI.parse(rest)
        if intent.action == "none":
            return
        if intent.action == "sleep":
            self.review_mode = False
            self._set("sleeping", "Waiting for the wake word.")
            self.say("Okay, I'll wait for the wake word.")
            return
        if intent.action == "stop":
            self.speaker.stop()
            return
        if intent.action == "repeat":
            self.say(self.last_said or "I haven't said anything yet.")
            return
        if intent.action == "help":
            self.say(VI.HELP)
            return
        self.attentive_until = time.time() + FOLLOW_UP_SECONDS
        if self.state in ("sleeping", "typed"):
            self._set("attentive", "Listening...")
        self.command.emit(intent)

    def say(self, text):
        if text:
            self.last_said = text
        self.attentive_until = time.time() + FOLLOW_UP_SECONDS + len(text or "") / 12
        self.speaker.say(text)

    def _after_speaking(self):
        self.attentive_until = time.time() + FOLLOW_UP_SECONDS
        if self._rec is not None:
            try:
                self._rec.Reset()
            except Exception:  # noqa: BLE001
                pass


def _to_mono16(data, fmt):
    """Converts the microphone's own format to 16-bit mono (Vosk needs that; the rate it handles itself)."""
    from PySide6.QtMultimedia import QAudioFormat
    import array
    ch = max(1, fmt.channelCount())
    sf = fmt.sampleFormat()
    if sf == QAudioFormat.SampleFormat.Int16 and ch == 1:
        return data
    if sf == QAudioFormat.SampleFormat.Float:
        a = array.array("f")
        a.frombytes(data[: len(data) - len(data) % 4])
        vals = [max(-32768, min(32767, int(x * 32767))) for x in a[::ch]]
    elif sf == QAudioFormat.SampleFormat.Int32:
        a = array.array("i")
        a.frombytes(data[: len(data) - len(data) % 4])
        vals = [x >> 16 for x in a[::ch]]
    elif sf == QAudioFormat.SampleFormat.UInt8:
        vals = [(b - 128) << 8 for b in data[::ch]]
    else:
        a = array.array("h")
        a.frombytes(data[: len(data) - len(data) % 2])
        vals = list(a[::ch])
    return array.array("h", vals).tobytes()
