"""One-step revision workflow.

Every step works on the clean result of the step before it:

  1. Word level        spelling, grammar, punctuation, word choice, terminology (offline)
  2. Sentence level    restructuring, clarity, flow, formatting of each sentence (AI, or offline rules)
  3. Paragraph/content verified scientific revision with safety checks (AI)
  4. Literature update recent studies for key statements: short summary of their findings, revised statements and
                       suggested additions citing them
  5. Reporting guideline  PRISMA 2020 / CONSORT / STROBE / CARE / ARRIVE / STARD / SPIRIT / proposal or thesis
                       completeness, chosen from the document type; for systematic reviews the PRISMA numbers, flow
                       diagram and a draft 'Study selection' paragraph
  6. References        match every citation, renumber or change style, drop deleted/uncited, add new, export
  7. Integrity         statistics recomputation and GRIM test (report only)

Each step can run Auto (changes applied) or Manual (changes wait for your approval). At the end: a clean final
version, a colour-coded copy (each type of change its own colour), a tracked-changes copy, a change log, reference
exports and reports. The final version waits for your approval before anything else (journal formatting) happens.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
import threading
from pathlib import Path

from . import guidelines as G
from . import http
from . import refman
from .tracker import TYPES, ChangeTracker, lang_type

STEPS = [
    ("word", "Word level: spelling, grammar, word choice, terms", "auto"),
    ("sentence", "Sentence level: restructuring, clarity and flow", "auto"),
    ("content", "Paragraph and content: verified scientific revision (AI)", "auto"),
    ("literature", "Literature update: recent studies, summaries, suggested additions", "manual"),
    ("guideline", "Reporting guideline / PRISMA / completeness", "manual"),
    ("references", "References: match, renumber or re-style, remove deleted, export", "auto"),
    ("integrity", "Integrity checks: statistics and GRIM (report only)", "auto"),
]
STEP_NAMES = {k: n for k, n, _ in STEPS}
DEFAULT_LANG_AUTO = ["Spelling", "Grammar", "Punctuation", "Word choice", "Numbers & units", "Consistency",
                     "Conciseness"]
CITE_RX = re.compile(r"\[\d{1,4}(?:\s*[-–—,;]\s*\d{1,4})*\]|\([A-Z][A-Za-z'’\-]+(?: et al\.?| and [A-Z]\w+| & [A-Z]\w+)?,"
                     r" (?:19|20)\d{2}[a-z]?(?:; [^()]{3,80})?\)")
NUM_RX = re.compile(r"\d+(?:[.,]\d+)?")
SKIP_HEAD = re.compile(r"^\s*(abstract|keywords?|introduction|background|methods?|materials and methods|results?|"
                       r"discussion|conclusions?|references|acknowledg\w*|funding|figure|table|fig\.)\b", re.I)


class Cancelled(Exception):
    pass


def default_options():
    return {"doc_type": "auto", "steps": {k: {"on": True, "mode": m} for k, _, m in STEPS},
            "lang_auto": list(DEFAULT_LANG_AUTO), "target_style": None, "years_back": 5, "max_claims": 25,
            "show_deleted": True, "keep_uncited": False, "delete_refs": [], "verify_refs": True,
            "export_formats": None}


class Workflow:
    def __init__(self, input_path, out_root, cfg, client=None, options=None, events=None, ask=None, cancel=None,
                 db=None, project_id=None, prompt=""):
        self.input = Path(input_path)
        self.out_root = Path(out_root)
        self.cfg = cfg or {}
        self.client = client
        self.opt = default_options()
        self.opt.update(options or {})
        self.events = events or (lambda ev: None)
        self.ask = ask                      # ask(step, proposals) -> accepted proposals (manual mode)
        self.cancel = cancel or threading.Event()
        self.db, self.pid = db, project_id
        self.prompt = prompt
        self.new_refs: list[dict] = []      # added during revision: {"number", "rec", "text"}
        self.reports: dict = {}
        self.step_files: list = []
        self.doc_type = None

    # ------------------------------------------------------------------ plumbing
    def emit(self, kind, **kw):
        kw["kind"] = kind
        kw["time"] = _dt.datetime.now().strftime("%H:%M:%S")
        try:
            self.events(kw)
        except Exception:  # noqa: BLE001
            pass

    def log(self, msg):
        self.emit("log", message=str(msg))

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def mode(self, step):
        return self.opt["steps"].get(step, {}).get("mode", "auto")

    def on(self, step):
        return self.opt["steps"].get(step, {}).get("on", True)

    def _decide(self, step, proposals):
        """Auto: everything. Manual: ask the user (the window shows each change; you approve, edit or reject)."""
        if not proposals:
            return []
        if self.mode(step) == "manual" and self.ask is not None:
            self.emit("waiting", step=step, count=len(proposals))
            got = self.ask(step, proposals)
            self.check()
            return got or []
        return proposals

    def _apply(self, step, proposals):
        n = 0
        for p in proposals:
            slot = p["slot"]
            if p["action"] == "replace":
                if self.tracker.set_text(slot, p["after"], p["type"], STEP_NAMES[step], p.get("reason", "")):
                    n += 1
                    if p.get("relabel"):
                        self.tracker.relabel(slot, p["relabel"][0], p["type"], p["relabel"][1])
            elif p["action"] == "insert_after":
                self.tracker.insert_after(slot, p["after"], p["type"], STEP_NAMES[step], p.get("reason", ""))
                n += 1
            elif p["action"] == "delete":
                self.tracker.delete(slot, p["type"], STEP_NAMES[step], p.get("reason", ""))
                n += 1
        return n

    def _snapshot(self, name):
        p = self.out / name
        self.tracker.write_docx(self.base_docx, p, "clean")
        self.step_files.append(p)
        return p

    def _body_slots(self):
        """Live paragraphs that are ordinary body text (not headings, captions, the reference list)."""
        texts = self.tracker.texts()
        head, _ = refman.find_reference_list(texts)
        end = head if head is not None else len(texts)
        out = []
        for k, s in enumerate(self.tracker.live()[:end]):
            t = s.text.strip()
            if len(t) < 40 or (len(t) < 90 and SKIP_HEAD.match(t)) or re.match(r"^\s*(fig(ure)?\.?|table)\s*\d", t, re.I):
                continue
            if s.orig_idx is not None and s.orig_idx in self.field_paras:
                continue
            out.append((k, s))
        return out

    def _next_number(self):
        nums = [r["number"] for r in self.new_refs if r.get("number")]
        texts = self.tracker.texts()
        _, idxs = refman.find_reference_list(texts)
        for i in idxs:
            m = refman.NUM_PREFIX.match(texts[i])
            if m:
                nums.append(int(m.group(1) or m.group(2)))
        nums.append(len(idxs))
        return max(nums or [0]) + 1

    def _cite(self, rec):
        """In-text citation for a new record, in the manuscript's current style; registers the reference."""
        doi = (rec.get("doi") or "").lower()
        for r in self.new_refs:
            if doi and (r["rec"].get("doi") or "").lower() == doi:
                n = r.get("number")
                break
        else:
            n = self._next_number() if self.cite_style == "numeric" else None
            self.new_refs.append({"number": n, "rec": rec, "text": ""})
        if self.cite_style == "numeric":
            return f"[{n}]"
        from . import evidence as EV
        return f"({EV.surname(rec)}, {rec.get('year') or 'n.d.'})"

    # ------------------------------------------------------------------ main
    def prepare(self):
        """Set up the working copy and the change tracker (also used by the guided review)."""
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = re.sub(r"[^A-Za-z0-9 _.-]", "_", self.input.stem)[:60]
        self.out = self.out_root / f"{safe}_workflow_{stamp}"
        self.out.mkdir(parents=True, exist_ok=True)
        self.emit("start", folder=str(self.out))
        # the original (converted to Word if needed) is the base of every output
        self.base_docx = self.out / f"00_original_{safe}.docx"
        if self.input.suffix.lower() == ".docx":
            shutil.copy2(self.input, self.base_docx)
        else:
            from ..core.extract import manuscript_to_docx, read_manuscript
            manuscript_to_docx(read_manuscript(self.input), self.base_docx)
        from docx import Document
        from docx.oxml.ns import qn
        doc = Document(str(self.base_docx))
        paras = [p.text for p in doc.paragraphs]
        self.field_paras = {i for i, p in enumerate(doc.paragraphs)
                            if p._p.findall(".//" + qn("w:fldChar")) or p._p.findall(".//" + qn("w:fldSimple"))
                            or p._p.findall(".//" + qn("w:drawing"))}
        self.tracker = ChangeTracker(paras, on_change=lambda ev: self.emit("change", **ev))
        self.cite_style = refman.body_style(paras)
        dt = self.opt.get("doc_type") or "auto"
        if dt == "auto":
            dt, why = G.detect_type(paras)
            self.log(f"Document type: {G.DOC_TYPES[dt]} ({why}). You can change it in the workflow settings.")
        self.doc_type = dt
        self.guideline = G.guideline_for(dt, paras)
        self.emit("doctype", doc_type=dt, name=G.DOC_TYPES[dt], guideline=self.guideline)
        self.log(f"{len(paras)} paragraphs; citation style in the text: {self.cite_style}; checklist: {self.guideline}.")

        return self

    def run(self) -> Path:
        self.prepare()
        dt = self.doc_type
        order = [k for k, _, _ in STEPS]
        for k, step in enumerate(order, 1):
            self.check()
            if not self.on(step) or (step == "guideline" and dt == "other" and False):
                self.emit("step", step=step, name=STEP_NAMES[step], status="skipped")
                continue
            self.emit("step", step=step, name=STEP_NAMES[step], status="running", mode=self.mode(step))
            self.emit("progress", fraction=(k - 1) / (len(order) + 1), message=STEP_NAMES[step])
            try:
                n = getattr(self, "step_" + step)()
                self.emit("step", step=step, name=STEP_NAMES[step], status="done", changes=n or 0)
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001 - one failed step must not lose the others
                self._ai_check(e)
                self.log(f"{STEP_NAMES[step]}: stopped with an error ({e}). The other steps continue.")
                self.emit("step", step=step, name=STEP_NAMES[step], status="failed", error=str(e))
            if step in ("word", "sentence", "content", "literature", "guideline", "references") and \
                    len(self.tracker.log) != getattr(self, "_logged", -1):
                self._snapshot(f"{k:02d}_after_{step}_clean.docx")
                self._logged = len(self.tracker.log)
        self.emit("progress", fraction=0.95, message="Writing the final files")
        self.finish()
        self.emit("progress", fraction=1.0, message="Done - waiting for your approval")
        self.emit("finished", folder=str(self.out))
        return self.out

    def _ai_check(self, e):
        """After a 'no credit' or 'daily allowance used up' refusal, the rest runs without AI (offline rules)."""
        from ..core.providers import RateLimited
        if isinstance(e, RateLimited) and e.kind in ("no_credit", "daily") and self.client is not None:
            self.client = None
            self.ai_note = str(e)
            self.log("AI limit reached - the remaining steps run without AI (offline rules), nothing done so far is "
                     "lost. " + str(e).split("\n")[0])
            self.emit("ai_limit", message=str(e))

    # ------------------------------------------------------------------ 1. word level
    def step_word(self):
        from . import language as L
        auto = set(self.opt.get("lang_auto") or DEFAULT_LANG_AUTO)
        user_words = set(self.cfg.get("user_dictionary", []))
        variety = {"UK": "UK", "US": "US"}.get(self.cfg.get("lang_variety", ""), "auto")
        total = 0
        for rnd in (1, 2):                                   # second pass catches what the first fixes uncover
            self.check()
            body = self._body_slots()
            texts = [s.text for _, s in body]
            issues = L.full_check(texts, user_words, variety, self.cfg.get("use_languagetool", True), log=self.log)
            by = {}
            for it in issues:
                if not it.replacements:
                    continue
                if self.mode("word") == "auto" and it.category not in auto:
                    continue
                by.setdefault(it.para, []).append(it)
            props = []
            for pi, its in by.items():
                slot = body[pi][1]
                t0 = slot.text
                # choose non-overlapping fixes on the ORIGINAL text first (longest/most important wins)
                chosen = []
                for it in sorted(its, key=lambda i: (i.start, -(i.end - i.start))):
                    rep = it.replacements[0]
                    frag = t0[it.start:it.end]
                    if NUM_RX.findall(frag) != NUM_RX.findall(rep):
                        continue                         # never change numbers
                    if chosen and it.start < chosen[-1].end:
                        continue                         # overlaps an earlier fix: skip (no stacked edits)
                    chosen.append(it)
                # then apply them type by type, shifting positions by what earlier types changed
                applied = []                             # (orig_start, orig_end, delta)
                cur = t0
                for typ in ("spelling", "grammar", "style"):
                    group = [i for i in chosen if lang_type(i.category) == typ]
                    if not group:
                        continue
                    new = cur
                    for it in sorted(group, key=lambda i: -i.start):
                        shift = sum(d for (a, b, d) in applied if b <= it.start)
                        a, b = it.start + shift, it.end + shift
                        new = new[:a] + it.replacements[0] + new[b:]
                    for it in group:
                        applied.append((it.start, it.end, len(it.replacements[0]) - (it.end - it.start)))
                    new = _tidy(cur, new)
                    if new != cur:
                        reasons = "; ".join(sorted({f"{i.category}: {i.message}" for i in group}))[:400]
                        alts = {t0[i.start:i.end]: i.replacements[:4] for i in group}
                        props.append({"step": "word", "type": typ, "slot": slot, "action": "replace", "before": cur,
                                      "after": new, "reason": reasons, "alternatives": alts})
                        cur = new
            got = self._decide("word", props)
            n = self._apply("word", got)
            total += n
            self.log(f"Word level, pass {rnd}: {n} paragraph changes.")
            if not n or self.mode("word") == "manual":
                break
        return total

    # ------------------------------------------------------------------ 2. sentence level
    def step_sentence(self):
        from . import language as L
        body = self._body_slots()
        props = []
        if self.client is not None:
            props = self._sentence_ai(body)
        else:
            self.log("No AI connected: sentence restructuring uses the built-in offline rules (clause order, "
                     "wordiness, articles).")
            for _, slot in body:
                self.check()
                t = slot.text
                new = t
                for s, e in sorted(L.sentences(t), key=lambda x: -x[0]):
                    sent = t[s:e]
                    if len(sent.split()) < 8:
                        continue
                    alt = L.concise(L.polish(sent))
                    if alt and alt != sent and _same_facts(sent, alt):
                        new = new[:s] + alt + new[e:]
                if new != t:
                    props.append({"step": "sentence", "type": "style", "slot": slot, "action": "replace", "before": t,
                                  "after": new, "reason": "Sentence tightened (offline rules)"})
        return self._apply("sentence", self._decide("sentence", props))

    def _sentence_ai(self, body):
        from ..core.providers import chat_json
        from . import language as L
        system = ("You are a meticulous academic copy editor. Improve each sentence for clarity, flow, concision, "
                  "correct academic tone and consistent terminology. Restructure long or awkward sentences. Keep the "
                  "meaning, every number, unit, statistic, citation marker and technical term exactly as written. Do "
                  "not add facts. Reply with JSON only.")
        props = []
        chunk, size = [], 0
        groups = []
        for k, slot in body:
            chunk.append((k, slot))
            size += len(slot.text)
            if size > 5000:
                groups.append(chunk)
                chunk, size = [], 0
        if chunk:
            groups.append(chunk)
        for gi, grp in enumerate(groups, 1):
            self.check()
            self.log(f"Sentence level: part {gi}/{len(groups)}")
            sents = []
            for k, slot in grp:
                t = slot.text
                for s, e in L.sentences(t):
                    if len(t[s:e].split()) >= 6:
                        sents.append((slot, s, e, t[s:e]))
            if not sents:
                continue
            lines = "\n".join(f"S{i}: {x[3]}" for i, x in enumerate(sents))
            user = (f"Document type: {G.DOC_TYPES.get(self.doc_type, '')}.\nSENTENCES:\n{lines}\n\nReturn "
                    '{"edits":[{"id":"S0","revised":"...","type":"grammar|style|clarity|terminology|format",'
                    '"reason":"short"}]} - include only sentences that clearly improve.')
            try:
                data = chat_json(self.client, system, user, log=self.log) or {}
            except Exception as e:  # noqa: BLE001
                self._ai_check(e)
                self.log(f"Sentence level: AI part {gi} failed ({str(e).splitlines()[0]}); skipped.")
                if self.client is None:
                    break
                continue
            per_slot = {}
            for ed in data.get("edits", []) or []:
                try:
                    i = int(str(ed.get("id", "")).lstrip("S"))
                    slot, s, e, sent = sents[i]
                except Exception:  # noqa: BLE001
                    continue
                rev = re.sub(r"\s+", " ", str(ed.get("revised") or "")).strip()
                if not rev or rev == sent.strip() or not _same_facts(sent, rev):
                    continue
                typ = "grammar" if ed.get("type") == "grammar" else "style"
                per_slot.setdefault(id(slot), (slot, []))[1].append((s, e, rev, typ, ed.get("reason", "")))
            for slot, eds in per_slot.values():
                t = slot.text
                for typ in ("grammar", "style"):
                    sel = [x for x in eds if x[3] == typ]
                    if not sel:
                        continue
                    new = t
                    for s, e, rev, _, _ in sorted(sel, key=lambda x: -x[0]):
                        if new[s:e] == t[s:e]:
                            trail = t[s:e][len(t[s:e].rstrip()):]
                            new = new[:s] + rev + trail + new[e:]
                    if new != t:
                        props.append({"step": "sentence", "type": typ, "slot": slot, "action": "replace", "before": t,
                                      "after": new, "reason": "; ".join(x[4] for x in sel if x[4])[:400]})
                        # later offsets refer to the original; apply the second type on top in its own proposal
                        t = new
        return props

    # ------------------------------------------------------------------ 3. paragraph / content
    def step_content(self):
        if self.client is None:
            self.log("Paragraph and content revision needs an AI provider (Settings). Skipped - the other steps ran.")
            return 0
        from ..core.pipeline import Pipeline
        src = self._snapshot("_input_for_content.docx")
        cfg = dict(self.cfg)
        cfg["search_recent"] = cfg.get("search_recent", True) and not http.OFFLINE
        prompt = self.prompt
        if not prompt:
            from .. import config
            prompt = config.load_prompt()
        pl = Pipeline(self.client, prompt, cfg, log=self.log,
                      progress=lambda f, m="": self.emit("substep", message=m, fraction=f), cancel=self.cancel,
                      offline=http.OFFLINE)
        out = pl.run(src, self.out / "content_revision_reports")
        if getattr(pl, "ai_limit", None):
            from ..core.providers import RateLimited
            self._ai_check(RateLimited("daily" if "daily" in pl.ai_limit else "no_credit", pl.ai_limit))
        src.unlink(missing_ok=True)
        run = json.loads((out / "run.json").read_text(encoding="utf-8"))
        live = self.tracker.live()
        props = []
        new_nums = {}
        for r in run.get("new_refs", []):
            new_nums[r.get("number")] = r
        for k, new in (run.get("edits") or {}).items():
            k = int(k)
            if 0 <= k < len(live):
                why = next((c.get("reason") or c.get("issue") for c in run.get("changelog", [])
                            if c.get("para_idx") == k and c.get("status") == "Applied"), "")
                props.append({"step": "content", "type": "content", "slot": live[k], "action": "replace",
                              "before": live[k].text, "after": new, "reason": why or "Content revision",
                              "relabel": (CITE_RX, "citation")})
        got = self._decide("content", props)
        n = self._apply("content", got)
        # register new references that survived approval
        final_text = "\n".join(self.tracker.texts())
        for r in run.get("new_refs", []):
            num = r.get("number")
            cited = (f"[{num}]" in final_text or re.search(rf"\[[^\]]*\b{num}\b[^\]]*\]", final_text)) if num else True
            if cited:
                self.new_refs.append({"number": num, "rec": r.get("rec") or {}, "text": r.get("text", "")})
        self.reports["content"] = str(out)
        self.log(f"Content revision: {n} paragraphs revised; {len(self.new_refs)} new references; full reports in "
                 f"{out.name}.")
        return n

    # ------------------------------------------------------------------ 4. literature update
    def step_literature(self):
        from . import evidence as EV
        if http.OFFLINE and not (self.db and self.pid):
            self.log("Literature update needs the internet (or literature saved in the project). Skipped.")
            return 0
        texts = self.tracker.texts()
        live = self.tracker.live()
        claims = EV.find_claims(texts, max_claims=int(self.opt.get("max_claims") or 25))
        self.log(f"Literature update: {len(claims)} key statements selected.")
        found, props = [], []
        for k, c in enumerate(claims, 1):
            self.check()
            self.emit("substep", message=f"Searching recent literature {k}/{len(claims)}", fraction=k / max(1, len(claims)))
            cands = EV.search_candidates(c, int(self.opt.get("years_back") or 5), self.db, self.pid, log=self.log)
            if not cands:
                continue
            slot = live[c["para"]] if c["para"] < len(live) else None
            for rec in cands[:3]:
                found.append({"statement": c["text"], "section": c.get("section", ""), "title": rec.get("title", ""),
                              "year": rec.get("year", ""), "journal": rec.get("journal", ""),
                              "doi": rec.get("doi", ""), "finding": _key_finding(rec.get("abstract") or ""),
                              "authors": rec.get("authors", [])})
            if slot is None:
                continue
            sugg = []
            if self.client is not None:
                try:
                    sugg = EV.ai_suggestions(self.client, c, cands, log=self.log)
                except Exception as e:  # noqa: BLE001
                    self._ai_check(e)
                    self.log(f"AI judgement failed for statement {k} ({str(e).splitlines()[0]}); using rules.")
            if not sugg:
                sugg = EV.rule_suggestions(c, cands)
            for g in sugg:
                if not g.revised or not g.refs:
                    continue
                rev = g.revised
                for i, rec in enumerate(g.refs, 1):
                    rev = rev.replace(f"[C{i}]", " " + self._cite(rec))
                rev = re.sub(r"\s+([.,;:])", r"\1", re.sub(r" {2,}", " ", rev)).strip()
                t = slot.text
                if g.original in t and rev != g.original:
                    props.append({"step": "literature", "type": "citation" if g.action in ("add_citation", "update")
                                  else "content", "slot": slot, "action": "replace", "before": t,
                                  "after": t.replace(g.original, rev, 1), "severity": g.severity,
                                  "reason": f"{g.severity}: {g.reason}",
                                  "sources": [f"{r.get('title', '')} ({r.get('year', '')}) doi:{r.get('doi', '')}"
                                              for r in g.refs], "relabel": (CITE_RX, "citation")})
            # a short paragraph about new findings, written by the AI in its own words (never copied text)
            if self.client is not None and cands:
                para = self._new_evidence_paragraph(c, cands[:3])
                if para:
                    props.append({"step": "literature", "type": "citation", "slot": slot, "action": "insert_after",
                                  "before": "", "after": para, "severity": "Optional",
                                  "reason": "Suggested addition: recent studies on this point",
                                  "sources": [f"{r.get('title', '')} ({r.get('year', '')})" for r in cands[:3]]})
        self.reports["literature"] = found
        got = self._decide("literature", props)
        # drop references whose citation was rejected
        n = self._apply("literature", got)
        self._prune_new_refs()
        self.log(f"Literature update: {len(found)} recent records listed in the report; {n} changes applied.")
        return n

    def _new_evidence_paragraph(self, claim, cands):
        from ..core.providers import chat_json
        items = "\n".join(f"[C{i}] {r.get('title', '')} ({r.get('year', '')}), {r.get('journal', '')}. Abstract: "
                          f"{(r.get('abstract') or 'not available')[:900]}" for i, r in enumerate(cands, 1))
        user = (f"Manuscript statement ({claim.get('section', '')}): {claim['text']}\n\nRECENT RECORDS:\n{items}\n\n"
                "If these records add new, relevant information, write 2-3 sentences in your own words (no copied "
                "phrases) summarising what they found, cite them with [C1].. markers, and do not add any number that "
                "is not in their abstracts. If they add nothing new, return an empty text.\n"
                'Return {"text": "..."}')
        try:
            data = chat_json(self.client, "You are a careful scientific writer. JSON only.", user, log=self.log) or {}
        except Exception as e:  # noqa: BLE001
            self._ai_check(e)
            return ""
        t = (data.get("text") or "").strip()
        if not t or not re.search(r"\[C\d\]", t):
            return ""
        allowed = set(NUM_RX.findall(" ".join((r.get("abstract") or "") + " " + str(r.get("year", "")) for r in cands)))
        allowed |= {str(i) for i in range(1, 10)}
        if [x for x in NUM_RX.findall(re.sub(r"\[C\d\]", "", t)) if x not in allowed]:
            return ""
        for i, rec in enumerate(cands, 1):
            t = t.replace(f"[C{i}]", " " + self._cite(rec))
        return re.sub(r"\s+([.,;:])", r"\1", re.sub(r" {2,}", " ", t)).strip()

    def _prune_new_refs(self):
        text = "\n".join(self.tracker.texts())
        keep = []
        for r in self.new_refs:
            n = r.get("number")
            if n is None:
                from . import evidence as EV
                if EV.surname(r["rec"]).split()[0] in text:
                    keep.append(r)
            elif re.search(rf"\[[^\]]*(?<!\d){n}(?!\d)[^\]]*\]", text):
                keep.append(r)
        self.new_refs = keep

    # ------------------------------------------------------------------ 5. reporting guideline / PRISMA
    def step_guideline(self):
        texts = self.tracker.texts()
        rows = G.check(self.guideline, texts)
        rep = {"guideline": self.guideline, "doc_type": self.doc_type, "items": rows}
        self.log(f"{self.guideline}: {sum(r['found'] for r in rows)}/{len(rows)} items found in the text.")
        props = []
        if self.doc_type == "systematic":
            store_counts = None
            if self.db is not None and self.pid:
                try:
                    from ..store2 import Store2
                    store_counts = Store2(self.db).prisma_counts(self.pid)
                except Exception:  # noqa: BLE001
                    store_counts = None
            c = G.prisma_numbers(texts, store_counts)
            rep["prisma"] = c
            rep["prisma_problems"] = G.prisma_problems(c)
            if c and c.get("identified") is not None:
                try:
                    from . import meta
                    cc = {k: (c.get(k) if c.get(k) is not None else "?") for k in
                          ("identified", "duplicates", "screened", "excluded_ta", "sought", "not_retrieved",
                           "assessed", "included")}
                    cc["excluded_ft"] = c.get("excluded_ft") or {}
                    meta.prisma_diagram(cc, self.out / "PRISMA_2020_flow_diagram.png")
                    rep["prisma_figure"] = str(self.out / "PRISMA_2020_flow_diagram.png")
                except Exception as e:  # noqa: BLE001
                    self.log(f"PRISMA diagram failed: {e}")
            para = G.prisma_paragraph(c or {})
            rep["prisma_paragraph"] = para
            live = self.tracker.live()
            # where: rewrite an existing study-selection paragraph, else add after the Results heading
            target = next((s for s in live if re.search(r"records (were )?(identified|screened)|study selection",
                                                         s.text, re.I) and len(s.text) > 80), None)
            if target is not None:
                props.append({"step": "guideline", "type": "content", "slot": target, "action": "replace",
                              "before": target.text, "after": para, "severity": "Major",
                              "reason": "PRISMA 2020 item 16: study selection paragraph rewritten from the flow numbers"})
            else:
                res = next((s for s in live if re.match(r"^\s*results?\s*$", s.text, re.I)), None)
                if res is not None:
                    props.append({"step": "guideline", "type": "content", "slot": res, "action": "insert_after",
                                  "before": "", "after": para, "severity": "Major",
                                  "reason": "PRISMA 2020 item 16: study selection paragraph added"})
            if "[n = ?]" in para:
                self.log("Some PRISMA numbers were not found; the draft paragraph marks them as [n = ?].")
        self.reports["guideline"] = rep
        return self._apply("guideline", self._decide("guideline", props))

    # ------------------------------------------------------------------ 6. references
    def step_references(self):
        texts = self.tracker.texts()
        live = self.tracker.live()
        head, idxs = refman.find_reference_list(texts)
        if head is None and not self.new_refs:
            self.log("No reference list was found (looked for a 'References' heading).")
            return 0
        res = refman.process(texts, self.opt.get("target_style"), self.new_refs,
                             delete=set(self.opt.get("delete_refs") or ()), keep_uncited=self.opt.get("keep_uncited"),
                             verify=bool(self.opt.get("verify_refs")) and not http.OFFLINE,
                             email=self.cfg.get("contact_email", ""), offline=http.OFFLINE, log=self.log,
                             progress=lambda i, n: self.emit("substep", message=f"Reading reference {i}/{n}",
                                                             fraction=i / max(1, n)))
        props = []
        for i, new in res.body.items():
            props.append({"step": "references", "type": "reference", "slot": live[i], "action": "replace",
                          "before": live[i].text, "after": new, "reason": "Citations renumbered / restyled"})
        got = self._decide("references", props)
        n = self._apply("references", got)
        # rebuild the list: keep entries in place when the order is unchanged, otherwise replace the list
        old = [live[i] for i in idxs]
        old_kept = [r for r in res.refs if not r.new]
        in_place = [r.idx for r in old_kept] == sorted(r.idx for r in old_kept)
        anchor = live[head] if head is not None else live[-1]
        if head is None:
            anchor = self.tracker.insert_after(live[-1], "References", "citation", STEP_NAMES["references"])
        like = old[0] if old else None
        if in_place:
            by_idx = {r.idx: k for k, r in enumerate(res.refs) if not r.new}
            last = anchor
            for slot, i in zip(old, idxs):
                if i in by_idx:
                    k = by_idx[i]
                    self.tracker.set_text(slot, res.entries[k], "reference", STEP_NAMES["references"], "Reference entry")
                    last = slot
                else:
                    self.tracker.delete(slot, "reference", STEP_NAMES["references"], "Reference removed")
            # new references go where their number puts them
            for k, r in enumerate(res.refs):
                if r.new:
                    prev = None
                    for j in range(k - 1, -1, -1):
                        if not res.refs[j].new and res.refs[j].idx in by_idx:
                            prev = old[idxs.index(res.refs[j].idx)]
                            break
                    tgt = prev or last
                    s = self.tracker.insert_after(tgt, res.entries[k], "citation", STEP_NAMES["references"],
                                                  "New reference", like=like)
                    if prev is None:
                        last = s
        else:
            for slot in old:
                self.tracker.delete(slot, "reference", STEP_NAMES["references"], "Reference list rebuilt in order")
            last = anchor
            for k, r in enumerate(res.refs):
                last = self.tracker.insert_after(last, res.entries[k], "citation" if r.new else "reference",
                                                 STEP_NAMES["references"], "Reference entry", like=like)
        files = refman.export(res, self.out / "references", "final_references", self.opt.get("export_formats"))
        self.reports["references"] = {"style": res.style, "source_style": res.source_style, "count": len(res.refs),
                                      "removed": [("Deleted" if r.deleted else "Not cited", r.text) for r in res.removed],
                                      "unmatched": res.unmatched, "notes": res.notes,
                                      "files": [str(f) for f in files]}
        self.new_refs = []          # now part of the list
        self.log(f"References: {len(res.refs)} in the final list ({res.style}); {len(res.removed)} left out; "
                 f"exported as {', '.join(f.suffix for f in files)}.")
        return n + len(res.entries)

    # ------------------------------------------------------------------ 7. integrity
    def step_integrity(self):
        from . import integrity as I
        texts = self.tracker.texts()
        head, _ = refman.find_reference_list(texts)
        body = "\n".join(texts[:head] if head is not None else texts)
        stats = I.check_statistics(body)
        grim = I.check_grim(body)
        self.reports["integrity"] = {"statistics": stats, "grim": grim}
        bad = [r for r in stats if not r.get("consistent", True)] + [g for g in grim if not g.get("possible", True)]
        self.log(f"Integrity: {len(stats)} statistical results recomputed, {len(grim)} means checked; "
                 f"{len(bad)} need a look.")
        return 0

    # ------------------------------------------------------------------ outputs
    def finish(self):
        if self.new_refs:                 # references step was off: still list the new references
            texts = self.tracker.texts()
            live = self.tracker.live()
            head, idxs = refman.find_reference_list(texts)
            last = live[idxs[-1]] if idxs else live[-1]
            from . import evidence as EV
            like = live[idxs[0]] if idxs else None
            for r in self.new_refs:
                last = self.tracker.insert_after(last, EV.format_new_reference(r["rec"], r.get("number")), "citation",
                                                 "Finishing", "New reference", like=like)
        stem = re.sub(r"^00_original_", "", self.base_docx.stem)
        self.final = self.out / f"FINAL_{stem}_clean.docx"
        self.coloured = self.out / f"FINAL_{stem}_colour_coded_changes.docx"
        self.tracked = self.out / f"FINAL_{stem}_tracked_changes_by_type.docx"
        self.tracker.write_docx(self.base_docx, self.final, "clean")
        self.tracker.write_docx(self.base_docx, self.coloured, "colour", show_deleted=self.opt.get("show_deleted", True),
                                title_note=G.DOC_TYPES.get(self.doc_type, ""))
        self.tracker.write_docx(self.base_docx, self.tracked, "tracked")
        write_change_log(self.out / "change_log_all_steps.xlsx", self.tracker.log)
        write_report(self.out / "workflow_report.docx", self)
        state = {"status": "awaiting approval", "created": _dt.datetime.now().isoformat(timespec="seconds"),
                 "source": str(self.input), "doc_type": self.doc_type, "guideline": self.guideline,
                 "final": str(self.final), "coloured": str(self.coloured), "tracked": str(self.tracked),
                 "counts": self.tracker.counts(), "changes": len(self.tracker.log),
                 "steps": {k: self.opt["steps"].get(k) for k, _, _ in STEPS},
                 "reports": {k: v for k, v in self.reports.items() if k in ("content", "references")},
                 "step_files": [str(p) for p in self.step_files]}
        (self.out / "workflow.json").write_text(json.dumps(state, indent=2, ensure_ascii=False, default=str),
                                                encoding="utf-8")


def _tidy(old, new):
    """After a phrase is removed at the start of a sentence: no stray space, capital letter kept."""
    new = re.sub(r"^\s+", "", new) if not old[:1].isspace() else new
    new = re.sub(r"([.!?]\s+)([a-z])(?=[a-z]*\s)", lambda m: m.group(1) + m.group(2).upper(), new) \
        if False else new
    if old[:1].isupper() and new[:1].islower():
        new = new[0].upper() + new[1:]
    new = re.sub(r"([.!?])\s{2,}", r"\1 ", new)
    for m in list(re.finditer(r"([.!?]\s+)([a-z])", new))[::-1]:
        # a sentence that now starts in lower case after a removed lead-in
        before = old.find(new[m.end():m.end() + 25]) if new[m.end():m.end() + 25] else -1
        if before > 0 and not re.search(r"[.!?]\s+$", old[:before - 1]):
            new = new[:m.start(2)] + m.group(2).upper() + new[m.end(2):]
    return re.sub(r" {2,}", " ", new)


def _same_facts(a, b):
    """Numbers and citations must be identical before and after a rewrite."""
    return sorted(NUM_RX.findall(a)) == sorted(NUM_RX.findall(b)) and sorted(CITE_RX.findall(a)) == sorted(
        CITE_RX.findall(b)) and 0.5 <= (len(b) + 1) / (len(a) + 1) <= 1.6


def _key_finding(abstract):
    """The sentence of an abstract that states the main finding (shown in the report only, never pasted)."""
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z])", abstract or "")
    for s in sents:
        if re.search(r"\b(we found|found that|showed|demonstrat|revealed|resulted in|was associated|reduced|"
                     r"increased|improved|significant|conclud)\w*", s, re.I):
            return s.strip()[:400]
    return (sents[0].strip()[:400] if sents and sents[0] else "")


def approve(folder, db=None, project_id=None):
    """Mark the workflow's final version approved; add it to the project as a new version."""
    folder = Path(folder)
    st = json.loads((folder / "workflow.json").read_text(encoding="utf-8"))
    st["status"] = "approved"
    st["approved"] = _dt.datetime.now().isoformat(timespec="seconds")
    if db is not None and project_id:
        try:
            db.add_upload(project_id, st["final"])
        except Exception:  # noqa: BLE001
            pass
    (folder / "workflow.json").write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
    return st


def load_state(folder):
    p = Path(folder) / "workflow.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


# ----------------------------------------------------------------------------- change log and report
def write_change_log(path, log):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "All changes"
    ws.append(["#", "Step", "Type of change", "Paragraph", "Before", "After", "Reason"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for k, ev in enumerate(log, 1):
        ws.append([k, ev.get("step", ""), ev.get("type_name", ""), ev.get("paragraph", ""), ev.get("before", "")[:32000],
                   ev.get("after", "")[:32000], ev.get("reason", "")])
        bg = TYPES.get(ev.get("type"), ("", "000000", "FFFFFF"))[2]
        ws.cell(row=k + 1, column=3).fill = PatternFill("solid", fgColor=bg)
    for col, w in zip("ABCDEFG", (5, 30, 28, 10, 70, 70, 50)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    leg = wb.create_sheet("Colour key")
    leg.append(["Type of change", "Colour"])
    for k, (name, col, bg) in TYPES.items():
        leg.append([name, ""])
        leg.cell(row=leg.max_row, column=2).fill = PatternFill("solid", fgColor=bg)
    wb.save(str(path))


def write_report(path, wf: Workflow):
    from docx import Document
    from docx.shared import Pt
    d = Document()
    d.add_heading("Revision workflow report", 0)
    d.add_paragraph(f"Manuscript: {wf.input.name}\nDocument type: {G.DOC_TYPES.get(wf.doc_type, '')}\n"
                    f"Checklist used: {wf.guideline}\nDate: {_dt.datetime.now():%Y-%m-%d %H:%M}")
    d.add_heading("What changed", 1)
    counts = wf.tracker.counts()
    t = d.add_table(rows=1, cols=2)
    t.style = "Table Grid"
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Type of change (colour in the colour-coded copy)", "Places"
    for k, (name, _, _) in TYPES.items():
        if counts.get(k):
            r = t.add_row().cells
            r[0].text, r[1].text = name, str(counts[k])
    d.add_heading("Steps", 1)
    for k, name, _ in STEPS:
        st = wf.opt["steps"].get(k, {})
        n = sum(1 for ev in wf.tracker.log if ev.get("step") == name)
        d.add_paragraph(f"{name}: {'off' if not st.get('on', True) else st.get('mode', 'auto')} - {n} change(s)",
                        style="List Bullet")
    g = wf.reports.get("guideline")
    if g:
        d.add_heading(f"{g['guideline']} checklist", 1)
        d.add_paragraph("Found = the text seems to contain the item. This is a text search, not a quality judgement; "
                        "complete the official checklist before submission.")
        tb = d.add_table(rows=1, cols=4)
        tb.style = "Table Grid"
        for c, h in zip(tb.rows[0].cells, ("Item", "Section", "Requirement", "Status")):
            c.text = h
        for it in g["items"]:
            r = tb.add_row().cells
            r[0].text, r[1].text, r[2].text = it["id"], it["section"], it["item"]
            r[3].text = f"Found ({it['where']})" if it["found"] else "NOT FOUND - add"
        if "prisma" in g:
            d.add_heading("PRISMA 2020 flow numbers", 2)
            c = g["prisma"] or {}
            d.add_paragraph(f"Source: {c.get('source', 'not found')}")
            for k in ("identified", "duplicates", "screened", "excluded_ta", "assessed", "included"):
                d.add_paragraph(f"{k.replace('_', ' ')}: {c.get(k, '-')}", style="List Bullet")
            for p in g.get("prisma_problems", []):
                d.add_paragraph("Check: " + p, style="List Bullet")
            d.add_paragraph("Draft 'Study selection' paragraph:").runs[0].bold = True
            d.add_paragraph(g.get("prisma_paragraph", ""))
            if g.get("prisma_figure"):
                try:
                    from docx.shared import Inches
                    d.add_picture(g["prisma_figure"], width=Inches(5.5))
                except Exception:  # noqa: BLE001
                    pass
    lit = wf.reports.get("literature")
    if lit:
        d.add_heading("Recent literature found for key statements", 1)
        d.add_paragraph("The 'main finding' column quotes the abstract for your reading only - never paste it into "
                        "the manuscript; summarise in your own words.")
        tb = d.add_table(rows=1, cols=4)
        tb.style = "Table Grid"
        for c, h in zip(tb.rows[0].cells, ("Your statement", "Recent study", "Main finding (abstract)", "DOI")):
            c.text = h
        for it in lit[:120]:
            r = tb.add_row().cells
            r[0].text = it["statement"][:300]
            r[1].text = f"{it['title']} ({it['year']}), {it['journal']}"
            r[2].text = it["finding"]
            r[3].text = it["doi"]
        for row in tb.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    for rr in p.runs:
                        rr.font.size = Pt(8)
    ref = wf.reports.get("references")
    if ref:
        d.add_heading("References", 1)
        d.add_paragraph(f"Style: {ref['style']} (text was {ref['source_style']}). {ref['count']} references in the "
                        f"final list.")
        for n in ref["notes"]:
            d.add_paragraph(n, style="List Bullet")
        for why, txt in ref["removed"][:200]:
            d.add_paragraph(f"{why}: {txt}", style="List Bullet")
    integ = wf.reports.get("integrity")
    if integ:
        d.add_heading("Statistics and GRIM checks", 1)
        for r in integ["statistics"]:
            d.add_paragraph(f"{r.get('text', '')} -> reported {r.get('reported', '')}, recomputed {r.get('computed', '')}"
                            f"{'  CHECK' if not r.get('consistent', True) else ''}", style="List Bullet")
        for g2 in integ["grim"]:
            d.add_paragraph(f"{g2.get('text', '')}{'  - ' + g2.get('note', '') if not g2.get('possible', True) else ''}",
                            style="List Bullet")
        if not integ["statistics"] and not integ["grim"]:
            d.add_paragraph("No checkable statistics were found.")
    d.save(str(path))
