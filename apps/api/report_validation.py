"""Strict validation for persisted retail reports and deterministic report-cache envelopes."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from apps.api.contracts import PanelQualityResponse
from promoguard.insights.decision_support import (
    ManagerDecisionSupport,
    build_manager_decision_support,
)
from promoguard.insights.promotion_audit import PromotionAuditResult
from promoguard.insights.warning_presentation import (
    WarningPresentation,
    build_warning_presentations,
)

_FLOAT_TOLERANCE = 1e-9


class TrendPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    week_end_date: date
    units: FiniteFloat = Field(ge=0)
    promotion_flag: Literal[0, 1]


class RetailReportResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    quality: PanelQualityResponse
    audit: PromotionAuditResult
    decision_support: ManagerDecisionSupport
    warning_presentations: list[WarningPresentation]
    trend: list[TrendPoint]
    dataset_name: str = Field(min_length=1)
    source_notes: list[str]
    source_provenance: dict[str, Any] | None = None

    @model_validator(mode="after")
    def verify_internal_consistency(self) -> RetailReportResult:
        if not self.quality.valid:
            raise ValueError("A persisted retail report must reference a valid dataset.")
        dates = [point.week_end_date for point in self.trend]
        if dates != sorted(set(dates)):
            raise ValueError("Report trend dates must be unique and strictly increasing.")

        audit = self.audit
        baseline = audit.baseline_units
        difference = audit.estimated_units_difference_vs_baseline
        expected = (
            audit.observed_units - baseline.point,
            audit.observed_units - baseline.upper,
            audit.observed_units - baseline.lower,
        )
        observed = (difference.point, difference.lower, difference.upper)
        if any(
            not math.isclose(actual, wanted, rel_tol=_FLOAT_TOLERANCE, abs_tol=_FLOAT_TOLERANCE)
            for actual, wanted in zip(observed, expected, strict=True)
        ):
            raise ValueError("Reported difference and interval do not match the observed and baseline values.")

        expected_decision = build_manager_decision_support(audit)
        if self.decision_support != expected_decision:
            raise ValueError("Manager decision is inconsistent with the typed audit result.")

        inventory_present = "inventory_on_hand" in self.quality.columns
        expected_warnings = build_warning_presentations(
            audit.warnings,
            inventory_column_present=inventory_present,
            policy=audit.policy,
        )
        if self.warning_presentations != expected_warnings:
            raise ValueError("Manager warning presentation is inconsistent with audit warnings.")
        return self


def validate_retail_report_result(
    payload: dict[str, Any],
    *,
    expected_event: dict[str, object] | None = None,
    expected_dataset_name: str | None = None,
) -> RetailReportResult:
    """Validate schema, values, decision and caller-selected event before save or cache reuse."""
    result = RetailReportResult.model_validate(payload)
    if expected_dataset_name is not None and result.dataset_name != expected_dataset_name:
        raise ValueError("Report dataset identity does not match the requested dataset.")
    if expected_event:
        audit = result.audit
        start_date = expected_event.get("start_date")
        if isinstance(start_date, datetime):
            start_date = start_date.date().isoformat()
        elif isinstance(start_date, date):
            start_date = start_date.isoformat()
        if (
            audit.store_id != str(expected_event.get("store_id"))
            or audit.upc != str(expected_event.get("upc"))
            or audit.start_date.isoformat() != str(start_date)
        ):
            raise ValueError("Report audit identity does not match the selected promotion event.")
    return result
