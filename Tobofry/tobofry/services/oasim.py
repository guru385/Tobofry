"""Free open-access similarity check (no account, no AI).

Distinctive sentences of the manuscript are searched as exact phrases in Europe PMC (full text of millions of
open-access articles), OpenAlex (abstracts) and Wikipedia. The matching documents are downloaded and compared
with the whole manuscript, phrase by phrase (8-word phrases), like the offline pre-check.

It covers open-access literature and Wikipedia only - not paywalled articles, theses, student papers or the general
web. It is a useful first screen; journals use iThenticate/Turnitin (or DrillBit in India) for the official report.
"""
from __future__ import annotations

import re

from . import http, integrity

STOP = set("the of and in to a is was were for with on by as that this from at be are an or which these their it "
           "its we our has have been not but".split())


def distinctive_sentences(text, n=25):
    """Long sentences with many content words, spread over the document; citations and numbers stripped."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text) if len(s.split()) >= 14]
    scored = []
    for k, s in enumerate(sents):
        clean = re.sub(r"\[[\d,\s–-]+\]|\([^)]*\d{4}[^)]*\)", "", s)
        words = re.findall(r"[A-Za-z][A-Za-z\-]{2,}", clean)
        content = [w for w in words if w.lower() not in STOP]
        scored.append((len(set(content)), k, clean))
    if not scored:
        return []
    scored.sort(reverse=True)
    pick = sorted(scored[: n * 2], key=lambda x: x[1])
    step = max(1, len(pick) // n)
    return [x[2] for x in pick[::step]][:n]


def _phrase(sent, words=9):
    w = re.findall(r"[A-Za-z][A-Za-z\-']*", sent)
    mid = max(0, len(w) // 2 - words // 2)
    return " ".join(w[mid: mid + words])


def _epmc(phrase, log):
    j = http.get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                      {"query": f'"{phrase}"', "format": "json", "pageSize": 5, "resultType": "lite"})
    out = []
    for r in ((j or {}).get("resultList") or {}).get("result", []):
        out.append({"source": "Europe PMC", "id": r.get("pmcid") or r.get("pmid") or r.get("id"),
                    "pmcid": r.get("pmcid"), "title": r.get("title", ""), "year": r.get("pubYear"),
                    "doi": r.get("doi", ""), "url": f"https://europepmc.org/article/{r.get('source')}/{r.get('id')}"})
    return out


def _openalex(phrase, log):
    j = http.get_json("https://api.openalex.org/works", {"search": f'"{phrase}"', "per-page": 5,
                                                          "select": "id,title,publication_year,doi,abstract_inverted_index"})
    from .lit import _inv
    out = []
    for r in (j or {}).get("results", []):
        out.append({"source": "OpenAlex", "id": r.get("id"), "title": r.get("title") or "", "year": r.get("publication_year"),
                    "doi": (r.get("doi") or "").replace("https://doi.org/", ""), "url": r.get("doi") or r.get("id"),
                    "text": _inv(r.get("abstract_inverted_index"))})
    return out


def _wiki(phrase, log):
    j = http.get_json("https://en.wikipedia.org/w/api.php", {"action": "query", "list": "search",
                                                              "srsearch": f'"{phrase}"', "srlimit": 3, "format": "json"})
    out = []
    for x in ((j or {}).get("query") or {}).get("search", []):
        t = x.get("title", "")
        out.append({"source": "Wikipedia", "id": "wiki:" + t, "title": t, "year": None, "doi": "",
                    "url": "https://en.wikipedia.org/wiki/" + t.replace(" ", "_")})
    return out


def _fetch_text(hit, log):
    if hit.get("text"):
        return hit["text"]
    try:
        if hit["source"] == "Europe PMC" and hit.get("pmcid"):
            xml = http.get_text(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{hit['pmcid']}/fullTextXML")
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml or ""))
        if hit["source"] == "Europe PMC":
            j = http.get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                              {"query": f"EXT_ID:{hit['id']}", "format": "json", "resultType": "core"})
            r = (((j or {}).get("resultList") or {}).get("result") or [{}])[0]
            return r.get("abstractText") or ""
        if hit["source"] == "Wikipedia":
            j = http.get_json("https://en.wikipedia.org/w/api.php", {"action": "query", "prop": "extracts",
                                                                      "explaintext": 1, "titles": hit["title"],
                                                                      "format": "json"})
            pages = ((j or {}).get("query") or {}).get("pages", {})
            return " ".join(p.get("extract", "") for p in pages.values())
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"Could not read {hit['title'][:60]}: {e}")
    return ""


def check(text, n_sentences=25, log=None, progress=None, cancel=None) -> dict:
    """Returns {"overall": %, "sources": [...], "searched": n, "phrases": [...]} like integrity.similarity."""
    if http.OFFLINE:
        raise http.WebError("The open-access check needs the internet.")
    log = log or (lambda m: None)
    sents = distinctive_sentences(text, n_sentences)
    hits, seen = [], set()
    for k, s in enumerate(sents, 1):
        if cancel and cancel():
            break
        ph = _phrase(s)
        if progress:
            progress(k, len(sents))
        for fn in (_epmc, _openalex, _wiki):
            try:
                for h in fn(ph, log):
                    if h["id"] and h["id"] not in seen:
                        seen.add(h["id"])
                        h["phrase"] = ph
                        hits.append(h)
            except Exception as e:  # noqa: BLE001
                log(f"{fn.__name__[1:]}: {e}")
    log(f"{len(hits)} candidate document(s) found for {len(sents)} phrases; comparing...")
    sources = []
    for h in hits[:60]:
        t = _fetch_text(h, log)
        if t:
            label = f"{h['title'][:90]} ({h.get('year') or ''}) - {h['source']}" + (f" doi:{h['doi']}" if h.get("doi") else "")
            sources.append((label, t))
    res = integrity.similarity(text, sources)
    urls = {f"{h['title'][:90]} ({h.get('year') or ''}) - {h['source']}" + (f" doi:{h['doi']}" if h.get("doi") else ""):
            h["url"] for h in hits}
    for r in res.get("sources", []):
        r["url"] = urls.get(r.get("source"), "")
    res["searched"] = len(sents)
    res["phrases"] = [_phrase(s) for s in sents]
    return res
