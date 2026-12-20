"""
Per-user persistent AI Co-Pilot sessions for `Faculty_appraisal_Analytics` (`portal = 'analytics_chart'`).

Security & Privacy Invariants:
  1. Every query strictly filters by `LOWER(owner_email) = LOWER(:owner_email) AND portal = 'analytics_chart'`.
     One user can NEVER read, overwrite, or delete another user's private Co-Pilot session (Anti-IDOR).
  2. NEVER stores BYOK API keys, authorization tokens, or live faculty row data (only chat messages + declarative Chart Spec + Blueprint Overview).
  3. Automatically prunes sessions beyond MAX_SESSIONS_PER_USER (20) per user so the table remains small and fast.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any, Optional
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("analytics.copilot_sessions")

PORTAL_KEY = "analytics_chart"
MAX_SESSIONS_PER_USER = 20
MAX_MESSAGES_STORED = 24


def ensure_copilot_sessions_table(db: Session) -> None:
    """Idempotent table creation fallback for SQLite/local demos when Migration 047 hasn't run yet."""
    try:
        db.execute(text("""
            CREATE TABLE IF NOT EXISTS ai_copilot_sessions (
                id VARCHAR(64) PRIMARY KEY,
                owner_email VARCHAR(255) NOT NULL,
                portal VARCHAR(32) NOT NULL,
                title VARCHAR(160) NOT NULL,
                form_name VARCHAR(160),
                mode VARCHAR(20) NOT NULL DEFAULT 'new',
                messages_json TEXT NOT NULL DEFAULT '[]',
                latest_result_json TEXT,
                rubric_file_name VARCHAR(255),
                rubric_context_text TEXT,
                turn_count INTEGER NOT NULL DEFAULT 0,
                status VARCHAR(32) NOT NULL DEFAULT 'needs_clarification',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))
        db.commit()
    except Exception as exc:
        logger.debug("ensure_copilot_sessions_table skipped: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _iso(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def list_user_sessions(db: Session, owner_email: str) -> list[dict[str, Any]]:
    ensure_copilot_sessions_table(db)
    rows = db.execute(
        text("""
            SELECT id, title, turn_count, status, created_at, updated_at
            FROM ai_copilot_sessions
            WHERE LOWER(owner_email) = LOWER(:owner_email) AND portal = :portal
            ORDER BY updated_at DESC
            LIMIT :lim
        """),
        {"owner_email": owner_email.strip(), "portal": PORTAL_KEY, "lim": MAX_SESSIONS_PER_USER},
    ).fetchall()

    return [
        {
            "id": r[0],
            "title": r[1],
            "turn_count": int(r[2] or 0),
            "status": r[3] or "needs_clarification",
            "created_at": _iso(r[4]),
            "updated_at": _iso(r[5]),
        }
        for r in rows
    ]


def get_user_session(db: Session, owner_email: str, session_id: str) -> Optional[dict[str, Any]]:
    ensure_copilot_sessions_table(db)
    row = db.execute(
        text("""
            SELECT id, title, messages_json, latest_result_json, turn_count, status, created_at, updated_at
            FROM ai_copilot_sessions
            WHERE id = :sid AND LOWER(owner_email) = LOWER(:owner_email) AND portal = :portal
            LIMIT 1
        """),
        {"sid": session_id.strip(), "owner_email": owner_email.strip(), "portal": PORTAL_KEY},
    ).fetchone()
    if not row:
        return None

    return {
        "id": row[0],
        "title": row[1],
        "messages": _safe_json_loads(row[2], []),
        "latest_result": _safe_json_loads(row[3], None),
        "turn_count": int(row[4] or 0),
        "status": row[5] or "needs_clarification",
        "created_at": _iso(row[6]),
        "updated_at": _iso(row[7]),
    }


def save_turn_to_session(
    db: Session,
    *,
    owner_email: str,
    session_id: Optional[str],
    user_prompt: str,
    prior_history: list[dict[str, str]],
    assistant_response: dict[str, Any],
) -> str:
    """
    Create or update the user's private `analytics_chart` Co-Pilot session.
    Strictly stores ONLY messages + declarative spec/overview (never live PII preview rows or BYOK keys).
    """
    ensure_copilot_sessions_table(db)
    owner = owner_email.strip().lower()
    now = datetime.now(timezone.utc)

    # Verify ownership if client passed an existing session_id (never overwrite someone else's!)
    existing_messages: list[dict[str, Any]] = []
    target_id: Optional[str] = None
    if session_id and session_id.strip():
        found = get_user_session(db, owner, session_id.strip())
        if found:
            target_id = found["id"]
            existing_messages = found.get("messages") or []

    if not existing_messages and prior_history:
        existing_messages = [
            {"role": m.get("role", "user"), "content": str(m.get("content", ""))[:1200]}
            for m in prior_history[-MAX_MESSAGES_STORED:]
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]

    # Append this completed turn
    existing_messages.append({"role": "user", "content": user_prompt[:1200]})
    existing_messages.append({
        "role": "assistant",
        "content": str(assistant_response.get("assistant_message") or "")[:1500],
        "status": assistant_response.get("status") or "ready",
        "questions": list(assistant_response.get("clarifying_questions") or [])[:5],
    })
    messages_trimmed = existing_messages[-MAX_MESSAGES_STORED:]
    turn_count = sum(1 for m in messages_trimmed if m.get("role") == "user")

    # Strip live `preview` data before saving to DB (live preview is freshly re-executed & scope-checked on load!)
    persisted_result = {
        "status": assistant_response.get("status") or "ready",
        "assistant_message": assistant_response.get("assistant_message") or "",
        "clarifying_questions": assistant_response.get("clarifying_questions") or [],
        "overview": assistant_response.get("overview"),
        "title": assistant_response.get("title") or "",
        "description": assistant_response.get("description") or "",
        "layout_width": assistant_response.get("layout_width") or "half",
        "spec": assistant_response.get("spec"),
        "source_mode": assistant_response.get("source_mode") or "",
    }

    title = (
        str(assistant_response.get("title") or "").strip()
        or str((assistant_response.get("overview") or {}).get("headline") or "").strip()
        or user_prompt.strip()
        or "AI Chart Session"
    )[:155]
    status = str(assistant_response.get("status") or "ready")[:32]

    if target_id:
        db.execute(
            text("""
                UPDATE ai_copilot_sessions
                SET title = :title,
                    messages_json = :messages_json,
                    latest_result_json = :latest_result_json,
                    turn_count = :turn_count,
                    status = :status,
                    updated_at = :updated_at
                WHERE id = :sid AND LOWER(owner_email) = LOWER(:owner_email) AND portal = :portal
            """),
            {
                "title": title,
                "messages_json": json.dumps(messages_trimmed),
                "latest_result_json": json.dumps(persisted_result),
                "turn_count": turn_count,
                "status": status,
                "updated_at": now,
                "sid": target_id,
                "owner_email": owner,
                "portal": PORTAL_KEY,
            },
        )
    else:
        target_id = str(uuid.uuid4())
        db.execute(
            text("""
                INSERT INTO ai_copilot_sessions
                    (id, owner_email, portal, title, mode, messages_json, latest_result_json, turn_count, status, created_at, updated_at)
                VALUES
                    (:sid, :owner_email, :portal, :title, 'new', :messages_json, :latest_result_json, :turn_count, :status, :created_at, :updated_at)
            """),
            {
                "sid": target_id,
                "owner_email": owner,
                "portal": PORTAL_KEY,
                "title": title,
                "messages_json": json.dumps(messages_trimmed),
                "latest_result_json": json.dumps(persisted_result),
                "turn_count": turn_count,
                "status": status,
                "created_at": now,
                "updated_at": now,
            },
        )

    # Prune oldest sessions beyond MAX_SESSIONS_PER_USER for this user
    old_rows = db.execute(
        text("""
            SELECT id FROM ai_copilot_sessions
            WHERE LOWER(owner_email) = LOWER(:owner_email) AND portal = :portal
            ORDER BY updated_at DESC
            LIMIT 100 OFFSET :keep
        """),
        {"owner_email": owner, "portal": PORTAL_KEY, "keep": MAX_SESSIONS_PER_USER},
    ).fetchall()
    for (old_id,) in old_rows:
        db.execute(
            text("DELETE FROM ai_copilot_sessions WHERE id = :sid AND LOWER(owner_email) = LOWER(:owner_email)"),
            {"sid": old_id, "owner_email": owner},
        )

    db.commit()
    return target_id


def delete_user_session(db: Session, owner_email: str, session_id: str) -> bool:
    ensure_copilot_sessions_table(db)
    res = db.execute(
        text("""
            DELETE FROM ai_copilot_sessions
            WHERE id = :sid AND LOWER(owner_email) = LOWER(:owner_email) AND portal = :portal
        """),
        {"sid": session_id.strip(), "owner_email": owner_email.strip(), "portal": PORTAL_KEY},
    )
    db.commit()
    return (res.rowcount or 0) > 0
