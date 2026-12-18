"""Reference styles: 9 built-in formatters plus automatic detection of a journal's style
from the Citation Style Language (CSL) repository on GitHub."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from . import http

STYLES = {
    # name: (citation format, short description)
    "Vancouver": ("numeric", "Medicine and life sciences (ICMJE/NLM)"),
    "AMA": ("numeric", "American Medical Association journals"),
    "IEEE": ("numeric", "Engineering and computing"),
    "Nature": ("numeric", "Nature portfolio and many multidisciplinary journals"),
    "ACS": ("numeric", "American Chemical Society journals"),
    "APA 7": ("author-date", "Psychology, education, social sciences"),
    "Harvard": ("author-date", "Many Elsevier/Springer author-date journals"),
    "Chicago author-date": ("author-date", "Humanities and social sciences"),
    "Cell": ("author-date", "Cell Press journals"),
}

# CSL parent style slug fragments -> built-in style
CSL_MAP = [
    ("apa", "APA 7"), ("american-medical-association", "AMA"), ("ieee", "IEEE"), ("nature", "Nature"),
    ("american-chemical-society", "ACS"), ("chicago", "Chicago author-date"), ("cell", "Cell"),
    ("harvard", "Harvard"), ("springer-basic-author-date", "Harvard"), ("elsevier-with-titles", "Vancouver"),
    ("elsevier-vancouver", "Vancouver"), ("springer-basic-brackets", "Vancouver"), ("springer-vancouver", "Vancouver"),
    ("vancouver", "Vancouver"), ("national-library-of-medicine", "Vancouver"), ("bmc", "Vancouver"),
    ("plos", "Vancouver"), ("frontiers", "Harvard"), ("mdpi", "ACS"), ("multidisciplinary-digital-publishing-institute", "ACS"),
    ("taylor-and-francis-chicago-author-date", "Chicago author-date"), ("taylor-and-francis", "Harvard"),
    ("wiley", "Harvard"), ("oxford", "Harvard"), ("royal-society-of-chemistry", "ACS"),
]

CSL_BASE = "https://raw.githubusercontent.com/citation-style-language/styles/master/"


def slug(name: str) -> str:
    s = name.lower().replace("&", "and")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def _map_parent(parent: str, fmt: str) -> str:
    numeric = fmt in ("numeric", "label")
    for frag, style in CSL_MAP:
        if frag in parent and (STYLES[style][0] == "numeric") == numeric:
            return style
    return "Vancouver" if numeric else "Harvard"


# Built-in table so common journals get the right style even offline (first time, nothing cached yet).
OFFLINE_JOURNALS = {
    "nature": ("Nature", "numeric"), "nature communications": ("Nature", "numeric"),
    "scientific reports": ("Nature", "numeric"), "nature medicine": ("Nature", "numeric"),
    "science": ("Vancouver", "numeric"), "cell": ("Cell", "author-date"),
    "the lancet": ("Vancouver", "numeric"), "lancet": ("Vancouver", "numeric"),
    "bmj": ("Vancouver", "numeric"), "jama": ("AMA", "numeric"),
    "new england journal of medicine": ("Vancouver", "numeric"), "plos one": ("Vancouver", "numeric"),
    "plos medicine": ("Vancouver", "numeric"), "bmc medicine": ("Vancouver", "numeric"),
    "frontiers in immunology": ("Harvard", "author-date"), "frontiers in microbiology": ("Harvard", "author-date"),
    "frontiers in pharmacology": ("Harvard", "author-date"), "elife": ("Harvard", "author-date"),
    "journal of biological chemistry": ("Vancouver", "numeric"), "nucleic acids research": ("Harvard", "author-date"),
    "bioinformatics": ("Harvard", "author-date"), "molecules": ("ACS", "numeric"),
    "international journal of molecular sciences": ("ACS", "numeric"), "cancers": ("ACS", "numeric"),
    "nutrients": ("ACS", "numeric"), "journal of the american chemical society": ("ACS", "numeric"),
    "acs omega": ("ACS", "numeric"), "ieee access": ("IEEE", "numeric"),
    "indian journal of medical research": ("Vancouver", "numeric"), "cureus": ("AMA", "numeric"),
    "journal of clinical and diagnostic research": ("Vancouver", "numeric"),
    "indian journal of pharmacology": ("Vancouver", "numeric"), "heliyon": ("Vancouver", "numeric"),
    "psychological science": ("APA 7", "author-date"), "journal of applied psychology": ("APA 7", "author-date"),
}


def detect_style(journal_name: str, field_hint: str = "") -> dict:
    """Online CSL look-up (cached for offline use); if nothing is found, the built-in journal table; then the field."""
    res = _detect_online(journal_name, field_hint)
    key = re.sub(r"\s+", " ", (journal_name or "").strip().lower())
    if not res["csl"] and key in OFFLINE_JOURNALS:
        st, fmt = OFFLINE_JOURNALS[key]
        res = {"style": st, "citation_format": fmt, "csl": "",
               "source": "Built-in journal table (works offline) - confirm against the journal's guide for authors"}
    return res


def _detect_online(journal_name: str, field_hint: str = "") -> dict:
    """Find the journal's CSL style on GitHub and map it to a built-in style.
    Returns {style, citation_format, source, csl}."""
    for cand in dict.fromkeys([slug(journal_name), slug(re.sub(r"^the\s+", "", journal_name, flags=re.I))]):
        for path in (f"dependent/{cand}.csl", f"{cand}.csl"):
            try:
                text = http.get_text(CSL_BASE + path)
            except Exception:
                text = None
            if not text:
                continue
            try:
                root = ET.fromstring(text.encode("utf-8"))
            except ET.ParseError:
                continue
            ns = {"c": "http://purl.org/net/xbiblio/csl"}
            cat = root.find(".//c:info/c:category[@citation-format]", ns)
            fmt = cat.get("citation-format") if cat is not None else "numeric"
            parent = root.find(".//c:info/c:link[@rel='independent-parent']", ns)
            parent_slug = parent.get("href").rsplit("/", 1)[-1] if parent is not None else cand
            style = _map_parent(parent_slug, fmt)
            fmt = "numeric" if fmt in ("numeric", "label") else "author-date"
            return {"style": style, "citation_format": fmt, "csl": parent_slug,
                    "source": f"CSL style '{cand}' (parent: {parent_slug}) from the Citation Style Language repository"}
    style = guess_by_field(field_hint)
    return {"style": style, "citation_format": STYLES[style][0], "csl": "",
            "source": "No journal style file found; chosen from the research field (check the journal's guide for authors)"}


def guess_by_field(field: str) -> str:
    f = (field or "").lower()
    if any(k in f for k in ("psych", "educat", "social", "sociol", "nursing", "business", "management")):
        return "APA 7"
    if any(k in f for k in ("engineer", "comput", "electr", "physics", "robot")):
        return "IEEE"
    if any(k in f for k in ("chem", "material")):
        return "ACS"
    if any(k in f for k in ("history", "philos", "humanit", "econom", "law")):
        return "Chicago author-date"
    return "Vancouver"


# ------------------------------------------------------------------ formatting
def _names(rec):
    out = []
    for a in rec.get("authors") or []:
        a = a.strip()
        if "," in a:
            fam, given = [x.strip() for x in a.split(",", 1)]
        else:
            parts = a.split()
            if len(parts) > 1 and re.fullmatch(r"[A-Z]{1,3}", parts[-1]):  # "Smith JA"
                fam, given = " ".join(parts[:-1]), " ".join(parts[-1])
            else:
                fam, given = (parts[-1], " ".join(parts[:-1])) if parts else ("", "")
        initials = "".join(w[0] for w in re.split(r"[\s.\-]+", given) if w)
        out.append((fam, initials, given))
    return out


def _pages(p, sep="–"):
    return re.sub(r"\s*[-–]\s*", sep, str(p or ""))


def fmt_ref(rec: dict, style: str, number: int | None = None) -> str:
    n = _names(rec)
    y, t, j = rec.get("year") or "n.d.", (rec.get("title") or "").rstrip("."), rec.get("journal") or ""
    v, i, pg, doi = rec.get("volume") or "", rec.get("issue") or "", _pages(rec.get("pages")), rec.get("doi") or ""
    num = f"{number}. " if number is not None else ""
    if style in ("Vancouver", "AMA"):
        lim = 6 if style == "Vancouver" else 6
        names = [f"{f} {ini}" for f, ini, _ in n]
        au = ", ".join(names[:lim]) + (", et al" if len(names) > lim else "")
        if style == "AMA" and len(names) > 6:
            au = ", ".join(names[:3]) + ", et al"
        s = f"{au}. {t}. {j}. {y}"
        if v:
            s += f";{v}"
            if i:
                s += f"({i})"
        if pg:
            s += f":{_pages(rec.get('pages'), '-')}"
        s += "."
        if doi:
            s += f" doi:{doi}"
        return num + s
    if style == "IEEE":
        names = [f"{'. '.join(ini)}. {f}" if ini else f for f, ini, _ in n]
        if len(names) == 1:
            au = names[0]
        elif len(names) == 2:
            au = f"{names[0]} and {names[1]}"
        elif len(names) <= 6:
            au = ", ".join(names[:-1]) + ", and " + names[-1]
        else:
            au = names[0] + " et al."
        s = f"{au}, “{t},” {j}"
        if v:
            s += f", vol. {v}"
        if i:
            s += f", no. {i}"
        if pg:
            s += f", pp. {pg}"
        s += f", {y}"
        if doi:
            s += f", doi: {doi}"
        return (f"[{number}] " if number is not None else "") + s + "."
    if style == "Nature":
        names = [f"{f}, {'. '.join(ini)}." if ini else f for f, ini, _ in n]
        au = (", ".join(names[:-1]) + " & " + names[-1]) if 1 < len(names) <= 5 else (
            names[0] if len(names) == 1 else names[0] + " et al.")
        s = f"{au} {t}. {j} {v}, {pg} ({y})."
        return num + re.sub(r"\s+,", ",", s.replace(" , ", " ")) + (f" https://doi.org/{doi}" if doi else "")
    if style == "ACS":
        names = [f"{f}, {'. '.join(ini)}." if ini else f for f, ini, _ in n]
        s = f"{'; '.join(names[:10])}{'; et al.' if len(names) > 10 else ''} {t}. {j} {y}, {v}"
        if i:
            s += f" ({i})"
        if pg:
            s += f", {pg}"
        s += "."
        if doi:
            s += f" DOI: {doi}."
        return num + s
    if style == "APA 7":
        names = [f"{f}, {'. '.join(ini)}." if ini else f for f, ini, _ in n]
        if len(names) == 1:
            au = names[0]
        elif len(names) <= 20:
            au = ", ".join(names[:-1]) + ", & " + names[-1]
        else:
            au = ", ".join(names[:19]) + ", ... " + names[-1]
        s = f"{au} ({y}). {t}. {j}"
        if v:
            s += f", {v}"
            if i:
                s += f"({i})"
        if pg:
            s += f", {pg}"
        s += "."
        if doi:
            s += f" https://doi.org/{doi}"
        return s
    if style in ("Harvard", "Cell"):
        names = [f"{f}, {'.'.join(ini)}." if ini else f for f, ini, _ in n]
        if style == "Cell":
            au = ", ".join(names[:10]) + (", et al." if len(names) > 10 else "")
            s = f"{au} ({y}). {t}. {j} {v}, {pg}."
            return s + (f" https://doi.org/{doi}." if doi else "")
        au = names[0] if len(names) == 1 else (", ".join(names[:-1]) + " and " + names[-1] if len(names) <= 3
                                               else names[0] + " et al.")
        s = f"{au} ({y}) ‘{t}’, {j}"
        if v:
            s += f", {v}"
            if i:
                s += f"({i})"
        if pg:
            s += f", pp. {pg}"
        s += "."
        if doi:
            s += f" doi:{doi}."
        return s
    if style == "Chicago author-date":
        full = []
        for k, (f, ini, given) in enumerate(n):
            full.append(f"{f}, {given}" if k == 0 else f"{given} {f}".strip())
        au = full[0] if len(full) == 1 else (", ".join(full[:-1]) + ", and " + full[-1] if len(full) <= 10
                                             else ", ".join(full[:7]) + ", et al.")
        s = f"{au}. {y}. “{t}.” {j} {v}"
        if i:
            s += f" ({i})"
        if pg:
            s += f": {pg}"
        s += "."
        if doi:
            s += f" https://doi.org/{doi}."
        return s
    raise ValueError(f"Unknown style {style}")


def in_text(rec, style, number=None):
    if STYLES[style][0] == "numeric":
        return f"[{number}]" if style != "Nature" else f"{number}"
    n = _names(rec)
    y = rec.get("year") or "n.d."
    if not n:
        return f"(Anon., {y})"
    if len(n) == 1:
        a = n[0][0]
    elif len(n) == 2:
        a = f"{n[0][0]} {'&' if style == 'APA 7' else 'and'} {n[1][0]}"
    else:
        a = f"{n[0][0]} et al."
    return f"({a}, {y})"


def bibliography(recs, style):
    """Ordered, formatted reference list for a style."""
    if STYLES[style][0] == "author-date":
        recs = sorted(recs, key=lambda r: ((_names(r) or [("", "", "")])[0][0].lower(), str(r.get("year") or "")))
        return [fmt_ref(r, style) for r in recs]
    return [fmt_ref(r, style, k) for k, r in enumerate(recs, 1)]
