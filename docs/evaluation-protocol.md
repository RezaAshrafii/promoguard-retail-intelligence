# Evaluation protocol

1. The public dunnhumby panel is used for engineering, forecasting, and observational audit evidence.
2. A documented public randomized experiment such as Criteo Uplift is required before benchmarking treatment-effect estimators.
3. The initial Criteo benchmark is an aggregate ITT risk difference for visit and conversion. It
   validates published schema, treatment-arm counts, feature balance, and normal-approximation
   intervals; it does not condition on post-treatment exposure or claim CATE truth.
4. All forecasting evaluation uses rolling-origin time splits.
5. Every proposed *retail* causal result reports overlap, pre-trend, placebo, missingness, and
   sensitivity diagnostics. Criteo has no retail time series or SKU structure, so it cannot supply
   those retail diagnostics.
6. Every recommendation has an uncertainty interval and may abstain.
7. Business evaluation prioritizes decision regret and harmful approvals over a single accuracy metric.
8. A real retail causal/business-impact claim requires a design partner and an approved experiment.

## Hillstrom subgroup diagnostic

- `history_segment` is treated as a pre-assignment characteristic. The report compares each of two
  assigned email arms with the no-email arm inside each of the seven publisher-defined categories.
- The confirmatory primary report remains the three overall predeclared contrasts. Subgroup estimates
  are exploratory and do not replace or revise those overall results.
- The family is fixed at 14 contrasts (seven strata times two treatment arms). Welch normal intervals
  use a Bonferroni two-sided tail probability based on all 14, even when one or more strata have too
  few observations to interpret.
- Direction is withheld unless each arm has at least 1,000 assigned rows. This product guardrail is
  not a power calculation and does not guarantee useful precision.
- A separate inverse-variance Cochran Q test checks global effect heterogeneity across all seven
  strata for each treatment-vs-control comparison. Stratum-level effects are independent because
  the strata do not overlap; the reference distribution is asymptotic chi-square with six degrees
  of freedom. Its two p-values are Bonferroni-adjusted as one family. The method is exploratory.
- Inferential Q and p-values are suppressed unless all treatment/control cells across the seven
  strata contain at least 1,000 assigned rows. This reuses the existing subgroup display gate as a
  conservative product policy; it is not a power calculation, calibration guarantee, or proof that
  the asymptotic approximation is adequate in every data regime. Below the gate the report shows the
  minimum cell count and `insufficient_sample`. Missing cells, unestimable variance, and numerical
  failure have distinct abstention statuses; none is converted to p=1.
- A non-significant global test is not evidence that effects are equal. A significant global test
  does not identify which stratum differs, estimate individual treatment effects, or validate a
  targeting rule. The output must not be used to target people or select a rollout audience.

## Forecasting baseline protocol

- Weekly dates are calendar dates in ISO `YYYY-MM-DD` form; naive midnight timestamps are accepted for backward compatibility. Ambiguous locale dates, non-midnight times, and timezone-aware values are rejected rather than silently shifted.
- Each store-product series must keep one weekday. A gap is measured in whole seven-day periods and is reported as missing weekly observations; missing sales are never filled with zero. A row on another weekday blocks product analysis.
- The source calendar is weekly, so the seasonal-naive lag is 52 weeks; no daily frequency is
  fabricated.
- Splits are expanding windows with a 104-week minimum history, four-week horizon, and eight-week
  step. Every prediction is generated from rows at or before that fold's cutoff.
- Promotion rows are excluded from lag history and the evaluation target is non-promotion rows.
- The seasonal baseline is compared with a recursive one-week persistence reference on paired rows
  where both predictions are available. Every report exposes the paired coverage ratio, excluded
  row count, mutually exclusive missing-prediction reasons, and the same accounting per fold.
- WAPE is total absolute error divided by total absolute actual units. Bias is signed error divided
  by total actual units. MASE is the mean per-series MAE divided by that series' training
  one-step-difference scale. The scale uses only non-promotion observations exactly seven days
  apart; it never bridges a removed promotion week or another calendar gap.
- The seasonal interval is a non-parametric 90th percentile absolute seasonal residual interval
  computed from training history only. Coverage is the fraction of held-out actuals inside it.
- A lower WAPE is forecast evidence only. It is not evidence that a promotion caused lift or profit.

## Promotion-audit protocol

- Before/during/after windows are formed from exact seven-day date sets anchored to the event's calendar date. Off-cadence rows cannot be added as extra campaign sales; mixed-weekday series are rejected before audit.
- Consecutive promoted weeks for one store and UPC form one episode. A gap longer than seven days
  starts a new episode.
- The audit baseline is recursive one-week persistence initialized from the last non-promotion
  observation before the event. During-event or post-event outcomes never enter the baseline.
- The audit reports an empirical screening range whose width uses the 90th percentile absolute
  one-week residual from consecutive non-promotion history before the event. It is not a calibrated
  90% prediction interval or confidence interval. The report includes the number of residual pairs,
  last baseline date, distance from that date to the event, event duration, and prior promotion weeks
  in the available history. If there are no residual pairs, the current policy retains its legacy
  last-observed-sales width fallback and emits `BASELINE_INTERVAL_FALLBACK`; the fallback is visible
  and must not be described as statistically calibrated. Changing the recommendation behavior in
  this case requires a separately versioned and approved policy.
- Screening thresholds are emitted as typed `AuditPolicy` metadata. Policy v1.0.0 uses four-week
  pre/post windows, a post-to-pre ratio below 0.8 for a blocking forward-buy warning, and a
  recent-pre to older-history ratio outside 0.5–1.5 for severe shift. Policy v1.1.0 adds an
  opt-in same-store, same-category neighbor screen: a neighbor must have complete pre/during
  windows and no promotion in either window, and is reported only when its during-to-pre ratio is
  below 0.8. A detected neighbor is a blocking *candidate* for investigation, not identified
  cannibalization. These are conservative screening rules, not learned causal or financial
  decision thresholds.
- Full promotion economics remain unavailable. An optional contribution assumption must include an
  amount per incremental unit, ISO currency, and source. Its sensitivity output never changes the
  screening recommendation and is not promotion profit or gross-margin impact.
- Missing inventory emits `STOCKOUT_UNOBSERVABLE`; observed zero inventory emits a blocking
  `STOCKOUT_RISK` warning.
- Cross-SKU status distinguishes no eligible neighbors from eligible neighbors with no candidate
  meeting the screening threshold. The former is an unavailable comparison; the latter is a
  negative result only for this narrow screen, not evidence that no substitution occurred.
- The cross-SKU screen never fills an absent neighbor week with zero, never uses a concurrently
  promoted neighbor as a comparator, and ranks at most three candidates by observed unit decline.
  It does not estimate a substitution effect because assortment changes, category demand shifts,
  price changes, and unobserved confounders remain possible.

Hillstrom result-contract notes:

- The three declared comparisons are identified by `(treatment_arm, control_arm, contrast_type)`;
  display and PDF order is reconstructed from those keys, not the array position. The two
  treatment-versus-holdout comparisons must report the same holdout mean.
- A subgroup cell with zero assigned rows is valid only as an `insufficient_sample` result with
  interpretation disabled and no estimate or confidence bounds. A one-row cell also has no
  interval. Zero count is distinct from a missing count. The primary full-sample comparison still
  requires a positive usable sample in each arm.
- The full declared families remain 3 primary comparisons, 14 exploratory subgroup contrasts, and
  2 heterogeneity tests; a sparse subgroup does not shrink the multiplicity family. A retry is
  bound to the original source SHA-256; if the source changed, the caller must create a fresh report.
- A positive units-difference interval returns `candidate_for_controlled_test`; a negative interval
  returns `deprioritize_and_investigate`; blockers or an interval crossing zero return
  `needs_more_evidence`. The output never approves rollout, identifies causal effect, or estimates
  financial impact.
# Forecast metric version 2: fold-specific MASE

Forecast evaluation now labels MASE as version 2. For each scored prediction row, divide its absolute error by the same series' training-only scale computed for that row's forecast fold. Average the ratios within each series, then take an equal-weight average across series. Every scored prediction row receives equal weight within its series; if a forecast row occurs in overlapping test windows, each fold prediction is a separate scored prediction and retains that fold's scale.

There is no global MASE fallback. Zero scales and unavailable scales are excluded from MASE only and reported as separate row counts. They do not remove a row from WAPE. Interval width has its own fallback and flag; it does not alter the MASE scale. Seasonal baseline columns and report model names encode the requested period (for example, `seasonal_naive_4`), while the default 52-week name remains `seasonal_naive_52`.

Rolling-origin evaluation requires a continuous global weekly calendar. If an entire week is absent, evaluation stops instead of silently treating a two-week calendar gap as one forecast step. Results identify the input filename and source SHA-256 when called through the CLI. They do not inherit the dunnhumby label or promotion-exclusion claim for an arbitrary input. Historical reports under `reports/phase-02/` remain unchanged and must not be interpreted as results for a different source file.
