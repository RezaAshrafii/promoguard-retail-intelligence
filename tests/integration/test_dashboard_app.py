from pathlib import Path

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
