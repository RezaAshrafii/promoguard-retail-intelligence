from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "submission" / "royesh-1405"


def test_current_park_submission_entry_points_to_reviewed_package() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "submission/royesh-1405/README.fa.md" in readme


def test_current_package_has_required_documents_and_evidence_labels() -> None:
    required = {
        "README.fa.md",
        "one-page-brief-fa.md",
        "evidence-index-fa.md",
        "six-month-plan-fa.md",
        "demo-scenario-fa.md",
    }
    assert required.issubset({path.name for path in PACKAGE.glob("*.md")})

    evidence = (PACKAGE / "evidence-index-fa.md").read_text(encoding="utf-8")
    for label in ("اندازه‌گیری‌شده", "برنامه", "مشروط", "هنوز بررسی نشده"):
        assert label in evidence


def test_sendable_documents_do_not_contain_stale_private_team_claims() -> None:
    for name in ("one-page-brief-fa.md", "evidence-index-fa.md", "six-month-plan-fa.md", "demo-scenario-fa.md"):
        text = (PACKAGE / name).read_text(encoding="utf-8")
        assert "محمد مهدی اسماعیلیان" not in text
        assert "محمد شاهین‌فر" not in text
        assert "خواهر" not in text
        assert "<نام" not in text
        assert "<شماره" not in text


def test_park_package_links_each_technical_claim_to_repository_evidence() -> None:
    evidence = (PACKAGE / "evidence-index-fa.md").read_text(encoding="utf-8")
    for path in (
        "ROADMAP.md",
        "docs/limitations.md",
        "docs/evaluation-protocol.md",
        "reports/phase-06/release-0.6.4-quality-report.json",
        "src/promoguard/insights/promotion_audit.py",
    ):
        assert path in evidence


def test_park_evidence_paths_exist() -> None:
    for relative in (
        "ROADMAP.md",
        "docs/limitations.md",
        "docs/evaluation-protocol.md",
        "reports/phase-06/release-0.6.4-quality-report.json",
        "src/promoguard/insights/promotion_audit.py",
        "tests/unit/test_promotion_audit.py",
    ):
        assert (ROOT / relative).is_file()


def test_older_park_drafts_are_marked_historical() -> None:
    for relative in (
        "promoguard-park-draft-fa.md",
        "submission/park-application-1405/README.fa.md",
        "submission/park-application-1405/MASTER-SUBMISSION-ROADMAP-FA.md",
        "submission/park-application-1405/one-page-brief-fa.md",
        "submission/park-application-1405/form-response-fa.md",
        "docs/team/TEAM-EXECUTION-BOARD-FA.md",
        "docs/team/TEAM-STATUS-REPORT-2026-09-19-FA.md",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "یادداشت تاریخی" in text
