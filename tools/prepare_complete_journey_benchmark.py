"""Create a reproducible, provenance-labeled weekly panel from public source data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/raw/complete-journey/agg_promo_sales_weekly.parquet"
SOURCE_ARCHIVE = ROOT / "data/raw/complete-journey/dunnhumby-complete-journey-data.zip"
OUTPUT_DIR = ROOT / "data/processed/complete-journey"
PRODUCT_ID = 908846
ANCHOR = date(2010, 1, 3)  # Display-only anchor; source has week indices, not dates.


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_from_raw_archive() -> tuple[pd.DataFrame, list[int], str]:
    """Aggregate the publisher-linked raw CSV archive without adding it to Git."""
    if not SOURCE_ARCHIVE.is_file():
        raise SystemExit(f"Missing source archive: {SOURCE_ARCHIVE}")
    with zipfile.ZipFile(SOURCE_ARCHIVE) as archive:
        transactions = pd.read_csv(
            archive.open("transaction_data.csv"),
            usecols=["PRODUCT_ID", "WEEK_NO", "QUANTITY"],
        )
        coupons = pd.read_csv(archive.open("coupon.csv"), usecols=["PRODUCT_ID", "CAMPAIGN"])
        campaigns = pd.read_csv(
            archive.open("campaign_desc.csv"), usecols=["CAMPAIGN", "START_DAY", "END_DAY"]
        )

    transactions["WEEK_NO"] = pd.to_numeric(transactions["WEEK_NO"], errors="coerce")
    transactions["QUANTITY"] = pd.to_numeric(transactions["QUANTITY"], errors="coerce")
    if transactions[["WEEK_NO", "QUANTITY"]].isna().any().any():
        raise SystemExit("Raw archive has missing or non-numeric week/quantity values")
    if not (transactions["WEEK_NO"] % 1 == 0).all():
        raise SystemExit("Raw archive week index must be integer-valued")
    product_rows = transactions.loc[transactions["PRODUCT_ID"].eq(PRODUCT_ID)].copy()
    if sorted(product_rows["WEEK_NO"].unique().tolist()) != list(range(1, 103)):
        raise SystemExit("Expected one complete, consecutive 102-week product series")
    weekly = product_rows.groupby("WEEK_NO", as_index=False)["QUANTITY"].sum()
    product_campaigns = set(coupons.loc[coupons["PRODUCT_ID"].eq(PRODUCT_ID), "CAMPAIGN"])
    campaigns = campaigns.loc[campaigns["CAMPAIGN"].isin(product_campaigns)].copy()
    promotion_weeks = [
        week
        for week in range(1, 103)
        if bool(
            (
                (campaigns["START_DAY"] <= week * 7)
                & (campaigns["END_DAY"] >= (week - 1) * 7 + 1)
            ).any()
        )
    ]
    weekly["promotion_flag"] = weekly["WEEK_NO"].isin(promotion_weeks).astype(int)
    frame = pd.DataFrame(
        {
            "week_end_date": [
                (ANCHOR + timedelta(weeks=int(week) - 1)).isoformat()
                for week in weekly["WEEK_NO"]
            ],
            "store_id": "ALL_STORES",
            "upc": str(PRODUCT_ID),
            "units": weekly["QUANTITY"].astype(float).to_list(),
            "promotion_flag": weekly["promotion_flag"].to_list(),
        }
    )
    return frame, promotion_weeks, "coupon-product campaign intervals inferred from raw publisher-linked CSVs"


def _boolean_column(values: pd.Series, name: str) -> pd.Series:
    """Parse explicit source booleans without Python's truthiness of strings."""
    mapping = {
        1: True,
        0: False,
        "1": True,
        "0": False,
        "true": True,
        "false": False,
        "yes": True,
        "no": False,
    }
    normalized = values.map(
        lambda value: value.strip().casefold() if isinstance(value, str) else value
    )
    parsed = normalized.map(mapping)
    if parsed.isna().any():
        raise SystemExit(f"Source column {name} contains missing or invalid boolean values")
    return parsed.astype(bool)


def _build_from_aggregate() -> tuple[pd.DataFrame, list[int], str]:
    try:
        source = pd.read_parquet(SOURCE)
    except ImportError as error:
        raise SystemExit("Parquet input requires the optional parquet engine; install the documented data extra.") from error
    except (OSError, ValueError) as error:
        raise SystemExit(f"Could not read the aggregate source: {error}") from error
    required = {
        "PRODUCT_ID", "WEEK_NO", "Units", "Sales",
        "OnDisplay_AnyStore", "InMailer_AnyStore",
    }
    missing = required - set(source.columns)
    if missing:
        raise SystemExit(f"Unexpected source schema; missing: {sorted(missing)}")
    selected = source.loc[source["PRODUCT_ID"].eq(PRODUCT_ID)].copy()
    selected["WEEK_NO"] = pd.to_numeric(selected["WEEK_NO"], errors="coerce")
    if selected["WEEK_NO"].isna().any() or not (selected["WEEK_NO"] % 1 == 0).all():
        raise SystemExit("Aggregate source week indices must be present and integer-valued")
    selected = selected.sort_values("WEEK_NO")
    weeks = selected["WEEK_NO"].astype(int).tolist()
    if weeks != list(range(1, 103)):
        raise SystemExit("Expected exactly one unique, consecutive 102-week product series")
    for column in ("Units", "Sales"):
        selected[column] = pd.to_numeric(selected[column], errors="coerce")
        if selected[column].isna().any() or not selected[column].map(lambda value: pd.notna(value) and abs(value) != float("inf")).all():
            raise SystemExit(f"Aggregate source {column} must be numeric and finite")
    on_display = _boolean_column(selected["OnDisplay_AnyStore"], "OnDisplay_AnyStore")
    in_mailer = _boolean_column(selected["InMailer_AnyStore"], "InMailer_AnyStore")
    event = on_display | in_mailer
    event_weeks = selected.loc[event, "WEEK_NO"].astype(int).tolist()
    frame = pd.DataFrame(
        {
            "week_end_date": [(ANCHOR + timedelta(weeks=week - 1)).isoformat() for week in weeks],
            "store_id": "ALL_STORES",
            "upc": str(PRODUCT_ID),
            "units": selected["Units"].astype(float).to_list(),
            "promotion_flag": event.astype(int).to_list(),
        }
    )
    return frame, event_weeks, "display or mailer recorded for at least one store"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("raw-coupon-archive", "aggregate-display-mailer"))
    args = parser.parse_args()
    available = {
        "raw-coupon-archive": SOURCE_ARCHIVE.is_file(),
        "aggregate-display-mailer": SOURCE.is_file(),
    }
    if args.source is None:
        candidates = [name for name, exists in available.items() if exists]
        if len(candidates) != 1:
            raise SystemExit(
                "Select --source explicitly when both sources exist (or neither is available)."
            )
        source_kind = candidates[0]
    else:
        source_kind = args.source
        if not available[source_kind]:
            raise SystemExit(f"Selected source is not available: {source_kind}")

    if source_kind == "aggregate-display-mailer":
        frame, weeks, promotion_definition = _build_from_aggregate()
        source_for_metadata = SOURCE
        method = "aggregate_display_or_mailer_any_store"
    else:
        frame, weeks, promotion_definition = _build_from_raw_archive()
        source_for_metadata = SOURCE_ARCHIVE
        method = "coupon_product_campaign_day_intersection"

    source_digest = _sha256_file(source_for_metadata)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_DIR / (
        f"week-index-not-real-dates_complete-journey_product-908846_"
        f"{source_kind}_{source_digest[:12]}.csv"
    )
    temporary = output.with_name(f"{output.name}.tmp")
    frame.to_csv(temporary, index=False)
    os.replace(temporary, output)
    output_digest = _sha256_file(output)
    metadata = {
        "schema_version": "2.0.0",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_dataset": "dunnhumby The Complete Journey derived weekly promotion-sales aggregate",
        "source_file": source_for_metadata.name,
        "source_sha256": source_digest,
        "output_sha256": output_digest,
        "derivation_method": method,
        "license_status": "review_required_before_external_or_commercial_use",
        "source_url": "https://github.com/bltap-plmarket/dunnhumby-complete-journey/releases/tag/v1.0-data",
        "official_dataset_page": "https://www.dunnhumby.com/source-files/",
        "product_id": PRODUCT_ID,
        "rows": len(frame),
        "week_index_range": [1, 102],
        "promotion_week_indices": weeks,
        "display_date_anchor": ANCHOR.isoformat(),
        "display_date_warning": "Dates are synthetic labels preserving weekly order; the source supplies week indices, not calendar dates.",
        "aggregation_warning": f"All stores are aggregated; promotion flag definition: {promotion_definition}.",
        "sales_value_included_in_customer_panel": False,
        "limitation": "Observed association only. This dataset cannot establish incremental causal impact or profit.",
    }
    metadata_path = output.with_suffix(".metadata.json")
    metadata_temporary = metadata_path.with_name(f"{metadata_path.name}.tmp")
    metadata_temporary.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(metadata_temporary, metadata_path)
    print(f"Created {output.name} ({len(frame)} rows)")
    print(f"Promotion weeks: {weeks}; preceding weeks: {weeks[0] - 1}; following weeks: {102 - weeks[-1]}")


if __name__ == "__main__":
    main()
