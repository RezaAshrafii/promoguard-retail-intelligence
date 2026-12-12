"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { BrandLogo } from "../components/BrandLogo";
import { directionText, experimentNarrative, goalText, reportFormValues } from "../report-view.mjs";

type Outcome = "spend" | "conversion" | "visit";
type RevenueDetails = {
  treatment: { buyers: number; spend_per_buyer: number | null; top_one_percent_customer_revenue_share: number | null };
  control: { buyers: number; spend_per_buyer: number | null; top_one_percent_customer_revenue_share: number | null };
  additional_buyers_per_1000_assigned: number;
  decomposition: { purchase_rate_component_per_customer: number; buyer_spend_component_per_customer: number } | null;
  break_even_scenarios: { assumed_common_contribution_margin: number; maximum_incremental_cost_per_1000: number; lower_bound_cost_per_1000: number; upper_bound_cost_per_1000: number }[];
  conditional_economics: {
    currency: string;
    common_contribution_margin: number;
    incremental_campaign_cost_per_1000: number;
    contribution_per_1000: { point: number; lower: number; upper: number };
    assumption_sources: { margin: string; treatment_campaign_cost: string; control_campaign_cost: string };
    source_verification: string;
    limitation: string;
  } | null;
};
type Comparison = {
  revenue_details?: RevenueDetails | null;
  treatment_arm: string;
  control_arm: string;
  contrast_type: "treatment_vs_control" | "treatment_vs_treatment";
  treatment_n: number;
  control_n: number;
  treatment_mean_per_person: number;
  control_mean_per_person: number;
  incremental_effect_per_person: number;
  incremental_effect_per_1000_people: number;
  standard_error_per_person: number;
  familywise_ci_lower_per_person: number;
  familywise_ci_upper_per_person: number;
  bootstrap_ci_lower_per_person?: number;
  bootstrap_ci_upper_per_person?: number;
  bootstrap_standard_error_per_person?: number;
  bootstrap_direction_status?: string;
  bootstrap_business_goal_status?: string;
  bootstrap_stability_status?: string;
  statistical_direction_status: string;
  business_goal_status: string;
  decision_explanation: string;
  descriptive_outcomes: Record<string, { treatment_mean: number; control_mean: number; difference: number }>;
};
type SubgroupContrast = {
  history_segment: string;
  treatment_arm: string;
  control_arm: string;
  treatment_n: number;
  control_n: number;
  estimated_effect_per_person: number | null;
  familywise_ci_lower_per_person: number | null;
  familywise_ci_upper_per_person: number | null;
  status: string;
  interpretation_allowed: boolean;
};
type HeterogeneityTest = {
  treatment_arm: string;
  control_arm: string;
  method: string;
  strata_count: number;
  degrees_of_freedom: number;
  minimum_cell_size: number | null;
  minimum_cell_size_for_interpretation: number;
  interpretation_allowed: boolean;
  statistic: number | null;
  p_value: number | null;
  familywise_adjusted_p_value: number | null;
  familywise_test_count: number;
  status: string;
  reason_code: string | null;
};
type ExperimentSummary = {
  benchmark: string;
  source: { dataset_page: string; filename: string; sha256: string; license_status: string };
  design: { sample_rows: number; arm_counts: Record<string, number>; outcome_window: string };
  primary_outcome: {
    name: Outcome;
    unit: string;
    minimum_effect_per_person: number | null;
    business_goal_configured: boolean;
    business_goal_note: string;
  };
  uncertainty: {
    method: string;
    critical_value: number;
    familywise_confidence_level: number;
    contrast_count: number;
    bootstrap?: { method: string; repetitions: number; seed: number; familywise_confidence_level: number; role: string };
  };
  quality: { valid: boolean; rows: number; duplicate_full_rows_retained: number };
  comparisons: Comparison[];
  subgroup_analysis?: {
    attribute: string;
    label: string;
    pre_treatment: boolean;
    outcome: Outcome;
    contrast_count: number;
    multiplicity_method: string;
    minimum_arm_size_for_interpretation: number;
    contrasts: SubgroupContrast[];
    heterogeneity_tests?: HeterogeneityTest[];
    limitations: string[];
  };
  interpretation: string[];
};
type ReportJob = {
  analysis_type?: string | null;
  configuration?: Parameters<typeof reportFormValues>[0]["configuration"];
  report_id: string;
  status: string;
  progress: number;
  error?: string | null;
  result?: ExperimentSummary | null;
  cache_hit?: boolean | null;
};

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";
const number = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2 });
const pValue = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 4 });
const money = (value: number) => `$${number.format(value)}`;

async function apiJson(path: string, options?: RequestInit) {
  const response = await fetch(`${API_BASE}${path}`, options);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "درخواست ارزیابی کامل نشد.");
  }
  return payload;
}

function outcomeLabel(outcome: Outcome) {
  if (outcome === "spend") return "درآمد ناخالص";
  if (outcome === "conversion") return "نرخ خرید";
  return "نرخ بازدید";
}

function historySegmentLabel(value: string) {
  const labels: Record<string, string> = {
    "1) $0 - $100": "۰ تا ۱۰۰ دلار",
    "2) $100 - $200": "۱۰۰ تا ۲۰۰ دلار",
    "3) $200 - $350": "۲۰۰ تا ۳۵۰ دلار",
    "4) $350 - $500": "۳۵۰ تا ۵۰۰ دلار",
    "5) $500 - $750": "۵۰۰ تا ۷۵۰ دلار",
    "6) $750 - $1,000": "۷۵۰ تا ۱٬۰۰۰ دلار",
    "7) $1,000 +": "بیش از ۱٬۰۰۰ دلار",
  };
  return labels[value] ?? value;
}

function subgroupStatusText(status: string, allowed: boolean) {
  if (!allowed || status === "insufficient_sample") return "نمونهٔ کم؛ بدون تفسیر";
  if (status === "positive_evidence_vs_zero") return "بازه بالاتر از صفر";
  if (status === "negative_evidence_vs_zero") return "بازه پایین‌تر از صفر";
  return "بازه شامل صفر است";
}

function heterogeneityStatusText(status: string) {
  if (status === "evidence_of_heterogeneity") return "نشانهٔ آماری تفاوت اثر بین دسته‌ها";
  if (status === "no_clear_heterogeneity_evidence") return "شواهد روشنی از تفاوت اثر پیدا نشد";
  if (status === "insufficient_sample") return "نمونه برای تفسیر این آزمون کافی نیست";
  if (status === "numerical_error") return "محاسبهٔ عددی پایدار نبود؛ نتیجه تفسیر نمی‌شود";
  return "آزمون قابل محاسبه نیست";
}

function isHeterogeneityTest(value: unknown): value is HeterogeneityTest {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<HeterogeneityTest>;
  const statuses = new Set([
    "evidence_of_heterogeneity", "no_clear_heterogeneity_evidence", "insufficient_sample",
    "not_estimable", "numerical_error",
  ]);
  return typeof item.treatment_arm === "string"
    && ["Mens E-Mail", "Womens E-Mail"].includes(item.treatment_arm)
    && typeof item.control_arm === "string"
    && item.control_arm === "No E-Mail"
    && typeof item.status === "string"
    && statuses.has(item.status)
    && typeof item.interpretation_allowed === "boolean"
    && item.minimum_cell_size_for_interpretation === 1_000
    && (item.minimum_cell_size === null || (typeof item.minimum_cell_size === "number" && Number.isInteger(item.minimum_cell_size) && item.minimum_cell_size >= 0))
    && (item.familywise_adjusted_p_value === null || (typeof item.familywise_adjusted_p_value === "number" && Number.isFinite(item.familywise_adjusted_p_value) && item.familywise_adjusted_p_value >= 0 && item.familywise_adjusted_p_value <= 1));
}

function treatmentLabel(arm: string) {
  return arm === "Mens E-Mail" ? "ایمیل مردانه" : "ایمیل زنانه";
}

function statusText(comparison: Comparison, configuredGoal: boolean, outcome: Outcome) {
  return configuredGoal && comparison.contrast_type === "treatment_vs_control"
    ? goalText(comparison, true) : directionText(comparison, outcome);
}

function displayEffect(value: number, outcome: Outcome) {
  if (outcome === "spend") return money(value);
  return `${number.format(value * 100)} واحد درصد`;
}

export default function ExperimentsPage() {
  const [outcome, setOutcome] = useState<Outcome>("spend");
  const [threshold, setThreshold] = useState("");
  const [marginPercent, setMarginPercent] = useState("");
  const [marginSource, setMarginSource] = useState("");
  const [mensCost, setMensCost] = useState("");
  const [mensCostSource, setMensCostSource] = useState("");
  const [womensCost, setWomensCost] = useState("");
  const [womensCostSource, setWomensCostSource] = useState("");
  const [job, setJob] = useState<ReportJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestVersion = useRef(0);

  function restoreForm(report: ReportJob) {
    const values = reportFormValues(report);
    setOutcome(values.outcome); setThreshold(values.threshold);
    setMarginPercent(values.marginPercent); setMarginSource(values.marginSource);
    setMensCost(values.mensCost); setMensCostSource(values.mensCostSource);
    setWomensCost(values.womensCost); setWomensCostSource(values.womensCostSource);
  }

  async function poll(reportId: string, version: number) {
    setBusy(true);
    for (let attempt = 0; attempt < 180; attempt += 1) {
      const next: ReportJob = await apiJson(`/v1/reports/${reportId}`);
      if (requestVersion.current !== version) return;
      if (next.analysis_type && next.analysis_type !== "randomized_experiment") throw new Error("این شناسه متعلق به گزارش آزمایش نیست؛ از تاریخچهٔ گزارش‌ها باز کنید.");
      if (next.result && next.result.benchmark !== "hillstrom-email-analytics-2008") throw new Error("ساختار گزارش با این صفحه سازگار نیست.");
      setJob(next);
      restoreForm(next);
      if (next.status === "ready" || next.status === "failed") {
        if (next.status === "failed") throw new Error(next.error ?? "تحلیل آزمایش کامل نشد.");
        setBusy(false);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 1_000));
    }
    throw new Error("گزارش هنوز در حال اجراست؛ با «بررسی وضعیت» دوباره پیگیری کن.");
  }

  async function openReport(reportId: string, retry = false) {
    const version = ++requestVersion.current;
    setError(null);
    try {
      if (retry) {
        setBusy(true);
        const created: ReportJob = await apiJson(`/v1/reports/${reportId}/retry`, { method: "POST" });
        if (requestVersion.current !== version) return;
        reportId = created.report_id;
        const url = new URL(window.location.href);
        url.searchParams.set("report", reportId);
        window.history.replaceState(null, "", url);
      }
      await poll(reportId, version);
    } catch (caught) {
      if (requestVersion.current !== version) return;
      setBusy(false);
      setError(caught instanceof Error ? caught.message : "گزارش دریافت نشد.");
    }
  }

  async function runAnalysis() {
    const parsedThreshold = threshold.trim() === "" ? null : Number(threshold);
    if (parsedThreshold !== null && !Number.isFinite(parsedThreshold)) {
      setError("حداقل اثر را به‌صورت عدد وارد کن.");
      return;
    }
    const financialValues = [marginPercent, marginSource, mensCost, mensCostSource, womensCost, womensCostSource];
    const hasFinancialInputs = financialValues.some((value) => value.trim() !== "");
    let financialAssumptions: Record<string, number | string> | null = null;
    if (hasFinancialInputs) {
      if (outcome !== "spend") {
        setError("محاسبهٔ مالی فعلاً فقط با معیار درآمد ناخالص انجام می‌شود؛ پیامد اصلی را روی درآمد بگذار.");
        return;
      }
      const margin = Number(marginPercent);
      const mensCostValue = Number(mensCost);
      const womensCostValue = Number(womensCost);
      if (!marginPercent.trim() || !Number.isFinite(margin) || margin < 0 || margin > 100) {
        setError("حاشیهٔ مشارکت را بین صفر تا صد درصد وارد کن.");
        return;
      }
      if (!mensCost.trim() || !Number.isFinite(mensCostValue) || mensCostValue < 0 || !womensCost.trim() || !Number.isFinite(womensCostValue) || womensCostValue < 0) {
        setError("هزینهٔ هر دو نسخه را به دلار و به‌ازای هزار نفر، با عدد صفر یا بیشتر وارد کن.");
        return;
      }
      if (![marginSource, mensCostSource, womensCostSource].every((source) => source.trim())) {
        setError("برای حاشیه و هزینهٔ هر دو نسخه، منبع یا توضیح ثبت کن.");
        return;
      }
      financialAssumptions = {
        common_contribution_margin: margin / 100,
        margin_source: marginSource.trim(),
        mens_campaign_cost_per_1000: mensCostValue,
        mens_cost_source: mensCostSource.trim(),
        womens_campaign_cost_per_1000: womensCostValue,
        womens_cost_source: womensCostSource.trim(),
        currency: "USD",
      };
    }
    setBusy(true);
    setError(null);
    setJob(null);
    const version = ++requestVersion.current;
    try {
      const created: ReportJob = await apiJson("/v1/experiments/hillstrom/reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ primary_outcome: outcome, minimum_effect_per_person: parsedThreshold, financial_assumptions: financialAssumptions }),
      });
      if (requestVersion.current !== version) return;
      setJob(created);
      const url = new URL(window.location.href);
      url.searchParams.set("report", created.report_id);
      window.history.replaceState(null, "", url);
      await poll(created.report_id, version);
    } catch (caught) {
      if (requestVersion.current !== version) return;
      setBusy(false);
      setError(caught instanceof Error ? caught.message : "تحلیل آزمایش شروع نشد.");
    }
  }

  useEffect(() => {
    const reportId = new URLSearchParams(window.location.search).get("report");
    if (reportId) void openReport(reportId);
    return () => { requestVersion.current += 1; };
    // A report ID in the URL is the only automatic request on this page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const summary = job?.result ?? null;
  const rawHeterogeneityTests: unknown = summary?.subgroup_analysis?.heterogeneity_tests;
  const heterogeneityTests = Array.isArray(rawHeterogeneityTests)
    ? rawHeterogeneityTests.filter(isHeterogeneityTest)
    : [];
  const malformedHeterogeneityTests = rawHeterogeneityTests !== undefined
    && (!Array.isArray(rawHeterogeneityTests) || rawHeterogeneityTests.length !== 2 || heterogeneityTests.length !== rawHeterogeneityTests.length);
  const primary = summary?.comparisons.filter((item) => item.contrast_type === "treatment_vs_control") ?? [];
  const mensVsControl = summary?.comparisons.find((item) => item.treatment_arm === "Mens E-Mail" && item.control_arm === "No E-Mail");
  const womensVsControl = summary?.comparisons.find((item) => item.treatment_arm === "Womens E-Mail" && item.control_arm === "No E-Mail");
  const referenceControlMean = mensVsControl?.control_mean_per_person ?? womensVsControl?.control_mean_per_person ?? null;
  const spends = [
    { label: "بدون ایمیل", value: referenceControlMean },
    { label: "ایمیل مردانه", value: mensVsControl?.treatment_mean_per_person ?? null },
    { label: "ایمیل زنانه", value: womensVsControl?.treatment_mean_per_person ?? null },
  ];
  const maxSpend = Math.max(...spends.map((item) => item.value ?? 0), 0.01);
  const bothTreatmentsPositive = primary.length === 2 && primary.every((item) => item.statistical_direction_status === "positive_evidence_vs_zero");
  const bothTreatmentsNegative = primary.length === 2 && primary.every((item) => item.statistical_direction_status === "negative_evidence_vs_zero");

  return (
    <main className="shell">
      <aside className="sidebar">
        <div className="brand"><BrandLogo size={44} /></div>
        <nav aria-label="مسیرهای اصلی">
          <Link className="nav-item" href="/">⌂ <span>نمای کلی</span></Link>
          <Link className="nav-item" href="/?section=readiness">▣ <span>آمادگی داده</span></Link>
          <Link className="nav-item" href="/?section=promotion">▥ <span>ممیزی پروموشن</span></Link>
          <Link className="nav-item active" href="/experiments">◉ <span>ارزیابی با گروه کنترل</span></Link>
          <Link className="nav-item" href="/optimization">↗ <span>بررسی سناریوها</span></Link>
        </nav>
        <div className="sidebar-footer"><small>آزمایش تصادفی عمومی · تحلیل محلی</small></div>
      </aside>

      <section className="content">
        <header className="topbar"><div className="top-actions">
          <button className="secondary" disabled={busy} onClick={() => job?.report_id && void openReport(job.report_id)}>بررسی وضعیت</button>
          {summary && job?.status === "ready" && <a className="secondary experiment-pdf-link" href={`${API_BASE}/v1/reports/${job.report_id}/pdf`} target="_blank" rel="noreferrer">دریافت گزارش PDF</a>}
          <button className="primary" disabled={busy} onClick={() => void runAnalysis()}>{busy ? "در حال تحلیل…" : "اجرای ارزیابی کمپین"}</button>
        </div></header>

        <div className="page-heading"><div>
          <p className="eyebrow">CAMPAIGN EXPERIMENT EVALUATION</p>
          <h1>آیا کمپین {outcomeLabel(summary?.primary_outcome.name ?? outcome)} را افزایش داد؟</h1>
          <p className="subtitle">مقایسهٔ دو نسخهٔ ایمیل با گروه تصادفیِ بدون ایمیل، بر پایهٔ خرید ثبت‌شده در دو هفته</p>
        </div><span className="large-status ready">دادهٔ آزمایشی واقعی{summary ? ` · ${number.format(summary.design.sample_rows)} نفر` : ""}</span></div>

        <div className="notice"><span className="notice-icon">i</span><div>
          <strong>این صفحه یک آزمایش بازاریابی عمومی را تحلیل می‌کند</strong>
          <p>فایل عمومی هزینه و حاشیهٔ مشارکت ندارد. می‌توانی فرض‌های مالی را جدا وارد کنی تا مشارکت مشروط محاسبه شود. نتیجه نمایندهٔ تخفیف فروشگاهی یا بازار ایران نیست.</p>
        </div><a className="link-button" href="https://blog.minethatdata.com/2008/03/minethatdata-e-mail-analytics-and-data.html" target="_blank" rel="noreferrer">منبع داده ↗</a></div>

        <section className="panel experiment-controls">
          <div><h2>معیار قضاوت را مشخص کن</h2><p>بدون هدف تجاری، فقط جهت تغییر پیامد انتخاب‌شده بررسی می‌شود. اجرای دوباره، گزارش تازه‌ای با تنظیمات این فرم می‌سازد.</p></div>
          <label>پیامد اصلی
            <select value={outcome} onChange={(event) => setOutcome(event.target.value as Outcome)} disabled={busy}>
              <option value="spend">درآمد ناخالص در دو هفته</option>
              <option value="conversion">احتمال خرید</option>
              <option value="visit">احتمال بازدید</option>
            </select>
          </label>
          <label>حداقل افزایش موردنیاز به‌ازای هر نفر <span>{outcome === "spend" ? "دلار" : "درصد به‌صورت اعشاری؛ نمونه ۰٫۰۱ یعنی یک واحد درصد"}</span>
            <input type="number" inputMode="decimal" step={outcome === "spend" ? "0.01" : "0.001"} value={threshold} onChange={(event) => setThreshold(event.target.value)} placeholder="خالی بماند تا فقط جهت آماری بررسی شود" disabled={busy} />
          </label>
          <small>آستانه را مدیر کسب‌وکار تعیین می‌کند. اگر هدف، سود است باید هزینهٔ ارسال، تخفیف و حاشیهٔ سود هم وارد شود؛ این benchmark آن‌ها را ندارد.</small>
          <details className="financial-assumption-inputs">
            <summary>افزودن هزینه و حاشیهٔ مشارکت برای گزارش مشروط</summary>
            <p>همهٔ اعداد به دلارند؛ هزینه برای هر نسخه به‌ازای هزار نفر تخصیص‌یافته است. برای گروه کنترلِ بدون ایمیل، هزینه صفر در نظر گرفته می‌شود. مرجع را خودت وارد می‌کنی؛ سامانه صحت سند را راستی‌آزمایی نمی‌کند.</p>
            <label>حاشیهٔ مشارکت مشترک، درصد<input type="number" min="0" max="100" step="0.1" value={marginPercent} onChange={(event) => setMarginPercent(event.target.value)} placeholder="مثلاً ۳۰" disabled={busy} /></label>
            <label>منبع یا توضیح حاشیه<input value={marginSource} onChange={(event) => setMarginSource(event.target.value)} placeholder="مثلاً گزارش مالی و تاریخ آن" disabled={busy} /></label>
            <label>هزینهٔ نسخهٔ محصولات مردانه، به‌ازای هزار نفر<input type="number" min="0" step="0.01" value={mensCost} onChange={(event) => setMensCost(event.target.value)} placeholder="هزینهٔ افزودهٔ کمپین" disabled={busy} /></label>
            <label>منبع یا توضیح هزینهٔ نسخهٔ مردانه<input value={mensCostSource} onChange={(event) => setMensCostSource(event.target.value)} placeholder="مثلاً تعرفهٔ ارسال یا فاکتور" disabled={busy} /></label>
            <label>هزینهٔ نسخهٔ محصولات زنانه، به‌ازای هزار نفر<input type="number" min="0" step="0.01" value={womensCost} onChange={(event) => setWomensCost(event.target.value)} placeholder="هزینهٔ افزودهٔ کمپین" disabled={busy} /></label>
            <label>منبع یا توضیح هزینهٔ نسخهٔ زنانه<input value={womensCostSource} onChange={(event) => setWomensCostSource(event.target.value)} placeholder="مثلاً تعرفهٔ ارسال یا فاکتور" disabled={busy} /></label>
            <small>این ورودی‌ها از benchmark عمومی Hillstrom نیستند. چون بر اساس این فایل هزینهٔ واقعی قابل‌تأیید نداریم، هر عدد واردشده فقط یک فرض یا مرجع ثبت‌شدهٔ کاربر است. خروجی مشارکت مشروط است، نه سود خالص.</small>
          </details>
        </section>

        {busy && <section className="state-card" role="status" aria-live="polite"><div className="spinner" />در حال محاسبه و آماده‌سازی گزارش<div className="progress-track"><span style={{ width: `${job?.progress ?? 8}%` }} /></div><small>{number.format(job?.progress ?? 8)}٪ · شناسهٔ گزارش: {job?.report_id ?? "در حال ایجاد"}</small></section>}
        {error && <section className="state-card error" role="alert"><strong>گزارش آماده نشد</strong><p>{error}</p>{job?.status === "failed" && <button className="primary" disabled={busy} onClick={() => void openReport(job.report_id, true)}>تلاش مجدد تحلیل</button>}</section>}

        {summary && <>
          <section className="panel"><h2>تنظیمات این گزارش</h2><p>پیامد: {outcomeLabel(summary.primary_outcome.name)} · هدف: {summary.primary_outcome.minimum_effect_per_person == null ? "تعیین نشده" : displayEffect(summary.primary_outcome.minimum_effect_per_person, summary.primary_outcome.name)} به‌ازای هر نفر</p><p>نتیجه‌های زیر مربوط به تنظیمات ثبت‌شدهٔ گزارش‌اند؛ تغییر فرم، گزارش قبلی را تغییر نمی‌دهد.</p></section>
          <section className="experiment-verdict">
            <div><span className="eyebrow">نتیجهٔ اصلی · {summary.primary_outcome.name === "spend" ? "درآمد ناخالص" : summary.primary_outcome.name === "conversion" ? "خرید" : "بازدید"}</span>
              <h2>{bothTreatmentsPositive ? `هر دو نسخه افزایش ${outcomeLabel(summary.primary_outcome.name)} نشان دادند` : bothTreatmentsNegative ? `هر دو نسخه کاهش ${outcomeLabel(summary.primary_outcome.name)} نشان دادند` : `نتیجهٔ ${outcomeLabel(summary.primary_outcome.name)} بین نسخه‌ها یکسان نیست یا هنوز روشن نشده`}</h2>
              <p>این نتیجه دربارهٔ میانگین اثرِ تخصیص به کمپین است؛ حکم سودآوری یا انتخاب خودکار نسخه نیست.</p></div>
            <div className="experiment-report-id"><span>شناسهٔ گزارش</span><strong>{job?.report_id}</strong><span>{job?.cache_hit ? "از گزارش ذخیره‌شده" : "گزارش تازه"}</span></div>
          </section>

          {summary.primary_outcome.name === "spend" && <section className="panel spend-panel">
            <div className="panel-heading"><div><h2>میانگین خرید ثبت‌شده برای هر نفر</h2><p>هر نفر بر اساس گروهی سنجیده شده که به آن تخصیص یافته است.</p></div><span>دلار آمریکا</span></div>
            <div className="spend-bars">{spends.map((item, index) => <div className="spend-bar-row" key={item.label}><span>{item.label}</span><div className="spend-bar-track">{item.value !== null && <i className={index === 0 ? "control-bar" : "treatment-bar"} style={{ width: `${Math.max(2, (item.value / maxSpend) * 100)}%` }} />}</div><strong>{item.value === null ? "میانگین موجود نیست" : money(item.value)}</strong></div>)}</div>
          </section>}

          <section className="experiment-comparison-grid">
            {summary.comparisons.map((item) => {
              const direct = item.contrast_type === "treatment_vs_treatment";
              return <article className="panel experiment-comparison" key={`${item.treatment_arm}-${item.control_arm}`}>
                <span className="comparison-kind">{direct ? "مقایسهٔ مستقیم دو نسخه" : "مقایسه با گروه کنترل"}</span>
                <h3>{item.treatment_arm === "Mens E-Mail" ? "ایمیل محصولات مردانه" : "ایمیل محصولات زنانه"}<small> در برابر </small>{item.control_arm === "No E-Mail" ? "بدون ایمیل" : "ایمیل محصولات زنانه"}</h3>
                <div className="comparison-status">{statusText(item, summary.primary_outcome.business_goal_configured, summary.primary_outcome.name)}</div>
                <p>جهت تغییر: {directionText(item, summary.primary_outcome.name)}</p>
                <p>هدف تجاری: {goalText(item, summary.primary_outcome.business_goal_configured)}</p>
                <div className="comparison-main-number">{displayEffect(item.incremental_effect_per_person, summary.primary_outcome.name)} <small>به‌ازای هر نفر</small></div>
                <p className="comparison-scaled">به‌ازای ۱٬۰۰۰ نفر: <strong>{displayEffect(item.incremental_effect_per_1000_people, summary.primary_outcome.name)}</strong></p>
                <div className="comparison-ci"><span>بازهٔ هم‌زمان ۹۵٪</span><strong>{displayEffect(item.familywise_ci_lower_per_person, summary.primary_outcome.name)} تا {displayEffect(item.familywise_ci_upper_per_person, summary.primary_outcome.name)}</strong></div>
                {item.bootstrap_ci_lower_per_person !== undefined && item.bootstrap_ci_upper_per_person !== undefined && <div className="comparison-ci bootstrap-ci"><span>بازهٔ bootstrap خانوادگی ۹۵٪</span><strong>{displayEffect(item.bootstrap_ci_lower_per_person, summary.primary_outcome.name)} تا {displayEffect(item.bootstrap_ci_upper_per_person, summary.primary_outcome.name)}</strong></div>}
                {item.bootstrap_stability_status && <small className={`bootstrap-stability ${item.bootstrap_stability_status}`}>
                  {item.bootstrap_stability_status === "consistent" ? "بررسی پایداری: با روش اصلی هم‌سو" : item.bootstrap_stability_status === "sensitive_to_method" ? "بررسی پایداری: نتیجه به روش محاسبه حساس است" : "بررسی پایداری: نمونه برای قضاوت کافی نیست"}
                </small>}
                <p className="comparison-sample">نمونه: {number.format(item.treatment_n)} در گروه اول و {number.format(item.control_n)} در گروه مقایسه</p>
                <div className="comparison-secondary"><span>تغییر احتمال خرید</span><strong>{displayEffect(item.descriptive_outcomes.conversion.difference, "conversion")}</strong><span>تغییر احتمال بازدید</span><strong>{displayEffect(item.descriptive_outcomes.visit.difference, "visit")}</strong></div>
                {item.revenue_details && <details>
                  <summary>منشأ تفاوت درآمد و هزینهٔ قابل‌پوشش</summary>
                  <p>خرید افزوده به‌ازای هزار نفر: <strong>{number.format(item.revenue_details.additional_buyers_per_1000_assigned)}</strong></p>
                  <p>مبلغ متوسط بین خریداران: گروه اول {item.revenue_details.treatment.spend_per_buyer === null ? "خریدی ثبت نشده" : money(item.revenue_details.treatment.spend_per_buyer)}؛ گروه مقایسه {item.revenue_details.control.spend_per_buyer === null ? "خریدی ثبت نشده" : money(item.revenue_details.control.spend_per_buyer)}.</p>
                  {item.revenue_details.decomposition && <p>تجزیهٔ توصیفی اختلاف درآمد هر نفر: جزء تغییر نرخ خرید {money(item.revenue_details.decomposition.purchase_rate_component_per_customer)} و جزء تغییر مبلغ بین خریداران {money(item.revenue_details.decomposition.buyer_spend_component_per_customer)}. این تجزیه، علت رشد یا اثر بر یک خریدار ثابت را اثبات نمی‌کند.</p>}
                  <p>سهم درآمدِ یک درصد بالای مشتریان: گروه اول {item.revenue_details.treatment.top_one_percent_customer_revenue_share === null ? "قابل محاسبه نیست" : `${number.format(item.revenue_details.treatment.top_one_percent_customer_revenue_share * 100)}٪`}؛ گروه مقایسه {item.revenue_details.control.top_one_percent_customer_revenue_share === null ? "قابل محاسبه نیست" : `${number.format(item.revenue_details.control.top_one_percent_customer_revenue_share * 100)}٪`}. هیچ خریدی حذف نشده است.</p>
                  <small>اگر کمتر از یک درصد افراد خرید کرده باشند، این سهم می‌تواند ۱۰۰٪ باشد؛ تمرکز درآمد به‌تنهایی نشانهٔ خطا نیست.</small>
                  <h4>{direct ? "سقف هزینهٔ افزودهٔ تغییر نسخه" : "سقف هزینهٔ افزودهٔ کمپین"} به‌ازای هزار مشتری — سناریوی فرضی</h4>
                  <p>حاشیه‌های زیر فرض‌اند، نه اطلاعات مالی این شرکت. حاشیه برای هر دو گروه یکسان فرض شده است.</p>
                  {item.revenue_details.break_even_scenarios.map((scenario) => <p key={scenario.assumed_common_contribution_margin}>
                    حاشیهٔ {number.format(scenario.assumed_common_contribution_margin * 100)}٪: سقف مرکزی <strong>{money(scenario.maximum_incremental_cost_per_1000)}</strong>؛ بر مبنای بازهٔ درآمد {money(scenario.lower_bound_cost_per_1000)} تا {money(scenario.upper_bound_cost_per_1000)}.
                  </p>)}
                  {item.revenue_details.conditional_economics && <>
                    <h4>مشارکت افزوده با ورودی‌های ثبت‌شده — مشروط</h4>
                    <p>پس از اعمال حاشیهٔ مشارکت {number.format(item.revenue_details.conditional_economics.common_contribution_margin * 100)}٪ و اختلاف هزینهٔ کمپین {money(item.revenue_details.conditional_economics.incremental_campaign_cost_per_1000)}، برآورد مرکزی به‌ازای هزار نفر <strong>{money(item.revenue_details.conditional_economics.contribution_per_1000.point)}</strong> است؛ بازهٔ ناشی از درآمد {money(item.revenue_details.conditional_economics.contribution_per_1000.lower)} تا {money(item.revenue_details.conditional_economics.contribution_per_1000.upper)}.</p>
                    <p>منبع حاشیه: {item.revenue_details.conditional_economics.assumption_sources.margin}. منبع هزینهٔ گروه اول: {item.revenue_details.conditional_economics.assumption_sources.treatment_campaign_cost}. منبع هزینهٔ مقایسه: {item.revenue_details.conditional_economics.assumption_sources.control_campaign_cost}.</p>
                    <small>منابع را کاربر وارد کرده و سامانه مستقلاً تأیید نکرده است. این بازه عدم‌قطعیت حاشیه یا هزینه را دربرنمی‌گیرد و مشارکت محاسباتی است، نه سود خالص.</small>
                  </>}
                  <small>عدد منفی یعنی در آن برآورد، هیچ هزینهٔ غیرمنفی پوشش داده نمی‌شود. بازه فقط عدم‌قطعیت درآمد را منتقل می‌کند؛ این خروجی سود واقعی، مجوز اجرا یا اثبات برتری نسخه نیست.</small>
                </details>}
              </article>;
            })}
          </section>

          {summary.uncertainty.bootstrap && <section className="panel bootstrap-method-panel">
            <div className="panel-heading"><div><h2>آیا نتیجه به روش محاسبه حساس است؟</h2><p>یک بازبینی دوم با بازنمونه‌گیری از مشتریان داخل هر گروه؛ نتیجهٔ اصلی را جایگزین نمی‌کند.</p></div><span>{number.format(summary.uncertainty.bootstrap.repetitions)} تکرار</span></div>
            <p>در هر تکرار، از هر گروه جداگانه یک نمونهٔ هم‌اندازه با جایگذاری ساخته شده و اختلاف میانگین‌ها دوباره محاسبه شده است. بازه‌ها برای سه مقایسه با Bonferroni تعدیل شده‌اند.</p>
            <small>اگر وضعیت «هم‌سو» باشد، دو روش در تشخیص جهت نتیجه به یک پاسخ رسیده‌اند. «حساس به روش» یعنی نتیجهٔ مدیریتی بین دو روش فرق کرده و باید محتاطانه تفسیر شود. این بررسی اثبات سود یا تضمین پوشش آماری نیست.</small>
          </section>}

          {summary.subgroup_analysis && <section className="panel subgroup-analysis-panel">
            <div className="panel-heading"><div><h2>نتیجه بر اساس سابقهٔ خرید پیشین</h2><p>مقایسهٔ هر نسخه با کنترل در دسته‌های ثبت‌شده پیش از تخصیص کمپین</p></div><span>{number.format(summary.subgroup_analysis.contrast_count)} مقایسهٔ ازپیش‌تعریف‌شده</span></div>
            <div className="table-scroll"><table className="subgroup-table">
              <thead><tr><th>سابقهٔ خرید قبلی</th><th>نسخه</th><th>نمونهٔ نسخه / کنترل</th><th>تفاوت {outcomeLabel(summary.primary_outcome.name)}</th><th>بازهٔ هم‌زمان ۹۵٪</th><th>برداشت آماری</th></tr></thead>
              <tbody>{summary.subgroup_analysis.contrasts.map((item) => <tr key={`${item.history_segment}-${item.treatment_arm}`}>
                <td>{historySegmentLabel(item.history_segment)}</td>
                <td>{item.treatment_arm === "Mens E-Mail" ? "ایمیل مردانه" : "ایمیل زنانه"}</td>
                <td>{number.format(item.treatment_n)} / {number.format(item.control_n)}</td>
                <td>{item.estimated_effect_per_person === null ? "—" : displayEffect(item.estimated_effect_per_person, summary.primary_outcome.name)}</td>
                <td>{item.familywise_ci_lower_per_person === null || item.familywise_ci_upper_per_person === null ? "—" : `${displayEffect(item.familywise_ci_lower_per_person, summary.primary_outcome.name)} تا ${displayEffect(item.familywise_ci_upper_per_person, summary.primary_outcome.name)}`}</td>
                <td>{subgroupStatusText(item.status, item.interpretation_allowed)}</td>
              </tr>)}</tbody>
            </table></div>
            <p className="subgroup-method-note">بازه‌ها با Welch و تصحیح Bonferroni روی همهٔ ۱۴ مقایسه ساخته شده‌اند. حداقل {number.format(summary.subgroup_analysis.minimum_arm_size_for_interpretation)} نفر در هر بازو برای تفسیر آماری لازم است؛ دسته‌های کوچک فقط با وضعیت «بدون تفسیر» نمایش داده می‌شوند.</p>
            <div className="heterogeneity-grid">{heterogeneityTests.map((item) => <article className="heterogeneity-card" key={item.treatment_arm}>
              <span>{treatmentLabel(item.treatment_arm)} در برابر کنترل · آزمون کلی ۷ دسته</span>
              <strong>{heterogeneityStatusText(item.status)}</strong>
              <small>{item.interpretation_allowed && item.familywise_adjusted_p_value !== null ? `مقدار p پس از تعدیل دو آزمون: ${pValue.format(item.familywise_adjusted_p_value)}` : `برای نمایش مقدار p، در هر بازو و دسته دست‌کم ${number.format(item.minimum_cell_size_for_interpretation)} نفر لازم است`}</small>
              <small>{item.minimum_cell_size === null ? "تعداد یک یا چند دسته/بازو برای محاسبه موجود نیست" : `کمترین تعداد در یک بازو و دسته: ${number.format(item.minimum_cell_size)} نفر`}</small>
            </article>)}</div>
            {heterogeneityTests.length === 0 && <p className="subgroup-method-note">{malformedHeterogeneityTests ? "این گزارش با قالب تازهٔ آزمون سازگار نیست؛ برای بازسازی گزارش، تحلیل را دوباره اجرا کنید." : "این گزارش پیش از اضافه‌شدن آزمون کلی ساخته شده است؛ برای دیدن آن، تحلیل را دوباره اجرا کنید."}</p>}
            <div className="notice subgroup-caveat"><span className="notice-icon">!</span><div><strong>{heterogeneityTests.length ? "آزمون کلی با جدول مقایسه‌های هر دسته فرق دارد" : "آزمون کلی در این گزارش در دسترس نیست"}</strong><p>{heterogeneityTests.length ? "آزمون Cochran Q به‌صورت تقریبی بررسی می‌کند آیا اثر میانگین در دسته‌ها با هم فرق دارد. فقط در صورت کفایت نمونه مقدار p نمایش داده می‌شود. مقدار تعدیل‌شده زیر ۰٫۰۵ نشانهٔ اکتشافی ناهمگنی است؛ مقدار بالاتر، برابر بودن اثرها را ثابت نمی‌کند. این آزمون مشتری یا دستهٔ برنده انتخاب نمی‌کند و مجوز هدف‌گیری یا اجرای کمپین نیست." : "برای گزارش قدیمی یا ناسازگار، تحلیل را دوباره اجرا کنید. جدول موجود همچنان مقایسه‌های درون هر دسته را نشان می‌دهد و برای هدف‌گیری مشتری مناسب نیست."}</p></div></div>
          </section>}

          <section className="notice experiment-caveat"><span className="notice-icon">!</span><div><strong>{summary.primary_outcome.business_goal_configured ? "هدف بررسی شد؛ تفسیر اقتصادی را با هزینه‌های واقعی کامل کن" : "هنوز هدف تجاری وارد نشده"}</strong><p>{summary.primary_outcome.business_goal_note} {summary.uncertainty.method}; تصحیح چندمقایسه‌ای برای {number.format(summary.uncertainty.contrast_count)} مقایسه اعمال شده است.</p></div></section>
          <section className="panel benchmark-details"><h2>این نتیجه دقیقاً از کجا آمده؟</h2>
            <p>ناشر آزمایش را تصادفی توصیف می‌کند. افراد کنترل: {number.format(summary.design.arm_counts["No E-Mail"] ?? 0)}؛ ایمیل مردانه: {number.format(summary.design.arm_counts["Mens E-Mail"] ?? 0)}؛ ایمیل زنانه: {number.format(summary.design.arm_counts["Womens E-Mail"] ?? 0)}.</p>
            <p>{number.format(summary.quality.duplicate_full_rows_retained)} ردیف کاملاً مشابه حذف نشده‌اند؛ فایل شناسهٔ فردی ندارد و افراد متفاوت می‌توانند مشخصات یکسان داشته باشند.</p>
            <p>{experimentNarrative(summary)}</p>
            <div className="benchmark-provenance"><span>SHA-256 فایل</span><code>{summary.source.sha256}</code></div>
            <div className="benchmark-provenance"><span>مجوز</span><span>{summary.source.license_status}</span></div>
          </section>
        </>}

        {!summary && !busy && <section className="panel experiment-empty"><span className="empty-icon">◉</span><h2>آمادهٔ بررسی یک آزمایش واقعی</h2><p>دادهٔ عمومی Hillstrom شامل ۶۴٬۰۰۰ تخصیص آزمایشی و نتیجهٔ خرید ثبت‌شده است. برای ساخت گزارش، دکمهٔ «اجرای ارزیابی کمپین» را بزن.</p><button className="primary" onClick={() => void runAnalysis()}>اجرای ارزیابی کمپین</button><small>فایل خام محلی است و در GitHub بارگذاری نمی‌شود.</small></section>}
      </section>
    </main>
  );
}
