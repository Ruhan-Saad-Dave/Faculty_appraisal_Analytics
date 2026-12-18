# PBAS HR & Executive Analytics Portal (`Faculty_appraisal_Analytics`)

Unified **HR Executive Decision Intelligence**, **Dynamic Form Analytics**, **PowerBI-Lite Custom Dashboard**, and **Research Analytics** microservice for the D. Y. Patil International University (DYPIU) **Performance-Based Appraisal System (PBAS)**.

This service connects directly to the shared PBAS database (`PostgreSQL` in production, or `Faculty_appraisal/scripts/local_demo/demo.db` locally) and serves both the FastAPI REST API (`/api/v1/*`) and the compiled React SPA (`/Analytics`).

---

## Core Capabilities

| Module | What It Provides |
|---|---|
| **HR Executive Report** | Unified multi-tier appraisal scoreboard across **Standard**, **Creative**, **Dynamic Forms**, and **Non-Teaching Staff**; YoY progression; >15% variance alerts; reviewer SLA bottlenecks; non-submitters follow-up list; individual **Employee Dossier Drawer**; printable PDF report & 4-sheet Excel (`.xlsx`) / CSV exports. |
| **PowerBI-Lite Custom Dashboard** | Interactive **Chart Builder Studio** letting Admin/HR build, preview, save, resize (`Half` / `Wide`), reorder, and export CSV graphs across 4 whitelisted datasets (`teaching_appraisals`, `dynamic_forms`, `non_teaching_appraisals`, `research_outputs`) and 6 visual types (`bar`, `horizontal_bar`, `donut`, `line`, `kpi`, `table`). Persisted in shared DB table `custom_analytics_widgets`. |
| **Ask AI to Build a Chart (Pluggable Local LLM + Safety Gate)** | Natural-language prompt bar on Custom Dashboard powered by a provider-agnostic LLM adapter (`openai_compatible` / `ollama` / `custom_http` / `mock`). **Zero faculty PII leaves PBAS.** Background reachability probing automatically disables AI controls (`HTTP 503`, *"AI features are not available right now."*) while the LLM VM is offline and unlocks them automatically once online. |
| **Canonical Entity Resolution & Executive UI** | Normalizes inconsistent journal indexing/quartiles (`Q1`/`q1`/`Quarter 1`, `Scopus`/`SCOPUS`), publishers, patent statuses, designations, and school-level departments (`app/utils/entity_resolution.py`), paired with sidebar hover tooltips, page guide strips, and responsive Executive Ranked Bar Lists. |
| **Dynamic Form Analytics** | Dedicated section-by-section scoring, completion rates, proof upload counts, and clickable Faculty × Section matrix for admin-created custom forms (preserving historical built-in vs dynamic form accuracy across academic years). |
| **Research & Performance Suite** | 12+ research intelligence tabs (Publications, Books, Patents & IPR, Projects & Funding, Guidance, Conferences & Awards, Innovation Pipeline, Faculty/Dept/School Performance, Teaching vs Research, Appraisal Completion, Data Quality). |
| **Dynamic Confidentiality & Keycloak SSO** | Super Admin–controlled role toggles & data scoping (`all`, `division`, `school`, `department`) read live from `analytics_access_policies`; Keycloak OIDC (`RS256`/`ES256` JWKS + frontend PKCE); safer `#token=` URL hash handoff from `pbas_admin`; anti-IDOR protection across filters, dossiers, and custom charts. |

---

## Local Development Setup (Zero PostgreSQL Required)

### Prerequisites
- Python **3.12+**
- Node.js **20+**
- Sibling `Faculty_appraisal` repo seeded with synthetic `demo.db` (run `python scripts/local_demo/run_backend.py` once in `Faculty_appraisal` to create it)

### 1. Install Dependencies & Build Frontend
```bash
pip install -r requirements.txt
cd frontend
npm install
npm run build
cd ..
```

### 2. Run Locally Against PBAS Synthetic `demo.db`
**Windows PowerShell:**
```powershell
$env:DATABASE_URL="sqlite:///c:/Users/HEllo/PBAS/Faculty_appraisal/scripts/local_demo/demo.db"
$env:JWT_SECRET_KEY="local-demo-jwt-secret-key-not-for-production-2026"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

**Linux / macOS:**
```bash
export DATABASE_URL="sqlite:///$(pwd)/../Faculty_appraisal/scripts/local_demo/demo.db"
export JWT_SECRET_KEY="local-demo-jwt-secret-key-not-for-production-2026"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

Open:
- **Analytics Portal:** `http://127.0.0.1:8080/Analytics`
- **API Docs (dev only):** `http://127.0.0.1:8080/docs`
- **Health Check:** `http://127.0.0.1:8080/health`

*(Important: `JWT_SECRET_KEY` MUST match `Faculty_appraisal` so `#token=` single-click launch from `pbas_admin` verifies cleanly.)*

---

## Running Automated Tests

All **123 automated tests** (RBAC, Keycloak RSA-2048 JWKS verification, school/division anti-IDOR scoping, Custom Dashboard CRUD & anti-SQLi checks, Zero-PII AI chart prompts + `503` offline safety gate, Canonical Entity Resolution, HR Executive Report, Dynamic Forms, and all legacy research modules) run with:

```powershell
$env:DATABASE_URL="sqlite:///c:/Users/HEllo/PBAS/Faculty_appraisal/scripts/local_demo/demo.db"
$env:JWT_SECRET_KEY="local-demo-jwt-secret-key-not-for-production-2026"
python -m pytest -v
```

---

## Environment Variables Reference

Create a `.env` file on the server (never commit `.env` to Git):

```env
# Required — MUST match Faculty_appraisal database & JWT secret
DATABASE_URL=postgresql://USERNAME:PASSWORD@HOST:5432/DATABASE_NAME
JWT_SECRET_KEY=replace_with_same_secret_as_faculty_appraisal
ENVIRONMENT=production
REQUIRE_AUTH=true
ALLOWED_ORIGINS=https://pbas.dypiu.ac.in

# Optional — Keycloak OIDC SSO (Backend JWKS verification)
KEYCLOAK_ISSUER_URL=
KEYCLOAK_CLIENT_ID=
KEYCLOAK_JWKS_URI=
KEYCLOAK_AUDIENCE=
KEYCLOAK_VERIFY_AUD=false
KEYCLOAK_JWKS_CACHE_TTL_SECONDS=300

# Optional — Pluggable Local LLM VM ("Ask AI to Build a Chart")
# Default (LLM_ENABLED=false, LLM_ALLOW_LOCAL_FALLBACK=false) enables the 503 offline safety gate.
# Set LLM_ALLOW_LOCAL_FALLBACK=true only for local dev testing without an LLM VM.
LLM_ENABLED=false
LLM_ALLOW_LOCAL_FALLBACK=false
LLM_PROVIDER=openai_compatible   # openai_compatible | ollama | custom_http | mock
LLM_BASE_URL=
LLM_MODEL=
LLM_API_KEY=
LLM_AUTH_HEADER=Authorization
LLM_AUTH_PREFIX=Bearer
LLM_TIMEOUT_SECONDS=60
LLM_CUSTOM_RESPONSE_PATH=response
```

For **Frontend Keycloak PKCE SSO**, set `VITE_KEYCLOAK_URL`, `VITE_KEYCLOAK_REALM`, and `VITE_KEYCLOAK_CLIENT_ID` at build time or inject them via `window.APP_CONFIG` in `/Analytics/runtime-config.js`.

---

## Further Documentation
- [Analytics Architecture, Security & Features Guide](Docs/ANALYTICS_ARCHITECTURE_AND_FEATURES.md)
- [AI Agent & Developer Guardrails](AGENTS.md)
- [Docker VM Deployment](DEPLOYMENT.md)
- **Automated Testing-Server CI/CD:** `.github/workflows/ci-cd-testing.yml` runs Cloud CI (`pytest` + `frontend/` Vite build) on `staging` & `main` and deploys only `staging` → `:8082` (see `Faculty_appraisal/Docs/CICD_TESTING_PIPELINE_GUIDE.md`).
