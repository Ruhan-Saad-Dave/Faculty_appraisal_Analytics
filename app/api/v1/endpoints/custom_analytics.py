import json
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_analytics_role
from app.core.llm_client import (
    LlmUnavailableError,
    UNAVAILABLE_USER_MESSAGE,
    generate_structured_json_sync,
    get_llm_status,
)
from app.database import get_db
from app.repositories.custom_analytics_repository import CustomAnalyticsRepository
from app.schemas.custom_analytics import (
    DATASET_CATALOG,
    AiChartDraftOutput,
    AiChartPromptRequest,
    CustomChartExportRequest,
    CustomChartSpec,
    CustomWidgetCreate,
    CustomWidgetReorderRequest,
    CustomWidgetUpdate,
)
from app.utils.export_utils import rows_to_csv

router = APIRouter(prefix="/api/v1/analytics/custom", tags=["Custom Analytics Dashboard"])


def _safe_csv_cell(value: object) -> object:
    """Neutralize spreadsheet formula injection (=, +, -, @) in exported CSV cells."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@router.get("/metadata")
def get_custom_analytics_metadata(
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Return allowed datasets, dimensions, metrics, chart types, scoped filter options & starter templates."""
    repo = CustomAnalyticsRepository(db)
    return repo.get_metadata(user)


@router.post("/preview")
def preview_custom_chart(
    spec: CustomChartSpec,
    academic_year: Optional[str] = Query(None, description="Optional global academic year override"),
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Execute a validated declarative chart spec in real time without saving."""
    repo = CustomAnalyticsRepository(db)
    return repo.execute_spec(spec, user, override_academic_year=academic_year)


@router.get("/widgets")
def list_custom_widgets(
    include_data: bool = Query(True),
    academic_year: Optional[str] = Query(None, description="Optional global academic year override"),
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Return all shared + personal custom widgets visible to the authenticated user (strictly scoped)."""
    repo = CustomAnalyticsRepository(db)
    widgets = repo.list_widgets(
        user,
        include_data=include_data,
        override_academic_year=academic_year,
    )
    return {
        "widgets": widgets,
        "count": len(widgets),
        "access_scope": {
            "scope": str(user.get("scope") or "all").lower(),
            "scope_label": str(user.get("scope_label") or "All University"),
        },
    }


@router.post("/widgets")
def create_custom_widget(
    payload: CustomWidgetCreate,
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Save a new custom graph widget to the dashboard."""
    repo = CustomAnalyticsRepository(db)
    return repo.create_widget(payload, user)


@router.put("/widgets/reorder")
def reorder_custom_widgets(
    payload: CustomWidgetReorderRequest,
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Persist custom dashboard widget display order."""
    repo = CustomAnalyticsRepository(db)
    return repo.reorder_widgets(payload.ordered_ids, user)


@router.put("/widgets/{widget_id}")
def update_custom_widget(
    widget_id: str,
    payload: CustomWidgetUpdate,
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Update a saved custom graph widget (creator or Admin/Super Admin only)."""
    repo = CustomAnalyticsRepository(db)
    return repo.update_widget(widget_id, payload, user)


@router.delete("/widgets/{widget_id}")
def delete_custom_widget(
    widget_id: str,
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Delete a saved custom graph widget (creator or Admin/Super Admin only)."""
    repo = CustomAnalyticsRepository(db)
    return repo.delete_widget(widget_id, user)


@router.post("/export-csv")
def export_custom_chart_csv(
    payload: CustomChartExportRequest,
    academic_year: Optional[str] = Query(None),
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """Export any custom chart's aggregated series to CSV (formula-injection protected & scoped)."""
    repo = CustomAnalyticsRepository(db)
    result = repo.execute_spec(payload.spec, user, override_academic_year=academic_year)

    metric_col = result.get("metric_label") or payload.spec.metric
    csv_rows = [
        {
            payload.spec.group_by: _safe_csv_cell(row["label"]),
            metric_col: row["value"],
            "records": row["count"],
            "unit": result.get("unit") or "count",
            "academic_year": result.get("academic_year") or "",
        }
        for row in (result.get("series") or [])
    ]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", payload.title or "custom_chart").strip("_") or "custom_chart"
    return Response(
        content=rows_to_csv(csv_rows),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=PBAS_{slug[:60]}.csv"},
    )


AI_CHART_SYSTEM_PROMPT = """You are an analytics query planner for PBAS (Performance Based Appraisal System).
Convert the user's natural-language chart request into a strictly validated JSON chart specification.
You NEVER write SQL and NEVER invent datasets, dimensions, or metrics outside the provided metadata catalog.

Return ONLY a single valid JSON object matching this exact schema:
{
  "title": "Clear chart title",
  "description": "1-sentence description",
  "layout_width": "half" or "full",
  "spec": {
    "dataset": "<one of the allowed dataset keys>",
    "chart_type": "bar" | "horizontal_bar" | "donut" | "line" | "kpi" | "table",
    "group_by": "<allowed dimension key for that dataset>",
    "metric": "<allowed metric key for that dataset>",
    "filters": {
      "academic_year": null or "2026-2027",
      "school": null or "<valid school code>",
      "department": null,
      "form_family": null,
      "band": null,
      "status": null
    },
    "sort_by": "value_desc" | "value_asc" | "label_asc" | "label_desc",
    "limit": 12
  }
}
"""


def _heuristic_chart_from_prompt(prompt: str, metadata: dict) -> dict:
    """Deterministic prompt-to-spec parser used when the local LLM VM is on standby."""
    p = prompt.lower()

    # 1. Detect dataset
    if any(k in p for k in ("non-teaching", "non teaching", "nonteaching", "registrar", "staff")):
        dataset = "non_teaching_appraisals"
    elif any(k in p for k in ("research", "publication", "journal", "patent", "book", "project", "funding", "grant", "conference", "award")):
        dataset = "research_outputs"
    elif any(k in p for k in ("dynamic form", "custom form", "proof", "entries", "sobb custom")):
        dataset = "dynamic_forms"
    else:
        dataset = "teaching_appraisals"

    # 2. Detect chart type
    if any(k in p for k in ("trend", "line", "year-over-year", "yoy", "multi-year", "over time", "progression")):
        chart_type = "line"
    elif any(k in p for k in ("donut", "pie", "share", "proportion", "split", "distribution")):
        chart_type = "donut"
    elif any(k in p for k in ("horizontal", "ranking", "rank", "leaderboard")):
        chart_type = "horizontal_bar"
    elif any(k in p for k in ("table", "tabular", "list")):
        chart_type = "table"
    elif any(k in p for k in ("kpi", "headline", "highlight", "single number")):
        chart_type = "kpi"
    else:
        chart_type = "bar"

    # 3. Detect group_by dimension (clamped to dataset's allowed dimensions)
    allowed_dims = list(DATASET_CATALOG[dataset]["dimensions"].keys())
    if any(k in p for k in ("year", "yoy", "trend", "multi-year", "over time")) and "academic_year" in allowed_dims:
        group_by = "academic_year"
    elif any(k in p for k in ("category", "type of research", "output type")) and "category" in allowed_dims:
        group_by = "category"
    elif any(k in p for k in ("department", "dept")) and "department" in allowed_dims:
        group_by = "department"
    elif any(k in p for k in ("designation", "professor", "rank")) and "designation" in allowed_dims:
        group_by = "designation"
    elif any(k in p for k in ("band", "outstanding", "exceeds", "performance tier")) and "band" in allowed_dims:
        group_by = "band"
    elif any(k in p for k in ("built-in", "builtin", "vs dynamic", "form type")) and "form_type" in allowed_dims:
        group_by = "form_type"
    elif any(k in p for k in ("form", "rubric")) and "form_label" in allowed_dims:
        group_by = "form_label"
    elif any(k in p for k in ("status", "pending", "approved", "stage")) and "status" in allowed_dims:
        group_by = "status"
    elif "school" in allowed_dims:
        group_by = "school"
    else:
        group_by = allowed_dims[0]

    # 4. Detect metric (clamped to dataset's allowed metrics)
    allowed_metrics = list(DATASET_CATALOG[dataset]["metrics"].keys())
    if dataset == "research_outputs":
        if any(k in p for k in ("fund", "grant", "inr", "money", "amount")):
            metric = "funding_total"
        elif "patent" in p:
            metric = "patent_count"
        elif "journal" in p or "paper" in p:
            metric = "journal_count"
        elif "book" in p:
            metric = "book_count"
        elif "project" in p:
            metric = "project_count"
        elif "conference" in p:
            metric = "conference_count"
        elif "award" in p:
            metric = "award_count"
        else:
            metric = "total_outputs"
    else:
        if any(k in p for k in ("completion", "submission rate", "submitted %")) and "completion_rate" in allowed_metrics:
            metric = "completion_rate"
        elif any(k in p for k in ("final %", "final pct", "percentage", "avg score", "average score", "performance", "score")) and "avg_final_pct" in allowed_metrics:
            metric = "avg_final_pct"
        elif any(k in p for k in ("final score", "score")) and "avg_final_score" in allowed_metrics:
            metric = "avg_final_score"
        elif any(k in p for k in ("self score", "self-score")) and "avg_self_score" in allowed_metrics:
            metric = "avg_self_score"
        elif any(k in p for k in ("variance", "discrepancy", "alert")) and "variance_count" in allowed_metrics:
            metric = "variance_count"
        elif any(k in p for k in ("pending", "wait", "sla", "days")) and "avg_days_pending" in allowed_metrics:
            metric = "avg_days_pending"
        elif any(k in p for k in ("proof", "upload", "document")) and "proof_count" in allowed_metrics:
            metric = "proof_count"
        elif any(k in p for k in ("entr", "rows")) and "total_entries" in allowed_metrics:
            metric = "total_entries"
        elif any(k in p for k in ("finalized", "approved")) and "finalized_count" in allowed_metrics:
            metric = "finalized_count"
        elif any(k in p for k in ("submitted",)) and "submitted_count" in allowed_metrics:
            metric = "submitted_count"
        else:
            metric = "count" if "count" in allowed_metrics else allowed_metrics[0]

    # 5. Detect explicit academic year & school mention in prompt (validated against scope later!)
    filters: dict = {}
    yr_match = re.search(r"\b(20\d{2}\s*[-/]\s*20\d{2})\b", prompt)
    if yr_match and group_by != "academic_year":
        filters["academic_year"] = re.sub(r"\s*[-/]\s*", "-", yr_match.group(1))

    # Detect explicit school code mentions (including out-of-scope codes so scope enforcement catches IDOR!)
    known_school_codes = ["SoCSEA", "SoBB", "SoCE", "SoEMR", "SoCM", "SoMCS", "SoD", "SoAA", "SoHSS", "CISR"]
    for opt_sc in (metadata.get("filter_options") or {}).get("schools") or []:
        if opt_sc not in known_school_codes:
            known_school_codes.append(opt_sc)
    for sc in known_school_codes:
        if re.search(rf"\b{re.escape(sc)}\b", prompt, re.IGNORECASE):
            filters["school"] = sc
            break

    sort_by = "label_asc" if group_by == "academic_year" else "value_desc"
    m_label = DATASET_CATALOG[dataset]["metrics"][metric]["label"]
    d_label = DATASET_CATALOG[dataset]["dimensions"][group_by]
    title = f"{m_label} by {d_label}"
    if filters.get("school"):
        title = f"{title} ({filters['school']})"
    if filters.get("academic_year"):
        title = f"{title} · {filters['academic_year']}"

    return {
        "title": title[:160],
        "description": f"Generated from prompt: \"{prompt[:200]}\"",
        "layout_width": "full" if chart_type == "line" else "half",
        "spec": {
            "dataset": dataset,
            "chart_type": chart_type,
            "group_by": group_by,
            "metric": metric,
            "filters": filters,
            "sort_by": sort_by,
            "limit": 12,
        },
    }


@router.get("/llm-status")
def get_custom_analytics_llm_status(
    probe: bool = Query(True, description="Actively check Local LLM VM reachability (cached 30s)"),
    force: bool = Query(False, description="Bypass cache and probe immediately"),
    _: dict = Depends(require_analytics_role),
):
    """Return secret-free Local LLM VM availability & reachability status for Custom Analytics."""
    return get_llm_status(probe=probe, force=force)


@router.post("/ai-draft-chart")
def ai_draft_custom_chart(
    payload: AiChartPromptRequest,
    user: dict = Depends(require_analytics_role),
    db: Session = Depends(get_db),
):
    """
    Convert a natural-language analytics prompt into a strictly validated CustomChartSpec
    and immediately execute a live scoped preview.
    Security guarantee: ZERO faculty PII is sent to the LLM — only schema metadata & prompt.
    Safety gate: returns HTTP 503 when the Local LLM service is offline or unavailable.
    """
    llm_status = get_llm_status(probe=True)
    if not llm_status.get("available"):
        raise HTTPException(
            status_code=503,
            detail=llm_status.get("reason") or UNAVAILABLE_USER_MESSAGE,
        )

    repo = CustomAnalyticsRepository(db)
    metadata = repo.get_metadata(user)

    # Schema-only prompt context (zero PII!)
    schema_context = {
        "datasets": metadata["datasets"],
        "chart_types": [c["key"] for c in metadata["chart_types"]],
        "available_academic_years": metadata["filter_options"]["academic_years"],
        "allowed_schools": metadata["filter_options"]["schools"],
    }
    user_prompt = (
        f"Allowed Metadata Schema:\n{json.dumps(schema_context)}\n\n"
        f"User Chart Request:\n{payload.prompt}"
    )

    try:
        draft, source_mode, warnings = generate_structured_json_sync(
            system_prompt=AI_CHART_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            schema_cls=AiChartDraftOutput,
            fallback_builder=lambda: _heuristic_chart_from_prompt(payload.prompt, metadata),
        )
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc) or UNAVAILABLE_USER_MESSAGE) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Execute strictly inside the caller's confidentiality scope (raises 403 on cross-school/Non-Teaching attempts!)
    preview = repo.execute_spec(draft.spec, user)

    return {
        "title": draft.title,
        "description": draft.description,
        "layout_width": draft.layout_width,
        "spec": draft.spec.model_dump(),
        "preview": preview,
        "source_mode": source_mode,
        "warnings": warnings,
    }
