"""LanguageTool offline pack: LanguageTool's open-source grammar engine (LGPL-2.1) plus a Java runtime,
downloaded once into the Tobofry data folder and run on this computer. After that, no internet is needed."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import requests

LT_URL = "https://languagetool.org/download/LanguageTool-stable.zip"
JRE_URL = ("https://api.adoptium.net/v3/binary/latest/21/ga/{os}/{arch}/jre/hotspot/normal/eclipse")
PORT = 8765
_proc = None


def root() -> Path:
    from .. import config
    d = config.app_dir() / "languagetool"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _lt_dir():
    c = [p for p in root().glob("LanguageTool-*") if (p / "languagetool-server.jar").exists()]
    return sorted(c)[-1] if c else None


def _java():
    exe = "java.exe" if os.name == "nt" else "java"
    for p in sorted(root().glob("jre*/**/bin/" + exe)):
        return p
    w = shutil.which("java")
    return Path(w) if w else None


def installed() -> bool:
    return _lt_dir() is not None and _java() is not None


def size_text():
    n = sum(f.stat().st_size for f in root().rglob("*") if f.is_file())
    return f"{n / 1e6:.0f} MB"


def _download(url, dest, progress, label):
    with requests.get(url, stream=True, timeout=60, allow_redirects=True) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got / total if total else 0.0, f"{label}: {got / 1e6:.0f} MB" +
                             (f" of {total / 1e6:.0f} MB" if total else ""))


def install(progress=None):
    """Download and unpack LanguageTool and (if Java is not installed) a Java runtime. One time, about 300 MB."""
    r = root()
    if _lt_dir() is None:
        z = r / "lt.zip"
        _download(LT_URL, z, progress, "LanguageTool")
        with zipfile.ZipFile(z) as zf:
            zf.extractall(r)
        z.unlink(missing_ok=True)
    if _java() is None:
        osn = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
        z = r / ("jre.zip" if osn == "windows" else "jre.tar.gz")
        _download(JRE_URL.format(os=osn, arch="x64"), z, progress, "Java runtime")
        dest = r / "jre"
        dest.mkdir(exist_ok=True)
        if z.suffix == ".zip":
            with zipfile.ZipFile(z) as zf:
                zf.extractall(dest)
        else:
            import tarfile
            with tarfile.open(z) as tf:
                tf.extractall(dest, filter="data")
        z.unlink(missing_ok=True)
        for p in dest.rglob("java"):
            p.chmod(0o755)
    if not installed():
        raise RuntimeError("The LanguageTool pack could not be installed completely.")
    return size_text()


def remove():
    stop()
    shutil.rmtree(root(), ignore_errors=True)


def url():
    return f"http://localhost:{PORT}"


def _port_open():
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def start(timeout=90):
    """Start the local LanguageTool server (if not running) and wait until it answers."""
    global _proc
    if _port_open():
        return url()
    if not installed():
        raise RuntimeError("The LanguageTool offline pack is not installed.")
    lt, java = _lt_dir(), _java()
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
    _proc = subprocess.Popen([str(java), "-Xmx1g", "-cp", str(lt / "languagetool-server.jar"),
                              "org.languagetool.server.HTTPServer", "--port", str(PORT), "--allow-origin"],
                             cwd=str(lt), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _proc.poll() is not None:
            raise RuntimeError("LanguageTool stopped while starting (Java problem?).")
        try:
            if requests.get(url() + "/v2/languages", timeout=2).ok:
                return url()
        except requests.RequestException:
            pass
        time.sleep(1)
    raise RuntimeError("LanguageTool did not start in time.")


def stop():
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
    _proc = None


CATEGORY_MAP = {"TYPOS": "Spelling", "GRAMMAR": "Grammar", "PUNCTUATION": "Punctuation", "TYPOGRAPHY": "Punctuation",
                "CASING": "Grammar", "CONFUSED_WORDS": "Word choice", "COLLOCATIONS": "Word choice",
                "REDUNDANCY": "Conciseness", "PLAIN_ENGLISH": "Conciseness", "STYLE": "Style",
                "SEMANTICS": "Clarity", "MISC": "Clarity", "AMERICAN_ENGLISH_STYLE": "Consistency",
                "BRITISH_ENGLISH": "Consistency", "COMPOUNDING": "Grammar", "NONSTANDARD_PHRASES": "Word choice",
                "REPETITIONS_STYLE": "Style", "TEXT_ANALYSIS": "Clarity", "WIKIPEDIA": "Style"}


def check_paragraphs(paras, language="en-US", base_url=None, picky=True):
    """Run LanguageTool on every paragraph; return tobofry.services.language.Issue objects."""
    from . import connectors, language as L
    base = base_url or url()
    joined = "\n".join(paras)
    starts, pos = [], 0
    for p in paras:
        starts.append(pos)
        pos += len(p) + 1
    out = []
    for m in connectors.languagetool(joined, language, base_url=base, picky=picky):
        off = m["offset"]
        pi = max(i for i, s in enumerate(starts) if s <= off)
        s = off - starts[pi]
        cat_id = (m.get("category_id") or "").upper()
        cat = CATEGORY_MAP.get(cat_id) or CATEGORY_MAP.get(m["category"].upper().replace(" ", "_"), "Grammar")
        out.append(L.Issue(pi, s, s + m["length"], cat, m["message"] + "  (LanguageTool)",
                           m["replacements"][:5], "lt:" + m["rule"]))
    return out
