"""Search everything in Tobofry: projects, prompts, references, literature, tasks, notes, AI results and files."""
from __future__ import annotations

import json
import re
from pathlib import Path

KINDS = ["Projects", "Prompts", "References", "Saved literature", "Tasks", "Daily notes", "Shared notes",
         "AI results", "Alerts", "File names"]


def _matcher(text, case=False, whole=False, regex=False):
    flags = 0 if case else re.I
    pat = text if regex else re.escape(text)
    if whole:
        pat = rf"\b{pat}\b"
    rx = re.compile(pat, flags)
    return lambda s: bool(s) and bool(rx.search(str(s)))


def _snip(s, text, n=120):
    s = str(s or "").replace("\n", " ")
    i = s.lower().find(text.lower())
    if i < 0:
        return s[:n]
    a = max(0, i - n // 3)
    return ("..." if a else "") + s[a:a + n] + ("..." if a + n < len(s) else "")


def search_all(db, text, kinds=None, case=False, whole=False, regex=False, project_id=None):
    """Returns list of dicts: kind, title, detail, project_id, target (id or path)."""
    text = (text or "").strip()
    if not text:
        return []
    kinds = set(kinds or KINDS)
    m = _matcher(text, case, whole, regex)
    projects = db.list_projects(include_archived=True)
    pids = [project_id] if project_id else [p["id"] for p in projects]
    pname = {p["id"]: p["name"] for p in projects}
    out = []

    def add(kind, title, detail, pid, target):
        out.append({"kind": kind, "title": title, "detail": _snip(detail, text), "project_id": pid,
                    "project": pname.get(pid, ""), "target": target})

    if "Projects" in kinds:
        for p in projects:
            if (not project_id or p["id"] == project_id) and any(
                    m(p.get(k)) for k in ("name", "description", "topic", "field", "journal")):
                add("Project", p["name"], " \u00b7 ".join(str(p.get(k) or "") for k in ("topic", "field", "journal")),
                    p["id"], p["id"])
    if "Prompts" in kinds:
        for p in db.list_prompts():
            if m(p["name"]) or m(p["text"]) or m(p["category"]):
                add("Prompt", p["name"], p["text"], None, p["id"])
    for pid in pids:
        if "References" in kinds:
            for r in db.list_references(pid):
                blob = " ".join([*r.get("authors", []), r.get("title", ""), r.get("journal", ""), str(r.get("year", "")),
                                 r.get("doi", "")])
                if m(blob):
                    add("Reference", r.get("title") or "(untitled)", blob, pid, r["_id"])
        if "Saved literature" in kinds:
            for r in db.list_lit(pid):
                blob = " ".join([r.get("title", ""), " ".join(r.get("authors", [])), r.get("abstract", "")])
                if m(blob):
                    add("Literature", r.get("title", ""), blob, pid, r.get("url"))
        if "Tasks" in kinds:
            for t in db.list_tasks(pid):
                if m(t["title"]):
                    add("Task", t["title"], f"{t['status']} \u00b7 {t.get('source') or ''}", pid, t["id"])
        if "Daily notes" in kinds:
            for n in db.list_notes(pid):
                if m(n["text"]):
                    add("Daily note", n["day"], n["text"], pid, n["id"])
        if "Shared notes" in kinds:
            for n in db.list_shared_notes(pid):
                if m(n["text"]) or m(n["author"]):
                    add("Shared note", n["author"] or "note", n["text"], pid, n["id"])
        if "AI results" in kinds:
            for r in db.list_assistant_runs(pid):
                if m(r["output"]) or m(r["command"]) or m(r["prompt"]):
                    add("AI result", r["prompt"] or (r["command"] or "")[:60], r["output"], pid, r["id"])
        if "File names" in kinds:
            folder = Path(next((p["folder"] for p in projects if p["id"] == pid), ""))
            if folder.exists():
                for f in folder.rglob("*"):
                    if f.is_file() and m(f.name):
                        add("File", f.name, str(f.relative_to(folder)), pid, str(f))
    if "Alerts" in kinds:
        for n in db.list_notifications():
            if (not project_id or n["project_id"] == project_id) and m(n["text"]):
                add("Alert", n["text"][:80], n["created"], n["project_id"], n["id"])
    return out
