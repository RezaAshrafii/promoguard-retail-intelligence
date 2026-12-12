from pathlib import Path


def test_operational_api_routes_are_documented() -> None:
    guide = Path("docs/api-dashboard.md").read_text(encoding="utf-8")
    expected_routes = {
        "`POST` | `/v1/datasets`",
        "`POST` | `/v1/datasets/import-path`",
        "`GET` | `/v1/datasets/{dataset_id}/promotions`",
        "`POST` | `/v1/reports`",
        "`GET` | `/v1/reports`",
        "`GET` | `/v1/reports/{report_id}`",
        "`POST` | `/v1/reports/{report_id}/retry`",
        "`GET` | `/v1/reports/{report_id}/pdf`",
        "`POST` | `/v1/experiments/hillstrom/reports`",
        "`POST` | `/v1/optimization/comparisons`",
        "`POST` | `/v1/optimization/comparisons/pdf`",
    }
    missing = sorted(route for route in expected_routes if route not in guide)
    assert not missing, f"API routes are missing from docs/api-dashboard.md: {missing}"
