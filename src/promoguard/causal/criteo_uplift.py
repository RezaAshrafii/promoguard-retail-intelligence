"""Chunk-safe validation and intention-to-treat summaries for Criteo Uplift v2.1.

The Criteo source is a public randomized advertising-experiment benchmark.  This module is
deliberately separate from PromoGuard's retail panel: it does not make a retail causal claim,
estimate per-user counterfactual truth, or use post-treatment ``exposure`` as a feature.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

CRITEO_UPLIFT_V21_SOURCE_URL = (
    "https://criteostorage.blob.core.windows.net/criteo-research-datasets/"
    "criteo-uplift-v2.1.csv.gz"
)
CRITEO_UPLIFT_V21_DATASET_PAGE = "https://ailab.criteo.com/criteo-uplift-prediction-dataset/"
CRITEO_UPLIFT_V21_LICENSE = "CC BY-NC-SA 4.0"
FEATURE_COLUMNS = tuple(f"f{index}" for index in range(12))
TREATMENT_COLUMN = "treatment"
OUTCOME_COLUMNS = ("visit", "conversion")
POST_TREATMENT_COLUMNS = ("exposure",)
REQUIRED_COLUMNS = (*FEATURE_COLUMNS, TREATMENT_COLUMN, *OUTCOME_COLUMNS, *POST_TREATMENT_COLUMNS)
NORMAL_95_Z = 1.959963984540054
DEFAULT_SPLIT_SEED = 20260905
DEFAULT_TRAIN_SAMPLE_MODULUS = 20
DEFAULT_BOOTSTRAP_REPLICATES = 50
LOGISTIC_MAX_ITER = 1_000


def sha256_file(path: Path) -> str:
    """Return a checksum while keeping the source file out of memory."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_criteo_uplift_frame(frame: pd.DataFrame) -> dict[str, Any]:
    """Validate one in-memory chunk against the documented Criteo v2.1 contract."""
    columns = set(frame.columns)
    missing_columns = sorted(set(REQUIRED_COLUMNS) - columns)
    unexpected_columns = sorted(columns - set(REQUIRED_COLUMNS))
    binary_invalid_counts: dict[str, int] = {}
    feature_invalid_counts: dict[str, int] = {}

    for column in (TREATMENT_COLUMN, *OUTCOME_COLUMNS, *POST_TREATMENT_COLUMNS):
        if column not in frame:
            continue
        numeric = pd.to_numeric(frame[column], errors="coerce")
        binary_invalid_counts[column] = int((numeric.isna() | ~numeric.isin([0, 1])).sum())

    for column in FEATURE_COLUMNS:
        if column not in frame:
            continue
        numeric = pd.to_numeric(frame[column], errors="coerce")
        feature_invalid_counts[column] = int((numeric.isna() | ~numeric.map(math.isfinite)).sum())

    return {
        "rows": len(frame),
        "missing_columns": missing_columns,
        "unexpected_columns": unexpected_columns,
        "binary_invalid_counts": binary_invalid_counts,
        "feature_invalid_counts": feature_invalid_counts,
        "valid": not missing_columns
        and not unexpected_columns
        and not any(binary_invalid_counts.values())
        and not any(feature_invalid_counts.values()),
    }


def _require_valid_chunk(frame: pd.DataFrame) -> None:
    report = validate_criteo_uplift_frame(frame)
    if not report["valid"]:
        raise ValueError(f"Criteo Uplift v2.1 contract failed: {report}")


def _empty_arm_statistics() -> dict[str, dict[str, float]]:
    return {
        "treated": {"n": 0.0, "visit": 0.0, "conversion": 0.0},
        "control": {"n": 0.0, "visit": 0.0, "conversion": 0.0},
    }


def _empty_feature_statistics() -> dict[str, dict[str, dict[str, float]]]:
    return {
        feature: {
            "treated": {"n": 0.0, "sum": 0.0, "sum_squares": 0.0},
            "control": {"n": 0.0, "sum": 0.0, "sum_squares": 0.0},
        }
        for feature in FEATURE_COLUMNS
    }


def _update_statistics(
    frame: pd.DataFrame,
    arm_statistics: dict[str, dict[str, float]],
    feature_statistics: dict[str, dict[str, dict[str, float]]],
) -> None:
    treatment = frame[TREATMENT_COLUMN].astype("int8")
    for arm_name, arm_value in (("treated", 1), ("control", 0)):
        mask = treatment.eq(arm_value)
        arm = arm_statistics[arm_name]
        arm["n"] += float(mask.sum())
        for outcome in OUTCOME_COLUMNS:
            arm[outcome] += float(frame.loc[mask, outcome].sum())
        for feature in FEATURE_COLUMNS:
            values = frame.loc[mask, feature]
            feature_arm = feature_statistics[feature][arm_name]
            feature_arm["n"] += float(mask.sum())
            feature_arm["sum"] += float(values.sum())
            feature_arm["sum_squares"] += float((values * values).sum())


def _proportion_effect(treated_successes: float, treated_n: float, control_successes: float, control_n: float) -> dict[str, float]:
    if not treated_n or not control_n:
        raise ValueError("Both treatment arms must contain at least one row.")
    treated_rate = treated_successes / treated_n
    control_rate = control_successes / control_n
    estimate = treated_rate - control_rate
    standard_error = math.sqrt(
        (treated_rate * (1 - treated_rate) / treated_n)
        + (control_rate * (1 - control_rate) / control_n)
    )
    return {
        "treated_rate": treated_rate,
        "control_rate": control_rate,
        "intention_to_treat_risk_difference": estimate,
        "normal_95_ci_low": estimate - NORMAL_95_Z * standard_error,
        "normal_95_ci_high": estimate + NORMAL_95_Z * standard_error,
        "standard_error": standard_error,
    }


def _feature_balance(feature_statistics: dict[str, dict[str, dict[str, float]]]) -> list[dict[str, float | str]]:
    rows: list[dict[str, float | str]] = []
    for feature in FEATURE_COLUMNS:
        treated = feature_statistics[feature]["treated"]
        control = feature_statistics[feature]["control"]
        treated_mean = treated["sum"] / treated["n"]
        control_mean = control["sum"] / control["n"]
        treated_variance = max(
            0.0, treated["sum_squares"] / treated["n"] - treated_mean * treated_mean
        )
        control_variance = max(
            0.0, control["sum_squares"] / control["n"] - control_mean * control_mean
        )
        pooled_standard_deviation = math.sqrt((treated_variance + control_variance) / 2)
        standardized_mean_difference = (
            (treated_mean - control_mean) / pooled_standard_deviation
            if pooled_standard_deviation
            else 0.0
        )
        rows.append(
            {
                "feature": feature,
                "treated_mean": treated_mean,
                "control_mean": control_mean,
                "standardized_mean_difference": standardized_mean_difference,
            }
        )
    return rows


def summarize_criteo_uplift_chunks(chunks: Iterable[pd.DataFrame]) -> dict[str, Any]:
    """Produce a reproducible, aggregate ITT benchmark without retaining person-level data."""
    arm_statistics = _empty_arm_statistics()
    feature_statistics = _empty_feature_statistics()
    chunks_read = 0
    rows_read = 0
    for chunk in chunks:
        _require_valid_chunk(chunk)
        _update_statistics(chunk, arm_statistics, feature_statistics)
        chunks_read += 1
        rows_read += len(chunk)
    if not rows_read:
        raise ValueError("Criteo Uplift source contained no rows.")

    treated = arm_statistics["treated"]
    control = arm_statistics["control"]
    effects = {
        outcome: _proportion_effect(treated[outcome], treated["n"], control[outcome], control["n"])
        for outcome in OUTCOME_COLUMNS
    }
    balance = _feature_balance(feature_statistics)
    return {
        "benchmark": "criteo-uplift-v2.1-randomized-itt",
        "analysis_type": "aggregate intention-to-treat comparison",
        "rows_read": rows_read,
        "chunks_read": chunks_read,
        "treatment": {
            "treated_rows": int(treated["n"]),
            "control_rows": int(control["n"]),
            "treated_fraction": treated["n"] / rows_read,
        },
        "outcome_effects": effects,
        "feature_balance": balance,
        "assumptions_and_boundaries": [
            "Uses the publisher's randomized treatment assignment as the identification basis.",
            "Estimates aggregate intention-to-treat risk differences, not individual treatment effects.",
            "Does not condition on exposure because exposure is post-treatment.",
            "Does not establish a causal effect for the dunnhumby retail panel or an Iranian business.",
            "Intervals are large-sample normal approximations for binary-outcome risk differences.",
        ],
    }


def evaluate_criteo_uplift(input_path: str | Path, *, chunksize: int = 250_000) -> dict[str, Any]:
    """Stream a publisher-downloaded Criteo CSV/GZIP file and return an aggregate benchmark."""
    if chunksize <= 0:
        raise ValueError("chunksize must be positive.")
    path = Path(input_path)
    if not path.is_file():
        raise FileNotFoundError(f"Criteo Uplift source not found: {path}")
    result = summarize_criteo_uplift_chunks(
        pd.read_csv(path, compression="infer", chunksize=chunksize)
    )
    result["source"] = {
        "dataset_page": CRITEO_UPLIFT_V21_DATASET_PAGE,
        "download_url": CRITEO_UPLIFT_V21_SOURCE_URL,
        "license": CRITEO_UPLIFT_V21_LICENSE,
        "filename": path.name,
        "sha256": sha256_file(path),
        "raw_data_committed_to_git": False,
    }
    return result


def _stable_row_hash(frame: pd.DataFrame, seed: int) -> pd.Series:
    """Hash pre-treatment features only, so assignment is stable under row reordering."""
    keys = frame[list(FEATURE_COLUMNS)].copy()
    keys["_seed"] = seed
    return pd.util.hash_pandas_object(keys, index=False).astype("uint64")


def _split_bucket(frame: pd.DataFrame, seed: int) -> pd.Series:
    """Assign deterministic buckets without using outcomes, treatment, or source row position."""
    return (_stable_row_hash(frame, seed) % 100).astype("int16")


def _training_sample_mask(frame: pd.DataFrame, modulus: int) -> pd.Series:
    """Select training rows from pre-treatment features only."""
    if modulus <= 0:
        raise ValueError("training sample modulus must be positive.")
    sample_hash = _stable_row_hash(frame, DEFAULT_SPLIT_SEED + 1_000)
    return sample_hash.mod(modulus).eq(0)


def _fit_logistic(frame: pd.DataFrame, features: list[str]) -> Pipeline:
    model = Pipeline(
        [
            ("scale", StandardScaler()),
            (
                "logistic",
                LogisticRegression(
                    max_iter=LOGISTIC_MAX_ITER,
                    solver="lbfgs",
                    random_state=DEFAULT_SPLIT_SEED,
                ),
            ),
        ]
    )
    model.fit(frame[features], frame["visit"])
    return model


def _fit_hist_gradient(frame: pd.DataFrame, features: list[str]) -> HistGradientBoostingClassifier:
    model = HistGradientBoostingClassifier(
        learning_rate=0.05,
        max_iter=100,
        max_leaf_nodes=31,
        min_samples_leaf=100,
        l2_regularization=1.0,
        random_state=DEFAULT_SPLIT_SEED,
    )
    model.fit(frame[features], frame["visit"])
    return model


def _fit_learner(frame: pd.DataFrame, learner: str) -> tuple[Any, Any | None]:
    features = list(FEATURE_COLUMNS)
    if learner == "s_learner":
        return _fit_logistic(frame, features + [TREATMENT_COLUMN]), None
    if learner == "t_learner":
        return (
            _fit_logistic(frame.loc[frame[TREATMENT_COLUMN].eq(1)], features),
            _fit_logistic(frame.loc[frame[TREATMENT_COLUMN].eq(0)], features),
        )
    if learner == "s_learner_hist_gb":
        return _fit_hist_gradient(frame, features + [TREATMENT_COLUMN]), None
    raise ValueError(f"unknown uplift learner: {learner}")


def _uplift_scores(
    frame: pd.DataFrame,
    learner: str,
    models: tuple[Any, Any | None],
) -> pd.Series:
    features = list(FEATURE_COLUMNS)
    if learner in {"s_learner", "s_learner_hist_gb"}:
        model = models[0]
        treated = frame[features].assign(treatment=1)
        control = frame[features].assign(treatment=0)
        return pd.Series(
            model.predict_proba(treated)[:, 1] - model.predict_proba(control)[:, 1],
            index=frame.index,
        )
    if learner == "t_learner":
        treated_model, control_model = models
        if control_model is None:
            raise RuntimeError("T-Learner requires separate treated and control models.")
        return pd.Series(
            treated_model.predict_proba(frame[features])[:, 1]
            - control_model.predict_proba(frame[features])[:, 1],
            index=frame.index,
        )
    raise ValueError(f"unknown uplift learner: {learner}")


def _model_diagnostics(models: tuple[Any, Any | None]) -> dict[str, Any]:
    fitted_models = [model for model in models if model is not None]
    if all(isinstance(model, Pipeline) for model in fitted_models):
        iterations = [int(model.named_steps["logistic"].n_iter_.max()) for model in fitted_models]
        return {
            "algorithm": "scaled logistic regression",
            "pipelines": len(iterations),
            "iterations": iterations,
            "max_iter": LOGISTIC_MAX_ITER,
            "all_converged": all(iteration < LOGISTIC_MAX_ITER for iteration in iterations),
            "scaled": True,
        }
    iterations = [int(model.n_iter_) for model in fitted_models]
    return {
        "algorithm": "histogram gradient boosting",
        "pipelines": len(iterations),
        "iterations": iterations,
        "max_iter": 100,
        "training_completed": True,
        "scaled": False,
        "early_stopped": all(iteration < 100 for iteration in iterations),
        "hit_iteration_budget": any(iteration == 100 for iteration in iterations),
    }


def _require_qini_inputs(frame: pd.DataFrame, score: pd.Series) -> None:
    """Reject metric inputs for which a two-arm randomized comparison is undefined."""
    missing = sorted({*FEATURE_COLUMNS, TREATMENT_COLUMN, "visit"} - set(frame.columns))
    if missing:
        raise ValueError(f"Qini input is missing required columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError("Qini input must contain at least one row.")
    if len(score) != len(frame):
        raise ValueError("Qini score length must match the frame row count.")
    if isinstance(score, pd.Series) and not score.index.equals(frame.index):
        raise ValueError("Qini score index must exactly match the frame row order.")
    score_values = np.asarray(score, dtype="float64")
    if not np.isfinite(score_values).all():
        raise ValueError("Qini scores must all be finite.")
    if not frame[TREATMENT_COLUMN].isin([0, 1]).all():
        raise ValueError("Qini treatment must contain only 0 or 1.")
    if not frame["visit"].isin([0, 1]).all():
        raise ValueError("Qini outcome must contain only 0 or 1.")
    if frame[TREATMENT_COLUMN].nunique() != 2:
        raise ValueError("Qini requires at least one treated and one control row.")


def _trapezoid_area(y: np.ndarray, x: np.ndarray) -> float:
    """Integrate adjacent curve boundaries without relying on NumPy-version aliases."""
    return float(np.sum((y[:-1] + y[1:]) * 0.5 * np.diff(x)))


def _gate_payload(checks: dict[str, object]) -> dict[str, Any]:
    """Require every predeclared gate to be literally true; missing/unknown is a failure."""
    passed = all(value is True for value in checks.values())
    return {
        **checks,
        "all_control_checks_passed": passed,
        "promotion_allowed": False,
        "reason": (
            "All predeclared benchmark QA checks passed; business-policy promotion remains disabled."
            if passed
            else "One or more predeclared benchmark QA checks failed or are unknown; no learner may be promoted."
        ),
    }


def _qini_curve(frame: pd.DataFrame, score: pd.Series) -> dict[str, Any]:
    _require_qini_inputs(frame, score)
    ranked = frame.assign(_score=np.asarray(score, dtype="float64")).sort_values(
        "_score", ascending=False, kind="mergesort"
    )
    ranked["_treated_success"] = (
        ranked["treatment"].eq(1) & ranked["visit"].eq(1)
    ).astype("int8")
    ranked["_control_success"] = (
        ranked["treatment"].eq(0) & ranked["visit"].eq(1)
    ).astype("int8")
    grouped = ranked.groupby("_score", sort=False, observed=True)
    treated_count = grouped["treatment"].sum().to_numpy(dtype="float64")
    control_count = grouped.size().to_numpy(dtype="float64") - treated_count
    treated_successes = grouped["_treated_success"].sum().to_numpy(dtype="float64")
    control_successes = grouped["_control_success"].sum().to_numpy(dtype="float64")
    cumulative_treated = np.cumsum(treated_count)
    cumulative_control = np.cumsum(control_count)
    cumulative_treated_successes = np.cumsum(treated_successes)
    cumulative_control_successes = np.cumsum(control_successes)
    control_rate = np.divide(
        cumulative_control_successes,
        cumulative_control,
        out=np.zeros_like(cumulative_control),
        where=cumulative_control != 0,
    )
    qini_boundaries = cumulative_treated_successes - cumulative_treated * control_rate
    qini_boundaries[(cumulative_treated == 0) | (cumulative_control == 0)] = 0.0
    group_rows = treated_count + control_count
    x_boundaries = np.cumsum(group_rows) / len(ranked)
    x = np.concatenate(([0.0], x_boundaries))
    qini = np.concatenate(([0.0], qini_boundaries))
    raw_auqc = _trapezoid_area(qini, x)
    random_line_auqc = 0.5 * float(qini[-1])
    qini_coefficient = raw_auqc - random_line_auqc
    points = []
    treatment_probability = float(ranked[TREATMENT_COLUMN].mean())
    ipw_group = (
        treated_successes / treatment_probability
        - control_successes / (1.0 - treatment_probability)
    )
    ipw_boundaries = np.concatenate(([0.0], np.cumsum(ipw_group)))
    for fraction in (0.10, 0.20, 0.30):
        prefix_rows = min(len(ranked), max(1, math.ceil(len(ranked) * fraction)))
        prefix_population = len(ranked) * fraction
        prefix_treated = float(np.interp(fraction, x, np.concatenate(([0.0], cumulative_treated))))
        prefix_control = float(np.interp(fraction, x, np.concatenate(([0.0], cumulative_control))))
        qini_value = float(np.interp(fraction, x, qini))
        difference_in_means = (
            float(qini_value / prefix_treated)
            if prefix_treated and prefix_control
            else None
        )
        points.append(
            {
                "fraction": fraction,
                "prefix_rows": prefix_rows,
                "prefix_population": prefix_population,
                "treated_rows": prefix_treated,
                "control_rows": prefix_control,
                "qini": qini_value,
                "qini_per_ranked_row": float(qini_value / prefix_population),
                "difference_in_means_incremental_rate": difference_in_means,
                "ipw_incremental_rate": float(np.interp(fraction, x, ipw_boundaries) / prefix_population),
            }
        )
    return {
        "raw_auqc": raw_auqc,
        "random_line_auqc": random_line_auqc,
        "qini_coefficient": qini_coefficient,
        "qini_at": points,
        "n": len(ranked),
        "qini_final": float(qini[-1]),
        "score_tie_groups": len(group_rows),
    }


def _poisson_bootstrap_qini(
    frame: pd.DataFrame,
    score: pd.Series,
    *,
    replicates: int = DEFAULT_BOOTSTRAP_REPLICATES,
    seed: int = DEFAULT_SPLIT_SEED + 3_000,
) -> dict[str, Any]:
    """Estimate fixed-ranking Qini uncertainty with reproducible Poisson multiplier weights."""
    if replicates < 2:
        raise ValueError("replicates must be at least 2.")
    _require_qini_inputs(frame, score)
    ranked = frame.assign(_score=np.asarray(score, dtype="float64")).sort_values(
        "_score", ascending=False, kind="mergesort"
    ).reset_index(drop=True)
    cells = (
        ranked.groupby(["_score", TREATMENT_COLUMN, "visit"], sort=False, observed=True)
        .size()
        .reset_index(name="rows")
        .sort_values(["_score", TREATMENT_COLUMN, "visit"], ascending=[False, True, True], kind="mergesort")
        .reset_index(drop=True)
    )
    group_codes, unique_scores = pd.factorize(cells["_score"], sort=False)
    group_count = len(unique_scores)
    treatment = cells[TREATMENT_COLUMN].to_numpy(dtype="float64")
    outcome = cells["visit"].to_numpy(dtype="float64")
    cell_rows = cells["rows"].to_numpy(dtype="float64")
    rng = np.random.default_rng(seed)
    estimates = []
    draws_attempted = 0
    maximum_draws = replicates * 100
    while len(estimates) < replicates and draws_attempted < maximum_draws:
        draws_attempted += 1
        # The sum of independent Poisson(1) row multipliers within a cell is exactly
        # Poisson(cell size). This makes the fixed-ranking bootstrap invariant to row order,
        # including when equal-score rows carry different randomized outcomes.
        weights = rng.poisson(cell_rows).astype("float64")
        treated = weights * treatment
        control = weights * (1.0 - treatment)
        treated_count = np.cumsum(np.bincount(group_codes, weights=treated, minlength=group_count))
        control_count = np.cumsum(np.bincount(group_codes, weights=control, minlength=group_count))
        treated_successes = np.cumsum(
            np.bincount(group_codes, weights=treated * outcome, minlength=group_count)
        )
        control_successes = np.cumsum(
            np.bincount(group_codes, weights=control * outcome, minlength=group_count)
        )
        control_rate = np.divide(
            control_successes,
            control_count,
            out=np.zeros(group_count, dtype="float64"),
            where=control_count != 0,
        )
        population = np.cumsum(np.bincount(group_codes, weights=weights, minlength=group_count))
        if population[-1] == 0 or treated_count[-1] == 0 or control_count[-1] == 0:
            continue
        qini = treated_successes - treated_count * control_rate
        qini[(treated_count == 0) | (control_count == 0)] = 0.0
        x = population / population[-1]
        x = np.concatenate(([0.0], x))
        qini = np.concatenate(([0.0], qini))
        raw_auqc = _trapezoid_area(qini, x)
        estimates.append(raw_auqc - 0.5 * float(qini[-1]))
    if len(estimates) < replicates:
        raise ValueError("Unable to draw enough valid two-arm bootstrap replicates.")
    lower, upper = np.percentile(estimates, [2.5, 97.5])
    return {
        "method": "Poisson(1) multiplier bootstrap conditional on the frozen ranking",
        "replicates": replicates,
        "draws_attempted": draws_attempted,
        "invalid_draws_skipped": draws_attempted - replicates,
        "seed": seed,
        "standard_error": float(np.std(estimates, ddof=1)),
        "confidence_level": 0.95,
        "ci_lower": float(lower),
        "ci_upper": float(upper),
    }


def _split_diagnostics(frame: pd.DataFrame) -> dict[str, Any]:
    counts = (
        frame.groupby([TREATMENT_COLUMN, "visit"], observed=True)
        .size()
        .rename("rows")
        .reset_index()
    )
    return {
        "rows": len(frame),
        "treatment_fraction": float(frame[TREATMENT_COLUMN].mean()),
        "strata": {
            f"{int(row.treatment)}{int(row.visit)}": int(row.rows)
            for row in counts.itertuples(index=False)
        },
        "both_treatment_arms_present": bool(frame[TREATMENT_COLUMN].nunique() == 2),
        "both_outcome_classes_present": bool(frame["visit"].nunique() == 2),
    }


def _frame_balance(frame: pd.DataFrame) -> dict[str, Any]:
    arm_statistics = _empty_arm_statistics()
    feature_statistics = _empty_feature_statistics()
    _update_statistics(frame, arm_statistics, feature_statistics)
    features = _feature_balance(feature_statistics)
    return {
        "features": features,
        "maximum_absolute_smd": max(
            abs(float(row["standardized_mean_difference"])) for row in features
        ),
    }


def _randomization_diagnostics(train: pd.DataFrame, test: pd.DataFrame) -> dict[str, Any]:
    propensity = Pipeline(
        [
            ("scale", StandardScaler()),
            (
                "logistic",
                LogisticRegression(
                    max_iter=LOGISTIC_MAX_ITER,
                    solver="lbfgs",
                    random_state=DEFAULT_SPLIT_SEED + 4_000,
                ),
            ),
        ]
    )
    propensity.fit(train[list(FEATURE_COLUMNS)], train[TREATMENT_COLUMN])
    probability = propensity.predict_proba(test[list(FEATURE_COLUMNS)])[:, 1]
    iterations = int(propensity.named_steps["logistic"].n_iter_.max())
    return {
        "purpose": "detect feature-predictable treatment assignment; not used for outcome modeling",
        "test_roc_auc": float(roc_auc_score(test[TREATMENT_COLUMN], probability)),
        "test_brier_score": float(brier_score_loss(test[TREATMENT_COLUMN], probability)),
        "probability_quantiles": {
            "p01": float(np.quantile(probability, 0.01)),
            "p50": float(np.quantile(probability, 0.50)),
            "p99": float(np.quantile(probability, 0.99)),
        },
        "common_support_fraction_0_05_to_0_95": float(
            np.mean((probability >= 0.05) & (probability <= 0.95))
        ),
        "iterations": iterations,
        "converged": iterations < LOGISTIC_MAX_ITER,
    }


def _mean_qini_points(curves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Average random-ranking policy points without silently changing their schema."""
    averaged: list[dict[str, Any]] = []
    for index, source_point in enumerate(curves[0]["qini_at"]):
        point: dict[str, Any] = {"fraction": source_point["fraction"]}
        for key in source_point:
            if key == "fraction":
                continue
            values = [curve["qini_at"][index][key] for curve in curves]
            finite_values = [float(value) for value in values if value is not None]
            point[key] = float(np.mean(finite_values)) if finite_values else None
        averaged.append(point)
    return averaged


def evaluate_uplift_models(
    input_path: str | Path,
    *,
    chunksize: int = 250_000,
    train_sample_modulus: int = DEFAULT_TRAIN_SAMPLE_MODULUS,
) -> dict[str, Any]:
    """Train transparent S/T learners on real Criteo rows and score a locked real test split."""
    if chunksize <= 0:
        raise ValueError("chunksize must be positive.")
    if train_sample_modulus <= 0:
        raise ValueError("train_sample_modulus must be positive.")
    path = Path(input_path)
    if not path.is_file():
        raise FileNotFoundError(f"Criteo Uplift source not found: {path}")
    train_parts: list[pd.DataFrame] = []
    validation_parts: list[pd.DataFrame] = []
    test_parts: list[pd.DataFrame] = []
    counts = {"train": 0, "validation": 0, "test": 0}
    chunks_read = 0
    for chunk in pd.read_csv(path, compression="infer", chunksize=chunksize):
        _require_valid_chunk(chunk)
        chunks_read += 1
        chunk = chunk.reset_index(drop=True)
        buckets = _split_bucket(chunk, DEFAULT_SPLIT_SEED).reset_index(drop=True)
        split = pd.Series("train", index=chunk.index)
        split.loc[buckets >= 70] = "validation"
        split.loc[buckets >= 85] = "test"
        for name, destination in (("train", train_parts), ("validation", validation_parts), ("test", test_parts)):
            selected = chunk.loc[split.eq(name)].copy()
            counts[name] += len(selected)
            if name == "train":
                selected = selected.loc[_training_sample_mask(selected, train_sample_modulus)]
            destination.append(selected)
    if not chunks_read:
        raise ValueError("Criteo Uplift source contained no rows.")
    train = pd.concat(train_parts, ignore_index=True)
    validation = pd.concat(validation_parts, ignore_index=True)
    test = pd.concat(test_parts, ignore_index=True)
    split_frames = {"sampled train": train, "validation": validation, "test": test}
    for split_name, split_frame in split_frames.items():
        diagnostics = _split_diagnostics(split_frame)
        if not diagnostics["rows"]:
            raise ValueError(f"{split_name} split contains no rows.")
        if not diagnostics["both_treatment_arms_present"]:
            raise ValueError(f"{split_name} split must contain treatment and control rows.")
        if not diagnostics["both_outcome_classes_present"]:
            raise ValueError(f"{split_name} split must contain both visit outcome classes.")
    results: dict[str, Any] = {}
    scores: dict[str, dict[str, pd.Series]] = {}
    convergence: dict[str, Any] = {}
    for learner in ("s_learner", "t_learner", "s_learner_hist_gb"):
        models = _fit_learner(train, learner)
        validation_score = _uplift_scores(validation, learner, models)
        test_score = _uplift_scores(test, learner, models)
        scores[learner] = {"validation": validation_score, "test": test_score}
        convergence[learner] = _model_diagnostics(models)
        validation_curve = _qini_curve(validation, validation_score)
        test_curve = _qini_curve(test, test_score)
        results[learner] = {"validation": validation_curve, "test": test_curve}
    selected_learner = max(
        results, key=lambda name: results[name]["validation"]["qini_coefficient"]
    )
    random_curves = []
    for seed in (DEFAULT_SPLIT_SEED, DEFAULT_SPLIT_SEED + 1, DEFAULT_SPLIT_SEED + 2, DEFAULT_SPLIT_SEED + 3, DEFAULT_SPLIT_SEED + 4):
        random_scores = pd.Series(np.random.default_rng(seed).random(len(test)), index=test.index)
        random_curves.append(_qini_curve(test, random_scores))
    random_curve = {
        "raw_auqc": float(np.mean([curve["raw_auqc"] for curve in random_curves])),
        "random_line_auqc": float(
            np.mean([curve["random_line_auqc"] for curve in random_curves])
        ),
        "qini_coefficient": float(
            np.mean([curve["qini_coefficient"] for curve in random_curves])
        ),
        "qini_at": _mean_qini_points(random_curves),
        "n": len(test),
        "qini_final": float(np.mean([curve["qini_final"] for curve in random_curves])),
        "permutations": 5,
        "role": "deterministic calibration sanity check; not an inferential interval",
        "seeds": [DEFAULT_SPLIT_SEED + offset for offset in range(5)],
    }
    selected_beats_random = (
        results[selected_learner]["test"]["qini_coefficient"]
        > random_curve["qini_coefficient"]
    )
    selected_uncertainty = _poisson_bootstrap_qini(
        test, scores[selected_learner]["test"]
    )
    audit_mask = _stable_row_hash(test, DEFAULT_SPLIT_SEED + 5_000).mod(10).eq(0)
    final_audit = test.loc[audit_mask].reset_index(drop=True)
    final_audit_score = scores[selected_learner]["test"].loc[audit_mask].reset_index(drop=True)
    final_audit_curve = _qini_curve(final_audit, final_audit_score)
    final_audit_uncertainty = _poisson_bootstrap_qini(
        final_audit,
        final_audit_score,
        seed=DEFAULT_SPLIT_SEED + 6_000,
    )
    balance = {
        "train": _frame_balance(train),
        "validation": _frame_balance(validation),
        "test": _frame_balance(test),
    }
    randomization = _randomization_diagnostics(train, test)
    gate_checks = {
        "finite_model_metrics": all(
            math.isfinite(results[name][split]["qini_coefficient"])
            for name in results
            for split in ("validation", "test")
        ),
        "all_logistic_models_converged": all(
            diagnostic["all_converged"]
            for diagnostic in convergence.values()
            if diagnostic["algorithm"] == "scaled logistic regression"
        ),
        "nonlinear_training_completed": convergence["s_learner_hist_gb"]["training_completed"],
        "selected_model_ci_above_zero": selected_uncertainty["ci_lower"] > 0,
        "covariate_balance_acceptable": all(
            split_balance["maximum_absolute_smd"] < 0.1
            for split_balance in balance.values()
        ),
        "randomization_auc_acceptable": randomization["test_roc_auc"] < 0.55,
        "common_support_acceptable": randomization["common_support_fraction_0_05_to_0_95"] >= 0.99,
        "test_rows_match_split": len(test) == counts["test"],
        "selected_model_beats_random_baseline_mean": selected_beats_random,
        "two_arms_and_outcome_classes_present_in_each_split": all(
            _split_diagnostics(split_frame)["both_treatment_arms_present"]
            and _split_diagnostics(split_frame)["both_outcome_classes_present"]
            for split_frame in (train, validation, test)
        ),
        "selected_model_bootstrap_replicates_complete": (
            selected_uncertainty["replicates"] == DEFAULT_BOOTSTRAP_REPLICATES
        ),
    }
    gate = _gate_payload(gate_checks)
    return {
        "artifact_schema_version": "1.2.0",
        "benchmark": "criteo-uplift-v2.1-uplift-ranking",
        "outcome": "visit",
        "metric": {
            "curve": "Radcliffe-style cumulative Qini grouped by score ties; no within-tie ordering",
            "raw_area": "trapezoidal AUQC over population fraction",
            "qini_coefficient": "raw AUQC minus triangular random-targeting line area",
            "qini_per_ranked_row": "cumulative Qini divided by prefix population; not an ATE",
            "difference_in_means_incremental_rate": "prefix treated response rate minus prefix control response rate",
            "ipw_incremental_rate": "Horvitz-Thompson/IPW prefix ATE using the observed randomized treatment fraction",
            "zero_arm_prefix_convention": "Qini is zero until both arms appear in a ranked prefix",
            "normalized": False,
            "tie_policy": "integrate only at complete equal-score-group boundaries and linearly interpolate requested population fractions between boundaries",
        },
        "learners": results,
        "selection": {
            "criterion": "highest validation Qini coefficient; test is not used for selection",
            "selected_learner": selected_learner,
        },
        "convergence": convergence,
        "selected_model_uncertainty": selected_uncertainty,
        "post_freeze_audit_subset": {
            "method": "independent feature-hash subset of development test; learner and hyperparameters frozen",
            "seed": DEFAULT_SPLIT_SEED + 5_000,
            "rows": len(final_audit),
            "selected_learner": selected_learner,
            "curve": final_audit_curve,
            "uncertainty": final_audit_uncertainty,
            "publication_status": "not a pristine publication holdout because the parent development test was previously observed",
        },
        "covariate_balance": balance,
        "randomization_diagnostics": randomization,
        "random_ranking_baseline": random_curve,
        "split": {
            "method": "stable hash of pre-treatment features; independent of source row order",
            "seed": DEFAULT_SPLIT_SEED,
            "row_counts": counts,
            "ratios": {"train": 0.70, "validation": 0.15, "test": 0.15},
        },
        "coverage": {
            "train": _split_diagnostics(train),
            "validation": _split_diagnostics(validation),
            "test": _split_diagnostics(test),
        },
        "training": {
            "sampling": "deterministic pre-treatment-feature hash; independent of treatment and outcome",
            "sample_modulus": train_sample_modulus,
            "expected_fraction": 1 / train_sample_modulus,
            "rows_used": len(train),
            "rows_by_treatment_visit_stratum": _split_diagnostics(train)["strata"],
        },
        "features": list(FEATURE_COLUMNS),
        "boundaries": [
            "Scores use only pre-treatment features f0-f11.",
            "Exposure is excluded because it is post-treatment.",
            "Qini/AUUC ranks policy value on this randomized benchmark; it is not individual counterfactual truth.",
            "This does not identify causal retail promotion impact or Iranian market impact.",
        ],
        "gate": {
            **gate,
        },
        "source": {
            "dataset_page": CRITEO_UPLIFT_V21_DATASET_PAGE,
            "download_url": CRITEO_UPLIFT_V21_SOURCE_URL,
            "license": CRITEO_UPLIFT_V21_LICENSE,
            "filename": path.name,
            "sha256": sha256_file(path),
            "raw_data_committed_to_git": False,
        },
    }
