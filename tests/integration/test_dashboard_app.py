from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from apps.dashboard.app import _load_uploaded_panel

APP_PATH = Path(__file__).parents[2] / "apps" / "dashboard" / "app.py"


def test_dashboard_csv_upload_preserves_distinct_leading_zero_identifiers() -> None:
    content = (
        b"week_end_date,store_id,upc,units,promotion_flag\n"
        b"2024-01-07,001,00010,2,0\n2024-01-07,1,00010,3,0\n"
    )
    panel = _load_uploaded_panel("panel.csv", content)
    assert panel["store_id"].tolist() == ["001", "1"]
    assert panel["upc"].tolist() == ["00010", "00010"]


def test_dashboard_initial_render_has_no_uncaught_exception() -> None:
    # Cold Streamlit/Pandas imports can take more than 20 seconds on constrained Windows workers.
    app = AppTest.from_file(str(APP_PATH), default_timeout=60).run()

    assert not app.exception
    assert {radio.label for radio in app.radio} == {"حالت اجرا"}
    app.radio[0].set_value("تحلیل دستی").run()
    assert {radio.label for radio in app.radio} == {"حالت اجرا", "منبع داده"}
    source_radio = next(radio for radio in app.radio if radio.label == "منبع داده")
    assert "بررسی آمادگی فایل شریک" in source_radio.options
    assert any(button.label == "بارگذاری و کنترل کیفیت" for button in app.button)


def test_partner_readiness_path_renders_without_uncaught_exception() -> None:
    app = AppTest.from_file(str(APP_PATH), default_timeout=60).run()
    app.radio[0].set_value("تحلیل دستی").run()
    source_radio = next(radio for radio in app.radio if radio.label == "منبع داده")
    source_radio.set_value("بررسی آمادگی فایل شریک").run()

    assert not app.exception
    assert any(uploader.label == "فایل CSV شریک را انتخاب کنید" for uploader in app.file_uploader)
    assert any("آپلود فایل" in markdown.value for markdown in app.markdown)


def test_partner_contract_form_does_not_prefill_permission_or_business_facts() -> None:
    app = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app.run()
    app.radio[0].set_value("تحلیل دستی").run()
    source_radio = next(radio for radio in app.radio if radio.label == "منبع داده")
    source_radio.set_value("بررسی آمادگی فایل شریک")
    app.session_state["partner_wizard_step"] = 2
    app.session_state["partner_upload"] = {
        "name": "partner.csv",
        "content": b"opaque-source-bytes",
        "sha256": "a" * 64,
        "frame": pd.DataFrame(
            {
                "week_end_date": ["2025-01-07", "2025-01-14"],
                "store_id": ["s1", "s1"],
                "upc": ["p1", "p1"],
                "units": [0, 12],
                "promotion_flag": [0, 1],
            }
        ),
    }
    app.run()

    assert not app.exception
    values = {field.label: field.value for field in app.text_input}
    for label in ("شناسه منبع", "مالک داده", "مرجع اجازه استفاده", "مرجع تقویم و timezone", "تعریف واحد فروش", "تعریف promotion flag"):
        assert values[label] == ""


def test_manual_audit_remains_available_without_a_representative_event() -> None:
    weeks = pd.date_range("2024-01-07", periods=30, freq="7D")
    panel = pd.DataFrame(
        {
            "week_end_date": weeks,
            "store_id": "1",
            "upc": "10",
            "units": [10] * 20 + [20, 20] + [10] * 8,
            "promotion_flag": [0] * 20 + [1, 1] + [0] * 8,
        }
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=60).run()
    app.session_state["panel"] = panel
    app.radio[0].set_value("تحلیل دستی").run()

    assert not app.exception
    assert any("رویداد نماینده با سابقهٔ کامل پیدا نشد" in item.value for item in app.info)
    assert any(item.label == "رویداد" for item in app.selectbox)
