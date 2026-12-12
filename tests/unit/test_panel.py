from __future__ import annotations

from io import BytesIO

import pandas as pd
import pytest

from promoguard.data.panel import (
    load_weekly_panel,
    read_customer_intake_csv,
    read_panel_csv,
    validate_canonical_panel,
)


def canonical_panel() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "week_end_date": ["2024-01-07", "2024-01-14"],
            "store_id": ["1", "1"],
            "upc": ["10", "10"],
            "units": [10.0, 12.0],
            "promotion_flag": [0, 1],
        }
    )


def test_valid_panel_returns_application_metrics() -> None:
    report = validate_canonical_panel(canonical_panel())
    assert report["valid"] is True
    assert report["rows"] == 2
    assert report["series"] == 1
    assert report["promotion_rows"] == 1
    assert report["date_min"] == "2024-01-07"


@pytest.mark.parametrize(
    ("mutation", "field"),
    [
        (lambda frame: frame.drop(columns="units"), "missing_required_columns"),
        (lambda frame: frame.assign(week_end_date=["bad-date", "2024-01-14"]), "date_parse_errors"),
        (lambda frame: frame.assign(units=[-1, 2]), "negative_units_rows"),
        (lambda frame: frame.assign(units=[float("inf"), 2]), "non_finite_units_rows"),
        (lambda frame: frame.assign(promotion_flag=[0, 2]), "invalid_promotion_rows"),
        (lambda frame: frame.assign(store_id=[None, "1"]), "missing_store_id_rows"),
        (lambda frame: frame.assign(store_id=["   ", "1"]), "missing_store_id_rows"),
        (lambda frame: frame.assign(upc=[None, "10"]), "missing_upc_rows"),
        (lambda frame: frame.assign(upc=["", "10"]), "missing_upc_rows"),
        (lambda frame: pd.concat([frame, frame.iloc[[0]]]), "duplicate_grain_rows"),
    ],
)
def test_invalid_panel_is_blocked(mutation, field: str) -> None:
    report = validate_canonical_panel(mutation(canonical_panel()))
    assert report["valid"] is False
    assert report[field]


def test_duplicate_grain_is_checked_after_identifier_normalization() -> None:
    panel = canonical_panel()
    panel.loc[1, "week_end_date"] = panel.loc[0, "week_end_date"]
    panel["store_id"] = ["1", " 1 "]
    panel["upc"] = ["10", "10 "]

    report = validate_canonical_panel(panel)

    assert report["duplicate_grain_rows"] == 1
    assert report["valid"] is False


def test_duplicate_grain_is_checked_after_date_normalization() -> None:
    panel = canonical_panel()
    panel.loc[1, "week_end_date"] = "2024-01-07T00:00:00"

    report = validate_canonical_panel(panel)

    assert report["duplicate_grain_rows"] == 1
    assert report["valid"] is False


def test_duplicate_column_names_after_trimming_are_rejected_cleanly() -> None:
    panel = canonical_panel()
    panel[" units "] = panel["units"]

    report = validate_canonical_panel(panel)

    assert report["duplicate_column_names"] == ["units"]
    assert report["valid"] is False


def test_row_safety_limit_is_enforced() -> None:
    report = validate_canonical_panel(canonical_panel(), max_rows=1)
    assert report["oversized_row_count"] is True
    assert report["valid"] is False


@pytest.mark.parametrize("value", ["01/02/2024", "2024-01-07T12:30:00", "2024-01-07T00:00:00Z"])
def test_weekly_panel_rejects_ambiguous_timed_or_timezone_dates(value: str) -> None:
    report = validate_canonical_panel(canonical_panel().assign(week_end_date=[value, "2024-01-14"]))
    assert report["valid"] is False
    assert report["date_parse_errors"] == 1


def test_weekly_panel_reports_missing_calendar_weeks_without_filling_zero() -> None:
    frame = canonical_panel()
    frame.loc[1, "week_end_date"] = "2024-01-28"
    report = validate_canonical_panel(frame)
    assert report["valid"] is True
    assert report["missing_week_count"] == 2
    assert any("not filled with zero" in warning for warning in report["warnings"])


def test_weekly_panel_blocks_a_series_that_changes_weekday() -> None:
    frame = canonical_panel()
    frame.loc[1, "week_end_date"] = "2024-01-15"
    report = validate_canonical_panel(frame)
    assert report["valid"] is False
    assert report["off_cadence_rows"] == 1


def test_loader_resolves_processed_directory(tmp_path) -> None:
    canonical_panel().to_csv(tmp_path / "weekly_panel.csv", index=False)
    loaded = load_weekly_panel(tmp_path)
    assert len(loaded) == 2


def test_loader_rejects_missing_panel(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="Weekly panel not found"):
        load_weekly_panel(tmp_path)


def test_loader_rejects_a_local_file_above_its_byte_limit(tmp_path) -> None:
    path = tmp_path / "weekly_panel.csv"
    canonical_panel().to_csv(path, index=False)

    with pytest.raises(ValueError, match="limit is 1 bytes"):
        load_weekly_panel(path, max_bytes=1)


def test_panel_reader_stops_after_limit_plus_one_row(tmp_path) -> None:
    frame = pd.DataFrame(
        {
            "week_end_date": pd.date_range("2024-01-07", periods=5, freq="7D"),
            "store_id": ["1"] * 5,
            "upc": ["001"] * 5,
            "units": [1] * 5,
            "promotion_flag": [0] * 5,
        }
    )
    path = tmp_path / "bounded.csv"
    frame.to_csv(path, index=False)

    loaded = load_weekly_panel(path, max_rows=3)
    quality = validate_canonical_panel(loaded, max_rows=3)
    assert len(loaded) == 4
    assert quality["valid"] is False
    assert quality["oversized_row_count"] is True


def test_csv_reader_preserves_identifiers_and_na_sentinel_as_literal_text(tmp_path) -> None:
    path = tmp_path / "panel.csv"
    path.write_text(
        "week_end_date,store_id,upc,units,promotion_flag\n"
        "2024-01-07,001,NA,2,0\n2024-01-07,1,00010,3,0\n",
        encoding="utf-8-sig",
    )
    loaded = load_weekly_panel(path)
    assert loaded["store_id"].tolist() == ["001", "1"]
    assert loaded["upc"].tolist() == ["NA", "00010"]
    assert validate_canonical_panel(loaded)["duplicate_grain_rows"] == 0


def test_csv_reader_rejects_duplicate_headers_before_pandas_mangles_them() -> None:
    content = BytesIO(b"week_end_date,store_id,upc,units,units,promotion_flag\n2024-01-07,1,2,3,4,0\n")
    with pytest.raises(ValueError, match="duplicate.*units"):
        read_panel_csv(content)


def test_customer_csv_reader_detects_alias_collisions_and_preserves_ids() -> None:
    valid = BytesIO(b"date,store_num,product_id,units\n2024-01-01,001,00010,2\n")
    loaded = read_customer_intake_csv(valid)
    assert loaded["store_num"].iloc[0] == "001"
    assert loaded["product_id"].iloc[0] == "00010"

    collision = BytesIO(b"date,store_id,store_num,sku_id,units\n2024-01-01,1,2,3,4\n")
    with pytest.raises(ValueError, match="duplicate.*store_id"):
        read_customer_intake_csv(collision)

    product_alias_collision = BytesIO(
        b"date,store_id,upc,sku_id,units\n2024-01-01,1,2,3,4\n"
    )
    with pytest.raises(ValueError, match="duplicate.*sku_id"):
        read_customer_intake_csv(product_alias_collision)
