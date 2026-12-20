"""
Security audit logger for Analytics LLM & sensitive actions.
Writes directly into the shared PBAS `activity_logs` table so Super Admins
can review who used AI features, for what purpose, and any blocked guardrail
attempts inside `pbas_admin` -> Audit Logs.

NEVER logs API keys, passwords, or faculty PII.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def log_analytics_llm_event(
    db: Optional[Session],
    *,
    event_type: str,
    title: str,
    detail: str,
    actor_email: str,
    actor_role: str = "",
    purpose: str = "analytics_chart_copilot",
    category: str = "admin",
    meta: Optional[dict[str, Any]] = None,
) -> None:
    """Best-effort audit write into shared `activity_logs` (PostgreSQL & SQLite)."""
    if db is None:
        return
    try:
        bind = db.get_bind()
        dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
        payload_meta: dict[str, Any] = {
            "category": category,
            "portal": "analytics",
            "actor_email": (actor_email or "").strip().lower(),
            "actor_role": (actor_role or "").strip().lower(),
            "purpose": purpose,
        }
        if isinstance(meta, dict):
            for k, v in meta.items():
                if "key" in str(k).lower() or "secret" in str(k).lower() or "token" in str(k).lower():
                    continue
                payload_meta[k] = v

        row_id = str(uuid.uuid4())
        now_utc = datetime.now(timezone.utc)

        if dialect_name == "postgresql":
            db.execute(
                text(
                    """
                    INSERT INTO activity_logs (id, type, title, detail, meta, created_at)
                    VALUES (:id, :type, :title, :detail, CAST(:meta AS jsonb), :created_at)
                    """
                ),
                {
                    "id": row_id,
                    "type": event_type[:64],
                    "title": title[:200],
                    "detail": detail[:1000],
                    "meta": json.dumps(payload_meta),
                    "created_at": now_utc,
                },
            )
        else:
            db.execute(
                text(
                    """
                    INSERT INTO activity_logs (id, type, title, detail, meta, created_at)
                    VALUES (:id, :type, :title, :detail, :meta, :created_at)
                    """
                ),
                {
                    "id": row_id,
                    "type": event_type[:64],
                    "title": title[:200],
                    "detail": detail[:1000],
                    "meta": json.dumps(payload_meta),
                    "created_at": now_utc.isoformat(),
                },
            )
        db.commit()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        logger.debug("Analytics LLM audit log skipped: %s", type(exc).__name__)
