# Phase 6.2 — Uplift/CATE methodology

## Decision

Phase 6.2 estimates heterogeneous treatment-effect scores on the real Criteo Uplift v2.1
randomized advertising benchmark. The output is a ranking signal for who may benefit from treatment;
it is not a retail promotion effect, Iranian market estimate, or automatic campaign policy.

The first implementation uses two transparent baselines for the `visit` outcome:

1. **S-Learner:** one outcome model with treatment as an input; predict the difference between the
   same user's treatment=1 and treatment=0 counterfactual predictions.
2. **T-Learner:** separate treated and control outcome models; predict the difference between their
   predictions for the same features.

Both are trained only on pre-treatment features `f0`–`f11`. `treatment`, `visit`, and `conversion`
are not features; `exposure` is post-treatment and is forbidden from the feature matrix.

## Data split

The full publisher file is read in chunks. A deterministic hash of pre-treatment features `f0`–`f11`
assigns each row to one of:

```text
train 70% | validation 15% | test 15%
```

The assignment is independent of outcome, treatment, chunk size, and source row order. Identical
feature vectors intentionally remain in the same split. Treatment/outcome counts are reported so arm
balance and class coverage can be checked explicitly. The source SHA-256 and fixed seed are recorded.

To keep local execution reproducible, training retains approximately one in twenty train rows using
a second deterministic pre-treatment-feature hash. Sampling never reads treatment or outcome and
therefore preserves source prevalence in expectation. Test metrics use every held-out row.

## Primary metric: Qini/AUUC

For a ranked test population, each prefix receives a policy value estimate using randomized assignment:

```text
Qini(prefix) = treated_successes
               - treated_count × control_successes / control_count
```

The cumulative Qini curve shows the incremental conversions/visits obtained by targeting the highest
scored prefixes relative to withholding treatment from those prefixes. `raw AUQC` is the trapezoidal
area under the cumulative Qini curve with population fraction on x. The reported `Qini coefficient`
is raw AUQC minus the triangular random-targeting line area; it is not normalized by a perfect curve.
Equal model scores are handled as one indivisible tie group: cumulative Qini is computed only at
complete tie-group boundaries, trapezoidal area is integrated over those boundaries, and requested
10%, 20%, and 30% points are linearly interpolated between adjacent boundaries. No arbitrary row
order, treatment, outcome, or feature-hash tie-breaker changes the curve inside a score tie.
We report:

- model raw AUQC and Qini coefficient;
- random-ranking Qini coefficient baseline;
- Qini at 10%, 20%, and 30% of the ranked population;
- Qini divided by ranked-prefix population, explicitly labelled as a scaled curve quantity and not an ATE;
- treated-minus-control response-rate difference and an IPW cross-check at the same budgets;
- arm counts and treatment fraction.

The random baseline is the mean of five deterministic seeded random permutations used as a reproducible
calibration sanity check, not a confidence interval and not the sole inferential gate. The selected model's
fixed-ranking bootstrap interval must also remain above zero. AUUC does not prove individual causal truth; it evaluates policy ranking under
the randomized benchmark's assumptions. A perfect oracle is not reported because each person has only
one observed outcome and the true counterfactual outcome is unavailable.

The fixed-ranking bootstrap aggregates Poisson multipliers by score/treatment/outcome tie cells.
Since a sum of independent Poisson(1) row multipliers in a cell is Poisson(cell size), this preserves
the multiplier-bootstrap distribution while making fixed seeds invariant to source-row permutation.

## Acceptance gate

Benchmark QA is successful only when every predeclared engineering check is explicitly `true`; a
missing or unknown check counts as not passed. A successful QA status still leaves
`promotion_allowed=false`.

The phase passes only when:

1. no post-treatment column enters training;
2. every split and train sample is deterministic, outcome-independent, and recorded;
3. each reproducible run selects on validation before evaluating the complete real test set; the repository
   separately discloses that this development test has been observed in earlier iterations;
4. both learners produce finite scores and preserve test-arm accounting;
5. Qini curves use an explicit zero value until both treatment arms appear in a ranked prefix;
6. the validation-selected learner beats the five-permutation random Qini-coefficient baseline in the
   test report; otherwise the result is retained as a negative benchmark and no model is promoted;
7. the report states that Criteo evidence does not identify retail or Iranian impact.

## Phase 6.3 extension

Model selection is now frozen on validation AUUC only. The selected learner is reported, but the
test set remains locked for the final comparison. The report also includes treatment/outcome stratum
coverage for train, validation, and test, plus an explicit machine-readable gate. Even when the gate
passes, `promotion_allowed` remains false until cost, capacity, harm, fairness, calibration, and a
fresh holdout review are completed.

## Phase 6.4 uncertainty and convergence repair

Every logistic model now runs after `StandardScaler`, and the report records solver iteration counts.
Reaching `max_iter` fails the convergence gate. For the validation-selected learner, the test ranking
is frozen and evaluated with 50 reproducible Poisson(1) multiplier-bootstrap replicates. The reported
95% percentile interval is conditional on that frozen ranking: it measures test-population evaluation
noise, not model-refit uncertainty, transportability, or business-policy uncertainty.

## Phase 6.5 overlap and randomization audit

Each split reports standardized mean differences for all pre-treatment features. A separate logistic
propensity diagnostic is trained only to test whether those features predict treatment; it is never
used by the outcome learners. The audit gate requires maximum absolute SMD below 0.1, test propensity
ROC-AUC below 0.55, and at least 99% of estimated probabilities inside [0.05, 0.95]. These are declared
engineering thresholds, not universal proof of randomization.

## Policy-value interpretation

At 10%, 20%, and 30% of the ranking, the report keeps three quantities separate:

1. `qini_per_ranked_row` is cumulative Qini divided by the whole prefix population. Because the
   cumulative Qini convention is scaled by the treated count, this value is **not** an ATE.
2. `difference_in_means_incremental_rate` is the treated response rate minus the control response
   rate inside that prefix. Algebraically it equals cumulative Qini divided by the treated count
   after both arms have appeared.
3. `ipw_incremental_rate` is a Horvitz–Thompson/IPW estimate using the observed randomized treatment
   fraction. It is a design-based cross-check and can differ from the local difference in means.

For the selected test ranking at 20%, these values are respectively 0.03370, 0.03932, and 0.04720.
They are benchmark response summaries, not profit, revenue, ROI, transportable business impact, or
a recommendation to spend a budget.

## Phase 6.8 adversarial review hardening

Metric helpers now refuse empty, score-length-mismatched, non-finite, invalid-binary, and single-arm
inputs. The Poisson bootstrap retries draws that accidentally contain no weighted treatment arm and
reports skipped-draw accounting. The persisted historical artifact uses schema `1.1.0`, calls the old
"final holdout" a `post_freeze_audit_subset`, and retains the explicit warning that its parent
development test was previously observed. The five random permutations remain calibration only.

Schema `1.2.0` groups equal scores before integrating Qini, interpolates population-budget points
between tie-group boundaries, and makes the fixed-ranking bootstrap invariant to input row order.
It is a new metric version. Older schema `1.1.0` reports are retained unchanged and are not treated
as directly comparable without recomputing from the same locked source and model scores.

## Phase 6.6 nonlinear benchmark

A histogram-gradient-boosting S-Learner adds explicit nonlinearities and treatment-feature
interactions without adding a third-party runtime. It uses fixed hyperparameters and competes with
the two logistic baselines on validation Qini coefficient. The report distinguishes logistic
convergence from boosting completion; reaching the boosting iteration budget is recorded and is not
mislabelled as convergence.

No threshold for automatic targeting is introduced. A future policy requires cost, capacity, treatment
harm, fairness, calibration, and a fresh holdout review.
