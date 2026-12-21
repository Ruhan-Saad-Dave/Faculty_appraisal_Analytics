# PBAS Analytics Architecture, Security & Features Guide

This guide explains how `Faculty_appraisal_Analytics` works end-to-end so future maintainers and student developers can extend, debug, or deploy it safely.

---

## 1. High-Level Architecture

`Faculty_appraisal_Analytics` is a **read-heavy analytics microservice** paired with a **single-page React app** served at `/Analytics`:

```
pbas_admin (/panel/) ──[#token=<jwt>]──▶ Faculty_appraisal_Analytics (/Analytics)
                                                │
Keycloak OIDC SSO ────[PKCE / RS256]────────────┤
                                                ▼
                                     FastAPI API (/api/v1/*)
                                       ├── app/core/security.py      (JWKS + HS256 + DB RBAC + Scope)
                                       ├── app/core/llm_client.py    (Pluggable Local LLM VM adapter)
                                       ├── hr_analytics.py           (HR Executive, Dossiers, Dynamic Forms)
                                       ├── custom_analytics.py       (PowerBI-lite Studio & AI Chart Prompt)
                                       └── research routers (12+)    (Publications, Patents, Projects, etc.)
                                                │
                                                ▼
                                    Shared PBAS Database
                          (PostgreSQL in prod / demo.db locally)
                          - faculty_profiles, schools, declarations
                          - appraisal_reviews, appraisal_snapshots
                          - form_section_definitions, custom_section_rows
                          - non_teaching_appraisals
                          - analytics_access_policies  (Migration 044)
                          - custom_analytics_widgets   (Migration 045)
```

---

## 2. Authentication, Dynamic Policy & Data Scoping

### 2.1 Dual Token Support (Local JWT + Keycloak OIDC SSO)
Implemented in `app/core/security.py` (`decode_access_token`):
1. Inspects unverified JWT header `alg`:
   - If asymmetric (`RS256/384/512`, `ES256/384/512`) and `KEYCLOAK_ISSUER_URL` / `KEYCLOAK_JWKS_URI` is configured → verifies signature against cached `PyJWKClient` keys (`auth_provider = "keycloak"`).
   - Otherwise → verifies `HS256` against `JWT_SECRET_KEY` (`auth_provider = "local"`).
2. Frontend (`frontend/src/App.jsx` & `frontend/src/services/ssoService.js`):
   - Checks `#token=` hash fragment first (preferred from `pbas_admin` so tokens never hit Nginx logs), falling back to `?token=`, and immediately cleans the address bar via `history.replaceState`.
   - When `VITE_KEYCLOAK_URL` and `VITE_KEYCLOAK_CLIENT_ID` are configured, displays **"Sign in with DYPIU SSO (Keycloak)"** using OAuth2 Authorization Code + **PKCE (`S256`)**.

### 2.2 Live Super Admin Access Control (`analytics_access_policies`)
- Controlled from `pbas_admin` → **Developer → Security → Analytics Portal Access Control**.
- Enforced on **every** Analytics API call (`app/api/deps.py` → `require_analytics_role`) with zero server restart:
  - **Always ON:** `super_admin` (`scope: all`)
  - **Default ON:** `admin`, `hr` (`scope: all`)
  - **Toggleable (Default OFF):** `vc` (`all`), `registrar` (`all`), `dean` (`division`), `director` (`school`), `hod` (`department`)
  - **Permanently Blocked:** `faculty`, `non_teaching_staff`, `staff`, `reporting_officer`

### 2.3 Confidentiality Scoping Rules
| Scope | Teaching / Research Visibility | Non-Teaching Visibility | Cross-Scope Requests |
|---|---|---|---|
| `all` | All schools & departments | Full access | N/A |
| `division` | Schools matching user's `engineering` or `non_engineering` track | Blocked (`403`) | Blocked (`403`) |
| `school` | Strictly user's assigned `school` | Blocked (`403`) | Blocked (`403`) |
| `department` | Strictly user's assigned `school` + `department` | Blocked (`403`) | Blocked (`403`) |

---

## 3. HR Executive Report & Dynamic Form Analytics

Implemented in `app/repositories/hr_analytics_repository.py` and `app/api/v1/endpoints/hr_analytics.py`:

- **`GET /api/v1/analytics/hr/executive-report`**:
  - Combines Built-in Teaching Forms (Standard/Creative), **Dynamic Forms** (computing true max marks dynamically from `form_section_definitions` and per-part scores from `custom_section_rows` / `appraisal_snapshots`), and **Non-Teaching Staff**.
  - Resolves historical forms accurately by year (e.g., if a school switched to a Dynamic Form in `2026-2027`, its `2025-2026` records remain scored under their historical built-in schema).
  - Computes multi-tier reviewer scores (`HOD`, `Director`, `Dean`, `Registrar`, `VC`), >15% self-vs-reviewer variance alerts, YoY score deltas, SLA pending days, and non-submitters.
- **`GET /api/v1/analytics/hr/dossier?email=...`**: Returns full per-part / per-dynamic-section breakdown, reviewer remarks, uploaded document counts, and multi-year history (strictly anti-IDOR scoped).
- **`GET /api/v1/analytics/hr/export?format=xlsx|csv`**: Generates a styled 4-sheet Excel workbook (`Executive Summary`, `Teaching Scoreboard`, `Non-Teaching Staff`, `Bottlenecks & Non-Submitters`).
- **`GET /api/v1/analytics/hr/dynamic-forms` & `/dynamic-forms/export`**: Dedicated Dynamic Form analytics with section averages, completion rates, proof counts, and Faculty × Section score matrix (2-sheet Excel & CSV).

---

## 4. PowerBI-Lite Custom Analytics Dashboard

Implemented across:
- Schema & Whitelists: `app/schemas/custom_analytics.py`
- Query Engine & CRUD: `app/repositories/custom_analytics_repository.py`
- API Endpoints: `app/api/v1/endpoints/custom_analytics.py`
- UI: `frontend/src/pages/CustomDashboardPage.jsx`, `ChartBuilderModal.jsx`, `CustomWidgetRenderer.jsx`

### 4.1 Declarative JSON Chart Spec
Every saved or AI-generated chart is stored and validated as a declarative JSON object (never raw SQL):

```json
{
  "dataset": "teaching_appraisals",
  "chart_type": "horizontal_bar",
  "group_by": "school",
  "metric": "avg_final_pct",
  "filters": {
    "academic_year": "2026-2027",
    "school": null,
    "department": null,
    "form_family": null,
    "band": null,
    "status": null
  },
  "sort_by": "value_desc",
  "limit": 12
}
```

### 4.2 Datasets, Chart Types & Permissions
- **Datasets:** `teaching_appraisals`, `dynamic_forms`, `non_teaching_appraisals` (`scope == "all"` only), `research_outputs`.
- **Chart Types:** `bar`, `horizontal_bar`, `donut`, `line` (chronological multi-year trends), `kpi`, `table`.
- **Ownership Rules:**
  - `super_admin`, `admin`, `hr`: Can publish `shared` widgets (visible to all authorized Analytics users, automatically scoped to each viewer) and `private` widgets.
  - Other enabled leadership roles (`director`, `dean`, `vc`, `registrar`, `hod`): Can view `shared` widgets (scoped to their own school/division) and create/edit/delete their own `private` widgets, but cannot publish `shared` widgets or edit others' widgets (`403`).

### 4.3 Endpoints
| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/v1/analytics/custom/metadata` | Scoped datasets, dimensions, metrics, filter options, and 6 Starter Templates |
| `POST` | `/api/v1/analytics/custom/preview` | Live execution of a `CustomChartSpec` without saving |
| `GET` | `/api/v1/analytics/custom/widgets` | List visible widgets with live scoped data (`?academic_year=` optional override) |
| `POST` | `/api/v1/analytics/custom/widgets` | Create & pin a new widget |
| `PUT` | `/api/v1/analytics/custom/widgets/{id}` | Edit widget title, spec, width, or visibility |
| `PUT` | `/api/v1/analytics/custom/widgets/reorder` | Persist card display order |
| `DELETE` | `/api/v1/analytics/custom/widgets/{id}` | Delete a widget |
| `POST` | `/api/v1/analytics/custom/export-csv` | Formula-injection-safe CSV export of any chart |
| `GET` | `/api/v1/analytics/custom/llm-status` | Secret-free Local LLM VM availability & BYOK allowlist status |
| `POST` | `/api/v1/analytics/custom/verify-byok` | Ephemeral session BYOK key verification (allowlisted providers only, zero persistence) |
| `POST` | `/api/v1/analytics/custom/ai-draft-chart` | Conversational Chart Co-Pilot (`needs_clarification` / `ready` / `out_of_domain`) → Blueprint Overview + live scoped preview + auto-saved per-user session |
| `GET` / `DELETE` | `/api/v1/analytics/custom/ai-sessions[/{id}]` | List, resume (with live scope-checked chart re-hydration), or delete the caller's private cross-device Chart Co-Pilot sessions (`owner_email` isolated) |

---

## 5. Conversational AI Chart Co-Pilot, Guardrails & Session BYOK

See the complete server setup and 40-case eval guide in `Faculty_appraisal/Docs/LOCAL_LLM_AND_AI_INTEGRATION_GUIDE.md`.

- **Conversational Flow (`CustomDashboardPage.jsx`):** Supports up to 10 turns of refinement with a split-pane conversation thread, clickable clarifying questions, a Chart Blueprint Overview card, and live scope-enforced `CustomWidgetRenderer` preview before explicitly pinning or opening in Studio.
- **Defense-in-Depth Guardrails (`app/core/llm_guardrails.py`):** Blocks prompt injection, jailbreaks, SQLi, XSS, and delimiter spoofing (`HTTP 400`), rejects cold off-topic prompts (`status: "out_of_domain"`), enforces a `15 req / 5 min` per-user rate limit (`HTTP 429`), and returns a sanitized default error message on unexpected failures.
- **Zero-Persistence Session BYOK:** When the Local LLM VM is offline and `LLM_ALLOW_BYOK=true` (enabled on Staging, disabled by default in `ENVIRONMENT=production`), authorized users can test & connect a personal API key from allowlisted providers (`gemini`, `openai`, `groq`, `openrouter`) stored strictly in `sessionStorage` and wiped on tab close or logout.
- **Shared Security Audit Logging (`app/core/audit_logger.py`):** Logs all Analytics AI usage, BYOK verifications, rate-limit events, and guardrail blocks into the shared `activity_logs` table (`ai_chart_copilot_turn`, `ai_byok_verified`, `ai_guardrail_blocked`, `ai_rate_limited`) with zero API keys or faculty PII stored.
- **Live Availability Safety Gate (Default):** When `LLM_ENABLED=false` (and no BYOK key is supplied) or the configured LLM VM is unreachable, `GET /api/v1/analytics/custom/llm-status` returns `"available": false`, UI inputs disable with `"AI features are not available right now."`, and `POST /api/v1/analytics/custom/ai-draft-chart` enforces `HTTP 503`.
- **Local Dev Testing:** Set `LLM_ALLOW_LOCAL_FALLBACK=true` locally to opt into the deterministic parser for unit tests/offline demos.

---

## 6. Canonical Entity Resolution & Data Quality Normalization

Implemented in `app/utils/entity_resolution.py` and applied consistently across all Research & Performance repositories (`faculty_research_analytics_repository.py`, `journals`, `books`, `patents`, `projects_funding`, `conferences_awards`, `department_performance`, `school_performance`, `research_analytics`):

- **Journal Indexing / Quartile Normalization:** Collapses messy free-text entries (`q1`, `Q1`, `Quarter 1`, `Scopus`, `SCOPUS`, `scopus indexed`, `UGC Care`, `SCI/SCIE`, `WoS`, `NA`, `Not specified`, etc.) into clean canonical categories (`Q1`, `Q2`, `Q3`, `Q4`, `Scopus`, `SCI / Web of Science`, `UGC-CARE`, `Peer-Reviewed / Other`, `Not Specified`).
- **Publisher, Agency, Patent Status & Designation Normalization:** Canonicalizes publishers (e.g., `Springer Nature`, `Elsevier`, `IEEE`, `Taylor & Francis`, `Wiley`), patent statuses (`Granted`, `Published`, `Filed / Under Review`), academic designations, and school-level department labels (`SoCSEA (School-level)` instead of `SoCSEA (No department)`).
- **Effective Grand Max & Year Union:** Computes dynamic `effectiveGrandMax` per faculty record (preventing false score-band cliffs across standard vs. creative vs. dynamic forms) and unions `academic_years` across teaching, non-teaching, and snapshot tables.
- **3-Layer Co-Authored Research Deduplication & Joint Grant Resolution (`app/utils/deduplication.py`):**
  - Solves multi-author double-counting when 2+ faculty from the same college submit the same journal paper, book, patent, conference paper, or jointly funded research project with slight text differences (casing, punctuation, trailing year tags `(2026)`, singular/plural typos, abbreviated journal names, missing DOI on one copy, or formatted vs. compact ISBN/File Nos):
    1. **Layer 1 (Canonical Identifiers):** Exact normalized DOI (`https://doi.org/...` → `10.xxxx/...`, plus verified canonical DOIs linked from `research_verifications`), digits-only ISBN-10/13, and alphanumeric Patent/Grant Sanction File No.
    2. **Layer 2 (Normalized Title):** Unicode/punctuation/year-tag normalized exact title match across compatible academic years.
    3. **Layer 3 (Union-Find Fuzzy Title Clustering):** Token-indexed Union-Find merges descriptive titles (`>= 18` chars & `>= 3` tokens) with singularized token Jaccard + SequenceMatcher similarity `>= 0.86` (or `>= 0.80` with shared ISSN/venue/agency).
    4. **Anti-False-Positive Safety Brakes:** Never merges entries with *different* non-empty DOIs, ISBNs, File Nos, or different ISSNs across unrelated journals (protecting `"Part I"` vs `"Part II"`), and never fuzzy-merges short generic titles (`"AI Project"`, `"ML Study"`).
  - **Zero Individual Appraisal Penalty:** Institutional totals (`total_distinct_*`, `funded_project_count`, `total_sanctioned_funding` using `max(amounts)` across PI/Co-PI rows, and Custom Analytics `research_outputs`) count each unique output and grant **once**, while individual faculty metrics (`total_distinct_faculty_*_credits`, `contributors[]`, `faculty_receiving_project_funding`, and faculty detail views) still credit **100%** of every participating co-author/co-PI.
- **DB-Outage Hardening (`app/core/security.py`):** If PostgreSQL is unreachable, authentication fails closed with **`HTTP 503`** instead of falling back to an unverified JWT-only identity.
- **Cache Confidentiality & Anti-Leak Guardrails (`app/core/cache.py`, `app/main.py`):**
  - Every `/api/*` response sends `Cache-Control: no-store, no-cache, must-revalidate, private`, `Pragma: no-cache`, and `Vary: Authorization` so shared proxies and browsers never cache confidential Analytics data.
  - Server-side cache keys are deterministically partitioned by caller scope (`_scope`, sorted `allowed_schools`, `department`), return isolated deep copies on hits, and refuse confidential/PII prefixes (`dossier`, `faculty_detail`, `review`, `remark`, `byok`, `audit`).
  - `GET /api/v1/analytics/research/filters` is strictly scoped & cached per caller scope so Directors/HODs only see their own school/department filter options.

---

## 7. Usability & UI Architecture

- **Sidebar Hover Tooltips & Page Guide Strips:** Every navigation item exposes a concise hover tooltip (`frontend/src/constants/pageGuides.js`) and renders a contextual info banner at the top of each page explaining what the report measures.
- **Executive Ranked Bar List (`BubbleCloudChart.jsx`):** Replaced legacy overlapping bubble clouds with a responsive ranked progress-bar breakdown supporting full category labels, counts, percentages, and zero legend clipping.
