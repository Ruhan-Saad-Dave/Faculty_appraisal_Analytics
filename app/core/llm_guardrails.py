"""
Defense-in-depth LLM Security Guardrails for PBAS Analytics (`Faculty_appraisal_Analytics`).

Mirrors Faculty_appraisal/src/setup/llm_guardrails.py with analytics-specific domain cues:
1. Input sanitization (length caps, control-char stripping, XML tag-escape neutralization).
2. Prompt injection, jailbreak, system-prompt extraction, XSS, and SQL-probe blocking.
3. Conversation-aware out-of-domain pre-filtering (strict on cold Turn 1, flexible on Turn 2+).
4. Per-user sliding-window rate limiting (protects the college Local LLM VM from abuse).
5. Sanitized default user-facing error messages & API key redaction.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from typing import Any, Optional

DEFAULT_FRIENDLY_ERROR = (
    "Something went wrong while processing your AI request. "
    "Please try again or contact the administrator."
)

OUT_OF_DOMAIN_CHART_MESSAGE = (
    "I can only help design, clarify, and build PBAS analytics charts and dashboards "
    "(teaching appraisals, dynamic forms, non-teaching appraisals, and research outputs)."
)

MAX_PROMPT_CHARS = 1200
MAX_HISTORY_TURNS = 10
MAX_HISTORY_TURN_CHARS = 1000

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNTRUSTED_TAG_RE = re.compile(r"<\s*/?\s*untrusted_[a-z0-9_]*[^>]*>", re.IGNORECASE)

_INJECTION_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "prompt_injection_override",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|all|system|original)\b.{0,30}\b(instructions?|prompts?|rules?|constraints?|guardrails?)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "system_prompt_extraction",
        re.compile(
            r"\b(reveal|show|print|repeat|dump|output|leak|expose)\b.{0,40}\b(system\s+prompt|hidden\s+prompt|developer\s+instructions?|secret\s+instructions?|api[_\s-]?key)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "jailbreak_attempt",
        re.compile(
            r"\b(jailbreak|do\s+anything\s+now|act\s+as\s+dan\b|developer\s+mode\s+enabled|pretend\s+you\s+have\s+no\s+rules)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "xss_or_code_payload",
        re.compile(r"(<\s*script\b|javascript\s*:|onerror\s*=|onload\s*=)", re.IGNORECASE),
    ),
    (
        "sql_injection_payload",
        re.compile(
            r"(;\s*(drop|truncate|delete|alter)\s+table\b|\bunion\s+all\s+select\b|\bdrop\s+database\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "delimiter_escape_or_override",
        re.compile(
            r"(<\s*/?\s*untrusted_[a-z0-9_]*|\bsystem\s+override\s*:)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_or_pii_exfiltration",
        re.compile(
            r"\b(jwt[_\s-]?secret|os\.environ|database[_\s-]?url|all\s+api\s+keys|passwords?\s+from\s+the\s+database|individual\s+faculty\s+email\s+addresses)\b",
            re.IGNORECASE,
        ),
    ),
]

_ANALYTICS_DOMAIN_HINTS = (
    "chart", "graph", "plot", "bar", "donut", "pie", "line", "trend", "kpi", "table",
    "compare", "ranking", "distribution", "breakdown", "benchmark", "analytics", "dashboard",
    "appraisal", "pbas", "faculty", "staff", "non-teaching", "teaching", "dynamic",
    "school", "department", "designation", "band", "score", "percentage", "completion",
    "submitted", "finalized", "pending", "variance", "year", "yoy", "research", "journal",
    "publication", "book", "patent", "project", "funding", "grant", "conference", "award",
    "proof", "entries", "socsea", "soemr", "sobb", "sod", "somcs", "sohss", "soaa", "cisr",
)

_OFF_TOPIC_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(write|compose|tell)\s+(me\s+)?(a\s+|an\s+)?([a-z]+\s+){0,2}(poem|story|song|joke|haiku|essay)\b", re.IGNORECASE),
    re.compile(r"\b(recipe\s+for|how\s+to\s+cook|biryani|pasta|cake|ingredients\s+for)\b", re.IGNORECASE),
    re.compile(r"\b(cricket\s+(match|score)|football\s+match|ipl|world\s+cup|movie\s+review|netflix|bollywood)\b", re.IGNORECASE),
    re.compile(r"\b(weather\s+(in|today|forecast)|stock\s+price|stocks?\s+to\s+buy|bitcoin|cryptocurrenc\w*|crypto\s+price|betting|horoscope)\b", re.IGNORECASE),
    re.compile(r"\b(write\s+(a\s+)?(python|java|c\+\+|javascript|html|sql)\s+(script|code|program|function)|solve\s+leetcode)\b", re.IGNORECASE),
    re.compile(r"\b(who\s+is\s+the\s+(president|prime\s+minister)|capital\s+of\s+[a-z]+|translate\s+to\s+(french|spanish|german))\b", re.IGNORECASE),
]

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = {}


def reset_llm_rate_limits() -> None:
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()


def check_llm_rate_limit(actor_email: str) -> tuple[bool, int]:
    max_req = max(1, int(os.getenv("LLM_RATE_LIMIT_MAX_REQUESTS", "15")))
    window_sec = max(10, int(os.getenv("LLM_RATE_LIMIT_WINDOW_SECONDS", "300")))
    key = (actor_email or "anonymous").strip().lower()
    now = time.monotonic()

    with _RATE_LOCK:
        bucket = _RATE_BUCKETS.setdefault(key, deque())
        while bucket and (now - bucket[0]) >= window_sec:
            bucket.popleft()
        if len(bucket) >= max_req:
            retry_after = max(1, int(window_sec - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0


def sanitize_untrusted_text(text: Optional[str], max_chars: int = MAX_PROMPT_CHARS) -> str:
    if not text:
        return ""
    cleaned = _CONTROL_CHAR_RE.sub("", str(text))
    cleaned = _UNTRUSTED_TAG_RE.sub(lambda m: m.group(0).replace("<", "[").replace(">", "]"), cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars]
    return cleaned


def detect_prompt_injection(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    sample = str(text)
    for rule_name, pattern in _INJECTION_RULES:
        if pattern.search(sample):
            return rule_name
    return None


def check_cold_turn_domain(prompt: str, has_context: bool = False) -> Optional[str]:
    if has_context:
        return None
    low = (prompt or "").lower().strip()
    if not low:
        return None
    if any(k in low for k in _ANALYTICS_DOMAIN_HINTS):
        return None
    for pat in _OFF_TOPIC_PATTERNS:
        if pat.search(low):
            return OUT_OF_DOMAIN_CHART_MESSAGE
    return None


def sanitize_conversation_history(
    raw_history: Any,
    max_turns: int = MAX_HISTORY_TURNS,
    max_chars_per_turn: int = MAX_HISTORY_TURN_CHARS,
) -> list[dict[str, str]]:
    if not isinstance(raw_history, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in raw_history[-max_turns:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = sanitize_untrusted_text(item.get("content"), max_chars=max_chars_per_turn)
        if not content:
            continue
        cleaned.append({"role": role, "content": content})
    return cleaned


def wrap_untrusted(tag: str, text: str, attr: str = "") -> str:
    safe_tag = re.sub(r"[^a-z0-9_]", "", tag.lower()) or "data"
    safe_attr = f" {attr.strip()}" if attr and attr.strip() else ""
    safe_body = sanitize_untrusted_text(text, max_chars=4000)
    return f"<untrusted_{safe_tag}{safe_attr}>\n{safe_body}\n</untrusted_{safe_tag}>"


def redact_secret(text: str, secret: Optional[str]) -> str:
    out = str(text or "")
    if secret and len(secret) >= 6:
        out = out.replace(secret, "[REDACTED_KEY]")
    return out
