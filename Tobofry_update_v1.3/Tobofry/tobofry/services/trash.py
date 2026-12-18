"""Deleting files and folders: always to the Windows Recycle Bin (restorable), with a fallback trash folder."""
from __future__ import annotations

import datetime as _dt
import os
import shutil
import stat
from pathlib import Path


def trash(path) -> str:
    p = Path(path)
    if not p.exists():
        return "missing"
    for f in ([p] + list(p.rglob("*")) if p.is_dir() else [p]):
        try:
            os.chmod(f, stat.S_IWRITE | stat.S_IREAD)  # stored originals are read-only
        except Exception:
            pass
    try:
        from send2trash import send2trash

        send2trash(str(p))
        return "Recycle Bin"
    except Exception:
        from ..config import app_dir

        dest = app_dir() / "Trash" / f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{p.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest))
        return str(dest.parent)
