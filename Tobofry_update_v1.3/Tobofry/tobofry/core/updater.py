"""Self-update from GitHub Releases.

A release must contain Tobofry.exe and Tobofry.exe.sha256 (the included
GitHub Actions workflow publishes both). The download is verified against the SHA-256 file before
the running .exe is replaced.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from ..version import __version__

EXE_NAME = "Tobofry.exe"


def _parse(v: str) -> tuple:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:4]) or (0,)


def is_newer(remote: str, local: str = __version__) -> bool:
    return _parse(remote) > _parse(local)


def check_latest(repo: str, timeout=20) -> dict:
    """Return info about the latest release: {'version','notes','exe_url','sha_url','page','newer'}."""
    if not repo or "/" not in repo:
        raise ValueError("No update source configured (Settings > Update repository, as owner/repo).")
    r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest",
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "Tobofry"},
                     timeout=timeout)
    if r.status_code == 404:
        raise ValueError(f"No published release found for {repo}.")
    r.raise_for_status()
    j = r.json()
    assets = {a["name"]: a["browser_download_url"] for a in j.get("assets", [])}
    tag = j.get("tag_name", "")
    return {
        "version": tag.lstrip("vV"),
        "notes": j.get("body") or "",
        "exe_url": assets.get(EXE_NAME, ""),
        "sha_url": assets.get(EXE_NAME + ".sha256", ""),
        "page": j.get("html_url", f"https://github.com/{repo}/releases"),
        "newer": is_newer(tag),
    }


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def download_and_verify(info: dict, progress=None) -> Path:
    if not info.get("exe_url") or not info.get("sha_url"):
        raise ValueError("The release is missing the .exe or its .sha256 checksum file; update manually from: "
                         + info.get("page", ""))
    expected = requests.get(info["sha_url"], timeout=30).text.strip().split()[0].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("Checksum file is malformed.")
    tmp = Path(tempfile.mkdtemp(prefix="tobofry_update_")) / EXE_NAME
    h = hashlib.sha256()
    with requests.get(info["exe_url"], stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total)
    if h.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise ValueError("Downloaded file failed the SHA-256 check; update aborted.")
    return tmp


def install_and_restart(new_exe: Path) -> None:
    """Swap the running .exe for the new one after this process exits, then relaunch. Windows only."""
    if not is_frozen() or os.name != "nt":
        raise RuntimeError("Self-install only works for the packaged Windows .exe. "
                           f"The verified download is at: {new_exe}")
    current = Path(sys.executable).resolve()
    if not os.access(current.parent, os.W_OK):
        raise PermissionError(f"No permission to write to {current.parent}. Move the app to a user folder "
                              f"(e.g. Documents) or replace it manually with: {new_exe}")
    pid = os.getpid()
    bat = Path(tempfile.gettempdir()) / f"tobofry_update_{pid}.bat"
    bat.write_text(
        "@echo off\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>NUL | find "{pid}" >NUL\r\n'
        "if not errorlevel 1 (timeout /t 1 /nobreak >NUL & goto wait)\r\n"
        f'copy /Y "{current}" "{current}.bak" >NUL\r\n'
        f'move /Y "{new_exe}" "{current}" >NUL\r\n'
        f'if errorlevel 1 (copy /Y "{current}.bak" "{current}" >NUL)\r\n'
        f'start "" "{current}"\r\n'
        '(goto) 2>nul & del "%~f0"\r\n',
        encoding="mbcs" if os.name == "nt" else "utf-8",
    )
    flags = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=flags, close_fds=True)
