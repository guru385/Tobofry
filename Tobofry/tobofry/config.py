"""Settings, API keys (Windows Credential Manager) and the editable revision prompt."""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import sys
from pathlib import Path

from .version import DEFAULT_UPDATE_REPO

KEYRING_SERVICE = "Tobofry"
LOCAL_PROVIDERS = {"Ollama (local)", "LM Studio (local)", "No AI (checks only)"}


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.join(Path.home(), ".config")
    p = Path(base) / "Tobofry"
    p.mkdir(parents=True, exist_ok=True)
    return p


def resource_path(rel: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent.parent / rel


DEFAULTS = {
    "provider": "OpenAI",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4.1",
    "temperature": 0.2,
    "max_output_tokens": 8192,
    "contact_email": "",
    "verify_references": True,
    "search_recent": True,
    "recent_from_year": 2024,
    "recent_to_year": 2026,
    "max_new_refs": 0,          # 0 = no limit
    "context_chars": 0,         # 0 = no limit on text sent to the AI
    "chunk_chars": 7000,
    "protect_field_paragraphs": True,
    "projects_root": str(Path.home() / "Documents" / "Tobofry" / "Projects"),
    "theme": "light",
    "update_repo": DEFAULT_UPDATE_REPO,
    "auto_check_updates": True,
    "api_keys_plain": {},
    # optional checks and confirmations (all can be switched off in Settings)
    "protect_results_numbers": True,
    "check_unverified_dois": True,
    "check_new_citations": True,
    "confidential_skip_search": True,
    "confirm_external_search": True,
    "confirm_scripts": True,
    "confirm_deletes": True,
    "window_mode": "auto",
    "network_mode": "Automatic",          # Automatic | Work offline
    "proxy_mode": "System proxy",         # System proxy | No proxy | Manual proxy
    "proxy_url": "",
    "use_windows_certificates": True,
    "ui_scale": 100,          # percent, 70-200
    "accent": "Blue",
    "sidebar_width": 260,   # auto | normal | maximized | fullscreen
}


def config_path() -> Path:
    return app_dir() / "settings.json"


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(config_path().read_text(encoding="utf-8")))
    except Exception:
        pass
    if not cfg.get("update_repo"):
        cfg["update_repo"] = DEFAULT_UPDATE_REPO
    return cfg


def save_config(cfg: dict) -> None:
    tmp = config_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, config_path())


def get_api_key(cfg: dict, provider: str) -> str:
    try:
        import keyring

        k = keyring.get_password(KEYRING_SERVICE, provider)
        if k:
            return k
    except Exception:
        pass
    return cfg.get("api_keys_plain", {}).get(provider, "")


def set_api_key(cfg: dict, provider: str, key: str) -> str:
    try:
        import keyring

        if key:
            keyring.set_password(KEYRING_SERVICE, provider, key)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, provider)
            except Exception:
                pass
        cfg.setdefault("api_keys_plain", {}).pop(provider, None)
        return "Windows Credential Manager"
    except Exception:
        cfg.setdefault("api_keys_plain", {})[provider] = key
        return "the settings file (credential store unavailable)"


# ------------------------------------------------------------------ prompt
def default_prompt() -> str:
    for cand in (resource_path("tobofry/core/default_prompt.md"), Path(__file__).parent / "core" / "default_prompt.md"):
        if cand.exists():
            return cand.read_text(encoding="utf-8")
    return "Revise and verify the manuscript."


def user_prompt_path() -> Path:
    return app_dir() / "prompt.md"


def load_prompt() -> str:
    p = user_prompt_path()
    return p.read_text(encoding="utf-8") if p.exists() else default_prompt()


def save_prompt(text: str):
    p = user_prompt_path()
    backup = None
    if p.exists():
        hist = app_dir() / "prompt_history"
        hist.mkdir(exist_ok=True)
        backup = hist / f"prompt_{_dt.datetime.now():%Y%m%d_%H%M%S}.md"
        shutil.copy2(p, backup)
    p.write_text(text, encoding="utf-8")
    return backup


def prompt_history() -> list[Path]:
    hist = app_dir() / "prompt_history"
    return sorted(hist.glob("prompt_*.md"), reverse=True) if hist.exists() else []
