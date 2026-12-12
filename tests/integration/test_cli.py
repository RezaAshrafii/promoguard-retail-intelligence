from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

import promoguard.cli as cli_module


def run_cli(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> None:
    monkeypatch.setattr(sys, "argv", ["promoguard", *arguments])
    cli_module.main()


def test_health_command_reports_a_clean_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run_cli(monkeypatch, "health")

    assert capsys.readouterr().out.strip() == "PromoGuard core is healthy"


def test_ingest_command_refuses_missing_required_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SystemExit) as error:
        run_cli(monkeypatch, "ingest")

    assert error.value.code == 2


def test_validate_command_emits_machine_readable_quality_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    fixture = Path(__file__).parents[1] / "fixtures" / "dunnhumby_transactions.csv"
    pd.read_csv(fixture).to_csv(tmp_path / "transactions.csv", index=False)

    run_cli(monkeypatch, "validate", "--input", str(tmp_path))

    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["rows"] == 2


def test_customer_intake_command_writes_readiness_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    source = tmp_path / "partner-export.csv"
    pd.DataFrame(
        {
            "date": ["2025-01-01", "2025-01-02"],
            "store_id": ["s1", "s1"],
            "sku_id": ["p1", "p1"],
            "units": [10, 12],
            "promotion_flag": [1, 0],
        }
    ).to_csv(source, index=False)
    output = tmp_path / "intake-report"

    run_cli(monkeypatch, "customer-intake", "--input", str(source), "--output", str(output))

    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ready_for_observational_audit"
    assert json.loads(
        (output / "customer-intake-quality-report.json").read_text("utf-8")
    )["valid"] is True


def test_customer_intake_accepts_versioned_explicit_contract(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    source = tmp_path / "weekly-export.csv"
    pd.DataFrame(
        {
            "week_end_date": ["2025-01-07", "2025-01-14"],
            "store_id": ["s1", "s1"],
            "upc": ["p1", "p1"],
            "units": [10, 12],
            "promotion_flag": [0, 1],
        }
    ).to_csv(source, index=False)
    contract = Path(__file__).parents[2] / "data_contracts" / "customer_data_contract.v1.example.json"
    output = tmp_path / "contract-report"

    run_cli(
        monkeypatch,
        "customer-intake",
        "--input",
        str(source),
        "--contract",
        str(contract),
        "--output",
        str(output),
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["contract_version"] == "customer-data-contract.v1"
    assert payload["contract_mode"] == "explicit"
    assert payload["contract_ready"] is True
    assert payload["status"] == "ready_for_observational_audit"


def test_customer_intake_strict_mode_writes_report_and_exits_nonzero_when_blocked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    source = tmp_path / "personal-export.csv"
    pd.DataFrame(
        {
            "date": ["2025-01-01"],
            "store_id": ["s1"],
            "sku_id": ["p1"],
            "units": [10],
            "شماره تماس": ["09120000000"],
        }
    ).to_csv(source, index=False)
    output = tmp_path / "strict-report"

    with pytest.raises(SystemExit) as error:
        run_cli(
            monkeypatch,
            "customer-intake",
            "--strict",
            "--input",
            str(source),
            "--output",
            str(output),
        )

    assert error.value.code == 2
    report = json.loads((output / "customer-intake-quality-report.json").read_text("utf-8"))
    assert report["processing_allowed"] is False


def test_customer_intake_csv_keeps_distinct_leading_zero_identifiers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    source = tmp_path / "partner-export.csv"
    source.write_text(
        "date,store_id,sku_id,units\n"
        "2025-01-01,001,00010,10\n2025-01-01,1,00010,11\n",
        encoding="utf-8-sig",
    )
    output = tmp_path / "report"
    run_cli(monkeypatch, "customer-intake", "--input", str(source), "--output", str(output))
    payload = json.loads(capsys.readouterr().out)
    assert payload["duplicate_grain_rows"] == 0
    assert payload["missing_identifier_rows"] == {"store_id": 0, "sku_id": 0}


def test_uplift_command_writes_exact_domain_payload(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.csv.gz"
    source.write_bytes(b"placeholder")
    output = tmp_path / "report"
    expected = {"benchmark": "test", "gate": {"promotion_allowed": False}}
    monkeypatch.setattr(cli_module, "evaluate_uplift_models", lambda *args, **kwargs: expected)

    run_cli(
        monkeypatch,
        "uplift-benchmark",
        "--input",
        str(source),
        "--output",
        str(output),
    )

    stored = json.loads((output / "criteo-uplift-model-ranking-vunversioned.json").read_text("utf-8"))
    assert stored == expected
    assert json.loads(capsys.readouterr().out) == expected


def test_experiment_evaluate_writes_hillstrom_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    source = tmp_path / "hillstrom.csv"
    source.write_text("placeholder", encoding="utf-8")
    output = tmp_path / "report"
    expected = {"benchmark": "hillstrom-email-analytics-2008", "comparisons": []}
    monkeypatch.setattr(cli_module, "evaluate_hillstrom_csv", lambda *args, **kwargs: expected)

    run_cli(
        monkeypatch,
        "experiment-evaluate",
        "--input",
        str(source),
        "--output",
        str(output),
    )

    assert json.loads((output / "hillstrom-experiment-report.json").read_text("utf-8")) == expected
    assert json.loads(capsys.readouterr().out)["result"] == expected
