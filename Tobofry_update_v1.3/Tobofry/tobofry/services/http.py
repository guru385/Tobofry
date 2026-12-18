"""One place for web requests, so every module shares retries, a polite User-Agent and test mocking."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import requests

CACHE_DIR = None  # set by the app (app data folder / cache); None = no cache (tests)
UA = "Tobofry/1.0 (desktop research app; mailto:{email})"
EMAIL = ""
OFFLINE = False  # set by services.net; requests fail immediately with a clear message when offline


class WebError(Exception):
    pass


def _headers(extra=None):
    h = {"User-Agent": UA.format(email=EMAIL or "unknown"), "Accept": "application/json"}
    if extra:
        h.update(extra)
    return h


def get_json(url, params=None, headers=None, timeout=30):
    return _request("GET", url, params=params, headers=headers, timeout=timeout)


def post_json(url, payload, headers=None, timeout=30):
    return _request("POST", url, json=payload, headers=headers, timeout=timeout)


def get_text(url, params=None, headers=None, timeout=30):
    return _request("GET", url, params=params, headers=headers, timeout=timeout, as_text=True)


def _key(method, url, kw):
    body = json.dumps([method, url, kw.get("params"), kw.get("json")], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _cache_get(key):
    if not CACHE_DIR:
        return None
    f = Path(CACHE_DIR) / key[:2] / (key + ".json")
    try:
        return json.loads(f.read_text(encoding="utf-8"))["data"]
    except Exception:
        return None


def _cache_put(key, data):
    if not CACHE_DIR or data is None:
        return
    try:
        d = Path(CACHE_DIR) / key[:2]
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / (key + ".tmp")
        tmp.write_text(json.dumps({"saved": time.time(), "data": data}), encoding="utf-8")
        os.replace(tmp, d / (key + ".json"))
    except Exception:
        pass


def cache_size():
    if not CACHE_DIR or not Path(CACHE_DIR).exists():
        return 0, 0
    files = list(Path(CACHE_DIR).rglob("*.json"))
    return len(files), sum(f.stat().st_size for f in files)


def clear_cache():
    import shutil
    if CACHE_DIR and Path(CACHE_DIR).exists():
        shutil.rmtree(CACHE_DIR, ignore_errors=True)


def _request(method, url, as_text=False, **kw):
    """Web request with retries. Successful answers are cached, so the same look-up works later offline."""
    key = _key(method, url, kw)
    if OFFLINE:
        hit = _cache_get(key)
        if hit is not None:
            return hit
        raise WebError("You are offline and this look-up has not been saved before. Tobofry keeps working offline "
                       "for everything else; try again when connected (the status bar shows Online/Offline).")
    try:
        data = _live(method, url, as_text, **kw)
    except WebError:
        hit = _cache_get(key)  # network trouble: fall back to the last saved answer
        if hit is not None:
            return hit
        raise
    _cache_put(key, data)
    return data


def _live(method, url, as_text=False, **kw):
    kw["headers"] = _headers(kw.get("headers"))
    last = None
    for attempt in range(3):
        try:
            r = requests.request(method, url, **kw)
        except requests.RequestException as e:
            last = str(e)
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            last = f"HTTP {r.status_code}"
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise WebError(f"HTTP {r.status_code} from {url.split('?')[0]}: {r.text[:200]}")
        return r.text if as_text else r.json()
    raise WebError(f"Could not reach {url.split('?')[0]} ({last})")
