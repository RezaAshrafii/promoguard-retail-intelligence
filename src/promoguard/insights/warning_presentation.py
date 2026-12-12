"""Shared manager-facing warning copy for web, Streamlit, and PDF adapters."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from promoguard.insights.promotion_audit import AuditPolicy, AuditWarning, WarningSeverity


class WarningPresentation(BaseModel):
    """A warning rendered consistently without changing its analytical severity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    severity: WarningSeverity
    severity_label: str
    title: str
    explanation: str
    next_action: str


_COPY: dict[str, tuple[str, str, str]] = {
    "OBSERVATIONAL_ONLY": (
        "مقایسه مشاهده‌ای است",
        "اختلاف فروش به‌تنهایی اثر خود پروموشن را از فصل، قیمت یا رویدادهای هم‌زمان جدا نمی‌کند.",
        "برای سنجش اثر، یک گروه مقایسه یا آزمون کنترل‌شده طراحی کنید.",
    ),
    "ECONOMIC_IMPACT_UNAVAILABLE": (
        "سود خالص قابل محاسبه نیست",
        "هزینه تخفیف، هزینه کالا و حاشیه سود کامل در این تحلیل موجود نیست.",
        "پیش از تصمیم مالی، هزینه و حاشیه سود تأییدشده را وارد کنید.",
    ),
    "STOCKOUT_UNOBSERVABLE": (
        "وضعیت موجودی روشن نیست",
        "" ,
        "وضعیت موجودی هفته‌های کمپین را بررسی کنید؛ در نبود ثبت موجودی، این محدودیت باقی می‌ماند.",
    ),
    "STOCKOUT_RISK": (
        "موجودی در دوره کمپین به صفر رسیده",
        "فروش ثبت‌شده ممکن است به‌دلیل تمام‌شدن کالا کمتر از تقاضا باشد.",
        "تأمین و موجودی همان هفته‌ها را بررسی کنید؛ این فروش را سقف قطعی تقاضا ندانید.",
    ),
    "SHORT_HISTORY": (
        "سابقه فروش برای این بررسی کوتاه است",
        "تعداد هفته‌های بدون پروموشن از حداقل تعیین‌شده در سیاست کمتر است.",
        "دوره‌های بیشتری از فروش عادی همین کالا و فروشگاه فراهم کنید.",
    ),
    "INCOMPLETE_PRE_WINDOW": (
        "داده دوره پیش از کمپین کامل نیست",
        "همه هفته‌های موردنیاز پیش از شروع کمپین در فایل وجود ندارد.",
        "هفته‌های مفقود را از منبع فروش بررسی کنید؛ آن‌ها را فروش صفر فرض نکنید.",
    ),
    "INCOMPLETE_POST_WINDOW": (
        "داده دوره پس از کمپین کامل نیست",
        "برای بررسی افت یا بازیابی فروش، همه هفته‌های بعد از کمپین ثبت نشده‌اند.",
        "پس از تکمیل پنجره پس از کمپین، گزارش را دوباره اجرا کنید.",
    ),
    "POST_WINDOW_CONTAMINATED": (
        "پروموشن دیگری در دوره پس از کمپین اجرا شده",
        "اثر پروموشن دیگری از تغییر فروش پس از کمپین منتخب جدا نیست.",
        "رویدادها را جداگانه بررسی کنید یا دوره‌ای بدون پروموشن را انتخاب کنید.",
    ),
    "FORWARD_BUY_RISK": (
        "افت فروش پس از کمپین دیده شده",
        "میانگین فروش پس از رویداد از حد سیاست نسبت به دوره پیش پایین‌تر است؛ این الگو به‌تنهایی جابه‌جایی خرید را ثابت نمی‌کند.",
        "افت را با موجودی، قیمت و رویدادهای هم‌زمان بررسی کنید؛ فعلاً فروش افزایشی قطعی تلقی نکنید.",
    ),
    "SEVERE_SHIFT": (
        "سطح فروش پیش از کمپین با سابقه دورتر تفاوت زیادی دارد",
        "خط مبنا ممکن است نماینده شرایط نزدیک به کمپین نباشد.",
        "تغییر قیمت، فصل، توزیع و رویدادهای پیش از کمپین را بررسی کنید.",
    ),
    "CANNIBALIZATION_CANDIDATE": (
        "افت هم‌زمان در کالای هم‌دسته دیده شده",
        "این هم‌زمانی نشانه‌ای برای بررسی جابه‌جایی بین کالاهاست و رابطه علّی را اثبات نمی‌کند.",
        "فروش اقلام مشابه و سبد کل دسته را بررسی کنید؛ اثر افزایشی را قطعی ندانید.",
    ),
    "CANNIBALIZATION_UNAVAILABLE": (
        "جابه‌جایی بین کالاها در این اجرا سنجیده نشد",
        "دسته‌بندی یا همسایه‌های واجد شرایط برای مقایسه در داده موجود نیستند.",
        "در صورت نیاز، شناسه دسته و فروش هفتگی سایر کالاهای همان فروشگاه را اضافه کنید.",
    ),
}

_SEVERITY_LABEL = {
    WarningSeverity.BLOCKING: "مسدودکننده",
    WarningSeverity.WARNING: "هشدار",
    WarningSeverity.INFO: "اطلاع",
}
_SEVERITY_ORDER = {
    WarningSeverity.BLOCKING: 0,
    WarningSeverity.WARNING: 1,
    WarningSeverity.INFO: 2,
}


def build_warning_presentations(
    warnings: list[AuditWarning] | list[dict[str, Any]],
    *,
    inventory_column_present: bool | None = None,
    policy: AuditPolicy | dict[str, Any] | None = None,
) -> list[WarningPresentation]:
    """Translate and sort warnings once; unknown codes remain visible with source severity."""
    records: list[WarningPresentation] = []
    for raw in warnings:
        warning = raw if isinstance(raw, AuditWarning) else AuditWarning.model_validate(raw)
        copy = _COPY.get(warning.code)
        if copy is None:
            title = f"هشدار ثبت‌شده: {warning.code}"
            explanation = warning.message or "برای این هشدار توضیح ثبت نشده است."
            action = "جزئیات منبع و شرایط اجرای کمپین را با مسئول داده بررسی کنید."
        else:
            title, explanation, action = copy
            policy_values = policy.model_dump() if isinstance(policy, AuditPolicy) else policy or {}
            if warning.code == "OBSERVATIONAL_ONLY":
                explanation = (
                    "اختلاف فروش به‌تنهایی اثر علّی خود پروموشن را از فصل، قیمت یا رویدادهای هم‌زمان جدا نمی‌کند."
                )
            elif warning.code == "INCOMPLETE_POST_WINDOW":
                weeks = policy_values.get("post_window_weeks")
                if weeks:
                    duration = "چهار" if weeks == 4 else str(weeks)
                    explanation = f"برای بررسی افت یا بازیابی فروش، {duration} هفتهٔ دقیق پس از کمپین باید ثبت شده باشد."
            elif warning.code == "INCOMPLETE_PRE_WINDOW":
                weeks = policy_values.get("pre_window_weeks")
                if weeks:
                    explanation = f"پنجرهٔ پیش از کمپین باید {weeks} هفتهٔ کامل داشته باشد."
            if warning.code == "STOCKOUT_UNOBSERVABLE":
                if inventory_column_present is False:
                    explanation = "ستون موجودی در فایل وجود ندارد؛ اثر اتمام موجودی را نمی‌توان بررسی کرد."
                elif inventory_column_present is True:
                    explanation = "ستون موجودی وجود دارد، اما مقدار بعضی هفته‌های کمپین خالی است."
                else:
                    explanation = "ستون موجودی وجود ندارد یا مقادیر بعضی هفته‌های کمپین خالی است."
        records.append(WarningPresentation(
            code=warning.code,
            severity=warning.severity,
            severity_label=_SEVERITY_LABEL[warning.severity],
            title=title,
            explanation=explanation,
            next_action=action,
        ))
    return sorted(records, key=lambda item: (_SEVERITY_ORDER[item.severity], item.code))
