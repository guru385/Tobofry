"""Journal search and suggestions (OpenAlex sources + DOAJ), and the journal's reference style."""
from __future__ import annotations

from collections import Counter

from . import http, styles


def _src(s):
    stats = s.get("summary_stats") or {}
    apc = s.get("apc_usd")
    return {"id": (s.get("id") or "").rsplit("/", 1)[-1], "name": s.get("display_name", ""),
            "issn": s.get("issn_l") or ", ".join(s.get("issn") or []), "publisher": s.get("host_organization_name") or "",
            "open_access": bool(s.get("is_oa")), "in_doaj": bool(s.get("is_in_doaj")),
            "apc_usd": apc, "works": s.get("works_count"), "citedness_2yr": stats.get("2yr_mean_citedness"),
            "h_index": stats.get("h_index"), "homepage": s.get("homepage_url") or "",
            "topics": ", ".join(t.get("display_name", "") for t in (s.get("topics") or [])[:3]),
            "type": s.get("type", "")}


def search(query, oa_only=False, n=25):
    """Search journals by name or subject."""
    params = {"search": query, "per-page": n, "filter": "type:journal" + (",is_oa:true" if oa_only else ""),
              "mailto": http.EMAIL or None}
    j = http.get_json("https://api.openalex.org/sources", params)
    return [_src(s) for s in (j or {}).get("results", [])]


def suggest_for_topic(text, years=(2021, 2026), n=15, oa_only=False):
    """Journals that recently published the most papers matching the manuscript topic."""
    j = http.get_json("https://api.openalex.org/works", {
        "search": text[:300], "per-page": 200, "mailto": http.EMAIL or None,
        "filter": f"from_publication_date:{years[0]}-01-01,type:article",
        "select": "primary_location"})
    counts, names = Counter(), {}
    for w in (j or {}).get("results", []):
        src = ((w.get("primary_location") or {}).get("source") or {})
        if src.get("type") == "journal" and src.get("id"):
            sid = src["id"].rsplit("/", 1)[-1]
            counts[sid] += 1
            names[sid] = src.get("display_name", "")
    if not counts:
        return []
    ids = [sid for sid, _ in counts.most_common(n)]
    d = http.get_json("https://api.openalex.org/sources", {"filter": "openalex:" + "|".join(ids), "per-page": len(ids),
                                                            "mailto": http.EMAIL or None})
    rows = {r["id"]: r for r in (_src(s) for s in (d or {}).get("results", []))}
    out = []
    for sid in ids:
        r = rows.get(sid) or {"id": sid, "name": names[sid], "issn": "", "publisher": "", "open_access": False,
                              "in_doaj": False, "apc_usd": None, "works": None, "citedness_2yr": None,
                              "h_index": None, "homepage": "", "topics": "", "type": "journal"}
        r["matching_papers"] = counts[sid]
        if oa_only and not r["open_access"]:
            continue
        out.append(r)
    return out


def reference_settings(journal_name, field=""):
    """Automatic reference settings for a journal: style, citation format and where they came from."""
    return styles.detect_style(journal_name, field)
