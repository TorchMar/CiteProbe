"""OpenAI-compatible LLM client pre-configured for SJTU Zhiyuan-1 using httpx."""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from citeprobe.infra.cache import CacheMissInReplayError, RateLimiter, SQLiteCache


class BudgetExceededError(RuntimeError):
    """Raised when the configured LLM call budget is exhausted."""


def load_dotenv_if_exists(dotenv_path: str | Path = ".env") -> dict[str, str]:
    """Load key=value pairs from a local .env file without overriding existing env vars."""
    if os.getenv("CITEPROBE_ISOLATED") == "1":
        return {}
    path = Path(dotenv_path)
    loaded: dict[str, str] = {}
    if not path.exists():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def _env_float(name: str, default: float, *, allow_zero: bool = False) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        return default
    return value


def _should_trust_env(base_url: str) -> bool:
    hostname = urlsplit(base_url).hostname or ""
    if hostname == "models.sjtu.edu.cn" or hostname.endswith(".sjtu.edu.cn"):
        return os.getenv("LLM_USE_PROXY", "").strip().lower() in {"1", "true", "yes"}
    return True


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", flags=re.DOTALL | re.IGNORECASE)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Strip reasoning <think> blocks / Markdown fences and parse a JSON object."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"Could not locate JSON object in LLM response: {cleaned[:240]!r}")
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object (dict), got {type(parsed).__name__}")
    return parsed


class LLMClient:
    """Lightweight OpenAI-compatible client with fast/reason routing, cache, and budget guard."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        fast_model: str | None = None,
        reason_model: str | None = None,
        cache: SQLiteCache | None = None,
        max_calls: int = 60,
        timeout_sec: float | None = None,
        min_interval_sec: float | None = None,
    ) -> None:
        load_dotenv_if_exists()
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "https://models.sjtu.edu.cn/api/v1")).rstrip(
            "/"
        )
        self.api_key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")
        self.fast_model = fast_model or os.getenv("LLM_FAST_MODEL", "deepseek-chat")
        self.reason_model = reason_model or os.getenv("LLM_REASON_MODEL", "deepseek-reasoner")
        self.cache = cache
        self.max_calls = max_calls
        # deepseek-reasoner can spend a long time reasoning before emitting the final
        # answer, so the default read timeout is generous and overridable via env.
        self.timeout_sec = timeout_sec if timeout_sec is not None else _env_float("LLM_TIMEOUT_SEC", 180.0)
        self.min_interval_sec = (
            min_interval_sec
            if min_interval_sec is not None
            else _env_float("LLM_MIN_INTERVAL_SEC", 0.0, allow_zero=True)
        )
        self._rate_limiter = RateLimiter(self.min_interval_sec)
        self._trust_env = _should_trust_env(self.base_url)
        self.calls_used = 0

    def _headers(self) -> dict[str, str]:
        if not self.api_key or self.api_key == "your_zhiyuan_api_key_here":
            raise RuntimeError(
                "LLM_API_KEY is not configured. Please copy .env.example to .env and fill your key."
            )
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def resolve_model(self, tier: Literal["fast", "reason"] = "fast") -> str:
        return self.fast_model if tier == "fast" else self.reason_model

    def ping_models(self) -> list[str]:
        """List available model IDs from the OpenAI-compatible /models endpoint."""
        url = f"{self.base_url}/models"
        with httpx.Client(timeout=self.timeout_sec, trust_env=self._trust_env) as client:
            resp = client.get(url, headers=self._headers())
            resp.raise_for_status()
            data = resp.json()
        models = data.get("data", [])
        return sorted(str(item.get("id", "")) for item in models if item.get("id"))

    def chat(
        self,
        messages: list[dict[str, str]],
        tier: Literal["fast", "reason"] = "fast",
        temperature: float = 0.1,
        max_tokens: int = 2048,
        use_cache: bool = True,
    ) -> str:
        model = self.resolve_model(tier)
        effective_max_tokens = max(max_tokens, 8192) if tier == "reason" else max_tokens
        cache_key = SQLiteCache.make_key(
            {
                "base_url": self.base_url,
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": effective_max_tokens,
            }
        )
        if self.cache is not None:
            if use_cache:
                cached = self.cache.get("llm_chat", cache_key)
                cached_content = cached.get("content") if isinstance(cached, dict) else cached
                if cached_content is not None and str(cached_content).strip():
                    return str(cached_content)
                if self.cache.replay_only:
                    raise CacheMissInReplayError(
                        f"Cached empty LLM response in replay-only mode for key={cache_key[:16]}..."
                    )
            elif self.cache.replay_only:
                raise CacheMissInReplayError("Cannot bypass the LLM cache in replay-only mode.")

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": effective_max_tokens,
        }
        url = f"{self.base_url}/chat/completions"

        content: str | None = None
        for attempt in range(3):
            if self.calls_used >= self.max_calls:
                raise BudgetExceededError(f"LLM call budget exhausted ({self.calls_used}/{self.max_calls}).")
            headers = self._headers()
            try:
                with httpx.Client(timeout=self.timeout_sec, trust_env=self._trust_env) as client:
                    if self.min_interval_sec > 0:
                        self._rate_limiter.wait()
                    resp = client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if attempt == 2 or status not in {429, 500, 502, 503, 504}:
                    raise
                try:
                    delay = float(exc.response.headers.get("Retry-After", ""))
                except ValueError:
                    delay = -1.0
                if not math.isfinite(delay) or delay < 0:
                    delay = max(6.5, float(2 ** (attempt + 1))) if status == 429 else float(2**attempt)
                time.sleep(delay)
                continue
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == 2:
                    raise
                time.sleep(float(2**attempt))
                continue
            self.calls_used += 1
            content = data["choices"][0]["message"].get("content")
            if content is not None and str(content).strip():
                break

        if content is None or not str(content).strip():
            raise RuntimeError("LLM returned empty content after retries.")

        if use_cache and self.cache is not None:
            self.cache.set("llm_chat", cache_key, {"content": content, "model": model})
        return str(content)

    def chat_json(
        self,
        messages: list[dict[str, str]],
        tier: Literal["fast", "reason"] = "fast",
        temperature: float = 0.1,
        max_tokens: int = 2048,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        raw_text = self.chat(
            messages=messages,
            tier=tier,
            temperature=temperature,
            max_tokens=max_tokens,
            use_cache=use_cache,
        )
        return extract_json_object(raw_text)
