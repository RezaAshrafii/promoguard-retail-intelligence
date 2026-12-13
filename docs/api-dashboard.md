# API and dashboard operating guide

Phase 4 exposes the deterministic PromoGuard domain services through typed HTTP contracts and a
Persian reviewer-facing dashboard. Neither adapter implements analytical formulas; calculations
remain in `src/promoguard`.

## Start from a fresh checkout

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,dashboard]"
```

The real public workbook must first be transformed according to `docs/data-acquisition.md`. Raw
and processed data are intentionally excluded from Git.

## HTTP API

```powershell
uvicorn apps.api.main:app --reload --host 127.0.0.1
```

OpenAPI UI: `http://127.0.0.1:8000/docs`

This is a local demonstration API, not a public Internet service. The default scope is
`local_demo_only` and the API rejects non-loopback network peers, including for health checks and
local-path routes. Filesystem-path requests are also resolved and restricted to the configured
local `data/` root; paths outside it return `403`.

For a controlled single-organization pilot, the opt-in scope
`PROMOGUARD_DEPLOYMENT_SCOPE=single_tenant_pilot` requires a Bearer service credential on every
`/v1` request. Set `PROMOGUARD_PILOT_API_KEY`, `PROMOGUARD_PILOT_ORGANIZATION_ID`, and
`PROMOGUARD_PILOT_PRINCIPAL_ID` through a secret-managed environment, never in source or a URL.
The upload and dataset-ID routes are available in this scope; caller-supplied filesystem paths
remain disabled. This is a single-tenant pilot boundary, not multi-user OIDC authentication or a
public production deployment.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness, package version, and explicit `local_demo_only` deployment scope |
| `GET` | `/ready` | Readiness: liveness plus durable pilot-storage check |
| `POST` | `/v1/datasets` | Upload and validate a bounded CSV; returns a dataset ID |
| `POST` | `/v1/datasets/import-path` | Register a private-root file in local demo only; not a public upload path |
| `GET` | `/v1/datasets/{dataset_id}` | Read dataset metadata by ID |
| `GET` | `/v1/datasets/{dataset_id}/promotions` | List paged promotion events for an accepted dataset |
| `POST` | `/v1/panels/validate` | Validate a local canonical panel path |
| `POST` | `/v1/panels/validate-upload` | Validate a bounded CSV upload |
| `POST` | `/v1/promotions` | Detect and return a bounded event list |
| `POST` | `/v1/audits` | Audit an explicit or deterministically selected event |
| `POST` | `/v1/dashboard/summary` | Return the typed dashboard summary for an allowed local panel |
| `POST` | `/v1/reports` | Queue a retail report for an uploaded dataset and selected event |
| `GET` | `/v1/reports` | List report metadata without embedding report results |
| `GET` | `/v1/reports/{report_id}` | Poll or read one stored report by ID |
| `POST` | `/v1/reports/{report_id}/retry` | Retry a failed report under its stored configuration |
| `GET` | `/v1/reports/{report_id}/pdf` | Download the report PDF once the report is ready |
| `POST` | `/v1/experiments/hillstrom/reports` | Queue the separate public randomized-email benchmark analysis |
| `POST` | `/v1/optimization/comparisons` | Compare up to 100 evidenced economic scenarios against a recorded manager-set profit hurdle |
| `POST` | `/v1/optimization/comparisons/pdf` | Download the same scenario comparison as a review-only PDF |

The economics comparison request contains `optimization` (the typed scenario list and hard
constraints) and `policy` (the non-negative `minimum_incremental_profit`, matching ISO currency,
reference, caller-entered approver, and date). A successful response classifies each scenario as blocked,
candidate for human review, below the hurdle, or unresolved. It never selects a scenario.

The `lower`, `point`, and `upper` demand values are scenario projections, not a confidence
interval or probability. The budget is screened independently for each scenario; this endpoint
does not allocate a shared portfolio budget. The endpoint is intended for the existing local
review API only. Do not expose it to the Internet or submit confidential company economics until
authentication, access control, and approved storage are implemented.
The recorded approver name/reference is caller-supplied metadata and is not identity verification.

Each response assessment also preserves the domain's conditional-economics breakdown: baseline
profit, promoted-profit interval, the three entered demand cases, discount rate, unit contribution,
projected trade spend, and sellable inventory. These are the same deterministic domain outputs
used by the hurdle classification; the API does not validate source documents or recalculate them
in the browser. The web review page validates the JSON syntax in the browser, then sends the original
JSON text to the API so large decimal literals do not pass through JavaScript's lower-precision
`Number` type. Decimal amounts in the response are formatted directly from their decimal strings.
The budget-check figure uses upper projected demand; the page labels that basis beside the value.

Demand values are decimal strings in the request and stay `Decimal` in calculations. The accepted
representation limit is 12 fractional places and 28 total digits; this is a transport limit, not a
forecast-accuracy claim. The scenario must declare both inventory and demand units; these labels
must match after trimming and case folding. No implicit unit conversion occurs. Displayed financial
amounts use half-up rounding, but eligibility and hurdle decisions use unrounded values. Because
this is a local pre-release request contract, old unsaved scenario JSON without the two unit labels
must be rebuilt in the current guided form.

The review page clears a prior result as soon as its input changes and locks the editor while a
request or file read is running. Main-page navigation links carry a section key so the requested
readiness or promotion section opens after the dataset is loaded.

When the comparison API rejects a request with structured validation details, the page translates
the supported Pydantic error types into Persian guidance and maps common contract keys to manager-
readable labels. It shows at most eight field errors at once and reports how many remain. Unknown
validation types receive a safe generic message while retaining their field path.

Example local validation:

```powershell
$body = @{
  input_path = "data/processed/breakfast-at-the-frat"
} | ConvertTo-Json

Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8000/v1/panels/validate" `
  -ContentType "application/json" `
  -Body $body
```

An explicit audit key requires all three fields together: `store_id`, `upc`, and `start_date`.
Omitting all three applies the documented representative-event rule. An optional typed
`contribution_assumption` contains `amount_per_incremental_unit`, a three-letter ISO `currency`, and
the human-approved assumption `source`. The resulting sensitivity never changes the recommendation
and is not promotion profit or gross-margin impact.

Example optional sensitivity fragment:

```json
{
  "contribution_assumption": {
    "amount_per_incremental_unit": 12500,
    "currency": "IRR",
    "source": "approved finance input for sensitivity review"
  }
}
```

Boundary behavior:

- missing local path: `404`;
- resolved path outside the configured local data root: `403`;
- malformed local CSV: `400`;
- local panel over 120 MiB: `400` before CSV loading;
- invalid canonical panel: `422` before analysis;
- empty upload: `400`;
- upload over 120 MiB: `413`;
- partial event key or invalid request type: `422` generated by Pydantic/FastAPI;
- no eligible event for automatic audit selection: `422` with a domain explanation.

The 120 MiB and one-million-row limits are application safety limits, not statistical claims.
Canonical reports expose `missing_store_id_rows` and `missing_upc_rows`; null, empty, or
whitespace-only identifiers are fatal before event detection or forecasting. Missing, negative,
or non-finite required units are also fatal. Duplicate grain is checked after identifier and date
normalization, and column names that collide after trimming are rejected before analysis.

A future public deployment must replace caller-supplied filesystem paths with authenticated upload
or server-owned dataset IDs and add authorization, rate limiting, safe storage, and audit logging.

### Liveness and readiness

`GET /health` is a lightweight liveness probe. It does not open the runtime
database, so it can still return `200` while the service process is alive but
unable to accept a pilot request.

`GET /ready` is the controlled-pilot readiness probe. It opens the SQLite
metadata store and runs a harmless `SELECT 1`. A successful response contains
`status=ready` and `storage=ok`; a storage failure returns `503` with a safe
operator-facing message and does not expose the local runtime path or exception
details. In `single_tenant_pilot`, incomplete credential configuration also returns `503`.
This is an operational signal, not a guarantee that an uploaded dataset is analytically valid.

## Report validation and cache

Completed retail reports pass a strict typed validation before they are cached or returned from
cache. It checks finite, ordered estimate bounds; that the sales difference and its bounds agree
with observed sales and baseline; sorted unique trend dates; the selected store/SKU/start date;
and that the decision and Persian warning presentations can be rebuilt from the audit result.
Invalid cache entries are treated as misses and recalculated.

The cache identity includes the dataset SHA-256, resolved event, selection mode, full canonical
policy hash, analysis-logic version, product version, analysis type, result schema, and envelope
version. Cache envelopes and persisted report snapshots are written through atomic replacement
and JSON serialization rejects NaN and Infinity. These controls protect local reproducibility;
they are not a substitute for authentication or authorization.

Retail PDFs are keyed by report ID, PDF schema version, and canonical result hash, so a later
presentation change cannot silently reuse a previously generated file. Historical reports keep
their report IDs and stored analysis result; opening their PDF uses the current renderer.

## Streamlit dashboard

```powershell
streamlit run apps/dashboard/app.py
```

For the reviewer-focused real-data flow, start with the explicit app argument:

```powershell
streamlit run apps/dashboard/app.py -- --demo
```

Demo Mode collapses the sidebar, never renders the local filesystem path, and completes this
three-step flow from one button:

1. load and validate the locally processed official public panel;
2. select the representative event using the versioned minimum-history rule;
3. run the deterministic audit and render observed units, baseline interval, recommendation,
   warnings, policy version, claim boundary, and same-store category-neighbor screening.

If the local data is unavailable, the reviewer sees a generic ingest instruction instead of a
personal path or stack trace. Demo Mode uses no external API key, LLM, synthetic business data, or
UI-side analytical formula. Persian chart/warning copy is a tested presentation mapping; the
download remains the original typed machine-readable JSON.

The flow is:

1. choose the real local panel or a canonical CSV upload;
2. inspect validity, row count, series count, promotion rows, date range, and quality failures;
3. select one detected promotion episode;
4. optionally enter a sourced contribution assumption for sensitivity only;
5. run the audit and inspect recommendation, intervals, windows, warnings, assumptions, and evidence;
6. download the typed JSON result.

The interface states that the result is observational and does not identify a causal effect. A
reviewer can see the limitation before selecting data and again beside the result.

Policy v1.1.0 adds a typed `cannibalization` field to the audit result. It only screens neighbors
from the same store and category when every pre/during week is present and the neighbor has no
promotion in either window. The dashboard exposes any candidate table directly from that typed
field. `candidates_detected` is a blocking reason to investigate with a controlled design; it is
not a cross-SKU causal effect or proof that focal-SKU demand is incremental.

## Scripted evidence path

```powershell
python -m demo.phase4_smoke
```

The script exercises the HTTP boundary against the locally processed public data and writes
`reports/phase-04/demo-smoke.json`. It does not replace integration tests; it proves that the
full-size real panel can pass the same application path used by a reviewer.
