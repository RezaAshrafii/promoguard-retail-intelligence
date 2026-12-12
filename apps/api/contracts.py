"""HTTP boundary contracts for PromoGuard API v1."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from promoguard.experiments.revenue_details import FinancialAssumptions
from promoguard.insights.promotion_audit import ContributionAssumption
from promoguard.optimization import ManagerHurdlePolicy, OptimizationInput


class DatasetPathRequest(BaseModel):
    """Reference a path under the server's configured local-demo data root."""

    input_path: str = Field(min_length=1)


class PromotionListRequest(DatasetPathRequest):
    """Request a bounded list of detected promotion episodes."""

    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    store_id: str | None = None
    upc: str | None = None


class AuditRequest(DatasetPathRequest):
    """Audit an explicit event or auto-select the first eligible one."""

    store_id: str | None = None
    upc: str | None = None
    start_date: date | None = None
    contribution_assumption: ContributionAssumption | None = None

    @model_validator(mode="after")
    def require_complete_event_key(self) -> AuditRequest:
        values = [self.store_id, self.upc, self.start_date]
        if any(value is not None for value in values) and not all(
            value is not None for value in values
        ):
            raise ValueError("store_id, upc, and start_date must be supplied together")
        return self


class PanelQualityResponse(BaseModel):
    """Stable application quality-report schema."""

    dataset: str
    grain: str
    rows: int
    columns: list[str]
    missing_required_columns: list[str]
    duplicate_column_names: list[str]
    max_rows: int
    oversized_row_count: bool
    empty: bool
    date_parse_errors: int | None
    off_cadence_rows: int | None
    missing_week_count: int | None
    missing_store_id_rows: int | None
    missing_upc_rows: int | None
    duplicate_grain_rows: int | None
    negative_units_rows: int | None
    missing_units_rows: int | None
    non_finite_units_rows: int | None = None
    invalid_inventory_rows: int | None = None
    missing_inventory_rows: int | None = None
    invalid_promotion_rows: int | None
    promotion_rows: int | None
    series: int | None
    date_min: str | None
    date_max: str | None
    warnings: list[str]
    valid: bool


class PromotionEpisodeResponse(BaseModel):
    audit_id: str
    event_key: str
    store_id: str
    upc: str
    start_date: date
    end_date: date
    duration_weeks: int
    has_pre_promotion_history: bool
    is_representative: bool


class PromotionListResponse(BaseModel):
    count: int
    returned: int
    offset: int
    limit: int
    has_more: bool
    representative_event_key: str | None
    representative_event: PromotionEpisodeResponse | None
    events: list[PromotionEpisodeResponse]


class ErrorResponse(BaseModel):
    detail: str | dict[str, Any]


class DatasetResponse(BaseModel):
    dataset_id: str
    filename: str
    size_bytes: int
    sha256: str
    quality: PanelQualityResponse
    status: str


class DatasetImportRequest(BaseModel):
    input_path: str = Field(min_length=1)


class ReportCreateRequest(BaseModel):
    dataset_id: str = Field(min_length=8)
    store_id: str | None = None
    upc: str | None = None
    start_date: date | None = None

    @model_validator(mode="after")
    def require_complete_event_key(self) -> ReportCreateRequest:
        values = [self.store_id, self.upc, self.start_date]
        if any(value is not None for value in values) and not all(
            value is not None for value in values
        ):
            raise ValueError("store_id, upc, and start_date must be supplied together")
        return self


class HillstromReportCreateRequest(BaseModel):
    """Start evaluation of the local, public Hillstrom randomized benchmark."""

    primary_outcome: Literal["spend", "conversion", "visit"] = "spend"
    minimum_effect_per_person: float | None = None
    financial_assumptions: FinancialAssumptions | None = None


class ManagerScenarioComparisonRequest(BaseModel):
    """Synchronous, bounded scenario comparison with a manager-set hurdle."""

    model_config = {"extra": "forbid"}

    optimization: OptimizationInput
    policy: ManagerHurdlePolicy

    @model_validator(mode="after")
    def validate_api_scope(self) -> ManagerScenarioComparisonRequest:
        if len(self.optimization.scenarios) > 100:
            raise ValueError("API accepts at most 100 scenarios per comparison")
        return self


class ReportResponse(BaseModel):
    report_id: str
    dataset_id: str
    selected_event: dict[str, object] | None = None
    analysis_type: str | None = None
    configuration: dict[str, object] | None = None
    cache_hit: bool | None = None
    status: str
    progress: int = Field(ge=0, le=100)
    result: dict[str, object] | None = None
    error: str | None = None
    created_at: str | None = None


class ReportListItemResponse(BaseModel):
    """Minimum report-history data needed by the local dashboard."""

    report_id: str
    analysis_type: str | None = None
    status: str
    created_at: str | None = None


class ReportListResponse(BaseModel):
    reports: list[ReportListItemResponse]
