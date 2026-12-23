"""Local project database (SQLite) and project folders.

Uploaded files are COPIED into the project folder and marked read-only; outputs are always new files.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '', topic TEXT DEFAULT '',
  field TEXT DEFAULT '', manuscript_type TEXT DEFAULT '', confidential INTEGER DEFAULT 0,
  folder TEXT NOT NULL, created TEXT, updated TEXT, archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS uploads(
  id INTEGER PRIMARY KEY, project_id INTEGER, filename TEXT, stored_path TEXT, sha256 TEXT,
  kind TEXT, words_body INTEGER, words_total INTEGER, uploaded TEXT, version INTEGER);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, project_id INTEGER, upload_id INTEGER, kind TEXT, model TEXT, started TEXT,
  finished TEXT, status TEXT, out_dir TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, project_id INTEGER, title TEXT, status TEXT DEFAULT 'open', source TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, created TEXT, level TEXT, text TEXT, project_id INTEGER, read INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts TEXT, project_id INTEGER, module TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS search_log(
  id INTEGER PRIMARY KEY, ts TEXT, project_id INTEGER, module TEXT, sources TEXT, query TEXT, results INTEGER);
CREATE TABLE IF NOT EXISTS lit_saved(
  id INTEGER PRIMARY KEY, project_id INTEGER, saved TEXT, key TEXT, data TEXT, UNIQUE(project_id, key));
CREATE TABLE IF NOT EXISTS refs(
  id INTEGER PRIMARY KEY, project_id INTEGER, key TEXT, data TEXT, added TEXT, UNIQUE(project_id, key));
CREATE TABLE IF NOT EXISTS watches(
  id INTEGER PRIMARY KEY, project_id INTEGER, query TEXT, active INTEGER DEFAULT 1, created TEXT, last_run TEXT);
CREATE TABLE IF NOT EXISTS monitor_items(
  id INTEGER PRIMARY KEY, watch_id INTEGER, key TEXT, data TEXT, found TEXT, UNIQUE(watch_id, key));
CREATE TABLE IF NOT EXISTS daily_notes(
  id INTEGER PRIMARY KEY, project_id INTEGER, day TEXT, text TEXT, path TEXT);
CREATE TABLE IF NOT EXISTS prompts(
  id INTEGER PRIMARY KEY, name TEXT, category TEXT, text TEXT, builtin INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0,
  created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS prompt_versions(
  id INTEGER PRIMARY KEY, prompt_id INTEGER, saved TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS assistant_runs(
  id INTEGER PRIMARY KEY, project_id INTEGER, created TEXT, prompt TEXT, command TEXT, inputs TEXT, output TEXT,
  model TEXT);
CREATE TABLE IF NOT EXISTS ip_records(
  id INTEGER PRIMARY KEY, kind TEXT, title TEXT, office TEXT, app_no TEXT, filed TEXT, status TEXT,
  next_action TEXT, deadline TEXT, notes TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS shared_notes(
  id INTEGER PRIMARY KEY, project_id INTEGER, created TEXT, author TEXT, text TEXT);
"""


def now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._-]+", "_", s).strip(" ._") or "project"


def word_counts(path) -> tuple[int, int]:
    """(body words excluding references/back matter, total words)."""
    from .core.extract import read_manuscript

    ms = read_manuscript(path)
    total = sum(len(p.text.split()) for p in ms.paras)
    body = sum(len(p.text.split()) for p in ms.paras
               if p.section not in ("references", "back_matter") and not p.is_heading)
    return body, total


class ProjectDB:
    def __init__(self, db_path, projects_root):
        self.path = Path(db_path)
        self.root = Path(projects_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(str(self.path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        cols = [r[1] for r in self.con.execute("PRAGMA table_info(tasks)")]
        if "done_at" not in cols:
            self.con.execute("ALTER TABLE tasks ADD COLUMN done_at TEXT")
        pcols = [r[1] for r in self.con.execute("PRAGMA table_info(projects)")]
        for c in ("journal", "journal_issn", "ref_style", "cite_format", "style_source"):
            if c not in pcols:
                self.con.execute(f"ALTER TABLE projects ADD COLUMN {c} TEXT DEFAULT ''")
        self.con.commit()

    def _x(self, sql, args=()):
        with self.lock:
            cur = self.con.execute(sql, args)
            self.con.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def _one(self, sql, args=()):
        r = self._all(sql, args)
        return r[0] if r else None

    # ------------------------------------------------------------- audit / notes
    def audit(self, action, detail="", project_id=None, module=""):
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        self._x("INSERT INTO audit(ts,project_id,module,action,detail) VALUES(?,?,?,?,?)",
                (now(), project_id, module, action, detail))

    def list_audit(self, limit=-1):
        return self._all("SELECT a.*, p.name AS project FROM audit a LEFT JOIN projects p ON p.id=a.project_id "
                         "ORDER BY a.id DESC LIMIT ?", (limit,))

    # ------------------------------------------------------------------ IP Manager
    def list_ip(self):
        return self._all("SELECT * FROM ip_records ORDER BY COALESCE(NULLIF(deadline,''),'9999'), id DESC")

    def add_ip(self, **f):
        cols = ("kind", "title", "office", "app_no", "filed", "status", "next_action", "deadline", "notes")
        self._x(f"INSERT INTO ip_records({','.join(cols)},created,updated) VALUES({','.join('?' * len(cols))},?,?)",
                tuple(f.get(c, "") for c in cols) + (now(), now()))

    def update_ip(self, rid, **f):
        cols = [c for c in f if c in ("kind", "title", "office", "app_no", "filed", "status", "next_action",
                                      "deadline", "notes")]
        if cols:
            self._x(f"UPDATE ip_records SET {', '.join(c + '=?' for c in cols)}, updated=? WHERE id=?",
                    tuple(f[c] for c in cols) + (now(), rid))

    def delete_ip(self, rid):
        self._x("DELETE FROM ip_records WHERE id=?", (rid,))

    def notify(self, text, level="info", project_id=None):
        self._x("INSERT INTO notifications(created,level,text,project_id) VALUES(?,?,?,?)",
                (now(), level, text, project_id))

    def list_notifications(self, limit=-1):
        return self._all("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,))

    def mark_notifications_read(self):
        self._x("UPDATE notifications SET read=1")

    def unread_count(self):
        return self._one("SELECT COUNT(*) n FROM notifications WHERE read=0")["n"]

    # ------------------------------------------------------------- projects
    def create_project(self, name, description="", confidential=False):
        folder = self.root / safe_name(name)
        i = 2
        while folder.exists():
            folder = self.root / f"{safe_name(name)} ({i})"
            i += 1
        for sub in ("uploads", "runs", "exports", "analyses", "figures", "documents", "editorial"):
            (folder / sub).mkdir(parents=True, exist_ok=True)
        cur = self._x("INSERT INTO projects(name,description,confidential,folder,created,updated) VALUES(?,?,?,?,?,?)",
                      (name, description, int(confidential), str(folder), now(), now()))
        pid = cur.lastrowid
        self.audit("project created", {"name": name, "folder": str(folder)}, pid, "Project Manager")
        return pid

    def list_projects(self, text="", include_archived=False):
        sql = "SELECT * FROM projects WHERE 1=1"
        args = []
        if not include_archived:
            sql += " AND archived=0"
        if text:
            sql += " AND (name LIKE ? OR description LIKE ? OR topic LIKE ? OR field LIKE ?)"
            args += [f"%{text}%"] * 4
        return self._all(sql + " ORDER BY updated DESC", args)

    def get_project(self, pid):
        return self._one("SELECT * FROM projects WHERE id=?", (pid,))

    def update_project(self, pid, **fields):
        allowed = {"name", "description", "topic", "field", "manuscript_type", "confidential", "archived",
                   "journal", "journal_issn", "ref_style", "cite_format", "style_source"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields) + ", updated=?"
        self._x(f"UPDATE projects SET {sets} WHERE id=?", (*fields.values(), now(), pid))
        self.audit("project updated", fields, pid, "Project Manager")

    # ------------------------------------------------------------- uploads
    def add_upload(self, pid, src):
        src = Path(src)
        proj = self.get_project(pid)
        # next version number: one more than the highest so far (counting rows went wrong after a deletion and
        # overwrote a newer version, or failed on Windows because stored versions are read-only)
        n = (self._one("SELECT MAX(version) n FROM uploads WHERE project_id=?", (pid,))["n"] or 0) + 1
        folder = Path(proj["folder"]) / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        while any(folder.glob(f"v{n:02d}_*")):
            n += 1
        dest = folder / f"v{n:02d}_{safe_name(src.stem)}{src.suffix.lower()}"
        shutil.copyfile(src, dest)
        try:
            shutil.copystat(src, dest)
        except OSError:
            pass
        try:
            os.chmod(dest, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)  # originals are read-only
        except Exception:
            pass
        try:
            body, total = word_counts(dest)
        except Exception:
            body, total = None, None
        digest = sha256(dest)
        cur = self._x("INSERT INTO uploads(project_id,filename,stored_path,sha256,kind,words_body,words_total,uploaded,version) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (pid, src.name, str(dest), digest, src.suffix.lower().lstrip("."), body, total, now(), n))
        self._x("UPDATE projects SET updated=? WHERE id=?", (now(), pid))
        self.audit("manuscript uploaded", {"file": src.name, "version": n, "sha256": digest}, pid, "Project Manager")
        return cur.lastrowid

    def list_uploads(self, pid):
        return self._all("SELECT * FROM uploads WHERE project_id=? ORDER BY id DESC", (pid,))

    def get_upload(self, uid):
        return self._one("SELECT * FROM uploads WHERE id=?", (uid,))

    # ------------------------------------------------------------- runs
    def start_run(self, pid, uid, kind, model):
        cur = self._x("INSERT INTO runs(project_id,upload_id,kind,model,started,status) VALUES(?,?,?,?,?,?)",
                      (pid, uid, kind, model, now(), "running"))
        self.audit("revision started", {"upload_id": uid, "kind": kind, "model": model}, pid, "Manuscript Studio")
        return cur.lastrowid

    def finish_run(self, rid, status, out_dir="", summary=None):
        self._x("UPDATE runs SET finished=?, status=?, out_dir=?, summary=? WHERE id=?",
                (now(), status, str(out_dir), json.dumps(summary or {}), rid))
        r = self._one("SELECT * FROM runs WHERE id=?", (rid,))
        self.audit(f"revision {status}", {"run": rid, "out_dir": str(out_dir), **(summary or {})},
                   r["project_id"], "Manuscript Studio")

    def list_runs(self, pid):
        return self._all("SELECT r.*, u.filename FROM runs r LEFT JOIN uploads u ON u.id=r.upload_id "
                         "WHERE r.project_id=? ORDER BY r.id DESC", (pid,))

    # ------------------------------------------------------------- tasks
    def add_task(self, pid, title, source=""):
        self._x("INSERT INTO tasks(project_id,title,source,created) VALUES(?,?,?,?)", (pid, title, source, now()))

    def list_tasks(self, pid=None, status=None):
        sql = "SELECT t.*, p.name AS project FROM tasks t LEFT JOIN projects p ON p.id=t.project_id WHERE 1=1"
        args = []
        if pid is not None:
            sql += " AND t.project_id=?"
            args.append(pid)
        if status:
            sql += " AND t.status=?"
            args.append(status)
        return self._all(sql + " ORDER BY t.id DESC", args)

    def set_task_status(self, tid, status):
        self._x("UPDATE tasks SET status=?, done_at=? WHERE id=?", (status, now() if status == "done" else None, tid))

    def stats(self):
        q = lambda s: self._one(s)["n"]  # noqa: E731
        return {"projects": q("SELECT COUNT(*) n FROM projects WHERE archived=0"),
                "manuscripts": q("SELECT COUNT(*) n FROM uploads"),
                "revisions": q("SELECT COUNT(*) n FROM runs WHERE status='finished'"),
                "open_tasks": q("SELECT COUNT(*) n FROM tasks WHERE status='open'")}

    # ------------------------------------------------------------- uploads from packages
    def register_upload(self, pid, filename, stored, digest, kind, wb, wt, version):
        self._x("INSERT INTO uploads(project_id,filename,stored_path,sha256,kind,words_body,words_total,uploaded,version) "
                "VALUES(?,?,?,?,?,?,?,?,?)", (pid, filename, stored, digest, kind, wb, wt, now(), version))

    # ------------------------------------------------------------- search log / literature
    def log_search(self, pid, module, sources, query, n):
        self._x("INSERT INTO search_log(ts,project_id,module,sources,query,results) VALUES(?,?,?,?,?,?)",
                (now(), pid, module, sources, query, n))

    def list_search_log(self, pid=None, limit=-1):
        if pid:
            return self._all("SELECT * FROM search_log WHERE project_id=? ORDER BY id DESC LIMIT ?", (pid, limit))
        return self._all("SELECT * FROM search_log ORDER BY id DESC LIMIT ?", (limit,))

    @staticmethod
    def _rkey(r):
        import re as _re
        return ("doi:" + r["doi"].lower()) if r.get("doi") else "t:" + _re.sub(r"\W+", "", (r.get("title") or "").lower())[:90]

    def save_lit(self, pid, rec):
        cur = self._x("INSERT OR IGNORE INTO lit_saved(project_id,saved,key,data) VALUES(?,?,?,?)",
                      (pid, now(), self._rkey(rec), json.dumps(rec, ensure_ascii=False)))
        return cur.rowcount > 0

    def list_lit(self, pid):
        return [dict(json.loads(r["data"]), _id=r["id"], _saved=r["saved"])
                for r in self._all("SELECT * FROM lit_saved WHERE project_id=? ORDER BY id DESC", (pid,))]

    # ------------------------------------------------------------- reference library
    def add_reference(self, pid, rec):
        rec = {k: v for k, v in rec.items() if not k.startswith("_")}
        cur = self._x("INSERT OR IGNORE INTO refs(project_id,key,data,added) VALUES(?,?,?,?)",
                      (pid, self._rkey(rec), json.dumps(rec, ensure_ascii=False), now()))
        return cur.rowcount > 0

    def list_references(self, pid):
        return [dict(json.loads(r["data"]), _id=r["id"])
                for r in self._all("SELECT * FROM refs WHERE project_id=? ORDER BY id", (pid,))]

    def delete_reference(self, rid):
        self._x("DELETE FROM refs WHERE id=?", (rid,))

    # ------------------------------------------------------------- monitor
    def add_watch(self, pid, query):
        self._x("INSERT INTO watches(project_id,query,created) VALUES(?,?,?)", (pid, query, now()))
        self.audit("watch list added", {"query": query}, pid, "Daily AI Monitor")

    def list_watches(self, pid=None, active_only=False):
        sql, a = "SELECT * FROM watches WHERE 1=1", []
        if pid:
            sql += " AND project_id=?"
            a.append(pid)
        if active_only:
            sql += " AND active=1"
        return self._all(sql + " ORDER BY id", a)

    def set_watch_active(self, wid, active):
        self._x("UPDATE watches SET active=? WHERE id=?", (int(active), wid))

    def delete_watch(self, wid):
        self._x("DELETE FROM watches WHERE id=?", (wid,))

    def touch_watch(self, wid):
        self._x("UPDATE watches SET last_run=? WHERE id=?", (now(), wid))

    def add_monitor_item(self, wid, rec):
        cur = self._x("INSERT OR IGNORE INTO monitor_items(watch_id,key,data,found) VALUES(?,?,?,?)",
                      (wid, self._rkey(rec), json.dumps(rec, ensure_ascii=False), now()))
        return cur.rowcount > 0

    def add_note(self, pid, day, text, path):
        self._x("DELETE FROM daily_notes WHERE project_id=? AND day=?", (pid, day))
        self._x("INSERT INTO daily_notes(project_id,day,text,path) VALUES(?,?,?,?)", (pid, day, text, path))

    def list_notes(self, pid):
        return self._all("SELECT * FROM daily_notes WHERE project_id=? ORDER BY day DESC", (pid,))

    def last_monitor_day(self):
        r = self._one("SELECT MAX(day) d FROM daily_notes")
        return r["d"] if r else None

    # ------------------------------------------------------------- shared notes
    def add_shared_note(self, pid, author, text, created=None):
        self._x("INSERT INTO shared_notes(project_id,created,author,text) VALUES(?,?,?,?)",
                (pid, created or now(), author, text))

    def list_shared_notes(self, pid):
        return self._all("SELECT * FROM shared_notes WHERE project_id=? ORDER BY id DESC", (pid,))

    # ------------------------------------------------------------- prompt library
    def seed_prompts(self, builtins, force=False):
        have = {r["name"] for r in self._all("SELECT name FROM prompts WHERE builtin=1")}
        n = 0
        for b in builtins:
            if b["name"] not in have:
                self._x("INSERT INTO prompts(name,category,text,builtin,created,updated) VALUES(?,?,?,?,?,?)",
                        (b["name"], b["category"], b["text"], 1, now(), now()))
                n += 1
            elif force:
                self._x("UPDATE prompts SET deleted=0 WHERE builtin=1 AND name=?", (b["name"],))
        return n

    def list_prompts(self, deleted=False, text=""):
        sql = "SELECT * FROM prompts WHERE deleted=?"
        a = [1 if deleted else 0]
        if text:
            sql += " AND (name LIKE ? OR category LIKE ? OR text LIKE ?)"
            a += [f"%{text}%"] * 3
        return self._all(sql + " ORDER BY category, name", a)

    def get_prompt(self, pid):
        return self._one("SELECT * FROM prompts WHERE id=?", (pid,))

    def add_prompt(self, name, category, text):
        cur = self._x("INSERT INTO prompts(name,category,text,created,updated) VALUES(?,?,?,?,?)",
                      (name, category, text, now(), now()))
        self.audit("prompt added", {"name": name}, module="Prompt Library")
        return cur.lastrowid

    def update_prompt(self, pid, name, category, text):
        old = self.get_prompt(pid)
        if old and old["text"] != text:
            self._x("INSERT INTO prompt_versions(prompt_id,saved,text) VALUES(?,?,?)", (pid, now(), old["text"]))
        self._x("UPDATE prompts SET name=?, category=?, text=?, updated=? WHERE id=?", (name, category, text, now(), pid))
        self.audit("prompt edited", {"name": name}, module="Prompt Library")

    def delete_prompt(self, pid, permanent=False):
        p = self.get_prompt(pid)
        if permanent:
            self._x("DELETE FROM prompts WHERE id=?", (pid,))
            self._x("DELETE FROM prompt_versions WHERE prompt_id=?", (pid,))
        else:
            self._x("UPDATE prompts SET deleted=1 WHERE id=?", (pid,))
        self.audit("prompt deleted" + (" permanently" if permanent else ""), {"name": p and p["name"]},
                   module="Prompt Library")

    def restore_prompt(self, pid):
        self._x("UPDATE prompts SET deleted=0 WHERE id=?", (pid,))

    def prompt_versions(self, pid):
        return self._all("SELECT * FROM prompt_versions WHERE prompt_id=? ORDER BY id DESC", (pid,))

    # ------------------------------------------------------------- assistant
    def add_assistant_run(self, pid, prompt, command, inputs, output, model):
        cur = self._x("INSERT INTO assistant_runs(project_id,created,prompt,command,inputs,output,model) "
                      "VALUES(?,?,?,?,?,?,?)", (pid, now(), prompt, command, json.dumps(inputs), output, model))
        self.audit("assistant command run", {"prompt": prompt, "command": command[:200]}, pid, "AI Assistant")
        return cur.lastrowid

    def list_assistant_runs(self, pid=None):
        if pid:
            return self._all("SELECT * FROM assistant_runs WHERE project_id=? ORDER BY id DESC", (pid,))
        return self._all("SELECT * FROM assistant_runs ORDER BY id DESC")

    def update_assistant_output(self, rid, output):
        self._x("UPDATE assistant_runs SET output=? WHERE id=?", (output, rid))

    def delete_assistant_run(self, rid):
        self._x("DELETE FROM assistant_runs WHERE id=?", (rid,))

    # ------------------------------------------------------------- edit / delete everywhere
    def delete_project(self, pid):
        for t, c in (("uploads", "project_id"), ("runs", "project_id"), ("tasks", "project_id"),
                     ("notifications", "project_id"), ("lit_saved", "project_id"), ("refs", "project_id"),
                     ("daily_notes", "project_id"), ("shared_notes", "project_id"), ("search_log", "project_id"),
                     ("assistant_runs", "project_id")):
            self._x(f"DELETE FROM {t} WHERE {c}=?", (pid,))
        for w in self.list_watches(pid):
            self._x("DELETE FROM monitor_items WHERE watch_id=?", (w["id"],))
        self._x("DELETE FROM watches WHERE project_id=?", (pid,))
        self._x("DELETE FROM projects WHERE id=?", (pid,))
        self.audit("project deleted", {"project_id": pid}, None, "Project Manager")

    def rename_upload(self, uid, name):
        self._x("UPDATE uploads SET filename=? WHERE id=?", (name, uid))

    def delete_upload(self, uid):
        u = self.get_upload(uid)
        self._x("DELETE FROM uploads WHERE id=?", (uid,))
        if u:
            self.audit("manuscript version deleted", {"file": u["filename"], "version": u["version"]},
                       u["project_id"], "Project Manager")

    def delete_run(self, rid):
        r = self._one("SELECT * FROM runs WHERE id=?", (rid,))
        self._x("DELETE FROM runs WHERE id=?", (rid,))
        if r:
            self.audit("revision run deleted", {"run": rid}, r["project_id"], "Project Manager")

    def update_task(self, tid, title):
        self._x("UPDATE tasks SET title=? WHERE id=?", (title, tid))

    def delete_task(self, tid):
        self._x("DELETE FROM tasks WHERE id=?", (tid,))

    def delete_notification(self, nid):
        self._x("DELETE FROM notifications WHERE id=?", (nid,))

    def clear_notifications(self):
        self._x("DELETE FROM notifications")

    def delete_lit(self, lid):
        self._x("DELETE FROM lit_saved WHERE id=?", (lid,))

    def clear_search_log(self, pid):
        self._x("DELETE FROM search_log WHERE project_id=?", (pid,))

    def update_reference(self, rid, rec):
        rec = {k: v for k, v in rec.items() if not k.startswith("_")}
        self._x("UPDATE refs SET data=?, key=? WHERE id=?", (json.dumps(rec, ensure_ascii=False), self._rkey(rec) +
                f"#{rid}", rid))

    def update_watch(self, wid, query):
        self._x("UPDATE watches SET query=? WHERE id=?", (query, wid))

    def delete_note(self, nid):
        self._x("DELETE FROM daily_notes WHERE id=?", (nid,))

    def update_shared_note(self, nid, text):
        self._x("UPDATE shared_notes SET text=? WHERE id=?", (text, nid))

    def delete_shared_note(self, nid):
        self._x("DELETE FROM shared_notes WHERE id=?", (nid,))
