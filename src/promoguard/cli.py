"""Small command-line entry point for the initial scaffold."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd
from pydantic import ValidationError

from promoguard.causal.criteo_uplift import evaluate_criteo_uplift, evaluate_uplift_models
from promoguard.data.contracts import CustomerDataContract
from promoguard.data.dunnhumby import build_panel, load_dataset, validate_transactions
from promoguard.data.intake import assess_partner_intake
from promoguard.data.panel import (
    load_weekly_panel,
    read_customer_intake_csv,
    resolve_weekly_panel,
)
from promoguard.experiments.hillstrom import (
    HillstromAnalysisConfig,
    evaluate_hillstrom_csv,
)
from promoguard.forecasting.evaluation import evaluate_backtest
from promoguard.insights.promotion_audit import (
    AuditPolicy,
    ContributionAssumption,
    audit_promotion_event,
    select_representative_event,
)


def main() -> None:
    parser = argparse.ArgumentParser(prog="promoguard")
    parser.add_argument(
        "command",
        choices=[
            "health",
            "ingest",
            "validate",
            "customer-intake",
            "forecast-evaluate",
            "promotion-audit",
            "causal-benchmark",
            "uplift-benchmark",
            "experiment-evaluate",
        ],
        nargs="?",
        default="health",
    )
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--store-id")
    parser.add_argument("--upc")
    parser.add_argument("--start-date")
    parser.add_argument("--assumed-contribution-per-incremental-unit", type=float)
    parser.add_argument("--contribution-currency")
    parser.add_argument("--contribution-assumption-source")
    parser.add_argument("--audit-policy", type=Path)
    parser.add_argument(
        "--contract",
        type=Path,
        help="JSON file containing the versioned customer-data contract",
    )
    parser.add_argument("--chunksize", type=int, default=250_000)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit with status 2 after writing the intake report when processing is blocked",
    )
    parser.add_argument("--primary-outcome", choices=["spend", "conversion", "visit"], default="spend")
    parser.add_argument("--minimum-effect-per-person", type=float)
    args = parser.parse_args()
    if args.command == "health":
        print("PromoGuard core is healthy")
    elif args.command == "ingest":
        if args.input is None or args.output is None:
            parser.error("ingest requires --input and --output")
        result = build_panel(args.input, args.output)
        print(json.dumps(result, indent=2, default=str))
    elif args.command == "validate":
        if args.input is None:
            parser.error("validate requires --input")
        frames = load_dataset(args.input)
        print(json.dumps(validate_transactions(frames["transactions"]), indent=2, default=str))
    elif args.command == "customer-intake":
        if args.input is None or args.output is None:
            parser.error("customer-intake requires --input and --output")
        if args.input.suffix.lower() != ".csv":
            parser.error("customer-intake currently accepts a CSV export")
        try:
            partner_frame = read_customer_intake_csv(args.input, max_rows=1_000_000)
        except (ValueError, pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError) as error:
            parser.error(f"customer CSV is malformed: {error}")
        contract = None
        if args.contract is not None:
            try:
                contract = CustomerDataContract.model_validate_json(
                    args.contract.read_text(encoding="utf-8")
                )
            except (OSError, UnicodeDecodeError, ValidationError, ValueError) as error:
                parser.error(f"customer data contract is invalid: {error}")
        report = assess_partner_intake(partner_frame, contract=contract)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "customer-intake-quality-report.json").write_text(
            json.dumps(report, indent=2, default=str), encoding="utf-8"
        )
        print(json.dumps(report, indent=2, default=str))
        if args.strict and not report["processing_allowed"]:
            raise SystemExit(2)
    elif args.command == "forecast-evaluate":
        if args.input is None or args.output is None:
            parser.error("forecast-evaluate requires --input and --output")
        try:
            panel = load_weekly_panel(args.input, max_rows=1_000_000)
        except (FileNotFoundError, ValueError) as error:
            parser.error(str(error))
        source_path = resolve_weekly_panel(args.input)
        source_digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
        result = evaluate_backtest(
            panel,
            dataset_name=source_path.name,
            source_sha256=source_digest,
            source_notes=["Source filename and SHA-256 identify the exact input bytes."],
        )
        args.output.mkdir(parents=True, exist_ok=True)
        compact_result = {
            key: value
            for key, value in result.items()
            if key not in {"segment_metrics", "table_rows"}
        }
        (args.output / "forecast-evaluation.json").write_text(
            json.dumps(compact_result, indent=2, default=str), encoding="utf-8"
        )
        pd.DataFrame(result["table_rows"]).to_csv(
            args.output / "forecast-evaluation.csv", index=False
        )
        eligibility = result["eligibility"]
        eligibility_rows = []
        for fold in eligibility["folds"]:
            eligibility_rows.append(
                {
                    "fold": fold["fold"],
                    "non_promotion_test_rows": fold["non_promotion_test_rows"],
                    "paired_rows": fold["paired_rows"],
                    "paired_coverage_ratio": fold["paired_coverage_ratio"],
                    "rows_excluded": fold["rows_excluded"],
                    **fold["exclusion_reasons"],
                }
            )
        pd.DataFrame(eligibility_rows).to_csv(
            args.output / "forecast-eligibility.csv", index=False
        )
        segment_rows = [
            row
            for rows in result["segment_metrics"].values()
            for row in rows
        ]
        pd.DataFrame(segment_rows).to_csv(
            args.output / "forecast-segment-metrics.csv", index=False
        )
        print(json.dumps(compact_result, indent=2, default=str))
    elif args.command == "promotion-audit":
        if args.input is None or args.output is None:
            parser.error("promotion-audit requires --input and --output")
        try:
            panel = load_weekly_panel(args.input, max_rows=1_000_000)
        except (FileNotFoundError, ValueError) as error:
            parser.error(str(error))
        supplied_keys = [args.store_id, args.upc, args.start_date]
        if any(supplied_keys) and not all(supplied_keys):
            parser.error("provide --store-id, --upc, and --start-date together, or omit all three")
        contribution_values = [
            args.assumed_contribution_per_incremental_unit,
            args.contribution_currency,
            args.contribution_assumption_source,
        ]
        if any(value is not None for value in contribution_values) and not all(
            value is not None for value in contribution_values
        ):
            parser.error(
                "provide assumed contribution, currency, and assumption source together, or omit all three"
            )
        contribution_assumption = (
            ContributionAssumption(
                amount_per_incremental_unit=args.assumed_contribution_per_incremental_unit,
                currency=args.contribution_currency,
                source=args.contribution_assumption_source,
            )
            if all(value is not None for value in contribution_values)
            else None
        )
        policy = (
            AuditPolicy.model_validate_json(args.audit_policy.read_text(encoding="utf-8"))
            if args.audit_policy is not None
            else AuditPolicy()
        )
        evidence_refs = [
            "docs/data-acquisition.md",
            "docs/evaluation-protocol.md",
        ]
        live_forecast_report = args.output.parent / "forecast" / "forecast-evaluation.json"
        input_sha256 = hashlib.sha256(resolve_weekly_panel(args.input).read_bytes()).hexdigest()
        if live_forecast_report.exists():
            try:
                forecast_payload = json.loads(live_forecast_report.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                forecast_payload = {}
            if forecast_payload.get("source_sha256") == input_sha256:
                evidence_refs.insert(1, live_forecast_report.as_posix())
        selection = (
            {
                "store_id": args.store_id,
                "upc": args.upc,
                "start_date": args.start_date,
            }
            if all(supplied_keys)
            else select_representative_event(panel, policy=policy)
        )
        result = audit_promotion_event(
            panel,
            store_id=str(selection["store_id"]),
            upc=str(selection["upc"]),
            start_date=selection["start_date"],
            contribution_assumption=contribution_assumption,
            policy=policy,
            evidence_refs=evidence_refs,
        )
        payload = result.model_dump(mode="json")
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "promotion-audit.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        window_rows = [
            {"window": name, **getattr(result, f"{name}_window").model_dump()}
            for name in ("pre", "during", "post")
        ]
        pd.DataFrame(window_rows).to_csv(args.output / "promotion-audit-windows.csv", index=False)
        print(json.dumps(payload, indent=2))
    elif args.command == "causal-benchmark":
        if args.input is None or args.output is None:
            parser.error("causal-benchmark requires --input and --output")
        result = evaluate_criteo_uplift(args.input, chunksize=args.chunksize)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "criteo-uplift-itt-benchmark.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, indent=2))
    elif args.command == "uplift-benchmark":
        if args.input is None or args.output is None:
            parser.error("uplift-benchmark requires --input and --output")
        result = evaluate_uplift_models(args.input, chunksize=args.chunksize)
        args.output.mkdir(parents=True, exist_ok=True)
        artifact_version = str(result.get("artifact_schema_version", "unversioned"))
        (args.output / f"criteo-uplift-model-ranking-v{artifact_version}.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, indent=2))
    elif args.command == "experiment-evaluate":
        if args.input is None or args.output is None:
            parser.error("experiment-evaluate requires --input and --output")
        try:
            config = HillstromAnalysisConfig(
                primary_outcome=args.primary_outcome,
                minimum_effect_per_person=args.minimum_effect_per_person,
            )
            result = evaluate_hillstrom_csv(args.input, config)
        except (FileNotFoundError, ValueError) as error:
            parser.error(str(error))
        args.output.mkdir(parents=True, exist_ok=True)
        report_path = args.output / "hillstrom-experiment-report.json"
        report_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"report": str(report_path), "result": result}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
