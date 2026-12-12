"""Canonical weekly-panel loading and quality checks for application adapters."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from promoguard.data.grain import (
    missing_identifier_counts,
    normalize_identifier_values,
)

REQUIRED_CANONICAL_COLUMNS = {
    "week_end_date",
    "store_id",
    "upc",
    "units",
    "promotion_flag",
}
CANONICAL_GRAIN = ["week_end_date", "store_id", "upc"]
CUSTOMER_HEADER_ALIASES = {
    "week_end_date": "date",
    "transaction_date": "date",
    "upc": "sku_id",
    "product_id": "sku_id",
    "store_num": "store_id",
    "quantity": "units",
}
IDENTIFIER_HEADERS = {"store_id", "store_num", "sku_id", "upc", "product_id", "promotion_id"}
CSV_MISSING_TOKENS = [
    "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan",
    "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null",
]


def normalize_panel_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Use the same header normalization for validation and domain analysis."""
    names = [str(column).strip() for column in frame.columns]
    if len(names) != len(set(names)):
        raise ValueError("Panel contains duplicate normalized column names.")
    result = frame.copy()
    result.columns = names
    return result


_ISO_CALENDAR_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]00:00:00(?:\.0+)?)?$")


def parse_weekly_calendar_dates(values: pd.Series) -> tuple[pd.Series, int]:
    """Parse day-level dates and reject ambiguous, timezone-aware, or timed values."""
    parsed: list[pd.Timestamp | pd.NaT] = []
    invalid_count = 0
    for value in values:
        if pd.isna(value):
            parsed.append(pd.NaT)
            invalid_count += 1
            continue
        if isinstance(value, str):
            text = value.strip()
            if not _ISO_CALENDAR_DATE.fullmatch(text):
                parsed.append(pd.NaT)
                invalid_count += 1
                continue
            value = text
        elif not isinstance(value, (date, datetime, pd.Timestamp, np.datetime64)):
            parsed.append(pd.NaT)
            invalid_count += 1
            continue
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError):
            parsed.append(pd.NaT)
            invalid_count += 1
            continue
        if timestamp.tz is not None or timestamp != timestamp.normalize():
            parsed.append(pd.NaT)
            invalid_count += 1
            continue
        parsed.append(timestamp.normalize())
    return pd.Series(parsed, index=values.index, dtype="datetime64[ns]"), invalid_count


def weekly_calendar_diagnostics(
    frame: pd.DataFrame, *, group_columns: list[str]
) -> tuple[int, int]:
    """Count weekday violations and absent whole weeks without imputing sales."""
    off_cadence_rows = 0
    missing_week_count = 0
    for _, group in frame.groupby(group_columns, sort=False):
        dates = pd.DatetimeIndex(group["week_end_date"].dropna().drop_duplicates().sort_values())
        if len(dates) < 2:
            continue
        invalid_dates = set(dates[dates.dayofweek != dates[0].dayofweek])
        day_steps = dates.to_series().diff().dt.days.dropna().astype(int)
        irregular = day_steps.mod(7).ne(0)
        invalid_dates.update(dates[1:][irregular.to_numpy()])
        off_cadence_rows += len(invalid_dates)
        missing_week_count += int(((day_steps // 7) - 1).where(~irregular & day_steps.gt(7), 0).sum())
    return off_cadence_rows, missing_week_count


def parse_inventory_values(values: pd.Series) -> tuple[pd.Series, int, int]:
    """Distinguish missing inventory from malformed, negative, or infinite values."""
    missing = values.isna() | values.astype("string").str.strip().eq("").fillna(False)
    numeric = pd.to_numeric(values, errors="coerce")
    invalid = ~missing & (numeric.isna() | ~np.isfinite(numeric) | numeric.lt(0))
    return numeric, int(invalid.sum()), int(missing.sum())


def _read_csv_header(source: Any) -> list[str]:
    """Read the literal CSV header without pandas' duplicate-name mangling."""
    if isinstance(source, (str, Path)):
        with Path(source).open("r", encoding="utf-8-sig", newline="") as stream:
            try:
                return next(csv.reader(stream))
            except StopIteration as error:
                raise ValueError("CSV is empty or has no header row.") from error
    if not hasattr(source, "seek") or not hasattr(source, "read"):
        raise ValueError("CSV input must be a path or a seekable file-like object.")
    source.seek(0)
    if isinstance(source, io.TextIOBase):
        try:
            return next(csv.reader(source))
        except StopIteration as error:
            raise ValueError("CSV is empty or has no header row.") from error
        finally:
            source.seek(0)
    text_stream = io.TextIOWrapper(source, encoding="utf-8-sig", newline="")
    try:
        try:
            return next(csv.reader(text_stream))
        except StopIteration as error:
            raise ValueError("CSV is empty or has no header row.") from error
    finally:
        text_stream.detach()
        source.seek(0)


def _read_csv_with_identifiers(
    source: Any,
    *,
    aliases: dict[str, str] | None = None,
    max_rows: int | None = None,
) -> pd.DataFrame:
    raw_headers = _read_csv_header(source)
    if raw_headers:
        raw_headers[0] = raw_headers[0].removeprefix("\ufeff")
    normalized_headers: list[str] = []
    for raw in raw_headers:
        cleaned = str(raw).strip()
        if aliases is not None:
            cleaned = aliases.get(cleaned.lower(), cleaned.lower())
        normalized_headers.append(cleaned)
    duplicates = sorted({name for name in normalized_headers if normalized_headers.count(name) > 1})
    if duplicates:
        raise ValueError(
            "CSV contains duplicate column names after normalization: " + ", ".join(duplicates) + "."
        )
    identifier_dtypes: dict[str, str] = {}
    non_identifier_na: dict[str, list[str]] = {}
    for raw, normalized in zip(raw_headers, normalized_headers, strict=True):
        if normalized in IDENTIFIER_HEADERS:
            identifier_dtypes[raw] = "string"
        else:
            non_identifier_na[raw] = CSV_MISSING_TOKENS
    if hasattr(source, "seek"):
        source.seek(0)
    return pd.read_csv(
        source,
        dtype=identifier_dtypes,
        encoding="utf-8-sig",
        keep_default_na=False,
        na_values=non_identifier_na,
        nrows=None if max_rows is None else max_rows + 1,
    )


def read_panel_csv(source: Any, *, max_rows: int | None = None) -> pd.DataFrame:
    """Read the canonical panel, preserving IDs and rejecting ambiguous headers."""
    return normalize_panel_columns(_read_csv_with_identifiers(source, max_rows=max_rows))


def read_customer_intake_csv(source: Any, *, max_rows: int | None = None) -> pd.DataFrame:
    """Read partner intake CSV while validating alias collisions and preserving IDs."""
    return _read_csv_with_identifiers(
        source, aliases=CUSTOMER_HEADER_ALIASES, max_rows=max_rows
    )


def resolve_weekly_panel(input_path: str | Path) -> Path:
    """Resolve either a direct CSV or a processed directory to weekly_panel.csv."""
    path = Path(input_path)
    candidate = path / "weekly_panel.csv" if path.is_dir() else path
    if not candidate.exists():
        raise FileNotFoundError(f"Weekly panel not found: {candidate}")
    if candidate.suffix.lower() != ".csv":
        raise ValueError("Weekly panel input must be a CSV file or processed-data directory.")
    return candidate


def load_weekly_panel(
    input_path: str | Path,
    *,
    max_bytes: int | None = None,
    max_rows: int | None = None,
) -> pd.DataFrame:
    """Load a canonical panel with optional byte and bounded-row safety limits."""
    panel_path = resolve_weekly_panel(input_path)
    if max_bytes is not None and panel_path.stat().st_size > max_bytes:
        raise ValueError(
            f"Weekly panel is {panel_path.stat().st_size} bytes; limit is {max_bytes} bytes."
        )
    try:
        return read_panel_csv(panel_path, max_rows=max_rows)
    except pd.errors.EmptyDataError as error:
        raise ValueError("Weekly panel CSV is empty.") from error
    except (pd.errors.ParserError, UnicodeDecodeError) as error:
        raise ValueError("Weekly panel CSV is malformed or has unsupported encoding.") from error


def validate_canonical_panel(frame: pd.DataFrame, *, max_rows: int = 1_000_000) -> dict[str, Any]:
    """Return a compact quality report for the application-facing weekly panel."""
    normalized_columns = [str(column).strip() for column in frame.columns]
    columns = set(normalized_columns)
    duplicate_column_names = sorted(
        {column for column in normalized_columns if normalized_columns.count(column) > 1}
    )
    missing_columns = sorted(REQUIRED_CANONICAL_COLUMNS - columns)
    report: dict[str, Any] = {
        "dataset": "canonical-weekly-panel",
        "grain": "week_end_date × store_id × upc",
        "rows": len(frame),
        "columns": sorted(columns),
        "missing_required_columns": missing_columns,
        "duplicate_column_names": duplicate_column_names,
        "max_rows": max_rows,
        "oversized_row_count": len(frame) > max_rows,
        "empty": frame.empty,
        "date_parse_errors": None,
        "off_cadence_rows": None,
        "missing_week_count": None,
        "missing_store_id_rows": None,
        "missing_upc_rows": None,
        "duplicate_grain_rows": None,
        "negative_units_rows": None,
        "missing_units_rows": None,
        "non_finite_units_rows": None,
        "invalid_inventory_rows": None,
        "missing_inventory_rows": None,
        "invalid_promotion_rows": None,
        "promotion_rows": None,
        "series": None,
        "date_min": None,
        "date_max": None,
        "warnings": [],
    }
    if missing_columns or duplicate_column_names:
        report["valid"] = False
        return report

    working = normalize_panel_columns(frame)
    identifier_counts = missing_identifier_counts(working, ["store_id", "upc"])
    working["store_id"] = normalize_identifier_values(working["store_id"])
    working["upc"] = normalize_identifier_values(working["upc"])
    parsed_dates, invalid_dates = parse_weekly_calendar_dates(working["week_end_date"])
    units = pd.to_numeric(working["units"], errors="coerce")
    promotions = pd.to_numeric(working["promotion_flag"], errors="coerce")
    working["week_end_date"] = parsed_dates
    working["units"] = units
    working["promotion_flag"] = promotions
    non_finite_units = units.notna() & ~np.isfinite(units)
    invalid_inventory = 0
    missing_inventory = None
    if "inventory_on_hand" in working.columns:
        _, invalid_inventory, missing_inventory = parse_inventory_values(working["inventory_on_hand"])
        if missing_inventory:
            report["warnings"].append("Inventory is missing for some rows; stockout status may be unobservable.")
    off_cadence_rows, missing_week_count = weekly_calendar_diagnostics(
        working.dropna(subset=["week_end_date"]), group_columns=["store_id", "upc"]
    )
    report.update(
        {
            "date_parse_errors": invalid_dates,
            "off_cadence_rows": off_cadence_rows,
            "missing_week_count": missing_week_count,
            "missing_store_id_rows": identifier_counts["store_id"],
            "missing_upc_rows": identifier_counts["upc"],
            "duplicate_grain_rows": int(working.duplicated(CANONICAL_GRAIN).sum()),
            "negative_units_rows": int((units < 0).sum()),
            "missing_units_rows": int(units.isna().sum()),
            "non_finite_units_rows": int(non_finite_units.sum()),
            "invalid_inventory_rows": invalid_inventory,
            "missing_inventory_rows": missing_inventory,
            "invalid_promotion_rows": int((~promotions.isin([0, 1])).sum()),
            "promotion_rows": int(promotions.eq(1).sum()),
            "series": int(working[["store_id", "upc"]].drop_duplicates().shape[0]),
            "date_min": parsed_dates.min().date().isoformat() if parsed_dates.notna().any() else None,
            "date_max": parsed_dates.max().date().isoformat() if parsed_dates.notna().any() else None,
        }
    )
    if report["oversized_row_count"]:
        report["warnings"].append("Row count exceeds the application safety limit.")
    if missing_week_count:
        report["warnings"].append(
            "Missing weekly observations are reported and not filled with zero."
        )
    if off_cadence_rows:
        report["warnings"].append(
            "Weekly calendar weekday changes within a store-product series; analysis is blocked."
        )
    fatal_values = [
        report["empty"],
        report["oversized_row_count"],
        report["date_parse_errors"],
        report["missing_store_id_rows"],
        report["missing_upc_rows"],
        report["duplicate_grain_rows"],
        report["negative_units_rows"],
        report["missing_units_rows"],
        report["non_finite_units_rows"],
        report["invalid_promotion_rows"],
        report["invalid_inventory_rows"],
        report["off_cadence_rows"],
    ]
    report["valid"] = not any(fatal_values)
    return report
