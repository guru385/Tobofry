"""AI provider clients. Plain HTTPS (requests) so the .exe stays small.

Supported: any OpenAI-compatible chat-completions endpoint (OpenAI, Google Gemini,
OpenRouter, DeepSeek, Groq, Mistral, Together, local Ollama / LM Studio, ...) and Anthropic.
"""
from __future__ import annotations

import json
import re
import time

import requests

# Model names change often - they are only defaults and are editable in Settings.
PRESETS = {
    "OpenAI": {"type": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-4.1", "key": True},
    "Google Gemini": {"type": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                      "model": "gemini-2.5-pro", "key": True},
    "OpenRouter": {"type": "openai", "base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4.1", "key": True},
    "DeepSeek": {"type": "openai", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "key": True},
    "Groq": {"type": "openai", "base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile", "key": True},
    "Mistral": {"type": "openai", "base_url": "https://api.mistral.ai/v1", "model": "mistral-large-latest", "key": True},
    "Ollama (local)": {"type": "openai", "base_url": "http://localhost:11434/v1", "model": "llama3.1", "key": False},
    "LM Studio (local)": {"type": "openai", "base_url": "http://localhost:1234/v1", "model": "local-model", "key": False},
    "Anthropic": {"type": "anthropic", "base_url": "https://api.anthropic.com", "model": "claude-sonnet-5-5", "key": True},
    "Custom (OpenAI-compatible)": {"type": "openai", "base_url": "", "model": "", "key": True},
    "No AI (checks only)": {"type": "none", "base_url": "", "model": "", "key": False},
}


class NoAIClient:
    """Lets the workflows run without any AI: reference, citation, figure/table and word-count checks still run;
    no text is rewritten and no AI assessments are produced."""
    provider, model, kind = "No AI (checks only)", "", "none"

    def describe(self):
        return "No AI (checks only)"

    def chat(self, system, user, json_mode=True):
        return "{}"

    def test(self):
        return "OK - running without AI (checks only)"


def make_llm(provider, base_url, model, api_key="", temperature=0.2, max_tokens=8192, log=None):
    if PRESETS.get(provider, {}).get("type") == "none":
        return NoAIClient()
    return LLMClient(provider, base_url, model, api_key, temperature, max_tokens, log=log)


class ProviderError(Exception):
    pass


class LLMClient:
    def __init__(self, provider: str, base_url: str, model: str, api_key: str = "",
                 temperature: float = 0.2, max_tokens: int = 8192, timeout: int = 600, log=None):
        preset = PRESETS.get(provider, PRESETS["Custom (OpenAI-compatible)"])
        self.kind = preset["type"]
        self.provider = provider
        self.base_url = (base_url or preset["base_url"]).rstrip("/")
        self.model = model or preset["model"]
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.log = log or (lambda *_: None)
        self._drop: set[str] = set()  # parameters this endpoint rejected
        if not self.base_url or not self.model:
            raise ProviderError("Base URL and model must be set in Settings.")

    def describe(self) -> str:
        return f"{self.provider} / {self.model}"

    # ------------------------------------------------------------------
    def chat(self, system: str, user: str, json_mode: bool = True) -> str:
        last_err = None
        for attempt in range(6):
            try:
                if self.kind == "anthropic":
                    return self._anthropic(system, user, json_mode)
                return self._openai(system, user, json_mode)
            except _Retry as e:
                last_err = e
                wait = min(60, 4 * (2 ** attempt))
                self.log(f"  provider busy/temporary error ({e}); retrying in {wait}s")
                time.sleep(wait)
            except _Adapt as e:
                last_err = e  # a parameter was dropped; retry immediately
        raise ProviderError(f"Provider request failed: {last_err}")

    def test(self) -> str:
        return self.chat("You are a connectivity test.", "Reply with the single word OK.", json_mode=False)

    # ------------------------------------------------------------------
    def _post(self, url, headers, payload):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        except requests.RequestException as e:
            raise _Retry(str(e)) from e
        if r.status_code in (408, 409, 425, 429, 500, 502, 503, 504, 529):
            raise _Retry(f"HTTP {r.status_code}")
        if r.status_code == 400:
            body = r.text.lower()
            for param in ("response_format", "temperature", "max_tokens"):
                if param in body and param not in self._drop:
                    self._drop.add(param)
                    self.log(f"  endpoint rejected '{param}', retrying without it")
                    raise _Adapt(param)
        if r.status_code in (401, 403):
            raise ProviderError(f"Authentication failed (HTTP {r.status_code}). Check the API key. {r.text[:300]}")
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    def _openai(self, system, user, json_mode):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if "temperature" not in self._drop:
            payload["temperature"] = self.temperature
        if "max_tokens" not in self._drop:
            payload["max_tokens"] = self.max_tokens
        else:
            payload["max_completion_tokens"] = self.max_tokens
        if json_mode and "response_format" not in self._drop:
            payload["response_format"] = {"type": "json_object"}
        data = self._post(self.base_url + "/chat/completions", headers, payload)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ProviderError(f"Unexpected response: {str(data)[:300]}")

    def _anthropic(self, system, user, json_mode):
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        if json_mode:
            system = system + "\n\nRespond with a single valid JSON object only, no prose."
        payload = {"model": self.model, "max_tokens": self.max_tokens, "system": system,
                   "messages": [{"role": "user", "content": user}]}
        if "temperature" not in self._drop:
            payload["temperature"] = self.temperature
        data = self._post(self.base_url + "/v1/messages", headers, payload)
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class _Retry(Exception):
    pass


class _Adapt(Exception):
    pass


def parse_json(text: str) -> dict:
    """Parse a JSON object out of a model reply (tolerates code fences / chatter)."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except Exception:
        pass
    s, e = t.find("{"), t.rfind("}")
    if s != -1 and e > s:
        try:
            return json.loads(t[s:e + 1])
        except Exception:
            pass
    raise ProviderError("The model did not return valid JSON.")


def chat_json(client, system: str, user: str, log=None) -> dict:
    """chat() + parse, with one repair attempt."""
    raw = client.chat(system, user, json_mode=True)
    try:
        return parse_json(raw)
    except ProviderError:
        if log:
            log("  reply was not valid JSON; asking the model to repair it")
        raw2 = client.chat("Convert the following into one valid JSON object. Output JSON only.",
                           raw[:60000], json_mode=True)
        return parse_json(raw2)
