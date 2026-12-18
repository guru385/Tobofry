"""Internet connection: proxy settings, Windows certificate store, online/offline detection and a full test."""
from __future__ import annotations

import os
import socket
import time

from . import http

ONLINE = True          # updated by check(); http requests fail fast when offline
FORCED_OFFLINE = False  # user switched to "Work offline"
LAST_CHECK = 0.0

SERVICES = [
    ("Literature (OpenAlex)", "https://api.openalex.org/works?per-page=1"),
    ("References (Crossref)", "https://api.crossref.org/works?rows=0"),
    ("PubMed (NCBI)", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi?retmode=json"),
    ("Europe PMC", "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=test&format=json&pageSize=1"),
    ("Journal styles (GitHub)", "https://raw.githubusercontent.com/citation-style-language/styles/master/apa.csl"),
    ("Updates (GitHub API)", "https://api.github.com"),
]


def apply_settings(cfg):
    """Proxy and certificate settings. Call at start-up and after saving Settings."""
    global FORCED_OFFLINE
    FORCED_OFFLINE = cfg.get("network_mode") == "Work offline"
    mode = cfg.get("proxy_mode", "System proxy")
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY", "no_proxy"):
        os.environ.pop(k, None) if mode != "System proxy" else None
    if mode == "Manual proxy" and cfg.get("proxy_url"):
        for k in ("HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[k] = cfg["proxy_url"]
    if mode == "No proxy":
        os.environ["NO_PROXY"] = "*"
    if cfg.get("use_windows_certificates", True):
        try:
            import truststore  # uses the Windows certificate store (institutional networks)

            truststore.inject_into_ssl()
        except Exception:
            pass
    http.OFFLINE = is_offline()


def is_offline():
    return FORCED_OFFLINE or not ONLINE


def check(timeout=4) -> bool:
    """Quick online check (DNS + TCP to two well-known hosts). Updates ONLINE."""
    global ONLINE, LAST_CHECK
    ok = False
    for host in ("api.openalex.org", "api.crossref.org", "www.google.com"):
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                ok = True
                break
        except OSError:
            continue
    if not ok and (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")):
        try:  # behind a proxy, direct sockets fail: try a real request through the proxy
            import requests

            requests.get("https://api.openalex.org/works?per-page=1", timeout=timeout)
            ok = True
        except Exception:
            ok = False
    ONLINE = ok
    LAST_CHECK = time.time()
    http.OFFLINE = is_offline()
    return ok


def full_test(ai_client=None):
    """Test each service Tobofry uses. Returns list of (service, ok, detail)."""
    import requests

    out = []
    for name, url in SERVICES:
        t0 = time.time()
        try:
            r = requests.get(url, timeout=12, headers={"User-Agent": "Tobofry connection test"})
            out.append((name, r.status_code < 400, f"HTTP {r.status_code}, {int((time.time() - t0) * 1000)} ms"))
        except requests.exceptions.SSLError as e:
            out.append((name, False, f"Security certificate problem (try 'Use Windows certificate store'): {e}"))
        except requests.exceptions.ProxyError as e:
            out.append((name, False, f"Proxy problem (check the proxy setting): {e}"))
        except Exception as e:
            out.append((name, False, str(e)[:200]))
    if ai_client is not None:
        try:
            reply = ai_client.test()
            out.append((f"AI provider ({ai_client.describe()})", True, reply[:80]))
        except Exception as e:
            out.append((f"AI provider ({ai_client.describe()})", False, str(e)[:200]))
    check()
    return out
