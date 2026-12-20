from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

DatasetType = Literal[
    "teaching_appraisals",
    "dynamic_forms",
    "non_teaching_appraisals",
    "research_outputs",
]

ChartType = Literal[
    "bar",
    "horizontal_bar",
    "donut",
    "line",
    "kpi",
    "table",
]

SortByType = Literal[
    "value_desc",
    "value_asc",
    "label_asc",
    "label_desc",
]

VisibilityType = Literal["shared", "private"]
LayoutWidthType = Literal["half", "full"]

# Strictly whitelisted dimensions & metrics per dataset (zero raw SQL!)
DATASET_CATALOG: Dict[str, dict] = {
    "teaching_appraisals": {
        "label": "Teaching Faculty Appraisals",
        "description": "All teaching faculty across Built-in (Standard/Creative) and Dynamic Forms with reviewer scores & bands.",
        "requires_all_scope": False,
        "dimensions": {
            "school": "School",
            "department": "Department",
            "designation": "Designation",
            "form_label": "Assigned Form",
            "form_type": "Form Type (Built-in vs Dynamic)",
            "band": "Performance Band",
            "status": "Appraisal Status",
            "academic_year": "Academic Year (Trend)",
        },
        "metrics": {
            "count": {"label": "Total Faculty", "unit": "count"},
            "submitted_count": {"label": "Submitted Forms", "unit": "count"},
            "finalized_count": {"label": "Finalized (VC Approved)", "unit": "count"},
            "completion_rate": {"label": "Completion Rate (%)", "unit": "%"},
            "avg_self_score": {"label": "Avg Self Score", "unit": "score"},
            "avg_final_score": {"label": "Avg Final Score", "unit": "score"},
            "avg_final_pct": {"label": "Avg Final Percentage (%)", "unit": "%"},
            "variance_count": {"label": "Variance Alerts (>15%)", "unit": "count"},
            "avg_days_pending": {"label": "Avg Days Pending", "unit": "days"},
        },
    },
    "dynamic_forms": {
        "label": "Dynamic Form Appraisals",
        "description": "Custom admin-configured appraisal forms with section entries, proof uploads, and dynamic max-marks scoring.",
        "requires_all_scope": False,
        "dimensions": {
            "form_label": "Dynamic Form",
            "school": "School",
            "department": "Department",
            "status": "Appraisal Status",
            "band": "Performance Band",
            "academic_year": "Academic Year (Trend)",
        },
        "metrics": {
            "count": {"label": "Assigned Faculty", "unit": "count"},
            "submitted_count": {"label": "Submitted Forms", "unit": "count"},
            "completion_rate": {"label": "Completion Rate (%)", "unit": "%"},
            "avg_self_score": {"label": "Avg Self Score", "unit": "score"},
            "avg_final_pct": {"label": "Avg Final Percentage (%)", "unit": "%"},
            "total_entries": {"label": "Total Section Entries", "unit": "count"},
            "proof_count": {"label": "Uploaded Proofs", "unit": "count"},
        },
    },
    "non_teaching_appraisals": {
        "label": "Non-Teaching Staff Appraisals",
        "description": "Non-teaching staff across RO -> Registrar -> VC workflow (requires university-wide scope).",
        "requires_all_scope": True,
        "dimensions": {
            "department": "Department",
            "designation": "Designation",
            "status": "Appraisal Status",
            "academic_year": "Academic Year (Trend)",
        },
        "metrics": {
            "count": {"label": "Total Staff", "unit": "count"},
            "submitted_count": {"label": "Submitted Forms", "unit": "count"},
            "finalized_count": {"label": "Finalized (VC Approved)", "unit": "count"},
            "completion_rate": {"label": "Completion Rate (%)", "unit": "%"},
            "avg_self_score": {"label": "Avg Self Score", "unit": "score"},
            "avg_final_score": {"label": "Avg Final Score", "unit": "score"},
            "avg_days_pending": {"label": "Avg Days Pending", "unit": "days"},
        },
    },
    "research_outputs": {
        "label": "Research Outputs & Funding",
        "description": "Journal publications, books, patents, funded projects, conferences, and awards.",
        "requires_all_scope": False,
        "dimensions": {
            "category": "Research Category",
            "school": "School",
            "department": "Department",
            "designation": "Designation",
            "academic_year": "Academic Year (Trend)",
        },
        "metrics": {
            "total_outputs": {"label": "Total Research Outputs", "unit": "count"},
            "journal_count": {"label": "Journal Publications", "unit": "count"},
            "book_count": {"label": "Book Publications", "unit": "count"},
            "patent_count": {"label": "Patents & IPR", "unit": "count"},
            "project_count": {"label": "Research Projects", "unit": "count"},
            "conference_count": {"label": "Conferences", "unit": "count"},
            "award_count": {"label": "Awards & Honors", "unit": "count"},
            "funding_total": {"label": "Total Sanctioned Funding (INR)", "unit": "currency"},
        },
    },
}


class CustomChartFilters(BaseModel):
    academic_year: Optional[str] = Field(default=None, max_length=32)
    school: Optional[str] = Field(default=None, max_length=80)
    department: Optional[str] = Field(default=None, max_length=120)
    form_family: Optional[str] = Field(default=None, max_length=80)
    band: Optional[str] = Field(default=None, max_length=60)
    status: Optional[str] = Field(default=None, max_length=80)

    @field_validator("*", mode="before")
    @classmethod
    def _clean_opt_str(cls, v):
        if v is None:
            return None
        s = str(v).strip()
        if not s or s.lower() in ("all", "none", "null"):
            return None
        return s


class CustomChartSpec(BaseModel):
    dataset: DatasetType
    chart_type: ChartType = "bar"
    group_by: str = Field(..., min_length=1, max_length=40)
    metric: str = Field(..., min_length=1, max_length=40)
    filters: CustomChartFilters = Field(default_factory=CustomChartFilters)
    sort_by: SortByType = "value_desc"
    limit: int = Field(default=12, ge=1, le=50)

    @model_validator(mode="after")
    def _validate_against_catalog(self):
        cfg = DATASET_CATALOG.get(self.dataset)
        if not cfg:
            raise ValueError(f"Unsupported dataset: {self.dataset}")
        if self.group_by not in cfg["dimensions"]:
            allowed = ", ".join(cfg["dimensions"].keys())
            raise ValueError(
                f"Dimension '{self.group_by}' is not allowed for dataset '{self.dataset}'. Allowed: {allowed}"
            )
        if self.metric not in cfg["metrics"]:
            allowed = ", ".join(cfg["metrics"].keys())
            raise ValueError(
                f"Metric '{self.metric}' is not allowed for dataset '{self.dataset}'. Allowed: {allowed}"
            )
        return self


class CustomWidgetCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=160)
    description: Optional[str] = Field(default="", max_length=400)
    spec: CustomChartSpec
    visibility: VisibilityType = "shared"
    layout_width: LayoutWidthType = "half"
    is_pinned: bool = True

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        clean = " ".join((v or "").split()).strip()
        if len(clean) < 2:
            raise ValueError("Title must be at least 2 characters.")
        return clean

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, v: Optional[str]) -> str:
        return " ".join((v or "").split()).strip()


class CustomWidgetUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=160)
    description: Optional[str] = Field(default=None, max_length=400)
    spec: Optional[CustomChartSpec] = None
    visibility: Optional[VisibilityType] = None
    layout_width: Optional[LayoutWidthType] = None
    is_pinned: Optional[bool] = None
    sort_order: Optional[int] = Field(default=None, ge=0, le=10000)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        clean = " ".join(v.split()).strip()
        if len(clean) < 2:
            raise ValueError("Title must be at least 2 characters.")
        return clean

    @field_validator("description")
    @classmethod
    def _clean_desc(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return " ".join(v.split()).strip()


class CustomWidgetReorderRequest(BaseModel):
    ordered_ids: List[str] = Field(..., min_length=1, max_length=200)


class CustomChartExportRequest(BaseModel):
    title: str = Field(default="Custom_Analytics_Chart", max_length=160)
    spec: CustomChartSpec


class AiConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1200)


class AiChartPromptRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=1200)
    conversation_history: List[AiConversationTurn] = Field(default_factory=list, max_length=10)
    current_draft: Optional[dict] = None
    session_id: Optional[str] = Field(default=None, max_length=64)
    force_generate: bool = False

    @field_validator("prompt")
    @classmethod
    def _clean_prompt(cls, v: str) -> str:
        clean = " ".join((v or "").split()).strip()
        if len(clean) < 2:
            raise ValueError("Please enter a prompt of at least 2 characters.")
        return clean


class AiChartOverview(BaseModel):
    headline: str = Field(default="Proposed Analytics Chart", max_length=160)
    summary: str = Field(default="", max_length=400)
    highlights: List[str] = Field(default_factory=list, max_length=6)


class AiChartDraftOutput(BaseModel):
    title: str = Field(..., min_length=2, max_length=160)
    description: str = Field(default="", max_length=400)
    layout_width: LayoutWidthType = "half"
    spec: CustomChartSpec


class AiChartCopilotOutput(BaseModel):
    status: Literal["needs_clarification", "ready", "out_of_domain"] = "ready"
    assistant_message: str = Field(default="", max_length=1000)
    clarifying_questions: List[str] = Field(default_factory=list, max_length=4)
    overview: Optional[AiChartOverview] = None
    title: Optional[str] = Field(default=None, max_length=160)
    description: str = Field(default="", max_length=400)
    layout_width: LayoutWidthType = "half"
    spec: Optional[CustomChartSpec] = None

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_or_shorthand(cls, data):
        if not isinstance(data, dict):
            return data
        if data.get("out_of_domain") is True:
            return {
                "status": "out_of_domain",
                "assistant_message": str(
                    data.get("refusal_reason")
                    or data.get("assistant_message")
                    or "I can only help design, clarify, and build PBAS analytics charts and dashboards."
                ),
                "clarifying_questions": [],
                "overview": None,
                "spec": None,
            }
        # Support nested `draft` wrapper if a model emits it
        if isinstance(data.get("draft"), dict) and "spec" not in data:
            nested = data["draft"]
            merged = dict(data)
            merged.setdefault("title", nested.get("title"))
            merged.setdefault("description", nested.get("description", ""))
            merged.setdefault("layout_width", nested.get("layout_width", "half"))
            merged["spec"] = nested.get("spec")
            return merged
        return data

    @model_validator(mode="after")
    def _validate_consistency(self):
        if self.status == "ready" and self.spec is None:
            raise ValueError("status='ready' requires a valid 'spec' object.")
        if self.status == "out_of_domain":
            self.spec = None
            self.clarifying_questions = []
            if not self.assistant_message.strip():
                self.assistant_message = "I can only help design, clarify, and build PBAS analytics charts and dashboards."
        if self.spec is not None:
            if not (self.title or "").strip():
                self.title = f"{self.spec.metric.replace('_', ' ').title()} by {self.spec.group_by.replace('_', ' ').title()}"
            if self.overview is None:
                self.overview = AiChartOverview(
                    headline=self.title,
                    summary=self.description or f"{self.spec.chart_type.replace('_', ' ').title()} chart from {self.spec.dataset.replace('_', ' ')}.",
                    highlights=[
                        f"Dataset: {self.spec.dataset}",
                        f"Visual: {self.spec.chart_type}",
                        f"Grouped by: {self.spec.group_by}",
                        f"Metric: {self.spec.metric}",
                    ],
                )
        if not self.assistant_message.strip():
            if self.status == "needs_clarification":
                self.assistant_message = "Here is a short overview of the chart I suggest. Answer any of the questions below to refine it before pinning."
            else:
                self.assistant_message = "Here is your live chart preview. You can keep refining it in this chat or pin it to your dashboard."
        return self

