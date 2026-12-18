"""
Functional, Privacy & Security tests for Pluggable Local LLM "Ask AI to Build Chart"
in `Faculty_appraisal_Analytics`:
- Unauthenticated blocked (401); /llm-status exposes zero secrets.
- Standby/heuristic mode converts natural-language prompts into valid CustomChartSpecs
  and executes live previews (bar, horizontal_bar, line multi-year trend, donut research).
- Confidentiality & Anti-IDOR enforcement:
  - Scoped `SoCSEA` Director prompting for `SoBB` or `Non-Teaching` is rejected (403).
  - Scoped `SoCSEA` Director prompting for own departments succeeds with ONLY SoCSEA records.
- Live LLM VM simulation (monkeypatched `call_llm_raw_sync`):
  - Confirms ZERO faculty PII (emails/names) is ever included in the prompt sent to the LLM!
  - Confirms automatic 1-time validation retry if LLM first emits an invalid metric (`password_hash`).
"""
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


def _make_isolated_db(tmp_path: Path):
    src_db = Path(__file__).resolve().parents[2] / "Faculty_appraisal" / "scripts" / "local_demo" / "demo.db"
    dst_db = tmp_path / "ai_chart_test.db"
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


def test_ai_chart_prompt_scoping_zero_pii_and_live_retry(tmp_path, monkeypatch):
    from app.core import llm_client
    from app.database import get_db
    from app.main import app

    engine, SessionTest = _make_isolated_db(tmp_path)

    def override_get_db():
        db = SessionTest()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setenv("LLM_ENABLED", "false")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_ALLOW_LOCAL_FALLBACK", raising=False)
    llm_client.reset_llm_probe_cache()
    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)

        # 1. Auth required
        assert client.get("/api/v1/analytics/custom/llm-status").status_code == 401
        assert client.post("/api/v1/analytics/custom/ai-draft-chart", json={"prompt": "test chart"}).status_code == 401

        hr_hdr = _login_hdr(client, "hr@demo.dypiu.ac.in")
        dir_hdr = _login_hdr(client, "director.socsea@demo.dypiu.ac.in")

        # 2. Default offline safety gate (available=False, draft blocked with HTTP 503, zero secrets)
        st = client.get("/api/v1/analytics/custom/llm-status", headers=hr_hdr)
        assert st.status_code == 200
        st_body = st.json()
        assert st_body["configured"] is False
        assert st_body["available"] is False
        assert "not available" in (st_body.get("reason") or "").lower()
        assert "api_key" not in st_body

        r_blocked = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Show average final percentage by school"},
        )
        assert r_blocked.status_code == 503, r_blocked.text
        assert "not available" in r_blocked.text.lower()

        # 3. Natural-language chart prompts when local dev fallback is explicitly opted in
        monkeypatch.setenv("LLM_ALLOW_LOCAL_FALLBACK", "true")
        r1 = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Show average final percentage by school as a horizontal bar for 2026-2027"},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["spec"]["dataset"] == "teaching_appraisals"
        assert d1["spec"]["chart_type"] == "horizontal_bar"
        assert d1["spec"]["group_by"] == "school"
        assert d1["spec"]["metric"] == "avg_final_pct"
        assert len(d1["preview"]["series"]) >= 4

        r2 = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Plot multi-year average score trend as a line chart"},
        )
        assert r2.status_code == 200
        assert r2.json()["spec"]["chart_type"] == "line"
        assert r2.json()["spec"]["group_by"] == "academic_year"
        assert len(r2.json()["preview"]["series"]) >= 2

        r3 = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Show research outputs by category as a donut chart"},
        )
        assert r3.status_code == 200
        assert r3.json()["spec"]["dataset"] == "research_outputs"
        assert r3.json()["spec"]["chart_type"] == "donut"
        assert r3.json()["spec"]["group_by"] == "category"

        # 4. Anti-IDOR Scope Enforcement on AI prompts!
        r_cross = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=dir_hdr,
            json={"prompt": "Show average final percentage for SoBB"},
        )
        assert r_cross.status_code == 403

        r_nt = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=dir_hdr,
            json={"prompt": "Show non-teaching staff completion by department"},
        )
        assert r_nt.status_code == 403

        # Scoped Director's valid prompt executes cleanly inside SoCSEA only
        r_dir_ok = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=dir_hdr,
            json={"prompt": "Show average final percentage by department"},
        )
        assert r_dir_ok.status_code == 200
        assert r_dir_ok.json()["preview"]["access_scope"]["scope"] == "school"
        assert r_dir_ok.json()["preview"]["summary"]["total_records"] > 0

        # 5. Live LLM VM Simulation: unreachable (503) -> comes online (200) + ZERO-PII + retry
        monkeypatch.delenv("LLM_ALLOW_LOCAL_FALLBACK", raising=False)
        monkeypatch.setenv("LLM_ENABLED", "true")
        monkeypatch.setenv("LLM_PROVIDER", "ollama")
        monkeypatch.setenv("LLM_BASE_URL", "http://10.99.0.10:11434")
        monkeypatch.setenv("LLM_MODEL", "llama3.1:8b")
        llm_client.reset_llm_probe_cache()

        probe_state = {"online": False}

        def _fake_probe_sync(cfg):
            return (True, None) if probe_state["online"] else (False, "ConnectError")

        monkeypatch.setattr(llm_client, "probe_llm_endpoint_sync", _fake_probe_sync)

        st_down = client.get("/api/v1/analytics/custom/llm-status?force=true", headers=hr_hdr)
        assert st_down.status_code == 200
        assert st_down.json()["configured"] is True
        assert st_down.json()["available"] is False
        assert st_down.json()["reachable"] is False

        r_down = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Compare all schools by final percentage"},
        )
        assert r_down.status_code == 503

        # LLM server comes online -> unlocks automatically
        probe_state["online"] = True
        llm_client.reset_llm_probe_cache()
        st_up = client.get("/api/v1/analytics/custom/llm-status?force=true", headers=hr_hdr)
        assert st_up.status_code == 200
        assert st_up.json()["available"] is True
        assert st_up.json()["reachable"] is True

        captured_prompts = []

        def _fake_call_llm_sync(cfg, system_prompt, user_prompt):
            captured_prompts.append(user_prompt)
            if len(captured_prompts) == 1:
                # Attempt 1: invalid metric hallucination -> triggers automatic repair retry
                return json.dumps({
                    "title": "Bad Metric",
                    "spec": {"dataset": "teaching_appraisals", "chart_type": "bar", "group_by": "school", "metric": "password_hash"},
                })
            # Attempt 2: valid spec
            return json.dumps({
                "title": "School Performance Benchmark (LLM)",
                "description": "Generated by simulated local Ollama VM",
                "layout_width": "half",
                "spec": {
                    "dataset": "teaching_appraisals",
                    "chart_type": "bar",
                    "group_by": "school",
                    "metric": "avg_final_pct",
                    "filters": {"academic_year": "2026-2027"},
                    "sort_by": "value_desc",
                    "limit": 10,
                },
            })

        monkeypatch.setattr(llm_client, "call_llm_raw_sync", _fake_call_llm_sync)

        r_llm = client.post(
            "/api/v1/analytics/custom/ai-draft-chart",
            headers=hr_hdr,
            json={"prompt": "Compare all schools by final percentage"},
        )
        assert r_llm.status_code == 200, r_llm.text
        assert len(captured_prompts) == 2
        assert r_llm.json()["source_mode"] == "llm:ollama:llama3.1:8b"
        assert r_llm.json()["title"] == "School Performance Benchmark (LLM)"

        # Verify ZERO faculty PII ever appeared in the prompt sent to the LLM VM!
        for sent in captured_prompts:
            assert "@demo.dypiu.ac.in" not in sent
            assert "Priya Iyer" not in sent
            assert "password_hash" not in sent or "failed schema validation" in sent
    finally:
        llm_client.reset_llm_probe_cache()
        app.dependency_overrides.clear()
        engine.dispose()
