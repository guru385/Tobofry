"""Guided review: the document is read from the start, one sentence at a time.

For each sentence:
  1. word level   - spelling, grammar, punctuation, word choice, style (Tobofry's rules + LanguageTool), and
                    alternatives / synonyms / antonyms for any word you click (offline dictionary);
  2. sentence level - clarity rewrite (AI, or offline rules), recent research on the statement (what new studies
                    found, whether the statement is outdated or unsupported), an updated statement and an optional
                    added sentence about the new findings, both with real new citations.
Every suggestion can be approved (applied at once), edited first, or rejected. Approved new citations are inserted in
the manuscript's own citation style and added to the reference list (renumbered) when you finish. Nothing is lost:
the result is a tracked-changes version, coloured by type, that you approve at the end.
"""
from __future__ import annotations

import html
import itertools
import re
from pathlib import Path

from . import http, refman
from . import language as L
from .tracker import TYPES, lang_type
from .workflow import CITE_RX, NUM_RX, Workflow, _same_facts, _tidy, default_options

_ids = itertools.count(1)
STOP = set("the a an and or of to in on at for by with from as is are was were be been being this that these those it "
           "its their there here which who whom whose than then also not no but if so such into onto over under we our "
           "they them he she his her has have had do does did can could may might will would shall should".split())


class GuidedReview:
    def __init__(self, src_docx, work_dir, cfg=None, client=None, db=None, project_id=None, log=None,
                 years_back=5):
        self.cfg = dict(cfg or {})
        self.client = client
        self.log = log or (lambda m: None)
        self.years = years_back
        opts = default_options()
        opts["verify_refs"] = False
        self.wf = Workflow(src_docx, work_dir, self.cfg, client=client, options=opts, db=db, project_id=project_id,
                           events=lambda ev: ev.get("kind") == "log" and self.log(ev["message"]))
        self.wf.prepare()
        self.tracker = self.wf.tracker
        self.k, self.si = 0, 0              # paragraph (position among body paragraphs), sentence number
        self._para_cache = {}
        self.approved = 0
        self.rejected = 0
        self.units = []
        self._refresh_units()

    # ------------------------------------------------------------------ position
    def _refresh_units(self):
        self.units = [s for _, s in self.wf._body_slots()]

    def _sents(self, slot):
        t = slot.text
        return [(a, b) for a, b in L.sentences(t) if len(t[a:b].split()) >= 3] or ([(0, len(t))] if t.strip() else [])

    def current(self):
        self._refresh_units()
        if not self.units:
            return None
        self.k = max(0, min(self.k, len(self.units) - 1))
        slot = self.units[self.k]
        ss = self._sents(slot)
        if not ss:
            return None
        self.si = max(0, min(self.si, len(ss) - 1))
        a, b = ss[self.si]
        done = sum(len(self._sents(u)) for u in self.units[:self.k]) + self.si + 1
        total = sum(len(self._sents(u)) for u in self.units)
        return {"slot": slot, "start": a, "end": b, "text": slot.text[a:b], "para_text": slot.text,
                "paragraph": self.tracker.number(slot), "index": done, "total": total}

    def move(self, step=1):
        cur = self.current()
        if cur is None:
            return None
        n = len(self._sents(cur["slot"]))
        self.si += step
        while self.si >= n and self.k < len(self.units) - 1:
            self.si -= n
            self.k += 1
            n = len(self._sents(self.units[self.k]))
        while self.si < 0 and self.k > 0:
            self.k -= 1
            self.si += len(self._sents(self.units[self.k]))
        self.si = max(0, min(self.si, n - 1)) if self.k == len(self.units) - 1 or self.si < 0 else self.si
        return self.current()

    def restart(self):
        self.k, self.si = 0, 0
        return self.current()

    def at_end(self):
        cur = self.current()
        return cur is None or (self.k == len(self.units) - 1 and self.si >= len(self._sents(cur["slot"])) - 1)

    # ------------------------------------------------------------------ word level
    def _issues(self, slot):
        t = slot.text
        key = (id(slot), t)
        if key not in self._para_cache:
            self._para_cache = {k: v for k, v in self._para_cache.items() if k[0] != id(slot)}
            self._para_cache[key] = L.full_check([t], self.cfg.get("user_dictionary", []),
                                                 {"UK": "UK", "US": "US"}.get(self.cfg.get("lang_variety", ""), "auto"),
                                                 self.cfg.get("use_languagetool", True), log=self.log)
        return self._para_cache[key]

    def word_items(self):
        cur = self.current()
        if cur is None:
            return []
        t, a, b = cur["para_text"], cur["start"], cur["end"]
        out = []
        for i in self._issues(cur["slot"]):
            if i.start < a or i.end > b:
                continue
            frag = t[i.start:i.end]
            rep = i.replacements[0] if i.replacements else None
            out.append({"id": next(_ids), "level": "word", "kind": "word", "category": i.category,
                        "type": lang_type(i.category), "start": i.start, "end": i.end, "original": frag,
                        "proposal": rep, "alternatives": i.replacements[:6], "reason": i.message,
                        "slot": cur["slot"], "editable": True})
        return out

    def all_word_items(self):
        """Every word-level suggestion in the whole document (for the checklist view)."""
        self._refresh_units()
        out = []
        for slot in self.units:
            t = slot.text
            for i in self._issues(slot):
                rep = i.replacements[0] if i.replacements else None
                out.append({"id": next(_ids), "level": "word", "kind": "word", "category": i.category,
                            "type": lang_type(i.category), "start": i.start, "end": i.end,
                            "original": t[i.start:i.end], "proposal": rep, "alternatives": i.replacements[:6],
                            "reason": i.message, "slot": slot, "editable": True})
        return out

    def apply_many(self, items):
        """Applies several word fixes safely: per paragraph, from the end backwards. Returns how many were applied."""
        n = 0
        by_slot = {}
        for it in items:
            by_slot.setdefault(id(it["slot"]), []).append(it)
        for group in by_slot.values():
            for it in sorted(group, key=lambda x: -x["start"]):
                if self.apply(it):
                    n += 1
        return n

    def alternatives(self, word):
        """Synonyms, antonyms, broader and narrower terms and definitions for one word (offline WordNet)."""
        try:
            d = L.lookup(word)
        except Exception as e:  # noqa: BLE001
            return {"word": word, "error": str(e)}
        return d

    @staticmethod
    def same_form(word, alt):
        """Puts an alternative into the same form as the word it replaces: launched -> 'established', 'set up'."""
        irregular = {"set": "set", "put": "put", "cut": "cut", "make": "made", "take": "taken", "give": "given",
                     "find": "found", "get": "got", "go": "gone", "begin": "begun", "run": "run", "show": "shown",
                     "build": "built", "hold": "held", "keep": "kept", "lead": "led", "bring": "brought",
                     "think": "thought", "send": "sent", "spend": "spent", "lose": "lost", "leave": "left"}
        w = word.lower()
        parts = alt.split()
        head = parts[0]
        if w.endswith("ed") and not head.endswith("ed"):
            head = irregular.get(head, head + "d" if head.endswith("e") else
                                 (head[:-1] + "ied" if head.endswith("y") and head[-2:-1] not in "aeiou" else head + "ed"))
        elif w.endswith("ing") and not head.endswith("ing"):
            head = (head[:-1] if head.endswith("e") and not head.endswith("ee") else head) + "ing"
        elif w.endswith("s") and not w.endswith("ss") and not head.endswith("s") and len(parts) == 1:
            head = head + ("es" if head.endswith(("s", "x", "z", "ch", "sh")) else "s")
        return " ".join([head] + parts[1:])

    def word_choice_item(self, word_start, word_end, new_word):
        """A suggestion made from a word you clicked and an alternative you picked."""
        cur = self.current()
        orig = cur["para_text"][word_start:word_end]
        return {"id": next(_ids), "level": "word", "kind": "word", "category": "Word choice", "type": "style",
                "start": word_start, "end": word_end, "original": orig, "proposal": L._match_case(orig, new_word),
                "alternatives": [], "reason": f"Alternative for '{orig}' (your choice)", "slot": cur["slot"],
                "editable": True}

    # ------------------------------------------------------------------ sentence level
    def clarity_items(self):
        cur = self.current()
        if cur is None:
            return []
        sent = cur["text"].strip()
        out = []
        if self.client is not None:
            from ..core.providers import chat_json
            try:
                data = chat_json(self.client,
                                 "You are a meticulous academic editor. Improve the sentence for clarity, flow, concision, "
                                 "academic tone, tense and terminology. Keep the meaning and every number, unit, statistic "
                                 "and citation exactly. Do not add facts. JSON only.",
                                 f"Sentence: {sent}\nContext (paragraph): {cur['para_text'][:1500]}\n"
                                 'Return {"revised": "...", "changes": "what you changed and why, briefly", '
                                 '"type": "grammar|style"} - return the sentence unchanged if it is already good.',
                                 log=self.log) or {}
                rev = re.sub(r"\s+", " ", str(data.get("revised") or "")).strip()
                if rev and rev != sent and _same_facts(sent, rev):
                    out.append(self._sent_item("clarity", "grammar" if data.get("type") == "grammar" else "style",
                                               rev, "Clarity: " + (data.get("changes") or "clearer sentence")))
            except Exception as e:  # noqa: BLE001
                self.log(f"AI rewrite not available ({str(e).splitlines()[0]}); offline rules used.")
                self.wf._ai_check(e)
                self.client = self.wf.client
        if not out:
            alt = L.concise(L.polish(sent))
            if alt and alt != sent and _same_facts(sent, alt):
                out.append(self._sent_item("clarity", "style", alt, "Clarity (offline rules): shorter, plainer wording"))
        return out

    def research_items(self):
        """Recent literature on this sentence: updates, outdated warnings, new findings - each with real citations."""
        from . import evidence as EV
        cur = self.current()
        if cur is None:
            return []
        if http.OFFLINE and not (self.wf.db and self.wf.pid):
            return [self._info("Recent research needs the internet (or literature saved in this project).")]
        sent = cur["text"].strip()
        texts = self.tracker.texts()
        claims = [c for c in EV.find_claims(texts, max_claims=500, scope={self.tracker.texts().index(cur["para_text"])})
                  if c["text"].strip() == sent] if cur["para_text"] in texts else []
        claim = claims[0] if claims else {"para": 0, "start": 0, "end": len(sent), "text": sent, "section": "",
                                          "cited": bool(CITE_RX.search(sent)), "cited_years": [], "cited_numbers": []}
        cands = EV.search_candidates(claim, self.years, self.wf.db, self.wf.pid, log=self.log)
        if not cands:
            return [self._info("No recent studies were found for this sentence.")]
        sugg = []
        if self.client is not None:
            try:
                sugg = EV.ai_suggestions(self.client, claim, cands, log=self.log)
            except Exception as e:  # noqa: BLE001
                self.wf._ai_check(e)
                self.client = self.wf.client
        if not sugg:
            sugg = EV.rule_suggestions(claim, cands)
        out = []
        for g in sugg:
            label = {"outdated": "Outdated", "add_citation": "Needs a citation", "update": "Update with new evidence",
                     "contradicted": "Contradicted by newer work", "overstated": "Overstated",
                     "retracted": "Cites a retracted paper"}.get(g.action, g.action.replace("_", " ").title())
            item = self._sent_item("evidence", "citation" if g.refs else "content", g.revised or "",
                                   f"{g.severity} - {label}: {g.reason}")
            item["refs"] = g.refs
            item["sources"] = [_src(r) for r in (g.refs or cands[:2])]
            item["editable"] = True
            if not g.revised:
                item["proposal"] = None              # a warning: edit the sentence yourself or ignore
            out.append(item)
        # new discoveries: what recent studies found, with an optional sentence that cites them
        for rec in cands[:3]:
            finding = _finding(rec.get("abstract") or "")
            item = self._sent_item("discovery", "citation", None, "New study: " + (finding or rec.get("title", "")))
            item["refs"] = [rec]
            item["sources"] = [_src(rec)]
            item["proposal"] = self._discovery_sentence(sent, rec)
            item["insert"] = True                    # added after the sentence, not replacing it
            out.append(item)
        return out

    def _discovery_sentence(self, sent, rec):
        if self.client is not None:
            from ..core.providers import chat_json
            try:
                data = chat_json(self.client, "You are a careful scientific writer. JSON only.",
                                 f"Manuscript sentence: {sent}\nNew study: {rec.get('title')} ({rec.get('year')}). "
                                 f"Abstract: {(rec.get('abstract') or '')[:1200]}\nWrite ONE sentence in your own words "
                                 "(no copied phrases) saying what this study found that is relevant to the manuscript "
                                 "sentence, ending with the marker [C1]. Use only numbers that are in the abstract. "
                                 'Return {"text": "..."}', log=self.log) or {}
                t = (data.get("text") or "").strip()
                allowed = set(NUM_RX.findall((rec.get("abstract") or "") + " " + str(rec.get("year", ""))))
                if t and "[C1]" in t and not [x for x in NUM_RX.findall(t.replace("[C1]", "")) if x not in allowed]:
                    return t
            except Exception as e:  # noqa: BLE001
                self.wf._ai_check(e)
                self.client = self.wf.client
        from . import evidence as EV
        who = EV.surname(rec).split()[0] if EV.surname(rec) else "A recent study"
        return f"{who} et al. ({rec.get('year') or 'n.d.'}) recently reported related findings [C1]."

    def _sent_item(self, kind, typ, proposal, reason):
        cur = self.current()
        return {"id": next(_ids), "level": "sentence", "kind": kind, "type": typ, "start": cur["start"],
                "end": cur["end"], "original": cur["text"], "proposal": proposal, "reason": reason,
                "slot": cur["slot"], "refs": [], "sources": [], "editable": True}

    def _info(self, msg):
        it = self._sent_item("info", "content", None, msg)
        it["editable"] = False
        return it

    # ------------------------------------------------------------------ decisions
    def apply(self, item, text=None):
        """Approve a suggestion (optionally with your own wording). Returns True if the text changed."""
        slot = item["slot"]
        t = slot.text
        new_piece = text if text is not None else item.get("proposal")
        if new_piece is None:
            return False
        if item["original"] and t[item["start"]:item["end"]] != item["original"]:
            # the paragraph changed since the suggestion was made: find the original again
            # the paragraph changed since the suggestion was made: use the same text nearest to where it was
            hits = [m.start() for m in re.finditer(re.escape(item["original"]), t)]
            if not hits:
                return False
            j = min(hits, key=lambda h: abs(h - item["start"]))
            item["start"], item["end"] = j, j + len(item["original"])
        if item.get("refs") or "[C" in new_piece:
            new_piece = self._resolve_citations(new_piece, item.get("refs") or [])
        if item.get("insert"):
            end = item["end"]
            new = t[:end].rstrip() + " " + new_piece.strip() + t[end:]
        elif item["level"] == "sentence" or item["kind"] == "manual":
            trail = t[item["start"]:item["end"]][len(t[item["start"]:item["end"]].rstrip()):]
            new = t[:item["start"]] + new_piece.strip() + trail + t[item["end"]:]
        else:
            new = t[:item["start"]] + new_piece + t[item["end"]:]
        new = _tidy(t, new)
        label = "manual" if text is not None and text != item.get("proposal") else item["type"]
        changed = self.tracker.set_text(slot, new, label, "Guided review", item.get("reason", ""))
        if changed:
            if item.get("refs"):
                self.tracker.relabel(slot, CITE_RX, label, "citation")
            self.approved += 1
        return changed

    def edit_sentence(self, new_text):
        cur = self.current()
        it = {"id": next(_ids), "level": "sentence", "kind": "manual", "type": "manual", "start": cur["start"],
              "end": cur["end"], "original": cur["text"], "proposal": new_text, "reason": "Your edit",
              "slot": cur["slot"]}
        return self.apply(it, new_text)

    def reject(self, item):
        self.rejected += 1

    def _resolve_citations(self, text, refs):
        for i, rec in enumerate(refs, 1):
            text = text.replace(f"[C{i}]", " " + self.wf._cite(rec))
        return re.sub(r"\s+([.,;:])", r"\1", re.sub(r" {2,}", " ", text)).strip()

    # ------------------------------------------------------------------ view and finish
    def html(self):
        """The document with approved changes coloured and the current sentence highlighted."""
        cur = self.current()
        parts = []
        for s in self.tracker.slots:
            pos, segs = 0, []
            for it in s.items:
                txt = html.escape(it.text)
                in_cur = cur is not None and s is cur["slot"] and it.kind != "del" and \
                    cur["start"] <= pos < cur["end"]
                if it.kind == "del":
                    name, col, bg = TYPES.get(it.label or "content", TYPES["content"])
                    segs.append(f"<span style='color:#{col};background:#{bg};text-decoration:line-through'>{txt}</span>")
                    continue
                style = ""
                if it.kind == "ins":
                    name, col, bg = TYPES.get(it.label or "content", TYPES["content"])
                    style = f"color:#{col};background:#{bg};"
                if in_cur:
                    style += "border-bottom:2px solid #f9a825;" + ("" if it.kind == "ins" else "background:#fff3c4;")
                segs.append(f"<span style='{style}'>{txt}</span>" if style else txt)
                pos += len(it.text)
            anchor = "<a name='cur'></a>" if cur is not None and s is cur["slot"] else ""
            body = "".join(segs) or "&nbsp;"
            if s.deleted:
                body = f"<span style='text-decoration:line-through;color:#8d6e63'>{body}</span>"
            parts.append(f"{anchor}<p style='margin:0 0 10px;line-height:160%'>{body}</p>")
        return ("<table width='100%' cellspacing='0' cellpadding='0' style='background:#e9edf2'><tr><td align='center' "
                "style='padding:24px 0'><table width='700' cellspacing='0' cellpadding='56' style='background:#ffffff'>"
                "<tr><td style=\"font-family:'Cambria','Georgia',serif;font-size:12pt;color:#111827\">"
                + "".join(parts) + "</td></tr></table></td></tr></table>")

    def finish(self):
        """References renumbered with the new citations; tracked, colour-coded and clean files written."""
        self.wf.opt["steps"]["references"] = {"on": True, "mode": "auto"}
        try:
            self.wf.step_references()
        except Exception as e:  # noqa: BLE001
            self.log(f"References were not updated ({e}).")
        self.wf.finish()
        return self.wf.out


def _src(r):
    return f"{r.get('title', '')} ({r.get('year', '')}), {r.get('journal', '')}" + (f" doi:{r['doi']}" if r.get("doi") else "")


def _finding(abstract):
    from .workflow import _key_finding
    f = _key_finding(abstract)
    return (f[:260] + "…") if len(f) > 260 else f


def word_spans(sentence_text, offset):
    """Clickable words of a sentence: (start, end, word) in paragraph offsets (skips small words and numbers)."""
    out = []
    for m in re.finditer(r"[A-Za-z][A-Za-z\-']{2,}", sentence_text):
        if m.group(0).lower() in STOP:
            continue
        out.append((offset + m.start(), offset + m.end(), m.group(0)))
    return out
