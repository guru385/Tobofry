"""Review one by one: one suggestion at a time in a big card - Accept, Edit or Skip - by mouse, keyboard or voice.

Order for each sentence: word fixes (spelling, grammar, punctuation, style), then the whole sentence (a clearer
version), then new research (newer studies, outdated statements, new citations), as you choose. Approved changes go
into a tracked-changes version that you check and approve at the end, as before.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ..services import trackdoc as TD
from ..services.tracker import TYPES
from .pages2 import Worker

KIND_LABEL = {"word": "Word", "clarity": "Clearer sentence", "evidence": "New research", "discovery": "New study",
              "info": "Note", "manual": "Your edit"}
STEP_OF = {"word": 0, "clarity": 1, "evidence": 2, "discovery": 2, "info": 2, "manual": 1}

CSS = """
QWidget#focus{background:#f4f6f9}
QFrame#card{background:#ffffff;border-radius:16px;border:1px solid #e5e7eb}
QFrame#change{background:#eff6ff;border-radius:12px}
QLabel#sentence{font-family:'Cambria','Georgia',serif;font-size:17pt;color:#1f2937}
QPushButton#accept{background:#15803d;color:white;border:0;border-radius:12px;font-size:13pt;font-weight:600;
  min-height:48px;padding:0 24px}
QPushButton#accept:disabled{background:#9ca3af}
QPushButton#plain{background:#ffffff;border:1px solid #d1d5db;border-radius:12px;font-size:13pt;font-weight:600;
  min-height:48px;padding:0 20px}
QPushButton#skip{background:#ffffff;border:1px solid #d1d5db;border-radius:12px;font-size:13pt;font-weight:600;
  color:#b91c1c;min-height:48px;padding:0 20px}
QPushButton#link{background:transparent;border:0;color:#1d4ed8;text-decoration:underline;padding:4px 6px}
QPushButton#mic{border-radius:18px;min-height:36px;padding:0 16px;font-weight:600;border:1px solid #d1d5db;
  background:#ffffff}
QPushButton#micOn{border-radius:18px;min-height:36px;padding:0 16px;font-weight:600;border:0;background:#b91c1c;
  color:white}
"""


PILL = "QLabel{border-radius:13px;padding:5px 14px;background:#e5e7eb;color:#374151;font-weight:600}"
PILL_ON = "QLabel{border-radius:13px;padding:5px 14px;background:#1d3f6e;color:#ffffff;font-weight:600}"


def spoken(it):
    """How a suggestion is read aloud."""
    if it is None:
        return "There are no more suggestions in this sentence."
    k = it["kind"]
    if k == "word":
        if it.get("proposal") is None:
            return f"{it['category']}: {it['reason']}"
        o, p = it["original"].strip() or "a space", (it["proposal"] or "").strip() or "nothing"
        if not o.strip(" ,.;:") or not p.strip(" ,.;:"):
            return f"{it['category']}. {it['reason']}"
        return f"{it['category']}: change {o} to {p}."
    if k == "clarity":
        return "A clearer version: " + (it.get("proposal") or "")
    if k == "discovery":
        r = (it.get("refs") or [{}])[0]
        return (f"A new study, {r.get('title', '')}, {r.get('year', '')}. {it['reason'].replace('New study: ', '')} "
                "Say cite it to add a sentence with this citation, or skip.")
    if k == "evidence":
        return it["reason"] + (" Suggested update: " + it["proposal"] if it.get("proposal") else "")
    return it.get("reason", "")


class FocusReviewPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("focus")
        self.setStyleSheet(CSS)
        self.g = None
        self.items, self.i = [], 0
        self.history = []                 # (slot, text before) for undo
        self.alts = []                    # alternatives read out (for 'use the second one')
        self.done = set()                 # suggestions already decided in this sentence
        self.loading_sentence = False
        self.counts = {"accepted": 0, "skipped": 0}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        # top bar
        top = QFrame()
        top.setStyleSheet("QFrame{background:#ffffff;border-bottom:1px solid #e5e7eb}")
        th = QHBoxLayout(top)
        th.setContentsMargins(24, 10, 24, 10)
        self.title = QLabel("<b style='color:#1d3f6e;font-size:13pt'>Review one by one</b>")
        th.addWidget(self.title)
        self.docpick = QComboBox()
        self.docpick.setMinimumWidth(260)
        th.addWidget(self.docpick)
        th.addStretch(1)
        self.pills = []
        for n, name in enumerate(("1 Words", "2 Sentence", "3 New research")):
            p = QLabel(name)
            p.setStyleSheet(PILL)
            self.pills.append(p)
            th.addWidget(p)
        th.addSpacing(16)
        self.mic = QPushButton("Voice: off")
        self.mic.setObjectName("mic")
        self.mic.setToolTip("Talk to Tobofry (F2). Say the wake word, then e.g. 'accept it', 'read it', 'other words'.")
        self.mic.clicked.connect(lambda: self.app.toggle_voice())
        th.addWidget(self.mic)
        v.addWidget(top)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        self.bar.setStyleSheet("QProgressBar{border:0;background:#e5e7eb}QProgressBar::chunk{background:#2563eb}")
        v.addWidget(self.bar)
        # middle
        mid = QVBoxLayout()
        mid.setContentsMargins(24, 18, 24, 18)
        mid.setSpacing(14)
        mid.addStretch(1)
        self.where = QLabel("")
        self.where.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.where.setStyleSheet("color:#4b5563")
        mid.addWidget(self.where)
        row = QHBoxLayout()
        row.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setMinimumWidth(640)
        self.card.setMaximumWidth(900)
        cv = QVBoxLayout(self.card)
        cv.setContentsMargins(40, 32, 40, 32)
        cv.setSpacing(20)
        self.sentence = QLabel("")
        self.sentence.setObjectName("sentence")
        self.sentence.setWordWrap(True)
        self.sentence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cv.addWidget(self.sentence)
        self.change = QFrame()
        self.change.setObjectName("change")
        chv = QVBoxLayout(self.change)
        chv.setContentsMargins(18, 14, 18, 14)
        self.change_lbl = QLabel("")
        self.change_lbl.setWordWrap(True)
        self.change_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.change_lbl.setOpenExternalLinks(True)
        chv.addWidget(self.change_lbl)
        cv.addWidget(self.change)
        self.editor = QPlainTextEdit()
        self.editor.setMaximumHeight(110)
        self.editor.setPlaceholderText("Your wording")
        self.editor.hide()
        cv.addWidget(self.editor)
        self.alt_list = QListWidget()
        self.alt_list.setMaximumHeight(150)
        self.alt_list.itemActivated.connect(lambda it: self.choose(self.alt_list.row(it) + 1))
        self.alt_list.itemClicked.connect(lambda it: self.choose(self.alt_list.row(it) + 1))
        self.alt_list.hide()
        self.alt_head = QLabel("")
        self.alt_head.setStyleSheet("color:#374151;font-weight:600")
        self.alt_head.hide()
        cv.addWidget(self.alt_head)
        cv.addWidget(self.alt_list)
        btns = QHBoxLayout()
        self.b_accept = QPushButton("Accept  (Enter)")
        self.b_accept.setObjectName("accept")
        self.b_accept.clicked.connect(self.accept)
        self.b_edit = QPushButton("Edit")
        self.b_edit.setObjectName("plain")
        self.b_edit.clicked.connect(self.edit_open)
        self.b_skip = QPushButton("Skip")
        self.b_skip.setObjectName("skip")
        self.b_skip.clicked.connect(self.reject)
        btns.addWidget(self.b_accept, 2)
        btns.addWidget(self.b_edit, 1)
        btns.addWidget(self.b_skip, 1)
        cv.addLayout(btns)
        row.addWidget(self.card, 1)
        row.addStretch(1)
        mid.addLayout(row)
        links = QHBoxLayout()
        links.addStretch(1)
        for text, fn in (("‹ Back", self.previous), ("Other words", lambda: self.alternatives("")),
                         ("Clearer sentence", self.clarity), ("New research", self.research),
                         ("Accept all easy fixes here", self.accept_all), ("Undo", self.undo),
                         ("Next sentence ›", lambda: self.next_sentence()), ("Finish and save", self.finish)):
            b = QPushButton(text)
            b.setObjectName("link")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            links.addWidget(b)
        links.addStretch(1)
        mid.addLayout(links)
        self.counts_lbl = QLabel("")
        self.counts_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.counts_lbl.setStyleSheet("color:#4b5563")
        mid.addWidget(self.counts_lbl)
        opts = QHBoxLayout()
        opts.addStretch(1)
        self.o_clarity = QCheckBox("Suggest a clearer sentence")
        self.o_clarity.setChecked(True)
        self.o_research = QCheckBox("Check new research for each sentence (online)")
        self.o_voice = QCheckBox("Talk without the wake word while reviewing")
        self.o_voice.toggled.connect(self._voice_mode)
        for w in (self.o_clarity, self.o_research, self.o_voice):
            opts.addWidget(w)
        opts.addStretch(1)
        mid.addLayout(opts)
        self.heard = QLabel("")
        self.heard.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.heard.setStyleSheet("color:#6b7280;font-style:italic")
        mid.addWidget(self.heard)
        mid.addStretch(2)
        v.addLayout(mid, 1)
        self.w = Worker(self, self._loaded, on_fail=self._load_failed)
        for key, fn in (("Return", self.accept), ("Enter", self.accept), ("Ctrl+E", self.edit_open),
                        ("Delete", self.reject), ("Ctrl+Right", self.next_sentence), ("Ctrl+Z", self.undo)):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)
        self._show_empty()

    # ------------------------------------------------------------------ documents
    def refresh(self):
        cur = self.docpick.currentData()
        self.docpick.blockSignals(True)
        self.docpick.clear()
        pid = self.app.current_pid
        docs = []
        if pid:
            docs = [u for u in self.app.db.list_uploads(pid) if str(u["stored_path"]).lower().endswith(".docx")]
        for u in reversed(docs):
            self.docpick.addItem(Path(u["stored_path"]).name, u["stored_path"])
        dp = self.app.pages.get("document")
        want = cur or (str(dp.path) if dp is not None and dp.path else None)
        if want:
            i = self.docpick.findData(want)
            if i >= 0:
                self.docpick.setCurrentIndex(i)
        self.docpick.blockSignals(False)
        self.mic_state(getattr(self.app, "voice_state", "off"))
        if self.g is None:
            self._show_empty()

    def _show_empty(self):
        self.sentence.setText("<span style='font-family:Segoe UI,sans-serif;font-size:13pt'>Choose your manuscript "
                              "at the top and press <b>Start</b>. Tobofry goes through it sentence by sentence and shows "
                              "one suggestion at a time.<br><br>Keys: <b>Enter</b> accept · <b>Ctrl+E</b> edit · "
                              "<b>Delete</b> skip · <b>F2</b> voice.</span>")
        self.change.hide()
        self.b_accept.setText("Start")
        self.b_accept.setEnabled(True)
        self.b_edit.hide()
        self.b_skip.hide()
        self.where.setText("")
        for p in self.pills:
            p.setStyleSheet(PILL)

    def start(self):
        if not self.app.current_pid:
            QMessageBox.information(self, "Tobofry", "Open or create a project first (Home > Projects).")
            return False
        self.refresh()
        src = self.docpick.currentData()
        if not src:
            QMessageBox.information(self, "Tobofry", "Add your manuscript (.docx) to the project first: Home > Add "
                                    "manuscript.")
            return False
        changes = TD.list_changes(src)
        if changes:
            if QMessageBox.question(self, "Tobofry", f"This version has {len(changes)} tracked changes not yet decided. "
                                    "Accept them and review the result?") != QMessageBox.StandardButton.Yes:
                return False
            p = self.app.db.get_project(self.app.current_pid)
            out = Path(p["folder"]) / "versions" / (Path(src).stem + "_accepted.docx")
            out.parent.mkdir(parents=True, exist_ok=True)
            TD.apply(src, out, {}, rest="accept")
            src = out
        from ..services import guided as GD
        p = self.app.db.get_project(self.app.current_pid)
        client = None
        if self.app.cfg.get("provider") != "No AI (checks only)":
            try:
                client = self.app.make_client(confidential=bool(p["confidential"]))
            except Exception:  # noqa: BLE001
                client = None
        self.g = GD.GuidedReview(src, Path(p["folder"]) / "workflow", dict(self.app.cfg), client, self.app.db,
                                 self.app.current_pid, log=self.app.status)
        self.history, self.counts = [], {"accepted": 0, "skipped": 0}
        self.b_edit.show()
        self.b_skip.show()
        self.b_accept.setText("Accept  (Enter)")
        self._load_sentence()
        return True

    # ------------------------------------------------------------------ loading a sentence
    def _load_sentence(self):
        g = self.g
        if g is None:
            return
        self.items = self._word_items()
        self.i = 0
        self.done = set()
        self._sentence_level_done = False
        if not self.items:
            self._fetch_sentence_level()
        self.show_item()

    def _fetch_sentence_level(self, force_clarity=False, force_research=False):
        if self.g is None or self.w.busy():
            return False
        clar = force_clarity or self.o_clarity.isChecked()
        res = force_research or self.o_research.isChecked()
        self._sentence_level_done = True
        if not (clar or res):
            return False
        g = self.g
        self.loading_sentence = True
        self.where.setText(self.where.text() + " · checking the whole sentence...")
        self.w.start(lambda: (g.clarity_items() if clar else []) + (g.research_items() if res else []))
        return True

    def _loaded(self, extra):
        self.loading_sentence = False
        cur = self.g.current() if self.g else None
        if cur is None:
            return
        new = [x for x in extra if x["slot"] is cur["slot"] and x["original"] == cur["text"]]
        self.items = self.items[: self.i] + [x for x in self.items[self.i:]] + new
        self.show_item()
        if new and self.app.voice_on():
            self.app.say(spoken(self.current_item()))

    def _load_failed(self, msg):
        self.loading_sentence = False
        self.where.setText("The sentence check failed: " + msg)
        self.show_item()

    def current_item(self):
        return self.items[self.i] if 0 <= self.i < len(self.items) else None

    # ------------------------------------------------------------------ showing
    def show_item(self):
        g = self.g
        if g is None:
            return self._show_empty()
        cur = g.current()
        if cur is None:
            self.sentence.setText("No text to review.")
            return
        it = self.current_item()
        self.where.setText(f"Sentence {cur['index']} of {cur['total']}" +
                           (f" · suggestion {self.i + 1} of {len(self.items)}" if it else ""))
        self.bar.setMaximum(max(1, cur["total"]))
        self.bar.setValue(cur["index"])
        step = STEP_OF.get(it["kind"], 0) if it else (1 if self.loading_sentence else 0)
        for n, p in enumerate(self.pills):
            p.setStyleSheet(PILL_ON if n == step else PILL)
        t, a, b = cur["para_text"], cur["start"], cur["end"]
        if it and it["kind"] == "word":
            s, e = it["start"], it["end"]
            hl = (html.escape(t[a:s]) + "<span style='background:#fde68a'>" + (html.escape(t[s:e]) or "&nbsp;") +
                  "</span>" + html.escape(t[e:b]))
        else:
            hl = html.escape(t[a:b])
        self.sentence.setText(hl)
        self.editor.hide()
        self.alt_list.hide()
        self.alt_head.hide()
        self.counts_lbl.setText(f"Accepted {self.counts['accepted']} · Skipped {self.counts['skipped']}" +
                                (f" · New citations {len(g.wf.new_refs)}" if g.wf.new_refs else ""))
        if it is None:
            self.change.show()
            self.change_lbl.setText("Checking the whole sentence..." if self.loading_sentence else
                                    "No more suggestions for this sentence. Press <b>Enter</b> for the next sentence, "
                                    "or ask for a <b>Clearer sentence</b> or <b>New research</b>.")
            self.b_accept.setText("Next sentence  (Enter)")
            self.b_accept.setEnabled(not self.loading_sentence)
            self.b_edit.setEnabled(True)
            self.b_skip.setEnabled(False)
            return
        self.b_accept.setText("Cite it  (Enter)" if it["kind"] == "discovery" else "Accept  (Enter)")
        self.b_accept.setEnabled(it.get("proposal") is not None)
        self.b_edit.setEnabled(it.get("editable", True))
        self.b_skip.setEnabled(True)
        self.change.show()
        self.change_lbl.setText(self._change_html(it))

    def _change_html(self, it):
        name, col, bg = TYPES.get(it["type"], TYPES["content"])
        badge = (f"<span style='background:#{bg};color:#{col};font-weight:600'>&nbsp;"
                 f"{html.escape(it['category'] if it['kind'] == 'word' else KIND_LABEL.get(it['kind'], name))}&nbsp;</span>")
        if it["kind"] == "word":
            view = self._word_view(it)
            return f"{badge}&nbsp;&nbsp;<span style='font-size:14pt'>{view}</span><br><span style='color:#374151'>" \
                   f"{html.escape(it['reason'][:300])}</span>"
        out = badge + f"<br><span style='color:#374151'>{html.escape(it['reason'][:500])}</span>"
        if it.get("proposal"):
            lead = "Sentence to add:" if it.get("insert") else "Suggested:"
            out += f"<p style='font-size:13pt'><b>{lead}</b> <span style='color:#065f46'>" \
                   f"{html.escape(it['proposal'])}</span></p>"
        for r in (it.get("refs") or [])[:2]:
            ab = (r.get("abstract") or "").strip()
            link = f" <a href='https://doi.org/{html.escape(r['doi'])}'>doi:{html.escape(r['doi'])}</a>" if r.get("doi") else ""
            out += (f"<p style='color:#1f2937'><b>{html.escape(r.get('title', ''))}</b> ({html.escape(str(r.get('year', '')))}), "
                    f"<i>{html.escape(r.get('journal', '') or '')}</i>{link}<br>"
                    f"<span style='color:#4b5563'>{html.escape(ab[:420] + ('…' if len(ab) > 420 else ''))}</span></p>")
        return out

    def _word_view(self, it):
        t = it["slot"].text
        o, p = it["original"], it.get("proposal")
        if len(o.strip()) <= 3 and t[it["start"]:it["end"]] == o:
            left = re.search(r"\S{0,12}\s?$", t[:it["start"]]).group(0)
            right = re.match(r"\S{0,12}", t[it["end"]:]).group(0)
            o, p = left + o + right, (left + p + right) if p is not None else None
        o = html.escape(o.strip())
        if p is None:
            return f"<b>{o}</b>"
        return f"<s style='color:#6b7280'>{o}</s> &rarr; <b style='color:#065f46'>{html.escape(p.strip())}</b>"

    # ------------------------------------------------------------------ actions
    def _advance(self):
        self.i += 1
        if self.i >= len(self.items) and not self._sentence_level_done:
            if self._fetch_sentence_level():
                self.show_item()
                return
        self.show_item()
        if self.current_item() is None and not self.loading_sentence and self.app.voice_on():
            self.app.say("That's all for this sentence. Say next for the next sentence.")
        elif self.app.voice_on() and self.current_item() is not None:
            self.app.say(spoken(self.current_item()))

    def accept(self, text=None):
        if self.g is None:
            return self.start()
        it = self.current_item()
        if it is None:
            return self.next_sentence()
        if text is None and self.editor.isVisible():
            text = self.editor.toPlainText().strip()
            if text == (it.get("proposal") or ""):
                text = None
        if it.get("proposal") is None and text is None:
            self.app.say("This one has no automatic fix. Say change it to, and your words, or skip.")
            return False
        before = it["slot"].text
        ok = self.g.apply(it, text)
        if ok:
            self.history.append((it["slot"], before, it))
            self.counts["accepted"] += 1
            self._refresh_rest()
        else:
            self.app.status("This suggestion no longer matches the text; skipped.")
        if self.app.voice_on():
            self.app.say("Done." if ok else "That one no longer fits. Skipped.")
        self._advance()
        return ok

    def _key(self, x):
        orig = x["original"].strip()
        return (x["kind"], x.get("category", ""), orig if len(orig) < 40 else "", (x.get("proposal") or "").strip(),
                re.sub(r"\d+", "#", x["reason"])[:60])

    def _word_items(self):
        """This sentence's word fixes: small fixes first, notes about the whole sentence last."""
        cur = self.g.current()
        items = self.g.word_items()
        whole = lambda x: cur and x["end"] - x["start"] >= 0.8 * (cur["end"] - cur["start"])  # noqa: E731
        return sorted(items, key=lambda x: (bool(whole(x)), x["start"]))

    def _refresh_rest(self, keep=None):
        """After a change the positions in the sentence move: recheck its word fixes, keep the decided ones out.
        keep = how many items from the start of the list are already decided (default: up to the current one)."""
        keep = self.i + 1 if keep is None else keep
        for x in self.items[:keep]:
            self.done.add(self._key(x))
        fresh = [x for x in self._word_items() if self._key(x) not in self.done]
        rest = [x for x in self.items[keep:] if x["level"] == "sentence"]
        self.items = self.items[:keep] + fresh + rest

    def reject(self):
        if self.g is None or self.current_item() is None:
            return
        self.done.add(self._key(self.current_item()))
        self.g.reject(self.current_item())
        self.counts["skipped"] += 1
        self._advance()

    def previous(self):
        if self.g is None:
            return
        if self.i > 0:
            self.i -= 1
            self.show_item()
        else:
            self.g.move(-1)
            self._load_sentence()
        if self.app.voice_on():
            self.app.say(spoken(self.current_item()))

    def next_sentence(self):
        if self.g is None:
            return self.start()
        if self.w.busy():
            return
        if self.g.at_end():
            self.app.say("That was the last sentence. Say finish and save.") if self.app.voice_on() else None
            QMessageBox.information(self, "Tobofry", "That was the last sentence. Press 'Finish and save'.") \
                if not self.app.voice_on() else None
            return
        self.g.move(1)
        self._load_sentence()
        if self.app.voice_on():
            it = self.current_item()
            self.app.say(("Next sentence. " + spoken(it)) if it else "Next sentence. No word fixes here.")

    def previous_sentence(self):
        if self.g is None:
            return
        self.g.move(-1)
        self._load_sentence()

    def edit_open(self):
        if self.g is None:
            return
        it = self.current_item()
        cur = self.g.current()
        start = (it.get("proposal") if it and it.get("proposal") is not None else
                 (it["original"] if it else cur["text"].strip()))
        self.editor.setPlainText(start)
        self.editor.show()
        self.editor.setFocus()
        self.b_accept.setText("Save my wording  (Enter)")
        self.b_accept.setEnabled(True)

    def edit_with(self, text):
        """Your own wording (typed or spoken) for the current suggestion, or for the whole sentence."""
        if self.g is None or not text.strip():
            return False
        it = self.current_item()
        if it is None or (it["level"] == "word" and it.get("proposal") is None
                          and len(it["original"]) >= 0.8 * len(self.g.current()["text"])):
            before = self.g.current()["slot"].text
            ok = self.g.edit_sentence(text.strip())
            if ok:
                self.history.append((self.g.current()["slot"], before, None))
                self.counts["accepted"] += 1
            self._load_sentence()
            if self.app.voice_on():
                self.app.say("Changed. " + (spoken(self.current_item()) if self.current_item() else ""))
            return ok
        return self.accept(text.strip())

    def accept_all(self):
        if self.g is None:
            return
        easy = [x for x in self.items[self.i:] if x["kind"] == "word" and x.get("proposal") is not None]
        n = 0
        for x in sorted(easy, key=lambda x: -x["start"]):
            before = x["slot"].text
            if self.g.apply(x):
                self.history.append((x["slot"], before, x))
                n += 1
        self.counts["accepted"] += n
        for x in easy:
            self.done.add(self._key(x))
        self._refresh_rest(keep=self.i)
        self.app.say(f"Accepted {n} fixes.") if self.app.voice_on() else self.app.status(f"Accepted {n} fixes.")
        if self.current_item() is None and not self._sentence_level_done:
            self._fetch_sentence_level()
        self.show_item()

    def undo(self):
        if self.g is None or not self.history:
            self.app.say("Nothing to undo.") if self.app.voice_on() else None
            return
        slot, before, it = self.history.pop()
        self.g.tracker.set_text(slot, before, "manual", "Guided review", "undo")
        self.g.approved = max(0, self.g.approved - 1)
        self.counts["accepted"] = max(0, self.counts["accepted"] - 1)
        done = set(self.done)
        if it is not None:
            done.discard(self._key(it))           # the undone suggestion comes back
        self._load_sentence()
        self.done = done
        self.items = [x for x in self.items if self._key(x) not in done]
        self.app.say("Undone.") if self.app.voice_on() else self.app.status("Undone.")

    def alternatives(self, word=""):
        if self.g is None:
            return
        it = self.current_item()
        cur = self.g.current()
        if not word:
            if it and it["kind"] == "word":
                word = (it.get("proposal") or it["original"]).strip()
            else:
                from ..services import guided as GD
                ws = GD.word_spans(cur["text"], cur["start"])
                word = max(ws, key=lambda x: len(x[2]))[2] if ws else ""
        word = word.strip()
        if not word:
            return
        d = self.g.alternatives(word)
        alts = []
        for k in ("synonyms", "broader", "narrower"):
            alts += [x for x in (d.get(k) or []) if x.lower() != word.lower() and x not in alts]
        self.alts = [(word, self.g.same_form(word, a)) for a in alts[:8]]
        self.alts = list(dict.fromkeys(x for x in self.alts if x[1].lower() != word.lower()))
        self.alt_head.setText(f"Other words for \u2018{word}\u2019 - click one, or say \u201cuse number 2\u201d:")
        self.alt_head.show()
        self.alt_list.clear()
        for n, (_, a) in enumerate(self.alts, 1):
            self.alt_list.addItem(f"{n}. {a}")
        meaning = next((s["definition"] for s in d.get("senses") or []), "")
        if not self.alts:
            self.alt_list.addItem(f"No other words found for '{word}'.")
        self.alt_list.show()
        if self.app.voice_on():
            said = (f"Other words for {word}: " + ", ".join(f"{n}, {a}" for n, (_, a) in enumerate(self.alts[:5], 1)) +
                    ". Say use, and the number.") if self.alts else f"I found no other words for {word}."
            self.app.say(said)
        return meaning

    def choose(self, n):
        if self.g is None or not self.alts:
            self.app.say("Ask for other words first.") if self.app.voice_on() else None
            return False
        if n == -1:
            n = len(self.alts)
        if not 1 <= n <= len(self.alts):
            return False
        word, new = self.alts[n - 1]
        cur = self.g.current()
        m = re.search(r"\b" + re.escape(word) + r"\b", cur["para_text"][cur["start"]:cur["end"]], re.I)
        it = self.current_item()
        if it and it["kind"] == "word" and (it.get("proposal") or "").strip().lower() == word.lower():
            return self.accept(new)                  # an alternative to the suggested word
        if not m:
            self.app.say(f"I can't find {word} in this sentence.") if self.app.voice_on() else None
            return False
        a = cur["start"] + m.start()
        x = self.g.word_choice_item(a, a + len(word), new)
        before = x["slot"].text
        if self.g.apply(x):
            self.history.append((x["slot"], before, x))
            self.counts["accepted"] += 1
        self.alts = []
        self._refresh_rest(keep=self.i)          # the list is rebuilt from the current position
        self.show_item()
        self.app.say(f"Changed to {new}.") if self.app.voice_on() else None
        return True

    def clarity(self):
        if self.g is None:
            return self.start()
        self._fetch_sentence_level(force_clarity=True) or self.app.status("Still checking - please wait.")

    def research(self):
        if self.g is None:
            return self.start()
        if self._run_extra(self.g.research_items):
            self.app.say("Searching recent studies on this sentence.") if self.app.voice_on() else None

    def _run_extra(self, fn):
        if self.w.busy():
            self.app.status("Still checking - please wait.")
            return False
        self.loading_sentence = True
        self.show_item()
        self.w.start(fn)
        return True

    def next_study(self):
        nxt = next((k for k in range(self.i + 1, len(self.items)) if self.items[k]["kind"] == "discovery"), None)
        if nxt is None:
            self.app.say("No more studies for this sentence.") if self.app.voice_on() else None
            return
        self.i = nxt
        self.show_item()
        self.app.say(spoken(self.current_item())) if self.app.voice_on() else None

    def read(self, what=""):
        if self.g is None:
            return self.app.say("Say start review to begin.")
        cur = self.g.current()
        it = self.current_item()
        if what in ("sentence", "paragraph"):
            return self.app.say(cur["text"] if what == "sentence" else cur["para_text"])
        if what in ("abstract", "findings", "results", "study", "summary"):
            r = next((x["refs"][0] for x in [it] + self.items if x and x.get("refs")), None)
            if not r:
                return self.app.say("There is no study here yet. Say any new findings.")
            from ..services.workflow import _key_finding
            ab = r.get("abstract") or ""
            text = (_key_finding(ab) if what in ("findings", "results") else ab) or "No abstract is available."
            return self.app.say(f"{r.get('title', '')}, {r.get('year', '')}. {text[:900]}")
        if what in ("reason", "why"):
            return self.app.say(it["reason"] if it else "There is no suggestion right now.")
        if what == "word" and it:
            return self.app.say(it["original"])
        return self.app.say(spoken(it))

    def finish(self):
        if self.g is None:
            QMessageBox.information(self, "Tobofry", "Start the review first.")
            return
        if not self.g.approved:
            self.app.say("Nothing was accepted, so there is nothing to save.") if self.app.voice_on() else \
                QMessageBox.information(self, "Tobofry", "Nothing was accepted yet - there is nothing to save.")
            return
        out = self.g.finish()
        st = json.loads((Path(out) / "workflow.json").read_text(encoding="utf-8"))
        self.app.db.audit("review one by one", {"folder": str(out), "approved": self.g.approved},
                          self.app.current_pid, "Document")
        self.g = None
        self.app.refresh_all()
        dp = self.app.pages["document"]
        self.app.goto("document")
        dp.load(st["tracked"], view="colour")
        dp.pane.setCurrentIndex(1)
        self.app.say("Saved. Your changes are in the document view as tracked changes.") if self.app.voice_on() else \
            self.app.status("Saved. Check the tracked changes and click 'Approve final' when ready.")

    # ------------------------------------------------------------------ voice
    def _voice_mode(self, on):
        va = getattr(self.app, "voice", None)
        if va is not None:
            va.review_mode = bool(on)
            if on and va.state == "sleeping":
                va._set("attentive", "Listening for review commands...")

    def mic_state(self, st, msg=""):
        on = st not in ("off", "error")
        self.mic.setObjectName("micOn" if on else "mic")
        self.mic.setText({"off": "Voice: off", "error": "Voice: problem", "sleeping": "Voice: say the wake word",
                          "attentive": "Listening...", "typed": "Voice: on"}.get(st, "Voice: on"))
        self.mic.setStyleSheet("/* */")
        if msg and st == "error":
            self.heard.setText(msg)

    def show_heard(self, text):
        self.heard.setText(f"\u201c{text}\u201d")

    def voice(self, intent):
        """Voice command for this screen. Returns True when handled."""
        a = intent.action
        if a == "start" or (self.g is None and a in ("accept", "next")):
            self.start()
            if self.g is not None:
                self.app.say("Starting. " + spoken(self.current_item()) if self.current_item() else
                             "Starting. No word fixes in the first sentence.")
            return True
        if self.g is None:
            return False
        if a == "accept":
            self.accept()
        elif a == "reject":
            self.reject()
            if self.current_item() is None and not self.loading_sentence:
                pass
        elif a == "next":
            if self.current_item() is None:
                self.next_sentence()
            else:
                self.reject()
        elif a == "previous":
            self.previous()
        elif a == "next_sentence":
            self.next_sentence()
        elif a == "previous_sentence":
            self.previous_sentence()
        elif a == "edit":
            self.edit_with(intent.text)
        elif a == "edit_open":
            self.edit_open()
            self.app.say("Say change it to, and your words, or type them and press Enter.")
        elif a == "accept_all":
            self.accept_all()
        elif a == "undo":
            self.undo()
        elif a == "alternatives":
            self.alternatives(intent.text)
        elif a == "choose":
            self.choose(intent.number)
        elif a == "read":
            self.read(intent.text)
        elif a == "clarity":
            self.clarity()
            self.app.say("Writing a clearer version.")
        elif a == "research":
            self.research()
        elif a == "next_study":
            self.next_study()
        elif a == "finish":
            self.finish()
        else:
            return False
        return True

    def context(self):
        cur = self.g.current() if self.g else None
        it = self.current_item()
        return {"screen": "Review one by one", "sentence": cur["text"] if cur else "",
                "suggestion": spoken(it) if it else ""}

