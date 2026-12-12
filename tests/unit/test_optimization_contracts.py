from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from apps.api.contracts import ManagerScenarioComparisonRequest
from promoguard.optimization import (
    EconomicsEvidence,
    EvidenceKind,
    FeasibilityCode,
    ManagerHurdlePolicy,
    OptimizationInput,
    ProjectionInterval,
    PromotionScenario,
    ScenarioDecision,
    assess_scenarios,
    compare_scenarios,
    evaluate_manager_policy,
)

ECONOMICS_FIELDS = [
    "regular_unit_price",
    "promotion_unit_price",
    "unit_cost",
    "supplier_funding_per_unit",
    "fixed_trade_spend",
    "variable_trade_spend_per_unit",
    "available_inventory_units",
    "baseline_demand_units",
    "projected_demand_units",
]


def evidence() -> list[EconomicsEvidence]:
    return [
        EconomicsEvidence(
            field_name=field,
            kind=(
                EvidenceKind.MODEL_OUTPUT
                if field == "projected_demand_units"
                else EvidenceKind.PARTNER_EXPORT
            ),
            reference=f"partner-export-2026-09-09:{field}",
            as_of_date=date(2026, 9, 9),
            approved_by="commercial-owner",
        )
        for field in ECONOMICS_FIELDS
    ]


def scenario(**overrides: object) -> PromotionScenario:
    values: dict[str, object] = {
        "scenario_id": "scenario-10pct",
        "store_id": "store-1",
        "sku_id": "sku-1",
        "start_date": date(2026, 10, 1),
        "end_date": date(2026, 10, 7),
        "currency": "irr",
        "regular_unit_price": "100000",
        "promotion_unit_price": "90000",
        "unit_cost": "70000",
        "supplier_funding_per_unit": "5000",
        "fixed_trade_spend": "100000",
        "variable_trade_spend_per_unit": "1000",
        "available_inventory_units": 200,
        "inventory_unit": "عدد",
        "baseline_demand_units": 80,
        "demand_unit": "عدد",
        "projected_demand_units": ProjectionInterval(point=100, lower=90, upper=120),
        "evidence": evidence(),
    }
    values.update(overrides)
    return PromotionScenario(**values)


def request(candidate: PromotionScenario | None = None, **overrides: object) -> OptimizationInput:
    values: dict[str, object] = {
        "request_id": "campaign-1",
        "currency": "IRR",
        "total_trade_spend_budget": "250000",
        "minimum_unit_contribution": "20000",
        "maximum_discount_rate": "0.20",
        "inventory_reserve_units": 20,
        "scenarios": [candidate or scenario()],
        "human_approval_required": True,
        "automatic_execution_allowed": False,
    }
    values.update(overrides)
    return OptimizationInput(**values)


def test_valid_real_input_contract_normalizes_currency_and_identifiers() -> None:
    candidate = scenario(scenario_id=" scenario-10pct ")
    assert candidate.currency == "IRR"
    assert candidate.scenario_id == "scenario-10pct"
    assert request(candidate).automatic_execution_allowed is False


def test_contract_rejects_missing_evidence() -> None:
    with pytest.raises(ValidationError, match="missing evidence"):
        scenario(evidence=evidence()[:-1])


def test_contract_rejects_duplicate_evidence() -> None:
    records = evidence()
    records[-1] = records[0]
    with pytest.raises(ValidationError, match="exactly one evidence"):
        scenario(evidence=records)


def test_contract_rejects_inverted_projection_interval() -> None:
    with pytest.raises(ValidationError, match="lower <= point <= upper"):
        ProjectionInterval(point=100, lower=110, upper=120)


def test_contract_rejects_non_finite_projection() -> None:
    with pytest.raises(ValidationError):
        ProjectionInterval(point=float("nan"), lower=0, upper=10)


def test_demand_contract_preserves_decimal_precision_and_rejects_scale_over_12() -> None:
    projection = ProjectionInterval(
        point="1.005000000001", lower="1.005000000000", upper="1.005000000002"
    )
    assert projection.point == Decimal("1.005000000001")
    assert scenario(baseline_demand_units="2.000000000001").baseline_demand_units == Decimal(
        "2.000000000001"
    )
    with pytest.raises(ValidationError):
        ProjectionInterval(point="1.0000000000001", lower="1", upper="2")
    with pytest.raises(ValidationError):
        scenario(baseline_demand_units="1.0000000000001")


def test_contract_rejects_inventory_and_demand_unit_mismatch() -> None:
    with pytest.raises(ValidationError, match="units must match"):
        scenario(inventory_unit="kg", demand_unit="piece")


def test_contract_rejects_boolean_inventory_values() -> None:
    with pytest.raises(ValidationError):
        scenario(available_inventory_units=True)
    with pytest.raises(ValidationError):
        request(inventory_reserve_units=False)


def test_contract_rejects_duplicate_scenario_ids() -> None:
    duplicate = scenario()
    with pytest.raises(ValidationError, match="scenario_id values must be unique"):
        request(scenarios=[duplicate, duplicate])


def test_contract_rejects_mixed_currency_request() -> None:
    with pytest.raises(ValidationError, match="currency must match"):
        request(scenario(currency="USD"))


def test_contract_cannot_disable_human_approval_or_enable_execution() -> None:
    with pytest.raises(ValidationError):
        request(human_approval_required=False)
    with pytest.raises(ValidationError):
        request(automatic_execution_allowed=True)


def test_eligible_scenario_exposes_only_constraint_screening() -> None:
    result = assess_scenarios(request())[0]
    assert result.status == "eligible"
    assert result.reasons == []
    assert result.discount_rate == Decimal("0.1")
    assert result.projected_unit_contribution == Decimal(24000)
    assert result.projected_trade_spend == Decimal("220000.0")
    assert result.conditional_economics.baseline_profit == Decimal(2400000)
    assert result.conditional_economics.promoted_profit.point == Decimal(2300000)
    assert result.conditional_economics.incremental_profit.point == Decimal(-100000)
    assert result.conditional_economics.incremental_profit.lower == Decimal(-340000)
    assert result.conditional_economics.incremental_profit.upper == Decimal(380000)
    cases = result.economic_sensitivity.cases
    assert [case.case for case in cases] == ["downside", "expected", "upside"]
    assert [case.incremental_profit for case in cases] == [
        Decimal(-340000),
        Decimal(-100000),
        Decimal(380000),
    ]
    assert result.budget_risk_basis == "upper_projected_demand"
    assert "not a profit forecast" in result.limitation


def test_budget_uses_upper_demand_when_point_is_within_budget() -> None:
    candidate = scenario(projected_demand_units=ProjectionInterval(point=100, lower=90, upper=200))
    result = assess_scenarios(request(candidate))[0]
    assert result.projected_trade_spend == Decimal("300000.0")
    assert result.status == "infeasible"
    assert FeasibilityCode.TRADE_SPEND_BUDGET_EXCEEDED in result.reasons


def test_budget_manual_boundary_50_passes_and_49_fails() -> None:
    candidate = scenario(
        fixed_trade_spend="20",
        variable_trade_spend_per_unit="2",
        projected_demand_units=ProjectionInterval(point="15", lower="12", upper="15"),
    )
    at_limit = assess_scenarios(
        request(candidate, total_trade_spend_budget="50", inventory_reserve_units=0)
    )[0]
    below_limit = assess_scenarios(
        request(candidate, total_trade_spend_budget="49", inventory_reserve_units=0)
    )[0]
    assert at_limit.projected_trade_spend == Decimal(50)
    assert FeasibilityCode.TRADE_SPEND_BUDGET_EXCEEDED not in at_limit.reasons
    assert FeasibilityCode.TRADE_SPEND_BUDGET_EXCEEDED in below_limit.reasons


def test_inventory_manual_boundary_15_passes_and_16_fails() -> None:
    at_limit = scenario(
        available_inventory_units=20,
        projected_demand_units=ProjectionInterval(point="15", lower="12", upper="15"),
    )
    over_limit = scenario(
        available_inventory_units=20,
        projected_demand_units=ProjectionInterval(point="16", lower="12", upper="16"),
    )
    assert FeasibilityCode.PROJECTED_DEMAND_EXCEEDS_SELLABLE_INVENTORY not in assess_scenarios(
        request(at_limit, inventory_reserve_units=5)
    )[0].reasons
    assert FeasibilityCode.PROJECTED_DEMAND_EXCEEDS_SELLABLE_INVENTORY in assess_scenarios(
        request(over_limit, inventory_reserve_units=5)
    )[0].reasons


def test_all_infeasibility_reasons_are_reported_together() -> None:
    candidate = scenario(
        promotion_unit_price="110000",
        unit_cost="120000",
        supplier_funding_per_unit="0",
        fixed_trade_spend="300000",
        variable_trade_spend_per_unit="5000",
        available_inventory_units=10,
        projected_demand_units=ProjectionInterval(point=100, lower=90, upper=140),
    )
    result = assess_scenarios(
        request(
            candidate,
            maximum_discount_rate="0.05",
            inventory_reserve_units=20,
            total_trade_spend_budget="250000",
        )
    )[0]
    assert result.status == "infeasible"
    assert set(result.reasons) == {
        FeasibilityCode.PROMOTION_PRICE_ABOVE_REGULAR,
        FeasibilityCode.INVENTORY_RESERVE_NOT_MET,
        FeasibilityCode.PROJECTED_DEMAND_EXCEEDS_SELLABLE_INVENTORY,
        FeasibilityCode.UNIT_CONTRIBUTION_BELOW_FLOOR,
        FeasibilityCode.TRADE_SPEND_BUDGET_EXCEEDED,
    }


def test_discount_limit_is_checked_at_exact_decimal_boundary() -> None:
    candidate = scenario(promotion_unit_price="79999")
    result = assess_scenarios(request(candidate, maximum_discount_rate="0.20"))[0]
    assert result.status == "infeasible"
    assert FeasibilityCode.DISCOUNT_LIMIT_EXCEEDED in result.reasons


def test_unknown_fields_are_rejected_instead_of_silently_ignored() -> None:
    payload = scenario().model_dump()
    payload["estimated_profit"] = 999999999
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PromotionScenario.model_validate(payload)


def test_feasibility_output_cannot_be_constructed_with_inconsistent_status() -> None:
    from promoguard.optimization.feasibility import ScenarioFeasibility

    with pytest.raises(ValidationError, match="status must be infeasible"):
        ScenarioFeasibility(
            scenario_id="x",
            status="eligible",
            reasons=[FeasibilityCode.TRADE_SPEND_BUDGET_EXCEEDED],
            discount_rate=Decimal("0.1"),
            projected_unit_contribution=Decimal(1),
            projected_trade_spend=Decimal(2),
            conditional_economics={
                "baseline_profit": Decimal(1),
                "promoted_profit": {
                    "point": Decimal(1),
                    "lower": Decimal(1),
                    "upper": Decimal(1),
                    "currency": "IRR",
                },
                "incremental_profit": {
                    "point": Decimal(0),
                    "lower": Decimal(0),
                    "upper": Decimal(0),
                    "currency": "IRR",
                },
            },
            economic_sensitivity={
                "baseline_profit": Decimal(1),
                "cases": [
                    {
                        "case": "downside",
                        "projected_demand_units": Decimal(1),
                        "promoted_profit": Decimal(1),
                        "incremental_profit": Decimal(0),
                        "currency": "IRR",
                    },
                    {
                        "case": "expected",
                        "projected_demand_units": Decimal(1),
                        "promoted_profit": Decimal(1),
                        "incremental_profit": Decimal(0),
                        "currency": "IRR",
                    },
                    {
                        "case": "upside",
                        "projected_demand_units": Decimal(1),
                        "promoted_profit": Decimal(1),
                        "incremental_profit": Decimal(0),
                        "currency": "IRR",
                    },
                ],
            },
            sellable_inventory_units=10,
        )


def test_negative_unit_contribution_reverses_projected_profit_bounds() -> None:
    candidate = scenario(
        promotion_unit_price="60000",
        unit_cost="70000",
        supplier_funding_per_unit="0",
        variable_trade_spend_per_unit="0",
        fixed_trade_spend="0",
        projected_demand_units=ProjectionInterval(point=100, lower=80, upper=120),
    )
    result = assess_scenarios(request(candidate, minimum_unit_contribution="-20000"))[0]
    economics = result.conditional_economics
    assert economics.promoted_profit.lower == Decimal(-1200000)
    assert economics.promoted_profit.point == Decimal(-1000000)
    assert economics.promoted_profit.upper == Decimal(-800000)
    assert economics.incremental_profit.lower == Decimal(-3600000)
    assert economics.incremental_profit.upper == Decimal(-3200000)


def test_multi_scenario_comparison_preserves_input_order_and_requires_review() -> None:
    first = scenario(scenario_id="scenario-first")
    second = scenario(scenario_id="scenario-second", promotion_unit_price="85000")
    report = compare_scenarios(request(scenarios=[first, second]))
    assert report.request_id == "campaign-1"
    assert [item.scenario_id for item in report.scenarios] == [
        "scenario-first",
        "scenario-second",
    ]
    assert report.selection_status == "manual_review_required"
    assert report.selected_scenario_id is None
    assert report.budget_scope == "per_scenario_screen_only"
    assert "not allocated across a portfolio" in report.limitation


def manager_policy(hurdle: str = "0", currency: str = "IRR") -> ManagerHurdlePolicy:
    return ManagerHurdlePolicy(
        minimum_incremental_profit=hurdle,
        currency=currency,
        reference="sales-approved-hurdle-2026-10-11",
        approved_by="sales-manager",
        as_of_date=date(2026, 10, 11),
    )


def test_hurdle_policy_trims_approver_metadata_and_rejects_blank() -> None:
    policy = ManagerHurdlePolicy(
        minimum_incremental_profit=0,
        currency="IRR",
        reference="  finance-note  ",
        approved_by="  manager  ",
        as_of_date=date(2026, 10, 11),
    )
    assert policy.reference == "finance-note"
    assert policy.approved_by == "manager"
    with pytest.raises(ValidationError):
        ManagerHurdlePolicy(
            minimum_incremental_profit=0,
            currency="IRR",
            reference="  ",
            approved_by="manager",
            as_of_date=date(2026, 10, 11),
        )


def test_api_comparison_contract_caps_scenario_count() -> None:
    many = [scenario(scenario_id=f"scenario-{index}") for index in range(101)]
    with pytest.raises(ValidationError, match="at most 100 scenarios"):
        ManagerScenarioComparisonRequest(
            optimization=request(scenarios=many),
            policy=manager_policy(),
        )


def test_decision_policy_abstains_when_sensitivity_interval_crosses_hurdle() -> None:
    result = evaluate_manager_policy(compare_scenarios(request()), manager_policy())
    assert result.assessments[0].decision == ScenarioDecision.HURDLE_NOT_RESOLVED
    assert result.selection_status == "manual_review_required"
    assert result.selected_scenario_id is None
    assert "نه بازهٔ اطمینان" in result.limitation


def test_decision_policy_only_marks_candidate_when_lower_case_meets_hurdle() -> None:
    strong = scenario(
        scenario_id="strong",
        fixed_trade_spend="0",
        projected_demand_units=ProjectionInterval(point=150, lower=140, upper=160),
    )
    result = evaluate_manager_policy(
        compare_scenarios(request(strong)), manager_policy("500000")
    )
    assert result.assessments[0].decision == ScenarioDecision.CANDIDATE_FOR_HUMAN_REVIEW
    assert result.assessments[0].incremental_profit_lower == Decimal(960000)
    assert "نامزدی" in result.assessments[0].explanation


def test_hurdle_equal_to_lower_is_candidate_and_equal_to_upper_is_unresolved() -> None:
    strong = scenario(
        scenario_id="boundary",
        fixed_trade_spend="0",
        projected_demand_units=ProjectionInterval(point=150, lower=140, upper=160),
    )
    comparison = compare_scenarios(request(strong))
    bounds = comparison.scenarios[0].conditional_economics.incremental_profit
    at_lower = evaluate_manager_policy(comparison, manager_policy(str(bounds.lower)))
    at_upper = evaluate_manager_policy(comparison, manager_policy(str(bounds.upper)))
    assert at_lower.assessments[0].decision == ScenarioDecision.CANDIDATE_FOR_HUMAN_REVIEW
    assert at_upper.assessments[0].decision == ScenarioDecision.HURDLE_NOT_RESOLVED


def test_manager_policy_response_preserves_auditable_economic_breakdown() -> None:
    result = evaluate_manager_policy(compare_scenarios(request()), manager_policy())
    assessment = result.assessments[0]

    assert assessment.conditional_economics.baseline_profit == Decimal(2400000)
    assert assessment.conditional_economics.promoted_profit.lower == Decimal(2060000)
    assert assessment.conditional_economics.promoted_profit.point == Decimal(2300000)
    assert assessment.conditional_economics.promoted_profit.upper == Decimal(2780000)
    assert [case.case for case in assessment.economic_sensitivity.cases] == [
        "downside",
        "expected",
        "upside",
    ]
    assert assessment.discount_rate == Decimal("0.1")
    assert assessment.projected_unit_contribution == Decimal(24000)
    assert assessment.projected_trade_spend == Decimal(220000)
    assert assessment.sellable_inventory_units == 180


def test_decision_policy_below_hurdle_is_not_automatic_rejection() -> None:
    weak = scenario(
        scenario_id="weak",
        promotion_unit_price="70000",
        supplier_funding_per_unit="0",
        fixed_trade_spend="100000",
        variable_trade_spend_per_unit="0",
        projected_demand_units=ProjectionInterval(point=40, lower=30, upper=50),
    )
    result = evaluate_manager_policy(
        compare_scenarios(
            request(
                weak,
                maximum_discount_rate="0.4",
                minimum_unit_contribution="-20000",
            )
        ),
        manager_policy(),
    )
    assert result.assessments[0].decision == ScenarioDecision.BELOW_MANAGER_HURDLE
    assert "دستور توقف" in result.assessments[0].explanation


def test_decision_policy_reports_constraints_before_financial_hurdle() -> None:
    blocked = scenario(
        scenario_id="blocked",
        available_inventory_units=50,
        projected_demand_units=ProjectionInterval(point=60, lower=55, upper=70),
    )
    result = evaluate_manager_policy(
        compare_scenarios(request(blocked)), manager_policy()
    )
    assert result.assessments[0].decision == ScenarioDecision.BLOCKED_BY_CONSTRAINTS
    assert result.assessments[0].blocking_reasons


def test_decision_policy_rejects_currency_mismatch() -> None:
    with pytest.raises(ValueError, match="currency must match"):
        evaluate_manager_policy(compare_scenarios(request()), manager_policy(currency="USD"))
