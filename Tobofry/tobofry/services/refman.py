"""Reference engine: extract the reference list, match every in-text citation to its entry, renumber or convert to
any citation style, drop deleted / no-longer-cited references, add new ones, and export.

Works offline (references are parsed from their text). With the internet on, entries can be matched to Crossref
records first, which gives clean author/title/journal data for re-formatting.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field

from . import refs as R
from . import styles as S

REF_HEAD = re.compile(r"^\s*(references?|bibliography|literature cited|works cited|reference list)\s*:?\s*$", re.I)
END_HEAD = re.compile(r"^\s*(acknowledg|figure (legends?|captions?)|figures?$|tables?$|table legends?|supplementar|"
                      r"appendi|author(s')? contributions?|credit author|funding|conflicts? of interest|competing "
                      r"interests?|declaration|data availability|abbreviations|ethics|tables? and figures)", re.I)
NUM_PREFIX = re.compile(r"^\s*(?:\[(\d{1,4})\]|(\d{1,4})[.)])\s*")
NUM_GROUP = re.compile(r"\[(\s*\d{1,4}(?:\s*[-–—,;]\s*\d{1,4})*\s*)\]")
_NAME = r"[A-Z][A-Za-zÀ-ÿ'’\-]+(?:\s(?:van|von|de|der|da|di|le|la)\s[A-Z][A-Za-zÀ-ÿ'’\-]+)?"
_ITEM = re.compile(rf"(?P<a>{_NAME})(?P<etc>\s+et\s+al\.?|\s+(?:and|&)\s+{_NAME})?,?\s+(?P<y>(?:19|20)\d{{2}}[a-z]?)")
PAREN = re.compile(r"\(([^()]{0,400}?\b(?:19|20)\d{2}[a-z]?[^()]{0,200}?)\)")
NARRATIVE = re.compile(rf"(?P<a>{_NAME})(?P<etc>\s+et\s+al\.?|\s+(?:and|&)\s+{_NAME})?\s+\((?P<y>(?:19|20)\d{{2}}[a-z]?)\)")
NOT_NAMES = {"in", "since", "from", "during", "until", "by", "after", "before", "between", "january", "february",
             "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
             "the", "table", "figure", "fig", "phase", "who", "covid", "sars", "version", "see", "also", "e.g", "i.e"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", s.lower())


@dataclass
class Ref:
    idx: int                     # paragraph position in the list given
    text: str
    number: int | None = None    # number printed in the list (numeric styles)
    rec: dict = field(default_factory=dict)
    matched: bool = False        # matched to a database record (clean metadata)
    new: bool = False            # added during revision
    cited: bool = False
    deleted: bool = False
    first: int = 10 ** 9         # order of first citation

    @property
    def key(self):
        return author_year_key(self.rec, self.text)

    def label(self):
        return f"[{self.number}]" if self.number is not None else self.text[:60]


def author_year_key(rec, text=""):
    a = ""
    names = rec.get("authors") or []
    if names:
        a = re.split(r"[ ,]", str(names[0]).strip())[0]
        if "," not in str(names[0]) and len(str(names[0]).split()) > 1:
            # "Kumar A" -> Kumar ; "Anil Kumar" -> Kumar (best effort)
            parts = str(names[0]).split()
            a = parts[0] if (len(parts[-1]) <= 3 and parts[-1].isupper()) else parts[-1]
    if not a:
        m = re.match(r"\s*([A-Za-zÀ-ÿ'’\-]+)", NUM_PREFIX.sub("", text or ""))
        a = m.group(1) if m else ""
    y = str(rec.get("year") or "")
    if not y:
        m = re.search(r"\b(19|20)\d{2}[a-z]?\b", text or "")
        y = m.group(0) if m else ""
    return norm(a), y[:4]


# ----------------------------------------------------------------------------- locate and parse
def find_reference_list(texts: list[str]) -> tuple[int | None, list[int]]:
    """Index of the References heading and the indices of its entries."""
    head = None
    for i in range(len(texts) - 1, -1, -1):
        if REF_HEAD.match(texts[i] or ""):
            head = i
            break
    if head is None:
        return None, []
    entries = []
    for i in range(head + 1, len(texts)):
        t = (texts[i] or "").strip()
        if not t:
            continue
        if len(t) < 70 and END_HEAD.match(t):
            break
        looks_ref = bool(re.search(r"\b(19|20)\d{2}[a-z]?\b|doi|et al|\bvol\b|pp\.|\d+\s*[:(]\s*\d+|https?://", t, re.I))
        if len(t) > 15 and not looks_ref and entries:
            break                        # ordinary text after the list (appendix, legends): never a reference
        if len(t) > 15 and looks_ref:
            entries.append(i)
    return head, entries


def parse(texts, idxs, verify=False, email="", log=None, offline=True, progress=None) -> list[Ref]:
    out = []
    verifier = None
    if verify and not offline:
        from ..core.references import RefVerifier
        verifier = RefVerifier(email, log=log, offline=False)
    for k, i in enumerate(idxs, 1):
        t = texts[i].strip()
        m = NUM_PREFIX.match(t)
        num = int(m.group(1) or m.group(2)) if m else None
        rec, matched = None, False
        if verifier is not None:
            try:
                rc = verifier.verify(k, None, t)
                if rc.found_doi:
                    meta = verifier.crossref_doi(rc.found_doi)
                    if meta:
                        rec, matched = R.from_crossref(meta), True
            except Exception as e:  # noqa: BLE001
                if log:
                    log(f"Reference {k}: online match failed ({e}); using the text as written.")
        if rec is None:
            rec = R.from_raw(t)
        out.append(Ref(idx=i, text=t, number=num, rec=rec, matched=matched))
        if progress:
            progress(k, len(idxs))
    if out and all(r.number is None for r in out):
        pass
    return out


def body_style(texts: list[str]) -> str:
    body = "\n".join(texts)
    n_num = len(NUM_GROUP.findall(body))
    n_ay = sum(1 for m in PAREN.finditer(body) if _ITEM.search(m.group(1))) + len(NARRATIVE.findall(body))
    return "numeric" if n_num >= n_ay and n_num else ("author-date" if n_ay else "numeric")


def _expand(spec: str) -> list[int]:
    out = []
    for part in re.split(r"[,;]", spec):
        part = part.strip()
        m = re.match(r"(\d+)\s*[-–—]\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 0 < b - a < 200:
                out += list(range(a, b + 1))
            else:
                out += [a, b]
        elif part.isdigit():
            out.append(int(part))
    return out


def _compress(nums: list[int]) -> str:
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{nums[i]}–{nums[j]}")
        else:
            out += [str(n) for n in nums[i:j + 1]]
        i = j + 1
    return ",".join(out)


# ----------------------------------------------------------------------------- the engine
@dataclass
class Result:
    body: dict                    # paragraph index -> new text (only changed ones)
    entries: list                 # final reference list texts, in order
    refs: list                    # final Ref objects, in order
    removed: list                 # Ref objects dropped (deleted or never cited)
    unmatched: list               # in-text citations with no reference entry
    style: str
    source_style: str
    notes: list


def process(texts: list[str], target_style: str | None = None, new_refs: list[dict] | None = None,
            delete: set | None = None, keep_uncited: bool = False, verify=False, email="", offline=True, log=None,
            progress=None, refs: list[Ref] | None = None) -> Result:
    """texts: all paragraphs of the manuscript (current version).
    target_style: one of styles.STYLES; None keeps the manuscript's own numbering style (renumber only).
    new_refs: [{"number": n or None, "rec": {...}}] added during revision (cited in the text as [n] or author-year).
    delete: numbers or author-year keys of references the user removed; their citations are removed too."""
    log = log or (lambda m: None)
    head, idxs = find_reference_list(texts)
    body_end = head if head is not None else len(texts)
    body_idx = list(range(body_end))
    src = body_style([texts[i] for i in body_idx])
    numbered = sum(1 for i in idxs if NUM_PREFIX.match(texts[i] or ""))
    if idxs and numbered >= 0.6 * len(idxs):
        src = "numeric"                  # a numbered reference list decides it, whatever a few (Name, year) say
    elif idxs and numbered == 0 and src == "numeric" and not NUM_GROUP.search("\n".join(texts[i] for i in body_idx)):
        src = "author-date"
    if refs is None:
        refs = parse(texts, idxs, verify=verify, email=email, log=log, offline=offline, progress=progress)
    # numbers: as printed, else position
    for k, r in enumerate(refs, 1):
        if r.number is None and src == "numeric":
            r.number = k
    for nr in new_refs or []:
        rec = nr.get("rec") or {}
        r = Ref(idx=-1, text=nr.get("text") or "", number=nr.get("number"), rec=rec, matched=True, new=True)
        if not any(x.rec.get("doi") and x.rec.get("doi", "").lower() == (rec.get("doi") or "").lower() for x in refs):
            refs.append(r)
    delete = set(delete or ())
    for r in refs:
        if (r.number is not None and r.number in delete) or r.key in delete or (r.rec.get("doi") or "") in delete:
            r.deleted = True
    notes = []
    tgt = target_style
    tgt_fmt = S.STYLES[tgt][0] if tgt in S.STYLES else src
    by_num = {r.number: r for r in refs if r.number is not None}
    by_key = {}
    for r in refs:
        by_key.setdefault(r.key, []).append(r)

    def find_ay(a, y):
        cands = by_key.get((norm(a), y[:4]), [])
        if len(cands) > 1 and len(y) == 5:          # 2020a / 2020b
            k = "abcdefghij".find(y[4])
            return cands[k] if 0 <= k < len(cands) else cands[0]
        return cands[0] if cands else None

    # pass 1: which references are cited, and in which order
    order, unmatched = [], []
    counter = 0
    for i in body_idx:
        t = texts[i] or ""
        hits = []
        if src == "numeric":
            for m in NUM_GROUP.finditer(t):
                hits.append((m.start(), [by_num.get(n) or f"[{n}]" for n in _expand(m.group(1))]))
        else:
            for m in PAREN.finditer(t):
                items = [x for x in _ITEM.finditer(m.group(1)) if x.group("a").lower() not in NOT_NAMES]
                if items:
                    hits.append((m.start(), [find_ay(x.group("a"), x.group("y")) or f"{x.group('a')} {x.group('y')}"
                                             for x in items]))
            for m in NARRATIVE.finditer(t):
                if m.group("a").lower() not in NOT_NAMES:
                    hits.append((m.start(), [find_ay(m.group("a"), m.group("y")) or f"{m.group('a')} {m.group('y')}"]))
        for _, lst in sorted(hits, key=lambda h: h[0]):
            for r in lst:
                if isinstance(r, str):
                    if r not in unmatched:
                        unmatched.append(r)
                    continue
                if not r.deleted:
                    r.cited = True
                    counter += 1
                    r.first = min(r.first, counter)
                    if r not in order:
                        order.append(r)
    uncited = [r for r in refs if not r.deleted and not r.cited and not r.new]
    if uncited and len(uncited) > max(3, 0.2 * len([r for r in refs if not r.new])):
        notes.append(f"{len(uncited)} of {len(refs)} references could not be matched to citations in the text, so the "
                     "matching may be unreliable (mixed citation styles?). To be safe, no reference was removed - "
                     "check the list yourself.")
        keep_uncited = True
    removed = [r for r in refs if r.deleted or (not r.cited and not keep_uncited)]
    kept = [r for r in refs if r not in removed]
    if tgt_fmt == "author-date":
        kept.sort(key=lambda r: (r.key[0], r.key[1]))
    else:
        kept.sort(key=lambda r: r.first)
    new_no = {id(r): k for k, r in enumerate(kept, 1)}
    # letters for same author + year (2020a, 2020b) in author-date output
    if tgt_fmt == "author-date":
        groups = {}
        for r in kept:
            groups.setdefault(r.key, []).append(r)
        for g in groups.values():
            if len(g) > 1:
                for k, r in enumerate(g):
                    r.rec = dict(r.rec, year=(str(r.rec.get("year") or r.key[1])[:4] + "abcdefghij"[k]))

    # pass 2: rewrite citations in the body
    def cite_ay(lst):
        parts = []
        for r in lst:
            if tgt in S.STYLES:
                parts.append(S.in_text(r.rec, tgt).strip("()"))
            else:
                parts.append(_ay_from_text(r))
        return "(" + "; ".join(dict.fromkeys(parts)) + ")"

    def cite_num(lst):
        nums = [new_no[id(r)] for r in lst]
        return "[" + _compress(nums) + "]"

    body = {}
    for i in body_idx:
        t = texts[i] or ""
        new = t
        if src == "numeric":
            def rep(m):
                lst = []
                for n in _expand(m.group(1)):
                    r = by_num.get(n)
                    if r is None:
                        return m.group(0)                     # unknown number: leave as written (reported)
                    if r in kept:
                        lst.append(r)
                if not lst:
                    return "\x00"                             # every reference in the group was removed
                return cite_num(lst) if tgt_fmt == "numeric" else cite_ay(lst)
            new = NUM_GROUP.sub(rep, new)
        else:
            def rep_p(m):
                items = [x for x in _ITEM.finditer(m.group(1)) if x.group("a").lower() not in NOT_NAMES]
                if not items:
                    return m.group(0)
                lst, unknown = [], False
                for x in items:
                    r = find_ay(x.group("a"), x.group("y"))
                    if r is None:
                        unknown = True
                    elif r in kept:
                        lst.append(r)
                if unknown:
                    return m.group(0)
                if not lst:
                    return "\x00"
                if tgt_fmt == "numeric":
                    return cite_num(lst)
                if tgt == src_style_name(texts) or tgt is None:
                    # same author-date style: keep the author's wording, only drop removed items
                    keep_txt = [x.group(0) for x in items if find_ay(x.group("a"), x.group("y")) in lst]
                    return "(" + "; ".join(keep_txt) + ")"
                return cite_ay(lst)
            new = PAREN.sub(rep_p, new)
            if tgt_fmt == "numeric":
                def rep_n(m):
                    r = find_ay(m.group("a"), m.group("y"))
                    if r is None or r not in kept:
                        return m.group(0)
                    return f"{m.group('a')}{m.group('etc') or ''} {cite_num([r])}"
                new = NARRATIVE.sub(rep_n, new)
        new = re.sub(r"\s*\x00", "", new)
        new = re.sub(r"\s+([.,;:])", r"\1", new) if new != t else new
        if new != t:
            body[i] = new

    # reference list
    entries = []
    for k, r in enumerate(kept, 1):
        n = k if tgt_fmt == "numeric" else None
        if tgt in S.STYLES and (r.matched or r.new or tgt_fmt != src):
            try:
                txt = S.fmt_ref(r.rec, tgt, n)
            except Exception:  # noqa: BLE001
                txt = _renumber_text(r.text, n)
            if not r.matched and not r.new:
                notes.append(f"Reference {k} was re-formatted from its text (no database match) - please check it.")
        else:
            txt = _renumber_text(r.text, n, ieee=(tgt == "IEEE"))
        if n is not None and tgt in S.STYLES and not re.match(rf"^\s*(\[{n}\]|{n}[.)])", txt):
            txt = (f"[{n}] " if tgt == "IEEE" else f"{n}. ") + txt
        entries.append(txt)
        r.number = n
    if unmatched:
        notes.append("Cited in the text but not found in the reference list: " + ", ".join(map(str, unmatched[:30])))
    gone = [r for r in removed if not r.deleted]
    if gone:
        notes.append(f"{len(gone)} reference(s) are no longer cited anywhere and were left out of the list.")
    if any(r.deleted for r in removed):
        notes.append(f"{sum(1 for r in removed if r.deleted)} reference(s) were deleted at your request; their "
                     "citations were removed from the text.")
    return Result(body=body, entries=entries, refs=kept, removed=removed, unmatched=unmatched,
                  style=tgt or src, source_style=src, notes=notes)


def src_style_name(texts):
    return None


def _ay_from_text(r: Ref) -> str:
    a, y = r.key
    names = r.rec.get("authors") or []
    first = re.split(r"[ ,]", str(names[0]))[0] if names else a.title()
    return f"{first}{' et al.' if len(names) > 2 else ''}, {y or 'n.d.'}"


def _renumber_text(text, n, ieee=False):
    t = NUM_PREFIX.sub("", text).strip()
    if n is None:
        return t
    return (f"[{n}] " if ieee else f"{n}. ") + t


# ----------------------------------------------------------------------------- exports
def to_csl_json(recs):
    out = []
    for k, r in enumerate(recs, 1):
        item = {"id": f"ref{k}", "type": "article-journal", "title": r.get("title", ""),
                "container-title": r.get("journal", ""), "volume": str(r.get("volume") or ""),
                "issue": str(r.get("issue") or ""), "page": str(r.get("pages") or ""), "DOI": r.get("doi", ""),
                "URL": r.get("url", "")}
        y = re.match(r"\d{4}", str(r.get("year") or ""))
        if y:
            item["issued"] = {"date-parts": [[int(y.group(0))]]}
        auth = []
        for a in r.get("authors") or []:
            a = str(a)
            if "," in a:
                fam, giv = [x.strip() for x in a.split(",", 1)]
            else:
                p = a.split()
                fam, giv = (p[0], " ".join(p[1:])) if p and len(p[-1]) <= 3 else (p[-1] if p else a, " ".join(p[:-1]))
            auth.append({"family": fam, "given": giv})
        item["author"] = auth
        out.append(item)
    return json.dumps(out, indent=2, ensure_ascii=False)


EXPORTS = {"RIS (EndNote, Zotero, Mendeley)": ".ris", "BibTeX (LaTeX, JabRef)": ".bib",
           "EndNote XML": ".xml", "CSL-JSON (Zotero, Pandoc)": ".json", "Formatted list (Word)": ".docx",
           "Formatted list (text)": ".txt"}


def export(result: Result, folder, base="references", formats=None):
    """Write the final reference list in every chosen format. Returns the files."""
    from pathlib import Path
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    recs = [r.rec for r in result.refs]
    files = []
    for name, ext in EXPORTS.items():
        if formats and name not in formats and ext not in formats:
            continue
        p = folder / f"{base}{ext}"
        if ext == ".ris":
            p.write_text(R.to_ris(recs), encoding="utf-8")
        elif ext == ".bib":
            p.write_text(R.to_bibtex(recs), encoding="utf-8")
        elif ext == ".xml":
            p.write_text(R.to_endnote_xml(recs), encoding="utf-8")
        elif ext == ".json":
            p.write_text(to_csl_json(recs), encoding="utf-8")
        elif ext == ".txt":
            p.write_text("\n".join(result.entries), encoding="utf-8")
        elif ext == ".docx":
            from docx import Document
            d = Document()
            d.add_heading(f"References ({result.style})", 1)
            for e in result.entries:
                d.add_paragraph(e)
            if result.removed:
                d.add_heading("Left out of the final list", 2)
                for r in result.removed:
                    d.add_paragraph(("Deleted: " if r.deleted else "Not cited: ") + r.text)
            if result.notes:
                d.add_heading("Notes", 2)
                for n in result.notes:
                    d.add_paragraph(n)
            d.save(str(p))
        files.append(p)
    return files
