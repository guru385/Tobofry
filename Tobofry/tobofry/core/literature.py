"""Search recent literature (OpenAlex). Only these real, looked-up records may be added as new references."""
from __future__ import annotations

import re

import requests

from .references import UA


def _abstract(inv: dict | None, limit=700) -> str:
    if not inv:
        return ""
    pos = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    text = " ".join(w for _, w in sorted(pos))
    return text[:limit] + ("..." if len(text) > limit else "")


def search_recent(queries, from_year=2024, to_year=2026, email="", per_query=6, max_total=25,
                  log=None, offline=False) -> list[dict]:
    log = log or (lambda *_: None)
    if offline:
        return []
    s = requests.Session()
    s.headers["User-Agent"] = UA + (f" mailto:{email}" if email else "")
    seen, out = set(), []
    for q in queries:
        q = re.sub(r"[^\w\s\-]", " ", q).strip()
        if not q:
            continue
        params = {
            "search": q,
            "filter": f"from_publication_date:{from_year}-01-01,to_publication_date:{to_year}-12-31,"
                      f"is_retracted:false,has_doi:true,type:article|review",
            "per-page": per_query,
            "select": "id,doi,title,publication_year,authorships,primary_location,abstract_inverted_index,"
                      "cited_by_count,type,biblio",
        }
        if email:
            params["mailto"] = email
        try:
            r = s.get("https://api.openalex.org/works", params=params, timeout=30)
            r.raise_for_status()
            results = r.json().get("results", [])
        except Exception as e:
            log(f"  literature search failed for '{q}': {e}")
            continue
        for w in results:
            doi = (w.get("doi") or "").replace("https://doi.org/", "").lower()
            if not doi or doi in seen or not w.get("title"):
                continue
            seen.add(doi)
            authors = [a.get("author", {}).get("display_name", "") for a in w.get("authorships", [])]
            src = ((w.get("primary_location") or {}).get("source") or {})
            b = w.get("biblio") or {}
            out.append({
                "doi": doi,
                "title": w["title"],
                "year": w.get("publication_year"),
                "authors": authors,
                "journal": src.get("display_name", ""),
                "volume": b.get("volume") or "",
                "issue": b.get("issue") or "",
                "pages": "-".join(x for x in (b.get("first_page"), b.get("last_page")) if x),
                "abstract": _abstract(w.get("abstract_inverted_index")),
                "cited_by": w.get("cited_by_count", 0),
                "type": w.get("type", ""),
                "query": q,
                "url": f"https://doi.org/{doi}",
            })
        if len(out) >= max_total:
            break
    for i, item in enumerate(out[:max_total], 1):
        item["lid"] = f"L{i}"
    return out[:max_total]


def surname(full: str) -> str:
    parts = full.replace(",", " ").split()
    return parts[-1] if parts else "Anon"


def format_new_reference(item: dict, number: int | None) -> str:
    names = []
    for a in item["authors"][:6]:
        p = a.split()
        if p:
            names.append(f"{p[-1]} {''.join(x[0] for x in p[:-1])}".strip())
    if len(item["authors"]) > 6:
        names.append("et al.")
    s = f"{', '.join(names) or 'Anon'} ({item['year']}). {item['title']}. {item['journal']}"
    if item.get("volume"):
        s += f", {item['volume']}"
        if item.get("issue"):
            s += f"({item['issue']})"
    if item.get("pages"):
        s += f", {item['pages']}"
    s += f". https://doi.org/{item['doi']}"
    return (f"[{number}] " if number is not None else "") + s


def in_text_citation(item: dict, style: str, number: int | None) -> str:
    if style == "numeric":
        return f"[{number}]"
    n = len(item["authors"])
    first = surname(item["authors"][0]) if n else "Anon"
    if n == 1:
        return f"({first}, {item['year']})"
    if n == 2:
        return f"({first} and {surname(item['authors'][1])}, {item['year']})"
    return f"({first} et al., {item['year']})"
