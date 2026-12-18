"""Collaboration without a server: project packages and shared (OneDrive/Dropbox) folders."""
from __future__ import annotations

import datetime as _dt
import json
import shutil
import zipfile
from pathlib import Path


def export_package(db, pid, dest_folder, author="", message=""):
    p = db.get_project(pid)
    folder = Path(p["folder"])
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = Path(dest_folder) / f"{folder.name}_{stamp}.tobofry.zip"
    meta = {"format": "tobofry-project-1", "exported": stamp, "author": author, "message": message,
            "project": {k: p[k] for k in ("name", "description", "topic", "field", "manuscript_type", "confidential")},
            "uploads": db.list_uploads(pid), "runs": db.list_runs(pid), "tasks": db.list_tasks(pid),
            "references": db.list_references(pid), "notes": db.list_shared_notes(pid)}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("tobofry_project.json", json.dumps(meta, indent=2, default=str, ensure_ascii=False))
        for sub in ("uploads", "runs", "exports", "analyses", "figures", "documents", "editorial"):
            for f in (folder / sub).rglob("*") if (folder / sub).exists() else []:
                if f.is_file():
                    z.write(f, f"files/{sub}/{f.relative_to(folder / sub).as_posix()}")
    db.audit("project package exported", {"file": str(dest)}, pid, "Collaboration")
    return dest


def import_package(db, zip_path):
    with zipfile.ZipFile(zip_path) as z:
        meta = json.loads(z.read("tobofry_project.json").decode("utf-8"))
        if meta.get("format") != "tobofry-project-1":
            raise ValueError("Not a Tobofry project package.")
        pj = meta["project"]
        pid = db.create_project(pj["name"] + " (shared)", pj.get("description", ""), bool(pj.get("confidential")))
        folder = Path(db.get_project(pid)["folder"])
        for n in z.namelist():
            if n.startswith("files/") and not n.endswith("/"):
                target = folder / n[len("files/"):]
                if not str(target.resolve()).startswith(str(folder.resolve())):
                    continue  # never write outside the project folder
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    db.update_project(pid, topic=pj.get("topic", ""), field=pj.get("field", ""))
    for u in sorted(meta.get("uploads", []), key=lambda x: x.get("version", 0)):
        stored = folder / "uploads" / Path(u["stored_path"]).name
        if stored.exists():
            db.register_upload(pid, u["filename"], str(stored), u["sha256"], u["kind"], u.get("words_body"),
                               u.get("words_total"), u.get("version"))
    for t in meta.get("tasks", []):
        if t.get("status") == "open":
            db.add_task(pid, t["title"], "shared package")
    for r in meta.get("references", []):
        db.add_reference(pid, r)
    for nte in meta.get("notes", []):
        db.add_shared_note(pid, nte.get("author", ""), nte.get("text", ""), nte.get("created"))
    db.audit("project package imported", {"file": str(zip_path), "from": meta.get("author")}, pid, "Collaboration")
    return pid


def list_packages(folder):
    f = Path(folder)
    if not f.exists():
        return []
    return sorted(f.glob("*.tobofry.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
