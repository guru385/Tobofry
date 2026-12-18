"""Connectors to outside tools: LanguageTool, the Word round trip (Grammarly/Paperpal add-ins), AJE hand-off,
Turnitin / iThenticate (Turnitin Core API), DrillBit hand-off, and user plug-ins."""
from __future__ import annotations

import datetime as _dt
import importlib.util
import re
import shutil
import time
import zipfile
from pathlib import Path

import requests

from . import http

# ======================================================================= LanguageTool
LT_PUBLIC = "https://api.languagetool.org"
LT_PREMIUM = "https://api.languagetoolplus.com"


def languagetool(text, language="en-US", base_url="", username="", api_key="", picky=True, log=None) -> list[dict]:
    """Grammar/style check. Free public server, Premium (username + API key), or your own local server URL."""
    if http.OFFLINE and not (base_url and ("localhost" in base_url or "127.0.0.1" in base_url)):
        raise http.WebError("You are offline. Use a local LanguageTool server (Settings in this page) to check offline.")
    base = (base_url or (LT_PREMIUM if api_key else LT_PUBLIC)).rstrip("/")
    limit = 60000 if api_key else 18000            # stay under the per-request size limits
    paras = text.split("\n")
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 1 > limit and cur:
            chunks.append(cur)
            cur = ""
        cur += p + "\n"
    if cur.strip():
        chunks.append(cur)
    out, offset = [], 0
    for i, ch in enumerate(chunks):
        if log:
            log(f"Checking part {i + 1} of {len(chunks)}...")
        data = {"text": ch, "language": language}
        if picky:
            data["level"] = "picky"
        if username and api_key:
            data.update(username=username, apiKey=api_key)
        for attempt in range(4):
            r = requests.post(base + "/v2/check", data=data, timeout=90,
                              headers={"User-Agent": "Tobofry", "Accept": "application/json"})
            if r.status_code == 429 and attempt < 3:
                time.sleep(4 * (attempt + 1))
                continue
            break
        if r.status_code >= 400:
            raise http.WebError(f"LanguageTool error HTTP {r.status_code}: {r.text[:300]}")
        for m in r.json().get("matches", []):
            ctx = m.get("context", {})
            out.append({"offset": offset + m["offset"], "length": m["length"], "message": m.get("message", ""),
                        "short": m.get("shortMessage", ""),
                        "replacements": [x["value"] for x in m.get("replacements", [])[:5]],
                        "category": m.get("rule", {}).get("category", {}).get("name", ""),
                        "category_id": m.get("rule", {}).get("category", {}).get("id", ""),
                        "rule": m.get("rule", {}).get("id", ""),
                        "context": ctx.get("text", ""), "ctx_offset": ctx.get("offset", 0), "ctx_length": ctx.get("length", 0)})
        offset += len(ch)
        if not api_key and i < len(chunks) - 1:
            time.sleep(3)                          # be polite to the free server
    return out


def apply_corrections(docx_in, docx_out, fixes: list[tuple[str, str]], author="Tobofry (LanguageTool)"):
    """Apply accepted (old, new) fixes as native Word tracked changes, first occurrence per paragraph."""
    from docx import Document
    from ..core.outputs import _Ids, tracked_replace
    doc = Document(str(docx_in))
    ids = _Ids()
    done = 0
    for old, new in fixes:
        for p in doc.paragraphs:
            xml = p._p.xml
            if old in p.text and "w:fldChar" not in xml and "w:instrText" not in xml and "w:ins " not in xml:
                full = p.text
                tracked_replace(p._p, full, full.replace(old, new, 1), ids, author=author)
                done += 1
                break
    doc.save(str(docx_out))
    return done


# ======================================================================= Word round trip / AJE
def copy_for_editing(version_path, project_folder, tag="polish") -> Path:
    d = Path(project_folder) / "connectors"
    d.mkdir(parents=True, exist_ok=True)
    src = Path(version_path)
    out = d / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{tag}_{src.stem}.docx"
    if src.suffix.lower() != ".docx":
        from ..core.extract import manuscript_to_docx, read_manuscript
        manuscript_to_docx(read_manuscript(src), out)
    else:
        shutil.copy2(src, out)
        out.chmod(0o666)
    return out


_CIT = re.compile(r"\[(\d+(?:\s*[-,–]\s*\d+)*)\]|\(([A-Z][A-Za-z'\-]+(?: et al\.)?,? \d{4}[a-z]?)\)")
_NUMS = re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?")
_DOI = re.compile(r"10\.\d{4,9}/\S+")


def compare_versions(old_path, new_path) -> dict:
    """After outside editing: which citations, numbers and DOIs disappeared or appeared."""
    from ..core.extract import read_manuscript
    a = read_manuscript(old_path).full_text()
    b = read_manuscript(new_path).full_text()

    def bag(rx, t):
        return [m.group(0) for m in rx.finditer(t)]
    from collections import Counter
    out = {}
    for name, rx in (("citations", _CIT), ("numbers", _NUMS), ("dois", _DOI)):
        ca, cb = Counter(bag(rx, a)), Counter(bag(rx, b))
        out[name] = {"removed": sorted((ca - cb).elements()), "added": sorted((cb - ca).elements())}
    out["words_before"], out["words_after"] = len(a.split()), len(b.split())
    return out


def aje_package(version_path, project_folder, notes="", extra_files=()) -> Path:
    d = Path(project_folder) / "connectors"
    d.mkdir(parents=True, exist_ok=True)
    z = d / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_AJE_upload.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(version_path, Path(version_path).name)
        for f in extra_files:
            zf.write(f, "figures_and_files/" + Path(f).name)
        zf.writestr("notes_for_editor.txt", notes or "Please edit for English language, keeping all numbers, "
                    "citations and technical terms unchanged. Return the file with Word tracked changes.")
    return z


AJE_URL = "https://www.aje.com/services/"
DRILLBIT_URL = "https://pds.inflibnet.ac.in/"
COPYLEAKS_URL = "https://app.copyleaks.com/"


# ======================================================================= Turnitin Core API (TCA)
class Turnitin:
    """Similarity check through the Turnitin Core API, with your institution's URL and API key.
    The paper is NOT added to the Turnitin repository by default (add_to_index=False)."""

    def __init__(self, base_url, api_key, owner="tobofry-user", integration="Tobofry", version="1.0"):
        self.base = base_url.rstrip("/")
        if not self.base.startswith("http"):
            self.base = "https://" + self.base
        self.h = {"Authorization": f"Bearer {api_key}", "X-Turnitin-Integration-Name": integration,
                  "X-Turnitin-Integration-Version": version}
        self.owner = owner

    def _r(self, method, path, **kw):
        r = requests.request(method, self.base + "/api/v1" + path, headers={**self.h, **kw.pop("headers", {})},
                             timeout=120, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Turnitin HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else {}

    def test(self):
        return self._r("GET", "/features-enabled")

    def check(self, file_path, title, log=None, poll=10, max_wait=1800, add_to_index=False):
        log = log or (lambda *_: None)
        sub = self._r("POST", "/submissions", json={
            "owner": self.owner, "title": title,
            "eula": {"accepted_timestamp": _dt.datetime.utcnow().isoformat() + "Z", "language": "en-US",
                     "version": "v1beta"}})
        sid = sub["id"]
        log(f"Submission created ({sid}); uploading the file...")
        with open(file_path, "rb") as f:
            self._r("PUT", f"/submissions/{sid}/original", data=f.read(), headers={
                "Content-Type": "binary/octet-stream",
                "Content-Disposition": f'inline; filename="{Path(file_path).name}"'})
        t0 = time.time()
        while True:
            st = self._r("GET", f"/submissions/{sid}").get("status")
            if st == "COMPLETE":
                break
            if st == "ERROR" or time.time() - t0 > max_wait:
                raise RuntimeError(f"Turnitin could not process the file (status {st}).")
            log(f"Processing upload ({st})...")
            time.sleep(poll)
        self._r("PUT", f"/submissions/{sid}/similarity", json={
            "generation_settings": {"search_repositories": ["INTERNET", "PUBLICATION", "CROSSREF",
                                                            "CROSSREF_POSTED_CONTENT", "SUBMITTED_WORK"]},
            "indexing_settings": {"add_to_index": bool(add_to_index)}})
        while True:
            s = self._r("GET", f"/submissions/{sid}/similarity")
            if s.get("status") == "COMPLETE":
                break
            if time.time() - t0 > max_wait:
                raise RuntimeError("The similarity report took too long. Try again later.")
            log(f"Generating similarity report ({s.get('status')})...")
            time.sleep(poll)
        try:
            v = self._r("POST", f"/submissions/{sid}/viewer-url", json={
                "viewer_user_id": self.owner, "locale": "en-US", "viewer_default_permission_set": "INSTRUCTOR"})
            url = v.get("viewer_url", "")
        except Exception:
            url = ""
        return {"id": sid, "overall": s.get("overall_match_percentage"), "internet": s.get("internet_match_percentage"),
                "publication": s.get("publication_match_percentage"),
                "submitted": s.get("submitted_works_match_percentage"), "viewer_url": url}


# ======================================================================= plug-ins
PLUGIN_TEMPLATE = '''"""Example Tobofry plug-in. Put .py files like this one in the Tobofry plugins folder.
Only install plug-ins you wrote yourself or fully trust: a plug-in runs with the same rights as Tobofry."""

PLUGIN = {"name": "Word count", "description": "Counts words in the newest manuscript version."}


def run(app, project):
    """Called when you click Run. 'app' is the Tobofry window, 'project' the open project (or None).
    Return text to show to the user."""
    if not project:
        return "Open a project first."
    ups = app.db.list_uploads(project["id"])
    if not ups:
        return "This project has no manuscript yet."
    from tobofry.core.extract import read_manuscript
    words = len(read_manuscript(ups[0]["stored_path"]).full_text().split())
    return f"{ups[0]['filename']}: {words} words."
'''


def plugins_dir() -> Path:
    from .. import config
    d = config.app_dir() / "plugins"
    d.mkdir(parents=True, exist_ok=True)
    ex = d / "example_word_count.py"
    if not any(d.glob("*.py")):
        ex.write_text(PLUGIN_TEMPLATE, encoding="utf-8")
    return d


def load_plugins() -> list[dict]:
    out = []
    for f in sorted(plugins_dir().glob("*.py")):
        try:
            spec = importlib.util.spec_from_file_location(f"tobofry_plugin_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            meta = getattr(mod, "PLUGIN", {}) or {}
            out.append({"file": f, "name": meta.get("name", f.stem), "description": meta.get("description", ""),
                        "run": getattr(mod, "run", None), "error": ""})
        except Exception as e:
            out.append({"file": f, "name": f.stem, "description": "", "run": None, "error": str(e)})
    return out
