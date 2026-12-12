import hashlib
import json
import sys

import pandas as pd
import pytest

import tools.prepare_complete_journey_benchmark as complete_journey
from apps.api.main import _source_notes


def test_week_index_benchmark_explains_synthetic_calendar_and_aggregation() -> None:
    notes = _source_notes(
        {
            "schema_version": "2.0.0",
            "source_dataset": "dunnhumby The Complete Journey derived weekly promotion-sales aggregate",
            "output_sha256": "a" * 64,
        }
    )

    assert len(notes) == 2
    assert "تاریخ واقعی نیستند" in notes[0]
    assert "همهٔ فروشگاه‌ها" in notes[1]
    assert "اثر علّی" not in " ".join(notes)


def test_customer_files_do_not_receive_benchmark_specific_warning() -> None:
    assert _source_notes(None) == []
    assert _source_notes({"source_dataset": "customer sales", "output_sha256": "a" * 64}) == []


def _aggregate_fixture() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "PRODUCT_ID": [908846] * 102,
            "WEEK_NO": list(range(1, 103)),
            "Units": [float(value) for value in range(102)],
            "Sales": [float(value * 2) for value in range(102)],
            "OnDisplay_AnyStore": [False] * 70 + [True] + [False] * 31,
            "InMailer_AnyStore": ["false"] * 102,
        }
    )


def test_aggregate_conversion_keeps_source_method_and_checksums_separate(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "aggregate.parquet"
    source.write_bytes(b"source-sentinel")
    monkeypatch.setattr(complete_journey, "SOURCE", source)
    monkeypatch.setattr(complete_journey, "SOURCE_ARCHIVE", tmp_path / "missing.zip")
    monkeypatch.setattr(complete_journey, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(
        complete_journey.pd, "read_parquet", lambda *_args, **_kwargs: _aggregate_fixture()
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["prepare_complete_journey_benchmark", "--source", "aggregate-display-mailer"],
    )

    complete_journey.main()

    output = tmp_path / "output" / (
        "week-index-not-real-dates_complete-journey_product-908846_aggregate-display-mailer_"
        f"{hashlib.sha256(source.read_bytes()).hexdigest()[:12]}.csv"
    )
    metadata = json.loads(output.with_suffix(".metadata.json").read_text("utf-8"))
    assert metadata["schema_version"] == "2.0.0"
    assert metadata["derivation_method"] == "aggregate_display_or_mailer_any_store"
    assert metadata["source_sha256"] == hashlib.sha256(b"source-sentinel").hexdigest()
    assert metadata["output_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert metadata["promotion_week_indices"] == [71]
    assert metadata["license_status"].startswith("review_required")


def test_aggregate_conversion_rejects_duplicate_or_missing_week_indices(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "aggregate.parquet"
    source.touch()
    frame = _aggregate_fixture()
    frame.loc[101, "WEEK_NO"] = 101
    monkeypatch.setattr(complete_journey, "SOURCE", source)
    monkeypatch.setattr(complete_journey.pd, "read_parquet", lambda *_args, **_kwargs: frame)
    with pytest.raises(SystemExit, match="exactly one unique"):
        complete_journey._build_from_aggregate()


def test_aggregate_boolean_parser_does_not_treat_false_strings_as_true() -> None:
    parsed = complete_journey._boolean_column(
        pd.Series(["false", "true", "0", "1"]), "flag"
    )
    assert parsed.tolist() == [False, True, False, True]
    with pytest.raises(SystemExit, match="invalid boolean"):
        complete_journey._boolean_column(pd.Series(["maybe"]), "flag")
