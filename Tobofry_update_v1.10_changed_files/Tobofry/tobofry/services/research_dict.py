"""Tobofry's research dictionary: spelling words and definitions for every research area (built into the program).

The file tobofry/data/research_dict.db.gz is made on the build machine by tools/build_research_dict.py from free
official sources (NLM SPECIALIST Lexicon, MeSH, Gene Ontology and other OBO ontologies, NCBI Taxonomy, OpenAlex).
On first use it is unpacked once into Tobofry's cache folder. Everything works offline; without the file Tobofry
falls back to its built-in word lists.
"""
from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import sys
import threading
from functools import lru_cache
from pathlib import Path

LEX, MESH, ONTO, TAXO, OALEX = 1, 2, 4, 8, 16
_LOCK = threading.Lock()
_DB = None
_TRIED = False
OVERRIDE = None          # tests: path of an unpacked .db to use


def _data_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return (Path(base) / "tobofry" / "data") if base else Path(__file__).resolve().parents[1] / "data"


def packed_file() -> Path:
    return _data_dir() / "research_dict.db.gz"


def _unpacked() -> Path | None:
    if OVERRIDE:
        return Path(OVERRIDE)
    src = packed_file()
    if not src.exists():
        return None
    try:
        from .. import config
        dst = config.app_dir() / "cache" / "research_dict.db"
    except Exception:  # noqa: BLE001
        import tempfile
        dst = Path(tempfile.gettempdir()) / "tobofry_research_dict.db"
    stamp = dst.with_suffix(".stamp")
    sig = f"{src.stat().st_size}:{int(src.stat().st_mtime)}"
    if dst.exists() and stamp.exists() and stamp.read_text() == sig:
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part")
    with gzip.open(src, "rb") as f, open(tmp, "wb") as g:
        shutil.copyfileobj(f, g, 1 << 20)
    tmp.replace(dst)
    stamp.write_text(sig)
    return dst


def db():
    global _DB, _TRIED
    if _DB is not None or (_TRIED and not OVERRIDE):
        return _DB
    with _LOCK:
        if _DB is None:
            _TRIED = True
            try:
                p = _unpacked()
                if p and p.exists():
                    _DB = sqlite3.connect(f"file:{p}?mode=ro", uri=True, check_same_thread=False)
            except Exception:  # noqa: BLE001
                _DB = None
    return _DB


def reset():
    """Forget the open database (tests, or after an update)."""
    global _DB, _TRIED
    with _LOCK:
        if _DB is not None:
            _DB.close()
        _DB, _TRIED = None, False
    word_sources.cache_clear()
    lookup.cache_clear()


def available() -> bool:
    return db() is not None


@lru_cache(maxsize=200_000)
def word_sources(w: str) -> int:
    """Bit mask of the sources that contain this word (0 = unknown)."""
    d = db()
    if d is None or not w:
        return 0
    with _LOCK:
        r = d.execute("SELECT src FROM words WHERE w=?", (w.lower(),)).fetchone()
    return r[0] if r else 0


def has_word(w: str) -> bool:
    return word_sources(w) != 0


@lru_cache(maxsize=4096)
def lookup(term: str) -> tuple:
    """Entries for a term: tuple of dicts {name, source, definition, synonyms, broader, narrower}."""
    d = db()
    if d is None or not term.strip():
        return ()
    t = term.strip().lower()
    with _LOCK:
        rows = d.execute("SELECT name, src, def, syn, broader, narrower FROM terms WHERE t=? LIMIT 12", (t,)).fetchall()
        if not rows and t.endswith("s"):
            rows = d.execute("SELECT name, src, def, syn, broader, narrower FROM terms WHERE t=? LIMIT 12",
                             (t[:-1],)).fetchall()
    out = []
    for name, src, de, syn, br, na in rows:
        out.append({"name": name, "source": src, "definition": de or "", "synonyms": json.loads(syn) if syn else [],
                    "broader": json.loads(br) if br else [], "narrower": json.loads(na) if na else []})
    out.sort(key=lambda e: (not e["definition"], ["MeSH", "Gene Ontology", "OpenAlex"].index(e["source"])
                            if e["source"] in ("MeSH", "Gene Ontology", "OpenAlex") else 3))
    return tuple(out)


def sources() -> list[dict]:
    d = db()
    if d is None:
        return []
    with _LOCK:
        rows = d.execute("SELECT name, licence, version, url, words, terms FROM sources").fetchall()
    return [dict(zip(("name", "licence", "version", "url", "words", "terms"), r)) for r in rows]


def credits_text() -> str:
    s = sources()
    if not s:
        return "Research dictionary: not included in this build (built-in word lists are used)."
    return "Research dictionary built from: " + "; ".join(f"{x['name']} ({x['version']}, {x['licence']})" for x in s) + \
        ". MeSH and the SPECIALIST Lexicon courtesy of the U.S. National Library of Medicine; NLM does not endorse " \
        "this program."
