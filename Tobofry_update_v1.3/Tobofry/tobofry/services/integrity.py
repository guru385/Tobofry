"""Research-integrity checks: statistics, retractions, figure images, text overlap and journal safety.

These are screening aids. They point to places worth checking; they never prove misconduct or error.
"""
from __future__ import annotations

import io
import math
import re
import zipfile
from pathlib import Path

from . import http

# ======================================================================= statistics
_NUM = r"(-?\d*\.?\d+)"
_P = r"p\s*([<>=≤≥])\s*(\.\d+|\d(?:\.\d+)?)"
PATTERNS = [
    ("t", re.compile(r"\bt\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*" + _NUM + r"\s*,\s*" + _P, re.I)),
    ("F", re.compile(r"\bF\s*\(\s*(\d+)\s*,\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*" + _NUM + r"\s*,\s*" + _P, re.I)),
    ("chi2", re.compile(r"(?:χ2|χ²|chi2|chi-square|chi²|X2)\s*\(\s*(\d+)(?:\s*,\s*N\s*=\s*\d+)?\s*\)\s*=\s*" + _NUM
                        + r"\s*,\s*" + _P, re.I)),
    ("r", re.compile(r"\br\s*\(\s*(\d+)\s*\)\s*=\s*" + _NUM + r"\s*,\s*" + _P, re.I)),
    ("z", re.compile(r"\bz\s*=\s*" + _NUM + r"\s*,\s*" + _P, re.I)),
]


def _p_value(kind, groups):
    from scipy import stats
    if kind == "t":
        df, val = float(groups[0]), abs(float(groups[1]))
        return 2 * stats.t.sf(val, df)
    if kind == "F":
        d1, d2, val = float(groups[0]), float(groups[1]), float(groups[2])
        return stats.f.sf(val, d1, d2)
    if kind == "chi2":
        df, val = float(groups[0]), float(groups[1])
        return stats.chi2.sf(val, df)
    if kind == "r":
        df, r = float(groups[0]), float(groups[1])
        if abs(r) >= 1:
            return 0.0
        t = r * math.sqrt(df / (1 - r * r))
        return 2 * stats.t.sf(abs(t), df)
    if kind == "z":
        return 2 * stats.norm.sf(abs(float(groups[0])))
    raise ValueError(kind)


def _consistent(op, reported, computed, decimals):
    op = {"≤": "<", "≥": ">"}.get(op, op)
    if op == "<":
        return computed < reported
    if op == ">":
        return computed > reported
    tol = 0.5 * 10 ** (-decimals) + 1e-12   # rounding of the reported value
    return abs(computed - reported) <= tol or round(computed, decimals) == reported


def check_statistics(text: str, alpha=0.05) -> list[dict]:
    """Recompute p-values from reported test statistics (APA-style). Returns one row per result found."""
    rows = []
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            g = m.groups()
            op, p_txt = g[-2], g[-1]
            stat_groups = g[:-2]
            try:
                computed = _p_value(kind, stat_groups)
            except Exception:
                continue
            reported = float(p_txt if not p_txt.startswith(".") else "0" + p_txt)
            decimals = len(p_txt.split(".")[1]) if "." in p_txt else 0
            ok = _consistent(op, reported, computed, decimals)
            op_n = {"≤": "<", "≥": ">"}.get(op, op)
            rep_sig = (op_n == "<" and reported <= alpha) or (op_n == "=" and reported < alpha)
            gross = (not ok) and (rep_sig != (computed < alpha))
            rows.append({"test": kind, "text": m.group(0), "reported": f"p {op} {p_txt}",
                         "computed": f"p = {computed:.4g}", "consistent": ok, "decision_error": gross,
                         "start": m.start()})
    rows.sort(key=lambda r: r["start"])
    return rows


def grim(mean: float, n: int, decimals: int, items: int = 1) -> bool:
    """GRIM test: can a mean of integer data with n cases (x items) be reported with these decimals?"""
    total = n * items
    for k in (math.floor(mean * total), math.ceil(mean * total)):
        if round(k / total, decimals) == round(mean, decimals):
            return True
    return False


_GRIM_RX = re.compile(r"\bM\s*=\s*(\d+\.\d+)[^;\n]{0,60}?\bn\s*=\s*(\d+)", re.I)


def check_grim(text: str) -> list[dict]:
    out = []
    for m in _GRIM_RX.finditer(text):
        mean_s, n = m.group(1), int(m.group(2))
        if n > 200:
            continue  # GRIM is uninformative for large samples
        dec = len(mean_s.split(".")[1])
        ok = grim(float(mean_s), n, dec)
        out.append({"text": m.group(0), "mean": mean_s, "n": n, "possible": ok,
                    "note": "" if ok else "Impossible for whole-number data (e.g. single Likert items, counts). "
                                          "Fine if the data are not integers."})
    return out


# ======================================================================= retractions
UPDATE_TYPES = {"retraction": "RETRACTED", "withdrawal": "WITHDRAWN", "removal": "REMOVED",
                "expression_of_concern": "EXPRESSION OF CONCERN", "correction": "Corrected",
                "erratum": "Erratum", "corrigendum": "Corrigendum", "partial_retraction": "PARTIALLY RETRACTED"}
SERIOUS = {"retraction", "withdrawal", "removal", "expression_of_concern", "partial_retraction"}


def check_retractions(dois, log=None) -> list[dict]:
    """Ask Crossref whether any notice (retraction, correction, concern) updates each DOI."""
    from ..core.references import clean_doi
    out = []
    for doi in dict.fromkeys(clean_doi(d) for d in dois if d):
        if not doi:
            continue
        if log:
            log(f"Checking {doi}")
        notes = []
        try:
            j = http.get_json("https://api.crossref.org/works", params={"filter": f"updates:{doi}", "rows": 20})
            for it in j.get("message", {}).get("items", []):
                for u in it.get("update-to", []) or []:
                    if clean_doi(u.get("DOI", "")) == doi:
                        t = (u.get("type") or "").lower().replace("-", "_")
                        notes.append({"type": t, "label": UPDATE_TYPES.get(t, t or "update"),
                                      "notice_doi": it.get("DOI", ""),
                                      "date": "-".join(str(x) for x in (u.get("updated", {}).get("date-parts") or [[""]])[0])})
            w = http.get_json(f"https://api.crossref.org/works/{doi}").get("message", {})
            title = (w.get("title") or [""])[0]
            if re.match(r"\s*(retracted|withdrawn)\b", title, re.I) and not any(n["type"] in SERIOUS for n in notes):
                notes.append({"type": "retraction", "label": "RETRACTED (title)", "notice_doi": "", "date": ""})
        except Exception as e:
            out.append({"doi": doi, "status": "Could not check", "serious": False, "notes": [], "error": str(e)})
            continue
        serious = any(n["type"] in SERIOUS for n in notes)
        status = ("; ".join(sorted({n["label"] for n in notes})) if notes else "No notices found")
        out.append({"doi": doi, "title": title, "status": status, "serious": serious, "notes": notes, "error": ""})
    return out


# ======================================================================= figure images
def extract_images(path) -> list[tuple[str, bytes]]:
    path = Path(path)
    out = []
    if path.suffix.lower() == ".docx":
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.startswith("word/media/") and n.lower().rsplit(".", 1)[-1] in ("png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif"):
                    out.append((Path(n).name, z.read(n)))
    elif path.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        for i, pg in enumerate(PdfReader(str(path)).pages):
            for j, im in enumerate(getattr(pg, "images", []) or []):
                out.append((f"page{i + 1}_img{j + 1}_{im.name}", im.data))
    elif path.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"):
        out.append((path.name, path.read_bytes()))
    return out


def _hashes(gray, cell=4, n=8, phase=(0, 0), min_std=10.0):
    """Average-hash of every n x n-cell window (cell = 4 px), at one sub-cell phase. Vectorised with numpy.
    Returns positions (x, y in pixels) and 64-bit hashes."""
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view
    a = gray[phase[1]:, phase[0]:].astype(np.float32)
    h, w = (a.shape[0] // cell) * cell, (a.shape[1] // cell) * cell
    if h < cell * n or w < cell * n:
        return np.zeros((0, 2), int), np.zeros(0, np.uint64)
    small = a[:h, :w].reshape(h // cell, cell, w // cell, cell).mean(axis=(1, 3))
    win = sliding_window_view(small, (n, n))                     # (H', W', n, n)
    std = win.std(axis=(2, 3))
    mean = win.mean(axis=(2, 3), keepdims=True)
    bits = (win > mean).reshape(win.shape[0], win.shape[1], n * n)
    weights = (np.uint64(1) << np.arange(n * n, dtype=np.uint64))
    hashes = (bits.astype(np.uint64) * weights).sum(axis=2, dtype=np.uint64)
    ys, xs = np.nonzero(std >= min_std)
    pos = np.stack([xs * cell + phase[0], ys * cell + phase[1]], axis=1)
    return pos, hashes[ys, xs]


def _load_gray(data, max_side=480):
    import numpy as np
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("L")
    scale = min(1.0, max_side / max(im.size))
    if scale < 1:
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.Resampling.BILINEAR)
    return np.asarray(im), scale


def check_images(images, cell=4, n=8, max_dist=4, min_cluster=6) -> list[dict]:
    """Copy-move screening within and between figure images, including flipped and rotated copies.
    A finding needs at least `min_cluster` matching blocks that moved by the same displacement.
    Positions are in the (downscaled) image coordinates used for the marked copies."""
    import numpy as np
    tile = cell * n
    grays = []
    for name, data in images:
        try:
            grays.append(_load_gray(data)[0])
        except Exception:
            grays.append(None)
    # index the "same" orientation of every image
    entries = []          # (hash, img, x, y)
    for i, g in enumerate(grays):
        if g is None:
            continue
        for ph in ((0, 0), (2, 2)):
            pos, hs = _hashes(g, cell, n, ph)
            entries += [(int(h), i, int(x), int(y)) for (x, y), h in zip(pos, hs)]
    buckets = {}
    for e in entries:
        for k in range(4):                                  # 4 x 16-bit bands: near-duplicates share a band
            buckets.setdefault((k, (e[0] >> (16 * k)) & 0xFFFF), []).append(e)
    clusters = {}
    variants = (("same", lambda g: g, lambda x, y, W, H: (x, y)),
                ("flipped", lambda g: g[:, ::-1], lambda x, y, W, H: (W - x - tile, y)),
                ("rotated 180", lambda g: g[::-1, ::-1], lambda x, y, W, H: (W - x - tile, H - y - tile)))
    for vname, tf, back in variants:
        for j, g in enumerate(grays):
            if g is None:
                continue
            H, W = g.shape
            pos, hs = _hashes(np.ascontiguousarray(tf(g)), cell, n, (0, 0))
            for (xv, yv), h in zip(pos, hs):
                h = int(h)
                xb, yb = back(int(xv), int(yv), W, H)
                seen = set()
                for k in range(4):
                    for (ha, i, xa, ya) in buckets.get((k, (h >> (16 * k)) & 0xFFFF), ()):
                        if (i, xa, ya) in seen or i > j:
                            continue
                        seen.add((i, xa, ya))
                        if bin(ha ^ h).count("1") > max_dist:
                            continue
                        if i == j and vname == "same" and (abs(xa - xb) < tile and abs(ya - yb) < tile or (yb, xb) <= (ya, xa)):
                            continue
                        if vname != "same" and i == j and abs(xa - xb) < tile and abs(ya - yb) < tile:
                            continue          # symmetric texture matching itself
                        if vname == "same":
                            key = (i, j, vname, round((xb - xa) / cell), round((yb - ya) / cell))
                        else:                 # mirrored copies: the sum of positions is constant
                            key = (i, j, vname, round((xb + xa) / cell) if vname == "flipped" else round((xb + xa) / cell),
                                   round((yb - ya) / cell) if vname == "flipped" else round((yb + ya) / cell))
                        clusters.setdefault(key, []).append((xa, ya, xb, yb))
    out = []
    for (i, j, v, *_), pts in clusters.items():
        if len(pts) < min_cluster:
            continue
        pa = np.array(pts)
        out.append({"image_a": images[i][0], "image_b": images[j][0], "kind": v, "a_index": i, "b_index": j,
                    "a_box": (int(pa[:, 0].min()), int(pa[:, 1].min()), int(pa[:, 0].max()) + tile, int(pa[:, 1].max()) + tile),
                    "b_box": (int(pa[:, 2].min()), int(pa[:, 3].min()), int(pa[:, 2].max()) + tile, int(pa[:, 3].max()) + tile),
                    "blocks": len(pts)})
    out.sort(key=lambda r: -r["blocks"])
    # merge near-identical findings (same pair and kind, overlapping boxes)
    merged = []
    for r in out:
        if not any(m["a_index"] == r["a_index"] and m["b_index"] == r["b_index"] and m["kind"] == r["kind"]
                   and _overlap(m["a_box"], r["a_box"]) for m in merged):
            merged.append(r)
    for r in merged:
        r["a_xy"], r["b_xy"] = r["a_box"][:2], r["b_box"][:2]
    return merged


def _overlap(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def mark_images(images, matches, out_dir) -> list[Path]:
    """Save copies of the images with matching regions outlined (red = first region, blue = its copy)."""
    from PIL import Image, ImageDraw
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for idx, (name, data) in enumerate(images):
        boxes = [(m["a_box"], (230, 0, 0)) for m in matches if m["a_index"] == idx] + \
                [(m["b_box"], (0, 90, 230)) for m in matches if m["b_index"] == idx]
        if not boxes:
            continue
        g, _ = _load_gray(data)
        im = Image.fromarray(g).convert("RGB")
        d = ImageDraw.Draw(im)
        for box, col in boxes:
            d.rectangle(box, outline=col, width=3)
        p = out_dir / f"checked_{Path(name).stem}.png"
        im.save(p)
        saved.append(p)
    return saved


# ======================================================================= text overlap (pre-check)
def _words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def _shingles(words, n):
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def similarity(manuscript: str, sources: list[tuple[str, str]], n=8) -> dict:
    """Share of the manuscript's n-word phrases that also occur in each source, with matching sentences."""
    mw = _words(manuscript)
    msh = _shingles(mw, n)
    if not msh:
        return {"overall": 0.0, "sources": []}
    covered = set()
    rows = []
    for name, text in sources:
        sh = _shingles(_words(text), n)
        common = msh & sh
        if not common:
            continue
        covered |= common
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", manuscript) if s.strip()]
        hit = [s for s in sents if _shingles(_words(s), n) & common]
        rows.append({"source": name, "percent": 100 * len(common) / len(msh), "sentences": hit[:20]})
    rows.sort(key=lambda r: -r["percent"])
    return {"overall": 100 * len(covered) / len(msh), "sources": rows}


# ======================================================================= journal safety
def journal_safety(query: str) -> list[dict]:
    """OpenAlex + DOAJ facts about a journal, with warning signs. Not a verdict."""
    j = http.get_json("https://api.openalex.org/sources", params={"search": query, "per-page": 5})
    out = []
    for s in j.get("results", []):
        issn = s.get("issn_l") or (s.get("issn") or [""])[0] or ""
        flags = []
        works, cites = s.get("works_count") or 0, s.get("cited_by_count") or 0
        if not issn:
            flags.append("No ISSN recorded")
        if s.get("is_oa") and not s.get("is_in_doaj"):
            flags.append("Open access but not listed in DOAJ")
        if works > 3000 and cites / max(works, 1) < 1.0:
            flags.append("Very many articles with few citations per article")
        counts = s.get("counts_by_year") or []
        if len(counts) >= 2 and counts[0].get("works_count", 0) > 4 * max(counts[1].get("works_count", 0), 1) > 40:
            flags.append("Sudden jump in the number of articles published")
        apc = (s.get("apc_usd") or (s.get("apc_prices") or [{}])[0].get("price"))
        out.append({"name": s.get("display_name"), "issn": issn, "publisher": s.get("host_organization_name") or "",
                    "in_doaj": bool(s.get("is_in_doaj")), "open_access": bool(s.get("is_oa")),
                    "works": works, "citations": cites, "apc_usd": apc, "homepage": s.get("homepage_url") or "",
                    "flags": flags,
                    "links": {"UGC-CARE list": "https://ugccare.unipune.ac.in/Apps1/User/Web/SearchList",
                              "Scopus sources": "https://www.scopus.com/sources",
                              "Web of Science Master Journal List": "https://mjl.clarivate.com/search-results?search=" + issn,
                              "Think. Check. Submit.": "https://thinkchecksubmit.org/journals/"}})
    return out
