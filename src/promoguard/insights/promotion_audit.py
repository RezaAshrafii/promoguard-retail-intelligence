"""Deterministic observational promotion audit; this module makes no causal claim."""

from __future__ import annotations

import json
from datetime import date
from enum import StrEnum
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator, model_validator

from promoguard.data.grain import normalize_required_identifiers
from promoguard.data.panel import (
    normalize_panel_columns,
    parse_inventory_values,
    parse_weekly_calendar_dates,
    weekly_calendar_diagnostics,
)

GROUP_COLUMNS = ["store_id", "upc"]
REQUIRED_COLUMNS = ["week_end_date", "store_id", "upc", "units", "promotion_flag"]


class AuditRecommendation(StrEnum):
    """Non-rollout screening action returned by the observational audit."""

    CANDIDATE_FOR_CONTROLLED_TEST = "candidate_for_controlled_test"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"
    DEPRIORITIZE_AND_INVESTIGATE = "deprioritize_and_investigate"


class WarningSeverity(StrEnum):
    """Severity attached to one audit diagnostic."""

    INFO = "info"
    WARNING = "warning"
    BLOCKING = "blocking"


class AuditPolicy(BaseModel):
    """Versioned screening thresholds; these are not learned causal decision rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    policy_id: Literal["promoguard-observational-screening"] = (
        "promoguard-observational-screening"
    )
    version: Literal["1.0.0", "1.1.0"] = "1.1.0"
    representative_min_history_weeks: int = Field(default=52, ge=1, le=260)
    audit_min_history_weeks: int = Field(default=26, ge=1, le=260)
    pre_window_weeks: int = Field(default=4, ge=1, le=52)
    post_window_weeks: int = Field(default=4, ge=1, le=52)
    reference_window_weeks: int = Field(default=12, ge=1, le=104)
    severe_shift_lower_ratio: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    severe_shift_upper_ratio: float = Field(default=1.5, gt=0, allow_inf_nan=False)
    forward_buy_ratio_threshold: float = Field(default=0.8, gt=0, allow_inf_nan=False)
    cannibalization_ratio_threshold: float = Field(default=0.8, gt=0, lt=1, allow_inf_nan=False)
    max_cannibalization_candidates: int = Field(default=3, ge=1, le=10)

    @model_validator(mode="after")
    def validate_shift_bounds(self) -> AuditPolicy:
        if self.severe_shift_lower_ratio >= self.severe_shift_upper_ratio:
            raise ValueError("severe shift lower ratio must be below the upper ratio")
        return self

    @property
    def cross_sku_diagnostics_enabled(self) -> bool:
        """Keep v1.0.0 artifacts reproducible while enabling v1.1.0 screening."""
        return self.version == "1.1.0"


DEFAULT_AUDIT_POLICY = AuditPolicy()


class AuditWarning(BaseModel):
    """Machine-readable warning with a plain-language explanation."""

    code: str
    severity: WarningSeverity
    message: str


class EstimateInterval(BaseModel):
    """Point estimate and empirical screening range in units."""

    point: FiniteFloat
    lower: FiniteFloat
    upper: FiniteFloat

    @model_validator(mode="after")
    def validate_bound_order(self) -> EstimateInterval:
        if not self.lower <= self.point <= self.upper:
            raise ValueError("estimate interval must satisfy lower <= point <= upper")
        return self


class WindowSummary(BaseModel):
    """Observed summary for one pre/during/post event window."""

    requested_weeks: int
    observed_weeks: int
    total_units: FiniteFloat
    mean_units: FiniteFloat | None
    promotion_weeks: int


class SubstitutionCandidate(BaseModel):
    """A descriptive same-store category neighbor, never a causal substitution finding."""

    upc: str
    description: str | None
    category: str
    pre_mean_units: FiniteFloat
    during_mean_units: FiniteFloat
    during_to_pre_ratio: FiniteFloat
    observed_units_change_per_week: FiniteFloat
    estimated_units_decline: FiniteFloat
    pre_weeks: int
    during_weeks: int
    focal_pre_mean_units: float | None
    focal_during_mean_units: FiniteFloat
    focal_units_change_per_week: FiniteFloat | None
    focal_pre_weeks: int
    focal_during_weeks: int
    evidence_level: Literal["descriptive_observational_screen"] = (
        "descriptive_observational_screen"
    )
    limitation: str


class CannibalizationSummary(BaseModel):
    """Transparent cross-SKU screening output with explicit observational limitations."""

    status: Literal["not_assessed", "no_eligible_neighbors", "no_candidates", "candidates_detected"]
    category: str | None
    eligible_neighbor_count: int
    candidates: list[SubstitutionCandidate]
    limitation: str


class BaselineIntervalDiagnostics(BaseModel):
    """Describe the historical support for the empirical baseline range."""

    method: Literal["p90_absolute_consecutive_weekly_residual"]
    empirical_residual_pairs: int = Field(ge=0)
    fallback_used: bool
    fallback_basis: Literal["last_observed_units", "none"]
    last_baseline_date: date
    weeks_from_last_baseline_to_event: int = Field(ge=1)
    campaign_duration_weeks: int = Field(ge=1)
    prior_promotion_weeks_in_history: int = Field(ge=0)
    interpretation: Literal["empirical_screening_range_not_confidence_interval"] = (
        "empirical_screening_range_not_confidence_interval"
    )


class ContributionAssumption(BaseModel):
    """User-approved sensitivity input; it is not an observed financial field."""

    amount_per_incremental_unit: FiniteFloat
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    source: str = Field(min_length=1)

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("source")
    @classmethod
    def reject_blank_source(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("contribution assumption source must not be blank")
        return normalized


class ContributionSensitivity(BaseModel):
    """Linear what-if sensitivity; not promotion profit or gross-margin impact."""

    assumption: ContributionAssumption
    estimated_contribution_difference_vs_baseline: EstimateInterval
    status: Literal["sensitivity_only"] = "sensitivity_only"
    limitation: Literal[
        "Does not model margin lost on baseline units, trade spend, funding, or other costs."
    ] = "Does not model margin lost on baseline units, trade spend, funding, or other costs."


class PromotionAuditResult(BaseModel):
    """Typed evidence payload for one observed promotion episode."""

    audit_id: str
    dataset: str
    store_id: str
    upc: str
    start_date: date
    end_date: date
    duration_weeks: int
    policy: AuditPolicy
    baseline_model: str
    history_weeks: int
    observed_units: FiniteFloat
    baseline_units: EstimateInterval
    baseline_interval_diagnostics: BaselineIntervalDiagnostics | None = None
    estimated_units_difference_vs_baseline: EstimateInterval
    contribution_sensitivity: ContributionSensitivity | None
    pre_window: WindowSummary
    during_window: WindowSummary
    post_window: WindowSummary
    pre_to_reference_ratio: FiniteFloat | None
    post_to_pre_ratio: FiniteFloat | None
    cannibalization: CannibalizationSummary
    recommendation: AuditRecommendation
    recommendation_scope: str
    recommendation_rationale: str
    warnings: list[AuditWarning]
    assumptions: list[str]
    evidence_refs: list[str]
    claim_language: str


def prepare_audit_panel(panel: pd.DataFrame) -> pd.DataFrame:
    """Validate the audit grain while retaining optional business columns."""
    panel = normalize_panel_columns(panel)
    missing = sorted(set(REQUIRED_COLUMNS) - set(panel.columns))
    if missing:
        raise ValueError(f"Audit panel is missing required columns: {', '.join(missing)}")
    result = panel.copy()
    if "inventory_on_hand" in result.columns:
        inventory, invalid_count, _ = parse_inventory_values(result["inventory_on_hand"])
        if invalid_count:
            raise ValueError("inventory_on_hand must contain non-negative finite numbers or missing values.")
        result["inventory_on_hand"] = inventory
    result = normalize_required_identifiers(result, context="Audit panel")
    parsed_dates, invalid_dates = parse_weekly_calendar_dates(result["week_end_date"])
    result["week_end_date"] = parsed_dates
    if invalid_dates:
        raise ValueError("Audit panel dates must be unambiguous ISO calendar dates at midnight.")
    result["units"] = pd.to_numeric(result["units"], errors="coerce")
    if result["units"].isna().any() or (~np.isfinite(result["units"])).any() or (result["units"] < 0).any():
        raise ValueError("Audit panel units must be finite, present, and non-negative.")
    result["promotion_flag"] = pd.to_numeric(result["promotion_flag"], errors="coerce")
    if not result["promotion_flag"].isin([0, 1]).all():
        raise ValueError("Audit panel promotion_flag must contain only 0 or 1.")
    if result.duplicated(GROUP_COLUMNS + ["week_end_date"]).any():
        raise ValueError("Audit panel contains duplicate store_id × upc × week rows.")
    off_cadence_rows, _ = weekly_calendar_diagnostics(result, group_columns=GROUP_COLUMNS)
    if off_cadence_rows:
        raise ValueError(
            f"Audit panel weekly calendar weekday is inconsistent for {off_cadence_rows} row(s)."
        )
    return result.sort_values(GROUP_COLUMNS + ["week_end_date"]).reset_index(drop=True)


def detect_promotion_episodes(panel: pd.DataFrame) -> pd.DataFrame:
    """Group consecutive promoted weeks into deterministic store-product episodes."""
    prepared = prepare_audit_panel(panel)
    promoted = prepared[prepared["promotion_flag"].eq(1)].copy()
    if promoted.empty:
        return pd.DataFrame(
            columns=[
                "audit_id", "event_key", "store_id", "upc", "start_date", "end_date",
                "duration_weeks",
            ]
        )
    previous_date = promoted.groupby(GROUP_COLUMNS)["week_end_date"].shift(1)
    starts_episode = previous_date.isna() | (promoted["week_end_date"] - previous_date).dt.days.ne(7)
    promoted["episode_number"] = starts_episode.groupby(
        [promoted["store_id"], promoted["upc"]]
    ).cumsum()
    episodes = (
        promoted.groupby(GROUP_COLUMNS + ["episode_number"], as_index=False)
        .agg(
            start_date=("week_end_date", "min"),
            end_date=("week_end_date", "max"),
            duration_weeks=("week_end_date", "size"),
        )
        .drop(columns="episode_number")
    )
    episodes["audit_id"] = episodes.apply(
        lambda row: f"{row.store_id}-{row.upc}-{row.start_date.date().isoformat()}", axis=1
    )
    episodes["event_key"] = episodes.apply(
        lambda row: json.dumps(
            [str(row.store_id), str(row.upc), row.start_date.date().isoformat()],
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        axis=1,
    )
    return episodes[
        [
            "audit_id", "event_key", "store_id", "upc", "start_date", "end_date",
            "duration_weeks",
        ]
    ].sort_values(["start_date", "store_id", "upc"]).reset_index(drop=True)


def select_representative_event(
    panel: pd.DataFrame,
    *,
    policy: AuditPolicy = DEFAULT_AUDIT_POLICY,
) -> dict[str, Any]:
    """Select the earliest event meeting predeclared history and post-window rules."""
    prepared = prepare_audit_panel(panel)
    episodes = detect_promotion_episodes(prepared)
    groups = {
        key: group
        for key, group in prepared.groupby(GROUP_COLUMNS, sort=False)
    }
    for event in episodes.itertuples(index=False):
        group = groups[(event.store_id, event.upc)]
        history = group[
            (group["week_end_date"] < event.start_date) & group["promotion_flag"].eq(0)
        ]
        expected_post = _expected_weekly_dates(event.end_date, policy.post_window_weeks)
        observed_post_dates = pd.DatetimeIndex(group["week_end_date"].unique())
        if (
            len(history) >= policy.representative_min_history_weeks
            and expected_post.isin(observed_post_dates).all()
        ):
            return event._asdict()
    raise ValueError("No promotion episode has the required history and complete post window.")


def _window_summary(frame: pd.DataFrame, requested_weeks: int) -> WindowSummary:
    observed_weeks = int(frame["week_end_date"].nunique())
    total_units = float(frame["units"].sum())
    return WindowSummary(
        requested_weeks=requested_weeks,
        observed_weeks=observed_weeks,
        total_units=total_units,
        mean_units=float(frame["units"].mean()) if not frame.empty else None,
        promotion_weeks=int(frame["promotion_flag"].eq(1).sum()),
    )


def _expected_weekly_dates(after_date: pd.Timestamp, weeks: int) -> pd.DatetimeIndex:
    """Return exact weekly observations after an event boundary, anchored to its weekday."""

    return pd.date_range(
        start=after_date + pd.Timedelta(days=7),
        periods=weeks,
        freq="7D",
    )


def _warning(code: str, severity: WarningSeverity, message: str) -> AuditWarning:
    return AuditWarning(code=code, severity=severity, message=message)


def _cannibalization_summary(
    panel: pd.DataFrame,
    *,
    store_id: str,
    focal_upc: str,
    event_start: pd.Timestamp,
    event_end: pd.Timestamp,
    policy: AuditPolicy,
) -> CannibalizationSummary:
    """Screen same-store, same-category neighbors without making a substitution claim.

    A neighbor is only eligible when it appears in every requested pre and during week and has no
    promotion flag in either comparison window. This intentionally favors abstention over filling
    missing rows with zero or treating concurrent promotions as a clean comparison.
    """
    limitation = (
        "Same-store category co-movement is observational screening only; it does not identify "
        "cannibalization, incremental demand, or a causal treatment effect."
    )
    if not policy.cross_sku_diagnostics_enabled:
        return CannibalizationSummary(
            status="not_assessed",
            category=None,
            eligible_neighbor_count=0,
            candidates=[],
            limitation="Cross-SKU diagnostics are not enabled by policy version 1.0.0.",
        )
    if "category" not in panel.columns:
        return CannibalizationSummary(
            status="not_assessed",
            category=None,
            eligible_neighbor_count=0,
            candidates=[],
            limitation="The panel has no category column, so same-category neighbor screening is unavailable.",
        )

    focal_rows = panel[
        panel["store_id"].eq(store_id)
        & panel["upc"].eq(focal_upc)
        & panel["week_end_date"].between(event_start, event_end)
    ]
    categories = focal_rows["category"].dropna().astype(str).str.strip()
    categories = categories[categories.ne("")]
    if categories.empty:
        return CannibalizationSummary(
            status="not_assessed",
            category=None,
            eligible_neighbor_count=0,
            candidates=[],
            limitation="The focal SKU has no usable category value for same-category neighbor screening.",
        )
    category = categories.mode().iat[0]
    pre_start = event_start - pd.Timedelta(days=7 * int(policy.pre_window_weeks))
    pre_dates = set(pd.date_range(pre_start, periods=policy.pre_window_weeks, freq="7D"))
    during_dates = set(pd.date_range(event_start, end=event_end, freq="7D"))
    focal_pre = panel[
        panel["store_id"].eq(store_id)
        & panel["upc"].eq(focal_upc)
        & panel["week_end_date"].isin(pre_dates)
    ]
    focal_during = panel[
        panel["store_id"].eq(store_id)
        & panel["upc"].eq(focal_upc)
        & panel["week_end_date"].isin(during_dates)
    ]
    focal_pre_mean = float(focal_pre["units"].mean()) if not focal_pre.empty else None
    focal_during_mean = float(focal_during["units"].mean()) if not focal_during.empty else None
    focal_change = (
        focal_during_mean - focal_pre_mean
        if focal_pre_mean is not None and focal_during_mean is not None
        else None
    )
    neighbors = panel[
        panel["store_id"].eq(store_id)
        & panel["category"].astype(str).str.strip().eq(category)
        & panel["upc"].ne(focal_upc)
        & panel["week_end_date"].isin(pre_dates | during_dates)
    ].copy()
    if neighbors.empty:
        return CannibalizationSummary(
            status="no_eligible_neighbors",
            category=category,
            eligible_neighbor_count=0,
            candidates=[],
            limitation=limitation,
        )

    candidates: list[SubstitutionCandidate] = []
    eligible_neighbor_count = 0
    for upc, neighbor in neighbors.groupby("upc", sort=True):
        pre = neighbor[neighbor["week_end_date"].isin(pre_dates)]
        during = neighbor[neighbor["week_end_date"].isin(during_dates)]
        if (
            set(pre["week_end_date"]) != pre_dates
            or set(during["week_end_date"]) != during_dates
            or pre["promotion_flag"].eq(1).any()
            or during["promotion_flag"].eq(1).any()
        ):
            continue
        pre_mean = float(pre["units"].mean())
        during_mean = float(during["units"].mean())
        if pre_mean <= 0:
            continue
        eligible_neighbor_count += 1
        ratio = during_mean / pre_mean
        if ratio >= policy.cannibalization_ratio_threshold:
            continue
        descriptions = neighbor.get("description", pd.Series(dtype="object")).dropna()
        candidates.append(
            SubstitutionCandidate(
                upc=str(upc),
                description=str(descriptions.iloc[0]) if not descriptions.empty else None,
                category=category,
                pre_mean_units=pre_mean,
                during_mean_units=during_mean,
                during_to_pre_ratio=ratio,
                observed_units_change_per_week=during_mean - pre_mean,
                estimated_units_decline=(pre_mean - during_mean) * len(during_dates),
                pre_weeks=len(pre_dates),
                during_weeks=len(during_dates),
                focal_pre_mean_units=focal_pre_mean,
                focal_during_mean_units=focal_during_mean,
                focal_units_change_per_week=focal_change,
                focal_pre_weeks=int(focal_pre["week_end_date"].nunique()),
                focal_during_weeks=int(focal_during["week_end_date"].nunique()),
                limitation=limitation,
            )
        )
    candidates.sort(key=lambda item: (-item.estimated_units_decline, item.upc))
    selected = candidates[: policy.max_cannibalization_candidates]
    return CannibalizationSummary(
        status=(
            "candidates_detected"
            if selected
            else "no_candidates"
            if eligible_neighbor_count
            else "no_eligible_neighbors"
        ),
        category=category,
        eligible_neighbor_count=eligible_neighbor_count,
        candidates=selected,
        limitation=limitation,
    )


def _baseline_interval(
    history: pd.DataFrame, duration_weeks: int
) -> tuple[EstimateInterval, int, bool]:
    ordered = history.sort_values("week_end_date").copy()
    point_per_week = float(ordered.iloc[-1]["units"])
    previous_units = ordered["units"].shift(1)
    consecutive = ordered["week_end_date"].diff().dt.days.eq(7)
    residuals = (ordered["units"] - previous_units).abs().where(consecutive).dropna()
    fallback_used = residuals.empty
    half_width = float(residuals.quantile(0.9)) if not fallback_used else point_per_week
    interval = EstimateInterval(
        point=point_per_week * duration_weeks,
        lower=max(0.0, point_per_week - half_width) * duration_weeks,
        upper=(point_per_week + half_width) * duration_weeks,
    )
    return interval, len(residuals), fallback_used


def _recommendation(
    units_difference: EstimateInterval,
    warnings: list[AuditWarning],
) -> tuple[AuditRecommendation, str]:
    blocking_codes = {
        warning.code for warning in warnings if warning.severity == WarningSeverity.BLOCKING
    }
    if blocking_codes:
        return (
            AuditRecommendation.NEEDS_MORE_EVIDENCE,
            "Blocking diagnostics require better data or a controlled experiment.",
        )
    if units_difference.upper < 0:
        return (
            AuditRecommendation.DEPRIORITIZE_AND_INVESTIGATE,
            "Observed units remain below the forecast baseline across the audit interval; investigate confounding before spending more.",
        )
    if units_difference.lower > 0:
        return (
            AuditRecommendation.CANDIDATE_FOR_CONTROLLED_TEST,
            "Observed units remain above the forecast baseline across the audit interval; test the hypothesis under controlled assignment.",
        )
    return (
        AuditRecommendation.NEEDS_MORE_EVIDENCE,
        "The observational interval crosses zero, so the direction is unresolved.",
    )


def audit_promotion_event(
    panel: pd.DataFrame,
    *,
    store_id: str,
    upc: str,
    start_date: str | date | pd.Timestamp,
    contribution_assumption: ContributionAssumption | None = None,
    policy: AuditPolicy = DEFAULT_AUDIT_POLICY,
    evidence_refs: list[str] | None = None,
) -> PromotionAuditResult:
    """Audit one promotion episode with pre-event-only baseline and explicit limitations."""
    prepared = prepare_audit_panel(panel)
    store_key, upc_key = str(store_id), str(upc)
    event_start = pd.Timestamp(start_date)
    episodes = detect_promotion_episodes(prepared)
    matches = episodes[
        episodes["store_id"].eq(store_key)
        & episodes["upc"].eq(upc_key)
        & episodes["start_date"].eq(event_start)
    ]
    if matches.empty:
        raise ValueError("No promotion episode matches the requested store, UPC, and start date.")
    event = matches.iloc[0]
    event_end = pd.Timestamp(event["end_date"])
    duration_weeks = int(event["duration_weeks"])
    group = prepared[
        prepared["store_id"].eq(store_key) & prepared["upc"].eq(upc_key)
    ].copy()
    history = group[
        (group["week_end_date"] < event_start) & group["promotion_flag"].eq(0)
    ].copy()
    if history.empty:
        raise ValueError("The selected episode has no non-promotion history for a baseline.")

    pre_start = event_start - pd.Timedelta(weeks=policy.pre_window_weeks)
    expected_pre_dates = pd.date_range(
        start=pre_start, periods=policy.pre_window_weeks, freq="7D"
    )
    expected_during_dates = pd.date_range(
        start=event_start, periods=duration_weeks, freq="7D"
    )
    expected_post_dates = _expected_weekly_dates(event_end, policy.post_window_weeks)
    pre = group[group["week_end_date"].isin(expected_pre_dates)]
    during = group[group["week_end_date"].isin(expected_during_dates)]
    post = group[group["week_end_date"].isin(expected_post_dates)]
    baseline, residual_pair_count, interval_fallback_used = _baseline_interval(
        history, duration_weeks
    )
    last_baseline_date = pd.Timestamp(history["week_end_date"].max())
    weeks_from_last_baseline = int((event_start - last_baseline_date).days // 7)
    baseline_diagnostics = BaselineIntervalDiagnostics(
        method="p90_absolute_consecutive_weekly_residual",
        empirical_residual_pairs=residual_pair_count,
        fallback_used=interval_fallback_used,
        fallback_basis="last_observed_units" if interval_fallback_used else "none",
        last_baseline_date=last_baseline_date.date(),
        weeks_from_last_baseline_to_event=weeks_from_last_baseline,
        campaign_duration_weeks=duration_weeks,
        prior_promotion_weeks_in_history=int(
            group.loc[
                group["week_end_date"].lt(event_start)
                & group["promotion_flag"].eq(1), "week_end_date"
            ].nunique()
        ),
    )
    observed_units = float(during["units"].sum())
    units_difference = EstimateInterval(
        point=observed_units - baseline.point,
        lower=observed_units - baseline.upper,
        upper=observed_units - baseline.lower,
    )

    warnings: list[AuditWarning] = [
        _warning(
            "OBSERVATIONAL_ONLY",
            WarningSeverity.WARNING,
            "The estimate is an observational audit and does not identify a treatment effect.",
        )
    ]
    if len(history) < policy.audit_min_history_weeks:
        warnings.append(
            _warning(
                "SHORT_HISTORY",
                WarningSeverity.BLOCKING,
                f"Only {len(history)} non-promotion history rows are available; "
                f"policy {policy.version} requires {policy.audit_min_history_weeks}.",
            )
        )
    if interval_fallback_used:
        warnings.append(
            _warning(
                "BASELINE_INTERVAL_FALLBACK",
                WarningSeverity.WARNING,
                "No consecutive weekly non-promotion residual pairs support the empirical range; its width falls back to the last observed weekly sales. The range is not a confidence interval.",
            )
        )
    warnings.append(
        _warning(
            "ECONOMIC_IMPACT_UNAVAILABLE",
            WarningSeverity.INFO,
            "Full promotion economics are unavailable; any contribution output is sensitivity-only and cannot drive the recommendation.",
        )
    )
    if "inventory_on_hand" not in prepared.columns or during["inventory_on_hand"].isna().any():
        warnings.append(
            _warning(
                "STOCKOUT_UNOBSERVABLE",
                WarningSeverity.WARNING,
                "Inventory is absent or incomplete during the promotion; stockout-censored demand cannot be ruled out.",
            )
        )
    if "inventory_on_hand" in prepared.columns and during["inventory_on_hand"].le(0).any():
        warnings.append(
            _warning(
                "STOCKOUT_RISK",
                WarningSeverity.BLOCKING,
                "Inventory reached zero during the promotion window.",
            )
        )
    if pre["week_end_date"].nunique() < policy.pre_window_weeks:
        warnings.append(
            _warning(
                "INCOMPLETE_PRE_WINDOW",
                WarningSeverity.WARNING,
                "The requested pre-promotion window is incomplete.",
            )
        )
    if post["week_end_date"].nunique() < policy.post_window_weeks:
        warnings.append(
            _warning(
                "INCOMPLETE_POST_WINDOW",
                WarningSeverity.BLOCKING,
                "The requested post-promotion window is incomplete.",
            )
        )
    if post["promotion_flag"].eq(1).any():
        warnings.append(
            _warning(
                "POST_WINDOW_CONTAMINATED",
                WarningSeverity.BLOCKING,
                "Another promotion appears in the post window.",
            )
        )

    reference = history[history["week_end_date"] < pre_start].tail(
        policy.reference_window_weeks
    )
    pre_non_promotion = pre[pre["promotion_flag"].eq(0)]
    pre_ratio = None
    if not reference.empty and not pre_non_promotion.empty and reference["units"].mean() > 0:
        pre_ratio = float(pre_non_promotion["units"].mean() / reference["units"].mean())
        if (
            pre_ratio < policy.severe_shift_lower_ratio
            or pre_ratio > policy.severe_shift_upper_ratio
        ):
            warnings.append(
                _warning(
                    "SEVERE_SHIFT",
                    WarningSeverity.BLOCKING,
                    "Recent pre-promotion demand is outside the policy range "
                    f"[{policy.severe_shift_lower_ratio:.2f}, "
                    f"{policy.severe_shift_upper_ratio:.2f}].",
                )
            )

    post_non_promotion = post[post["promotion_flag"].eq(0)]
    post_ratio = None
    if (
        not pre_non_promotion.empty
        and not post_non_promotion.empty
        and pre_non_promotion["units"].mean() > 0
    ):
        post_ratio = float(post_non_promotion["units"].mean() / pre_non_promotion["units"].mean())
        if post_ratio < policy.forward_buy_ratio_threshold:
            warnings.append(
                _warning(
                    "FORWARD_BUY_RISK",
                    WarningSeverity.BLOCKING,
                    "Post-promotion demand is below the policy ratio threshold "
                    f"{policy.forward_buy_ratio_threshold:.2f}.",
                )
            )

    cannibalization = _cannibalization_summary(
        prepared,
        store_id=store_key,
        focal_upc=upc_key,
        event_start=event_start,
        event_end=event_end,
        policy=policy,
    )
    if cannibalization.status == "not_assessed":
        warnings.append(
            _warning(
                "CANNIBALIZATION_UNAVAILABLE",
                WarningSeverity.INFO,
                cannibalization.limitation,
            )
        )
    elif cannibalization.status == "candidates_detected":
        warnings.append(
            _warning(
                "CANNIBALIZATION_CANDIDATE",
                WarningSeverity.BLOCKING,
                f"{len(cannibalization.candidates)} same-store category neighbor(s) declined by the "
                "predeclared screening rule; investigate with a controlled design before treating "
                "focal-SKU demand as incremental.",
            )
        )

    contribution_sensitivity = None
    if contribution_assumption is not None:
        amount = contribution_assumption.amount_per_incremental_unit
        transformed_bounds = sorted(
            [units_difference.lower * amount, units_difference.upper * amount]
        )
        contribution_sensitivity = ContributionSensitivity(
            assumption=contribution_assumption,
            estimated_contribution_difference_vs_baseline=EstimateInterval(
                point=units_difference.point * amount,
                lower=transformed_bounds[0],
                upper=transformed_bounds[1],
            ),
        )
    recommendation, rationale = _recommendation(units_difference, warnings)
    return PromotionAuditResult(
        audit_id=str(event["audit_id"]),
        dataset="canonical-weekly-panel",
        store_id=store_key,
        upc=upc_key,
        start_date=event_start.date(),
        end_date=event_end.date(),
        duration_weeks=duration_weeks,
        policy=policy,
        baseline_model="recursive-naive-1 using non-promotion pre-event history",
        history_weeks=len(history),
        observed_units=observed_units,
        baseline_units=baseline,
        baseline_interval_diagnostics=baseline_diagnostics,
        estimated_units_difference_vs_baseline=units_difference,
        contribution_sensitivity=contribution_sensitivity,
        pre_window=_window_summary(pre, policy.pre_window_weeks),
        during_window=_window_summary(during, duration_weeks),
        post_window=_window_summary(post, policy.post_window_weeks),
        pre_to_reference_ratio=pre_ratio,
        post_to_pre_ratio=post_ratio,
        cannibalization=cannibalization,
        recommendation=recommendation,
        recommendation_scope="observational screening for experiment prioritization; never a rollout or financial approval",
        recommendation_rationale=rationale,
        warnings=warnings,
        assumptions=[
            "The last observed non-promotion units are a usable short-horizon baseline.",
            "The reported empirical range is a screening aid, not a calibrated confidence interval; its historical support is reported explicitly.",
            "No unobserved distribution or assortment change invalidates the comparison.",
            "Same-category neighbor declines are descriptive candidates, not identified substitution effects.",
        ],
        evidence_refs=evidence_refs
        or [
            "docs/data-acquisition.md",
            "docs/evaluation-protocol.md",
        ],
        claim_language=(
            "observed-minus-baseline estimate; causal treatment effect, cross-SKU substitution, "
            "and financial impact not identified"
        ),
    )
