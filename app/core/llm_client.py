"""
Provider-agnostic, pluggable Local LLM Client for Faculty_appraisal_Analytics.

Uses the exact same `.env` contract as Faculty_appraisal:
  - LLM_ENABLED=true|false
  - LLM_PROVIDER=openai_compatible | ollama | custom_http | mock
  - LLM_BASE_URL=http://<llm-vm>:<port>/v1
  - LLM_API_KEY=<optional>
  - LLM_AUTH_HEADER=Authorization
  - LLM_AUTH_PREFIX=Bearer
  - LLM_MODEL=qwen2.5:14b
  - LLM_TIMEOUT_SECONDS=60
  - LLM_CUSTOM_RESPONSE_PATH=response
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Type, TypeVar
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ValidationError
from app.core.llm_guardrails import DEFAULT_FRIENDLY_ERROR, redact_secret

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

UNAVAILABLE_USER_MESSAGE = "AI features are not available right now."

BYOK_PROVIDER_ALLOWLIST: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "qwen/qwen-2.5-14b-instruct",
    },
}


def is_byok_allowed() -> bool:
    explicit = os.getenv("LLM_ALLOW_BYOK")
    if explicit is not None and explicit.strip() != "":
        return explicit.strip().lower() in ("1", "true", "yes", "on")
    env_name = os.getenv("ENVIRONMENT", "development").strip().lower()
    return env_name != "production"


def list_byok_providers() -> list[dict[str, str]]:
    return [
        {"key": k, "label": v["label"], "default_model": v["default_model"]}
        for k, v in BYOK_PROVIDER_ALLOWLIST.items()
    ]


def build_byok_config(
    provider: Optional[str],
    api_key: Optional[str],
    model: Optional[str] = None,
) -> Optional[LlmConfig]:
    raw_key = (api_key or "").strip()
    if not raw_key:
        return None
    if not is_byok_allowed():
        raise LlmUnavailableError("Bring Your Own API Key (BYOK) mode is disabled on this server.")
    prov_key = (provider or "gemini").strip().lower()
    if prov_key not in BYOK_PROVIDER_ALLOWLIST:
        allowed = ", ".join(sorted(BYOK_PROVIDER_ALLOWLIST.keys()))
        raise ValueError(f"Unsupported BYOK provider '{prov_key}'. Allowed providers: {allowed}.")
    if len(raw_key) < 8 or len(raw_key) > 300 or any(ch.isspace() for ch in raw_key):
        raise ValueError("Invalid API key format.")
    meta = BYOK_PROVIDER_ALLOWLIST[prov_key]
    clean_model = (model or "").strip()[:100] or meta["default_model"]
    if not re.fullmatch(r"[A-Za-z0-9._:/-]+", clean_model):
        raise ValueError("Invalid model name format.")
    return LlmConfig(
        enabled=True,
        provider="openai_compatible",
        base_url=meta["base_url"],
        api_key=raw_key,
        auth_header="Authorization",
        auth_prefix="Bearer",
        model=clean_model,
        timeout_seconds=max(5.0, min(90.0, float(os.getenv("LLM_TIMEOUT_SECONDS", "45")))),
        temperature=0.1,
        max_tokens=1400,
        custom_response_path="response",
        allow_local_fallback=False,
    )


def verify_byok_key_sync(cfg: LlmConfig, byok_provider_key: str) -> dict[str, Any]:
    headers = _build_headers(cfg)
    probe_url = f"{cfg.base_url}/models"
    try:
        with httpx.Client(timeout=8.0) as client:
            res = client.get(probe_url, headers=headers)
        if res.status_code in (401, 403):
            return {
                "valid": False,
                "provider": byok_provider_key,
                "model": cfg.model,
                "message": "The API key was rejected by the provider. Please double-check your key.",
            }
        if res.status_code >= 500:
            return {
                "valid": False,
                "provider": byok_provider_key,
                "model": cfg.model,
                "message": "The external AI provider is temporarily unavailable. Please try again later.",
            }
        return {
            "valid": True,
            "provider": byok_provider_key,
            "model": cfg.model,
            "message": f"Connected to {BYOK_PROVIDER_ALLOWLIST.get(byok_provider_key, {}).get('label', byok_provider_key)} ({cfg.model}). Key is kept in this browser tab only.",
        }
    except Exception as exc:
        logger.warning("Analytics BYOK verify error (%s): %s", byok_provider_key, redact_secret(str(exc), cfg.api_key))
        return {
            "valid": False,
            "provider": byok_provider_key,
            "model": cfg.model,
            "message": "Could not reach the selected AI provider right now. Please check your network or contact the administrator.",
        }
_PROBE_TTL_SECONDS = 30.0
_PROBE_CACHE: dict[str, Any] = {
    "key": None,
    "checked_at": 0.0,
    "reachable": False,
    "error": None,
}


class LlmUnavailableError(RuntimeError):
    """Raised when the Local LLM service is disabled, unconfigured, or unreachable."""


def reset_llm_probe_cache() -> None:
    _PROBE_CACHE["key"] = None
    _PROBE_CACHE["checked_at"] = 0.0
    _PROBE_CACHE["reachable"] = False
    _PROBE_CACHE["error"] = None


@dataclass
class LlmConfig:
    enabled: bool
    provider: str
    base_url: str
    api_key: str
    auth_header: str
    auth_prefix: str
    model: str
    timeout_seconds: float
    temperature: float
    max_tokens: int
    custom_response_path: str
    allow_local_fallback: bool = False

    @property
    def is_live_configured(self) -> bool:
        return bool(
            self.enabled
            and self.provider in ("openai_compatible", "ollama", "custom_http")
            and self.base_url
            and self.model
        )

    @property
    def safe_host(self) -> Optional[str]:
        if not self.base_url:
            return None
        try:
            parsed = urlparse(self.base_url)
            return parsed.netloc or parsed.path[:60]
        except Exception:
            return None


def load_llm_config() -> LlmConfig:
    enabled = os.getenv("LLM_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    base_url = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
    default_provider = "openai_compatible" if (enabled and base_url) else "mock"
    provider = os.getenv("LLM_PROVIDER", default_provider).strip().lower()
    if provider not in ("openai_compatible", "ollama", "custom_http", "mock"):
        provider = "mock"
    return LlmConfig(
        enabled=enabled,
        provider=provider,
        base_url=base_url,
        api_key=os.getenv("LLM_API_KEY", "").strip(),
        auth_header=os.getenv("LLM_AUTH_HEADER", "Authorization").strip() or "Authorization",
        auth_prefix=os.getenv("LLM_AUTH_PREFIX", "Bearer").strip(),
        model=os.getenv("LLM_MODEL", "").strip(),
        timeout_seconds=max(5.0, min(300.0, float(os.getenv("LLM_TIMEOUT_SECONDS", "60")))),
        temperature=max(0.0, min(1.0, float(os.getenv("LLM_TEMPERATURE", "0.1")))),
        max_tokens=max(256, min(4096, int(os.getenv("LLM_MAX_TOKENS", "1024")))),
        custom_response_path=os.getenv("LLM_CUSTOM_RESPONSE_PATH", "response").strip() or "response",
        allow_local_fallback=os.getenv("LLM_ALLOW_LOCAL_FALLBACK", "false").strip().lower() in ("1", "true", "yes", "on"),
    )


def _build_headers(cfg: LlmConfig) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.api_key:
        val = f"{cfg.auth_prefix} {cfg.api_key}".strip() if cfg.auth_prefix else cfg.api_key
        headers[cfg.auth_header] = val
    return headers


def _extract_dotted(data: Any, path: str) -> Any:
    cur = data
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return None
    return cur


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("LLM returned an empty response.")
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("LLM response did not contain a valid JSON object.")


def call_llm_raw_sync(cfg: LlmConfig, system_prompt: str, user_prompt: str) -> str:
    headers = _build_headers(cfg)
    with httpx.Client(timeout=cfg.timeout_seconds) as client:
        if cfg.provider == "openai_compatible":
            url = cfg.base_url if cfg.base_url.endswith("/chat/completions") else f"{cfg.base_url}/chat/completions"
            payload = {
                "model": cfg.model,
                "temperature": cfg.temperature,
                "max_tokens": cfg.max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            res = client.post(url, headers=headers, json=payload)
            res.raise_for_status()
            data = res.json()
            choices = data.get("choices") or []
            if not choices:
                raise ValueError("OpenAI-compatible LLM returned no choices.")
            return str((choices[0].get("message") or {}).get("content") or "")

        if cfg.provider == "ollama":
            url = cfg.base_url if cfg.base_url.endswith("/api/chat") else f"{cfg.base_url}/api/chat"
            payload = {
                "model": cfg.model,
                "stream": False,
                "format": "json",
                "options": {"temperature": cfg.temperature},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            res = client.post(url, headers=headers, json=payload)
            res.raise_for_status()
            data = res.json()
            return str((data.get("message") or {}).get("content") or data.get("response") or "")

        if cfg.provider == "custom_http":
            payload = {
                "model": cfg.model,
                "system_prompt": system_prompt,
                "prompt": user_prompt,
                "temperature": cfg.temperature,
                "max_tokens": cfg.max_tokens,
            }
            res = client.post(cfg.base_url, headers=headers, json=payload)
            res.raise_for_status()
            data = res.json()
            extracted = _extract_dotted(data, cfg.custom_response_path)
            if extracted is None:
                extracted = data.get("content") or data.get("text") or data.get("output") or json.dumps(data)
            return extracted if isinstance(extracted, str) else json.dumps(extracted)

    raise ValueError(f"Unsupported live LLM provider: {cfg.provider}")


def generate_structured_json_sync(
    system_prompt: str,
    user_prompt: str,
    schema_cls: Type[T],
    fallback_builder: Callable[[], dict[str, Any]],
    byok_cfg: Optional[LlmConfig] = None,
    byok_provider_key: Optional[str] = None,
) -> tuple[T, str, list[str]]:
    server_cfg = load_llm_config()
    warnings: list[str] = []
    using_byok = False

    if server_cfg.is_live_configured:
        cfg = server_cfg
    elif byok_cfg is not None:
        cfg = byok_cfg
        using_byok = True
    else:
        if not server_cfg.allow_local_fallback:
            raise LlmUnavailableError(UNAVAILABLE_USER_MESSAGE)
        raw_obj = fallback_builder()
        validated = schema_cls.model_validate(raw_obj)
        warnings.append(
            "Local LLM VM is not yet connected (running in local dev fallback mode). "
            "Set LLM_ENABLED=true, LLM_BASE_URL, and LLM_MODEL to connect your server LLM."
        )
        return validated, "local_heuristic", warnings

    source_tag = (
        f"byok:{byok_provider_key or 'openai_compatible'}:{cfg.model}"
        if using_byok
        else f"llm:{cfg.provider}:{cfg.model}"
    )

    last_err = ""
    current_prompt = user_prompt
    for attempt in range(2):
        try:
            raw_text = call_llm_raw_sync(cfg, system_prompt, current_prompt)
            obj = extract_json_object(raw_text)
            validated = schema_cls.model_validate(obj)
            return validated, source_tag, warnings
        except (ValueError, ValidationError) as exc:
            last_err = redact_secret(str(exc), cfg.api_key)
            logger.warning("Analytics LLM JSON validation failed (attempt %d): %s", attempt + 1, last_err)
            current_prompt = (
                f"{user_prompt}\n\n"
                f"Your previous JSON failed schema validation: {last_err}\n"
                "Return ONLY a single valid JSON object matching the exact schema."
            )
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else 502
            logger.error("Analytics LLM HTTP status (%s, status=%s): %s", source_tag, status_code, redact_secret(str(exc), cfg.api_key))
            if using_byok and status_code in (401, 403):
                raise ValueError("Your BYOK API key was rejected by the AI provider. Please verify your key.") from exc
            if using_byok and status_code == 429:
                raise RuntimeError("Your AI provider rate-limited this request. Please wait a moment and try again.") from exc
            if not using_byok:
                reset_llm_probe_cache()
                raise LlmUnavailableError(UNAVAILABLE_USER_MESSAGE) from exc
            raise RuntimeError(DEFAULT_FRIENDLY_ERROR) from exc
        except httpx.HTTPError as exc:
            logger.error("Analytics LLM HTTP error (%s): %s", source_tag, redact_secret(str(exc), cfg.api_key))
            if not using_byok:
                reset_llm_probe_cache()
                raise LlmUnavailableError(UNAVAILABLE_USER_MESSAGE) from exc
            raise RuntimeError(DEFAULT_FRIENDLY_ERROR) from exc

    logger.error("Analytics LLM output failed validation after retry (%s): %s", source_tag, last_err)
    raise RuntimeError(DEFAULT_FRIENDLY_ERROR)


def probe_llm_endpoint_sync(cfg: LlmConfig) -> tuple[bool, Optional[str]]:
    """Lightweight connectivity probe against the configured local LLM server."""
    try:
        headers = _build_headers(cfg)
        probe_url = (
            f"{cfg.base_url}/models"
            if cfg.provider == "openai_compatible"
            else (f"{cfg.base_url}/api/tags" if cfg.provider == "ollama" else cfg.base_url)
        )
        with httpx.Client(timeout=2.5) as client:
            r = client.get(probe_url, headers=headers)
            if r.status_code < 500:
                return True, None
            return False, f"HTTP {r.status_code}"
    except Exception as exc:
        return False, type(exc).__name__


def get_llm_status(probe: bool = True, force: bool = False) -> dict[str, Any]:
    cfg = load_llm_config()

    byok_allowed = is_byok_allowed()
    byok_providers = list_byok_providers() if byok_allowed else []

    if not cfg.is_live_configured:
        if cfg.allow_local_fallback:
            return {
                "enabled": cfg.enabled,
                "provider": cfg.provider,
                "configured": False,
                "available": True,
                "reachable": False,
                "model": cfg.model or None,
                "host": cfg.safe_host,
                "mode_label": "Local Dev Fallback Mode",
                "reason": None,
                "probe_error": None,
                "byok_allowed": byok_allowed,
                "byok_providers": byok_providers,
            }
        return {
            "enabled": cfg.enabled,
            "provider": cfg.provider,
            "configured": False,
            "available": False,
            "reachable": False,
            "model": cfg.model or None,
            "host": cfg.safe_host,
            "mode_label": "Unavailable (Offline)",
            "reason": UNAVAILABLE_USER_MESSAGE,
            "probe_error": None,
            "byok_allowed": byok_allowed,
            "byok_providers": byok_providers,
        }

    reachable: Optional[bool] = None
    probe_error: Optional[str] = None
    cache_key = f"{cfg.provider}|{cfg.base_url}|{cfg.model}"
    now = time.monotonic()

    if probe:
        if not force and _PROBE_CACHE["key"] == cache_key and (now - _PROBE_CACHE["checked_at"]) < _PROBE_TTL_SECONDS:
            reachable = bool(_PROBE_CACHE["reachable"])
            probe_error = _PROBE_CACHE["error"]
        else:
            reachable, probe_error = probe_llm_endpoint_sync(cfg)
            _PROBE_CACHE["key"] = cache_key
            _PROBE_CACHE["checked_at"] = now
            _PROBE_CACHE["reachable"] = bool(reachable)
            _PROBE_CACHE["error"] = probe_error
    else:
        reachable = True

    available = bool(reachable)
    return {
        "enabled": cfg.enabled,
        "provider": cfg.provider,
        "configured": True,
        "available": available,
        "reachable": reachable,
        "model": cfg.model or None,
        "host": cfg.safe_host,
        "mode_label": (
            f"Online ({cfg.provider}: {cfg.model})"
            if available
            else "Offline (LLM Server Unreachable)"
        ),
        "reason": None if available else UNAVAILABLE_USER_MESSAGE,
        "probe_error": probe_error,
        "byok_allowed": byok_allowed,
        "byok_providers": byok_providers,
    }
