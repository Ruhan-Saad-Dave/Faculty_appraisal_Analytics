from collections import defaultdict
from datetime import datetime, timezone
import json
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.models.schema_reflector import SchemaReflector
from app.repositories.hr_analytics_repository import FINALIZED_STATUSES, HrAnalyticsRepository
from app.utils.entity_resolution import (
    format_department_label,
    is_null_like,
    normalize_designation,
    parse_safe_amount,
)
from app.schemas.custom_analytics import (
    DATASET_CATALOG,
    CustomChartSpec,
    CustomWidgetCreate,
    CustomWidgetUpdate,
)

SHARED_WIDGET_ROLES = frozenset({"super_admin", "admin", "hr"})
ADMIN_OVERRIDE_ROLES = frozenset({"super_admin", "admin"})

STARTER_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "tpl_school_final_pct",
        "title": "Average Final % by School",
        "description": "Compare overall appraisal performance across schools (Built-in & Dynamic Forms).",
        "requires_all_scope": False,
        "layout_width": "half",
        "spec": {
            "dataset": "teaching_appraisals",
            "chart_type": "horizontal_bar",
            "group_by": "school",
            "metric": "avg_final_pct",
            "filters": {},
            "sort_by": "value_desc",
            "limit": 12,
        },
    },
    {
        "id": "tpl_band_donut",
        "title": "Performance Band Distribution",
        "description": "Share of faculty across Outstanding, Exceeds, Meets, Needs Improvement, and Pending bands.",
        "requires_all_scope": False,
        "layout_width": "half",
        "spec": {
            "dataset": "teaching_appraisals",
            "chart_type": "donut",
            "group_by": "band",
            "metric": "count",
            "filters": {},
            "sort_by": "value_desc",
            "limit": 8,
        },
    },
    {
        "id": "tpl_form_type_completion",
        "title": "Completion Rate: Built-in vs Dynamic Forms",
        "description": "Track adoption and submission rate of Dynamic Form Builder forms vs Built-in forms.",
        "requires_all_scope": False,
        "layout_width": "half",
        "spec": {
            "dataset": "teaching_appraisals",
            "chart_type": "bar",
            "group_by": "form_type",
            "metric": "completion_rate",
            "filters": {},
            "sort_by": "value_desc",
            "limit": 8,
        },
    },
    {
        "id": "tpl_yoy_score_trend",
        "title": "Year-over-Year Avg Final % Trend",
        "description": "Chronological multi-year trajectory across available academic cycles.",
        "requires_all_scope": False,
        "layout_width": "half",
        "spec": {
            "dataset": "teaching_appraisals",
            "chart_type": "line",
            "group_by": "academic_year",
            "metric": "avg_final_pct",
            "filters": {},
            "sort_by": "label_asc",
            "limit": 10,
        },
    },
    {
        "id": "tpl_research_by_category",
        "title": "Research Outputs by Category",
        "description": "Total Journals, Books, Patents, Funded Projects, Conferences, and Awards.",
        "requires_all_scope": False,
        "layout_width": "half",
        "spec": {
            "dataset": "research_outputs",
            "chart_type": "bar",
            "group_by": "category",
            "metric": "total_outputs",
            "filters": {},
            "sort_by": "value_desc",
            "limit": 10,
        },
    },
    {
        "id": "tpl_nt_department",
        "title": "Non-Teaching Completion by Department",
        "description": "Submission completion across non-teaching administrative departments.",
        "requires_all_scope": True,
        "layout_width": "half",
        "spec": {
            "dataset": "non_teaching_appraisals",
            "chart_type": "horizontal_bar",
            "group_by": "department",
            "metric": "completion_rate",
            "filters": {},
            "sort_by": "value_desc",
            "limit": 12,
        },
    },
]


def _safe_float(v: Any) -> float:
    try:
        if v is None or v == "":
            return 0.0
        return float(v)
    except Exception:
        return 0.0


def _parse_spec_json(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


class CustomAnalyticsRepository:
    def __init__(self, db: Session):
        self.db = db
        self.reflector = SchemaReflector(db)
        self.hr_repo = HrAnalyticsRepository(db)

    # ------------------------------------------------------------------
    # Table lifecycle (idempotent on both PostgreSQL & SQLite)
    # ------------------------------------------------------------------
    def _ensure_widgets_table(self) -> None:
        tables = set(inspect(self.db.bind).get_table_names())
        if "custom_analytics_widgets" in tables:
            return
        dialect = (self.db.bind.dialect.name or "").lower()
        spec_col = "JSONB" if "postgres" in dialect else "TEXT"
        ts_col = "TIMESTAMPTZ" if "postgres" in dialect else "TIMESTAMP"
        self.db.execute(text(f"""
            CREATE TABLE IF NOT EXISTS custom_analytics_widgets (
                id VARCHAR(64) PRIMARY KEY,
                title VARCHAR(160) NOT NULL,
                description VARCHAR(400),
                spec {spec_col} NOT NULL,
                visibility VARCHAR(30) NOT NULL DEFAULT 'shared',
                layout_width VARCHAR(20) NOT NULL DEFAULT 'half',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_pinned BOOLEAN NOT NULL DEFAULT 1,
                created_by VARCHAR(255) NOT NULL,
                created_by_role VARCHAR(50),
                created_at {ts_col} NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at {ts_col} NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        self.db.commit()

    # ------------------------------------------------------------------
    # Scope & RBAC checks
    # ------------------------------------------------------------------
    def _validate_spec_scope(self, spec: CustomChartSpec, user: dict) -> None:
        scope = str(user.get("scope") or "all").lower()
        allowed_schools = user.get("allowed_schools")
        forced_department = user.get("forced_department")

        if DATASET_CATALOG[spec.dataset]["requires_all_scope"] and scope != "all":
            raise HTTPException(
                status_code=403,
                detail="Access denied: Non-Teaching analytics requires university-wide Analytics scope.",
            )

        if allowed_schools is not None and spec.filters.school:
            allowed_lower = {str(s).strip().lower() for s in allowed_schools if s}
            if spec.filters.school.strip().lower() not in allowed_lower:
                raise HTTPException(
                    status_code=403,
                    detail=f"Access denied: school '{spec.filters.school}' is outside your Analytics scope ({user.get('scope_label') or scope}).",
                )

        if forced_department and spec.filters.department:
            if spec.filters.department.strip().lower() != forced_department.strip().lower():
                raise HTTPException(
                    status_code=403,
                    detail=f"Access denied: department '{spec.filters.department}' is outside your Analytics scope.",
                )

    def _can_edit_widget(self, row: dict, user: dict) -> bool:
        role = str(user.get("appraisal_role") or user.get("role") or "").strip().lower()
        email = str(user.get("email") or "").strip().lower()
        creator = str(row.get("created_by") or "").strip().lower()
        if role in ADMIN_OVERRIDE_ROLES:
            return True
        return bool(email and creator and email == creator)

    # ------------------------------------------------------------------
    # Metadata catalog (feeds the UI Chart Builder & future LLM prompts)
    # ------------------------------------------------------------------
    def get_metadata(self, user: dict) -> Dict[str, Any]:
        scope = str(user.get("scope") or "all").lower()
        role = str(user.get("appraisal_role") or user.get("role") or "").strip().lower()

        # Pull scoped filter options & available years from HrAnalyticsRepository
        base_report = self.hr_repo.get_executive_report({
            "scope": scope,
            "scope_label": user.get("scope_label") or "All University",
            "allowed_schools": user.get("allowed_schools"),
            "forced_department": user.get("forced_department"),
        })

        datasets = []
        for ds_key, ds_cfg in DATASET_CATALOG.items():
            if ds_cfg["requires_all_scope"] and scope != "all":
                continue
            datasets.append({
                "key": ds_key,
                "label": ds_cfg["label"],
                "description": ds_cfg["description"],
                "dimensions": [{"key": k, "label": v} for k, v in ds_cfg["dimensions"].items()],
                "metrics": [
                    {"key": k, "label": m["label"], "unit": m["unit"]}
                    for k, m in ds_cfg["metrics"].items()
                ],
            })

        templates = [
            t for t in STARTER_TEMPLATES
            if not (t.get("requires_all_scope") and scope != "all")
        ]

        return {
            "datasets": datasets,
            "chart_types": [
                {"key": "bar", "label": "Vertical Bar"},
                {"key": "horizontal_bar", "label": "Horizontal Bar"},
                {"key": "donut", "label": "Donut / Share"},
                {"key": "line", "label": "Trend Line"},
                {"key": "kpi", "label": "KPI Highlight"},
                {"key": "table", "label": "Summary Table"},
            ],
            "sort_options": [
                {"key": "value_desc", "label": "Highest Value First"},
                {"key": "value_asc", "label": "Lowest Value First"},
                {"key": "label_asc", "label": "Label A -> Z / Chronological"},
                {"key": "label_desc", "label": "Label Z -> A"},
            ],
            "filter_options": {
                "academic_years": base_report.get("available_years") or [],
                "default_year": base_report.get("academic_year") or "",
                "schools": (base_report.get("filter_options") or {}).get("schools") or [],
                "departments": (base_report.get("filter_options") or {}).get("departments") or [],
                "form_families": (base_report.get("filter_options") or {}).get("form_families") or [],
                "bands": (base_report.get("filter_options") or {}).get("bands") or [],
            },
            "permissions": {
                "can_publish_shared": role in SHARED_WIDGET_ROLES,
                "can_create_private": True,
                "role": role,
            },
            "access_scope": {
                "scope": scope,
                "scope_label": user.get("scope_label") or "All University",
                "allowed_schools": user.get("allowed_schools"),
                "forced_department": user.get("forced_department"),
            },
            "templates": templates,
        }

    # ------------------------------------------------------------------
    # Declarative Query Execution Engine (100% whitelisted & scoped)
    # ------------------------------------------------------------------
    def execute_spec(
        self,
        spec: CustomChartSpec,
        user: dict,
        override_academic_year: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._validate_spec_scope(spec, user)

        eff_year = (
            override_academic_year.strip()
            if (override_academic_year and override_academic_year.strip() and override_academic_year.strip().lower() != "all")
            else spec.filters.academic_year
        )

        if spec.dataset in ("teaching_appraisals", "dynamic_forms"):
            return self._exec_teaching_or_dynamic(spec, user, eff_year)
        if spec.dataset == "non_teaching_appraisals":
            return self._exec_non_teaching(spec, user, eff_year)
        if spec.dataset == "research_outputs":
            return self._exec_research_outputs(spec, user, eff_year)

        raise HTTPException(status_code=400, detail=f"Unsupported dataset: {spec.dataset}")

    def _build_base_hr_filters(self, spec: CustomChartSpec, user: dict, year: Optional[str]) -> Dict[str, Any]:
        return {
            "academic_year": year,
            "school": spec.filters.school or user.get("forced_school"),
            "department": spec.filters.department or user.get("forced_department"),
            "form_family": spec.filters.form_family,
            "band": spec.filters.band,
            "scope": str(user.get("scope") or "all").lower(),
            "scope_label": str(user.get("scope_label") or "All University"),
            "allowed_schools": user.get("allowed_schools"),
            "forced_department": user.get("forced_department"),
        }

    def _finalize_series(
        self,
        buckets: Dict[str, List[Dict[str, Any]]],
        compute_value,
        spec: CustomChartSpec,
        unit: str,
        metric_label: str,
        user: dict,
        resolved_year: str,
    ) -> Dict[str, Any]:
        series: List[Dict[str, Any]] = []
        all_rows: List[Dict[str, Any]] = []

        for label, rows in buckets.items():
            all_rows.extend(rows)
            val = compute_value(rows)
            series.append({
                "label": label or "Unassigned",
                "value": round(float(val), 2),
                "count": len(rows),
            })

        if spec.group_by == "academic_year" and spec.sort_by == "value_desc":
            # Keep chronological ordering natural for line charts unless explicitly overridden
            if spec.chart_type == "line":
                series.sort(key=lambda x: str(x["label"]))
            else:
                series.sort(key=lambda x: (-x["value"], str(x["label"])))
        elif spec.sort_by == "value_desc":
            series.sort(key=lambda x: (-x["value"], str(x["label"])))
        elif spec.sort_by == "value_asc":
            series.sort(key=lambda x: (x["value"], str(x["label"])))
        elif spec.sort_by == "label_asc":
            series.sort(key=lambda x: str(x["label"]).lower())
        elif spec.sort_by == "label_desc":
            series.sort(key=lambda x: str(x["label"]).lower(), reverse=True)

        series = series[: spec.limit]
        vals = [s["value"] for s in series]
        overall = round(float(compute_value(all_rows)), 2) if all_rows else 0.0

        return {
            "dataset": spec.dataset,
            "chart_type": spec.chart_type,
            "group_by": spec.group_by,
            "metric": spec.metric,
            "metric_label": metric_label,
            "unit": unit,
            "academic_year": resolved_year,
            "series": series,
            "summary": {
                "total_records": len(all_rows),
                "group_count": len(series),
                "overall_value": overall,
                "min_value": min(vals) if vals else 0.0,
                "max_value": max(vals) if vals else 0.0,
            },
            "access_scope": {
                "scope": str(user.get("scope") or "all").lower(),
                "scope_label": str(user.get("scope_label") or "All University"),
            },
            "executed_at": datetime.now(timezone.utc).isoformat(),
        }

    def _exec_teaching_or_dynamic(
        self,
        spec: CustomChartSpec,
        user: dict,
        eff_year: Optional[str],
    ) -> Dict[str, Any]:
        is_dynamic_only = spec.dataset == "dynamic_forms"
        status_filter = (spec.filters.status or "").strip().lower()

        def _fetch_year_rows(yr: Optional[str]) -> tuple[str, List[Dict[str, Any]]]:
            rep = self.hr_repo.get_executive_report(self._build_base_hr_filters(spec, user, yr))
            sel_yr = rep.get("academic_year") or (yr or "")
            rows = list(rep.get("teaching_scoreboard") or [])

            if is_dynamic_only:
                rows = [r for r in rows if r.get("is_dynamic_form")]
                # Enrich with dynamic form section entries & proof counts
                dyn_rep = self.hr_repo.get_dynamic_forms_report(
                    academic_year=sel_yr,
                    form_family=spec.filters.form_family,
                    allowed_schools=user.get("allowed_schools"),
                    forced_department=user.get("forced_department"),
                    scope=str(user.get("scope") or "all").lower(),
                    scope_label=str(user.get("scope_label") or "All University"),
                )
                extra_by_email = {
                    str(m.get("email") or "").strip().lower(): m
                    for m in (dyn_rep.get("faculty_matrix") or [])
                }
                for r in rows:
                    em = str(r.get("email") or "").strip().lower()
                    ex = extra_by_email.get(em) or {}
                    r = dict(r)
                    r["total_entries"] = int(ex.get("total_rows") or 0)
                    r["proof_count"] = int(ex.get("proof_count") or 0)
                    extra_by_email[f"__enriched_{em}"] = r
                rows = [
                    extra_by_email.get(f"__enriched_{str(r.get('email') or '').strip().lower()}", r)
                    for r in rows
                ]

            if status_filter:
                rows = [r for r in rows if str(r.get("status") or "").strip().lower() == status_filter]
            return sel_yr, rows

        buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        if spec.group_by == "academic_year":
            probe = self.hr_repo.get_executive_report(self._build_base_hr_filters(spec, user, None))
            years = sorted(probe.get("available_years") or [])
            if not years:
                years = [probe.get("academic_year") or "2026-2027"]
            for yr in years:
                _, y_rows = _fetch_year_rows(yr)
                buckets[yr].extend(y_rows)
            resolved_year = "Multi-Year"
        else:
            resolved_year, rows = _fetch_year_rows(eff_year)
            for r in rows:
                if spec.group_by == "form_type":
                    key = "Dynamic Form" if r.get("is_dynamic_form") else "Built-in Form"
                else:
                    key = str(r.get(spec.group_by) or "Unassigned").strip() or "Unassigned"
                buckets[key].append(r)

        def _metric_fn(items: List[Dict[str, Any]]) -> float:
            if not items:
                return 0.0
            m = spec.metric
            if m == "count":
                return float(len(items))
            if m == "submitted_count":
                return float(sum(1 for r in items if str(r.get("status") or "").lower() not in ("not submitted", "draft")))
            if m == "finalized_count":
                return float(sum(1 for r in items if str(r.get("status") or "").lower() in FINALIZED_STATUSES))
            if m == "completion_rate":
                sub = sum(1 for r in items if str(r.get("status") or "").lower() not in ("not submitted", "draft"))
                return (sub / len(items)) * 100.0
            if m == "avg_self_score":
                vals = [_safe_float(r.get("self_score")) for r in items if _safe_float(r.get("self_score")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "avg_final_score":
                vals = [_safe_float(r.get("final_score")) for r in items if _safe_float(r.get("final_score")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "avg_final_pct":
                vals = [_safe_float(r.get("final_pct")) for r in items if _safe_float(r.get("final_pct")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "variance_count":
                return float(sum(1 for r in items if r.get("variance_flag")))
            if m == "avg_days_pending":
                vals = [_safe_float(r.get("days_pending")) for r in items if _safe_float(r.get("days_pending")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "total_entries":
                return float(sum(int(r.get("total_entries") or 0) for r in items))
            if m == "proof_count":
                return float(sum(int(r.get("proof_count") or 0) for r in items))
            return 0.0

        m_meta = DATASET_CATALOG[spec.dataset]["metrics"][spec.metric]
        return self._finalize_series(
            buckets, _metric_fn, spec, m_meta["unit"], m_meta["label"], user, resolved_year
        )

    def _exec_non_teaching(
        self,
        spec: CustomChartSpec,
        user: dict,
        eff_year: Optional[str],
    ) -> Dict[str, Any]:
        status_filter = (spec.filters.status or "").strip().lower()
        buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

        if spec.group_by == "academic_year":
            probe = self.hr_repo.get_executive_report(self._build_base_hr_filters(spec, user, None))
            years = sorted(probe.get("available_years") or []) or [probe.get("academic_year") or "2026-2027"]
            for yr in years:
                rep = self.hr_repo.get_executive_report(self._build_base_hr_filters(spec, user, yr))
                rows = list(rep.get("non_teaching_scoreboard") or [])
                if status_filter:
                    rows = [r for r in rows if str(r.get("status") or "").strip().lower() == status_filter]
                buckets[yr].extend(rows)
            resolved_year = "Multi-Year"
        else:
            rep = self.hr_repo.get_executive_report(self._build_base_hr_filters(spec, user, eff_year))
            resolved_year = rep.get("academic_year") or (eff_year or "")
            rows = list(rep.get("non_teaching_scoreboard") or [])
            if status_filter:
                rows = [r for r in rows if str(r.get("status") or "").strip().lower() == status_filter]
            for r in rows:
                key = str(r.get(spec.group_by) or "Administration").strip() or "Administration"
                buckets[key].append(r)

        def _metric_fn(items: List[Dict[str, Any]]) -> float:
            if not items:
                return 0.0
            m = spec.metric
            if m == "count":
                return float(len(items))
            if m == "submitted_count":
                return float(sum(1 for r in items if str(r.get("status") or "").lower() not in ("not submitted", "draft")))
            if m == "finalized_count":
                return float(sum(1 for r in items if str(r.get("status") or "").lower() in FINALIZED_STATUSES))
            if m == "completion_rate":
                sub = sum(1 for r in items if str(r.get("status") or "").lower() not in ("not submitted", "draft"))
                return (sub / len(items)) * 100.0
            if m == "avg_self_score":
                vals = [_safe_float(r.get("self_total")) for r in items if _safe_float(r.get("self_total")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "avg_final_score":
                vals = [_safe_float(r.get("final_score")) for r in items if _safe_float(r.get("final_score")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            if m == "avg_days_pending":
                vals = [_safe_float(r.get("days_pending")) for r in items if _safe_float(r.get("days_pending")) > 0]
                return sum(vals) / len(vals) if vals else 0.0
            return 0.0

        m_meta = DATASET_CATALOG["non_teaching_appraisals"]["metrics"][spec.metric]
        return self._finalize_series(
            buckets, _metric_fn, spec, m_meta["unit"], m_meta["label"], user, resolved_year
        )

    def _exec_research_outputs(
        self,
        spec: CustomChartSpec,
        user: dict,
        eff_year: Optional[str],
    ) -> Dict[str, Any]:
        # Load scoped faculty directory
        t_users = self.hr_repo._table("faculty_profiles", "users")
        users_raw = self.hr_repo._rows(t_users)

        allowed_schools = user.get("allowed_schools")
        allowed_lower = {str(s).strip().lower() for s in allowed_schools if s} if allowed_schools is not None else None
        forced_dept = (user.get("forced_department") or "").strip().lower()
        f_school = (spec.filters.school or "").strip().lower()
        f_dept = (spec.filters.department or "").strip().lower()

        faculty_map: Dict[str, Dict[str, str]] = {}
        for u in users_raw:
            em = str(u.get("email") or "").strip().lower()
            if not em:
                continue
            sch = str(u.get("school") or "").strip()
            dept = str(u.get("department") or "").strip()
            desig = str(u.get("designation") or "Faculty").strip()
            if allowed_lower is not None and sch.lower() not in allowed_lower:
                continue
            if forced_dept and dept.lower() != forced_dept:
                continue
            if f_school and sch.lower() != f_school:
                continue
            if f_dept and dept.lower() != f_dept:
                continue
            faculty_map[em] = {
                "school": sch or "Unassigned",
                "department": format_department_label(dept, sch),
                "designation": normalize_designation(desig),
            }

        # Collect records across the 6 PBAS research tables (including external_research_projects)
        table_specs = [
            ("Journals", "journal_count", ["journal_publications"]),
            ("Books", "book_count", ["book_publications"]),
            ("Patents", "patent_count", ["patents", "ipr_records"]),
            ("Projects", "project_count", ["research_projects", "external_research_projects"]),
            ("Conferences", "conference_count", ["conferences", "confrences"]),
            ("Awards", "award_count", ["awards"]),
        ]

        records: List[Dict[str, Any]] = []
        for cat_label, cat_metric, candidates in table_specs:
            for cand in candidates:
                tbl = self.hr_repo._table(cand)
                if not tbl:
                    continue
                for row in self.hr_repo._rows(tbl):
                    em = str(row.get("faculty_email") or row.get("email") or "").strip().lower()
                    if em not in faculty_map:
                        continue
                    title = str(row.get("title") or row.get("book") or "").strip()
                    if is_null_like(title):
                        continue
                    yr = str(row.get("academic_year") or row.get("year") or row.get("publication_year") or "").strip()
                    if eff_year and spec.group_by != "academic_year":
                        if yr and yr != eff_year:
                            continue
                    amount = 0.0
                    if cat_metric == "project_count":
                        for amt_col in ("sanctioned_amount", "funding_amount", "amount", "grant_amount"):
                            if row.get(amt_col) is not None:
                                amount = parse_safe_amount(row.get(amt_col))
                                break
                    fac = faculty_map[em]
                    records.append({
                        "email": em,
                        "faculty_email": em,
                        "school": fac["school"],
                        "department": fac["department"],
                        "designation": fac["designation"],
                        "category": cat_label,
                        "cat_metric": cat_metric,
                        "academic_year": yr or (eff_year or "Unspecified"),
                        "title": title,
                        "journal": str(row.get("journal") or row.get("journal_name") or "").strip(),
                        "issn": str(row.get("issn") or row.get("doi") or "").strip(),
                        "isbn": str(row.get("isbn") or "").strip(),
                        "file_no": str(row.get("file_no") or row.get("file_number") or row.get("sanction_order_number") or "").strip(),
                        "agency": str(row.get("agency") or row.get("funding_agency") or row.get("publisher") or row.get("organization") or "").strip(),
                        "amount": amount,
                        "funding_amount": amount,
                    })

        # Fallback: if relational Part-B research tables are empty (e.g. legacy production DB where
        # all research entries live inside appraisal_snapshots.payload -> form), extract valid non-blank rows!
        if not records:
            t_snaps = self.hr_repo._table("appraisal_snapshots")
            snap_section_map = (
                ("journals", "Journals", "journal_count"),
                ("books", "Books", "book_count"),
                ("patents", "Patents", "patent_count"),
                ("projects2", "Projects", "project_count"),
                ("externalProjects", "Projects", "project_count"),
                ("confs", "Conferences", "conference_count"),
                ("awards", "Awards", "award_count"),
            )
            for sn in self.hr_repo._rows(t_snaps):
                em = str(sn.get("faculty_email") or "").strip().lower()
                if em not in faculty_map:
                    continue
                yr = str(sn.get("academic_year") or "").strip()
                if eff_year and spec.group_by != "academic_year" and yr and yr != eff_year:
                    continue
                raw_payload = sn.get("payload")
                if isinstance(raw_payload, str):
                    try:
                        payload = json.loads(raw_payload)
                    except Exception:
                        payload = {}
                elif isinstance(raw_payload, dict):
                    payload = raw_payload
                else:
                    payload = {}
                form = payload.get("form") if isinstance(payload.get("form"), dict) else {}
                fac = faculty_map[em]
                for sec_key, cat_label, cat_metric in snap_section_map:
                    arr = form.get(sec_key)
                    if not isinstance(arr, list):
                        continue
                    for item in arr:
                        if not isinstance(item, dict):
                            continue
                        title = str(item.get("title") or item.get("book") or "").strip()
                        if is_null_like(title):
                            continue
                        amount = parse_safe_amount(item.get("amount")) if cat_metric == "project_count" else 0.0
                        records.append({
                            "email": em,
                            "faculty_email": em,
                            "school": fac["school"],
                            "department": fac["department"],
                            "designation": fac["designation"],
                            "category": cat_label,
                            "cat_metric": cat_metric,
                            "academic_year": yr or (eff_year or "Unspecified"),
                            "title": title,
                            "journal": str(item.get("journal") or "").strip(),
                            "issn": str(item.get("issn") or item.get("doi") or "").strip(),
                            "isbn": str(item.get("isbn") or "").strip(),
                            "file_no": str(item.get("fileNo") or item.get("file_no") or "").strip(),
                            "agency": str(item.get("agency") or item.get("publisher") or item.get("organization") or "").strip(),
                            "amount": amount,
                            "funding_amount": amount,
                        })

        # Co-Authored Entity Resolution: deduplicate co-authored entries within each bucket per category
        # so institutional/school/department charts never double-count the same joint paper or ₹ grant!
        from app.utils.deduplication import (
            get_book_dedupe_key,
            get_conference_dedupe_key,
            get_journal_dedupe_key,
            get_patent_dedupe_key,
            get_project_dedupe_key,
            group_records_by_key,
            load_verified_doi_map,
        )

        verified_dois = load_verified_doi_map(self.db)
        key_fn_by_cat = {
            "Journals": (get_journal_dedupe_key, "journal"),
            "Books": (get_book_dedupe_key, "book"),
            "Patents": (get_patent_dedupe_key, "patent"),
            "Projects": (get_project_dedupe_key, "project"),
            "Conferences": (get_conference_dedupe_key, "conference"),
        }

        raw_buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for rec in records:
            key = str(rec.get(spec.group_by) or "Unassigned").strip() or "Unassigned"
            raw_buckets[key].append(rec)

        buckets: Dict[str, List[Dict[str, Any]]] = {}
        for b_key, b_rows in raw_buckets.items():
            by_cat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for r in b_rows:
                by_cat[r["category"]].append(r)
            deduped_bucket: List[Dict[str, Any]] = []
            for cat_lbl, cat_rows in by_cat.items():
                if cat_lbl in key_fn_by_cat:
                    k_fn, c_name = key_fn_by_cat[cat_lbl]
                    grouped_cat, _ = group_records_by_key(
                        cat_rows, k_fn, c_name, verified_dois=verified_dois
                    )
                    for g in grouped_cat:
                        if cat_lbl == "Projects":
                            g["funding_amount"] = float(g.get("amount") or g.get("funding_amount") or 0.0)
                    deduped_bucket.extend(grouped_cat)
                else:
                    deduped_bucket.extend(cat_rows)
            buckets[b_key] = deduped_bucket

        def _metric_fn(items: List[Dict[str, Any]]) -> float:
            m = spec.metric
            if m == "total_outputs":
                return float(len(items))
            if m == "funding_total":
                return float(sum(_safe_float(r.get("funding_amount")) for r in items))
            return float(sum(1 for r in items if r.get("cat_metric") == m))

        m_meta = DATASET_CATALOG["research_outputs"]["metrics"][spec.metric]
        resolved_year = "Multi-Year" if spec.group_by == "academic_year" else (eff_year or "All Years")
        return self._finalize_series(
            buckets, _metric_fn, spec, m_meta["unit"], m_meta["label"], user, resolved_year
        )

    # ------------------------------------------------------------------
    # Saved Widgets CRUD
    # ------------------------------------------------------------------
    def _serialize_widget_row(
        self,
        row: dict,
        user: dict,
        include_data: bool = False,
        override_academic_year: Optional[str] = None,
    ) -> Dict[str, Any]:
        spec_dict = _parse_spec_json(row.get("spec"))
        item: Dict[str, Any] = {
            "id": str(row.get("id") or ""),
            "title": str(row.get("title") or ""),
            "description": str(row.get("description") or ""),
            "spec": spec_dict,
            "visibility": str(row.get("visibility") or "shared"),
            "layout_width": str(row.get("layout_width") or "half"),
            "sort_order": int(row.get("sort_order") or 0),
            "is_pinned": row.get("is_pinned") not in (False, 0, "0", "false"),
            "created_by": str(row.get("created_by") or ""),
            "created_by_role": str(row.get("created_by_role") or ""),
            "created_at": str(row.get("created_at") or ""),
            "updated_at": str(row.get("updated_at") or ""),
            "can_edit": self._can_edit_widget(row, user),
        }
        if include_data:
            try:
                validated = CustomChartSpec.model_validate(spec_dict)
                item["data"] = self.execute_spec(validated, user, override_academic_year=override_academic_year)
                item["data_error"] = None
            except HTTPException as exc:
                item["data"] = None
                item["data_error"] = exc.detail
            except Exception as exc:
                item["data"] = None
                item["data_error"] = str(exc)
        return item

    def list_widgets(
        self,
        user: dict,
        include_data: bool = True,
        override_academic_year: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        self._ensure_widgets_table()
        email = str(user.get("email") or "").strip().lower()
        scope = str(user.get("scope") or "all").lower()

        rows = self.db.execute(
            text(
                "SELECT * FROM custom_analytics_widgets "
                "WHERE visibility = 'shared' OR LOWER(created_by) = :email "
                "ORDER BY sort_order ASC, created_at ASC"
            ),
            {"email": email},
        ).mappings().all()

        result: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            spec_dict = _parse_spec_json(d.get("spec"))
            # Hide university-wide Non-Teaching shared widgets from scoped school/division viewers cleanly
            if scope != "all" and spec_dict.get("dataset") == "non_teaching_appraisals":
                continue
            result.append(
                self._serialize_widget_row(
                    d,
                    user,
                    include_data=include_data,
                    override_academic_year=override_academic_year,
                )
            )
        return result

    def create_widget(self, payload: CustomWidgetCreate, user: dict) -> Dict[str, Any]:
        self._ensure_widgets_table()
        role = str(user.get("appraisal_role") or user.get("role") or "").strip().lower()
        email = str(user.get("email") or "").strip()

        if payload.visibility == "shared" and role not in SHARED_WIDGET_ROLES:
            raise HTTPException(
                status_code=403,
                detail="Only HR, Admin, or Super Admin can publish shared dashboard widgets. Choose 'private' for personal charts.",
            )

        # Validate scope & preview execution before persisting
        preview_data = self.execute_spec(payload.spec, user)

        max_order = self.db.execute(
            text("SELECT COALESCE(MAX(sort_order), -1) FROM custom_analytics_widgets")
        ).scalar()
        next_order = int(max_order if max_order is not None else -1) + 1

        widget_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        spec_json = json.dumps(payload.spec.model_dump())

        self.db.execute(
            text(
                "INSERT INTO custom_analytics_widgets "
                "(id, title, description, spec, visibility, layout_width, sort_order, is_pinned, created_by, created_by_role, created_at, updated_at) "
                "VALUES (:id, :title, :description, :spec, :visibility, :layout_width, :sort_order, :is_pinned, :created_by, :created_by_role, :created_at, :updated_at)"
            ),
            {
                "id": widget_id,
                "title": payload.title,
                "description": payload.description or "",
                "spec": spec_json,
                "visibility": payload.visibility,
                "layout_width": payload.layout_width,
                "sort_order": next_order,
                "is_pinned": payload.is_pinned,
                "created_by": email,
                "created_by_role": role,
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

        row = self.db.execute(
            text("SELECT * FROM custom_analytics_widgets WHERE id = :id LIMIT 1"),
            {"id": widget_id},
        ).mappings().first()
        serialized = self._serialize_widget_row(dict(row), user, include_data=False)
        serialized["data"] = preview_data
        serialized["data_error"] = None
        return serialized

    def update_widget(self, widget_id: str, payload: CustomWidgetUpdate, user: dict) -> Dict[str, Any]:
        self._ensure_widgets_table()
        row = self.db.execute(
            text("SELECT * FROM custom_analytics_widgets WHERE id = :id LIMIT 1"),
            {"id": widget_id},
        ).mappings().first()
        if not row:
            raise HTTPException(status_code=404, detail="Custom widget not found.")

        existing = dict(row)
        if not self._can_edit_widget(existing, user):
            raise HTTPException(status_code=403, detail="You do not have permission to edit this widget.")

        role = str(user.get("appraisal_role") or user.get("role") or "").strip().lower()
        new_visibility = payload.visibility or existing["visibility"]
        if new_visibility == "shared" and role not in SHARED_WIDGET_ROLES:
            raise HTTPException(
                status_code=403,
                detail="Only HR, Admin, or Super Admin can set widget visibility to 'shared'.",
            )

        new_spec = payload.spec or CustomChartSpec.model_validate(_parse_spec_json(existing["spec"]))
        preview_data = self.execute_spec(new_spec, user)

        now = datetime.now(timezone.utc)
        self.db.execute(
            text(
                "UPDATE custom_analytics_widgets SET "
                "title = :title, description = :description, spec = :spec, "
                "visibility = :visibility, layout_width = :layout_width, "
                "is_pinned = :is_pinned, sort_order = :sort_order, updated_at = :updated_at "
                "WHERE id = :id"
            ),
            {
                "id": widget_id,
                "title": payload.title if payload.title is not None else existing["title"],
                "description": payload.description if payload.description is not None else (existing["description"] or ""),
                "spec": json.dumps(new_spec.model_dump()),
                "visibility": new_visibility,
                "layout_width": payload.layout_width if payload.layout_width is not None else existing["layout_width"],
                "is_pinned": payload.is_pinned if payload.is_pinned is not None else existing["is_pinned"],
                "sort_order": payload.sort_order if payload.sort_order is not None else existing["sort_order"],
                "updated_at": now,
            },
        )
        self.db.commit()

        updated = self.db.execute(
            text("SELECT * FROM custom_analytics_widgets WHERE id = :id LIMIT 1"),
            {"id": widget_id},
        ).mappings().first()
        serialized = self._serialize_widget_row(dict(updated), user, include_data=False)
        serialized["data"] = preview_data
        serialized["data_error"] = None
        return serialized

    def delete_widget(self, widget_id: str, user: dict) -> Dict[str, Any]:
        self._ensure_widgets_table()
        row = self.db.execute(
            text("SELECT * FROM custom_analytics_widgets WHERE id = :id LIMIT 1"),
            {"id": widget_id},
        ).mappings().first()
        if not row:
            raise HTTPException(status_code=404, detail="Custom widget not found.")
        if not self._can_edit_widget(dict(row), user):
            raise HTTPException(status_code=403, detail="You do not have permission to delete this widget.")

        self.db.execute(text("DELETE FROM custom_analytics_widgets WHERE id = :id"), {"id": widget_id})
        self.db.commit()
        return {"status": "deleted", "id": widget_id}

    def reorder_widgets(self, ordered_ids: List[str], user: dict) -> Dict[str, Any]:
        self._ensure_widgets_table()
        updated = 0
        now = datetime.now(timezone.utc)
        for idx, wid in enumerate(ordered_ids):
            row = self.db.execute(
                text("SELECT * FROM custom_analytics_widgets WHERE id = :id LIMIT 1"),
                {"id": wid},
            ).mappings().first()
            if not row:
                continue
            if not self._can_edit_widget(dict(row), user):
                continue
            self.db.execute(
                text("UPDATE custom_analytics_widgets SET sort_order = :ord, updated_at = :now WHERE id = :id"),
                {"ord": idx, "now": now, "id": wid},
            )
            updated += 1
        self.db.commit()
        return {"status": "reordered", "updated_count": updated}
