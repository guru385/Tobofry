"""The revision + verification workflow."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shutil
import threading
from pathlib import Path

from . import outputs
from .extract import Manuscript, manuscript_to_docx, read_manuscript
from .literature import format_new_reference, in_text_citation, search_recent
from .providers import chat_json
from .references import (RefCheck, RefVerifier, check_citations, detect_style,
                         split_reference_entries, DOI_RE, clean_doi)
from ..version import __version__
from . import cut

STATUSES = ["Verified", "Partially verified", "Not verified", "Incorrect", "Requires author confirmation"]
EDIT_SECTIONS = {"abstract", "introduction", "methods", "results", "discussion", "conclusion"}

APP_RULES = """
---
APP OPERATING RULES (always apply; they take priority over any output-format wishes above)
- You run inside a desktop app that sends the manuscript in parts. You do NOT create files; the app builds
  the Word files (clean + native tracked changes), change log and reports from your JSON.
- Reply with ONE JSON object that follows the schema given in the task. No markdown, no commentary.
- Never invent references, authors, DOIs, data, results or quotations.
- To add a new citation you may ONLY use the supplied recent-literature records, by writing the token
  [[L#]] (e.g. [[L3]]) exactly where the citation belongs. Only cite a record if its title/abstract
  actually supports the sentence. Keep existing in-text citations exactly as written; never create new
  numbered or author-year citations yourself.
- Do not change numerical results, statistics, sample sizes, units of reported data or the meaning of
  findings. If a number looks wrong, leave the text unchanged and report it under "issues".
- Only include paragraphs that clearly benefit from revision. Give the complete revised paragraph as
  plain text in the manuscript's language.
- Status values: Verified | Partially verified | Not verified | Incorrect | Requires author confirmation.
  Your own background knowledge is NOT independent verification: say what the basis is
  ("model knowledge", "manuscript-internal consistency", or "recent literature L#").
""".strip()


def _sha(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _numbers(text: str) -> list[str]:
    t = re.sub(r"\[\[L\d+\]\]", " ", text)
    t = re.sub(r"\[\d+(?:\s*[-–,;]\s*\d+)*\]", " ", t)          # numeric citations
    t = re.sub(r"\((?:[^()]*?(?:19|20)\d{2}[a-z]?;?\s*)+\)", " ", t)  # author-year citations
    return sorted(re.findall(r"(?<![A-Za-z])\d+(?:[.,]\d+)?", t))


def _status(s: str) -> str:
    s = (s or "").strip().lower()
    for st in STATUSES:
        if s == st.lower():
            return st
    if "partial" in s:
        return "Partially verified"
    if "confirm" in s or "author" in s:
        return "Requires author confirmation"
    if "incorrect" in s or "wrong" in s or "error" in s:
        return "Incorrect"
    if "not" in s or "unverif" in s:
        return "Not verified"
    if "verif" in s:
        return "Verified"
    return "Not verified"


class Cancelled(Exception):
    pass


class Pipeline:
    def __init__(self, client, prompt: str, cfg: dict, log=None, progress=None,
                 cancel: threading.Event | None = None, offline: bool = False):
        self.client = client
        self.prompt = prompt
        self.cfg = cfg
        self.log = log or print
        self.progress = progress or (lambda f, m="": None)
        self.cancel = cancel or threading.Event()
        self.offline = offline
        self.system = prompt.strip() + "\n\n" + APP_RULES

    def _check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def _ask(self, user: str) -> dict:
        self._check()
        return chat_json(self.client, self.system, user, log=self.log)

    # ------------------------------------------------------------------ main
    def run(self, input_path, out_root, previous_run: str | Path | None = None) -> Path:
        input_path = Path(input_path)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = Path(out_root) / f"{re.sub(r'[^A-Za-z0-9 _.-]', '_', input_path.stem)}_{stamp}"
        out.mkdir(parents=True, exist_ok=True)
        self.log(f"Output folder: {out}")

        # 1. preserve original
        orig_copy = out / f"01_original_{input_path.name}"
        shutil.copy2(input_path, orig_copy)
        orig_hash = _sha(input_path)
        self.progress(0.02, "Reading manuscript")
        ms = read_manuscript(input_path)
        if ms.kind == "docx":
            source_docx = input_path
        else:
            source_docx = manuscript_to_docx(ms, out / "_source_converted.docx")
        self.log(f"Read {len(ms.paras)} paragraphs, {len(ms.tables)} tables, {len(ms.captions)} captions.")

        body_paras = [p for p in ms.paras if p.section in EDIT_SECTIONS and p.editable]
        if not body_paras:
            self.log("Section headings not recognised - treating all non-reference paragraphs as body text.")
            body_paras = [p for p in ms.paras if p.section not in ("references", "back_matter")
                          and p.editable and len(p.text) > 60]
        body_text = "\n".join(p.text for p in body_paras)

        # 2. analyse
        self.progress(0.05, "Identifying field and manuscript type")
        analysis = self._analyse(ms)
        style = detect_style(body_text)
        analysis["citation_style"] = style
        self.log(f"Field: {analysis.get('field')} | Type: {analysis.get('manuscript_type')} | Citations: {style}")

        # 3. references
        entries = split_reference_entries(ms.by_section("references"))
        self.log(f"Found {len(entries)} reference entries.")
        refs: list[RefCheck] = []
        if entries and self.cfg.get("verify_references", True):
            verifier = RefVerifier(self.cfg.get("contact_email", ""), log=self.log, offline=self.offline)
            refs = verifier.verify_all(
                entries, progress=lambda i, n: self.progress(0.08 + 0.22 * i / n, f"Verifying reference {i}/{n}"),
                cancel=self.cancel)
        else:
            for i, (pidx, t) in enumerate(entries, 1):
                rc = RefCheck(position=i, number=None, para_idx=pidx, original=t)
                m = re.match(r"^\s*\[?(\d{1,3})[\].)]?\s+", t)
                rc.number = int(m.group(1)) if m else None
                rc.issues.append("Online reference checking was switched off.")
                refs.append(rc)
        self._check()

        # 4. recent literature
        lit = []
        if self.cfg.get("search_recent", True):
            self.progress(0.31, "Searching recent literature (OpenAlex)")
            lit = search_recent(analysis.get("search_queries") or analysis.get("keywords") or [],
                                self.cfg.get("recent_from_year", 2024), self.cfg.get("recent_to_year", 2026),
                                self.cfg.get("contact_email", ""), max_total=(int(self.cfg.get("max_new_refs") or 0) + 10) if int(self.cfg.get("max_new_refs") or 0) else 100,
                                log=self.log, offline=self.offline)
            self.log(f"Found {len(lit)} recent candidate publications.")
        lit_by_id = {x["lid"]: x for x in lit}

        # 5. previous run (re-revision)
        prev = None
        if previous_run:
            prev = json.loads((Path(previous_run) / "run.json").read_text(encoding="utf-8"))
            self.log(f"Re-revision: comparing with run of {prev.get('timestamp')}.")
            prev_texts = prev.get("revised_paragraphs", [])
            new_texts = [p.text for p in ms.paras if p.text.strip()]
            outputs.write_comparison_docx(prev_texts, new_texts, out / "00_draft_comparison_tracked.docx")

        # 6. revise in chunks
        edits, changelog, claims, unresolved, comments = {}, [], [], [], {}
        chunks = self._chunks(body_paras, int(self.cfg.get("chunk_chars", 7000)))
        para_by_idx = {p.idx: p for p in ms.paras}
        from .providers import RateLimited
        self.ai_limit = None
        for ci, chunk in enumerate(chunks, 1):
            self.progress(0.35 + 0.45 * (ci - 1) / max(1, len(chunks)), f"Revising part {ci}/{len(chunks)}")
            self.log(f"Revising part {ci}/{len(chunks)} ({len(chunk)} paragraphs)")
            try:
                res = self._ask(self._revise_msg(analysis, chunk, refs, lit, prev))
            except RateLimited as e:
                self.ai_limit = str(e)
                self.log(f"AI limit reached at part {ci} of {len(chunks)}: the parts revised so far are kept and the "
                         "reports are still written.")
                unresolved.append({"location": f"Parts {ci}-{len(chunks)} of the manuscript",
                                   "issue": "Not revised: the AI provider's usage limit was reached (HTTP 429).",
                                   "action": "Run the revision again later, or with another model, for these parts.",
                                   "source": "AI provider"})
                break
            ids = {p.idx for p in chunk}
            for e in res.get("edits", []) or []:
                self._handle_edit(e, ids, para_by_idx, lit_by_id, refs, edits, changelog, unresolved, comments)
            for c in res.get("claims", []) or []:
                pid = c.get("id")
                claims.append({
                    "location": self._loc(para_by_idx.get(pid)) if pid in ids else "",
                    "claim": str(c.get("claim", ""))[:600],
                    "status": _status(c.get("status")),
                    "basis": str(c.get("basis", "model knowledge")),
                    "note": str(c.get("note", "")),
                    "source": self._src(c.get("source", ""), lit_by_id),
                    "independent": False,
                })
            for it in res.get("issues", []) or []:
                pid = it.get("id")
                unresolved.append({"location": self._loc(para_by_idx.get(pid)) if pid in ids else "",
                                   "issue": str(it.get("issue", "")), "action": str(it.get("action", "")),
                                   "source": "model review"})

        # 7. new references: number them in order of first use
        new_refs, edits, changelog = self._resolve_new_citations(ms, edits, changelog, refs, lit_by_id, style)

        # 8. global consistency / figures / tables
        self.progress(0.82, "Checking consistency, figures and tables")
        glob = self._global(ms, analysis, prev) if not self.ai_limit else {
            k: [] for k in ("consistency", "methods_stats", "figures_tables", "suggested_new_figures_tables",
                            "research_gaps", "previous_issues_status")}
        figtab_code = self._figtab_code_checks(ms)

        # 9. reference-related unresolved items
        for r in refs:
            if r.status != "Verified":
                unresolved.append({"location": f"Reference {r.label}", "issue": "; ".join(r.issues) or r.status,
                                   "action": "Check against the original article and correct the entry."
                                   if r.status != "Incorrect" else "Remove or replace this reference.",
                                   "source": "reference check"})
        cites = check_citations(body_text, refs, style)
        for c in cites["cited_not_listed"]:
            unresolved.append({"location": "In-text citations", "issue": f"Cited in text but not in reference list: {c}",
                               "action": "Add the missing reference or correct the citation.", "source": "citation check"})
        for c in cites["listed_not_cited"]:
            unresolved.append({"location": "Reference list", "issue": f"Listed but never cited in text: {c}",
                               "action": "Cite it where relevant or remove it.", "source": "citation check"})
        if cites["order_note"]:
            unresolved.append({"location": "In-text citations", "issue": cites["order_note"], "action": "Renumber if required.",
                               "source": "citation check"})
        for item in figtab_code:
            if item["status"] != "Verified":
                unresolved.append({"location": item["item"], "issue": item["note"], "action": "Fix numbering/citation.",
                                   "source": "figure/table check"})
        for c in glob.get("consistency", []):
            if c["status"] != "Verified":
                unresolved.append({"location": c.get("location", ""), "issue": c["claim"] + " - " + c.get("note", ""),
                                   "action": "Author to confirm.", "source": "consistency check"})
        for c in claims:
            if c["status"] in ("Incorrect", "Requires author confirmation"):
                unresolved.append({"location": c["location"], "issue": f"{c['claim']} ({c['status']}): {c['note']}",
                                   "action": "Author to confirm against data/sources.", "source": "claim check"})

        # comments for problematic references in the tracked manuscript
        for r in refs:
            if r.para_idx is not None and r.status != "Verified":
                msg = f"Reference check ({r.status}): " + " ".join(r.issues)
                if r.suggested:
                    msg += f" Suggested: {r.suggested}"
                comments.setdefault(r.para_idx, []).append(msg)

        # 10. write documents
        self.progress(0.9, "Writing documents")
        last_ref_idx = max((r.para_idx for r in refs if r.para_idx is not None), default=None)
        clean = out / "02_revised_manuscript_clean.docx"
        tracked = out / "03_revised_manuscript_tracked_changes.docx"
        stats = outputs.write_docx_outputs(source_docx, clean, tracked, edits, comments,
                                           [x["text"] for x in new_refs], last_ref_idx)
        self.log(f"Tracked changes: {stats['insertions']} insertions, {stats['deletions']} deletions, "
                 f"{stats['comments']} comments.")

        # 11. quality control
        revised_texts = [edits.get(p.idx, p.text) for p in ms.paras]
        qc = self._qc(input_path, orig_hash, orig_copy, edits, changelog, ms, refs, new_refs, style,
                      revised_texts, figtab_code, unresolved, stats)

        ctx = {
            "file": input_path.name, "analysis": analysis, "model": self.client.describe(),
            "version": __version__, "date": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "refs": refs, "citations": cites, "claims": claims, "global": glob, "figtab_code": figtab_code,
            "changelog": changelog, "unresolved": unresolved, "new_refs": new_refs, "lit": lit,
            "qc": qc, "stats": stats, "previous": prev, "kind": ms.kind, "offline": self.offline,
        }
        outputs.write_changelog_xlsx(out / "04_change_log.xlsx", ctx)
        outputs.write_report_docx(out / "05_verification_evidence_report.docx", ctx)
        outputs.write_references_docx(out / "06_corrected_reference_list.docx", ctx)
        outputs.write_figtab_docx(out / "07_figures_tables_review.docx", ctx)
        outputs.write_unresolved_docx(out / "08_unresolved_issues_and_actions.docx", ctx)

        run = {"timestamp": stamp, "version": __version__, "source_file": str(input_path),
               "model": self.client.describe(), "analysis": analysis,
               "revised_paragraphs": [t for t in revised_texts if t.strip()] + [x["text"] for x in new_refs],
               "unresolved": unresolved, "changelog": changelog,
               "edits": {str(k): v for k, v in edits.items()},
               "new_refs": [{"number": x["number"], "text": x["text"],
                             "rec": {"authors": x["item"].get("authors"), "year": x["item"].get("year"),
                                     "title": x["item"].get("title"), "journal": x["item"].get("journal"),
                                     "volume": x["item"].get("volume"), "issue": x["item"].get("issue"),
                                     "pages": x["item"].get("pages"), "doi": x["item"].get("doi")}} for x in new_refs],
               "citation_style": style}
        (out / "run.json").write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
        (out / "_source_converted.docx").unlink(missing_ok=True)
        self.progress(1.0, "Done")
        self.log("Finished.")
        return out

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _loc(p) -> str:
        if p is None:
            return ""
        s = f"{p.section.replace('_', ' ').title()}, paragraph {p.idx + 1}"
        if p.page:
            s += f" (page {p.page})"
        return s

    @staticmethod
    def _src(src, lit_by_id) -> str:
        src = str(src or "")
        for lid in re.findall(r"L\d+", src):
            if lid in lit_by_id:
                src = src.replace(lid, f"{lid} doi:{lit_by_id[lid]['doi']}")
        return src

    @staticmethod
    def _chunks(paras, limit):
        chunks, cur, n = [], [], 0
        for p in paras:
            if cur and n + len(p.text) > limit:
                chunks.append(cur)
                cur, n = [], 0
            cur.append(p)
            n += len(p.text)
        if cur:
            chunks.append(cur)
        return chunks

    def _analyse(self, ms: Manuscript) -> dict:
        heads = [p.text for p in ms.paras if p.is_heading]
        start = cut(ms.full_text())
        msg = f"""TASK: analyze
Identify the research field and manuscript type and plan a literature search.
Headings: {json.dumps(heads, ensure_ascii=False)}
Beginning of manuscript:
<<<
{start}
>>>
Return JSON: {{"title": str, "field": str, "subfield": str,
"manuscript_type": "original research article|review article|systematic review|meta-analysis|thesis chapter|revised manuscript|case report|other",
"language": str, "summary": "2-3 sentences", "main_findings": [str],
"keywords": [5-8 str], "search_queries": [3-5 short queries (3-6 words) to find 2024-2026 publications that update this manuscript]}}"""
        try:
            a = self._ask(msg)
        except Cancelled:
            raise
        except Exception as e:
            self.log(f"  analysis failed ({e}); continuing with defaults")
            a = {}
        a.setdefault("field", "unknown")
        a.setdefault("manuscript_type", "unknown")
        return a

    def _revise_msg(self, analysis, chunk, refs, lit, prev) -> str:
        ref_lines = "\n".join(f"{r.label}: {r.status}{' RETRACTED' if r.retracted else ''}" for r in refs)
        lit_lines = "\n".join(
            f"{x['lid']}: {', '.join(x['authors'][:3])}{' et al.' if len(x['authors']) > 3 else ''} ({x['year']}). "
            f"{x['title']}. {x['journal']}. doi:{x['doi']}\n    Abstract: {x['abstract'] or '(not available)'}"
            for x in lit) or "(none available - do not add new citations)"
        prev_lines = ""
        if prev:
            prev_lines = "Issues flagged in the previous revision round (check whether this draft resolves them):\n" + \
                "\n".join(f"- {u.get('location')}: {u.get('issue')}" for u in prev.get("unresolved", []))
        paras = "\n\n".join(f"<<P{p.idx} | section={p.section}>>\n{p.text}" for p in chunk)
        return f"""TASK: revise
Field: {analysis.get('field')} / {analysis.get('subfield', '')}; type: {analysis.get('manuscript_type')}; citation style: {analysis.get('citation_style')}.
Manuscript summary: {analysis.get('summary', '')}

Reference-list verification status (done by the app against Crossref/OpenAlex):
{ref_lines or '(no reference list found)'}

Recent literature records you MAY cite with [[L#]] (looked up by the app; abstracts may be truncated):
{lit_lines}

{prev_lines}

Paragraphs to review (id = number after P):
{paras}

Return JSON:
{{"edits": [{{"id": int, "revised_text": str, "category": "clarity|accuracy|update|structure|redundancy|terminology|methods|statistics|other",
  "issue": "what was wrong", "change": "exact change made", "reason": "scientific justification",
  "evidence": "source: existing ref label, L#, or 'language/clarity'"}}],
 "claims": [{{"id": int, "claim": "important factual/numerical/statistical/identifier claim", "status": "...",
  "basis": "model knowledge|manuscript-internal consistency|recent literature L#", "note": str, "source": str}}],
 "issues": [{{"id": int, "issue": "problem you could not fix safely (numbers, missing data, unsupported claim, wrong identifier, statistics)",
  "action": "recommended action for the author"}}]}}
Include the most important claims of each paragraph (numbers, statistics, identifiers, causal statements)."""

    def _handle_edit(self, e, ids, para_by_idx, lit_by_id, refs, edits, changelog, unresolved, comments):
        try:
            pid = int(e.get("id"))
        except Exception:
            return
        if pid not in ids:
            return
        p = para_by_idx[pid]
        new = re.sub(r"\s+", " ", str(e.get("revised_text") or "")).strip()
        if not new or new == p.text.strip():
            return
        row = {"section": p.section.replace("_", " ").title(), "location": self._loc(p), "para_idx": pid,
               "category": e.get("category", ""), "issue": e.get("issue", ""), "change": e.get("change", ""),
               "reason": e.get("reason", ""), "evidence": self._src(e.get("evidence", ""), lit_by_id),
               "original": p.text, "revised": new, "status": "Applied"}

        def reject(why):
            row["status"] = f"Not applied - {why}"
            changelog.append(row)
            unresolved.append({"location": row["location"], "issue": f"Proposed revision not applied: {why}",
                               "action": f"Review suggestion: {new[:600]}", "source": "safety check"})

        if pid in edits or pid in comments and any(m.startswith("Suggested revision") for m in comments[pid]):
            return reject("a second, conflicting revision was proposed for the same paragraph")
        # unknown literature tokens
        for tok in re.findall(r"\[\[(L\d+)\]\]", new):
            if tok not in lit_by_id:
                new = new.replace(f"[[{tok}]]", "")
                row["revised"] = new
        warnings = []

        def guard(flag, why):
            """Reject when the check is on; when the user switched it off, apply and record a warning."""
            if self.cfg.get(flag, True):
                return True
            warnings.append(why)
            return False

        # DOIs must come from looked-up records
        known = {x["doi"] for x in lit_by_id.values()} | {r.found_doi for r in refs} | {r.doi for r in refs}
        for d in DOI_RE.findall(new):
            if clean_doi(d) not in known and guard("check_unverified_dois", f"unverified DOI {d}"):
                return reject(f"it contains an unverified DOI ({d})")
        # no new numeric citations invented
        old_cites = set(re.findall(r"\[\d+(?:\s*[-–,;]\s*\d+)*\]", p.text))
        new_cites = set(re.findall(r"\[\d+(?:\s*[-–,;]\s*\d+)*\]", new))
        if new_cites - old_cites and guard("check_new_citations",
                                           "new citation number(s) " + ", ".join(sorted(new_cites - old_cites))):
            return reject(f"it introduced citation(s) {', '.join(sorted(new_cites - old_cites))} not in the original")
        # numbers guard
        on, nn = _numbers(p.text), _numbers(new)
        if on != nn:
            if p.section == "results":
                if guard("protect_results_numbers", "numbers changed in the Results"):
                    return reject("it changed numerical values in the Results")
            elif set(on) - set(nn):
                if guard("protect_results_numbers", "numbers removed"):
                    return reject("it removed numerical values: " + ", ".join(sorted(set(on) - set(nn))[:8]))
            elif "[[L" not in new and guard("protect_results_numbers", "numbers added without a citation"):
                return reject("it added numbers without a supporting citation: " + ", ".join(sorted(set(nn) - set(on))[:8]))
        if warnings:
            row["status"] = "Applied"
            row["reason"] = (row["reason"] + " ").strip() + " [Check switched off: " + "; ".join(warnings) + "]"
            unresolved.append({"location": row["location"], "issue": "Applied with a safety check switched off: "
                               + "; ".join(warnings), "action": "Review this tracked change carefully.",
                               "source": "safety check"})
        if p.has_field and self.cfg.get("protect_field_paragraphs", True):
            row["status"] = "Suggested as comment (paragraph contains reference-manager fields)"
            comments.setdefault(pid, []).append(f"Suggested revision: {new}\nReason: {row['reason']}")
            changelog.append(row)
            return
        edits[pid] = new
        changelog.append(row)

    def _resolve_new_citations(self, ms, edits, changelog, refs, lit_by_id, style):
        base = max([r.number or r.position for r in refs] or [0])
        order = []
        for p in ms.paras:
            if p.idx in edits:
                for lid in re.findall(r"\[\[(L\d+)\]\]", edits[p.idx]):
                    if lid in lit_by_id and lid not in order:
                        order.append(lid)
        limit = int(self.cfg.get("max_new_refs") or 0)  # 0 = no limit
        if limit:
            order = order[:limit]
        numbers = {lid: base + i for i, lid in enumerate(order, 1)}
        new_refs = []
        jstyle = self.cfg.get("reference_style") or ""
        for lid in order:
            item = lit_by_id[lid]
            n = numbers[lid] if style == "numeric" else None
            if jstyle:
                from ..services import styles as _st
                rec = {"authors": item["authors"], "year": item["year"], "title": item["title"],
                       "journal": item["journal"], "volume": item.get("volume"), "issue": item.get("issue"),
                       "pages": item.get("pages"), "doi": item["doi"]}
                text = _st.fmt_ref(rec, jstyle, n)
                if n is not None and not text.startswith(("[", f"{n}.")):
                    text = f"[{n}] {text}"
            else:
                text = format_new_reference(item, n)
            new_refs.append({"lid": lid, "number": n, "item": item, "text": text})

        def sub(text):
            def rep(m):
                lid = m.group(1)
                if lid not in numbers:
                    return ""
                return in_text_citation(lit_by_id[lid], style, numbers[lid])
            t = re.sub(r"\s?\[\[(L\d+)\]\]", lambda m: " " + rep(m), text)
            return re.sub(r"\s+([.,;:])", r"\1", re.sub(r" {2,}", " ", t)).strip()

        edits = {k: sub(v) for k, v in edits.items()}
        for row in changelog:
            row["revised"] = sub(row["revised"])
            row["evidence"] = re.sub(r"\b(L\d+)\b", lambda m: (
                f"{m.group(1)} -> new ref {in_text_citation(lit_by_id[m.group(1)], style, numbers[m.group(1)])}"
                if m.group(1) in numbers else m.group(1)), row["evidence"])
        if new_refs:
            self.log(f"Added {len(new_refs)} new references from looked-up 2024-2026 literature.")
        return new_refs, edits, changelog

    def _global(self, ms: Manuscript, analysis, prev) -> dict:
        abstract = cut(ms.text_of({"abstract"}))
        results = cut(ms.text_of({"results"}))
        concl = cut(ms.text_of({"conclusion", "discussion"}))
        methods = cut(ms.text_of({"methods"}))
        caps = cut("\n".join(f"{lab}: {txt}" for _, lab, txt in ms.captions))
        tabs = cut("\n\n".join(f"{lab}:\n{txt}" for lab, txt in ms.tables))
        prev_lines = ""
        if prev:
            prev_lines = "Previously flagged issues:\n" + "\n".join(
                f"- {u.get('location')}: {u.get('issue')}" for u in prev.get("unresolved", []))
        msg = f"""TASK: global_checks
Field: {analysis.get('field')}; type: {analysis.get('manuscript_type')}.
ABSTRACT:\n{abstract or '(not found)'}\n
METHODS (excerpt):\n{methods or '(not found)'}\n
RESULTS:\n{results or '(not found)'}\n
DISCUSSION/CONCLUSION (end):\n{concl or '(not found)'}\n
FIGURE/TABLE CAPTIONS:\n{caps or '(none found)'}\n
TABLE CONTENTS:\n{tabs or '(none found)'}\n
{prev_lines}
Check consistency between abstract, results and conclusion; statistics/methods descriptions; each table and figure
(numerical agreement with text, labels, units, legends, statistical annotations, numbering, interpretation).
Return JSON:
{{"consistency": [{{"claim": str, "location": str, "status": str, "basis": str, "note": str}}],
 "methods_stats": [{{"location": str, "issue": str, "status": str, "note": str}}],
 "figures_tables": [{{"item": "Figure 1|Table 2|...", "checks": "what was checked", "status": str, "note": str, "suggested_fix": str}}],
 "suggested_new_figures_tables": [{{"title": str, "rationale": str, "data_source": "which data in the manuscript supports it"}}],
 "research_gaps": [str],
 "previous_issues_status": [{{"issue": str, "status": "resolved|unresolved|unclear", "note": str}}]}}"""
        try:
            g = self._ask(msg)
        except Cancelled:
            raise
        except Exception as e:
            self.log(f"  global checks failed: {e}")
            g = {}
        for key in ("consistency", "methods_stats", "figures_tables"):
            g[key] = [dict(x, status=_status(x.get("status"))) for x in (g.get(key) or []) if isinstance(x, dict)]
        for key in ("suggested_new_figures_tables", "research_gaps", "previous_issues_status"):
            g[key] = g.get(key) or []
        return g

    @staticmethod
    def _figtab_code_checks(ms: Manuscript) -> list[dict]:
        caption_idx = {c[0] for c in ms.captions}
        text = " ".join(p.text for p in ms.paras if p.idx not in caption_idx and p.section != "references")
        out = []
        for kind, pat in (("Figure", r"\b(?:Fig(?:ure)?s?\.?)\s*(S?\d+)"), ("Table", r"\bTables?\s*(S?\d+)")):
            mentioned = []
            for m in re.finditer(pat, text):
                if m.group(1) not in mentioned:
                    mentioned.append(m.group(1))
            captioned = [lab.split()[1] for _, lab, _ in ms.captions if lab.startswith(kind)]
            for n in mentioned:
                if captioned and n not in captioned:
                    out.append({"item": f"{kind} {n}", "status": "Requires author confirmation",
                                "note": f"{kind} {n} is cited in the text but no caption was found.", "basis": "manuscript-internal"})
            for n in captioned:
                if n not in mentioned:
                    out.append({"item": f"{kind} {n}", "status": "Requires author confirmation",
                                "note": f"{kind} {n} has a caption but is never cited in the text.", "basis": "manuscript-internal"})
            main = [int(n) for n in mentioned if n.isdigit()]
            if main and main != sorted(main):
                out.append({"item": f"{kind} numbering", "status": "Requires author confirmation",
                            "note": f"{kind}s are first cited out of order: {main[:15]}", "basis": "manuscript-internal"})
            dup = [n for n in set(captioned) if captioned.count(n) > 1]
            for n in dup:
                out.append({"item": f"{kind} {n}", "status": "Incorrect",
                            "note": f"Two captions are numbered {kind} {n}.", "basis": "manuscript-internal"})
            if captioned and not any(o["item"].startswith(kind) for o in out):
                out.append({"item": f"{kind} numbering", "status": "Verified",
                            "note": f"{len(captioned)} {kind.lower()} caption(s); numbering and in-text citations agree.",
                            "basis": "manuscript-internal"})
        return out

    def _qc(self, input_path, orig_hash, orig_copy, edits, changelog, ms, refs, new_refs, style,
            revised_texts, figtab_code, unresolved, stats):
        qc = []
        ok = _sha(input_path) == orig_hash == _sha(orig_copy)
        qc.append(("Original manuscript preserved unchanged", "Pass" if ok else "FAIL",
                   "SHA-256 of input and preserved copy match." if ok else "Hash mismatch!"))
        applied = [r for r in changelog if r["status"] == "Applied"]
        qc.append(("Every applied edit documented in change log", "Pass" if len(applied) == len(edits) else "FAIL",
                   f"{len(edits)} edits applied, {len(applied)} logged as applied."))
        bad_results = [r for r in applied if r["section"] == "Results" and _numbers(r["original"]) != _numbers(r["revised"])]
        if self.cfg.get("protect_results_numbers", True):
            qc.append(("No numerical values changed in Results", "Pass" if not bad_results else "FAIL",
                       "Numbers compared paragraph by paragraph." + (f" {len(bad_results)} problems." if bad_results else "")))
        else:
            qc.append(("No numerical values changed in Results", "Switched off",
                       f"Results-number protection was switched off by the user; {len(bad_results)} Results "
                       "paragraph(s) had numbers changed and are flagged for review."))
        qc.append(("New citations come only from looked-up records", "Pass",
                   f"{len(new_refs)} new reference(s), each an OpenAlex record with DOI."))
        leftover = [t for t in revised_texts if "[[L" in t]
        qc.append(("No unresolved citation placeholders", "Pass" if not leftover else "FAIL", f"{len(leftover)} found."))
        body_after = "\n".join(t for p, t in zip(ms.paras, revised_texts) if p.section != "references")
        all_refs = list(refs)
        for nr in new_refs:
            rc = RefCheck(position=len(all_refs) + 1, number=nr["number"], para_idx=None, original=nr["text"])
            all_refs.append(rc)
        c2 = check_citations(body_after, all_refs, style)
        mis = len(c2["cited_not_listed"]) + len(c2["listed_not_cited"])
        qc.append(("In-text citations match the reference list (after revision)", "Pass" if mis == 0 else "Issues",
                   f"{len(c2['cited_not_listed'])} cited-not-listed, {len(c2['listed_not_cited'])} listed-not-cited "
                   f"({style} style; heuristic check)."))
        ft_bad = [x for x in figtab_code if x["status"] != "Verified"]
        qc.append(("Figure/table numbering and in-text citations", "Pass" if not ft_bad else "Issues",
                   f"{len(ft_bad)} issue(s)." if ft_bad else "Consistent."))
        qc.append(("Native Word tracked changes present", "Pass" if stats["insertions"] + stats["deletions"] else "None",
                   f"{stats['insertions']} w:ins / {stats['deletions']} w:del elements written."))
        nv = sum(1 for r in refs if r.status != "Verified")
        qc.append(("Items still unverified / needing author confirmation", "Info",
                   f"{nv} reference(s) not fully verified; {len(unresolved)} open item(s) in total. "
                   "The manuscript is therefore NOT described as fully verified." if (nv or unresolved) else
                   "All references verified; scientific claims are still model-assessed, not independently verified."))
        return qc
