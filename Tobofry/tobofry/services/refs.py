"""Reference library: extract from manuscripts, correct via Crossref, de-duplicate, RIS/BibTeX/EndNote XML, Zotero."""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

from ..core.extract import read_manuscript
from ..core.references import DOI_RE, NUM_PREFIX_RE, RefVerifier, clean_doi, norm, split_reference_entries
from . import http

FIELDS = ["title", "authors", "year", "journal", "volume", "issue", "pages", "doi", "pmid", "url", "type", "note"]


def empty():
    return {k: "" for k in FIELDS} | {"authors": []}


def from_crossref(meta: dict) -> dict:
    r = empty()
    r["title"] = re.sub(r"<[^>]+>", "", (meta.get("title") or [""])[0])
    r["authors"] = [f"{a.get('family', a.get('name', ''))}, {a.get('given', '')}".strip(", ") for a in meta.get("author", [])]
    for k in ("published-print", "published-online", "issued"):
        try:
            r["year"] = str(meta[k]["date-parts"][0][0])
            break
        except Exception:
            pass
    r["journal"] = (meta.get("container-title") or [""])[0]
    r["volume"], r["issue"] = meta.get("volume", ""), meta.get("issue", "")
    r["pages"] = meta.get("page", "") or meta.get("article-number", "")
    r["doi"] = (meta.get("DOI") or "").lower()
    r["type"] = meta.get("type", "journal-article")
    r["url"] = f"https://doi.org/{r['doi']}" if r["doi"] else ""
    return r


def from_raw(text: str) -> dict:
    """Best-effort parse of a reference string (used when no database match)."""
    r = empty()
    t = NUM_PREFIX_RE.sub("", text).strip()
    m = DOI_RE.search(t)
    r["doi"] = clean_doi(m.group(0)) if m else ""
    y = re.search(r"\b(19|20)\d{2}\b", t)
    r["year"] = y.group(0) if y else ""
    parts = [p.strip() for p in re.split(r"\.\s+", t) if p.strip()]
    if parts:
        r["authors"] = [a.strip() for a in re.split(r",\s*(?=[A-Z][a-z]+\s+[A-Z]{1,3}\b)|;\s*", parts[0])][:20]
    if len(parts) > 1:
        r["title"] = re.sub(r"^\(?\d{4}\)?\.?\s*", "", parts[1])
    if len(parts) > 2:
        r["journal"] = re.split(r"[;,(]|\d", parts[2])[0].strip()
    # Vancouver-like tail: 2018;18(3):200-210  or  2018, 18(3), 200-210
    m = re.search(r"\b(?:19|20)\d{2}[a-z]?\s*[;,]\s*(\d+)\s*(?:\((\w+)\))?\s*[:,]\s*([A-Za-z]?\d+(?:\s*[-–]\s*[A-Za-z]?\d+)?)", t)
    if m:
        r["volume"], r["issue"], r["pages"] = m.group(1), m.group(2) or "", m.group(3).replace(" ", "")
    else:
        m = re.search(r"\b(\d+)\s*\((\w+)\)\s*[:,]\s*(\d+(?:\s*[-–]\s*\d+)?)", t)
        if m:
            r["volume"], r["issue"], r["pages"] = m.group(1), m.group(2), m.group(3).replace(" ", "")
    r["note"] = "Parsed from text; not matched to a database record"
    return r


def extract_from_manuscript(path, email="", verify=True, log=None, offline=False):
    ms = read_manuscript(path)
    entries = split_reference_entries(ms.by_section("references"))
    v = RefVerifier(email, log=log, offline=offline or not verify)
    out = []
    for i, (_, text) in enumerate(entries, 1):
        rec = None
        if verify and not offline:
            try:
                rc = v.verify(i, None, text)
                if rc.found_doi:
                    meta = v.crossref_doi(rc.found_doi)
                    if meta:
                        rec = from_crossref(meta)
                        rec["note"] = f"Matched in Crossref ({rc.status})" + ("; RETRACTED" if rc.retracted else "")
            except Exception as e:
                if log:
                    log(f"lookup failed for reference {i}: {e}")
        out.append(rec or from_raw(text))
    return out


def key(r):
    if r.get("doi"):
        return "doi:" + r["doi"].lower()
    return "t:" + norm(r.get("title", ""))[:90] + ":" + str(r.get("year", ""))


def dedupe(recs):
    seen, out, dups = {}, [], 0
    for r in recs:
        k = key(r)
        if k in seen:
            dups += 1
            base = seen[k]
            for f in FIELDS:  # fill gaps from the duplicate
                if not base.get(f) and r.get(f):
                    base[f] = r[f]
            continue
        seen[k] = r
        out.append(r)
    return out, dups


# ------------------------------------------------------------------ export
def _surname(a):
    return a.split(",")[0].strip() if "," in a else (a.split()[-1] if a.split() else "anon")


def to_ris(recs):
    lines = []
    for r in recs:
        lines.append("TY  - " + ("JOUR" if "journal" in (r.get("type") or "journal") else "GEN"))
        for a in r.get("authors", []):
            lines.append(f"AU  - {a}")
        for tag, f in (("TI", "title"), ("PY", "year"), ("JO", "journal"), ("VL", "volume"), ("IS", "issue"),
                       ("DO", "doi"), ("UR", "url"), ("N1", "note")):
            if r.get(f):
                lines.append(f"{tag}  - {r[f]}")
        if r.get("pages"):
            sp = re.split(r"[-–]", str(r["pages"]))
            lines.append(f"SP  - {sp[0]}")
            if len(sp) > 1:
                lines.append(f"EP  - {sp[1]}")
        if r.get("pmid"):
            lines.append(f"AN  - PMID:{r['pmid']}")
        lines.append("ER  - ")
        lines.append("")
    return "\n".join(lines)


def to_bibtex(recs):
    out, used = [], set()
    for r in recs:
        k = re.sub(r"\W", "", _surname((r.get("authors") or ["anon"])[0])).lower() + str(r.get("year") or "")
        base, n = k or "ref", 1
        while k in used or not k:
            n += 1
            k = f"{base}{chr(96 + n)}"
        used.add(k)
        f = {"title": "{" + r.get("title", "") + "}", "author": " and ".join(r.get("authors", [])),
             "year": r.get("year"), "journal": r.get("journal"), "volume": r.get("volume"), "number": r.get("issue"),
             "pages": str(r.get("pages") or "").replace("-", "--"), "doi": r.get("doi"), "url": r.get("url"),
             "note": r.get("note")}
        body = ",\n".join(f"  {a} = {{{v}}}" if not str(v).startswith("{") else f"  {a} = {v}"
                          for a, v in f.items() if v)
        out.append(f"@article{{{k},\n{body}\n}}")
    return "\n\n".join(out) + "\n"


def to_endnote_xml(recs):
    x = ['<?xml version="1.0" encoding="UTF-8"?>', "<xml><records>"]
    for r in recs:
        x.append('<record><ref-type name="Journal Article">17</ref-type><contributors><authors>')
        x += [f"<author>{escape(a)}</author>" for a in r.get("authors", [])]
        x.append("</authors></contributors>")
        x.append(f"<titles><title>{escape(r.get('title', ''))}</title>"
                 f"<secondary-title>{escape(r.get('journal', ''))}</secondary-title></titles>")
        for tag, f in (("pages", "pages"), ("volume", "volume"), ("number", "issue"), ("electronic-resource-num", "doi"),
                       ("notes", "note")):
            if r.get(f):
                x.append(f"<{tag}>{escape(str(r[f]))}</{tag}>")
        if r.get("year"):
            x.append(f"<dates><year>{escape(str(r['year']))}</year></dates>")
        if r.get("url"):
            x.append(f"<urls><related-urls><url>{escape(r['url'])}</url></related-urls></urls>")
        x.append("</record>")
    x.append("</records></xml>")
    return "\n".join(x)


# ------------------------------------------------------------------ import
def from_ris(text):
    recs, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = empty()
        elif cur is None:
            continue
        elif tag == "ER":
            recs.append(cur)
            cur = None
        elif tag in ("AU", "A1"):
            cur["authors"].append(val)
        elif tag in ("TI", "T1"):
            cur["title"] = val
        elif tag in ("PY", "Y1"):
            cur["year"] = val[:4]
        elif tag in ("JO", "JF", "T2"):
            cur["journal"] = cur["journal"] or val
        elif tag == "VL":
            cur["volume"] = val
        elif tag == "IS":
            cur["issue"] = val
        elif tag == "SP":
            cur["pages"] = val
        elif tag == "EP":
            cur["pages"] = f"{cur['pages']}-{val}"
        elif tag == "DO":
            cur["doi"] = clean_doi(val)
        elif tag == "UR":
            cur["url"] = val
        elif tag in ("AB", "N2"):
            cur["abstract"] = (cur.get("abstract", "") + " " + val).strip()
        elif tag == "AN" and val.isdigit():
            cur["pmid"] = val
    return recs


def from_bibtex(text):
    recs = []
    for m in re.finditer(r"@\w+\s*\{\s*[^,]*,(.*?)\n\}", text, re.S):
        r = empty()
        for fm in re.finditer(r"(\w+)\s*=\s*[{\"](.*?)[}\"]\s*,?\s*$", m.group(1), re.M):
            k, v = fm.group(1).lower(), fm.group(2).strip("{} ")
            if k == "author":
                r["authors"] = [a.strip() for a in v.split(" and ")]
            elif k == "number":
                r["issue"] = v
            elif k == "doi":
                r["doi"] = clean_doi(v)
            elif k in r:
                r[k] = v.replace("--", "-")
        recs.append(r)
    return recs


# ------------------------------------------------------------------ Zotero
def zotero_push(recs, user_id, api_key):
    """Create items in the user's Zotero library (Zotero Web API, write-enabled key)."""
    sent = 0
    for i in range(0, len(recs), 50):
        items = []
        for r in recs[i:i + 50]:
            creators = []
            for a in r.get("authors", []):
                fam, _, giv = a.partition(",")
                creators.append({"creatorType": "author", "lastName": fam.strip(), "firstName": giv.strip()})
            items.append({"itemType": "journalArticle", "title": r.get("title", ""), "creators": creators,
                          "publicationTitle": r.get("journal", ""), "volume": str(r.get("volume") or ""),
                          "issue": str(r.get("issue") or ""), "pages": str(r.get("pages") or ""),
                          "date": str(r.get("year") or ""), "DOI": r.get("doi", ""), "url": r.get("url", ""),
                          "extra": r.get("note", "")})
        http.post_json(f"https://api.zotero.org/users/{user_id}/items", items,
                       headers={"Zotero-API-Key": api_key, "Zotero-API-Version": "3"})
        sent += len(items)
    return sent


def citation(r, style="apa"):
    a = r.get("authors") or []
    names = ", ".join(a[:6]) + (", et al." if len(a) > 6 else "")
    s = f"{names} ({r.get('year') or 'n.d.'}). {r.get('title', '')}. {r.get('journal', '')}"
    if r.get("volume"):
        s += f", {r['volume']}"
        if r.get("issue"):
            s += f"({r['issue']})"
    if r.get("pages"):
        s += f", {r['pages']}"
    if r.get("doi"):
        s += f". https://doi.org/{r['doi']}"
    return s
