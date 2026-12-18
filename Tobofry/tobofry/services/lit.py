"""Literature search across open databases, normalised to one record shape."""
from __future__ import annotations

import re

from . import http

SOURCES = ["OpenAlex", "PubMed", "Europe PMC", "Crossref", "Semantic Scholar", "DOAJ", "Wikipedia", "Web (SearXNG)",
           "Web (Brave)", "Web (Google via SerpAPI)"]
WEB_SOURCES = {"Wikipedia", "Web (SearXNG)", "Web (Brave)", "Web (Google via SerpAPI)"}


def _rec(source, title, authors, year, journal, doi="", pmid="", url="", abstract=""):
    doi = (doi or "").lower().replace("https://doi.org/", "")
    return {"source": source, "title": re.sub(r"<[^>]+>", "", title or "").strip(), "authors": authors or [],
            "year": int(year) if str(year or "").isdigit() else None, "journal": journal or "", "doi": doi,
            "pmid": str(pmid or ""), "url": url or (f"https://doi.org/{doi}" if doi else ""),
            "abstract": abstract or ""}


def _inv(inv):
    if not inv:
        return ""
    pos = sorted((i, w) for w, idx in inv.items() for i in idx)
    return " ".join(w for _, w in pos)


def _pages(n, size):
    """Yield (page_number, page_size) pairs to collect n results (no upper limit)."""
    page = 1
    while n > 0:
        yield page, min(size, n)
        n -= size
        page += 1


def openalex(q, y0, y1, n, keys):
    results = []
    for page, size in _pages(n, 200):
        j = http.get_json("https://api.openalex.org/works", {
            "search": q, "per-page": 200 if n > 200 else size, "page": page,
            "filter": f"from_publication_date:{y0}-01-01,to_publication_date:{y1}-12-31", "mailto": http.EMAIL or None})
        got = (j or {}).get("results", [])
        results += got
        if len(got) < size:
            break
    out = []
    for w in results[:n]:
        src = ((w.get("primary_location") or {}).get("source") or {})
        out.append(_rec("OpenAlex", w.get("title"), [a["author"]["display_name"] for a in w.get("authorships", [])],
                        w.get("publication_year"), src.get("display_name"), w.get("doi"),
                        (w.get("ids") or {}).get("pmid", "").rsplit("/", 1)[-1], abstract=_inv(w.get("abstract_inverted_index"))))
    return out


def pubmed(q, y0, y1, n, keys):
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    extra = {"api_key": keys.get("ncbi_api_key")} if keys.get("ncbi_api_key") else {}
    j = http.get_json(base + "esearch.fcgi", {"db": "pubmed", "term": f"({q}) AND {y0}:{y1}[dp]", "retmax": n,
                                              "retmode": "json", **extra})
    ids = (j or {}).get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []
    s = http.get_json(base + "esummary.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "json", **extra})
    res = (s or {}).get("result", {})
    out = []
    for i in ids:
        d = res.get(i) or {}
        doi = next((a["value"] for a in d.get("articleids", []) if a.get("idtype") == "doi"), "")
        year = (re.search(r"\d{4}", d.get("pubdate", "")) or [None])[0]
        out.append(_rec("PubMed", d.get("title"), [a.get("name") for a in d.get("authors", [])], year,
                        d.get("fulljournalname") or d.get("source"), doi, i, f"https://pubmed.ncbi.nlm.nih.gov/{i}/"))
    return out


def europepmc(q, y0, y1, n, keys):
    j = http.get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search", {
        "query": f"({q}) AND PUB_YEAR:[{y0} TO {y1}]", "format": "json", "pageSize": n, "resultType": "core"})
    out = []
    for r in ((j or {}).get("resultList") or {}).get("result", []):
        authors = [a.get("fullName") for a in ((r.get("authorList") or {}).get("author") or [])]
        out.append(_rec("Europe PMC", r.get("title"), authors, r.get("pubYear"),
                        ((r.get("journalInfo") or {}).get("journal") or {}).get("title"), r.get("doi"), r.get("pmid"),
                        abstract=r.get("abstractText")))
    return out


def crossref(q, y0, y1, n, keys):
    items = []
    for page, size in _pages(n, 1000):
        j = http.get_json("https://api.crossref.org/works", {
            "query": q, "rows": size, "offset": (page - 1) * 1000,
            "filter": f"from-pub-date:{y0},until-pub-date:{y1}", "mailto": http.EMAIL or None})
        got = ((j or {}).get("message") or {}).get("items", [])
        items += got
        if len(got) < size:
            break
    out = []
    for it in items:
        y = None
        for k in ("published", "issued", "published-print", "published-online"):
            try:
                y = it[k]["date-parts"][0][0]
                break
            except Exception:
                pass
        authors = [f"{a.get('given', '')} {a.get('family', '')}".strip() for a in it.get("author", [])]
        out.append(_rec("Crossref", (it.get("title") or [""])[0], authors, y, (it.get("container-title") or [""])[0],
                        it.get("DOI"), abstract=it.get("abstract")))
    return out


def semanticscholar(q, y0, y1, n, keys):
    h = {"x-api-key": keys["s2_api_key"]} if keys.get("s2_api_key") else None
    data = []
    for page, size in _pages(n, 100):
        j = http.get_json("https://api.semanticscholar.org/graph/v1/paper/search", {
            "query": q, "year": f"{y0}-{y1}", "limit": size, "offset": (page - 1) * 100,
            "fields": "title,authors,year,venue,externalIds,abstract,url"}, headers=h)
        got = (j or {}).get("data", [])
        data += got
        if len(got) < size:
            break
    out = []
    for p in data:
        ex = p.get("externalIds") or {}
        out.append(_rec("Semantic Scholar", p.get("title"), [a.get("name") for a in p.get("authors", [])],
                        p.get("year"), p.get("venue"), ex.get("DOI"), ex.get("PubMed"), p.get("url"), p.get("abstract")))
    return out


def doaj(q, y0, y1, n, keys):
    from urllib.parse import quote

    res = []
    for page, size in _pages(n, 100):
        j = http.get_json(f"https://doaj.org/api/search/articles/{quote(q)}", {"pageSize": size, "page": page})
        got = (j or {}).get("results", [])
        res += got
        if len(got) < size:
            break
    out = []
    for r in res:
        b = r.get("bibjson") or {}
        y = b.get("year")
        if y and str(y).isdigit() and not (int(y0) <= int(y) <= int(y1)):
            continue
        doi = next((i.get("id") for i in b.get("identifier", []) if i.get("type", "").lower() == "doi"), "")
        url = next((l.get("url") for l in b.get("link", []) if l.get("url")), "")
        out.append(_rec("DOAJ", b.get("title"), [a.get("name") for a in b.get("author", [])], y,
                        (b.get("journal") or {}).get("title"), doi, url=url, abstract=b.get("abstract")))
    return out


# ------------------------------------------------------------------ general web search (no AI needed)
def _web(source, title, url, snippet, year=None):
    r = _rec(source, title, [], year, "", url=url, abstract=re.sub(r"<[^>]+>", "", snippet or ""))
    r["web"] = True
    return r


def wikipedia(q, y0, y1, n, keys):
    """Free, no key."""
    j = http.get_json("https://en.wikipedia.org/w/api.php", {"action": "query", "list": "search", "srsearch": q,
                                                              "srlimit": min(n, 50), "format": "json", "utf8": 1})
    return [_web("Wikipedia", x.get("title"), "https://en.wikipedia.org/wiki/" + x.get("title", "").replace(" ", "_"),
                 x.get("snippet")) for x in ((j or {}).get("query") or {}).get("search", [])]


def searxng(q, y0, y1, n, keys):
    """Your own (or your institution's) SearXNG server - free, combines many search engines. JSON output must be on."""
    base = (keys or {}).get("searxng_url", "").rstrip("/")
    if not base:
        raise RuntimeError("Set your SearXNG address in Integrations (e.g. http://localhost:8888).")
    j = http.get_json(base + "/search", {"q": q, "format": "json"})
    return [_web("Web (SearXNG)", x.get("title"), x.get("url"), x.get("content")) for x in (j or {}).get("results", [])[:n]]


def brave(q, y0, y1, n, keys):
    key = (keys or {}).get("brave_key", "")
    if not key:
        raise RuntimeError("Add a Brave Search API key in Integrations.")
    j = http.get_json("https://api.search.brave.com/res/v1/web/search", {"q": q, "count": min(n, 20)},
                      headers={"X-Subscription-Token": key, "Accept": "application/json"})
    return [_web("Web (Brave)", x.get("title"), x.get("url"), x.get("description"))
            for x in ((j or {}).get("web") or {}).get("results", [])]


def serpapi(q, y0, y1, n, keys):
    key = (keys or {}).get("serpapi_key", "")
    if not key:
        raise RuntimeError("Add a SerpAPI key in Integrations.")
    j = http.get_json("https://serpapi.com/search.json", {"engine": "google", "q": q, "num": min(n, 100),
                                                          "api_key": key})
    return [_web("Web (Google via SerpAPI)", x.get("title"), x.get("link"), x.get("snippet"))
            for x in (j or {}).get("organic_results", [])]


FUNCS = {"Wikipedia": wikipedia, "Web (SearXNG)": searxng, "Web (Brave)": brave, "Web (Google via SerpAPI)": serpapi,
         "OpenAlex": openalex, "PubMed": pubmed, "Europe PMC": europepmc, "Crossref": crossref,
         "Semantic Scholar": semanticscholar, "DOAJ": doaj}


def search(query, sources, y0, y1, per_source=10, keys=None, log=None):
    """Returns (records de-duplicated by DOI/title, per-source counts/errors)."""
    keys = keys or {}
    seen, out, report = set(), [], {}
    for s in sources:
        try:
            recs = FUNCS[s](query, y0, y1, per_source, keys)
            report[s] = len(recs)
        except Exception as e:
            report[s] = f"error: {e}"
            if log:
                log(f"{s}: {e}")
            continue
        for r in recs:
            key = r["doi"] or r.get("url") if r.get("web") else (r["doi"] or re.sub(r"\W+", "", r["title"].lower())[:80])
            if key and key not in seen:
                seen.add(key)
                out.append(r)
    return out, report
