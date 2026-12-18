"""Evidence review: finds statements that need a reference, newer evidence or correction, proposes verified new
references (with DOI links) and draft revised statements, and grades how critical each revision is.

New references come only from real database records (OpenAlex, PubMed, Crossref, Europe PMC, or the project's
saved literature) and their DOIs are re-checked with Crossref. The AI (optional) may only cite those records and
may not introduce numbers that are not in the original sentence or the cited abstracts."""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

from . import http, integrity, lit

SEVERITY = ["Critical", "Major", "Minor", "Optional"]
SEV_COLOUR = {"Critical": "#c62828", "Major": "#ef6c00", "Minor": "#1565c0", "Optional": "#757575"}
SEV_BG = {"Critical": "#ffcdd2", "Major": "#ffe0b2", "Minor": "#bbdefb", "Optional": "#eeeeee"}
ACTIONS = {"add_citation": "Add a reference", "update": "Update with newer evidence", "outdated": "Possibly outdated",
           "contradicted": "Newer evidence disagrees", "retracted": "Cited paper retracted / corrected",
           "add_information": "Add new information", "delete": "Consider deleting", "overstated": "Overstated claim"}

CLAIM_CUES = re.compile(r"\b(has|have) been (shown|reported|demonstrated|found|suggested|associated)|\bstudies\b|"
                        r"\b(is|are) (known|associated|linked|considered|thought|believed|reported)\b|\bevidence\b|"
                        r"\bprevious(ly)?\b|\brecent(ly)?\b|\bto date\b|\bno (study|studies|data|report)\b|"
                        r"\bfirst (study|report|time)\b|\bnovel\b|\bincreasing(ly)?\b|\bprevalence\b|\bincidence\b|"
                        r"\bworldwide\b|\bglobal(ly)?\b|\bremain(s)? (unclear|unknown|poorly)\b|\bcommonly\b|"
                        r"\bwidely\b|\bmajor\b|\bleading cause\b|\bestimated\b|\bmillion\b|\bper ?cent|%", re.I)
RECENCY_CUES = re.compile(r"\b(recent(ly)?|to date|currently|so far|no (study|studies|data|report)|first|latest|"
                          r"emerging|new(ly)?|state of the art|until now)\b", re.I)
OVERSTATE = re.compile(r"\b(prove[sd]?|proof|always|never|all (patients|studies|cases)|undoubtedly|"
                       r"definitively|cure[sd]?)\b", re.I)
NUM_CIT = re.compile(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]")
AY_CIT = re.compile(r"\(([A-Z][A-Za-z'\-]+(?:\s+(?:et al\.|and|&)\s*[A-Z]?[A-Za-z'\-]*)?),?\s+((?:19|20)\d{2})[a-z]?"
                    r"(?:;[^)]*)?\)")
STOP = set("""a an the of in on at to for from by with and or but is are was were be been being this that these those
it its as into than then thus also which who whom whose such may might can could would should has have had not no
we our they their there here very more most less least many much some any each other both between within among about
over under after before during while however although because since therefore study studies shown reported found
associated known used using based results result data analysis effect effects role important significant significantly
increase increased decrease decreased high higher low lower new recent recently previous previously current currently
""".split())


@dataclass
class Suggestion:
    para: int
    start: int
    end: int
    original: str
    action: str
    severity: str
    reason: str
    revised: str = ""
    refs: list = field(default_factory=list)          # candidate records (dicts) cited by the revision
    candidates: list = field(default_factory=list)    # all records found for this statement
    status: str = "open"
    source: str = "rules"                             # rules | ai

    @property
    def rank(self):
        return SEVERITY.index(self.severity) if self.severity in SEVERITY else 9


# ======================================================================= document structure
def sections_of(paras):
    from ..core.extract import classify_heading
    cur, out = "Body", []
    for t in paras:
        h = classify_heading(t) if len(t) < 80 else None
        if h:
            cur = h
        out.append(cur)
    return out


def reference_entries(paras):
    """Reference list paragraphs: {number or index: text}, plus the index of the last reference paragraph."""
    idx = None
    for i, t in enumerate(paras):
        if re.match(r"^\s*(references|bibliography|literature cited|works cited)\s*$", t, re.I):
            idx = i
    if idx is None:
        return {}, None
    entries, last = {}, idx
    for i in range(idx + 1, len(paras)):
        t = paras[i].strip()
        if not t:
            continue
        if len(t) < 60 and re.match(r"^(appendix|supplementary|figure|table|acknowledg)", t, re.I):
            break
        m = re.match(r"^\s*\[?(\d{1,3})[\].)]\s*", t)
        entries[int(m.group(1)) if m else len(entries) + 1] = t
        last = i
    return entries, last


def citation_style(paras):
    body = " ".join(paras)
    return "numeric" if len(NUM_CIT.findall(body)) >= len(AY_CIT.findall(body)) else "author-year"


def _cited_numbers(spec):
    out = set()
    for part in re.split(r"\s*,\s*", spec):
        m = re.match(r"(\d+)\s*[-–]\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out |= set(range(a, b + 1)) if 0 < b - a < 50 else {a, b}
        elif part.strip().isdigit():
            out.add(int(part))
    return out


def _years(text):
    return [int(y) for y in re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", text)]


def keywords(sentence, n=6):
    from .language import _speller1 as _speller
    s = NUM_CIT.sub(" ", AY_CIT.sub(" ", sentence))
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", s) if w.lower() not in STOP]
    sp = _speller()
    ranked = sorted(dict.fromkeys(words), key=lambda w: sp.word_usage_frequency(w.lower()) or 0.0)
    return ranked[:n]


# ======================================================================= finding statements to review
def find_claims(paras, max_claims=60, scope=None):
    """Statements worth checking against the literature, most important first."""
    from .language import sentences
    secs = sections_of(paras)
    refs, last = reference_entries(paras)
    ref_start = min([i for i, t in enumerate(paras) if re.match(r"^\s*(references|bibliography)\s*$", t, re.I)]
                    or [len(paras)])
    out = []
    for pi, t in enumerate(paras):
        if pi >= ref_start or (scope is not None and pi not in scope) or len(t) < 40:
            continue
        sec = (secs[pi] or "body").lower()
        if sec in ("methods", "materials", "materials and methods", "acknowledgements", "acknowledgments",
                   "references") and scope is None:
            continue
        for s, e in sentences(t):
            sent = t[s:e].strip()
            if len(sent.split()) < 6:
                continue
            cites = NUM_CIT.findall(sent)
            ay = AY_CIT.findall(sent)
            score = len(CLAIM_CUES.findall(sent)) * 2 + (3 if sec in ("introduction", "background", "discussion",
                                                                      "abstract", "conclusion", "conclusions") else 0)
            score += 3 if RECENCY_CUES.search(sent) else 0
            score += 2 if OVERSTATE.search(sent) else 0
            score += 2 if not cites and not ay and CLAIM_CUES.search(sent) else 0
            if sec == "results" and not RECENCY_CUES.search(sent):
                score -= 3
            if score < 3:
                continue
            years = []
            for spec in cites:
                for n in _cited_numbers(spec):
                    years += _years(refs.get(n, ""))
            years += [int(y) for _, y in ay]
            out.append({"para": pi, "start": s, "end": e, "text": sent, "section": sec.title(), "score": score,
                        "cited": bool(cites or ay), "cited_years": years,
                        "cited_numbers": sorted({n for spec in cites for n in _cited_numbers(spec)})})
    out.sort(key=lambda c: -c["score"])
    return out[:max_claims]


# ======================================================================= literature
def search_candidates(claim, years_back=5, db=None, project_id=None, per_source=5, log=None):
    """Recent records for a statement: online databases, or the project's saved literature when offline."""
    kws = keywords(claim["text"])
    if not kws:
        return []
    y1 = _dt.date.today().year
    y0 = y1 - years_back
    recs = []
    if not http.OFFLINE:
        q = " ".join(kws[:5])
        try:
            recs, _ = lit.search(q, ["openalex", "pubmed", "crossref"], y0, y1, per_source=per_source, log=log)
        except Exception as e:
            if log:
                log(f"search failed: {e}")
    if db is not None and project_id:
        for r in db.list_lit(project_id):
            text = f"{r.get('title', '')} {r.get('abstract', '')}".lower()
            hits = sum(1 for k in kws if k.lower() in text)
            if hits >= max(2, len(kws) // 2):
                recs.append(r)
    kl = [k.lower() for k in kws]

    def rel(r):
        t = f"{r.get('title', '')} {r.get('abstract', '')}".lower()
        return sum(1 for k in kl if k in t) + (0.5 if r.get("abstract") else 0) + (int(r.get("year") or 0) - y0) * 0.05
    seen, out = set(), []
    for r in sorted(recs, key=rel, reverse=True):
        key = (r.get("doi") or r.get("title", "")).lower()
        if not key or key in seen or not r.get("doi"):
            continue
        seen.add(key)
        if rel(r) >= 2:
            out.append(r)
    return out[:6]


def verify_doi(rec):
    """Re-check a record's DOI with Crossref (title must match). Adds 'verified' and Crossref metadata."""
    from ..core.references import clean_doi, title_match
    doi = clean_doi(rec.get("doi", ""))
    rec["doi"] = doi
    try:
        meta = http.get_json(f"https://api.crossref.org/works/{doi}").get("message", {})
        t = (meta.get("title") or [""])[0]
        rec["verified"] = bool(t) and title_match(rec.get("title", ""), t) >= 0.6
        rec["meta"] = meta
    except Exception:
        rec["verified"] = False
    return rec


# ======================================================================= suggestions
def rule_suggestions(claim, cands, retracted=None):
    """Suggestions without AI."""
    out = []
    now = _dt.date.today().year
    sent = claim["text"]
    p, s, e = claim["para"], claim["start"], claim["end"]
    if retracted:
        for n, status in retracted:
            out.append(Suggestion(p, s, e, sent, "retracted", "Critical",
                                  f"Reference [{n}] cited here is marked: {status}. Remove or replace it and re-check "
                                  "the statement.", "", [], cands))
    newer = [c for c in cands if int(c.get("year") or 0) >= now - 5]
    if not claim["cited"] and CLAIM_CUES.search(sent):
        out.append(Suggestion(p, s, e, sent, "add_citation", "Major",
                              "This statement presents a fact or finding without a reference.",
                              _with_marker(sent, 1) if newer else "", newer[:2], cands))
    elif claim["cited"] and claim["cited_years"] and newer:
        newest = max(claim["cited_years"])
        if RECENCY_CUES.search(sent) and newest < now - 4:
            out.append(Suggestion(p, s, e, sent, "outdated", "Major",
                                  f"Says 'recent', 'to date' or 'first', but the newest reference cited is from {newest}. "
                                  "Newer studies exist on this topic, so the statement may no longer be true. Read the "
                                  "papers below and rewrite it (or turn on AI drafting).", "", newer[:2], cands))
        elif newest < now - 8:
            out.append(Suggestion(p, s, e, sent, "update", "Minor",
                                  f"The newest reference cited is from {newest}. Consider adding recent evidence.",
                                  _with_marker(sent, 1), newer[:1], cands))
    if OVERSTATE.search(sent):
        m = OVERSTATE.search(sent)
        out.append(Suggestion(p, s, e, sent, "overstated", "Minor",
                              f"'{m.group(0)}' may overstate what the evidence shows. Consider softer wording.",
                              "", [], cands))
    return out


def _with_marker(sent, n):
    """Insert a citation placeholder before the final full stop."""
    body = sent.rstrip()
    end = body[-1] if body and body[-1] in ".!?" else ""
    core = body[:-1] if end else body
    return f"{core} [C{n}]{end}"


AI_SYSTEM = ("You are a meticulous scientific editor checking statements in a research manuscript against the "
             "literature records provided. You never invent references, numbers or findings.")


def ai_suggestions(client, claim, cands, log=None):
    """Ask the AI to judge one statement against real candidate records."""
    from ..core.providers import chat_json
    items = []
    for i, c in enumerate(cands, 1):
        items.append(f"[C{i}] {c.get('title', '')} ({c.get('year', '')}), {c.get('journal', '')}. "
                     f"Abstract: {(c.get('abstract') or 'not available')[:700]}")
    prompt = (f"STATEMENT (section: {claim['section']}): {claim['text']}\n"
              f"It currently {'has' if claim['cited'] else 'has NO'} citations"
              + (f" (newest cited year {max(claim['cited_years'])})" if claim["cited_years"] else "") + ".\n\n"
              "CANDIDATE RECORDS:\n" + ("\n".join(items) or "none") + "\n\n"
              "Decide what revision, if any, the statement needs. Possible actions: add_citation, update, outdated, "
              "contradicted, add_information, delete, overstated, none. Severity: Critical (wrong, retracted or "
              "contradicted - must fix), Major (unsupported or outdated - should fix), Minor (could be improved), "
              "Optional.\nRules: cite ONLY the candidate records above, using markers like [C1]. Use a record only if "
              "its title/abstract directly supports the revised wording. Do not add any number that is not in the "
              "statement or in a cited abstract. Keep the author's existing citations unchanged. Keep the revised "
              "statement close to the original style. If nothing is needed, return action none.\n"
              'Return JSON {"suggestions":[{"action":str,"severity":str,"reason":str,'
              '"revised_text":str,"cite":[str]}]}')
    data = chat_json(client, AI_SYSTEM, prompt, log=log) or {}
    out = []
    for g in data.get("suggestions", [])[:3]:
        act = (g.get("action") or "none").strip().lower()
        if act == "none" or act not in ACTIONS:
            continue
        sev = (g.get("severity") or "Minor").strip().capitalize()
        sev = sev if sev in SEVERITY else "Minor"
        ids = [int(x.strip("[]C ")) for x in g.get("cite", []) if str(x).strip("[]C ").isdigit()]
        ids = [i for i in ids if 1 <= i <= len(cands)]
        rev = (g.get("revised_text") or "").strip()
        # every marker in the text must point to a real candidate
        for m in set(re.findall(r"\[C(\d+)\]", rev)):
            if not (1 <= int(m) <= len(cands)):
                rev = rev.replace(f"[C{m}]", "")
            elif int(m) not in ids:
                ids.append(int(m))
        allowed = set(re.findall(r"\d+(?:\.\d+)?", claim["text"]))
        for i in ids:
            allowed |= set(re.findall(r"\d+(?:\.\d+)?", (cands[i - 1].get("abstract") or "") + " " +
                                      str(cands[i - 1].get("year", ""))))
        allowed |= {str(i) for i in range(1, 10)}
        bad = [n for n in re.findall(r"(?<![C\d])\d+(?:\.\d+)?", rev) if n not in allowed]
        reason = (g.get("reason") or "").strip()
        if bad:
            reason += f"  [Tobofry removed the draft: it contained numbers not found in the sources: {', '.join(bad[:5])}]"
            rev = ""
        # renumber markers in order of the cited list
        refs = []
        for k, i in enumerate(ids, 1):
            rev = rev.replace(f"[C{i}]", f"[@@{k}]")
            refs.append(cands[i - 1])
        rev = re.sub(r"\[@@(\d+)\]", r"[C\1]", rev)
        out.append(Suggestion(claim["para"], claim["start"], claim["end"], claim["text"], act, sev, reason, rev, refs,
                              cands, source="ai"))
    return out


def review(paras, client=None, db=None, project_id=None, years_back=5, max_claims=40, scope=None, log=None,
           cancel=None):
    """Full evidence review. Returns suggestions sorted by severity, then position."""
    log = log or (lambda *_: None)
    claims = find_claims(paras, max_claims=max_claims, scope=scope)
    log(f"{len(claims)} statements selected for checking.")
    refs, _ = reference_entries(paras)
    retracted_by_num = {}
    if not http.OFFLINE:
        dois = {}
        for n, t in refs.items():
            m = re.search(r"10\.\d{4,9}/[^\s,;\]]+", t)
            if m:
                dois[m.group(0).rstrip(".")] = n
        if dois:
            log(f"Checking {len(dois)} cited DOIs for retractions and corrections...")
            for r in integrity.check_retractions(list(dois)):
                if r["serious"]:
                    num = dois.get(r["doi"]) or next((v for k, v in dois.items() if k.lower() == r["doi"]), None)
                    if num:
                        retracted_by_num[num] = r["status"]
    out = []
    for k, c in enumerate(claims, 1):
        if cancel and cancel():
            break
        log(f"[{k}/{len(claims)}] {c['text'][:90]}...")
        cands = search_candidates(c, years_back, db, project_id, log=log)
        retr = [(n, retracted_by_num[n]) for n in c["cited_numbers"] if n in retracted_by_num]
        sugg = []
        if client is not None and cands:
            try:
                sugg = ai_suggestions(client, c, cands, log=log)
            except Exception as e:
                log(f"  AI step failed ({e}); using built-in rules.")
        if retr:
            sugg = [g for g in sugg if g.action != "retracted"]
            sugg = rule_suggestions(dict(c, cited=True, cited_years=[]), [], retracted=retr)[:len(retr)] + sugg
        if not sugg:
            sugg = rule_suggestions(c, cands)
        for g in sugg:
            for r in g.refs:
                if "verified" not in r:
                    verify_doi(r)
            g.refs = [r for r in g.refs if r.get("verified")] if not http.OFFLINE else g.refs
            if g.revised and not g.refs and "[C" in g.revised:
                g.revised = re.sub(r"\s*\[C\d+\]", "", g.revised)
        out += sugg
    out.sort(key=lambda g: (g.rank, g.para, g.start))
    return out


# ======================================================================= turning markers into citations
def surname(rec):
    a = rec.get("authors") or []
    if isinstance(a, str):
        a = [a]
    first = (a[0] if a else "").strip()
    fam = first.split(",")[0] if "," in first else (first.split()[-1] if first.split() else "Anonymous")
    return fam + (" et al." if len(a) > 2 else (f" and {a[1].split(',')[0] if ',' in a[1] else a[1].split()[-1]}"
                                                 if len(a) == 2 and a[1].split() else ""))


def format_new_reference(rec, number=None):
    from ..core.references import format_reference
    meta = rec.get("meta")
    if meta:
        return format_reference(meta, number)
    s = f"{'; '.join(rec.get('authors', [])[:6]) if isinstance(rec.get('authors'), list) else rec.get('authors', '')} " \
        f"({rec.get('year', 'n.d.')}). {rec.get('title', '')}. {rec.get('journal', '')}. https://doi.org/{rec.get('doi', '')}"
    return (f"[{number}] " if number is not None else "") + s


def resolve_markers(text, refs, style, numbering):
    """Replace [C1].. with real citations. numbering: dict doi -> number (updated for new refs)."""
    def rep(m):
        i = int(m.group(1))
        if not (1 <= i <= len(refs)):
            return ""
        r = refs[i - 1]
        if style == "numeric":
            key = r.get("doi", "").lower()
            if key not in numbering:
                numbering[key] = max(numbering.values() or [0]) + 1
            return f"[{numbering[key]}]"
        return f"({surname(r)}, {r.get('year', 'n.d.')})"
    text = re.sub(r"\[C(\d+)\]", rep, text)
    return re.sub(r"\]\s*\[", ", ", text) if style == "numeric" else text


def diff_html(a, b):
    from difflib import SequenceMatcher
    ta, tb = re.findall(r"\w+|[^\w\s]|\s+", a), re.findall(r"\w+|[^\w\s]|\s+", b)
    out = []
    esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa
    for op, i1, i2, j1, j2 in SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if op == "equal":
            out.append(esc("".join(ta[i1:i2])))
        if op in ("delete", "replace"):
            out.append(f"<span style='color:#c62828;text-decoration:line-through'>{esc(''.join(ta[i1:i2]))}</span>")
        if op in ("insert", "replace"):
            out.append(f"<span style='color:#2e7d32;background:#e8f5e9;font-weight:bold'>{esc(''.join(tb[j1:j2]))}</span>")
    return "".join(out)
