"""Storage for stage-2 features (systematic review, PDF library, lab notebook, protocols, inventory),
kept in the same SQLite database as the projects."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json

SCHEMA2 = """
CREATE TABLE IF NOT EXISTS sr_records(
  id INTEGER PRIMARY KEY, project_id INTEGER, title TEXT, abstract TEXT, authors TEXT, year TEXT, journal TEXT,
  doi TEXT, pmid TEXT, source TEXT, duplicate_of INTEGER, ta_decision TEXT DEFAULT '', ta_reason TEXT DEFAULT '',
  ai_hint TEXT DEFAULT '', retrieved INTEGER DEFAULT 1, ft_decision TEXT DEFAULT '', ft_reason TEXT DEFAULT '',
  notes TEXT DEFAULT '', extraction TEXT DEFAULT '', rob TEXT DEFAULT '', created TEXT);
CREATE TABLE IF NOT EXISTS sr_protocol(project_id INTEGER PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS pdf_docs(
  id INTEGER PRIMARY KEY, project_id INTEGER, path TEXT, title TEXT, pages INTEGER, doi TEXT, added TEXT);
CREATE TABLE IF NOT EXISTS pdf_pages(doc_id INTEGER, page INTEGER, text TEXT);
CREATE TABLE IF NOT EXISTS eln(
  id INTEGER PRIMARY KEY, project_id INTEGER, ts TEXT, author TEXT, title TEXT, body TEXT, attachments TEXT,
  prev_hash TEXT, hash TEXT, amends INTEGER);
CREATE TABLE IF NOT EXISTS protocols(id INTEGER PRIMARY KEY, title TEXT, version INTEGER, steps TEXT, notes TEXT,
  updated TEXT);
CREATE TABLE IF NOT EXISTS inventory(id INTEGER PRIMARY KEY, name TEXT, catalog TEXT, lot TEXT, supplier TEXT,
  location TEXT, quantity TEXT, unit TEXT, expiry TEXT, min_qty TEXT, notes TEXT, updated TEXT);
"""


def _now():
    return _dt.datetime.now().isoformat(timespec="seconds")


class Store2:
    def __init__(self, db):
        self.db = db
        with db.lock:
            db.con.executescript(SCHEMA2)
            try:
                db.con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS pdf_fts USING fts5(text, doc_id UNINDEXED, "
                               "page UNINDEXED)")
                self.fts = True
            except Exception:
                self.fts = False
            db.con.commit()

    # ------------------------------------------------------------------ systematic review
    def sr_add(self, pid, recs, source=""):
        from .core.references import clean_doi
        existing = self.sr_list(pid)
        by_doi = {clean_doi(r["doi"]): r["id"] for r in existing if r["doi"]}
        by_title = {_norm(r["title"]): r["id"] for r in existing if r["title"]}
        added = dups = 0
        for r in recs:
            doi = clean_doi(r.get("doi", "") or "")
            t = _norm(r.get("title", ""))
            dup = by_doi.get(doi) if doi else None
            dup = dup or (by_title.get(t) if t else None)
            authors = r.get("authors", "")
            if isinstance(authors, list):
                authors = "; ".join(authors)
            cur = self.db._x("INSERT INTO sr_records(project_id,title,abstract,authors,year,journal,doi,pmid,source,"
                             "duplicate_of,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (pid, r.get("title", ""), r.get("abstract", ""), authors, str(r.get("year", "") or ""),
                              r.get("journal", ""), doi, str(r.get("pmid", "") or ""), source or r.get("source", ""),
                              dup, _now()))
            if dup:
                dups += 1
            else:
                added += 1
                if doi:
                    by_doi[doi] = cur.lastrowid
                if t:
                    by_title[t] = cur.lastrowid
        return added, dups

    def sr_list(self, pid, stage=None):
        rows = self.db._all("SELECT * FROM sr_records WHERE project_id=? ORDER BY id", (pid,))
        if stage == "unique":
            return [r for r in rows if not r["duplicate_of"]]
        if stage == "ta":
            return [r for r in rows if not r["duplicate_of"]]
        if stage == "ft":
            return [r for r in rows if not r["duplicate_of"] and r["ta_decision"] == "include"]
        if stage == "included":
            return [r for r in rows if not r["duplicate_of"] and r["ta_decision"] == "include"
                    and r["ft_decision"] == "include"]
        return rows

    def sr_update(self, rid, **f):
        cols = [c for c in f if c in ("ta_decision", "ta_reason", "ai_hint", "retrieved", "ft_decision", "ft_reason",
                                      "notes", "extraction", "rob", "title", "abstract", "year", "doi")]
        if cols:
            self.db._x(f"UPDATE sr_records SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                       tuple(f[c] for c in cols) + (rid,))

    def sr_delete(self, rid):
        self.db._x("DELETE FROM sr_records WHERE id=?", (rid,))

    def sr_protocol(self, pid, data=None):
        if data is not None:
            self.db._x("INSERT OR REPLACE INTO sr_protocol(project_id,data) VALUES(?,?)", (pid, json.dumps(data)))
            return data
        r = self.db._one("SELECT data FROM sr_protocol WHERE project_id=?", (pid,))
        return json.loads(r["data"]) if r else {}

    def prisma_counts(self, pid):
        rows = self.sr_list(pid)
        uniq = [r for r in rows if not r["duplicate_of"]]
        ta_inc = [r for r in uniq if r["ta_decision"] == "include"]
        not_ret = [r for r in ta_inc if not r["retrieved"]]
        assessed = [r for r in ta_inc if r["retrieved"]]
        reasons = {}
        for r in assessed:
            if r["ft_decision"] == "exclude":
                k = r["ft_reason"] or "Other"
                reasons[k] = reasons.get(k, 0) + 1
        return {"identified": len(rows), "duplicates": len(rows) - len(uniq), "screened": len(uniq),
                "excluded_ta": sum(1 for r in uniq if r["ta_decision"] == "exclude"),
                "undecided_ta": sum(1 for r in uniq if not r["ta_decision"]),
                "sought": len(ta_inc), "not_retrieved": len(not_ret), "assessed": len(assessed),
                "excluded_ft": reasons, "included": sum(1 for r in assessed if r["ft_decision"] == "include")}

    # ------------------------------------------------------------------ PDF library
    def pdf_add(self, pid, path, title, pages_text, doi=""):
        cur = self.db._x("INSERT INTO pdf_docs(project_id,path,title,pages,doi,added) VALUES(?,?,?,?,?,?)",
                         (pid, str(path), title, len(pages_text), doi, _now()))
        did = cur.lastrowid
        with self.db.lock:
            for i, t in enumerate(pages_text, 1):
                self.db.con.execute("INSERT INTO pdf_pages(doc_id,page,text) VALUES(?,?,?)", (did, i, t))
                if self.fts:
                    self.db.con.execute("INSERT INTO pdf_fts(text,doc_id,page) VALUES(?,?,?)", (t, did, i))
            self.db.con.commit()
        return did

    def pdf_list(self, pid):
        return self.db._all("SELECT * FROM pdf_docs WHERE project_id=? ORDER BY id DESC", (pid,))

    def pdf_delete(self, did):
        self.db._x("DELETE FROM pdf_docs WHERE id=?", (did,))
        self.db._x("DELETE FROM pdf_pages WHERE doc_id=?", (did,))
        if self.fts:
            self.db._x("DELETE FROM pdf_fts WHERE doc_id=?", (did,))

    def pdf_pages(self, did):
        return self.db._all("SELECT page, text FROM pdf_pages WHERE doc_id=? ORDER BY page", (did,))

    def pdf_search(self, pid, query, doc_ids=None, limit=12):
        """Best matching pages: FTS5 BM25 ranking when available, else word overlap."""
        docs = {d["id"]: d for d in self.pdf_list(pid)}
        if doc_ids:
            docs = {k: v for k, v in docs.items() if k in doc_ids}
        if not docs:
            return []
        words = [w for w in _words(query) if len(w) > 2][:12]
        if not words:
            return []
        out = []
        if self.fts:
            q = " OR ".join(f'"{w}"' for w in words)
            try:
                rows = self.db._all("SELECT doc_id, page, text, bm25(pdf_fts) AS score FROM pdf_fts WHERE pdf_fts "
                                    "MATCH ? ORDER BY score LIMIT 200", (q,))
                out = [r for r in rows if r["doc_id"] in docs]
            except Exception:
                out = []
        if not out:
            rows = self.db._all("SELECT doc_id, page, text FROM pdf_pages WHERE doc_id IN (%s)" %
                                ",".join("?" * len(docs)), tuple(docs))
            for r in rows:
                t = r["text"].lower()
                sc = sum(t.count(w) for w in words)
                if sc:
                    out.append(dict(r, score=-sc))
            out.sort(key=lambda r: r["score"])
        res = []
        for r in out[:limit]:
            res.append({"doc_id": r["doc_id"], "title": docs[r["doc_id"]]["title"], "page": r["page"],
                        "path": docs[r["doc_id"]]["path"], "passage": best_passage(r["text"], words)})
        return res

    # ------------------------------------------------------------------ lab notebook (hash chain)
    def eln_add(self, pid, author, title, body, attachments=(), amends=None):
        last = self.db._one("SELECT hash FROM eln ORDER BY id DESC LIMIT 1")
        prev = last["hash"] if last else "0" * 64
        ts = _now()
        att = json.dumps([{"name": a["name"], "sha256": a["sha256"]} for a in attachments])
        h = hashlib.sha256("|".join([prev, ts, str(pid), author, title, body, att, str(amends or "")])
                           .encode("utf-8")).hexdigest()
        self.db._x("INSERT INTO eln(project_id,ts,author,title,body,attachments,prev_hash,hash,amends) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", (pid, ts, author, title, body, att, prev, h, amends))
        return h

    def eln_list(self, pid=None):
        if pid:
            return self.db._all("SELECT * FROM eln WHERE project_id=? ORDER BY id DESC", (pid,))
        return self.db._all("SELECT * FROM eln ORDER BY id DESC")

    def eln_verify(self):
        """Recompute the chain. Returns (ok, first_bad_id)."""
        prev = "0" * 64
        for r in self.db._all("SELECT * FROM eln ORDER BY id"):
            h = hashlib.sha256("|".join([prev, r["ts"], str(r["project_id"]), r["author"], r["title"], r["body"],
                                         r["attachments"], str(r["amends"] or "")]).encode("utf-8")).hexdigest()
            if r["prev_hash"] != prev or r["hash"] != h:
                return False, r["id"]
            prev = r["hash"]
        return True, None

    # ------------------------------------------------------------------ protocols
    def proto_save(self, title, steps, notes="", pid=None):
        if pid:
            v = self.db._one("SELECT version FROM protocols WHERE id=?", (pid,))
            self.db._x("UPDATE protocols SET title=?, steps=?, notes=?, version=?, updated=? WHERE id=?",
                       (title, json.dumps(steps), notes, (v["version"] if v else 0) + 1, _now(), pid))
            return pid
        return self.db._x("INSERT INTO protocols(title,version,steps,notes,updated) VALUES(?,?,?,?,?)",
                          (title, 1, json.dumps(steps), notes, _now())).lastrowid

    def proto_list(self):
        return [dict(r, steps=json.loads(r["steps"] or "[]")) for r in
                self.db._all("SELECT * FROM protocols ORDER BY title")]

    def proto_delete(self, pid):
        self.db._x("DELETE FROM protocols WHERE id=?", (pid,))

    # ------------------------------------------------------------------ inventory
    INV = ("name", "catalog", "lot", "supplier", "location", "quantity", "unit", "expiry", "min_qty", "notes")

    def inv_save(self, rec, iid=None):
        vals = tuple(str(rec.get(c, "") or "") for c in self.INV)
        if iid:
            self.db._x(f"UPDATE inventory SET {', '.join(c + '=?' for c in self.INV)}, updated=? WHERE id=?",
                       vals + (_now(), iid))
            return iid
        return self.db._x(f"INSERT INTO inventory({','.join(self.INV)},updated) VALUES({','.join('?' * 11)})",
                          vals + (_now(),)).lastrowid

    def inv_list(self):
        return self.db._all("SELECT * FROM inventory ORDER BY name")

    def inv_delete(self, iid):
        self.db._x("DELETE FROM inventory WHERE id=?", (iid,))

    def inv_alerts(self, days=30):
        today = _dt.date.today()
        out = []
        for r in self.inv_list():
            try:
                if r["expiry"]:
                    d = (_dt.date.fromisoformat(r["expiry"]) - today).days
                    if d < 0:
                        out.append((r, f"expired {-d} days ago"))
                    elif d <= days:
                        out.append((r, f"expires in {d} days"))
            except ValueError:
                pass
            try:
                if r["min_qty"] and float(r["quantity"] or 0) <= float(r["min_qty"]):
                    out.append((r, f"low stock ({r['quantity']} {r['unit']})"))
            except ValueError:
                pass
        return out


def _norm(s):
    import re
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _words(s):
    import re
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def best_passage(text, words, width=600):
    """The window of the page text with the most query words."""
    low = text.lower()
    best, best_i = -1, 0
    step = 120
    for i in range(0, max(1, len(text) - width + step), step):
        seg = low[i:i + width]
        sc = sum(seg.count(w) for w in words)
        if sc > best:
            best, best_i = sc, i
    s = text[best_i:best_i + width].replace("\n", " ")
    return ("…" if best_i else "") + s.strip() + ("…" if best_i + width < len(text) else "")
