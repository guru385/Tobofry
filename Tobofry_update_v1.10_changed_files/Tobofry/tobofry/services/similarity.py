"""Similarity (plagiarism) checking for step 5.

* clean_copy: the paper without its reference list and long quotations, ready to upload to DrillBit, Turnitin or
  iThenticate (references and quotes would only add matches that are not plagiarism).
* read_report: the overall similarity percentage from a DrillBit / Turnitin / iThenticate / other PDF report.
* winston / plagcheck: optional paid checks with your own key (Winston AI answers at once; PlagiarismCheck.org is
  checked back on until it is done). Only the text is sent, never the file.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from pathlib import Path

import requests

from . import http

OFFICIAL = {
    "DrillBit (ShodhShuddhi, free for Indian universities)": "https://shodhshuddhi.inflibnet.ac.in/",
    "Turnitin": "https://www.turnitin.com/login_page.asp",
    "iThenticate": "https://app.ithenticate.com/",
}
QUOTE_RX = re.compile(r"[\u201c\"]([^\u201d\"]{60,})[\u201d\"]")


def paper_text(path):
    """Body text of the paper: no reference list, no long quotations (as the official checkers' filters do)."""
    from docx import Document
    from . import refman
    paras = [p.text for p in Document(str(path)).paragraphs]
    try:
        start, entries = refman.find_reference_list(paras)
    except Exception:  # noqa: BLE001
        start, entries = None, []
    if start is not None:
        after = (entries[-1] + 1) if entries else start + 1
        paras = paras[:start] + paras[after:]      # keep anything after the list (appendices, tables)
    body = [p for p in paras if p.strip()]
    text = "\n\n".join(body)
    removed_quotes = len(QUOTE_RX.findall(text))
    text = QUOTE_RX.sub("\u201c[quotation]\u201d", text)
    return text, {"reference_list_removed": start is not None, "quotes_removed": removed_quotes,
                  "words": len(text.split())}


def clean_copy(path, out_dir):
    """A Word file of the paper without the reference list and long quotations. Returns (path, info)."""
    from docx import Document
    text, info = paper_text(path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{Path(path).stem}_for_similarity_check.docx"
    d = Document()
    for para in text.split("\n\n"):
        d.add_paragraph(para)
    d.save(str(out))
    return out, info


# ---------------------------------------------------------------------- official reports (PDF)
PCT_PATTERNS = [
    r"overall\s+similarity\s*(?:index|score)?\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%",
    r"similarity\s+index\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%",
    r"similarity\s*(?:score|found|percentage|%)?\s*[:\-]?\s*(\d{1,3}(?:\.\d+)?)\s*%",
    r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:overall\s+)?similar",
    r"similarity\s+report.{0,80}?(\d{1,3}(?:\.\d+)?)\s*%",
]


def read_report(path):
    """{'percent': float|None, 'service': str, 'pages': int} from a report PDF (or HTML/text)."""
    p = Path(path)
    text = ""
    pages = 0
    if p.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        rd = PdfReader(str(p))
        pages = len(rd.pages)
        text = " ".join((pg.extract_text() or "") for pg in rd.pages[:3])
    else:
        text = re.sub(r"<[^>]+>", " ", p.read_text(encoding="utf-8", errors="replace"))
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    service = next((s for s in ("DrillBit", "Turnitin", "iThenticate", "Copyleaks", "Ouriginal", "Urkund",
                                "Winston", "PlagiarismCheck") if s.lower() in low), "Other")
    pct = None
    for rx in PCT_PATTERNS:
        m = re.search(rx, low, re.S)
        if m:
            v = float(m.group(1))
            if 0 <= v <= 100:
                pct = v
                break
    return {"percent": pct, "service": service, "pages": pages}


# ---------------------------------------------------------------------- Winston AI (answers at once)
WINSTON_URL = "https://api.gowinston.ai/v2/plagiarism"


def estimate_credits(text, service):
    words = len(text.split())
    return {"winston": words * 2, "plagcheck": max(1, -(-words // 250))}.get(service, words)


def winston(text, key, exclude=(), log=None):
    """Checks the text with Winston AI (2 credits per word). Returns the common result shape."""
    if http.OFFLINE:
        raise http.WebError("You are offline.")
    body = {"text": text[:120000], "language": "auto"}
    if exclude:
        body["excluded_sources"] = list(exclude)
    r = requests.post(WINSTON_URL, json=body, headers={"Authorization": f"Bearer {key}",
                                                        "Content-Type": "application/json"}, timeout=180)
    if r.status_code == 401 or r.status_code == 403:
        raise http.WebError("Winston AI did not accept the key. Check it in your Winston AI developer dashboard.")
    if r.status_code == 402:
        raise http.WebError("Not enough Winston AI credits for this paper.")
    if r.status_code >= 400:
        raise http.WebError(f"Winston AI answered {r.status_code}: {r.text[:200]}")
    data = r.json()
    res = data.get("result") or {}
    sources = []
    for s in data.get("sources") or []:
        sources.append({"source": s.get("title") or s.get("url") or "source", "url": s.get("url", ""),
                        "percent": float(s.get("score") or 0),
                        "sentences": [m.get("sequence", "") for m in (s.get("plagiarismFound") or [])][:10]})
    sources.sort(key=lambda s: -s["percent"])
    return {"service": "Winston AI", "overall": float(res.get("score") or 0), "sources": sources,
            "credits_used": data.get("credits_used"), "credits_remaining": data.get("credits_remaining"),
            "tricks": bool((data.get("attackDetected") or {}).get("zero_width_space") or
                           (data.get("attackDetected") or {}).get("homoglyph_attack"))}


# ---------------------------------------------------------------------- PlagiarismCheck.org (checked back on)
PC_BASE = "https://plagiarismcheck.org/api/v1/text"


def plagcheck(text, key, log=None, wait=900, poll=15, cancel=None):
    """Sends the text to PlagiarismCheck.org, waits until it is checked, returns the common result shape."""
    if http.OFFLINE:
        raise http.WebError("You are offline.")
    h = {"X-API-TOKEN": key}
    r = requests.post(PC_BASE, headers=h, data={"language": "en", "text": text}, timeout=120)
    if r.status_code in (401, 403):
        raise http.WebError("PlagiarismCheck.org did not accept the token. Ask their support for an API token.")
    if r.status_code >= 400:
        raise http.WebError(f"PlagiarismCheck.org answered {r.status_code}: {r.text[:200]}")
    j = r.json()
    tid = ((j.get("data") or {}).get("text") or {}).get("id")
    if not tid:
        raise http.WebError(f"PlagiarismCheck.org did not return a check id: {str(j)[:200]}")
    t0 = time.time()
    while True:
        if cancel and cancel():
            raise http.WebError("Stopped.")
        s = requests.get(f"{PC_BASE}/{tid}", headers=h, timeout=60).json()
        state = ((s.get("data") or {}).get("state"))
        if state == 5:                      # 5 = checked
            break
        if time.time() - t0 > wait:
            raise http.WebError(f"Still being checked after {wait // 60} minutes (check id {tid}). Try 'Get result' "
                                "later.")
        if log:
            log("PlagiarismCheck.org is checking your paper...")
        time.sleep(poll)
    rep = requests.get(f"{PC_BASE}/report/{tid}", headers=h, timeout=60).json()
    return plagcheck_result(rep, tid)


def plagcheck_result(rep, tid=None):
    d = rep.get("data") or {}
    r = d.get("report") or {}
    sources = []
    for s in (d.get("report_data") or {}).get("sources") or d.get("sources") or []:
        sources.append({"source": s.get("source") or s.get("link") or s.get("url") or "source",
                        "url": s.get("link") or s.get("url") or "",
                        "percent": float(s.get("plagiarism_percent") or s.get("percent") or 0),
                        "sentences": []})
    sources.sort(key=lambda s: -s["percent"])
    return {"service": "PlagiarismCheck.org", "overall": float(r.get("percent") or 0), "sources": sources,
            "check_id": tid}


# ---------------------------------------------------------------------- the paper's record of checks
def save_result(folder, res):
    """Keeps every check as a small JSON file in the paper's 'similarity' folder."""
    import json
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    res = dict(res)
    res.setdefault("date", dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    f = folder / f"{dt.datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9]+', '_', res.get('service', 'check'))}.json"
    f.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return f


def history(folder):
    import json
    out = []
    for f in sorted(Path(folder).glob("*.json"), reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            d["file"] = str(f)
            out.append(d)
        except Exception:  # noqa: BLE001
            pass
    return out
