"""Persian, evidence-bounded PDF export for completed promotion reports."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Any

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from promoguard.insights.warning_presentation import build_warning_presentations

ROOT = Path(__file__).resolve().parents[2]
FONT_DIR = ROOT / "assets" / "fonts" / "Vazirmatn"
INK = colors.HexColor("#10222D")
TEAL = colors.HexColor("#00BDAA")
MUTED = colors.HexColor("#697D88")
LINE = colors.HexColor("#DCE7E8")
PALE = colors.HexColor("#EFF8F6")


def _rtl(value: object) -> str:
    return get_display(arabic_reshaper.reshape(str(value)))


def _number(value: object, digits: int = 1) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:,.{digits}f}".rstrip("0").rstrip(".")


def _format_decimal_amount(value: object, digits: int = 2) -> str:
    """Use the web formatter's decimal half-up rule for displayed financial values."""
    try:
        number = Decimal(str(value))
        if not number.is_finite() or digits < 0 or digits > 20:
            return "نامشخص"
        quantum = Decimal(1).scaleb(-digits)
        rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
        return f"{rounded:,.{digits}f}"
    except (InvalidOperation, TypeError, ValueError):
        return "نامشخص"


def _register_fonts() -> None:
    if "PromoGuardVazir" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("PromoGuardVazir", str(FONT_DIR / "Vazirmatn-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("PromoGuardVazir-Bold", str(FONT_DIR / "Vazirmatn-Bold.ttf")))


def build_promotion_report_pdf(report: dict[str, Any]) -> bytes:
    """Build a shareable PDF that carries report identity, evidence, and limits."""
    _register_fonts()
    result = report.get("result") or {}
    audit = result.get("audit") or {}
    quality = result.get("quality") or {}
    decision = result.get("decision_support") or {}
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=12 * mm,
        bottomMargin=13 * mm,
        title="PromoGuard | گزارش ممیزی پروموشن",
        author="PromoGuard",
    )
    base = getSampleStyleSheet()
    title = ParagraphStyle(
        "PGTitle", parent=base["Title"], fontName="PromoGuardVazir-Bold", fontSize=17,
        leading=22, textColor=INK, alignment=TA_RIGHT, spaceAfter=2,
    )
    heading = ParagraphStyle(
        "PGHeading", parent=base["Heading2"], fontName="PromoGuardVazir-Bold", fontSize=10,
        leading=14, textColor=INK, alignment=TA_RIGHT, spaceBefore=4, spaceAfter=3,
    )
    body = ParagraphStyle(
        "PGBody", parent=base["BodyText"], fontName="PromoGuardVazir", fontSize=8,
        leading=11, textColor=INK, alignment=TA_RIGHT, spaceAfter=2,
    )
    small = ParagraphStyle(
        "PGSmall", parent=body, fontSize=6.5, leading=8, textColor=MUTED,
    )
    warning_style = ParagraphStyle(
        "PGWarning", parent=body, fontSize=5.8, leading=7.2, textColor=INK, spaceAfter=0,
    )
    header = ParagraphStyle(
        "PGTableHeader", parent=body, fontName="PromoGuardVazir-Bold", fontSize=8,
        leading=12, textColor=colors.white, alignment=TA_RIGHT,
    )
    cell = ParagraphStyle("PGCell", parent=body, fontSize=7, leading=9)

    def para(text: object, style: ParagraphStyle = body) -> Paragraph:
        return Paragraph(escape(_rtl(text)), style)

    story: list[Any] = [
        para("PromoGuard", ParagraphStyle("PGBrand", parent=title, textColor=TEAL, fontSize=12, leading=18)),
        para("گزارش بررسی عملکرد پروموشن", title),
        para("تحلیل مشاهده‌ای برای مرور شواهد؛ نه اثبات اثر علّی یا سود خالص", small),
        Spacer(1, 5 * mm),
    ]
    for source_note in result.get("source_notes", []):
        story.append(para(f"یادداشت منبع: {source_note}", small))
    if result.get("source_notes"):
        story.append(Spacer(1, 2 * mm))

    identity = [
        [para("شناسه گزارش", cell), para(report.get("report_id", "—"), cell)],
        [para("شناسه داده", cell), para(report.get("dataset_id", "—"), cell)],
        [para("فروشگاه و کالا", cell), para(f"{audit.get('store_id', '—')} · {audit.get('upc', '—')}", cell)],
        [para("بازه پروموشن", cell), para(f"{audit.get('start_date', '—')} تا {audit.get('end_date', '—')}", cell)],
        [para("کیفیت فایل", cell), para(f"{'قابل استفاده' if quality.get('valid') else 'نیازمند بازبینی'} · {_number(quality.get('rows'), 0)} ردیف", cell)],
    ]
    story.append(Table(identity, colWidths=[45 * mm, 125 * mm], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ])))

    story.append(para("خلاصه مدیریتی", heading))
    baseline = (audit.get("baseline_units") or {}).get("point")
    difference = (audit.get("estimated_units_difference_vs_baseline") or {}).get("point")
    difference_interval = audit.get("estimated_units_difference_vs_baseline") or {}
    kpis = [
        [para("فروش مشاهده‌شده", header), para("خط مبنای برآوردی", header), para("تفاوت با مبنا", header)],
        [para(f"{_number(audit.get('observed_units'), 0)} واحد", cell), para(f"{_number(baseline, 1)} واحد", cell), para(f"{_number(difference, 1)} واحد", cell)],
        [para("—", cell), para("روش: " + str(audit.get("baseline_model", "ثبت‌نشده")), cell),
         para(f"بازه تفاوت: {_number(difference_interval.get('lower'), 1)} تا {_number(difference_interval.get('upper'), 1)} واحد", cell)],
    ]
    story.append(Table(kpis, colWidths=[56 * mm] * 3, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("BACKGROUND", (0, 1), (-1, 1), PALE),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ])))

    interval_diagnostics = audit.get("baseline_interval_diagnostics") or {}
    if interval_diagnostics:
        fallback_note = (
            " جفت هفته‌ای متوالی در دسترس نبود و پهنا با آخرین فروش مشاهده‌شده جایگزین شد."
            if interval_diagnostics.get("fallback_used")
            else ""
        )
        story.append(para(
            "دامنهٔ بالا یک دامنهٔ تجربی برای غربالگری است، نه فاصلهٔ اطمینان. "
            f"از { _number(interval_diagnostics.get('empirical_residual_pairs'), 0) } جفت هفتهٔ متوالی استفاده شد؛ "
            f"آخرین مبنای مشاهده‌شده {interval_diagnostics.get('last_baseline_date', '—')} است و "
            f"{_number(interval_diagnostics.get('weeks_from_last_baseline_to_event'), 0)} هفته تا شروع رویداد فاصله دارد."
            f"{fallback_note}", body,
        ))

    story.append(para("پیشنهاد برای قدم بعدی", heading))
    story.append(para(decision.get("label", "برای تصمیم، شواهد بیشتری لازم است"), ParagraphStyle(
        "PGDecision", parent=body, fontName="PromoGuardVazir-Bold", textColor=TEAL, fontSize=10,
    )))
    if decision.get("explanation"):
        story.append(para(decision["explanation"], body))

    story.append(para("بازه‌های بررسی‌شده", heading))
    windows = audit.get("windows") or {}
    # API schema stores named summaries as pre/during/post_window.
    window_rows = [[para(x, header) for x in ("بازه", "هفته لازم", "هفته موجود", "فروش کل", "میانگین هفتگی")]]
    for key, label in (("pre_window", "قبل"), ("during_window", "حین"), ("post_window", "بعد")):
        item = audit.get(key) or windows.get(key) or {}
        window_rows.append([para(label, cell), para(item.get("requested_weeks", "—"), cell),
                            para(item.get("observed_weeks", "—"), cell), para(_number(item.get("total_units"), 0), cell),
                            para(_number(item.get("mean_units")), cell)])
    story.append(Table(window_rows, colWidths=[30 * mm, 28 * mm, 28 * mm, 38 * mm, 44 * mm], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))

    story.append(para("هشدارها و محدودیت‌ها", heading))
    warning_records = result.get("warning_presentations")
    if warning_records is None:
        warning_records = [
            item.model_dump(mode="json")
            for item in build_warning_presentations(
                audit.get("warnings") or [],
                inventory_column_present="inventory_on_hand" in quality.get("columns", []),
                policy=audit.get("policy"),
            )
        ]
    if warning_records:
        for item in warning_records:
            story.append(para(
                f"• {item.get('title', 'هشدار ثبت‌شده')} · {item.get('severity_label', item.get('severity', 'نامشخص'))}",
                warning_style,
            ))
            story.append(para(
                f"{item.get('explanation', item.get('message', item.get('code', 'نیازمند بررسی')))} "
                f"اقدام پیشنهادی: {item.get('next_action', 'جزئیات منبع و شرایط اجرا را بررسی کنید.')}",
                warning_style,
            ))
    else:
        story.append(para("هشدار مشخصی از فهرست این ممیزی ثبت نشده است؛ این به معنی اثبات سود یا اثر علّی نیست.", body))
    story.append(Spacer(1, 2 * mm))
    story.append(para("این گزارش به‌تنهایی مجوز افزایش بودجه، تکرار کمپین یا توقف آن نیست. تصمیم نهایی باید با بررسی مدیر مسئول، داده هزینه و در صورت نیاز آزمون کنترل‌شده گرفته شود.", small))

    def footer(canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
        canvas.setFont("PromoGuardVazir", 7)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 18 * mm, 8 * mm, _rtl(f"شناسه گزارش: {report.get('report_id', '—')}"))
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def build_scenario_comparison_pdf(request: dict[str, Any], result: dict[str, Any]) -> bytes:
    """Build a Persian review copy from the exact submitted inputs and typed API result."""
    _register_fonts()
    optimization = request.get("optimization") or {}
    scenarios = optimization.get("scenarios") or []
    assessments = result.get("assessments") or []
    policy = result.get("policy") or {}
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=17 * mm,
        bottomMargin=18 * mm,
        title="PromoGuard | گزارش مقایسهٔ سناریوهای پروموشن",
        author="PromoGuard",
    )
    base = getSampleStyleSheet()
    title = ParagraphStyle(
        "PGScenarioTitle", parent=base["Title"], fontName="PromoGuardVazir-Bold",
        fontSize=18, leading=27, textColor=INK, alignment=TA_RIGHT, spaceAfter=5,
    )
    heading = ParagraphStyle(
        "PGScenarioHeading", parent=base["Heading2"], fontName="PromoGuardVazir-Bold",
        fontSize=11, leading=18, textColor=INK, alignment=TA_RIGHT, spaceBefore=8, spaceAfter=6,
    )
    body = ParagraphStyle(
        "PGScenarioBody", parent=base["BodyText"], fontName="PromoGuardVazir",
        fontSize=8, leading=13, textColor=INK, alignment=TA_RIGHT, spaceAfter=3,
    )
    small = ParagraphStyle("PGScenarioSmall", parent=body, fontSize=7, leading=11, textColor=MUTED)
    header = ParagraphStyle(
        "PGScenarioHeader", parent=body, fontName="PromoGuardVazir-Bold",
        fontSize=7, leading=10, textColor=colors.white,
    )
    cell = ParagraphStyle("PGScenarioCell", parent=body, fontSize=7, leading=10)

    def para(value: object, style: ParagraphStyle = body) -> Paragraph:
        return Paragraph(escape(_rtl(value)), style)

    def amount(value: object, digits: int = 2) -> str:
        return _format_decimal_amount(value, digits)

    decision_labels = {
        "blocked_by_constraints": "دارای مانع در محدودیت‌ها",
        "candidate_for_human_review": "نامزد بررسی انسانی؛ نه تأیید اجرا",
        "below_manager_hurdle": "زیر حداقل هدف ثبت‌شده",
        "hurdle_not_resolved": "با این بازه، نتیجه روشن نیست",
    }
    evidence_labels = {
        "regular_unit_price": "قیمت عادی",
        "promotion_unit_price": "قیمت کمپین",
        "unit_cost": "بهای واحد",
        "supplier_funding_per_unit": "حمایت تأمین‌کننده برای هر واحد",
        "fixed_trade_spend": "هزینهٔ ثابت کمپین",
        "variable_trade_spend_per_unit": "هزینهٔ متغیر هر واحد",
        "available_inventory_units": "موجودی قابل دسترس",
        "baseline_demand_units": "تقاضای حالت عادی",
        "projected_demand_units": "بازهٔ تقاضای کمپین",
    }
    kind_labels = {
        "partner_export": "خروجی شریک",
        "approved_contract": "قرارداد تأییدشده",
        "model_output": "خروجی مدل",
        "approved_assumption": "فرض تأییدشده",
    }

    story: list[Any] = [
        para("PromoGuard", ParagraphStyle("PGScenarioBrand", parent=title, textColor=TEAL, fontSize=11, leading=17)),
        para("گزارش مقایسهٔ سناریوهای پروموشن", title),
        para("نسخهٔ قابل بازبینی از ورودی و خروجی محاسبه‌شده؛ این فایل نتیجه را به‌عنوان سود واقعی یا اثر علّی معرفی نمی‌کند.", small),
        Spacer(1, 4 * mm),
    ]
    identity = [
        [para("شناسهٔ درخواست", cell), para(result.get("request_id", "—"), cell)],
        [para("حداقل سود هدف مدیر", cell), para(f"{amount(policy.get('minimum_incremental_profit'))} {policy.get('currency', '—')}", cell)],
        [para("مرجع و نام ثبت‌شدهٔ تأییدکننده", cell), para(f"{policy.get('reference', '—')} · {policy.get('approved_by', '—')}", cell)],
        [para("تاریخ ثبت سیاست", cell), para(policy.get("as_of_date", "—"), cell)],
        [para("وضعیت انتخاب", cell), para("هیچ سناریویی انتخاب یا رتبه‌بندی نشده؛ بازبینی انسانی لازم است", cell)],
    ]
    story.append(Table(identity, colWidths=[53 * mm, 117 * mm], style=TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))
    story.append(para("خلاصهٔ سناریوها", heading))
    summary_rows = [[para(label, header) for label in ("سناریو", "وضعیت بررسی", "حد پایین", "میانی", "حد بالا")]]
    scenario_by_id = {item.get("scenario_id"): item for item in scenarios}
    for assessment in assessments:
        currency = assessment.get("currency", policy.get("currency", ""))
        summary_rows.append([
            para(assessment.get("scenario_id", "—"), cell),
            para(decision_labels.get(assessment.get("decision"), "نیازمند بررسی"), cell),
            para(f"{amount(assessment.get('incremental_profit_lower'))} {currency}", cell),
            para(f"{amount(assessment.get('incremental_profit_point'))} {currency}", cell),
            para(f"{amount(assessment.get('incremental_profit_upper'))} {currency}", cell),
        ])
    story.append(LongTable(summary_rows, colWidths=[29 * mm, 48 * mm, 31 * mm, 31 * mm, 31 * mm], repeatRows=1, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))

    for assessment in assessments:
        scenario = scenario_by_id.get(assessment.get("scenario_id"), {})
        scenario_id = assessment.get("scenario_id", "—")
        story.append(para(f"جزئیات سناریو: {scenario_id}", heading))
        story.append(para(
            f"فروشگاه {scenario.get('store_id', '—')} · کالا {scenario.get('sku_id', '—')} · "
            f"از {scenario.get('start_date', '—')} تا {scenario.get('end_date', '—')}", small,
        ))
        result_rows = [[para(label, header) for label in ("شاخص", "مقدار")]]
        result_pairs = [
            ("سود در حالت عادی", f"{amount((assessment.get('conditional_economics') or {}).get('baseline_profit'))} {assessment.get('currency', '')}"),
            ("سود کمپین در بازهٔ واردشده", f"{amount(((assessment.get('conditional_economics') or {}).get('promoted_profit') or {}).get('lower'))} تا {amount(((assessment.get('conditional_economics') or {}).get('promoted_profit') or {}).get('upper'))} {assessment.get('currency', '')}"),
            ("سهم محاسباتی هر واحد", f"{amount(assessment.get('projected_unit_contribution'))} {assessment.get('currency', '')}"),
            ("هزینهٔ تجاری بر مبنای حد بالای تقاضا", f"{amount(assessment.get('projected_trade_spend'))} {assessment.get('currency', '')}"),
            ("موجودی پس از ذخیره", f"{amount(assessment.get('sellable_inventory_units'), 0)} واحد"),
            ("نتیجه نسبت به حد مدیر", decision_labels.get(assessment.get("decision"), "نیازمند بررسی")),
        ]
        result_rows.extend([[para(label, cell), para(value, cell)] for label, value in result_pairs])
        story.append(Table(result_rows, colWidths=[72 * mm, 98 * mm], style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])))
        story.append(para(assessment.get("explanation", ""), body))
        blockers = assessment.get("blocking_reasons") or []
        if blockers:
            story.append(para(f"موانع ثبت‌شده: {', '.join(str(reason) for reason in blockers)}", body))

        scenario_evidence = scenario.get("evidence") or []
        evidence_rows = [[para(label, header) for label in ("ورودی", "نوع منبع", "مرجع", "تاریخ", "تأییدکنندهٔ ثبت‌شده")]]
        for evidence in scenario_evidence:
            field_name = evidence.get("field_name", "")
            evidence_rows.append([
                para(evidence_labels.get(field_name, field_name), cell),
                para(kind_labels.get(evidence.get("kind"), evidence.get("kind", "—")), cell),
                para(evidence.get("reference", "—"), cell),
                para(evidence.get("as_of_date", "—"), cell),
                para(evidence.get("approved_by", "—"), cell),
            ])
        story.append(para("ردیابی منابع ورودی (بررسی اصالت انجام نشده)", heading))
        story.append(LongTable(evidence_rows, colWidths=[34 * mm, 28 * mm, 48 * mm, 25 * mm, 35 * mm], repeatRows=1, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ])))

    story.extend([
        Spacer(1, 3 * mm),
        para("محدودیت و کاربرد مجاز", heading),
        para(result.get("limitation", "") or "", body),
        para("اعداد این گزارش از ورودی و بازهٔ تقاضای ثبت‌شده محاسبه شده‌اند. بازهٔ تقاضا فاصلهٔ اطمینان آماری یا اثر علّی نیست؛ مراجع و نام تأییدکننده را سامانه مستقلاً راستی‌آزمایی نکرده است. بودجه بین گزینه‌ها تخصیص نیافته و هیچ کمپینی انتخاب، تأیید یا اجرا نشده است. این فایل فقط برای بازبینی انسانی است.", small),
        para("چک‌لیست بازبینی مدیر", heading),
        para("۱. مرجع هر قیمت، هزینه، موجودی و تقاضا را با منبع اصلی تطبیق دهید.", body),
        para("۲. تعریف فروشگاه، کالا، تاریخ و واحد پول را پیش از مقایسه تأیید کنید.", body),
        para("۳. روش و دورهٔ ساخت بازهٔ تقاضا را بررسی کنید؛ محدودیت موجودی یا تغییر هم‌زمان دیگر لحاظ شده است؟", body),
        para("۴. پس از تأیید ورودی‌ها دربارهٔ آزمون کنترل‌شده یا دادهٔ بیشتر تصمیم بگیرید؛ این گزارش دستور اجرای کمپین نیست.", body),
    ])

    def footer(canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
        canvas.setFont("PromoGuardVazir", 7)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 18 * mm, 8 * mm, _rtl(f"درخواست: {result.get('request_id', '—')} · PromoGuard · بازبینی انسانی لازم است"))
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def build_experiment_report_pdf(report: dict[str, Any]) -> bytes:
    """Build a shareable PDF for the public randomized Hillstrom evaluation."""
    from promoguard.experiments.presentation import goal_label
    _register_fonts()
    result = report.get("result") or {}
    source = result.get("source") or {}
    design = result.get("design") or {}
    outcome = result.get("primary_outcome") or {}
    uncertainty = result.get("uncertainty") or {}
    assumptions = (report.get("configuration") or {}).get("analysis", {}).get(
        "financial_assumptions"
    ) or {}

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=17 * mm,
        bottomMargin=18 * mm,
        title="PromoGuard | گزارش ارزیابی آزمایش کمپین",
        author="PromoGuard",
    )
    base = getSampleStyleSheet()
    title = ParagraphStyle(
        "PGExperimentTitle", parent=base["Title"], fontName="PromoGuardVazir-Bold",
        fontSize=18, leading=27, textColor=INK, alignment=TA_RIGHT, spaceAfter=5,
    )
    heading = ParagraphStyle(
        "PGExperimentHeading", parent=base["Heading2"], fontName="PromoGuardVazir-Bold",
        fontSize=12, leading=19, textColor=INK, alignment=TA_RIGHT, spaceBefore=8, spaceAfter=6,
    )
    body = ParagraphStyle(
        "PGExperimentBody", parent=base["BodyText"], fontName="PromoGuardVazir",
        fontSize=8.5, leading=14, textColor=INK, alignment=TA_RIGHT, spaceAfter=4,
    )
    small = ParagraphStyle(
        "PGExperimentSmall", parent=body, fontSize=7.2, leading=11, textColor=MUTED,
    )
    header = ParagraphStyle(
        "PGExperimentTableHeader", parent=body, fontName="PromoGuardVazir-Bold",
        fontSize=7.2, leading=11, textColor=colors.white,
    )
    cell = ParagraphStyle("PGExperimentCell", parent=body, fontSize=7.2, leading=11)
    identity_label = ParagraphStyle(
        "PGExperimentIdentityLabel", parent=cell, fontName="PromoGuardVazir-Bold", textColor=INK,
    )
    emphasis = ParagraphStyle(
        "PGExperimentEmphasis", parent=body, fontName="PromoGuardVazir-Bold",
        fontSize=9, leading=15, textColor=TEAL,
    )
    ltr_cell = ParagraphStyle(
        "PGExperimentLTRCell", parent=cell, alignment=0, fontName="Helvetica",
    )

    def para(text: object, style: ParagraphStyle = body) -> Paragraph:
        return Paragraph(escape(_rtl(text)), style)

    def ltr_para(text: object, style: ParagraphStyle) -> Paragraph:
        return Paragraph(escape(str(text)), style)

    def fmt(value: object, digits: int = 2) -> str:
        try:
            return f"{float(value):,.{digits}f}"
        except (TypeError, ValueError):
            return "نامشخص"

    def usd(value: object) -> str:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return "نامشخص"
        return f"USD ({abs(number):,.2f})" if number < 0 else f"USD {number:,.2f}"

    def effect(value: object) -> str:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return "نامشخص"
        if outcome.get("name") == "spend":
            return usd(number)
        return f"{number * 100:,.2f} pp"

    arm_fa = {
        "Mens E-Mail": "ایمیل محصولات مردانه",
        "Womens E-Mail": "ایمیل محصولات زنانه",
        "No E-Mail": "بدون ایمیل",
    }
    story: list[Any] = [
        para("PromoGuard", ParagraphStyle(
            "PGExperimentBrand", parent=title, textColor=TEAL, fontSize=12, leading=18,
        )),
        para("گزارش ارزیابی آزمایش کمپین", title),
        para("نتیجهٔ آزمایش تصادفی ایمیلی Hillstrom؛ درآمد ناخالص از سود جدا نگه داشته شده است.", small),
        Spacer(1, 4 * mm),
    ]

    identity = [
        [para("شناسهٔ گزارش", identity_label), para(report.get("report_id", "ثبت نشده"), cell)],
        [para("نوع تحلیل", identity_label), para("آزمایش تصادفی سه‌گروهی", cell)],
        [para("افراد تخصیص‌یافته", identity_label), para(fmt(design.get("sample_rows"), 0), cell)],
        [para("پیامد اصلی", identity_label), para(outcome.get("unit", outcome.get("name", "ثبت نشده")), cell)],
        [para("بازهٔ پیامد", identity_label), para(design.get("outcome_window", "ثبت نشده"), cell)],
        [para("هدف تجاری / هر نفر", identity_label),
         ltr_para(effect(outcome["minimum_effect_per_person"]), ltr_cell)
         if outcome.get("minimum_effect_per_person") is not None
         else para("هدف تجاری تعیین نشده", cell)],
    ]
    story.append(Table(identity, colWidths=[48 * mm, 122 * mm], style=TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))

    story.append(para("اندازهٔ هر گروه", heading))
    counts = design.get("arm_counts") or {}
    arm_rows = [[para("گروه", header), para("تعداد افراد", header)]]
    for arm in ("No E-Mail", "Mens E-Mail", "Womens E-Mail"):
        arm_rows.append([para(arm_fa.get(arm, arm), cell), para(fmt(counts.get(arm), 0), cell)])
    story.append(Table(arm_rows, colWidths=[125 * mm, 45 * mm], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))

    story.append(para("نتیجهٔ سه مقایسهٔ ازپیش‌تعیین‌شده", heading))
    comparison_by_key = {}
    for item in result.get("comparisons", []):
        treatment_arm = item.get("treatment_arm")
        control_arm = item.get("control_arm")
        contrast_type = item.get("contrast_type") or (
            "treatment_vs_control" if control_arm == "No E-Mail" else
            "treatment_vs_treatment" if control_arm == "Womens E-Mail" else None
        )
        if treatment_arm and control_arm and contrast_type:
            comparison_by_key[(treatment_arm, control_arm, contrast_type)] = item
    comparison_order = (
        ("Mens E-Mail", "No E-Mail", "treatment_vs_control"),
        ("Womens E-Mail", "No E-Mail", "treatment_vs_control"),
        ("Mens E-Mail", "Womens E-Mail", "treatment_vs_treatment"),
    )
    result_rows = [[
        para("مقایسه", header), para("اثر به‌ازای هر نفر", header),
        para("بازهٔ هم‌زمان ۹۵٪", header), para("وضعیت", header),
    ]]
    for key in comparison_order:
        item = comparison_by_key.get(key)
        if item is None:
            continue
        first = arm_fa.get(item.get("treatment_arm"), item.get("treatment_arm", "نامشخص"))
        second = arm_fa.get(item.get("control_arm"), item.get("control_arm", "نامشخص"))
        if item.get("statistical_direction_status") == "positive_evidence_vs_zero":
            status_text = "افزایش نسبت به صفر پشتیبانی می‌شود"
        elif item.get("statistical_direction_status") == "negative_evidence_vs_zero":
            status_text = "کاهش نسبت به صفر پشتیبانی می‌شود"
        elif item.get("statistical_direction_status") == "insufficient_sample":
            status_text = "نمونه برای قضاوت کافی نیست"
        else:
            status_text = "تفاوت روشن نیست"
        result_rows.append([
            para(f"{first} در برابر {second}", cell),
            ltr_para(effect(item.get("incremental_effect_per_person")), ltr_cell),
            ltr_para(f"{effect(item.get('familywise_ci_lower_per_person'))} - {effect(item.get('familywise_ci_upper_per_person'))}", ltr_cell),
            [para(f"جهت تغییر: {status_text}", cell),
             para(f"هدف تجاری: {goal_label(item.get('business_goal_status'))}", cell)],
        ])
    story.append(Table(result_rows, colWidths=[53 * mm, 34 * mm, 39 * mm, 44 * mm], repeatRows=1, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ])))

    story.append(para("میانگین پیامد اصلی در هر گروه", heading))
    means_rows = [[para("گروه", header), para("میانگین پیامد", header), para("واحد", header)]]
    for arm in ("Mens E-Mail", "Womens E-Mail"):
        item = comparison_by_key.get((arm, "No E-Mail", "treatment_vs_control"))
        if item is None:
            continue
        means_rows.append([
            para(arm_fa.get(arm, arm or "نامشخص"), cell),
            ltr_para(effect(item.get("treatment_mean_per_person")), ltr_cell),
            para(outcome.get("unit", "به‌ازای هر فرد تخصیص‌یافته"), cell),
        ])
    if comparison_by_key:
        control_mean = comparison_by_key.get(("Mens E-Mail", "No E-Mail", "treatment_vs_control"), {}).get("control_mean_per_person")
        means_rows.append([para("بدون ایمیل", cell), ltr_para(effect(control_mean), ltr_cell), para(outcome.get("unit", "به‌ازای هر فرد تخصیص‌یافته"), cell)])
    story.append(Table(means_rows, colWidths=[48 * mm, 48 * mm, 74 * mm], repeatRows=1, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))

    subgroup = result.get("subgroup_analysis") or {}
    subgroup_contrasts = subgroup.get("contrasts") or []
    if subgroup_contrasts:
        subgroup_heading = ParagraphStyle(
            "PGExperimentSubgroupHeading", parent=heading, keepWithNext=1,
        )
        subgroup_intro = ParagraphStyle(
            "PGExperimentSubgroupIntro", parent=small, keepWithNext=1,
        )
        story.append(para("نتیجه بر اساس سابقهٔ خرید پیشین", subgroup_heading))
        story.append(para(
            "مقایسهٔ هر نسخه با کنترل در دسته‌هایی که پیش از تخصیص ثبت شده‌اند. بازه‌ها برای همهٔ "
            "مقایسه‌های ازپیش‌تعریف‌شده با Bonferroni تعدیل شده‌اند؛ دستهٔ کم‌نمونه تفسیر نمی‌شود.", subgroup_intro,
        ))
        subgroup_rows = [[
            para("سابقهٔ خرید", header), para("نسخه", header), para("تعداد نسخه/کنترل", header),
            para("اثر هر نفر", header), para("بازهٔ هم‌زمان ۹۵٪", header), para("وضعیت", header),
        ]]
        subgroup_status = {
            "positive_evidence_vs_zero": "بازه بالاتر از صفر",
            "negative_evidence_vs_zero": "بازه پایین‌تر از صفر",
            "inconclusive_vs_zero": "بازه شامل صفر",
            "insufficient_sample": "نمونه ناکافی؛ بدون تفسیر",
        }
        for item in subgroup_contrasts:
            arm = arm_fa.get(item.get("treatment_arm"), "نامشخص")
            estimate = item.get("estimated_effect_per_person")
            lower = item.get("familywise_ci_lower_per_person")
            upper = item.get("familywise_ci_upper_per_person")
            interval = (
                f"{effect(lower)} - {effect(upper)}"
                if lower is not None and upper is not None else "ثبت نشده"
            )
            status = (
                subgroup_status.get(item.get("status"), "ثبت نشده")
                if item.get("interpretation_allowed") else "نمونه ناکافی؛ بدون تفسیر"
            )
            subgroup_rows.append([
                para(item.get("history_segment", "نامشخص"), cell),
                para(arm, cell),
                para(f"{fmt(item.get('treatment_n'), 0)} / {fmt(item.get('control_n'), 0)}", cell),
                ltr_para(effect(estimate), ltr_cell) if estimate is not None else para("—", cell),
                ltr_para(interval, ltr_cell),
                para(status, cell),
            ])
        story.append(Table(subgroup_rows, colWidths=[34 * mm, 30 * mm, 27 * mm, 25 * mm, 33 * mm, 21 * mm], repeatRows=1, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ])))
        heterogeneity_tests = subgroup.get("heterogeneity_tests") or []
        heterogeneity_intro = (
            "این جدول گروه برنده یا قانون هدف‌گیری نمی‌سازد؛ آزمون کلی تفاوت اثر در بخش بعد آمده است."
            if heterogeneity_tests
            else "این گزارش قدیمی است و آزمون کلی تفاوت اثر را ندارد؛ برای دریافت آن، تحلیل را دوباره اجرا کنید."
        )
        story.append(para(
            f"تعداد لازم برای تفسیر: دست‌کم {fmt(subgroup.get('minimum_arm_size_for_interpretation'), 0)} نفر در هر بازو. "
            f"{heterogeneity_intro}", small,
        ))
        if heterogeneity_tests:
            story.append(para("آزمون کلیِ تفاوت اثر میان دسته‌ها", ParagraphStyle(
                "PGExperimentHeterogeneityHeading", parent=heading, keepWithNext=1,
            )))
            heterogeneity_rows = [[
                para("نسخه در برابر کنترل", header), para("کمترین تعداد در سلول", header),
                para("p تعدیل‌شده", header), para("نتیجهٔ اکتشافی", header),
            ]]
            heterogeneity_status = {
                "evidence_of_heterogeneity": "نشانهٔ تفاوت اثر بین دسته‌ها",
                "no_clear_heterogeneity_evidence": "شواهد روشن پیدا نشد؛ برابری ثابت نیست",
                "insufficient_sample": "نمونه کمتر از حد تفسیر است",
                "not_estimable": "آزمون قابل محاسبه نیست",
                "numerical_error": "خطای عددی؛ نتیجه قابل تفسیر نیست",
            }
            for item in heterogeneity_tests:
                p_adjusted = item.get("familywise_adjusted_p_value")
                heterogeneity_rows.append([
                    para(arm_fa.get(item.get("treatment_arm"), "نامشخص"), cell),
                    para(fmt(item.get("minimum_cell_size"), 0), cell),
                    ltr_para(fmt(p_adjusted, 4), ltr_cell) if p_adjusted is not None else para("—", cell),
                    para(heterogeneity_status.get(item.get("status"), "ثبت نشده"), cell),
                ])
            story.append(Table(heterogeneity_rows, colWidths=[43 * mm, 35 * mm, 29 * mm, 58 * mm], repeatRows=1, style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ])))
            story.append(para(
                "روش برنامه‌ریزی‌شده: Cochran Q با تقریب کای‌دو و تصحیح Bonferroni برای دو آزمون نسخه؛ "
                f"تفسیر فقط وقتی انجام می‌شود که در هر دسته و هر بازو دست‌کم {fmt(subgroup.get('minimum_arm_size_for_interpretation'), 0)} نفر باشند. "
                "این آزمون اکتشافی است؛ "
                "p تعدیل‌شدهٔ بالا، برابری اثرها را ثابت نمی‌کند و نتیجه مجوز هدف‌گیری یا اجرا نیست.", small,
            ))

    if assumptions:
        story.append(para("محاسبهٔ مالیِ مشروط", heading))
        margin = assumptions.get("common_contribution_margin")
        story.append(para(
            f"این سناریو با حاشیهٔ مشارکت مشترک {fmt(float(margin or 0) * 100, 1)}٪ محاسبه شده است. "
            "اعداد زیر از منبع عمومی استخراج نشده‌اند؛ کاربر آن‌ها را وارد کرده است.", body,
        ))
        financial_rows = [[
            para("مقایسه", header), para("اختلاف هزینه / ۱۰۰۰ نفر", header),
            para("مشارکت افزودهٔ مرکزی / ۱۰۰۰ نفر", header), para("بازهٔ مشروط", header),
        ]]
        for item in result.get("comparisons", []):
            details = item.get("revenue_details") or {}
            economics = details.get("conditional_economics") or {}
            if not economics:
                continue
            arm = arm_fa.get(item.get("treatment_arm"), item.get("treatment_arm", "نامشخص"))
            comp = arm_fa.get(item.get("control_arm"), item.get("control_arm", "نامشخص"))
            contribution = economics.get("contribution_per_1000") or {}
            financial_rows.append([
                para(f"{arm} در برابر {comp}", cell),
                ltr_para(usd(economics.get("incremental_campaign_cost_per_1000")), ltr_cell),
                ltr_para(usd(contribution.get("point")), ltr_cell),
                ltr_para(f"{usd(contribution.get('lower'))} - {usd(contribution.get('upper'))}", ltr_cell),
            ])
        if len(financial_rows) > 1:
            story.append(Table(financial_rows, colWidths=[51 * mm, 34 * mm, 42 * mm, 43 * mm], repeatRows=1, style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), INK), ("BACKGROUND", (0, 1), (-1, -1), PALE),
                ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ])))
        story.append(para("منابع ورودی‌های مالی و محدودیت محاسبه", heading))
        source_lines = [
            ("منبع حاشیه", assumptions.get("margin_source")),
            ("منبع هزینهٔ نسخهٔ مردانه", assumptions.get("mens_cost_source")),
            ("منبع هزینهٔ نسخهٔ زنانه", assumptions.get("womens_cost_source")),
        ]
        story.append(Spacer(1, 2 * mm))
        for label, reference in source_lines:
            if reference:
                story.append(para(f"{label}: {reference}", small))
        story.append(para(
            "منبع‌ها توسط کاربر ثبت شده و مستقلاً راستی‌آزمایی نشده‌اند. بازه فقط عدم‌قطعیت درآمد را منتقل می‌کند؛ "
            "عدم‌قطعیت حاشیه یا هزینه را شامل نمی‌شود. این عدد مشارکت محاسباتی است، نه سود خالص.", small,
        ))
    else:
        story.append(para("هزینه و حاشیهٔ مشارکت وارد نشده", heading))
        story.append(para(
            "این فایل فقط درآمد ناخالص را می‌سنجد. بدون حاشیهٔ مشارکت و هزینهٔ واقعی کمپین، "
            "سود یا مشارکت خالص محاسبه نمی‌شود.", body,
        ))

    bootstrap = uncertainty.get("bootstrap") or {}
    if bootstrap:
        bootstrap_story: list[Any] = [
            para("بررسی پایداری نتیجه با بازنمونه‌گیری", heading),
            para(
            f"از هر گروه جداگانه {fmt(bootstrap.get('repetitions'), 0)} بار نمونهٔ هم‌اندازه با جایگذاری ساخته شد. "
            "این روش روی همان دادهٔ Welch اجرا شده و شاهد مستقل نیست؛ فقط حساسیت به روش محاسبه را بررسی می‌کند؛ "
            "جایگزین روش اصلی یا آستانهٔ تصمیم نیست.", body,
            ),
        ]
        bootstrap_rows = [[
            para("مقایسه", header), para("بازهٔ bootstrap خانوادگی ۹۵٪", header),
            para("سازگاری با Welch", header),
        ]]
        stability_labels = {
            "consistent": "هم‌سو",
            "sensitive_to_method": "حساس به روش",
            "insufficient_sample": "نمونه ناکافی",
        }
        for item in result.get("comparisons", []):
            first = arm_fa.get(item.get("treatment_arm"), "نامشخص")
            second = arm_fa.get(item.get("control_arm"), "نامشخص")
            bootstrap_rows.append([
                para(f"{first} در برابر {second}", cell),
                ltr_para(
                    f"{effect(item.get('bootstrap_ci_lower_per_person'))} - "
                    f"{effect(item.get('bootstrap_ci_upper_per_person'))}", ltr_cell,
                ),
                para(stability_labels.get(item.get("bootstrap_stability_status"), "ثبت نشده"), cell),
            ])
        bootstrap_story.append(Table(bootstrap_rows, colWidths=[63 * mm, 65 * mm, 42 * mm], repeatRows=1, style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK), ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])))
        bootstrap_story.append(para(
            f"روش: {bootstrap.get('method', 'ثبت نشده')}؛ بازنمونه‌گیری درون هر گروه، "
            f"تصحیح Bonferroni برای {fmt(uncertainty.get('contrast_count'), 0)} مقایسه، "
            f"بذر ثابت {fmt(bootstrap.get('seed'), 0)}. بازه‌ها تقریبی‌اند و به فرض استقلال افراد در هر گروه تکیه دارند.", small,
        ))
        story.append(KeepTogether(bootstrap_story))

    story.append(para("روش و مرز تفسیر", heading))
    story.append(para(
        f"واحد تخصیص: مشتری. نتیجه بر اساس گروه تخصیص‌یافته (ITT) است. بازه با روش "
        f"{uncertainty.get('method', 'ثبت نشده')} ساخته شده و برای {fmt(uncertainty.get('contrast_count'), 0)} "
        "مقایسه تصحیح چندگانه اعمال شده است. افراد در هر گروه باید مستقل باشند و توصیف ناشر دربارهٔ تصادفی‌سازی را می‌پذیریم.", body,
    ))
    for limitation in result.get("interpretation", []):
        if subgroup_contrasts and "does not establish subgroup differences" in limitation:
            continue
        story.append(para(f"- {limitation}", small))
    story.append(para(f"SHA-256 فایل: {source.get('sha256', 'ثبت نشده')}", small))
    story.append(para(f"وضعیت مجوز: {source.get('license_status', 'ثبت نشده')}", small))
    story.append(Paragraph(
        escape(str(source.get("dataset_page", "ثبت نشده"))),
        ParagraphStyle("PGExperimentSourceURL", parent=small, alignment=0, fontName="Helvetica", wordWrap="CJK"),
    ))
    story.append(Spacer(1, 3 * mm))
    story.append(para(
        "جمع‌بندی برای تصمیم‌گیر: نتیجهٔ آزمایش می‌تواند از افزایش درآمد ناخالص در مقایسه با کنترل پشتیبانی کند؛ "
        "این به‌تنهایی نشان نمی‌دهد کمپین سودآور است یا باید تکرار شود. برای تصمیم واقعی، هزینه‌ها، حاشیهٔ واقعی، "
        "تناسب با محصول و بازار، و بازبینی مسئول کسب‌وکار لازم است.", emphasis,
    ))

    def footer(canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
        canvas.setFont("PromoGuardVazir", 7)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 18 * mm, 8 * mm, _rtl(f"شناسه گزارش: {report.get('report_id', 'ثبت نشده')}"))
        canvas.drawString(18 * mm, 8 * mm, f"{canvas.getPageNumber()}")
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
