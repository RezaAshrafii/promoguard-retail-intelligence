from __future__ import annotations

from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

import apps.api.main as api_module
from apps.api.access import DeploymentConfig, bearer_token
from apps.api.main import app


def _pilot_environment(monkeypatch, *, organization: str = "org-a", key: str = "a" * 40) -> None:
    monkeypatch.setenv("PROMOGUARD_DEPLOYMENT_SCOPE", "single_tenant_pilot")
    monkeypatch.setenv("PROMOGUARD_PILOT_API_KEY", key)
    monkeypatch.setenv("PROMOGUARD_PILOT_ORGANIZATION_ID", organization)
    monkeypatch.setenv("PROMOGUARD_PILOT_PRINCIPAL_ID", "pilot-admin")
    monkeypatch.delenv("PROMOGUARD_PILOT_ALLOW_NON_LOOPBACK", raising=False)


def test_bearer_parser_is_strict_and_does_not_accept_malformed_values() -> None:
    assert bearer_token([(b"authorization", b"Bearer " + b"x" * 32)]) == "x" * 32
    assert bearer_token([(b"authorization", b"Basic " + b"x" * 32)]) is None
    assert bearer_token([(b"authorization", b"Bearer x y")]) is None
    assert bearer_token([(b"authorization", b"Bearer\xff")]) is None


def test_pilot_configuration_requires_all_non_secret_identity_fields(monkeypatch) -> None:
    _pilot_environment(monkeypatch)
    assert DeploymentConfig.from_environment().validation_error() is None
    monkeypatch.delenv("PROMOGUARD_PILOT_API_KEY")
    assert DeploymentConfig.from_environment().validation_error() is not None


def test_single_tenant_pilot_requires_bearer_and_keeps_objects_scoped(
    tmp_path: Path, monkeypatch
) -> None:
    _pilot_environment(monkeypatch, organization="org-a", key="a" * 40)
    monkeypatch.setattr(api_module, "RUNTIME_ROOT", tmp_path / "runtime")
    monkeypatch.setattr(api_module, "UPLOAD_ROOT", tmp_path / "runtime" / "datasets")
    monkeypatch.setattr(api_module, "REPORT_ROOT", tmp_path / "runtime" / "reports")

    panel = pd.DataFrame(
        {
            "week_end_date": pd.date_range("2023-01-01", periods=70, freq="7D"),
            "store_id": "001",
            "upc": "00010",
            "units": [10.0] * 55 + [20.0, 20.0] + [10.0] * 13,
            "promotion_flag": [0] * 55 + [1, 1] + [0] * 13,
        }
    )
    client = TestClient(app)
    assert client.get("/health").json()["deployment_scope"] == "single_tenant_pilot"
    assert client.get("/v1/reports").status_code == 401

    headers_a = {"Authorization": "Bearer " + "a" * 40}
    uploaded = client.post(
        "/v1/datasets",
        headers=headers_a,
        files={"file": ("sales.csv", panel.to_csv(index=False).encode(), "text/csv")},
    )
    assert uploaded.status_code == 200
    dataset_id = uploaded.json()["dataset_id"]
    stored = api_module._store().get("dataset", dataset_id)
    assert stored["organization_id"] == "org-a"
    assert stored["created_by"] == "pilot-admin"
    assert client.get(f"/v1/datasets/{dataset_id}", headers=headers_a).status_code == 200

    _pilot_environment(monkeypatch, organization="org-b", key="b" * 40)
    headers_b = {"Authorization": "Bearer " + "b" * 40}
    assert client.get(f"/v1/datasets/{dataset_id}", headers=headers_b).status_code == 404
    assert client.get("/v1/reports", headers=headers_b).json() == {"reports": []}

    _pilot_environment(monkeypatch, organization="org-a", key="a" * 40)
    assert client.get(f"/v1/datasets/{dataset_id}", headers=headers_a).status_code == 200
    assert client.post(
        "/v1/datasets/import-path",
        headers=headers_a,
        json={"input_path": str(tmp_path / "private.csv")},
    ).status_code == 404


def test_non_loopback_override_is_ignored_in_local_demo(monkeypatch) -> None:
    monkeypatch.setenv("PROMOGUARD_DEPLOYMENT_SCOPE", "local_demo_only")
    monkeypatch.setenv("PROMOGUARD_PILOT_ALLOW_NON_LOOPBACK", "true")
    client = TestClient(app, client=("198.51.100.24", 56123))
    assert client.get("/health").status_code == 404
