"""
Cache Confidentiality & Zero Cross-Role Bleed Security Tests (`Faculty_appraisal_Analytics`):
  1. Every `/api/*` response returns `Cache-Control: no-store, no-cache, must-revalidate, private`,
     `Pragma: no-cache`, and `Vary: Authorization` so shared proxies/browsers never store confidential Analytics data.
  2. `cache.py` refuses confidential/PII keys (`dossier`, `faculty_detail`, `reviews`, `byok`, `audit`) and
     returns isolated deep copies on cache hits.
  3. Zero Cross-Role Cache Poisoning:
     - HR (`scope=all`) warms `/api/v1/analytics/research/dashboard` AND `/api/v1/analytics/research/filters`.
     - `SoCSEA` Director (`scope=school`) calls the exact same endpoints immediately after:
       * Receives ONLY `SoCSEA` school & `SoCSEA` departments in `/filters` (NEVER `SoBB`, `SoEMR`, etc.!).
       * Receives ONLY `SoCSEA` scoped metrics in `/dashboard` (strictly fewer records than HR's `all` cache!).
"""
from pathlib import Path
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


def _make_isolated_db(tmp_path: Path):
    src_db = Path(__file__).resolve().parents[2] / "Faculty_appraisal" / "scripts" / "local_demo" / "demo.db"
    dst_db = tmp_path / "cache_conf_analytics.db"
    shutil.copy2(src_db, dst_db)

    engine = create_engine(f"sqlite:///{dst_db.as_posix()}", connect_args={"check_same_thread": False})
    SessionTest = sessionmaker(autocommit=False, autoflush=False, bind=engine)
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
        for r, en, sc in [("hr", 1, "all"), ("director", 1, "school")]:
            conn.execute(
                text(
                    "INSERT OR REPLACE INTO analytics_access_policies (role, enabled, scope, updated_by) "
                    "VALUES (:r, :en, :sc, 'test_seed')"
                ),
                {"r": r, "en": en, "sc": sc},
            )
    return engine, SessionTest


def _login_hdr(client: TestClient, email: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_analytics_cache_blocks_pii_prefixes_and_returns_deep_copies():
    from app.core.cache import build_cache_key, clear_cache, get_cache, set_cache

    clear_cache()
    try:
        for bad_prefix in ("dossier", "faculty_detail", "vc_remarks", "reviews", "byok_keys", "audit_logs"):
            with pytest.raises(ValueError):
                build_cache_key(bad_prefix, {})
            with pytest.raises(ValueError):
                set_cache(f"analytics:{bad_prefix}:all", {"secret": 1})

        # Deterministic sorting of allowed_schools list
        k1 = build_cache_key("dashboard", {"_scope": "division", "allowed_schools": ["SoEMR", "SoCSEA"]})
        k2 = build_cache_key("dashboard", {"_scope": "division", "allowed_schools": ["SoCSEA", "SoEMR"]})
        k_all = build_cache_key("dashboard", {"_scope": "all"})
        assert k1 == k2
        assert k1 != k_all

        # Deep-copy isolation
        set_cache(k1, {"meta": {"cached": False}, "rows": [1, 2]}, ttl_seconds=30)
        hit, d1 = get_cache(k1)
        assert hit is True
        d1["rows"].append(999)
        hit2, d2 = get_cache(k1)
        assert hit2 is True
        assert d2["rows"] == [1, 2]
    finally:
        clear_cache()


def test_analytics_http_no_store_and_zero_cross_role_cache_bleed(tmp_path):
    from app.core.cache import clear_cache
    from app.database import get_db
    from app.main import app

    engine, SessionTest = _make_isolated_db(tmp_path)

    def override_get_db():
        db = SessionTest()
        try:
            yield db
        finally:
            db.close()

    clear_cache()
    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        hr_hdr = _login_hdr(client, "hr@demo.dypiu.ac.in")
        dir_hdr = _login_hdr(client, "director.socsea@demo.dypiu.ac.in")

        # 1. HR (scope=all) warms BOTH /research/filters AND /research/dashboard caches
        f_hr = client.get("/api/v1/analytics/research/filters", headers=hr_hdr)
        assert f_hr.status_code == 200
        assert "no-store" in f_hr.headers.get("cache-control", "").lower()
        assert "private" in f_hr.headers.get("cache-control", "").lower()
        assert "authorization" in f_hr.headers.get("vary", "").lower()
        hr_schools = f_hr.json()["schools"]
        assert len(hr_schools) >= 2

        d_hr = client.get("/api/v1/analytics/research/dashboard", headers=hr_hdr)
        assert d_hr.status_code == 200
        assert "no-store" in d_hr.headers.get("cache-control", "").lower()
        hr_active_fac = d_hr.json()["overview"]["total_active_faculty"]
        assert hr_active_fac > 0

        # 2. Scoped SoCSEA Director calls the EXACT same endpoints immediately after HR!
        f_dir = client.get("/api/v1/analytics/research/filters", headers=dir_hdr)
        assert f_dir.status_code == 200
        dir_schools = f_dir.json()["schools"]
        assert dir_schools == ["SoCSEA"], f"Cross-school filter leak! Got {dir_schools}"

        d_dir = client.get("/api/v1/analytics/research/dashboard", headers=dir_hdr)
        assert d_dir.status_code == 200
        dir_active_fac = d_dir.json()["overview"]["total_active_faculty"]
        assert 0 < dir_active_fac < hr_active_fac, (
            f"Cross-role dashboard cache bleed! Director got {dir_active_fac} vs HR {hr_active_fac}"
        )

        # 3. Confidential HR Executive Report & Custom Analytics also enforce Cache-Control: no-store, private
        r_exec = client.get("/api/v1/analytics/hr/executive-report", headers=hr_hdr)
        assert r_exec.status_code == 200
        assert "no-store" in r_exec.headers.get("cache-control", "").lower()
        assert "private" in r_exec.headers.get("cache-control", "").lower()
    finally:
        clear_cache()
        app.dependency_overrides.clear()
        engine.dispose()
