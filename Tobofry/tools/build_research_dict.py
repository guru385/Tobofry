"""Builds Tobofry's research dictionary (spelling words + definitions for every research area).

Run on the build machine (GitHub Actions) before the .exe is made:

    python tools/build_research_dict.py --out tobofry/data/research_dict.db.gz

Every source is downloaded from its official site, read, and reduced to:
  words  - every single word that appears in a name, synonym or inflected form (for the spelling checker)
  terms  - name, definition, synonyms, broader and narrower terms (for the dictionary)
A source that cannot be downloaded is skipped (the build goes on and the log says which), so a site being down never
stops a release. Sources, versions and licences are written into the database (table 'sources') and shown in
Tobofry's About box.

Sources (all free for use in software, with credit):
  NLM SPECIALIST Lexicon (open source, NLM terms and conditions) - general + biomedical English, UK/US variants
  NLM MeSH descriptors and supplementary concepts (NLM terms) - medicine, biology, chemistry, public health
  Gene Ontology (CC BY 4.0), ChEBI (CC BY 4.0), Uberon (CC BY 3.0), Cell Ontology (CC BY 4.0), ENVO (CC0),
  Plant Ontology (CC BY 4.0), MONDO (CC BY 4.0), Disease Ontology (CC0), PATO (CC BY 3.0), OBI (CC BY 4.0),
  CHMO (CC BY 4.0) - OBO Foundry ontologies
  NCBI Taxonomy (public domain) - scientific names of organisms
  OpenAlex concepts (CC0) - research topics of every field (physics, engineering, computing, social sciences, ...)
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

UA = "Tobofry-dictionary-builder/1.0 (research writing assistant; mailto:tobofry.build@users.noreply.github.com)"
MAILTO = "tobofry.build@users.noreply.github.com"

LEX, MESH, ONTO, TAXO, OALEX = 1, 2, 4, 8, 16
TOKEN = re.compile(r"[A-Za-z][A-Za-z']*[A-Za-z]")
MAX_DEF = 700
MAX_LIST = 15

OBO_SOURCES = [
    ("Gene Ontology", "CC BY 4.0", ["http://purl.obolibrary.org/obo/go/go-basic.obo"]),
    ("ChEBI", "CC BY 4.0", ["http://purl.obolibrary.org/obo/chebi/chebi_core.obo",
                            "https://ftp.ebi.ac.uk/pub/databases/chebi/ontology/chebi_core.obo.gz",
                            "http://purl.obolibrary.org/obo/chebi/chebi_lite.obo"]),
    ("Uberon anatomy", "CC BY 3.0", ["http://purl.obolibrary.org/obo/uberon/uberon-basic.obo",
                                     "http://purl.obolibrary.org/obo/uberon/basic.obo"]),
    ("Cell Ontology", "CC BY 4.0", ["http://purl.obolibrary.org/obo/cl/cl-basic.obo",
                                    "http://purl.obolibrary.org/obo/cl.obo"]),
    ("Environment Ontology", "CC0", ["http://purl.obolibrary.org/obo/envo.obo"]),
    ("Plant Ontology", "CC BY 4.0", ["http://purl.obolibrary.org/obo/po.obo"]),
    ("MONDO disease ontology", "CC BY 4.0", ["http://purl.obolibrary.org/obo/mondo.obo"]),
    ("Disease Ontology", "CC0", ["http://purl.obolibrary.org/obo/doid.obo"]),
    ("PATO phenotype qualities", "CC BY 3.0", ["http://purl.obolibrary.org/obo/pato.obo"]),
    ("Ontology for Biomedical Investigations", "CC BY 4.0", ["http://purl.obolibrary.org/obo/obi.obo"]),
    ("Chemical Methods Ontology", "CC BY 4.0", ["http://purl.obolibrary.org/obo/chmo.obo"]),
]


def log(msg):
    print(msg, flush=True)


# ------------------------------------------------------------------ downloads
def download(url, dest, max_bytes=2_500_000_000, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                n = 0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    n += len(b)
                    if n > max_bytes:
                        raise IOError(f"{url} is larger than {max_bytes} bytes")
                    f.write(b)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise IOError(f"{url}: {last}")


def get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def open_maybe_gz(path):
    with open(path, "rb") as f:
        magic = f.read(2)
    return gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")


# ------------------------------------------------------------------ the database
class Out:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
            CREATE TABLE words(w TEXT PRIMARY KEY, src INTEGER NOT NULL) WITHOUT ROWID;
            CREATE TABLE terms(t TEXT NOT NULL, name TEXT NOT NULL, src TEXT NOT NULL, def TEXT,
                               syn TEXT, broader TEXT, narrower TEXT);
            CREATE TABLE sources(name TEXT, licence TEXT, version TEXT, url TEXT, words INTEGER, terms INTEGER);
        """)
        self.buf = {}
        self.job_words = set()     # different words of the source being read (for the count shown in About)
        self.nwords = 0
        self.nterms = 0

    def words_from(self, text, bit):
        for tok in TOKEN.findall(text or ""):
            if 3 <= len(tok) <= 40:
                lw = tok.lower()
                self.buf[lw] = self.buf.get(lw, 0) | bit
                if lw not in self.job_words:
                    self.job_words.add(lw)
                    self.nwords += 1
        if len(self.buf) > 400_000:
            self.flush()

    def flush(self):
        if not self.buf:
            return
        self.db.executemany("INSERT INTO words VALUES(?,?) ON CONFLICT(w) DO UPDATE SET src = src | excluded.src",
                            self.buf.items())
        self.buf = {}

    def term(self, name, src, definition="", syn=(), broader=(), narrower=()):
        name = (name or "").strip()
        if not name:
            return
        definition = re.sub(r"\s+", " ", definition or "").strip()
        if len(definition) > MAX_DEF:
            definition = definition[:MAX_DEF].rsplit(" ", 1)[0] + "…"

        def js(xs):
            xs = [x for x in dict.fromkeys(x.strip() for x in xs if x and x.strip()) if x.lower() != name.lower()]
            return json.dumps(xs[:MAX_LIST], ensure_ascii=False) if xs else None
        self.db.execute("INSERT INTO terms VALUES(?,?,?,?,?,?,?)",
                        (name.lower(), name, src, definition or None, js(syn), js(broader), js(narrower)))
        self.nterms += 1

    def source(self, name, licence, version, url, words, terms):
        self.db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)", (name, licence, version, url, words, terms))

    def close(self):
        self.flush()
        self.db.execute("CREATE INDEX terms_t ON terms(t)")
        self.db.commit()
        self.db.execute("VACUUM")
        self.db.close()


def counted(out, fn, *a):
    out.job_words = set()
    w0, t0 = out.nwords, out.nterms
    version = fn(out, *a) or ""
    out.flush()
    return version, out.nwords - w0, out.nterms - t0


# ------------------------------------------------------------------ SPECIALIST Lexicon (LRAGR: every inflected form)
def lexicon_parse(out, path):
    with open_maybe_gz(path) as f:
        for raw in io.TextIOWrapper(f, encoding="utf-8", errors="replace"):
            parts = raw.split("|")
            if len(parts) >= 2:
                out.words_from(parts[1], LEX)


def lexicon(out, tmp):
    this = date.today().year
    for year in (this + 1, this, this - 1, this - 2):
        url = f"https://data.lhncbc.nlm.nih.gov/public/lsg/lexicon/{year}/release/LEX_DOC/LRAGR"
        try:
            download(url, tmp / "LRAGR", tries=1)
        except IOError as e:
            log(f"  {year}: {e}")
            continue
        lexicon_parse(out, tmp / "LRAGR")
        return f"{year} release", url
    raise IOError("no SPECIALIST Lexicon release could be downloaded")


# ------------------------------------------------------------------ MeSH (descriptors with scope notes; supplementary names)
def _strings(el, path):
    return [x.text for x in el.findall(path) if x is not None and x.text]


def mesh_desc_parse(out, path):
    records = []
    with open_maybe_gz(path) as f:
        for _, el in ET.iterparse(f, events=("end",)):
            if el.tag != "DescriptorRecord":
                continue
            name = el.findtext("DescriptorName/String") or ""
            trees = _strings(el, "TreeNumberList/TreeNumber")
            note, syn = "", []
            for c in el.findall("ConceptList/Concept"):
                if c.get("PreferredConceptYN") == "Y":
                    note = c.findtext("ScopeNote") or ""
                syn += _strings(c, "TermList/Term/String")
            records.append((name, trees, note, syn))
            out.words_from(name + " " + " ".join(syn), MESH)
            el.clear()
    by_tree = {t: r[0] for r in records for t in r[1]}
    children = {}
    for name, trees, _, _ in records:
        for t in trees:
            parent = by_tree.get(t.rsplit(".", 1)[0]) if "." in t else None
            if parent:
                children.setdefault(parent, []).append(name)
    for name, trees, note, syn in records:
        broader = [by_tree[t.rsplit(".", 1)[0]] for t in trees if "." in t and t.rsplit(".", 1)[0] in by_tree]
        out.term(name, "MeSH", note, syn, broader, sorted(set(children.get(name, [])))[:MAX_LIST])


def mesh_supp_parse(out, path):
    with open_maybe_gz(path) as f:
        for _, el in ET.iterparse(f, events=("end",)):
            if el.tag != "SupplementalRecord":
                continue
            names = [el.findtext("SupplementalRecordName/String") or ""] + _strings(el, "ConceptList/Concept/TermList/Term/String")
            out.words_from(" ".join(names), MESH)
            el.clear()


def _mesh_files():
    base = "https://nlmpubs.nlm.nih.gov/projects/mesh/MESH_FILES/xmlmesh/"
    listing = get_text(base)
    files = set(re.findall(r'href="([^"]+)"', listing)) | set(re.findall(r"\b((?:desc|supp)\d{4}\.(?:gz|xml|zip))\b", listing))
    files = {f.rsplit("/", 1)[-1] for f in files}

    def newest(prefix):
        c = sorted((f for f in files if re.match(prefix + r"\d{4}\.(gz|xml)$", f)),
                   key=lambda f: (f[4:8], f.endswith(".gz")))
        return base + c[-1] if c else None
    return newest("desc"), newest("supp")


def mesh(out, tmp):
    desc, supp = _mesh_files()
    if not desc:
        raise IOError("MeSH descriptor file not found in the NLM listing")
    download(desc, tmp / "desc")
    mesh_desc_parse(out, tmp / "desc")
    os.remove(tmp / "desc")
    if supp:
        try:
            download(supp, tmp / "supp")
            mesh_supp_parse(out, tmp / "supp")
            os.remove(tmp / "supp")
        except Exception as e:  # noqa: BLE001
            log(f"  supplementary concepts skipped: {e}")
    return re.search(r"(\d{4})", desc.rsplit("/", 1)[-1]).group(1) + " MeSH", desc


# ------------------------------------------------------------------ OBO ontologies
OBO_DEF = re.compile(r'^def: "((?:[^"\\]|\\.)*)"')
OBO_SYN = re.compile(r'^synonym: "((?:[^"\\]|\\.)*)"\s+(EXACT|RELATED|NARROW|BROAD)')
OBO_ISA = re.compile(r"^is_a: (\S+)")


def obo_parse(out, path, src):
    terms, cur, version = {}, None, ""
    with open_maybe_gz(path) as f:
        for raw in io.TextIOWrapper(f, encoding="utf-8", errors="replace"):
            line = raw.rstrip("\n")
            if line.startswith("data-version:") and not version:
                version = line.split(":", 1)[1].strip()
            if line.startswith("["):
                cur = {"syn": [], "isa": []} if line == "[Term]" else None
                continue
            if cur is None:
                continue
            if line.startswith("id: "):
                cur["id"] = line[4:].strip()
                terms[cur["id"]] = cur
            elif line.startswith("name: "):
                cur["name"] = line[6:].strip()
            elif line.startswith("is_obsolete: true"):
                cur["obsolete"] = True
            elif (m := OBO_DEF.match(line)):
                cur["def"] = m.group(1).replace('\\"', '"')
            elif (m := OBO_SYN.match(line)):
                if m.group(2) in ("EXACT", "RELATED"):
                    cur["syn"].append(m.group(1).replace('\\"', '"'))
            elif (m := OBO_ISA.match(line)):
                cur["isa"].append(m.group(1))
    terms = {k: v for k, v in terms.items() if v.get("name") and not v.get("obsolete")}
    kids = {}
    for t in terms.values():
        for p in t["isa"]:
            if p in terms:
                kids.setdefault(p, []).append(t["name"])
    for k, t in terms.items():
        out.words_from(t["name"] + " " + " ".join(t["syn"]), ONTO)
        out.term(t["name"], src, t.get("def", ""), t["syn"], [terms[p]["name"] for p in t["isa"] if p in terms],
                 sorted(kids.get(k, []))[:MAX_LIST])
    return version


def obo(out, tmp, name, urls):
    last = None
    for url in urls:
        try:
            download(url, tmp / "onto.obo", tries=2)
            v = obo_parse(out, tmp / "onto.obo", name)
            os.remove(tmp / "onto.obo")
            return v or date.today().isoformat(), url
        except Exception as e:  # noqa: BLE001
            last = e
    raise IOError(str(last))


# ------------------------------------------------------------------ NCBI Taxonomy (scientific and common names)
SKIP_NAME = re.compile(r"\b(sp|spp|cf|aff|environmental|uncultured|unidentified|unclassified|metagenome|clone|strain|isolate)\b|\d", re.I)
TAXO_CLASSES = {"scientific name", "genbank common name", "common name", "synonym", "equivalent name"}


def taxonomy_parse(out, names_file):
    for raw in io.TextIOWrapper(names_file, encoding="utf-8", errors="replace"):
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) >= 4 and parts[3] in TAXO_CLASSES and not SKIP_NAME.search(parts[1]):
            out.words_from(parts[1], TAXO)


def taxonomy(out, tmp):
    url = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump.tar.gz"
    download(url, tmp / "taxdump.tar.gz")
    with tarfile.open(tmp / "taxdump.tar.gz", "r:gz") as tar:
        member = tar.getmember("names.dmp")
        taxonomy_parse(out, tar.extractfile(member))
    os.remove(tmp / "taxdump.tar.gz")
    return date.today().isoformat(), url


# ------------------------------------------------------------------ OpenAlex concepts (all research fields)
def openalex_add(out, results, store):
    for c in results:
        name = c.get("display_name") or ""
        anc = [a.get("display_name") for a in (c.get("ancestors") or []) if a.get("display_name")]
        lvl = c.get("level") or 0
        parents = [a.get("display_name") for a in (c.get("ancestors") or [])
                   if a.get("display_name") and (a.get("level") is None or a.get("level") == lvl - 1)]
        rel = [r.get("display_name") for r in (c.get("related_concepts") or [])[:10] if r.get("display_name")]
        store.append((name, (c.get("description") or "").strip(), parents or anc[:3], rel))
        out.words_from(name, OALEX)


def openalex_write(out, store):
    kids = {}
    for name, _, parents, _ in store:
        for p in parents:
            kids.setdefault(p, []).append(name)
    for name, desc, parents, rel in store:
        d = desc[:1].upper() + desc[1:] if desc else ""
        out.term(name, "OpenAlex", d, rel, parents, sorted(kids.get(name, []))[:MAX_LIST])


def openalex(out, tmp):
    base = ("https://api.openalex.org/concepts?per-page=200&select=display_name,description,level,ancestors,"
            f"related_concepts&mailto={MAILTO}&cursor=")
    cursor, store, pages = "*", [], 0
    while cursor and pages < 2000:
        data = json.loads(get_text(base + cursor))
        openalex_add(out, data.get("results") or [], store)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        if not data.get("results"):
            break
        time.sleep(0.12)
    if not store:
        raise IOError("OpenAlex returned no concepts")
    openalex_write(out, store)
    return date.today().isoformat(), "https://api.openalex.org/concepts"


# ------------------------------------------------------------------ main
def build(out_path, only=None):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        db_path = tmp / "research_dict.db"
        out = Out(db_path)
        jobs = [("NLM SPECIALIST Lexicon", "NLM SPECIALIST NLP Tools terms and conditions", lexicon, ()),
                ("NLM Medical Subject Headings (MeSH)", "NLM terms and conditions; courtesy of the U.S. National "
                 "Library of Medicine", mesh, ())]
        jobs += [(n, lic, lambda o, t, n=n, u=u: obo(o, t, n, u), ()) for n, lic, u in OBO_SOURCES]
        jobs += [("NCBI Taxonomy", "public domain (U.S. National Center for Biotechnology Information)", taxonomy, ()),
                 ("OpenAlex concepts", "CC0", openalex, ())]
        done = 0
        for name, licence, fn, _ in jobs:
            if only and not any(o.lower() in name.lower() for o in only):
                continue
            t0 = time.time()
            log(f"- {name}")
            try:
                (version, url), w, t = (lambda r: ((r[0][0], r[0][1]), r[1], r[2]))(counted(out, fn, tmp))
                out.source(name, licence, version, url, w, t)
                done += 1
                log(f"  ok: {w:,} words, {t:,} terms, version {version} ({time.time() - t0:.0f} s)")
            except Exception as e:  # noqa: BLE001
                out.flush()
                log(f"  SKIPPED: {e}")
        out.close()
        if not done:
            log("No source could be downloaded; the research dictionary was not changed.")
            return 1
        with open(db_path, "rb") as src, gzip.open(out_path, "wb", compresslevel=6) as dst:
            while True:
                b = src.read(1 << 20)
                if not b:
                    break
                dst.write(b)
    log(f"Written {out_path} ({out_path.stat().st_size / 1e6:.1f} MB, {done} sources)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tobofry/data/research_dict.db.gz")
    ap.add_argument("--only", nargs="*", help="build only these sources (name fragments), for testing")
    sys.exit(build(ap.parse_args().out, ap.parse_args().only))
