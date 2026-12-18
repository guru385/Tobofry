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
    "OpenAI": {"type": "openai", "base_url": "https://api.openai.com/v1", "model": "", "key": True},
    "Google Gemini": {"type": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                      "model": "gemini-2.5-flash", "key": True},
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


def make_llm(provider, base_url, model, api_key="", temperature=0.2, max_tokens=8192, log=None, min_interval=-1):
    if PRESETS.get(provider, {}).get("type") == "none":
        return NoAIClient()
    return LLMClient(provider, base_url, model, api_key, temperature, max_tokens, log=log, min_interval=min_interval)


def auto_interval(provider, model):
    """Seconds between requests when the user chose 'Auto': free tiers allow only a few requests a minute."""
    m = (model or "").lower()
    if provider == "Google Gemini":
        return 6.5 if "pro" in m else 4.5
    if provider == "OpenRouter" and m.endswith(":free"):
        return 4.0
    if provider == "Groq":
        return 2.5
    return 0.0


def list_models(provider, base_url, api_key, timeout=30) -> list[str]:
    """Ask the provider which models this key can use (OpenAI-compatible /models, or Anthropic /v1/models)."""
    preset = PRESETS.get(provider, PRESETS.get("Custom (OpenAI-compatible)", {}))
    base = (base_url or preset.get("base_url", "")).rstrip("/")
    if preset.get("type") == "none":
        return []
    if preset.get("type") == "anthropic":
        r = requests.get("https://api.anthropic.com/v1/models", timeout=timeout,
                         headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
    else:
        r = requests.get(base + "/models", timeout=timeout,
                         headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    if r.status_code in (401, 403):
        raise ProviderError("The key was refused. Check the API key (and that billing is set up with the provider).")
    r.raise_for_status()
    data = r.json()
    items = data.get("data") or data.get("models") or []
    names = sorted({(m.get("id") or m.get("name") or "").replace("models/", "") for m in items if isinstance(m, dict)})
    skip = ("embed", "tts", "whisper", "transcri", "dall-e", "image", "moderation", "audio", "realtime", "search")
    return [n for n in names if n and not any(k in n.lower() for k in skip)]


def friendly_error(provider, base_url, err) -> str:
    """Turn low-level connection errors into plain advice."""
    t = str(err)
    local = any(h in (base_url or "") for h in ("localhost", "127.0.0.1"))
    if local and ("10061" in t or "refused" in t.lower() or "NewConnectionError" in t):
        return (f"Tobofry is set to use {provider}, an AI that runs on this computer, but it is not running here.\n\n"
                "To fix: open Settings & Security, choose your online AI provider (for example Gemini), paste its key, "
                "then click Test connection and Save settings. Or install and start the local AI (ollama.com), or "
                "choose 'No AI (checks only)'.")
    if "getaddrinfo" in t or "NameResolution" in t or "11001" in t:
        return (f"Tobofry could not reach {provider} - this computer could not look up its internet address.\n\n"
                "Check that the internet works in your browser. On a college, hospital or office network, set the "
                "proxy in Settings & Security > Internet connection, then click 'Test internet connection'.")
    if "model" in t.lower() and ("404" in t or "not found" in t.lower() or "does not exist" in t.lower()):
        return (f"{provider} does not recognise the model name set in Settings. Open Settings & Security, click "
                "'List models', pick one, then Save settings.\n\nDetails: " + t[:300])
    if isinstance(err, RateLimited):
        return err.advice(provider)
    if "429" in t:
        return (f"{provider} says too many requests (HTTP 429) and kept refusing after several waits. This is the AI "
                "service's limit for your API key - not your internet or network.\n\nTry again in a few minutes, set a "
                "longer 'Pause between AI requests' in Settings, or choose a model with a bigger allowance.")
    if "timed out" in t.lower() or "Timeout" in t:
        return f"{provider} did not answer in time. Check the internet connection and try again.\n\nDetails: {t[:300]}"
    return f"Provider request failed: {t}"


class ProviderError(Exception):
    pass


class RateLimited(ProviderError):
    """The provider refused because of a usage limit. kind: no_credit | daily | minute."""

    def __init__(self, kind, detail="", wait=0, provider="The AI provider"):
        super().__init__(f"{kind}: {detail[:200]}")
        self.kind, self.detail, self.wait, self.provider = kind, detail, wait, provider

    def __str__(self):
        return self.advice(self.provider)

    def advice(self, provider):
        if self.kind == "no_credit":
            return (f"{provider} refused: your account has no credit or the plan does not include the API (HTTP 429, "
                    "'insufficient quota'). This is not a network problem.\n\nAdd credit or a payment method on the "
                    "provider's billing page (OpenAI: platform.openai.com > Billing), or switch to Google Gemini with a "
                    "free key (aistudio.google.com) in Settings, or choose 'No AI (checks only)'.")
        if self.kind == "daily":
            return (f"{provider}: the daily free allowance for this API key is used up (HTTP 429). It resets the next "
                    "day; changing network or place does not reset it.\n\nWhat you can do now: choose a model with its "
                    "own, larger allowance in Settings > List models (for Gemini: gemini-2.5-flash or "
                    "gemini-2.5-flash-lite instead of a 'pro' model), turn on billing with the provider, or continue "
                    "with 'No AI (checks only)'. The work done so far is kept.")
        return (f"{provider} is limiting how many requests per minute this key may send (HTTP 429). Tobofry waited and "
                "retried but the limit continued.\n\nIncrease 'Pause between AI requests' in Settings (e.g. 8 seconds) "
                "or use a model with a higher limit. The work done so far is kept.")


def _classify_429(r):
    """What kind of limit, and how long the provider asks us to wait."""
    body = (r.text or "")[:4000]
    low = body.lower()
    wait = 0.0
    ra = r.headers.get("retry-after") or r.headers.get("Retry-After")
    if ra:
        try:
            wait = float(ra)
        except ValueError:
            wait = 0.0
    import re as _re
    m = _re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
    if m:
        wait = max(wait, float(m.group(1)))
    m = _re.search(r"try again in (\d+(?:\.\d+)?)\s*(ms|s)", low)
    if m:
        wait = max(wait, float(m.group(1)) / (1000 if m.group(2) == "ms" else 1))
    if "insufficient_quota" in low or "check your plan and billing" in low or "credit balance is too low" in low \
            or "requires more credits" in low:
        return "no_credit", body, wait
    if _re.search(r"per ?day|perday|daily|requests per day|rpd", low) and "minute" not in low:
        return "daily", body, wait
    return "minute", body, wait


class LLMClient:
    _last_call = {}
    _gate = __import__("threading").Lock()

    def __init__(self, provider: str, base_url: str, model: str, api_key: str = "",
                 temperature: float = 0.2, max_tokens: int = 8192, timeout: int = 600, log=None, min_interval=-1):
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
        self.min_interval = auto_interval(provider, self.model) if (min_interval is None or min_interval < 0) \
            else float(min_interval)
        if not self.base_url or not self.model:
            raise ProviderError("Choose a model: open Settings & Security, click 'List models', pick one and "
                                "Save settings.")

    def describe(self) -> str:
        return f"{self.provider} / {self.model}"

    # ------------------------------------------------------------------
    def _pace(self):
        """Keep a gap between requests to the same provider (free tiers allow only a few per minute)."""
        if self.min_interval <= 0:
            return
        key = (self.provider, self.api_key[-6:] if self.api_key else "")
        with LLMClient._gate:
            last = LLMClient._last_call.get(key, 0.0)
            gap = last + self.min_interval - time.time()
            LLMClient._last_call[key] = max(time.time(), last + self.min_interval)
        if gap > 0:
            time.sleep(gap)

    def chat(self, system: str, user: str, json_mode: bool = True) -> str:
        last_err = None
        limited = 0
        for attempt in range(8):
            try:
                self._pace()
                if self.kind == "anthropic":
                    return self._anthropic(system, user, json_mode)
                return self._openai(system, user, json_mode)
            except RateLimited as e:
                e.provider = self.provider
                if e.kind != "minute":
                    raise                                   # no credit / daily allowance: waiting will not help
                last_err = e
                limited += 1
                if limited > 5:
                    raise
                self.min_interval = max(self.min_interval * 1.5, 3.0)   # slow down from now on
                wait = min(90, max(e.wait, 10 * limited))
                self.log(f"  {self.provider} asks to slow down (HTTP 429); waiting {wait:.0f}s, then continuing more "
                         f"slowly ({self.min_interval:.0f}s between requests)")
                time.sleep(wait)
            except _Retry as e:
                last_err = e
                if attempt >= 5:
                    break
                wait = min(60, 4 * (2 ** attempt))
                self.log(f"  provider busy/temporary error ({e}); retrying in {wait}s")
                time.sleep(wait)
            except _Adapt as e:
                last_err = e  # a parameter was dropped; retry immediately
        raise ProviderError(friendly_error(self.provider, self.base_url, last_err))

    def test(self) -> str:
        return self.chat("You are a connectivity test.", "Reply with the single word OK.", json_mode=False)

    # ------------------------------------------------------------------
    def _post(self, url, headers, payload):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        except requests.RequestException as e:
            raise _Retry(str(e)) from e
        if r.status_code == 429:
            kind, body, wait = _classify_429(r)
            raise RateLimited(kind, body, wait)
        if r.status_code in (408, 409, 425, 500, 502, 503, 504, 529):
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
