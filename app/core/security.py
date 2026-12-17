import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import bcrypt
import jwt
from fastapi import HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger("analytics.security")

from app.core.config import get_settings
from app.core.constants import ALLOWED_ROLES

DEFAULT_ENABLED_ROLES = frozenset({"super_admin", "admin", "hr"})
LOCKED_ON_ROLES = frozenset({"super_admin"})
PERMANENTLY_BLOCKED_ROLES = frozenset({"faculty", "non_teaching_staff", "staff", "reporting_officer"})

ENGINEERING_SCHOOLS = frozenset({"SoCSEA", "SoBB", "SoCE", "SoEMR"})
NON_ENGINEERING_SCHOOLS = frozenset({"SoCM", "SoMCS", "SoD", "SoAA", "SoHSS"})

_JWKS_CLIENTS: dict[tuple[str, int], jwt.PyJWKClient] = {}


def get_jwks_client(jwks_uri: str, lifespan_seconds: int = 300) -> jwt.PyJWKClient:
    """Return a cached PyJWKClient for Keycloak OIDC signature verification."""
    key = (jwks_uri, int(lifespan_seconds))
    client = _JWKS_CLIENTS.get(key)
    if client is None:
        client = jwt.PyJWKClient(jwks_uri, cache_keys=True, lifespan=int(lifespan_seconds))
        _JWKS_CLIENTS[key] = client
    return client


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(payload: dict[str, Any], expires_hours: int = 24 * 7) -> str:
    settings = get_settings()
    to_encode = dict(payload)
    to_encode["exp"] = datetime.now(timezone.utc) + timedelta(hours=expires_hours)
    return jwt.encode(to_encode, settings.jwt_secret_key, algorithm="HS256")


def normalize_role(role: Optional[str]) -> str:
    r = (role or "").strip().lower()
    if r in {"vice chancellor", "vice-chancellor", "vc"}:
        return "vc"
    if r in {"super admin", "super_admin"}:
        return "super_admin"
    if r in {"hod", "head of department", "head of dept"}:
        return "hod"
    if r in {"reporting officer", "ro"}:
        return "reporting_officer"
    return r.replace(" ", "_")


def extract_roles(payload: dict[str, Any]) -> set[str]:
    """Extract normalized role set from PBAS or Keycloak JWTs."""
    roles: set[str] = set()
    for key in ("appraisal_role", "role", "user_role"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            roles.add(normalize_role(val))
    raw_roles = payload.get("roles")
    if isinstance(raw_roles, list):
        for item in raw_roles:
            if isinstance(item, str) and item.strip():
                roles.add(normalize_role(item))
    realm_access = payload.get("realm_access")
    if isinstance(realm_access, dict) and isinstance(realm_access.get("roles"), list):
        for item in realm_access["roles"]:
            if isinstance(item, str) and item.strip():
                roles.add(normalize_role(item))
    return roles


def decode_access_token(token: str) -> tuple[dict[str, Any], str]:
    """
    Verify either a Keycloak OIDC asymmetric JWT (RS256/ES256 via JWKS) or a
    local PBAS HS256 JWT. Returns (claims, auth_provider).
    """
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
        alg = str(header.get("alg") or "").upper()
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or malformed authentication token.",
        ) from exc

    asymmetric_algs = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"]

    if alg in asymmetric_algs:
        if not settings.keycloak_configured:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="SSO token received, but Keycloak JWKS is not configured on Analytics.",
            )
        try:
            jwks_client = get_jwks_client(
                settings.resolved_jwks_uri,
                settings.keycloak_jwks_cache_ttl_seconds,
            )
            signing_key = jwks_client.get_signing_key_from_jwt(token)
            decode_kwargs: dict[str, Any] = {
                "algorithms": asymmetric_algs,
                "options": {"verify_aud": bool(settings.keycloak_verify_aud)},
            }
            if settings.keycloak_issuer_url.strip():
                decode_kwargs["issuer"] = settings.keycloak_issuer_url.strip()
            audience = settings.keycloak_audience.strip() or settings.keycloak_client_id.strip()
            if settings.keycloak_verify_aud and audience:
                decode_kwargs["audience"] = audience
            payload = jwt.decode(token, signing_key.key, **decode_kwargs)
            return payload, "keycloak"
        except jwt.PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired SSO authentication token.",
            ) from exc

    # Local PBAS HS256 JWT
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])
        return payload, "local"
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
        ) from exc


def _get_table_names(db: Session, raise_on_db_error: bool = False) -> set[str]:
    try:
        return set(inspect(db.bind).get_table_names())
    except SQLAlchemyError as exc:
        logger.error("Analytics database connection failed while inspecting tables: %s", exc)
        if raise_on_db_error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Analytics database is currently unreachable. Verify DATABASE_URL credentials and connectivity.",
            ) from exc
        return set()
    except Exception:
        return set()


def check_policy_for_role(db: Optional[Session], role: str) -> tuple[bool, str]:
    """
    Resolve whether `role` is enabled in `analytics_access_policies` and its
    assigned data scope ('all' | 'division' | 'school' | 'department').
    """
    norm = normalize_role(role)
    if norm in PERMANENTLY_BLOCKED_ROLES or not norm:
        return False, "none"
    if norm in LOCKED_ON_ROLES:
        return True, "all"

    if db is not None:
        tables = _get_table_names(db)
        if "analytics_access_policies" in tables:
            row = db.execute(
                text("SELECT enabled, scope FROM analytics_access_policies WHERE LOWER(role) = :role LIMIT 1"),
                {"role": norm},
            ).mappings().first()
            if row is not None:
                is_enabled = row.get("enabled") not in (False, 0, "0", "false", None)
                scope = str(row.get("scope") or "school").strip().lower()
                return bool(is_enabled), scope

    # Fallback before migration 044 runs: default enabled set (super_admin, admin, hr)
    if norm in DEFAULT_ENABLED_ROLES:
        return True, "all"
    return False, "school"


def resolve_division_schools(db: Optional[Session], division_hint: str) -> list[str]:
    """Resolve all school codes belonging to a Dean's division ('engineering' or 'non_engineering')."""
    hint = (division_hint or "").strip()
    hint_lower = hint.lower()

    track: Optional[str] = None
    if hint_lower in ("engineering", "non_engineering"):
        track = hint_lower
    elif any(hint_lower == s.lower() for s in ENGINEERING_SCHOOLS):
        track = "engineering"
    elif any(hint_lower == s.lower() for s in NON_ENGINEERING_SCHOOLS):
        track = "non_engineering"

    schools_from_db: list[dict[str, Any]] = []
    if db is not None and "schools" in _get_table_names(db):
        try:
            schools_from_db = [
                dict(r)
                for r in db.execute(text("SELECT code, track FROM schools")).mappings().all()
            ]
        except Exception:
            schools_from_db = []

    if track is None and hint_lower and schools_from_db:
        for sc in schools_from_db:
            if str(sc.get("code") or "").strip().lower() == hint_lower:
                track = str(sc.get("track") or "").strip().lower() or None
                break

    if not track:
        return [hint] if hint else []

    matched: set[str] = set()
    if track == "engineering":
        matched.update(ENGINEERING_SCHOOLS)
    elif track == "non_engineering":
        matched.update(NON_ENGINEERING_SCHOOLS)

    for sc in schools_from_db:
        sc_track = str(sc.get("track") or "").strip().lower()
        sc_code = str(sc.get("code") or "").strip()
        if sc_code and sc_track == track:
            matched.add(sc_code)

    return sorted(matched)


def compute_scope_context(
    db: Optional[Session],
    scope: str,
    user_school: str,
    user_department: str,
) -> dict[str, Any]:
    """Compute effective school/department data scoping restrictions for a user."""
    clean_scope = (scope or "school").strip().lower()
    sch = (user_school or "").strip()
    dept = (user_department or "").strip()

    if clean_scope == "all":
        return {
            "scope": "all",
            "allowed_schools": None,
            "forced_school": None,
            "forced_department": None,
            "scope_label": "All University",
        }

    if clean_scope == "division":
        allowed = resolve_division_schools(db, sch)
        div_label = sch.replace("_", " ").title() if sch else "Assigned"
        return {
            "scope": "division",
            "allowed_schools": allowed,
            "forced_school": None,
            "forced_department": None,
            "scope_label": f"{div_label} Division",
        }

    if clean_scope == "department":
        allowed = [sch] if sch else []
        label = f"{sch} / {dept}" if (sch and dept) else (f"{dept} Only" if dept else (f"{sch} Only" if sch else "Assigned Department"))
        return {
            "scope": "department",
            "allowed_schools": allowed,
            "forced_school": sch or None,
            "forced_department": dept or None,
            "scope_label": label,
        }

    # Default: "school"
    allowed = [sch] if sch else []
    return {
        "scope": "school",
        "allowed_schools": allowed,
        "forced_school": sch or None,
        "forced_department": None,
        "scope_label": f"{sch} Only" if sch else "Assigned School Only",
    }


def _lookup_faculty_profile(db: Session, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    """
    Resolve the authoritative PBAS `faculty_profiles` row for a local or Keycloak JWT.
    Priority: keycloak_sub -> email / preferred_username -> id (UUID string).
    """
    try:
        cols = {c["name"] for c in inspect(db.bind).get_columns("faculty_profiles")}
    except Exception:
        return None

    sub = str(payload.get("sub") or "").strip()
    email_candidates: list[str] = []
    for k in ("email", "preferred_username", "upn"):
        val = str(payload.get(k) or "").strip().lower()
        if val and "@" in val and val not in email_candidates:
            email_candidates.append(val)
    if sub and "@" in sub and sub.lower() not in email_candidates:
        email_candidates.append(sub.lower())

    # 1. Exact Keycloak subject match
    if sub and "keycloak_sub" in cols:
        row = db.execute(
            text('SELECT * FROM "faculty_profiles" WHERE keycloak_sub = :sub LIMIT 1'),
            {"sub": sub},
        ).mappings().first()
        if row:
            return dict(row)

    # 2. Email match (works for both local PBAS JWTs and Keycloak OIDC tokens)
    for em in email_candidates:
        row = db.execute(
            text('SELECT * FROM "faculty_profiles" WHERE LOWER(email) = :email LIMIT 1'),
            {"email": em},
        ).mappings().first()
        if row:
            return dict(row)

    # 3. Primary key match for local PBAS JWTs where sub == faculty_profiles.id
    if sub and "id" in cols:
        row = db.execute(
            text('SELECT * FROM "faculty_profiles" WHERE CAST(id AS VARCHAR) = :sub LIMIT 1'),
            {"sub": sub},
        ).mappings().first()
        if row:
            return dict(row)

    return None


def authorize_analytics_user(
    db: Optional[Session],
    credentials: HTTPAuthorizationCredentials | None,
) -> dict[str, Any]:
    """
    Full authentication + authoritative DB RBAC + dynamic Super Admin policy +
    data-scope resolution for every Analytics API request.
    """
    settings = get_settings()
    if not settings.require_auth:
        return {
            "email": "dev@local",
            "full_name": "Local Dev Admin",
            "appraisal_role": "admin",
            "role": "admin",
            "roles": ["admin"],
            "school": "",
            "department": "",
            "scope": "all",
            "allowed_schools": None,
            "forced_school": None,
            "forced_department": None,
            "scope_label": "All University",
            "auth_provider": "dev",
            "auth_disabled": True,
        }

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is required.",
        )

    payload, auth_provider = decode_access_token(credentials.credentials)

    # Real PBAS / demo DB path: authoritative role, active status & dynamic policy from DB
    if db is not None and "faculty_profiles" in _get_table_names(db, raise_on_db_error=True):
        profile = _lookup_faculty_profile(db, payload)
        if not profile:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account is not registered in PBAS. Contact Admin.",
            )
        if "is_active" in profile and profile.get("is_active") in (False, 0, "0", "false"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is inactive.",
            )

        role = normalize_role(str(profile.get("appraisal_role") or profile.get("role") or ""))
        enabled, scope = check_policy_for_role(db, role)
        if not enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Analytics Portal access is disabled for role '{role or 'unknown'}'. "
                    "Contact Super Admin to manage Analytics access policies."
                ),
            )

        school = str(profile.get("school") or "").strip()
        dept = str(profile.get("department") or "").strip()
        scope_ctx = compute_scope_context(db, scope, school, dept)

        return {
            **payload,
            "sub": str(profile.get("id") or payload.get("sub") or ""),
            "email": str(profile.get("email") or payload.get("email") or ""),
            "full_name": str(profile.get("full_name") or profile.get("email") or ""),
            "appraisal_role": role,
            "role": role,
            "roles": [role],
            "school": school,
            "department": dept,
            "auth_provider": auth_provider,
            **scope_ctx,
        }

    # Lightweight unit-test SQLite fixture fallback (DB has no faculty_profiles table)
    roles = extract_roles(payload)
    if not (roles & ALLOWED_ROLES):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Authorized roles: HR, Admin, Director, Dean, Registrar, or VC.",
        )

    primary = next(iter(sorted(roles & ALLOWED_ROLES)), "admin")
    return {
        **payload,
        "appraisal_role": payload.get("appraisal_role") or primary,
        "role": payload.get("role") or primary,
        "roles": sorted(roles),
        "scope": "all",
        "allowed_schools": None,
        "forced_school": None,
        "forced_department": None,
        "scope_label": "All University",
        "auth_provider": auth_provider,
    }


def verify_analytics_role(
    credentials: HTTPAuthorizationCredentials | None,
    db: Optional[Session] = None,
) -> dict[str, Any]:
    """Backward-compatible wrapper around authorize_analytics_user."""
    return authorize_analytics_user(db, credentials)
