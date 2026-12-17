"""
Comprehensive security & functional tests for:
1. Dynamic `analytics_access_policies` enforcement (default OFF for VC/Director/Dean/HOD, ON for Super Admin/Admin/HR).
2. Real-time role toggling + strict data scoping:
   - Director with scope='school' sees ONLY their own school (SoCSEA), gets 403 on ?school=SoBB and 403 on SoBB / Non-Teaching dossiers.
   - Dean with scope='division' sees ONLY Engineering schools (SoCSEA, SoBB, SoEMR) and gets 403 on Non-Engineering (SoD / SoMCS) dossiers.
   - Faculty & Non-Teaching Staff are ALWAYS blocked with 403 even if a row were inserted.
3. Keycloak OIDC SSO (asymmetric RS256 signed JWT verified via JWKS) + authoritative DB lookup via keycloak_sub / email + inactive account blocking.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import shutil
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


def _make_isolated_demo_db(tmp_path: Path):
    """Clone PBAS demo.db into tmp_path so tests can mutate policies/users without touching shared demo.db."""
    src_db = Path(__file__).resolve().parents[2] / "Faculty_appraisal" / "scripts" / "local_demo" / "demo.db"
    assert src_db.exists(), f"Expected demo.db at {src_db}"
    dst_db = tmp_path / "analytics_rbac_test.db"
    shutil.copy2(src_db, dst_db)

    engine = create_engine(f"sqlite:///{dst_db.as_posix()}", connect_args={"check_same_thread": False})
    SessionTest = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    # Ensure analytics_access_policies exists and is seeded with defaults
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS analytics_access_policies (
                role VARCHAR(50) PRIMARY KEY,
                enabled BOOLEAN NOT NULL DEFAULT 0,
                scope VARCHAR(30) NOT NULL DEFAULT 'school',
                updated_by VARCHAR(255),
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))
        defaults = [
            ("super_admin", 1, "all"),
            ("admin", 1, "all"),
            ("hr", 1, "all"),
            ("vc", 0, "all"),
            ("registrar", 0, "all"),
            ("dean", 0, "division"),
            ("director", 0, "school"),
            ("hod", 0, "department"),
        ]
        for r, en, sc in defaults:
            conn.execute(
                text(
                    "INSERT OR REPLACE INTO analytics_access_policies (role, enabled, scope, updated_by) "
                    "VALUES (:r, :en, :sc, 'test_seed')"
                ),
                {"r": r, "en": en, "sc": sc},
            )
    return engine, SessionTest


def test_dynamic_policy_and_school_division_scoping(tmp_path):
    from app.database import get_db
    from app.main import app

    engine, SessionTest = _make_isolated_demo_db(tmp_path)

    def override_get_db():
        db = SessionTest()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)

        # 1. Default policy: HR succeeds with scope='all'; Director & VC are blocked (403); Faculty blocked (403)
        r_hr = client.post("/api/v1/auth/login", json={"email": "hr@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_hr.status_code == 200, r_hr.text
        assert r_hr.json()["profile"]["scope"] == "all"

        r_dir_blocked = client.post("/api/v1/auth/login", json={"email": "director.socsea@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_dir_blocked.status_code == 403

        r_vc_blocked = client.post("/api/v1/auth/login", json={"email": "vc@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_vc_blocked.status_code == 403

        r_fac_blocked = client.post("/api/v1/auth/login", json={"email": "faculty.socsea1@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_fac_blocked.status_code == 403

        # 2. Super Admin enables Director with scope='school'
        with engine.begin() as conn:
            conn.execute(text("UPDATE analytics_access_policies SET enabled = 1, scope = 'school' WHERE role = 'director'"))

        r_dir = client.post("/api/v1/auth/login", json={"email": "director.socsea@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_dir.status_code == 200, r_dir.text
        dir_prof = r_dir.json()["profile"]
        assert dir_prof["scope"] == "school"
        assert dir_prof["allowed_schools"] == ["SoCSEA"]
        dir_hdr = {"Authorization": f"Bearer {r_dir.json()['token']}"}

        # Director executive report MUST contain ONLY SoCSEA teaching faculty and 0 non-teaching
        rep_dir = client.get("/api/v1/analytics/hr/executive-report?academic_year=2026-2027", headers=dir_hdr)
        assert rep_dir.status_code == 200, rep_dir.text
        d_data = rep_dir.json()
        assert d_data["access_scope"]["scope"] == "school"
        assert len(d_data["teaching_scoreboard"]) > 0
        assert all(row["school"] == "SoCSEA" for row in d_data["teaching_scoreboard"])
        assert d_data["non_teaching_scoreboard"] == []

        # Anti-IDOR: Director requesting ?school=SoBB is rejected with 403
        r_cross_school = client.get("/api/v1/analytics/hr/executive-report?school=SoBB", headers=dir_hdr)
        assert r_cross_school.status_code == 403

        # Anti-IDOR: Director requesting a SoBB faculty dossier or Non-Teaching dossier is rejected with 403
        r_sobb_dossier = client.get("/api/v1/analytics/hr/dossier?email=faculty.dynamic.sub@demo.dypiu.ac.in", headers=dir_hdr)
        assert r_sobb_dossier.status_code == 403

        r_nt_dossier = client.get("/api/v1/analytics/hr/dossier?email=staff.it@demo.dypiu.ac.in", headers=dir_hdr)
        assert r_nt_dossier.status_code == 403

        # Director CAN view an in-scope SoCSEA faculty dossier
        r_own_dossier = client.get("/api/v1/analytics/hr/dossier?email=faculty.socsea1@demo.dypiu.ac.in", headers=dir_hdr)
        assert r_own_dossier.status_code == 200

        # 3. Super Admin enables Dean with scope='division'
        with engine.begin() as conn:
            conn.execute(text("UPDATE analytics_access_policies SET enabled = 1, scope = 'division' WHERE role = 'dean'"))

        r_dean = client.post("/api/v1/auth/login", json={"email": "dean.eng@demo.dypiu.ac.in", "password": "Demo@1234"})
        assert r_dean.status_code == 200, r_dean.text
        dean_prof = r_dean.json()["profile"]
        assert dean_prof["scope"] == "division"
        assert "SoCSEA" in dean_prof["allowed_schools"]
        assert "SoBB" in dean_prof["allowed_schools"]
        assert "SoD" not in dean_prof["allowed_schools"]
        dean_hdr = {"Authorization": f"Bearer {r_dean.json()['token']}"}

        rep_dean = client.get("/api/v1/analytics/hr/executive-report?academic_year=2026-2027", headers=dean_hdr)
        assert rep_dean.status_code == 200
        dean_schools = {row["school"] for row in rep_dean.json()["teaching_scoreboard"]}
        assert "SoCSEA" in dean_schools
        assert "SoBB" in dean_schools
        assert "SoD" not in dean_schools
        assert "SoMCS" not in dean_schools

        # Anti-IDOR: Engineering Dean blocked from viewing Non-Engineering (SoD) school filter & dossier
        assert client.get("/api/v1/analytics/hr/executive-report?school=SoD", headers=dean_hdr).status_code == 403
        assert client.get("/api/v1/analytics/hr/dossier?email=faculty.sod1@demo.dypiu.ac.in", headers=dean_hdr).status_code == 403

        # 4. Revoking Director live immediately invalidates their existing JWT on the next API call!
        with engine.begin() as conn:
            conn.execute(text("UPDATE analytics_access_policies SET enabled = 0 WHERE role = 'director'"))
        assert client.get("/api/v1/auth/me", headers=dir_hdr).status_code == 403
        assert client.get("/api/v1/analytics/hr/executive-report", headers=dir_hdr).status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_keycloak_rs256_sso_token_verification_and_db_rbac(tmp_path, monkeypatch):
    """Verify real RS256 Keycloak OIDC token verification + DB keycloak_sub/email authoritative RBAC."""
    from app.core import security
    from app.core.config import get_settings
    from app.database import get_db
    from app.main import app

    engine, SessionTest = _make_isolated_demo_db(tmp_path)

    # Generate ephemeral RSA-2048 keypair to simulate Keycloak's OIDC signing key
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()

    # Configure Keycloak issuer/JWKS in settings and mock PyJWKClient to return our public key
    monkeypatch.setenv("KEYCLOAK_ISSUER_URL", "https://sso.dypiu.ac.in/realms/dypiu")
    monkeypatch.setenv("KEYCLOAK_CLIENT_ID", "pbas-analytics")
    get_settings.cache_clear()

    class _FakeJwksClient:
        def get_signing_key_from_jwt(self, token):
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr(security, "get_jwks_client", lambda uri, ttl=300: _FakeJwksClient())

    def override_get_db():
        db = SessionTest()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)

        # 1. Keycloak RS256 token for HR user (note: ZERO PBAS role claims in the Keycloak token — DB is authoritative!)
        hr_sso_token = jwt.encode(
            {
                "sub": "kc-uuid-hr-001",
                "email": "hr@demo.dypiu.ac.in",
                "preferred_username": "hr@demo.dypiu.ac.in",
                "iss": "https://sso.dypiu.ac.in/realms/dypiu",
                "exp": datetime.now(timezone.utc) + timedelta(hours=1),
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "test-kc-key-1"},
        )
        r_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {hr_sso_token}"})
        assert r_me.status_code == 200, r_me.text
        me = r_me.json()
        assert me["email"] == "hr@demo.dypiu.ac.in"
        assert me["appraisal_role"] == "hr"
        assert me["auth_provider"] == "keycloak"
        assert me["scope"] == "all"

        # 2. Keycloak RS256 token for regular Faculty (even if spoofed with fake realm_access=['admin']) MUST be rejected by DB RBAC!
        fac_sso_token = jwt.encode(
            {
                "sub": "kc-uuid-fac-001",
                "email": "faculty.socsea1@demo.dypiu.ac.in",
                "realm_access": {"roles": ["admin", "super_admin"]},
                "iss": "https://sso.dypiu.ac.in/realms/dypiu",
                "exp": datetime.now(timezone.utc) + timedelta(hours=1),
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "test-kc-key-1"},
        )
        r_fac = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {fac_sso_token}"})
        assert r_fac.status_code == 403

        # 3. Deactivating HR user in DB immediately blocks their valid Keycloak SSO token!
        with engine.begin() as conn:
            conn.execute(text("UPDATE faculty_profiles SET is_active = 0 WHERE LOWER(email) = 'hr@demo.dypiu.ac.in'"))
        r_inactive = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {hr_sso_token}"})
        assert r_inactive.status_code == 403
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
        engine.dispose()


def test_db_connection_error_returns_503_not_jwt_bypass(monkeypatch):
    """When DB inspection raises OperationalError, Analytics must return 503 instead of bypassing DB RBAC."""
    from sqlalchemy.exc import OperationalError
    from app.core import security as sec_mod
    from app.core.security import create_access_token
    from app.main import app

    def _boom(_bind):
        raise OperationalError("SELECT 1", {}, Exception("password authentication failed"))

    monkeypatch.setattr(sec_mod, "inspect", _boom)

    tok = create_access_token({"sub": "sa-1", "email": "superadmin@demo.dypiu.ac.in", "appraisal_role": "super_admin"})
    client = TestClient(app)
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 503
    assert "unreachable" in resp.json()["detail"].lower()
