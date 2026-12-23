"""Find full text by legal routes only.

1. Free legal copies: Unpaywall, OpenAlex, Europe PMC / PubMed Central, arXiv.
2. Your institution's subscriptions through its library proxy (EZproxy / OpenAthens link you enter once).
3. Ask the author: a polite request drafted for you to send yourself.
4. Interlibrary loan: your library's request form, filled with the citation.
Tobofry never uses shadow libraries.
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

import requests

from . import http

BLOCKED_HOSTS = ("sci-hub", "scihub", "libgen", "library.lol", "z-lib", "zlibrary", "annas-archive", "booksc")


def _allowed(url):
    host = urllib.parse.urlparse(url or "").netloc.lower()
    return bool(host) and not any(b in host for b in BLOCKED_HOSTS)


def clean_doi(doi):
    doi = (doi or "").strip()
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I)
    return doi.rstrip(".,;)")


def candidates(doi="", title="", email="", log=None):
    """Legal open-access PDF / landing-page links, best first: [{'url', 'source', 'pdf': bool}]."""
    doi = clean_doi(doi)
    out = []

    def add(url, source, pdf):
        if url and _allowed(url) and url not in [c["url"] for c in out]:
            out.append({"url": url, "source": source, "pdf": pdf})
    if doi:
        try:
            u = http.get_json(f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi)}",
                              params={"email": email or "tobofry@users.noreply.github.com"})
            if u:
                for loc in ([u.get("best_oa_location")] + (u.get("oa_locations") or [])):
                    if loc:
                        add(loc.get("url_for_pdf"), f"Unpaywall ({loc.get('host_type', '')})", True)
                        add(loc.get("url_for_landing_page") if loc.get("host_type") == "repository" else None,
                            "Unpaywall (repository page)", False)
        except Exception as e:  # noqa: BLE001
            log and log(f"Unpaywall: {e}")
        try:
            w = http.get_json(f"https://api.openalex.org/works/doi:{urllib.parse.quote(doi)}")
            if w:
                for loc in [w.get("best_oa_location")] + (w.get("locations") or []):
                    if loc and loc.get("is_oa"):
                        add(loc.get("pdf_url"), "OpenAlex", True)
                add((w.get("open_access") or {}).get("oa_url"), "OpenAlex", False)
        except Exception as e:  # noqa: BLE001
            log and log(f"OpenAlex: {e}")
        try:
            e = http.get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                              params={"query": f'DOI:"{doi}"', "format": "json", "resultType": "lite"})
            for r in ((e or {}).get("resultList") or {}).get("result") or []:
                if r.get("pmcid") and r.get("isOpenAccess") == "Y":
                    add(f"https://europepmc.org/articles/{r['pmcid']}?pdf=render", "Europe PMC", True)
                    add(f"https://www.ncbi.nlm.nih.gov/pmc/articles/{r['pmcid']}/", "PubMed Central", False)
        except Exception as e:  # noqa: BLE001
            log and log(f"Europe PMC: {e}")
        m = re.match(r"10\.48550/arxiv\.(.+)", doi, re.I)
        if m:
            add(f"https://arxiv.org/pdf/{m.group(1)}", "arXiv", True)
    elif title:
        try:
            w = http.get_json("https://api.openalex.org/works", params={"search": title, "per-page": 3})
            for r in (w or {}).get("results") or []:
                loc = r.get("best_oa_location") or {}
                add(loc.get("pdf_url"), "OpenAlex", True)
                add((r.get("open_access") or {}).get("oa_url"), "OpenAlex", False)
        except Exception as e:  # noqa: BLE001
            log and log(f"OpenAlex: {e}")
    return out


def download_pdf(cands, dest_dir, name, log=None):
    """Downloads the first link that really is a PDF. Returns (path, source) or (None, None)."""
    if http.OFFLINE:
        return None, None
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9 ._-]+", "", name)[:80].strip() or "paper"
    for c in cands:
        if not c["pdf"]:
            continue
        try:
            r = requests.get(c["url"], headers={"User-Agent": "Mozilla/5.0 (Tobofry research assistant)"},
                             timeout=60, allow_redirects=True)
            if r.status_code == 200 and r.content[:5] == b"%PDF-" and _allowed(r.url):
                f = dest_dir / f"{safe}.pdf"
                f.write_bytes(r.content)
                return f, c["source"]
        except Exception as e:  # noqa: BLE001
            log and log(f"{c['source']}: {e}")
    return None, None


def proxy_link(proxy, doi="", url=""):
    """Your library's proxy around the publisher's page: 'https://ezproxy.x.ac.in/login?url=' + DOI link."""
    target = url or (f"https://doi.org/{clean_doi(doi)}" if doi else "")
    if not proxy or not target:
        return ""
    if "{url}" in proxy:
        return proxy.replace("{url}", urllib.parse.quote(target, safe=""))
    if "{doi}" in proxy:
        return proxy.replace("{doi}", urllib.parse.quote(clean_doi(doi), safe=""))
    return proxy + target


def ill_link(form, ref):
    """Your library's interlibrary-loan form, filled where it has {title} {doi} {journal} {year} {authors}."""
    if not form:
        return ""
    vals = {k: urllib.parse.quote(str(ref.get(k) or ""), safe="") for k in ("title", "doi", "journal", "year")}
    vals["authors"] = urllib.parse.quote("; ".join(ref.get("authors") or []) if isinstance(ref.get("authors"), list)
                                         else str(ref.get("authors") or ""), safe="")
    out = form
    for k, v in vals.items():
        out = out.replace("{" + k + "}", v)
    return out


def author_request(ref, my_name="", my_role=""):
    """(subject, body) of a polite request for a copy, for you to review and send yourself."""
    title = ref.get("title") or "your article"
    cite = ", ".join(x for x in [ref.get("journal") or "", str(ref.get("year") or "")] if x)
    doi = clean_doi(ref.get("doi") or "")
    subject = f"Request for a copy of your article: {title[:90]}"
    body = (f"Dear Dr. {_surname(ref)},\n\n"
            f"I am {my_name or '[your name]'}{', ' + my_role if my_role else ''}. I am working on a related study and "
            f"would be grateful if you could share a copy of your article:\n\n"
            f"\u201c{title}\u201d{', ' + cite if cite else ''}{', https://doi.org/' + doi if doi else ''}\n\n"
            "I do not have access through my institution. I will use it only for my own research.\n\n"
            "Thank you very much for your time.\n\nKind regards,\n" + (my_name or "[your name]"))
    return subject, body


def _surname(ref):
    a = ref.get("authors")
    first = (a[0] if isinstance(a, list) and a else str(a or "").split(";")[0]).strip()
    if "," in first:
        return first.split(",")[0].strip() or "[author]"
    return first.split()[-1] if first.split() else "[author]"


def mailto(to, subject, body):
    return (f"mailto:{urllib.parse.quote(to or '')}?subject={urllib.parse.quote(subject)}"
            f"&body={urllib.parse.quote(body)}")
