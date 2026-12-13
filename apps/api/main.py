"""Thin FastAPI adapter for deterministic PromoGuard domain services."""

import hashlib
import ipaddress
import json
import logging
import math
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import pandas as pd
from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from apps.api.access import AccessContext, DeploymentConfig, bearer_token, is_public_path
from apps.api.contracts import (
    AuditRequest,
    DatasetImportRequest,
    DatasetPathRequest,
    DatasetResponse,
    HillstromReportCreateRequest,
    ManagerScenarioComparisonRequest,
    PanelQualityResponse,
    PromotionListRequest,
    PromotionListResponse,
    ReportCreateRequest,
    ReportListResponse,
    ReportResponse,
)
from apps.api.report_validation import validate_retail_report_result
from apps.api.storage import PilotStore, RuntimeOwnershipLock
from promoguard import __version__
from promoguard.data.intake import assess_partner_intake
from promoguard.data.panel import load_weekly_panel, read_panel_csv, validate_canonical_panel
from promoguard.experiments.hillstrom import (
    HILLSTROM_DATASET,
    MINIMUM_ARM_SIZE_FOR_DECISION,
    HillstromAnalysisConfig,
    evaluate_hillstrom_csv,
)
from promoguard.experiments.hillstrom import (
    sha256_file as hillstrom_sha256_file,
)
from promoguard.insights.decision_support import (
    build_manager_decision_support,
)
from promoguard.insights.promotion_audit import (
    DEFAULT_AUDIT_POLICY,
    PromotionAuditResult,
    audit_promotion_event,
    detect_promotion_episodes,
    select_representative_event,
)
from promoguard.insights.warning_presentation import build_warning_presentations
from promoguard.optimization import (
    ManagerPolicyComparison,
    compare_scenarios,
    evaluate_manager_policy,
)

MAX_UPLOAD_BYTES = 120 * 1024 * 1024
MAX_PANEL_ROWS = 1_000_000
REPORT_RESULT_SCHEMA_VERSION = "2.5.0"
RETAIL_ANALYSIS_LOGIC_VERSION = "2.0.0"
RETAIL_CACHE_ENVELOPE_VERSION = "1"
PROMOTION_PDF_SCHEMA_VERSION = "3"
HILLSTROM_REPORT_SCHEMA_VERSION = "1.7.0"
HILLSTROM_PDF_SCHEMA_VERSION = "9"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
LOCAL_DATA_ROOT = (REPOSITORY_ROOT / "data").resolve()
HILLSTROM_DATASET_PATH = LOCAL_DATA_ROOT / "raw" / "hillstrom" / "hillstrom-email-analytics-2008.csv"
RUNTIME_ROOT = Path(
    os.environ.get("PROMOGUARD_RUNTIME_ROOT", REPOSITORY_ROOT / "tmp" / "product-runtime")
).resolve()
UPLOAD_ROOT = RUNTIME_ROOT / "datasets"
REPORT_ROOT = RUNTIME_ROOT / "reports"
LOGGER = logging.getLogger(__name__)
_RUNTIME_LOCK: RuntimeOwnershipLock | None = None


class LocalDemoOnlyMiddleware:
    """Enforce the local-demo boundary or an explicitly enabled pilot credential."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            config = DeploymentConfig.from_environment()
            client = scope.get("client")
            host = client[0] if client else ""
            try:
                address = ipaddress.ip_address(host)
                if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                    address = address.ipv4_mapped
                is_local = address.is_loopback
            except ValueError:
                # Starlette's in-process test client uses this non-network peer name.
                is_local = host == "testclient"
            network_access_enabled = (
                config.scope == "single_tenant_pilot" and config.allow_non_loopback
            )
            if not is_local and not network_access_enabled:
                response = JSONResponse(
                    status_code=404,
                    content={"detail": "PromoGuard API is available only on this device."},
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
            if config.validation_error() is not None and not is_public_path(
                str(scope.get("path", "")), str(scope.get("method", "GET"))
            ):
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "PromoGuard deployment configuration is incomplete."},
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
            if (
                not is_public_path(str(scope.get("path", "")), str(scope.get("method", "GET")))
                and config.scope == "single_tenant_pilot"
                and not config.matches_bearer(bearer_token(scope.get("headers", [])))
            ):
                response = JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication is required for this pilot."},
                    headers={"Cache-Control": "no-store", "WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
            scope["promoguard.access"] = config.context()
        await self.app(scope, receive, send)


def _contains_only_finite_json_values(value: object) -> bool:
    """Reject non-finite floats before a report reaches JSON storage or the API."""
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _contains_only_finite_json_values(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return all(_contains_only_finite_json_values(item) for item in value)
    return True


def _valid_heterogeneity_tests(value: object) -> bool:
    """Validate the complete, versioned shape used by the UI and experiment PDF."""
    if not isinstance(value, list) or len(value) != 2:
        return False
    expected_arms = {"Mens E-Mail", "Womens E-Mail"}
    seen_arms: set[str] = set()
    valid_statuses = {
        "evidence_of_heterogeneity",
        "no_clear_heterogeneity_evidence",
        "insufficient_sample",
        "not_estimable",
        "numerical_error",
    }
    required_fields = {
        "treatment_arm", "control_arm", "method", "strata_count", "estimable_strata_count",
        "degrees_of_freedom", "minimum_cell_size", "minimum_cell_size_for_interpretation",
        "interpretation_allowed", "statistic", "p_value", "familywise_adjusted_p_value",
        "familywise_test_count", "status", "reason_code",
    }
    for item in value:
        if not isinstance(item, dict):
            return False
        if not required_fields.issubset(item):
            return False
        arm = item.get("treatment_arm")
        if not isinstance(arm, str) or arm not in expected_arms or arm in seen_arms:
            return False
        seen_arms.add(arm)
        status = item.get("status")
        if (
            item.get("control_arm") != "No E-Mail"
            or item.get("method") != "inverse-variance Cochran Q with asymptotic chi-square reference"
            or item.get("familywise_test_count") != 2
            or item.get("minimum_cell_size_for_interpretation") != 1_000
            or not isinstance(status, str)
            or status not in valid_statuses
            or not isinstance(item.get("interpretation_allowed"), bool)
            or not isinstance(item.get("strata_count"), int)
            or isinstance(item.get("strata_count"), bool)
            or not 0 <= item["strata_count"] <= 7
            or not isinstance(item.get("estimable_strata_count"), int)
            or isinstance(item.get("estimable_strata_count"), bool)
            or not 0 <= item["estimable_strata_count"] <= 7
            or (
                item.get("degrees_of_freedom") is not None
                and (
                    not isinstance(item["degrees_of_freedom"], int)
                    or isinstance(item["degrees_of_freedom"], bool)
                )
            )
        ):
            return False
        minimum = item.get("minimum_cell_size")
        if minimum is not None and (
            not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 0
        ):
            return False
        statistic = item.get("statistic")
        p_value = item.get("p_value")
        adjusted = item.get("familywise_adjusted_p_value")
        for probability in (p_value, adjusted):
            if probability is not None and (
                not isinstance(probability, (int, float))
                or isinstance(probability, bool)
                or not 0 <= probability <= 1
            ):
                return False
        if statistic is not None and (
            not isinstance(statistic, (int, float))
            or isinstance(statistic, bool)
            or statistic < 0
        ):
            return False
        status = item["status"]
        allowed = item["interpretation_allowed"]
        if status in {"evidence_of_heterogeneity", "no_clear_heterogeneity_evidence"}:
            if (
                not allowed
                or item["strata_count"] != 7
                or item["estimable_strata_count"] != 7
                or item["degrees_of_freedom"] != 6
                or minimum is None
                or minimum < 1_000
                or not all(value is not None for value in (statistic, p_value, adjusted))
            ):
                return False
            expected_adjusted = min(1.0, float(p_value) * 2)
            if not math.isclose(float(adjusted), expected_adjusted, rel_tol=1e-12, abs_tol=1e-15):
                return False
            expected_status = (
                "evidence_of_heterogeneity"
                if float(adjusted) < 0.05
                else "no_clear_heterogeneity_evidence"
            )
            if status != expected_status:
                return False
        elif allowed or any(value is not None for value in (statistic, p_value, adjusted)):
            return False
        reason = item.get("reason_code")
        if reason is not None and not isinstance(reason, str):
            return False
    return seen_arms == expected_arms


def _valid_hillstrom_result(result: object, expected_sha256: str) -> bool:
    """Check report essentials before accepting either a cache entry or fresh analysis."""
    if not isinstance(result, dict) or not _contains_only_finite_json_values(result):
        return False
    source = result.get("source")
    comparisons = result.get("comparisons")
    subgroup = result.get("subgroup_analysis")
    if (
        result.get("benchmark") != HILLSTROM_DATASET
        or not isinstance(source, dict)
        or source.get("sha256") != expected_sha256
        or not isinstance(comparisons, list)
        or len(comparisons) != 3
        or not isinstance(subgroup, dict)
        or not isinstance(subgroup.get("contrasts"), list)
        or len(subgroup["contrasts"]) != 14
        or not _valid_heterogeneity_tests(subgroup.get("heterogeneity_tests"))
    ):
        return False
    expected_comparisons = {
        ("Mens E-Mail", "No E-Mail", "treatment_vs_control"),
        ("Womens E-Mail", "No E-Mail", "treatment_vs_control"),
        ("Mens E-Mail", "Womens E-Mail", "treatment_vs_treatment"),
    }
    actual_comparisons = set()
    for item in comparisons:
        if not isinstance(item, dict):
            return False
        comparison_key = (
            item.get("treatment_arm"), item.get("control_arm"), item.get("contrast_type")
        )
        if not all(isinstance(value, str) for value in comparison_key):
            return False
        actual_comparisons.add(comparison_key)
        if (
            not isinstance(item.get("treatment_n"), int)
            or isinstance(item.get("treatment_n"), bool)
            or item["treatment_n"] < 0
            or not isinstance(item.get("control_n"), int)
            or isinstance(item.get("control_n"), bool)
            or item["control_n"] < 0
        ):
            return False
        if not isinstance(item.get("incremental_effect_per_person"), (int, float)):
            return False
    if actual_comparisons != expected_comparisons or len(actual_comparisons) != len(comparisons):
        return False
    control_means = [
        item.get("control_mean_per_person")
        for item in comparisons
        if item.get("control_arm") == "No E-Mail"
    ]
    if (
        len(control_means) != 2
        or not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in control_means)
        or not math.isclose(float(control_means[0]), float(control_means[1]), rel_tol=1e-12, abs_tol=1e-12)
    ):
        return False
    expected_contrasts = {
        (segment, treatment)
        for segment in (
            "1) $0 - $100", "2) $100 - $200", "3) $200 - $350",
            "4) $350 - $500", "5) $500 - $750", "6) $750 - $1,000",
            "7) $1,000 +",
        )
        for treatment in ("Mens E-Mail", "Womens E-Mail")
    }
    actual_contrasts = set()
    for item in subgroup["contrasts"]:
        if not isinstance(item, dict):
            return False
        contrast_key = (item.get("history_segment"), item.get("treatment_arm"))
        if not all(isinstance(value, str) for value in contrast_key):
            return False
        actual_contrasts.add(contrast_key)
        if (
            item.get("control_arm") != "No E-Mail"
            or not isinstance(item.get("treatment_n"), int)
            or isinstance(item.get("treatment_n"), bool)
            or item["treatment_n"] < 0
            or not isinstance(item.get("control_n"), int)
            or isinstance(item.get("control_n"), bool)
            or item["control_n"] < 0
            or not isinstance(item.get("interpretation_allowed"), bool)
        ):
            return False
        treatment_n, control_n = item["treatment_n"], item["control_n"]
        if item["interpretation_allowed"] != (
            min(treatment_n, control_n) >= MINIMUM_ARM_SIZE_FOR_DECISION
        ):
            return False
        if treatment_n == 0 and item.get("treatment_mean_per_person") is not None:
            return False
        if control_n == 0 and item.get("control_mean_per_person") is not None:
            return False
        if min(treatment_n, control_n) < 2:
            if item.get("status") != "insufficient_sample" or any(
                item.get(key) is not None
                for key in (
                    "estimated_effect_per_person", "estimated_effect_per_1000_people",
                    "standard_error_per_person", "familywise_ci_lower_per_person",
                    "familywise_ci_upper_per_person",
                )
            ):
                return False
        elif item.get("status") not in {
            "positive_evidence_vs_zero", "negative_evidence_vs_zero",
            "interval_crosses_zero", "insufficient_sample",
        }:
            return False
    return actual_contrasts == expected_contrasts and len(actual_contrasts) == len(subgroup["contrasts"])


def _store() -> PilotStore:
    return PilotStore(RUNTIME_ROOT)


def _request_access(request: Request) -> AccessContext:
    """Read the context attached by the deployment boundary middleware."""
    context = request.scope.get("promoguard.access")
    if isinstance(context, AccessContext):
        return context
    # Direct function calls are used by local tests and background tooling.
    return DeploymentConfig.from_environment().context()


def _require_local_path_mode(access: AccessContext) -> None:
    """Keep caller-supplied filesystem paths out of the single-tenant pilot."""
    if access.deployment_scope != "local_demo_only":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="این مسیر فقط برای دموی محلی در دسترس است.",
        )


def _dataset_record(
    dataset_id: str, access: AccessContext | None = None
) -> dict[str, object] | None:
    if access is None:
        access = DeploymentConfig.from_environment().context()
    if access.deployment_scope == "single_tenant_pilot":
        return _store().get_scoped("dataset", dataset_id, str(access.organization_id))
    return _store().get("dataset", dataset_id)


def _report_record(
    report_id: str, access: AccessContext | None = None
) -> dict[str, object] | None:
    if access is None:
        access = DeploymentConfig.from_environment().context()
    if access.deployment_scope == "single_tenant_pilot":
        return _store().get_scoped("report", report_id, str(access.organization_id))
    return _store().get("report", report_id)


def _save_report(report: dict[str, object]) -> None:
    _store().put("report", str(report["report_id"]), report)


def _source_notes(provenance: dict[str, object] | None) -> list[str]:
    """Return benchmark caveats only when a versioned sidecar matches source bytes."""
    if (
        not isinstance(provenance, dict)
        or provenance.get("schema_version") != "2.0.0"
        or not str(provenance.get("source_dataset", "")).startswith("dunnhumby The Complete Journey")
        or not provenance.get("output_sha256")
    ):
        return []
    return [
        (
            "این فایل از جدول فروش هفتگیِ تجمیع‌شدهٔ Complete Journey ساخته شده است. "
            "شمارهٔ هفته در منبع شاخص ترتیبی است؛ تاریخ‌های این گزارش فقط برچسب نمایشی‌اند و تاریخ واقعی نیستند."
        ),
        (
            "فروش و پروموشن در سطح همهٔ فروشگاه‌های موجود در جدول تجمیع شده‌اند؛ تفاوت فروشگاه‌ها قابل بررسی نیست. "
            "پروموشن یعنی کالا در دست‌کم یک فروشگاه در خبرنامه یا نمایش بوده است."
        ),
    ]


def _read_source_provenance(path: Path, content_sha256: str) -> dict[str, object] | None:
    """Load only recognized versioned sidecars whose output hash matches the CSV bytes."""
    sidecar = path.with_suffix(".metadata.json")
    try:
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (
        not isinstance(metadata, dict)
        or metadata.get("schema_version") != "2.0.0"
        or metadata.get("output_sha256") != content_sha256
        or not isinstance(metadata.get("source_sha256"), str)
        or len(str(metadata.get("source_sha256"))) != 64
        or any(char not in "0123456789abcdef" for char in str(metadata.get("source_sha256")).lower())
    ):
        return None
    return {
        key: metadata[key]
        for key in (
            "schema_version", "source_dataset", "source_file", "source_sha256",
            "output_sha256", "derivation_method", "source_url", "official_dataset_page",
            "display_date_warning", "aggregation_warning", "limitation", "license_status",
        )
        if key in metadata
    }


def _write_snapshot(path: Path, content: bytes) -> None:
    """Never expose a partially written dataset to an analysis worker."""
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_upload_filename(filename: str | None) -> str:
    """Keep only a bounded basename from client-controlled upload metadata."""
    basename = (filename or "dataset.csv").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return basename[:255] if basename and basename not in {".", ".."} else "dataset.csv"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _RUNTIME_LOCK
    lock = RuntimeOwnershipLock(RUNTIME_ROOT)
    lock.acquire()
    _RUNTIME_LOCK = lock
    try:
        _store().recover_interrupted()
        yield
    finally:
        lock.release()
        _RUNTIME_LOCK = None

app = FastAPI(
    title="PromoGuard API",
    version=__version__,
    lifespan=lifespan,
    description=(
        "Evidence-aware retail promotion screening API. "
        "Outputs are observational and do not by themselves establish causality or profit."
    ),
)

_test_cors_origin = os.environ.get("PROMOGUARD_CORS_ORIGIN")
_allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
if _test_cors_origin and _test_cors_origin not in _allowed_origins:
    _allowed_origins.append(_test_cors_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)
app.add_middleware(LocalDemoOnlyMiddleware)


@app.get("/health")
def health() -> dict[str, str]:
    deployment_scope = DeploymentConfig.from_environment().scope
    return {
        "status": "ok",
        "service": "promoguard-api",
        "version": __version__,
        "deployment_scope": deployment_scope,
    }


@app.get("/ready")
def readiness() -> dict[str, str]:
    """Report whether the API can safely accept a pilot request.

    ``/health`` is intentionally a liveness probe and must stay independent of
    storage.  ``/ready`` is the dependency-aware probe for a local pilot: it
    verifies that the durable metadata store can be opened and queried without
    exposing the runtime path or any customer data.
    """
    config = DeploymentConfig.from_environment()
    if config.validation_error() is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="پیکربندی استقرار پایلوت کامل نیست؛ تنظیمات دسترسی را بررسی کنید.",
        )
    try:
        with _store().connection() as connection:
            connection.execute("SELECT 1").fetchone()
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        LOGGER.warning("PromoGuard readiness check failed: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ذخیره‌ساز متادیتای پایلوت آماده نیست؛ فضای runtime را بررسی کنید.",
        ) from error
    return {
        "status": "ready",
        "service": "promoguard-api",
        "version": __version__,
        "storage": "ok",
        "deployment_scope": config.scope,
    }


def _load_valid_panel(input_path: str) -> pd.DataFrame:
    resolved_input = Path(input_path).resolve()
    allowed_roots = (LOCAL_DATA_ROOT.resolve(), UPLOAD_ROOT.resolve())
    if not any(
        resolved_input == root or root in resolved_input.parents for root in allowed_roots
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local input must remain under a configured data root or upload dataset root.",
        )
    try:
        panel = load_weekly_panel(
            resolved_input, max_bytes=MAX_UPLOAD_BYTES, max_rows=MAX_PANEL_ROWS
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Local panel was not found under the configured data root.",
        ) from error
    except ValueError as error:
        detail = str(error)
        for local_root in (REPOSITORY_ROOT, LOCAL_DATA_ROOT, RUNTIME_ROOT):
            detail = detail.replace(str(local_root), "[local path]")
            detail = detail.replace(str(local_root).replace("\\", "/"), "[local path]")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail) from error
    report = validate_canonical_panel(panel, max_rows=MAX_PANEL_ROWS)
    if not report["valid"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=report)
    return panel


async def _read_csv_upload(upload: UploadFile) -> pd.DataFrame:
    if not upload.filename or not upload.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload must be a CSV file.",
        )
    content = await _read_upload_bytes(upload)
    try:
        return await run_in_threadpool(
            read_panel_csv, BytesIO(content), max_rows=MAX_PANEL_ROWS
        )
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded CSV is invalid: {error}",
        ) from error


async def _read_upload_bytes(upload: UploadFile) -> bytes:
    if not upload.filename or not upload.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="فقط فایل CSV پذیرفته می‌شود.")
    buffer = BytesIO()
    while chunk := await upload.read(1024 * 1024):
        buffer.write(chunk)
        if buffer.tell() > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"حجم فایل نباید از {MAX_UPLOAD_BYTES} بایت بیشتر باشد.",
            )
    if buffer.tell() == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="فایل خالی است.")
    return buffer.getvalue()


def _quality_for_bytes(content: bytes) -> tuple[pd.DataFrame, dict[str, object]]:
    try:
        panel = read_panel_csv(BytesIO(content), max_rows=MAX_PANEL_ROWS)
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ساختار CSV قابل خواندن نیست.") from error
    intake = assess_partner_intake(panel)
    if intake["privacy_columns"]:
        raise HTTPException(status_code=422, detail="ستون‌های اطلاعات شخصی را پیش از بارگذاری حذف کنید؛ این تحلیل فقط به فروش تجمیعی نیاز دارد.")
    quality = validate_canonical_panel(panel, max_rows=MAX_PANEL_ROWS)
    if not quality["valid"]:
        raise HTTPException(
            status_code=422,
            detail="فایل از کنترل کیفیت ورودی عبور نکرد؛ آن را اصلاح و دوباره بارگذاری کنید.",
        )
    return panel, quality


@app.post("/v1/datasets", response_model=DatasetResponse)
async def create_dataset(
    request: Request,
    file: Annotated[UploadFile, File(description="فایل CSV فروش هفتگی")],
) -> dict[str, object]:
    """Store a validated upload behind a stable dataset identifier."""
    access = _request_access(request)
    content = await _read_upload_bytes(file)
    _panel, quality = await run_in_threadpool(_quality_for_bytes, content)
    dataset_id = hashlib.sha256(content).hexdigest()[:24]
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    dataset_path = UPLOAD_ROOT / f"{dataset_id}.csv"
    await run_in_threadpool(_write_snapshot, dataset_path, content)
    record = {
        "dataset_id": dataset_id,
        "filename": _safe_upload_filename(file.filename),
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "path": str(dataset_path),
        "quality": quality,
        "status": "ready" if quality["valid"] else "rejected",
        "organization_id": access.organization_id,
        "created_by": access.principal_id,
    }
    _store().put("dataset", dataset_id, record)
    return {key: value for key, value in record.items() if key != "path"}


@app.post("/v1/datasets/import-path", response_model=DatasetResponse)
def import_dataset_path(request: DatasetImportRequest, http_request: Request) -> dict[str, object]:
    """Register an approved local dataset through the product contract."""
    access = _request_access(http_request)
    _require_local_path_mode(access)
    resolved_path = Path(request.input_path).resolve()
    allowed_roots = (LOCAL_DATA_ROOT.resolve(), UPLOAD_ROOT.resolve())
    if not any(resolved_path == root or root in resolved_path.parents for root in allowed_roots):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="مسیر داده در محیط کنترل‌شده مجاز نیست.")
    if not resolved_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="فایل داده پیدا نشد.")
    if resolved_path.stat().st_size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="حجم فایل از حد مجاز بیشتر است.")
    content = resolved_path.read_bytes()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="حجم فایل از حد مجاز بیشتر است.")
    _panel, quality = _quality_for_bytes(content)
    content_sha256 = hashlib.sha256(content).hexdigest()
    provenance = _read_source_provenance(resolved_path, content_sha256)
    provenance_sha256 = (
        hashlib.sha256(_stable_json_bytes(provenance)).hexdigest()
        if provenance is not None
        else None
    )
    dataset_id = content_sha256[:24]
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    snapshot = UPLOAD_ROOT / f"{dataset_id}.csv"
    _write_snapshot(snapshot, content)
    record = {
        "dataset_id": dataset_id,
        "filename": resolved_path.name,
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "path": str(snapshot),
        "quality": quality,
        "status": "ready" if quality["valid"] else "rejected",
        "provenance": provenance,
        "provenance_sha256": provenance_sha256,
        "organization_id": access.organization_id,
        "created_by": access.principal_id,
    }
    _store().put("dataset", dataset_id, record)
    return {key: value for key, value in record.items() if key != "path"}


@app.get("/v1/datasets/{dataset_id}", response_model=DatasetResponse)
def get_dataset(dataset_id: str, request: Request) -> dict[str, object]:
    record = _dataset_record(dataset_id, _request_access(request))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="dataset پیدا نشد.")
    return {key: value for key, value in record.items() if key != "path"}


def _promotion_listing(
    panel: pd.DataFrame,
    *,
    limit: int,
    offset: int,
    store_id: str | None = None,
    upc: str | None = None,
) -> dict[str, object]:
    episodes = detect_promotion_episodes(panel)
    filtered = episodes
    if store_id is not None:
        filtered = filtered[filtered["store_id"].eq(store_id)]
    if upc is not None:
        filtered = filtered[filtered["upc"].eq(upc)]
    filtered = filtered.sort_values(["start_date", "store_id", "upc"], kind="stable")
    try:
        representative = select_representative_event(panel)
        representative_key = str(representative["event_key"])
    except ValueError:
        representative = None
        representative_key = None

    def serialize(row: pd.Series, *, is_representative: bool = False) -> dict[str, object]:
        history = panel[
            panel["store_id"].astype(str).eq(str(row["store_id"]))
            & panel["upc"].astype(str).eq(str(row["upc"]))
            & (pd.to_datetime(panel["week_end_date"]) < pd.Timestamp(row["start_date"]))
            & pd.to_numeric(panel["promotion_flag"], errors="coerce").eq(0)
        ]
        return {
            **row.to_dict(),
            "has_pre_promotion_history": not history.empty,
            "is_representative": is_representative,
        }

    page = filtered.iloc[offset : offset + limit]
    records = [
        serialize(row, is_representative=str(row["event_key"]) == representative_key)
        for _, row in page.iterrows()
    ]
    representative_record = None
    if representative is not None:
        representative_row = episodes.loc[
            episodes["event_key"].eq(representative_key)
        ].iloc[0]
        representative_record = serialize(representative_row, is_representative=True)
    total = len(filtered)
    return {
        "count": total,
        "returned": len(records),
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(records) < total,
        "representative_event_key": representative_key,
        "representative_event": representative_record,
        "events": records,
    }


@app.get("/v1/datasets/{dataset_id}/promotions", response_model=PromotionListResponse)
def list_dataset_promotions(
    dataset_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    store_id: str | None = None,
    upc: str | None = None,
) -> dict[str, object]:
    """List selectable promotion events for an uploaded, quality-approved dataset."""
    record = _dataset_record(dataset_id, _request_access(request))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="dataset پیدا نشد.")
    if record["status"] != "ready":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="dataset برای انتخاب رویداد آماده نیست.")
    panel = _load_valid_panel(str(record["path"]))
    return _promotion_listing(
        panel, limit=limit, offset=offset, store_id=store_id, upc=upc
    )


@app.post("/v1/panels/validate", response_model=PanelQualityResponse)
def validate_panel_path(
    request: DatasetPathRequest, http_request: Request
) -> dict[str, object]:
    _require_local_path_mode(_request_access(http_request))
    panel = _load_valid_panel(request.input_path)
    return validate_canonical_panel(panel, max_rows=MAX_PANEL_ROWS)


@app.post("/v1/panels/validate-upload", response_model=PanelQualityResponse)
async def validate_panel_upload(
    file: Annotated[UploadFile, File(description="Canonical weekly panel CSV")],
) -> dict[str, object]:
    panel = await _read_csv_upload(file)
    if assess_partner_intake(panel)["privacy_columns"]:
        raise HTTPException(
            status_code=422,
            detail="ستون‌های اطلاعات شخصی را پیش از بارگذاری حذف کنید؛ این تحلیل فقط به فروش تجمیعی نیاز دارد.",
        )
    return validate_canonical_panel(panel, max_rows=MAX_PANEL_ROWS)


@app.post("/v1/promotions", response_model=PromotionListResponse)
def list_promotions(
    request: PromotionListRequest, http_request: Request
) -> dict[str, object]:
    _require_local_path_mode(_request_access(http_request))
    panel = _load_valid_panel(request.input_path)
    return _promotion_listing(
        panel,
        limit=request.limit,
        offset=request.offset,
        store_id=request.store_id,
        upc=request.upc,
    )


@app.post("/v1/audits", response_model=PromotionAuditResult)
def create_audit(request: AuditRequest, http_request: Request) -> PromotionAuditResult:
    _require_local_path_mode(_request_access(http_request))
    panel = _load_valid_panel(request.input_path)
    try:
        if request.store_id is None:
            selection = select_representative_event(panel)
        else:
            selection = {
                "store_id": request.store_id,
                "upc": request.upc,
                "start_date": request.start_date,
            }
        return audit_promotion_event(
            panel,
            store_id=str(selection["store_id"]),
            upc=str(selection["upc"]),
            start_date=selection["start_date"],
            contribution_assumption=request.contribution_assumption,
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


def _dashboard_summary_for_path(
    input_path: str,
    selected_event: dict[str, object] | None = None,
    dataset_name: str | None = None,
    *,
    panel: pd.DataFrame | None = None,
    source_provenance: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return one stable, manager-facing payload for the web dashboard.

    The API deliberately keeps the observational boundary visible: this endpoint
    does not turn a promotion comparison into a causal or profit claim.
    """
    panel = panel if panel is not None else _load_valid_panel(input_path)
    quality = validate_canonical_panel(panel, max_rows=MAX_PANEL_ROWS)
    try:
        selection = selected_event or select_representative_event(panel)
        audit = audit_promotion_event(
            panel,
            store_id=str(selection["store_id"]),
            upc=str(selection["upc"]),
            start_date=selection["start_date"],
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    prepared = panel.copy()
    prepared["week_end_date"] = pd.to_datetime(prepared["week_end_date"])
    event_start = pd.Timestamp(selection["start_date"])
    event_end = pd.Timestamp(audit.end_date)
    trend = prepared[
        (prepared["store_id"].astype(str) == str(selection["store_id"]))
        & (prepared["upc"].astype(str) == str(selection["upc"]))
        & (prepared["week_end_date"] >= event_start - pd.Timedelta(days=56))
        & (prepared["week_end_date"] <= event_end + pd.Timedelta(days=56))
    ].sort_values("week_end_date")
    trend_records = [
        {
            "week_end_date": row.week_end_date.date().isoformat(),
            "units": float(row.units),
            "promotion_flag": int(row.promotion_flag),
        }
        for row in trend.itertuples(index=False)
    ]
    return {
        "quality": quality,
        "audit": audit.model_dump(mode="json"),
        "decision_support": build_manager_decision_support(audit).model_dump(mode="json"),
        "warning_presentations": [
            item.model_dump(mode="json")
            for item in build_warning_presentations(
                audit.warnings,
                inventory_column_present="inventory_on_hand" in panel.columns,
                policy=audit.policy,
            )
        ],
        "trend": trend_records,
        "dataset_name": dataset_name or Path(input_path).name,
        "source_provenance": source_provenance,
        "source_notes": _source_notes(source_provenance),
    }


def _report_cache_key(
    dataset_sha256: str,
    selected_event: dict[str, object] | None,
    *,
    selection_mode: str = "manual",
    provenance_sha256: str | None = None,
) -> str:
    """Isolate cached analytics by exact source bytes, campaign and logic versions."""
    event_for_key = selected_event or {}
    normalized_event = {
        key: value.isoformat() if hasattr(value, "isoformat") else value
        for key, value in event_for_key.items()
    }
    policy_bytes = json.dumps(
        DEFAULT_AUDIT_POLICY.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    cache_identity = {
        "dataset_sha256": dataset_sha256,
        "selected_event": normalized_event,
        "selection_mode": selection_mode,
        "product_version": __version__,
        "analysis_logic_version": RETAIL_ANALYSIS_LOGIC_VERSION,
        "audit_policy_sha256": hashlib.sha256(policy_bytes).hexdigest(),
        "result_schema": REPORT_RESULT_SCHEMA_VERSION,
        "cache_envelope_version": RETAIL_CACHE_ENVELOPE_VERSION,
        "analysis_type": "promotion_audit",
        "source_provenance_sha256": provenance_sha256,
    }
    return hashlib.sha256(
        json.dumps(cache_identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def _normalized_event(event: dict[str, object] | None) -> dict[str, object] | None:
    if event is None:
        return None
    return {
        key: (
            value.date().isoformat()
            if isinstance(value, datetime)
            else value.isoformat()
            if hasattr(value, "isoformat")
            else value
        )
        for key, value in event.items()
    }


def _stable_json_bytes(payload: object) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _retail_result_hash(result: dict[str, object]) -> str:
    return hashlib.sha256(_stable_json_bytes(result)).hexdigest()


@app.post("/v1/dashboard/summary")
def dashboard_summary(
    request: DatasetPathRequest, http_request: Request
) -> dict[str, object]:
    _require_local_path_mode(_request_access(http_request))
    return _dashboard_summary_for_path(request.input_path)


@app.post(
    "/v1/optimization/comparisons",
    response_model=ManagerPolicyComparison,
    tags=["promotion-economics"],
)
def compare_promotion_scenarios(
    request: ManagerScenarioComparisonRequest,
) -> ManagerPolicyComparison:
    """Compare evidenced scenarios against a caller-supplied manager hurdle."""

    comparison = compare_scenarios(request.optimization)
    try:
        return evaluate_manager_policy(comparison, request.policy)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@app.post(
    "/v1/optimization/comparisons/pdf",
    tags=["promotion-economics"],
    responses={200: {"content": {"application/pdf": {}}}},
)
def download_scenario_comparison_pdf(request: ManagerScenarioComparisonRequest) -> Response:
    """Return a downloadable review copy without storing the submitted scenario."""
    comparison = compare_scenarios(request.optimization)
    try:
        result = evaluate_manager_policy(comparison, request.policy)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    from apps.api.pdf import build_scenario_comparison_pdf

    pdf_bytes = build_scenario_comparison_pdf(
        request.model_dump(mode="json"), result.model_dump(mode="json")
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="promoguard-scenario-comparison.pdf"',
            "Cache-Control": "no-store, private",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _run_report(
    report_id: str,
    dataset_id: str,
    selected_event: dict[str, object] | None = None,
    organization_id: str | None = None,
) -> None:
    report = _store().claim_report(report_id)
    if report is None:
        return
    try:
        report["status"] = "running"
        report["progress"] = 20
        access = (
            AccessContext(deployment_scope="single_tenant_pilot", organization_id=organization_id)
            if organization_id is not None
            else DeploymentConfig.from_environment().context()
        )
        dataset = _dataset_record(dataset_id, access)
        if dataset is None:
            raise ValueError("فایل داده پیدا نشد؛ آن را دوباره بارگذاری کنید.")
        source = Path(str(dataset["path"]))
        if hashlib.sha256(source.read_bytes()).hexdigest() != dataset["sha256"]:
            raise ValueError("فایل ذخیره‌شده تغییر کرده است؛ نسخهٔ مجاز را دوباره بارگذاری کنید.")
        selection_mode = "manual" if selected_event is not None else "automatic_representative"
        panel: pd.DataFrame | None = None
        if selected_event is None:
            panel = _load_valid_panel(str(source))
            resolved_request = select_representative_event(panel)
        else:
            resolved_request = selected_event
        source_provenance = dataset.get("provenance")
        provenance_sha256 = dataset.get("provenance_sha256")
        requested_event = _normalized_event(resolved_request)
        cache_key = _report_cache_key(
            str(dataset["sha256"]),
            requested_event,
            selection_mode=selection_mode,
            provenance_sha256=(str(provenance_sha256) if provenance_sha256 else None),
        )
        cache_path = REPORT_ROOT / "cache" / f"{cache_key}.json"
        result = None
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and isinstance(cached.get("metadata"), dict):
                    metadata = cached["metadata"]
                    cached_result = cached.get("result")
                    resolved_event = metadata.get("resolved_event")
                    if (
                        metadata.get("cache_key") == cache_key
                        and metadata.get("dataset_sha256") == dataset["sha256"]
                        and metadata.get("analysis_type") == "promotion_audit"
                        and metadata.get("analysis_logic_version") == RETAIL_ANALYSIS_LOGIC_VERSION
                        and metadata.get("policy_sha256") == hashlib.sha256(
                            _stable_json_bytes(DEFAULT_AUDIT_POLICY.model_dump(mode="json"))
                        ).hexdigest()
                        and metadata.get("result_schema") == REPORT_RESULT_SCHEMA_VERSION
                        and metadata.get("cache_envelope_version") == RETAIL_CACHE_ENVELOPE_VERSION
                        and metadata.get("source_provenance_sha256") == provenance_sha256
                        and metadata.get("selection_mode") == selection_mode
                        and metadata.get("requested_event") == requested_event
                        and metadata.get("resolved_event") == requested_event
                        and isinstance(cached_result, dict)
                        and metadata.get("result_sha256") == _retail_result_hash(cached_result)
                    ):
                        resolved_identity = (
                            {
                                "store_id": cached_result["audit"]["store_id"],
                                "upc": cached_result["audit"]["upc"],
                                "start_date": cached_result["audit"]["start_date"],
                            }
                            if isinstance(cached_result.get("audit"), dict)
                            else None
                        )
                        if resolved_event == resolved_identity:
                            result = validate_retail_report_result(
                                cached_result,
                                expected_event=resolved_identity,
                                expected_dataset_name=str(dataset["filename"]),
                            ).model_dump(mode="json")
                    report["cache_hit"] = True
                if result is None:
                    report["cache_hit"] = False
            except (OSError, ValueError, TypeError):
                result = None
        if result is None:
            if panel is None:
                panel = _load_valid_panel(str(source))
            result = _dashboard_summary_for_path(
                str(dataset["path"]),
                resolved_request,
                str(dataset["filename"]),
                panel=panel,
                source_provenance=(
                    source_provenance if isinstance(source_provenance, dict) else None
                ),
            )
            validated = validate_retail_report_result(
                result,
                expected_event=resolved_request,
                expected_dataset_name=str(dataset["filename"]),
            )
            result = validated.model_dump(mode="json")
            resolved_event = {
                "store_id": validated.audit.store_id,
                "upc": validated.audit.upc,
                "start_date": validated.audit.start_date.isoformat(),
            }
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            policy_sha256 = hashlib.sha256(
                _stable_json_bytes(DEFAULT_AUDIT_POLICY.model_dump(mode="json"))
            ).hexdigest()
            envelope = {
                "metadata": {
                    "cache_key": cache_key,
                    "dataset_sha256": dataset["sha256"],
                    "analysis_type": "promotion_audit",
                    "selection_mode": selection_mode,
                    "analysis_logic_version": RETAIL_ANALYSIS_LOGIC_VERSION,
                    "policy_sha256": policy_sha256,
                    "result_schema": REPORT_RESULT_SCHEMA_VERSION,
                    "cache_envelope_version": RETAIL_CACHE_ENVELOPE_VERSION,
                    "source_provenance_sha256": provenance_sha256,
                    "requested_event": requested_event,
                    "resolved_event": resolved_event,
                    "result_sha256": _retail_result_hash(result),
                },
                "result": result,
            }
            _write_snapshot(cache_path, _stable_json_bytes(envelope))
            report["cache_hit"] = False
        else:
            resolved_event = {
                "store_id": result["audit"]["store_id"],
                "upc": result["audit"]["upc"],
                "start_date": result["audit"]["start_date"],
            }
        report["selected_event"] = resolved_event
        report["progress"] = 90
        _save_report(report)
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        result_path = REPORT_ROOT / f"{report_id}.json"
        result_bytes = _stable_json_bytes(result)
        _write_snapshot(result_path, result_bytes)
        if not result_path.is_file():
            raise OSError("گزارش ذخیره‌شده در دسترس نیست.")
        persisted_result = json.loads(result_path.read_text(encoding="utf-8"))
        report["result"] = validate_retail_report_result(
            persisted_result,
            expected_event=resolved_event,
            expected_dataset_name=str(dataset["filename"]),
        ).model_dump(mode="json")
        report["progress"] = 100
        report["status"] = "ready"
    except HTTPException:
        report["status"] = "failed"
        report["error"] = "رویداد برای تحلیل آماده نیست؛ تاریخ کمپین، سابقهٔ فروش و کامل‌بودن فایل را بررسی کنید."
    except (KeyError, OSError, TypeError, ValueError) as error:
        LOGGER.warning("Retail report %s failed: %s", report_id, error)
        report["status"] = "failed"
        report["error"] = "گزارش کامل نشد؛ فایل و دادهٔ ورودی را بررسی کنید و در صورت تکرار شناسه را ارائه دهید."
    except Exception:
        # A background job must not remain "running" after an unexpected failure.
        LOGGER.exception("Report job failed: %s", report_id)
        report["status"] = "failed"
        report["error"] = "تحلیل با خطای داخلی متوقف شد؛ شناسهٔ گزارش را برای بررسی فنی نگه دارید."
    finally:
        _save_report(report)


def _run_hillstrom_report(
    report_id: str, organization_id: str | None = None
) -> None:
    """Run a public randomized-experiment report using the shared durable job store."""
    report = _store().claim_report(report_id)
    if report is None:
        return
    try:
        if not HILLSTROM_DATASET_PATH.is_file():
            raise ValueError("دادهٔ Hillstrom پیدا نشد؛ فرمان download_hillstrom را اجرا کنید.")
        expected_sha256 = str(report["configuration"]["source_sha256"])
        if hillstrom_sha256_file(HILLSTROM_DATASET_PATH) != expected_sha256:
            raise ValueError("فایل benchmark بعد از ثبت گزارش تغییر کرده؛ داده را دوباره دریافت کنید.")
        cache_identity = {
            "dataset_sha256": expected_sha256,
            "configuration": report["configuration"]["analysis"],
            "product_version": __version__,
            "result_schema": HILLSTROM_REPORT_SCHEMA_VERSION,
        }
        cache_key = hashlib.sha256(
            json.dumps(cache_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        cache_path = REPORT_ROOT / "cache" / f"hillstrom-{cache_key}.json"
        result = None
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if _valid_hillstrom_result(cached, expected_sha256):
                    result = cached
                    report["cache_hit"] = True
            except (OSError, ValueError, TypeError):
                result = None
        if result is None:
            configuration = HillstromAnalysisConfig.model_validate(
                report["configuration"]["analysis"]
            )

            def update_progress(value: int) -> None:
                report["progress"] = value
                _save_report(report)

            result = evaluate_hillstrom_csv(
                HILLSTROM_DATASET_PATH,
                configuration,
                progress_callback=update_progress,
            )
            if not _valid_hillstrom_result(result, expected_sha256):
                raise ValueError("خروجی تحلیل با قرارداد گزارش Hillstrom سازگار نیست.")
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_cache_path = cache_path.with_name(f"{cache_path.name}.{report_id}.tmp")
            temporary_cache_path.write_text(
                json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary_cache_path, cache_path)
            report["cache_hit"] = False
        report["progress"] = 95
        _save_report(report)
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        (REPORT_ROOT / f"{report_id}.json").write_text(
            json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
        )
        report["result"] = result
        report["progress"] = 100
        report["status"] = "ready"
    except (OSError, KeyError, TypeError, ValueError) as error:
        LOGGER.warning("Hillstrom report %s failed: %s", report_id, error)
        report["status"] = "failed"
        report["error"] = "تحلیل کامل نشد؛ دادهٔ benchmark را بررسی کنید و در صورت تکرار شناسه را ارائه دهید."
    except Exception:
        LOGGER.exception("Hillstrom report job failed: %s", report_id)
        report["status"] = "failed"
        report["error"] = "تحلیل آزمایش با خطای داخلی متوقف شد؛ شناسهٔ گزارش را نگه دارید."
    finally:
        _save_report(report)


def _enqueue_hillstrom_report(
    configuration: HillstromAnalysisConfig,
    background_tasks: BackgroundTasks,
    *,
    expected_source_sha256: str | None = None,
    access: AccessContext | None = None,
) -> dict[str, object]:
    if not HILLSTROM_DATASET_PATH.is_file():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="دادهٔ Hillstrom آماده نیست؛ ابتدا tools/download_hillstrom.py را اجرا کنید.",
        )
    source_hash = hillstrom_sha256_file(HILLSTROM_DATASET_PATH)
    if expected_source_sha256 is not None and source_hash != expected_source_sha256:
        raise HTTPException(
            status_code=409,
            detail="فایل benchmark نسبت به گزارش قبلی تغییر کرده؛ برای نسخهٔ فعلی گزارش تازه بسازید.",
        )
    report_id = f"rpt_{uuid4().hex[:16]}"
    if access is None:
        access = DeploymentConfig.from_environment().context()
    analysis_configuration = configuration.model_dump(mode="json")
    record: dict[str, object] = {
        "report_id": report_id,
        "dataset_id": f"hillstrom-{source_hash[:16]}",
        "analysis_type": "randomized_experiment",
        "configuration": {
            "benchmark": HILLSTROM_DATASET,
            "source_sha256": source_hash,
            "analysis": analysis_configuration,
        },
        "selected_event": None,
        "cache_hit": None,
        "status": "queued",
        "progress": 0,
        "result": None,
        "error": None,
        "created_at": datetime.now(UTC).isoformat(),
        "organization_id": access.organization_id,
        "created_by": access.principal_id,
    }
    _save_report(record)
    if access.organization_id is None:
        # Preserve the small direct-call seam used by the local demo tests.
        background_tasks.add_task(_run_hillstrom_report, report_id)
    else:
        background_tasks.add_task(_run_hillstrom_report, report_id, access.organization_id)
    return record


@app.post("/v1/experiments/hillstrom/reports", response_model=ReportResponse, status_code=202)
def create_hillstrom_report(
    request: HillstromReportCreateRequest,
    background_tasks: BackgroundTasks,
    http_request: Request,
) -> dict[str, object]:
    """Queue a randomized campaign evaluation of the locally available public dataset."""
    try:
        configuration = HillstromAnalysisConfig.model_validate(request.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _enqueue_hillstrom_report(
        configuration, background_tasks, access=_request_access(http_request)
    )
@app.post("/v1/reports", response_model=ReportResponse, status_code=status.HTTP_202_ACCEPTED)
def create_report(
    request: ReportCreateRequest,
    background_tasks: BackgroundTasks,
    http_request: Request,
) -> dict[str, object]:
    access = _request_access(http_request)
    dataset = _dataset_record(request.dataset_id, access)
    if dataset is None or dataset["status"] != "ready":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="dataset برای تحلیل آماده نیست.")
    report_id = f"rpt_{uuid4().hex[:16]}"
    selected_event = None
    if request.store_id is not None:
        selected_event = {
            "store_id": request.store_id,
            "upc": request.upc,
            "start_date": request.start_date,
        }
    record = {
        "report_id": report_id,
        "dataset_id": request.dataset_id,
        "selected_event": selected_event,
        "cache_hit": None,
        "status": "queued",
        "progress": 0,
        "result": None,
        "error": None,
        "created_at": datetime.now(UTC).isoformat(),
        "organization_id": access.organization_id,
        "created_by": access.principal_id,
    }
    _save_report(record)
    background_tasks.add_task(
        _run_report,
        report_id,
        request.dataset_id,
        selected_event,
        access.organization_id,
    )
    return record


@app.get("/v1/reports/{report_id}", response_model=ReportResponse)
def get_report(report_id: str, request: Request) -> dict[str, object]:
    report = _report_record(report_id, _request_access(request))
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="گزارش پیدا نشد.")
    return report


@app.get("/v1/reports", response_model=ReportListResponse)
def list_reports(
    request: Request, limit: int = Query(default=50, ge=1, le=100)
) -> dict[str, object]:
    access = _request_access(request)
    records = (
        _store().list("report", limit)
        if access.deployment_scope == "local_demo_only"
        else _store().list_scoped("report", str(access.organization_id), limit)
    )
    allowed = {"report_id", "analysis_type", "status", "created_at"}
    return {"reports": [{key: record[key] for key in allowed if key in record} for record in records]}


@app.post("/v1/reports/{report_id}/retry", response_model=ReportResponse, status_code=202)
def retry_report(
    report_id: str, background_tasks: BackgroundTasks, request: Request
) -> dict[str, object]:
    access = _request_access(request)
    previous = _report_record(report_id, access)
    if previous is None:
        raise HTTPException(status_code=404, detail="گزارش پیدا نشد.")
    if previous["status"] != "failed":
        raise HTTPException(status_code=409, detail="فقط تحلیل ناموفق قابل تلاش مجدد است.")
    if previous.get("analysis_type") == "randomized_experiment":
        analysis = (previous.get("configuration") or {}).get("analysis")
        expected_sha256 = (previous.get("configuration") or {}).get("source_sha256")
        if not isinstance(analysis, dict):
            raise HTTPException(status_code=422, detail="تنظیمات گزارش قبلی قابل بازیابی نیست.")
        if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
            raise HTTPException(status_code=422, detail="هش منبع گزارش قبلی موجود نیست؛ گزارش تازه بسازید.")
        try:
            configuration = HillstromAnalysisConfig.model_validate(analysis)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="تنظیمات گزارش قبلی معتبر نیست؛ گزارش تازه‌ای بسازید.") from exc
        return _enqueue_hillstrom_report(
            configuration,
            background_tasks,
            expected_source_sha256=expected_sha256,
            access=access,
        )
    event = previous.get("selected_event") or {}
    return create_report(
        ReportCreateRequest(dataset_id=str(previous["dataset_id"]), **event),
        background_tasks,
        request,
    )


@app.get("/v1/reports/{report_id}/pdf")
def download_report_pdf(report_id: str, request: Request) -> FileResponse:
    report = _report_record(report_id, _request_access(request))
    if report is None or report["status"] != "ready":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="گزارش هنوز آماده نیست.")
    is_experiment = report.get("analysis_type") == "randomized_experiment"
    result_sha256 = _retail_result_hash(report["result"]) if not is_experiment else None
    pdf_name = (
        f"{report_id}-experiment-v{HILLSTROM_PDF_SCHEMA_VERSION}.pdf"
        if is_experiment else f"{report_id}-retail-v{PROMOTION_PDF_SCHEMA_VERSION}-{result_sha256}.pdf"
    )
    pdf_path = REPORT_ROOT / pdf_name
    if not pdf_path.exists():
        from apps.api.pdf import build_experiment_report_pdf, build_promotion_report_pdf

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        if is_experiment:
            pdf_bytes = build_experiment_report_pdf(report)
        else:
            pdf_bytes = build_promotion_report_pdf(report)
        _write_snapshot(pdf_path, pdf_bytes)
    return FileResponse(pdf_path, media_type="application/pdf", filename=f"{report_id}.pdf")

