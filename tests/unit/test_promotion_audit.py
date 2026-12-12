from __future__ import annotations

import json

import pandas as pd
import pytest

from promoguard.insights.promotion_audit import (
    AuditPolicy,
    AuditRecommendation,
    ContributionAssumption,
    EstimateInterval,
    audit_promotion_event,
    detect_promotion_episodes,
    select_representative_event,
)


def test_estimate_interval_rejects_reversed_or_non_finite_bounds() -> None:
    with pytest.raises(ValueError, match="lower <= point <= upper"):
        EstimateInterval(point=2, lower=3, upper=4)
    with pytest.raises(ValueError):
        EstimateInterval(point=float("nan"), lower=0, upper=1)


def audit_fixture(*, promotion_units: float = 30, post_units: float = 10) -> pd.DataFrame:
    weeks = pd.date_range("2024-01-07", periods=20, freq="7D")
    units = [10.0] * len(weeks)
    promotion_flag = [0] * len(weeks)
    for index in (12, 13):
        units[index] = promotion_units
        promotion_flag[index] = 1
    for index in range(14, 18):
        units[index] = post_units
    return pd.DataFrame(
        {
            "week_end_date": weeks,
            "store_id": "1",
            "upc": "10",
            "units": units,
            "promotion_flag": promotion_flag,
            "inventory_on_hand": 100,
        }
    )


def category_neighbor_fixture(
    *,
    neighbor_during_units: float = 3,
    neighbor_promoted_during: bool = False,
) -> pd.DataFrame:
    """Clearly labeled synthetic fixture for cross-SKU diagnostic edge cases only."""
    focal = audit_fixture()
    focal["category"] = "SNACKS"
    focal["description"] = "FOCAL SKU"
    neighbor = focal.copy()
    neighbor["upc"] = "20"
    neighbor["description"] = "NEIGHBOR SKU"
    neighbor["units"] = 10.0
    neighbor["promotion_flag"] = 0
    neighbor.loc[12:13, "units"] = neighbor_during_units
    if neighbor_promoted_during:
        neighbor.loc[12:13, "promotion_flag"] = 1
    return pd.concat([focal, neighbor], ignore_index=True)


def contribution_assumption(amount: float = 1.0) -> ContributionAssumption:
    return ContributionAssumption(
        amount_per_incremental_unit=amount,
        currency="IRR",
        source="unit-test assumption",
    )


def run_audit(
    panel: pd.DataFrame,
    *,
    contribution: ContributionAssumption | None = None,
    policy: AuditPolicy | None = None,
):
    return audit_promotion_event(
        panel,
        store_id="1",
        upc="10",
        start_date="2024-03-31",
        contribution_assumption=contribution,
        policy=policy or AuditPolicy(audit_min_history_weeks=8),
    )


def test_consecutive_promotion_weeks_form_one_episode() -> None:
    episodes = detect_promotion_episodes(audit_fixture())
    assert len(episodes) == 1
    assert episodes.iloc[0]["duration_weeks"] == 2
    assert episodes.iloc[0]["start_date"] == pd.Timestamp("2024-03-31")


def test_event_key_does_not_collide_when_identifiers_contain_hyphens() -> None:
    weeks = pd.date_range("2024-01-07", periods=3, freq="7D")
    panel = pd.DataFrame(
        [
            (week, store, upc, 10, int(week == weeks[1]))
            for store, upc in (("A-B", "C"), ("A", "B-C"))
            for week in weeks
        ],
        columns=["week_end_date", "store_id", "upc", "units", "promotion_flag"],
    )
    events = detect_promotion_episodes(panel)
    assert events["audit_id"].nunique() == 1
    assert events["event_key"].nunique() == 2


def test_positive_interval_is_only_a_candidate_for_controlled_test() -> None:
    result = run_audit(audit_fixture(), contribution=contribution_assumption())
    difference = result.estimated_units_difference_vs_baseline
    assert difference.point == 40
    assert difference.lower == 40
    assert result.contribution_sensitivity is not None
    sensitivity = result.contribution_sensitivity
    assert sensitivity.estimated_contribution_difference_vs_baseline.point == 40
    assert sensitivity.status == "sensitivity_only"
    assert result.recommendation == AuditRecommendation.CANDIDATE_FOR_CONTROLLED_TEST
    assert "never a rollout or financial approval" in result.recommendation_scope
    assert result.policy.version == "1.1.0"
    assert result.baseline_interval_diagnostics is not None
    assert result.baseline_interval_diagnostics.empirical_residual_pairs == 11
    assert result.baseline_interval_diagnostics.fallback_used is False
    assert result.baseline_interval_diagnostics.weeks_from_last_baseline_to_event == 1
    assert result.baseline_interval_diagnostics.campaign_duration_weeks == 2
    assert result.baseline_interval_diagnostics.interpretation == (
        "empirical_screening_range_not_confidence_interval"
    )


def test_sparse_history_labels_last_sales_fallback_without_claiming_calibrated_interval() -> None:
    panel = audit_fixture().iloc[[0, 2, 4, 6, 8, 10, 12, 13, 14, 16, 18]].copy()
    result = run_audit(panel)
    diagnostics = result.baseline_interval_diagnostics
    assert diagnostics is not None
    assert diagnostics.empirical_residual_pairs == 0
    assert diagnostics.fallback_used is True
    assert diagnostics.fallback_basis == "last_observed_units"
    assert diagnostics.last_baseline_date.isoformat() == "2024-03-17"
    assert diagnostics.weeks_from_last_baseline_to_event == 2
    assert diagnostics.prior_promotion_weeks_in_history == 0
    warning = next(item for item in result.warnings if item.code == "BASELINE_INTERVAL_FALLBACK")
    assert warning.severity.value == "warning"
    assert "not a confidence interval" in warning.message
    assert "confidence interval" not in " ".join(result.assumptions).lower() or (
        "not a calibrated confidence interval" in " ".join(result.assumptions).lower()
    )


def test_negative_interval_deprioritizes_but_does_not_claim_rejection() -> None:
    result = run_audit(audit_fixture(promotion_units=0))
    assert result.estimated_units_difference_vs_baseline.upper < 0
    assert result.recommendation == AuditRecommendation.DEPRIORITIZE_AND_INVESTIGATE


def test_missing_contribution_input_does_not_block_experiment_prioritization() -> None:
    result = run_audit(audit_fixture())
    codes = {warning.code for warning in result.warnings}
    assert "ECONOMIC_IMPACT_UNAVAILABLE" in codes
    assert result.contribution_sensitivity is None
    assert result.recommendation == AuditRecommendation.CANDIDATE_FOR_CONTROLLED_TEST


def test_contribution_assumption_never_changes_recommendation() -> None:
    without_sensitivity = run_audit(audit_fixture())
    with_negative_sensitivity = run_audit(
        audit_fixture(), contribution=contribution_assumption(amount=-100)
    )
    assert with_negative_sensitivity.contribution_sensitivity is not None
    assert (
        with_negative_sensitivity.contribution_sensitivity
        .estimated_contribution_difference_vs_baseline.point
        == -4000
    )
    assert with_negative_sensitivity.recommendation == without_sensitivity.recommendation


def test_forward_buy_warning_is_emitted() -> None:
    result = run_audit(audit_fixture(post_units=5))
    codes = {warning.code for warning in result.warnings}
    assert "FORWARD_BUY_RISK" in codes
    assert result.post_to_pre_ratio == 0.5
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE


def test_post_window_requires_all_four_exact_weekly_periods() -> None:
    panel = audit_fixture().iloc[:16].copy()
    result = run_audit(panel)

    incomplete = next(warning for warning in result.warnings if warning.code == "INCOMPLETE_POST_WINDOW")
    assert incomplete.severity.value == "blocking"
    assert result.post_window.requested_weeks == 4
    assert result.post_window.observed_weeks == 2
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE


def test_post_window_does_not_count_off_cadence_rows_as_weeks() -> None:
    panel = audit_fixture()
    panel.loc[14, "week_end_date"] += pd.Timedelta(days=1)

    with pytest.raises(ValueError, match="weekday"):
        run_audit(panel)


def test_off_cadence_row_during_campaign_is_rejected_before_double_counting() -> None:
    history_dates = pd.date_range(end="2023-12-25", periods=8, freq="7D")
    campaign_dates = pd.to_datetime(["2024-01-01", "2024-01-08"])
    post_dates = pd.date_range(start="2024-01-15", periods=4, freq="7D")
    panel = pd.DataFrame(
        {
            "week_end_date": list(history_dates) + list(campaign_dates) + list(post_dates),
            "store_id": "1",
            "upc": "10",
            "units": [10] * 8 + [10, 20] + [10] * 4,
            "promotion_flag": [0] * 8 + [1, 1] + [0] * 4,
        }
    )
    panel.loc[len(panel)] = ["2024-01-04", "1", "10", 99, 0]
    with pytest.raises(ValueError, match="weekday"):
        audit_promotion_event(
            panel,
            store_id="1",
            upc="10",
            start_date="2024-01-01",
            policy=AuditPolicy(audit_min_history_weeks=8),
        )


def test_representative_event_selection_requires_complete_post_periods() -> None:
    panel = audit_fixture().iloc[:17].copy()

    with pytest.raises(ValueError, match="complete post window"):
        select_representative_event(
            panel,
            policy=AuditPolicy(representative_min_history_weeks=8, post_window_weeks=4),
        )


def test_following_promotion_blocks_post_window_interpretation() -> None:
    panel = audit_fixture()
    panel.loc[16, "promotion_flag"] = 1

    result = run_audit(panel)

    contaminated = next(warning for warning in result.warnings if warning.code == "POST_WINDOW_CONTAMINATED")
    assert contaminated.severity.value == "blocking"
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE


def test_custom_policy_changes_forward_buy_warning_without_changing_observations() -> None:
    panel = audit_fixture(post_units=5)
    default_result = run_audit(panel)
    relaxed_result = run_audit(
        panel,
        policy=AuditPolicy(
            audit_min_history_weeks=8,
            forward_buy_ratio_threshold=0.4,
        ),
    )

    assert default_result.observed_units == relaxed_result.observed_units
    assert default_result.baseline_units == relaxed_result.baseline_units
    assert any(warning.code == "FORWARD_BUY_RISK" for warning in default_result.warnings)
    assert all(warning.code != "FORWARD_BUY_RISK" for warning in relaxed_result.warnings)
    assert relaxed_result.recommendation == AuditRecommendation.CANDIDATE_FOR_CONTROLLED_TEST


def test_audit_policy_rejects_inverted_shift_bounds() -> None:
    try:
        AuditPolicy(severe_shift_lower_ratio=2.0, severe_shift_upper_ratio=1.0)
    except ValueError as error:
        assert "lower ratio" in str(error)
    else:
        raise AssertionError("Inverted policy bounds must be rejected.")


def test_short_history_is_blocking() -> None:
    result = audit_promotion_event(
        audit_fixture(),
        store_id="1",
        upc="10",
        start_date="2024-03-31",
        contribution_assumption=contribution_assumption(),
        policy=AuditPolicy(audit_min_history_weeks=20),
    )
    assert any(warning.code == "SHORT_HISTORY" for warning in result.warnings)
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE


def test_severe_pre_event_shift_is_blocking() -> None:
    panel = audit_fixture()
    panel.loc[8:11, "units"] = 30
    result = run_audit(panel)
    assert any(warning.code == "SEVERE_SHIFT" for warning in result.warnings)
    assert result.pre_to_reference_ratio == 3
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE


def test_missing_inventory_emits_stockout_unobservable_warning() -> None:
    result = run_audit(audit_fixture().drop(columns="inventory_on_hand"))
    assert any(warning.code == "STOCKOUT_UNOBSERVABLE" for warning in result.warnings)


def test_same_category_neighbor_decline_is_a_blocking_candidate_not_a_causal_claim() -> None:
    result = run_audit(category_neighbor_fixture())

    assert result.cannibalization.status == "candidates_detected"
    assert result.cannibalization.category == "SNACKS"
    assert result.cannibalization.eligible_neighbor_count == 1
    candidate = result.cannibalization.candidates[0]
    assert candidate.upc == "20"
    assert candidate.during_to_pre_ratio == 0.3
    assert candidate.observed_units_change_per_week == -7
    assert candidate.estimated_units_decline == 14
    assert candidate.focal_pre_mean_units == 10
    assert candidate.focal_during_mean_units == 30
    assert candidate.focal_units_change_per_week == 20
    assert candidate.evidence_level == "descriptive_observational_screen"
    assert any(warning.code == "CANNIBALIZATION_CANDIDATE" for warning in result.warnings)
    assert result.recommendation == AuditRecommendation.NEEDS_MORE_EVIDENCE
    assert "does not identify cannibalization" in result.cannibalization.limitation


def test_concurrently_promoted_neighbor_is_excluded_from_substitution_screening() -> None:
    result = run_audit(category_neighbor_fixture(neighbor_promoted_during=True))

    assert result.cannibalization.status == "no_eligible_neighbors"
    assert result.cannibalization.eligible_neighbor_count == 0
    assert not any(warning.code == "CANNIBALIZATION_CANDIDATE" for warning in result.warnings)


def test_eligible_neighbor_without_threshold_decline_is_distinct_from_no_eligible_neighbor() -> None:
    result = run_audit(category_neighbor_fixture(neighbor_during_units=9))
    assert result.cannibalization.status == "no_candidates"
    assert result.cannibalization.eligible_neighbor_count == 1
    assert result.cannibalization.candidates == []


def test_policy_v1_preserves_legacy_no_cross_sku_diagnostic_behavior() -> None:
    result = run_audit(
        category_neighbor_fixture(),
        policy=AuditPolicy(audit_min_history_weeks=8, version="1.0.0"),
    )

    assert result.cannibalization.status == "not_assessed"
    assert any(warning.code == "CANNIBALIZATION_UNAVAILABLE" for warning in result.warnings)


def test_audit_domain_rejects_blank_grain_identifier() -> None:
    panel = audit_fixture()
    panel.loc[0, "upc"] = "   "

    try:
        run_audit(panel)
    except ValueError as error:
        assert "upc=1" in str(error)
    else:
        raise AssertionError("Blank UPC must be rejected before audit logic.")


def test_audit_domain_normalizes_numeric_strings_and_rejects_infinity() -> None:
    panel = audit_fixture()
    panel["units"] = panel["units"].astype(str)
    panel["promotion_flag"] = panel["promotion_flag"].astype(str)
    assert run_audit(panel).observed_units == 60

    panel.loc[0, "units"] = "inf"
    with pytest.raises(ValueError, match="finite"):
        run_audit(panel)


def test_post_event_values_do_not_change_during_event_estimate() -> None:
    original = run_audit(audit_fixture())
    changed = audit_fixture(post_units=999)
    rerun = run_audit(changed)
    assert original.baseline_units == rerun.baseline_units
    assert (
        original.estimated_units_difference_vs_baseline
        == rerun.estimated_units_difference_vs_baseline
    )


def test_typed_payload_never_uses_unsupported_causal_wording() -> None:
    payload = run_audit(audit_fixture()).model_dump(mode="json")
    serialized = json.dumps(payload).lower()
    assert "caused" not in serialized
    assert "margin_scenario" not in payload
    assert "unit_margin" not in serialized
    assert payload["claim_language"] == (
        "observed-minus-baseline estimate; causal treatment effect, cross-SKU substitution, "
        "and financial impact not identified"
    )


def test_audit_can_carry_run_specific_evidence_references() -> None:
    result = run_audit(
        audit_fixture(),
    )
    result_with_refs = audit_promotion_event(
        audit_fixture(),
        store_id="1",
        upc="10",
        start_date="2024-03-31",
        policy=AuditPolicy(audit_min_history_weeks=8),
        evidence_refs=["reports/live/forecast-evaluation.json"],
    )

    assert result.evidence_refs != result_with_refs.evidence_refs
    assert result_with_refs.evidence_refs == ["reports/live/forecast-evaluation.json"]


def test_generic_canonical_panel_is_not_mislabeled_as_a_specific_fixture() -> None:
    assert run_audit(audit_fixture()).dataset == "canonical-weekly-panel"
