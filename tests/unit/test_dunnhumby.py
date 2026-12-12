from pathlib import Path

import pandas as pd
import pytest

from promoguard.data.dunnhumby import (
    _normalize_identifier,
    build_weekly_panel,
    find_workbook,
    load_dataset,
    load_workbook,
    validate_transactions,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "dunnhumby_transactions.csv"


def valid_frame() -> pd.DataFrame:
    return pd.read_csv(FIXTURE)


def test_quality_report_accepts_valid_fixture() -> None:
    report = validate_transactions(valid_frame())
    assert report["valid"] is True
    assert report["promotion_rows"] == 1
    assert report["global_week_gaps"] == 0


def test_quality_report_flags_negative_units() -> None:
    frame = valid_frame()
    frame.loc[0, "UNITS"] = -1
    report = validate_transactions(frame)
    assert report["negative_values"]["UNITS"] == 1
    assert report["valid"] is False


def test_quality_report_flags_missing_column() -> None:
    report = validate_transactions(valid_frame().drop(columns="BASE_PRICE"))
    assert report["missing_required_columns"] == ["BASE_PRICE"]
    assert report["valid"] is False


def test_quality_report_flags_invalid_date() -> None:
    frame = valid_frame()
    frame.loc[0, "WEEK_END_DATE"] = "not-a-date"
    report = validate_transactions(frame)
    assert report["date_parse_errors"] == 1
    assert report["valid"] is False


def test_quality_report_flags_duplicate_grain() -> None:
    frame = pd.concat([valid_frame(), valid_frame().iloc[[0]]], ignore_index=True)
    report = validate_transactions(frame)
    assert report["duplicate_grain_rows"] == 1
    assert report["valid"] is False


def test_quality_report_rejects_non_finite_or_missing_units() -> None:
    infinite = valid_frame()
    infinite["UNITS"] = infinite["UNITS"].astype("float64")
    infinite.loc[0, "UNITS"] = float("inf")
    infinite_report = validate_transactions(infinite)
    assert infinite_report["numeric_non_finite_values"]["UNITS"] == 1
    assert infinite_report["valid"] is False

    missing = valid_frame()
    missing.loc[0, "UNITS"] = None
    missing_report = validate_transactions(missing)
    assert missing_report["numeric_missing_values"]["UNITS"] == 1
    assert missing_report["valid"] is False


@pytest.mark.parametrize(
    ("column", "value"),
    [("STORE_NUM", None), ("STORE_NUM", "   "), ("UPC", None), ("UPC", "")],
)
def test_quality_report_rejects_missing_or_blank_grain_identifier(column, value) -> None:
    frame = valid_frame()
    frame[column] = frame[column].astype("object")
    frame.loc[0, column] = value

    report = validate_transactions(frame)

    assert report["missing_grain_identifiers"][column] == 1
    assert report["valid"] is False


def test_quality_report_flags_non_numeric_price() -> None:
    frame = valid_frame()
    frame["PRICE"] = frame["PRICE"].astype("object")
    frame.loc[0, "PRICE"] = "unknown"
    report = validate_transactions(frame)
    assert report["numeric_parse_errors"]["PRICE"] == 1
    assert report["valid"] is False


def test_quality_report_flags_invalid_promotion_value() -> None:
    frame = valid_frame()
    frame.loc[0, "FEATURE"] = 2
    report = validate_transactions(frame)
    assert report["invalid_promotion_values"]["FEATURE"] == 1
    assert report["valid"] is False


def test_quality_report_flags_tpr_only_conflict() -> None:
    frame = valid_frame()
    frame.loc[0, ["FEATURE", "TPR_ONLY"]] = 1
    report = validate_transactions(frame)
    assert report["promotion_flag_conflict_rows"] == 1
    assert report["valid"] is False


def test_missing_price_is_preserved_as_warning() -> None:
    frame = valid_frame()
    frame.loc[0, "PRICE"] = None
    report = validate_transactions(frame)
    assert report["numeric_missing_values"]["PRICE"] == 1
    assert report["valid"] is True
    assert report["warnings"]


def test_zero_price_promotion_is_preserved_as_warning() -> None:
    frame = valid_frame()
    frame.loc[0, ["PRICE", "SPEND"]] = 0
    report = validate_transactions(frame)
    assert report["zero_price_with_sales_rows"] == 1
    assert report["valid"] is True
    assert any("Zero-price" in warning for warning in report["warnings"])


def test_processed_directory_loader(tmp_path: Path) -> None:
    valid_frame().to_csv(tmp_path / "transactions.csv", index=False)
    frames = load_dataset(tmp_path)
    assert len(frames["transactions"]) == 2


def test_canonical_panel_derives_promotion_and_discount() -> None:
    panel = build_weekly_panel({"transactions": valid_frame()})
    assert panel.loc[0, "promotion_flag"] == 1
    assert panel.loc[0, "discount_depth"] == 0.2
    assert list(panel.columns[:3]) == ["week_end_date", "store_id", "upc"]


def test_canonical_panel_collapses_conflicting_store_lookup() -> None:
    stores = pd.DataFrame(
        {
            "STORE_ID": [101, 101],
            "STORE_NAME": ["Example", "Example"],
            "SEG_VALUE_NAME": ["MAINSTREAM", "UPSCALE"],
        }
    )
    panel = build_weekly_panel({"transactions": valid_frame(), "stores": stores})
    assert len(panel) == 2
    assert panel.loc[0, "seg_value_name"] == "MAINSTREAM | UPSCALE"


def test_price_above_base_does_not_create_negative_discount() -> None:
    frame = valid_frame()
    frame.loc[0, ["PRICE", "BASE_PRICE"]] = [3.0, 2.5]
    panel = build_weekly_panel({"transactions": frame})
    assert pd.isna(panel.loc[0, "discount_depth"])


@pytest.mark.parametrize("value", ["1.5", "-1", "9223372036854775808", float(2**54)])
def test_identifier_normalization_rejects_fraction_negative_overflow_and_unsafe_float(value) -> None:
    with pytest.raises(ValueError):
        _normalize_identifier(pd.Series([value]))


def test_identifier_normalization_preserves_exact_integer_strings() -> None:
    normalized = _normalize_identifier(pd.Series(["000123", "9007199254740993"], dtype="object"))
    assert normalized.tolist() == ["123", "9007199254740993"]


def test_quality_report_rejects_fractional_identifiers_and_invalid_calendar_year() -> None:
    fractional = valid_frame()
    fractional["UPC"] = fractional["UPC"].astype("object")
    fractional.loc[0, "UPC"] = "123.5"
    report = validate_transactions(fractional)
    assert report["grain_identifier_parse_errors"]["UPC"] == 1
    assert report["valid"] is False

    invalid_year = valid_frame()
    invalid_year.loc[0, "WEEK_END_DATE"] = "2201-01-01"
    year_report = validate_transactions(invalid_year)
    assert year_report["invalid_calendar_dates"] == 1
    assert year_report["valid"] is False


def test_quality_report_rejects_empty_and_duplicate_trimmed_headers() -> None:
    assert validate_transactions(valid_frame().iloc[0:0])["empty_source"] is True
    duplicate_headers = valid_frame()
    duplicate_headers.columns = [
        " WEEK_END_DATE " if column == "STORE_NUM" else column
        for column in duplicate_headers.columns
    ]
    report = validate_transactions(duplicate_headers)
    assert report["duplicate_column_names"] == 1
    assert report["valid"] is False


def test_find_workbook_requires_an_explicit_path_if_directory_has_multiple(tmp_path: Path) -> None:
    (tmp_path / "one.xlsx").write_bytes(b"not opened")
    (tmp_path / "two.xlsm").write_bytes(b"not opened")
    with pytest.raises(ValueError, match="Multiple Excel workbooks"):
        find_workbook(tmp_path)
    assert find_workbook(tmp_path / "one.xlsx").name == "one.xlsx"


def test_load_workbook_rejects_header_only_transaction_sheet(tmp_path: Path) -> None:
    path = tmp_path / "header-only.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame([["metadata"], list(REQUIRED_FOR_TEST)]).to_excel(
            writer, sheet_name="dh Transaction Data", header=False, index=False
        )
        pd.DataFrame([["metadata"], ["STORE_ID"]]).to_excel(
            writer, sheet_name="dh Store Lookup", header=False, index=False
        )
        pd.DataFrame([["metadata"], ["UPC"]]).to_excel(
            writer, sheet_name="dh Products Lookup", header=False, index=False
        )
    with pytest.raises(ValueError, match="empty or missing required columns"):
        load_workbook(path)


REQUIRED_FOR_TEST = [
    "WEEK_END_DATE", "STORE_NUM", "UPC", "UNITS", "VISITS", "HHS", "SPEND", "PRICE",
    "BASE_PRICE", "FEATURE", "DISPLAY", "TPR_ONLY",
]
