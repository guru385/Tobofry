"""Reference-by-reference verification against Crossref and OpenAlex, and in-text citation checks."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from urllib.parse import quote

import requests

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)
NUM_PREFIX_RE = re.compile(r"^\s*\[?(\d{1,3})[\].)]?\s+")
UA = "Tobofry/1.0 (desktop research app)"


def clean_doi(d: str) -> str:
    d = d.strip().rstrip(".,;)]}>")
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", d, flags=re.I)
    return d.lower()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def title_match(title: str, entry: str) -> float:
    nt, ne = norm(title), norm(entry)
    if not nt:
        return 0.0
    if nt in ne:
        return 1.0
    m = SequenceMatcher(None, nt, ne, autojunk=False).find_longest_match(0, len(nt), 0, len(ne))
    # also token overlap
    tt = set(nt.split())
    overlap = len(tt & set(ne.split())) / max(1, len(tt))
    return max(m.size / len(nt), overlap * 0.95)


@dataclass
class RefCheck:
    position: int                  # 1-based order in reference list
    number: int | None             # printed number, if any
    para_idx: int | None
    original: str
    doi: str = ""
    status: str = "Not verified"   # Verified | Partially verified | Not verified | Incorrect | Requires author confirmation
    basis: str = "Independent (Crossref/OpenAlex)"
    issues: list[str] = field(default_factory=list)
    found_title: str = ""
    found_doi: str = ""
    retracted: bool = False
    correction_notice: bool = False
    suggested: str = ""
    url: str = ""

    @property
    def label(self):
        return f"[{self.number}]" if self.number is not None else f"#{self.position}"


def split_reference_entries(ref_paras) -> list[tuple[int | None, str]]:
    """Return (para_idx, text) entries; splits PDF blocks that contain several numbered refs."""
    out = []
    for p in ref_paras:
        if p.is_heading or not p.text.strip():
            continue
        t = p.text.strip()
        parts = re.split(r"\s(?=\[\d{1,3}\]\s)", t)
        if len(parts) == 1:
            parts = re.split(r"(?<=[.\]])\s(?=\d{1,3}\.\s+[A-Z])", t)
        for part in parts:
            if len(part.strip()) > 15:
                out.append((p.idx, part.strip()))
    return out


def format_reference(meta: dict, number: int | None = None) -> str:
    authors = []
    for a in meta.get("author", [])[:6]:
        fam = a.get("family") or a.get("name") or ""
        giv = "".join(w[0] for w in re.split(r"[\s\-]+", a.get("given", "")) if w)
        authors.append(f"{fam} {giv}".strip())
    if len(meta.get("author", [])) > 6:
        authors.append("et al.")
    year = _year(meta) or "n.d."
    title = (meta.get("title") or [""])[0]
    journal = (meta.get("container-title") or [""])[0]
    vol, iss, pages = meta.get("volume", ""), meta.get("issue", ""), meta.get("page", "") or meta.get("article-number", "")
    s = f"{', '.join(authors)} ({year}). {title}. {journal}"
    if vol:
        s += f", {vol}"
        if iss:
            s += f"({iss})"
    if pages:
        s += f", {pages}"
    s += f". https://doi.org/{meta.get('DOI', '').lower()}"
    s = re.sub(r"<[^>]+>", "", s)
    return (f"[{number}] " if number is not None else "") + s


def _year(meta) -> str:
    for k in ("published-print", "published-online", "issued", "created"):
        try:
            y = meta[k]["date-parts"][0][0]
            if y:
                return str(y)
        except Exception:
            continue
    return ""


class RefVerifier:
    def __init__(self, email: str = "", log=None, session=None, offline=False):
        self.email = email
        self.log = log or (lambda *_: None)
        self.s = session or requests.Session()
        self.s.headers["User-Agent"] = UA + (f" mailto:{email}" if email else "")
        self.offline = offline
        self.network_ok = True

    # --------------------------------------------------------------- lookups
    def _get(self, url, params=None):
        if self.offline:
            raise ConnectionError("offline mode")
        params = dict(params or {})
        if self.email:
            params["mailto"] = self.email
        for attempt in range(3):
            try:
                r = self.s.get(url, params=params, timeout=30)
            except requests.RequestException as e:
                if attempt == 2:
                    raise ConnectionError(str(e))
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 404:
                return None
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        raise ConnectionError(f"HTTP error for {url}")

    def crossref_doi(self, doi):
        j = self._get(f"https://api.crossref.org/works/{quote(doi, safe='/')}")
        return j and j.get("message")

    def crossref_search(self, text):
        q = re.sub(r"https?://\S+", " ", text)[:400]
        j = self._get("https://api.crossref.org/works", {"query.bibliographic": q, "rows": 3})
        return (j or {}).get("message", {}).get("items", [])

    def openalex_doi(self, doi):
        return self._get(f"https://api.openalex.org/works/https://doi.org/{quote(doi, safe='/')}")

    # --------------------------------------------------------------- verify
    def verify(self, position, para_idx, entry) -> RefCheck:
        num_m = NUM_PREFIX_RE.match(entry)
        rc = RefCheck(position=position, number=int(num_m.group(1)) if num_m else None,
                      para_idx=para_idx, original=entry)
        m = DOI_RE.search(entry)
        rc.doi = clean_doi(m.group(0)) if m else ""
        meta = None
        try:
            if rc.doi:
                meta = self.crossref_doi(rc.doi)
                if meta is None:
                    rc.issues.append("DOI not found in Crossref (it may be a DataCite/other DOI, or mistyped).")
            if meta is None:
                best, best_score = None, 0.0
                for item in self.crossref_search(entry):
                    sc = title_match((item.get("title") or [""])[0], entry)
                    if sc > best_score:
                        best, best_score = item, sc
                if best is not None and best_score >= 0.85:
                    meta = best
                    if rc.doi:
                        rc.issues.append(f"Cited DOI appears wrong; the matching record has DOI {best.get('DOI','').lower()}.")
                    else:
                        rc.issues.append(f"DOI missing; matching record DOI: {best.get('DOI','').lower()}.")
        except ConnectionError as e:
            self.network_ok = False
            rc.status = "Not verified"
            rc.issues.append(f"Online lookup failed ({e}).")
            return rc

        if meta is None:
            rc.status = "Not verified"
            if not rc.issues:
                rc.issues.append("No matching record found in Crossref (could be a book, report, preprint, "
                                 "website or a fabricated/incorrect citation). Check manually.")
            return rc

        rc.found_title = re.sub(r"<[^>]+>", "", (meta.get("title") or [""])[0])
        rc.found_doi = (meta.get("DOI") or "").lower()
        rc.url = f"https://doi.org/{rc.found_doi}" if rc.found_doi else ""
        score = title_match(rc.found_title, entry)
        mismatches = []
        if score < 0.85:
            mismatches.append(f"Title differs from the DOI record ('{rc.found_title[:120]}').")
        year = _year(meta)
        years_in_entry = re.findall(r"\b(19\d{2}|20\d{2})\b", entry)
        if year and years_in_entry and year not in years_in_entry:
            # online-first vs print year differences are common
            alt = {_year({k: meta.get(k)}) for k in ("published-online", "published-print", "issued") if meta.get(k)}
            if not (alt & set(years_in_entry)):
                mismatches.append(f"Year {years_in_entry[0]} vs record {year}.")
        fam = ((meta.get("author") or [{}])[0].get("family") or "")
        if fam and norm(fam) and norm(fam) not in norm(entry):
            mismatches.append(f"First author '{fam}' not found in the entry.")
        journal = (meta.get("container-title") or [""])[0]
        short = (meta.get("short-container-title") or [""])[0]
        if journal and title_match(journal, entry) < 0.8 and (not short or title_match(short, entry) < 0.8):
            mismatches.append(f"Journal may differ (record: {journal}).")
        vol = str(meta.get("volume") or "")
        if vol and not re.search(rf"\b{re.escape(vol)}\b", entry):
            mismatches.append(f"Volume {vol} not found in entry.")
        page = str(meta.get("page") or meta.get("article-number") or "")
        first_page = page.split("-")[0].split("–")[0]
        if first_page and not re.search(rf"\b{re.escape(first_page)}\b", entry):
            mismatches.append(f"Pages/article number {page} not found in entry.")
        rc.issues.extend(mismatches)

        # retractions / corrections
        for upd in (meta.get("updated-by") or []) + (meta.get("update-to") or []):
            t = (upd.get("type") or upd.get("update-type") or "").lower()
            if "retract" in t or "withdraw" in t:
                rc.retracted = True
            elif t in ("correction", "erratum", "corrigendum", "expression_of_concern", "expression-of-concern"):
                rc.correction_notice = True
                rc.issues.append(f"A {t.replace('_', ' ')} notice is linked to this article.")
        if rc.found_title.lower().startswith(("retracted", "retraction")):
            rc.retracted = True
        try:
            oa = self.openalex_doi(rc.found_doi) if rc.found_doi else None
            if oa and oa.get("is_retracted"):
                rc.retracted = True
        except ConnectionError:
            rc.issues.append("OpenAlex retraction check could not be completed.")
        if rc.retracted:
            rc.issues.insert(0, "RETRACTED article - remove or justify the citation.")

        rc.suggested = format_reference(meta, rc.number)
        if rc.retracted:
            rc.status = "Incorrect"
        elif score < 0.85:
            rc.status = "Requires author confirmation"
        elif mismatches:
            rc.status = "Partially verified"
        else:
            rc.status = "Verified"
        return rc

    def verify_all(self, entries, progress=None, cancel=None) -> list[RefCheck]:
        out = []
        for i, (pidx, text) in enumerate(entries, 1):
            if cancel and cancel.is_set():
                break
            if progress:
                progress(i, len(entries))
            out.append(self.verify(i, pidx, text))
            if not self.network_ok and i >= 2 and all("lookup failed" in " ".join(r.issues) for r in out):
                self.log("  online lookups are failing - remaining references marked 'Not verified'.")
                for j, (p2, t2) in enumerate(entries[i:], i + 1):
                    rc = RefCheck(position=j, number=None, para_idx=p2, original=t2)
                    m = NUM_PREFIX_RE.match(t2)
                    rc.number = int(m.group(1)) if m else None
                    rc.issues.append("Online lookup skipped (network unavailable).")
                    out.append(rc)
                break
            time.sleep(0.05)
        return out


# ------------------------------------------------------------------ in-text citations
_NOT_NAMES = set("""january february march april may june july august september october november december
in since by from during until before after of the and between year years since circa table figure fig
spring summer autumn fall winter covid sars who version release""".split())


def _expand(spec: str) -> set[int]:
    nums = set()
    for part in re.split(r"[,;]", spec):
        part = part.strip()
        m = re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if 0 < a <= b and b - a < 200:
                nums.update(range(a, b + 1))
        elif part.isdigit():
            nums.add(int(part))
    return nums


def detect_style(body_text: str) -> str:
    numeric = len(re.findall(r"\[\d+(?:\s*[-–,;]\s*\d+)*\]", body_text))
    author_year = len(re.findall(r"\(([A-Z][A-Za-z'\-]+)(?: et al\.?| and | & )?[^()]{0,40}?,? (19|20)\d{2}[a-z]?\)", body_text))
    return "numeric" if numeric >= author_year else "author-year"


def check_citations(body_text: str, refs: list[RefCheck], style: str) -> dict:
    res = {"style": style, "cited_not_listed": [], "listed_not_cited": [], "order_note": ""}
    if not refs:
        return res
    if style == "numeric":
        order, cited = [], set()
        for m in re.finditer(r"\[(\d+(?:\s*[-–—,;]\s*\d+)*)\]", body_text):
            for n in sorted(_expand(m.group(1))):
                if n not in cited:
                    order.append(n)
                cited.add(n)
        numbers = {r.number if r.number is not None else r.position for r in refs}
        res["cited_not_listed"] = [f"[{n}]" for n in sorted(cited - numbers)]
        res["listed_not_cited"] = [f"[{n}]" for n in sorted(numbers - cited)]
        if order and order != sorted(order):
            first_bad = next(n for i, n in enumerate(order) if i and n < order[i - 1])
            res["order_note"] = (f"References are not numbered in order of first citation "
                                 f"(e.g. [{first_bad}] first appears after a higher number). "
                                 "Check the journal's style.")
    else:
        body_n = norm(body_text)
        keys = []
        for r in refs:
            t = NUM_PREFIX_RE.sub("", r.original)
            surname = re.match(r"\s*([A-Za-zÀ-ɏ'\-]+)", t)
            year = re.search(r"\b(19|20)\d{2}[a-z]?\b", t)
            if surname and year:
                keys.append((norm(surname.group(1)), year.group(0), r.label))
                pat = rf"\b{re.escape(norm(surname.group(1)))}\b.{{0,60}}?\b{year.group(0)}\b"
                if not re.search(pat, body_n):
                    res["listed_not_cited"].append(f"{surname.group(1)} {year.group(0)}")
        for m in re.finditer(r"([A-Z][A-Za-z'\-]+)(?: et al\.?| and [A-Z][A-Za-z'\-]+| & [A-Z][A-Za-z'\-]+)?,?\s+((?:19|20)\d{2}[a-z]?)", body_text):
            s, y = norm(m.group(1)), m.group(2)
            if s in _NOT_NAMES:
                continue
            if not any(k[0] == s and k[1] == y for k in keys):
                item = f"{m.group(1)} {y}"
                if item not in res["cited_not_listed"]:
                    res["cited_not_listed"].append(item)
        res["cited_not_listed"] = res["cited_not_listed"][:100]
    return res
