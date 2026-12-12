"use client";

import { useEffect, useMemo, useState } from "react";
import { abortableDelay, createOperationGate, isRetailResult, reportHref } from "./report-view.mjs";
import { BrandLogo } from "./components/BrandLogo";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

type Warning = { code: string; severity: string; message: string };
type WarningPresentation = { code: string; severity: string; severity_label: string; title: string; explanation: string; next_action: string };
type TrendPoint = { week_end_date: string; units: number; promotion_flag: number };
type WindowSummary = { requested_weeks: number; observed_weeks: number; total_units: number; mean_units: number | null; promotion_weeks: number };
type PromotionEvent = { audit_id: string; event_key: string; store_id: string; upc: string; start_date: string; end_date: string; duration_weeks: number; has_pre_promotion_history: boolean; is_representative: boolean };
type DecisionOption = { action: "repeat" | "modify" | "more_testing" | "deprioritize"; label: string; availability: string; explanation: string };
type DecisionSupport = { recommended_action: DecisionOption["action"]; label: string; explanation: string; evidence_basis: string; options: DecisionOption[]; limitation: string };
type ReportRecord = { report_id: string; dataset_id: string; status: string; progress: number; analysis_type?: string; result?: Summary; error?: string; created_at?: string };
type ReportHistoryRecord = Pick<ReportRecord, "report_id" | "status" | "analysis_type" | "created_at">;
type Summary = {
  dataset_name?: string;
  source_notes?: string[];
  quality: {
    valid: boolean;
    rows: number;
    series: number;
    promotion_rows: number;
    duplicate_grain_rows: number;
    date_min: string;
    date_max: string;
    warnings: string[];
  };
  audit: {
    audit_id: string;
    store_id: string;
    upc: string;
    start_date: string;
    end_date: string;
    duration_weeks: number;
    observed_units: number;
    baseline_units: { point: number; lower: number; upper: number };
    baseline_interval_diagnostics?: {
      method: string;
      empirical_residual_pairs: number;
      fallback_used: boolean;
      fallback_basis: string;
      last_baseline_date: string;
      weeks_from_last_baseline_to_event: number;
      campaign_duration_weeks: number;
      prior_promotion_weeks_in_history: number;
      interpretation: string;
    } | null;
    estimated_units_difference_vs_baseline: { point: number; lower: number; upper: number };
    recommendation: string;
    recommendation_rationale: string;
    claim_language: string;
    warnings: Warning[];
    pre_window: WindowSummary;
    during_window: WindowSummary;
    post_window: WindowSummary;
    cannibalization: { status: string; eligible_neighbor_count: number; limitation: string; candidates: Array<{ upc: string; focal_units_change_per_week: number | null; observed_units_change_per_week: number; limitation: string }> };
  };
  decision_support: DecisionSupport;
  warning_presentations?: WarningPresentation[];
  trend: TrendPoint[];
};

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";
const DATASET_PATH = process.env.NEXT_PUBLIC_DATASET_PATH ?? "";

async function apiJson<T extends Record<string, unknown> = Record<string, unknown>>(path: string, options?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, options);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new Error("اتصال به سرویس برقرار نشد؛ اتصال را بررسی کنید و دوباره وضعیت همین درخواست را بگیرید.");
  }
  let payload: Record<string, unknown>;
  try {
    payload = await response.json();
  } catch {
    throw new Error("پاسخ سرویس قابل خواندن نبود؛ وضعیت سرویس را بررسی کنید و دوباره تلاش کنید.");
  }
  if (!response.ok) {
    const detail = payload.detail;
    if (response.status === 422) {
      throw new Error(typeof detail === "string" ? detail : "فایل یا مشخصات رویداد با قرارداد ورودی سازگار نیست.");
    }
    throw new Error(typeof detail === "string" ? detail : "سرویس درخواست را نپذیرفت؛ شناسه گزارش و وضعیت را دوباره بررسی کنید.");
  }
  return payload as T;
}

function faNumber(value: number, digits = 0) {
  return new Intl.NumberFormat("fa-IR", { maximumFractionDigits: digits }).format(value);
}

function pct(value: number) {
  return `${value > 0 ? "+" : ""}${faNumber(value, 1)}٪`;
}

function recommendationLabel(value: string) {
  if (value === "candidate_for_controlled_test") return "نامزد آزمون کنترل‌شده";
  if (value === "deprioritize_and_investigate") return "نیازمند بررسی و کم‌اولویت";
  return "شواهد فعلی کافی نیست";
}

function rationaleLabel(recommendation: string) {
  if (recommendation === "candidate_for_controlled_test") {
    return "این رویداد برای یک آزمون کنترل‌شده مناسب به نظر می‌رسد، اما هنوز اثر واقعی پروموشن جدا نشده است.";
  }
  if (recommendation === "deprioritize_and_investigate") {
    return "فروش مشاهده‌شده پایین‌تر از خط مبناست؛ قبل از هر تصمیم، موجودی، قیمت و شرایط اجرای پروموشن بررسی شود.";
  }
  return "با داده فعلی نمی‌توان درباره افزایش یا توقف پروموشن تصمیم قطعی گرفت. ابتدا کیفیت شواهد و گروه مقایسه را بهتر کنید.";
}

function warningPresentationsFor(summary: Summary): WarningPresentation[] {
  if (summary.warning_presentations) return summary.warning_presentations;
  return summary.audit.warnings.map((warning) => ({
    code: warning.code,
    severity: warning.severity,
    severity_label: warning.severity === "blocking" ? "مسدودکننده" : warning.severity === "warning" ? "هشدار" : "اطلاع",
    title: `هشدار ثبت‌شده: ${warning.code}`,
    explanation: warning.message || "برای این هشدار توضیح ثبت نشده است.",
    next_action: "جزئیات منبع و شرایط اجرای کمپین را با مسئول داده بررسی کنید.",
  }));
}

export default function Home() {
  const [operationGate] = useState(() => createOperationGate());
  const [historyGate] = useState(() => createOperationGate());
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [eventsDatasetId, setEventsDatasetId] = useState<string | null>(null);
  const [events, setEvents] = useState<PromotionEvent[]>([]);
  const [selectedEventKey, setSelectedEventKey] = useState("");
  const [eventsOffset, setEventsOffset] = useState(0);
  const [eventsCount, setEventsCount] = useState(0);
  const [eventsHasMore, setEventsHasMore] = useState(false);
  const [representativeEvent, setRepresentativeEvent] = useState<PromotionEvent | null>(null);
  const [progress, setProgress] = useState(0);
  const [reportId, setReportId] = useState<string | null>(null);
  const [active, setActive] = useState("overview");
  const [reports, setReports] = useState<ReportHistoryRecord[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [reportStatus, setReportStatus] = useState<string | null>(null);

  async function refreshReports() {
    const operation = historyGate.begin();
    setHistoryError(null);
    try {
      const payload = await apiJson<{ reports: ReportHistoryRecord[] }>("/v1/reports", { signal: operation.signal });
      if (historyGate.isCurrent(operation.id)) {
        if (!Array.isArray(payload.reports)) throw new Error("ساختار فهرست گزارش‌ها قابل خواندن نیست؛ دوباره تلاش کنید.");
        setReports(payload.reports);
      }
    } catch (caught) {
      if (historyGate.isCurrent(operation.id) && !(caught instanceof DOMException && caught.name === "AbortError")) {
        setHistoryError(caught instanceof Error ? caught.message : "دریافت فهرست گزارش‌ها ممکن نشد.");
      }
    }
  }

  async function pollReport(id: string, operation: { id: number; signal: AbortSignal }) {
    if (!operationGate.isCurrent(operation.id)) return;
    setReportId(id);
    setReportStatus("running");
    const url = new URL(window.location.href);
    url.searchParams.set("report", id);
    window.history.replaceState(null, "", url);
    for (let attempt = 0; attempt < 90; attempt += 1) {
      const report = await apiJson<ReportRecord>(`/v1/reports/${id}`, { signal: operation.signal });
      if (!operationGate.isCurrent(operation.id)) return;
      if (report.report_id !== id) throw new Error("شناسهٔ پاسخ با گزارش درخواستی یکسان نیست؛ همان گزارش را دوباره بررسی کنید.");
      if (reportHref(report).startsWith("/experiments")) {
        window.location.assign(reportHref(report));
        return;
      }
      setProgress(report.progress);
      setReportStatus(report.status);
      if (report.status === "ready" && report.result) {
        if (!isRetailResult(report.result)) throw new Error("ساختار گزارش با تحلیل خرده‌فروشی سازگار نیست.");
        setSummary(report.result);
        setDatasetId(null);
        setEventsDatasetId(null);
        setEvents([]);
        setSelectedEventKey("");
        setSelectedFile(null);
        setReportStatus("ready");
        void refreshReports();
        return;
      }
      if (report.status === "failed") throw new Error(report.error ?? "تحلیل ناموفق بود؛ تلاش مجدد را بزنید.");
      if (report.status === "ready") throw new Error("گزارش با وضعیت آماده برگشت، اما محتوای قابل نمایش ندارد؛ گزارش را دوباره بسازید.");
      await abortableDelay(1000, operation.signal);
    }
    if (operationGate.isCurrent(operation.id)) {
      setReportStatus("running");
      throw new Error("پاسخ هنوز آماده نشده است؛ با «بررسی وضعیت» همین شناسه را پیگیری کنید.");
    }
  }

  async function openReport(id: string, retry = false) {
    const operation = operationGate.begin();
    setLoading(true); setError(null); setSummary(null); setActive("overview");
    setDatasetId(null); setEventsDatasetId(null); setEvents([]); setSelectedEventKey("");
    setSelectedFile(null); setReportId(id); setReportStatus(retry ? "failed" : "running"); setProgress(5);
    try {
      if (retry && reportStatus !== "failed") {
        throw new Error("تلاش مجدد فقط برای گزارشی که ناموفق ثبت شده فعال است.");
      }
      if (retry) {
        const created = await apiJson<{ report_id: string }>(`/v1/reports/${id}/retry`, { method: "POST", signal: operation.signal });
        if (!operationGate.isCurrent(operation.id)) return;
        await pollReport(created.report_id, operation);
      } else await pollReport(id, operation);
    } catch (caught) {
      if (operationGate.isCurrent(operation.id) && !(caught instanceof DOMException && caught.name === "AbortError")) {
        setError(caught instanceof Error ? caught.message : "گزارش قابل دریافت نیست؛ شناسهٔ گزارش را بررسی کنید.");
      }
    } finally {
      if (operationGate.isCurrent(operation.id)) setLoading(false);
    }
  }

  function resetDataset() {
    operationGate.cancel();
    setLoading(false);
    setDatasetId(null); setEventsDatasetId(null); setEvents([]); setSelectedFile(null); setSummary(null);
    setEventsOffset(0); setEventsCount(0); setEventsHasMore(false); setRepresentativeEvent(null);
    setReportId(null); setReportStatus(null); setError(null); setActive("overview");
    window.history.replaceState(null, "", window.location.pathname);
  }

  async function loadPromotionsForDataset(
    id: string,
    offset = 0,
    suppliedOperation?: { id: number; signal: AbortSignal },
  ) {
    const operation = suppliedOperation ?? operationGate.begin();
    const ownsLoading = !suppliedOperation;
    if (ownsLoading) setLoading(true);
    try {
      const payload = await apiJson(`/v1/datasets/${id}/promotions?limit=100&offset=${offset}`, { signal: operation.signal });
      if (!operationGate.isCurrent(operation.id)) return;
      const nextEvents = payload.events as PromotionEvent[];
      const representative = payload.representative_event as PromotionEvent | null;
      if (offset === 0 && representative && !nextEvents.some((item) => item.event_key === representative.event_key)) {
        nextEvents.push(representative);
      }
      setEvents(nextEvents);
      setEventsDatasetId(id);
      setEventsOffset(offset);
      setEventsCount(payload.count as number);
      setEventsHasMore(payload.has_more as boolean);
      setRepresentativeEvent(representative);
      const defaultEvent = offset === 0
        ? (representative ?? nextEvents.find((item) => item.has_pre_promotion_history))
        : nextEvents.find((item) => item.has_pre_promotion_history);
      setSelectedEventKey(defaultEvent?.event_key ?? "");
      if ((payload.count as number) === 0) setError("در فایل، رویداد پروموشن پیدا نشد.");
      else if (!defaultEvent) setError("رویداد پیدا شد، اما هیچ‌کدام سابقهٔ فروش قبل از پروموشن ندارند.");
      else setError(null);
    } catch (caught) {
      if (operationGate.isCurrent(operation.id) && !(caught instanceof DOMException && caught.name === "AbortError")) {
        throw caught;
      }
    } finally {
      if (ownsLoading && operationGate.isCurrent(operation.id)) setLoading(false);
    }
  }

  async function prepareDataset() {
    const operation = operationGate.begin();
    setLoading(true);
    setError(null);
    setProgress(5);
    try {
      let id = datasetId;
      if (selectedFile) {
        setSummary(null); setEvents([]); setEventsDatasetId(null); setSelectedEventKey("");
        setReportId(null); setReportStatus(null);
        window.history.replaceState(null, "", window.location.pathname);
        const form = new FormData();
        form.append("file", selectedFile);
        const dataset = await apiJson<{ dataset_id: string; status: string }>("/v1/datasets", { method: "POST", body: form, signal: operation.signal });
        if (!operationGate.isCurrent(operation.id)) return;
        if (dataset.status !== "ready") throw new Error("دادهٔ ارسالی از کنترل‌های کیفیت عبور نکرد.");
        id = dataset.dataset_id;
        setDatasetId(id);
        setEventsDatasetId(null); setEvents([]);
        setProgress(40);
      } else if (!id && DATASET_PATH) {
        const dataset = await apiJson<{ dataset_id: string; status: string }>("/v1/datasets/import-path", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ input_path: DATASET_PATH }), signal: operation.signal });
        if (!operationGate.isCurrent(operation.id)) return;
        if (dataset.status !== "ready") throw new Error("دادهٔ متصل از کنترل‌های کیفیت عبور نکرد.");
        id = dataset.dataset_id;
        setDatasetId(id);
        setEventsDatasetId(null); setEvents([]);
      }
      if (!id) throw new Error("ابتدا فایل CSV را انتخاب کنید.");
      setProgress(65);
      setEventsDatasetId(null);
      await loadPromotionsForDataset(id, 0, operation);
      if (operationGate.isCurrent(operation.id)) setProgress(100);
    } catch (caught) {
      if (operationGate.isCurrent(operation.id) && !(caught instanceof DOMException && caught.name === "AbortError")) {
        setError(caught instanceof Error ? caught.message : "دریافت رویدادها ناموفق بود؛ فایل و سرویس را بررسی کنید.");
      }
    } finally {
      if (operationGate.isCurrent(operation.id)) setLoading(false);
    }
  }

  async function createSelectedReport() {
    if (!datasetId || eventsDatasetId !== datasetId || !selectedEventKey) return;
    const selected = events.find((event) => event.event_key === selectedEventKey)
      ?? (representativeEvent?.event_key === selectedEventKey ? representativeEvent : null);
    if (!selected) return;
    const operation = operationGate.begin();
    const { store_id, upc, start_date } = selected;
    setLoading(true);
    setSummary(null);
    setError(null);
    setReportId(null);
    setReportStatus(null);
    setProgress(5);
    try {
      window.history.replaceState(null, "", window.location.pathname);
      const created = await apiJson<{ report_id: string }>("/v1/reports", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: datasetId, store_id, upc, start_date }), signal: operation.signal });
      if (!operationGate.isCurrent(operation.id)) return;
      setReportStatus("running");
      await pollReport(created.report_id, operation);
    } catch (caught) {
      if (operationGate.isCurrent(operation.id) && !(caught instanceof DOMException && caught.name === "AbortError")) {
        setError(caught instanceof Error ? caught.message : "ساخت گزارش ناموفق بود؛ رویداد را دوباره بررسی کنید.");
      }
    } finally {
      if (operationGate.isCurrent(operation.id)) setLoading(false);
    }
  }

  useEffect(() => {
    const url = new URL(window.location.href);
    const saved = url.searchParams.get("report");
    const requestedSection = url.searchParams.get("section");
    const validSections = ["overview", "readiness", "promotion", "history"];
    const startupSection = validSections.includes(requestedSection ?? "") ? requestedSection! : null;
    if (startupSection) setActive(startupSection);
    void (async () => {
      if (saved) await openReport(saved);
      else if (DATASET_PATH) await prepareDataset();
      if (startupSection) setActive(startupSection);
    })();
    void refreshReports();
    return () => {
      operationGate.cancel();
      historyGate.cancel();
    };
    // Restore the initial URL once; rerunning on render would restart report polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const chartData = useMemo(
    () =>
      summary?.trend?.map((point) => ({
        ...point,
        label: new Intl.DateTimeFormat("fa-IR", { month: "short", day: "numeric" }).format(
          new Date(point.week_end_date),
        ),
      })) ?? [],
    [summary],
  );

  const audit = summary?.audit;
  const change = audit && audit.baseline_units.point !== 0 ? (audit.estimated_units_difference_vs_baseline.point / audit.baseline_units.point) * 100 : null;
  const warningItems = summary ? warningPresentationsFor(summary) : [];

  return (
    <main className="shell">
      <aside className="sidebar">
        <div className="brand"><BrandLogo size={44} /></div>
        <nav aria-label="مسیرهای اصلی">
          <button className={active === "overview" ? "nav-item active" : "nav-item"} onClick={() => setActive("overview")}>⌂ <span>نمای کلی</span></button>
          <button className={active === "readiness" ? "nav-item active" : "nav-item"} onClick={() => setActive("readiness")}>▣ <span>آمادگی داده</span></button>
          <button className={active === "promotion" ? "nav-item active" : "nav-item"} onClick={() => setActive("promotion")}>▥ <span>ممیزی پروموشن</span></button>
          <a className="nav-item" href="/experiments">◉ <span>ارزیابی با گروه کنترل</span></a>
          <a className="nav-item" href="/optimization">↗ <span>بررسی سناریوها</span></a>
          <button className={active === "history" ? "nav-item active" : "nav-item"} onClick={() => { setActive("history"); void refreshReports(); }}>▤ <span>گزارش‌های ذخیره‌شده</span></button>
        </nav>
        <div className="sidebar-footer"><small>محیط پایلوت خصوصی · بدون دسترسی عمومی</small></div>
      </aside>

      <section className="content">
        <header className="topbar"><div className="top-actions"><button className="secondary" disabled={loading} onClick={resetDataset}>فایل جدید</button><button className="primary" disabled={loading} onClick={() => reportId ? void openReport(reportId) : void prepareDataset()}>↻ بررسی وضعیت</button></div></header>
        <div className="page-heading"><div><p className="eyebrow">EVIDENCE-AWARE RETAIL INTELLIGENCE</p><h1>نمای کلی عملکرد پروموشن</h1><p className="subtitle">تصمیم‌گیری درباره پروموشن با داده واقعی و شواهد قابل بررسی</p></div><div className="scope-badge">غربالگری مشاهده‌ای</div></div>

        {summary?.source_notes?.map((note) => <div className="source-note" key={note}><strong>محدودیت منبع داده</strong><p>{note}</p></div>)}

        {loading && <div className="state-card" role="status" aria-live="polite"><div className="spinner" />در حال آماده‌سازی گزارش...<div className="progress-track"><span style={{ width: `${progress}%` }} /></div><small>{faNumber(progress)}٪ · {reportStatus === "running" ? "تحلیل رویداد در حال انجام است" : "فایل و اطلاعات گزارش بررسی می‌شود"}</small>{reportId && <p className="mono">{reportId}</p>}</div>}
        {error && <div className="state-card error" role="alert"><strong>بررسی نیاز به پیگیری دارد</strong><p>{error}</p><button className="primary" disabled={loading} onClick={() => reportId ? void openReport(reportId, reportStatus === "failed") : void prepareDataset()}>{reportStatus === "failed" ? "تلاش مجدد تحلیل" : "بررسی دوباره"}</button></div>}

        {!loading && active !== "history" && (!summary || events.length > 0) && <section className="upload-card">
          <h2>{datasetId ? "انتخاب رویداد پروموشن" : "شروع بررسی داده"}</h2>
          <p>فایل فروش هفتگی را بررسی کنید و سپس رویداد موردنظر را انتخاب کنید.</p>
          {!datasetId && <><label className="file-picker"><input type="file" accept=".csv,text/csv" onChange={(event) => setSelectedFile(event.target.files?.[0] ?? null)} /><span>{selectedFile ? selectedFile.name : "انتخاب فایل CSV"}</span></label><button className="primary upload-action" disabled={!selectedFile} onClick={() => void prepareDataset()}>بارگذاری و شناسایی رویدادها</button></>}
          {datasetId && eventsDatasetId !== datasetId && <p role="status">در حال دریافت فهرست رویدادهای همین فایل...</p>}
          {datasetId && eventsDatasetId === datasetId && eventsCount > 0 && <>
            <label className="event-picker">رویداد<select value={selectedEventKey} onChange={(event) => setSelectedEventKey(event.target.value)}>{events.map((item) => <option key={item.event_key} value={item.event_key} disabled={!item.has_pre_promotion_history}>فروشگاه {item.store_id} · کالا {item.upc} · {item.start_date} تا {item.end_date}{item.is_representative ? " · رویداد پیشنهادی" : ""}{!item.has_pre_promotion_history ? " · بدون سابقهٔ قبل از رویداد" : ""}</option>)}</select></label>
            <div className="event-pagination"><button className="secondary" disabled={eventsOffset === 0 || loading} onClick={() => void loadPromotionsForDataset(datasetId, Math.max(0, eventsOffset - 100)).catch((caught) => setError(caught instanceof Error ? caught.message : "فهرست رویدادها بارگذاری نشد."))}>صفحهٔ قبل</button><span>{faNumber(eventsOffset + 1)}–{faNumber(Math.min(eventsOffset + 100, eventsCount))} از {faNumber(eventsCount)}</span><button className="secondary" disabled={!eventsHasMore || loading} onClick={() => void loadPromotionsForDataset(datasetId, eventsOffset + 100).catch((caught) => setError(caught instanceof Error ? caught.message : "فهرست رویدادها بارگذاری نشد."))}>صفحهٔ بعد</button></div>
            <button className="primary upload-action" disabled={eventsDatasetId !== datasetId || !selectedEventKey || loading} onClick={() => void createSelectedReport()}>ساخت گزارش این رویداد</button>
          </>}
          <small>فایل از نظر تاریخ، فروش، تکرار ردیف و وضعیت پروموشن کنترل می‌شود.</small>
        </section>}

        {summary && audit && active === "overview" && (
          <>
            <div className="notice"><span className="notice-icon">i</span><div><strong>این گزارش برای تصمیم‌سازی اولیه است</strong><p>مقایسه فروش قبل و هنگام پروموشن، اثر علّی یا سود خالص را ثابت نمی‌کند.</p></div><button className="link-button" onClick={() => setActive("promotion")}>جزئیات و محدودیت‌ها ←</button></div>
            <section className="kpi-grid">
              <article className="kpi"><span className="kpi-icon blue">▥</span><div><span>فروش در دوره پروموشن</span><strong>{faNumber(audit.observed_units)} <small>واحد</small></strong><em className="neutral">ثبت‌شده در داده</em></div></article>
              <article className="kpi"><span className="kpi-icon slate">⌁</span><div><span>خط مبنای برآوردی</span><strong>{faNumber(audit.baseline_units.point)} <small>واحد</small></strong><em className="neutral">بازه {faNumber(audit.baseline_units.lower)} تا {faNumber(audit.baseline_units.upper)}</em></div></article>
              <article className="kpi"><span className="kpi-icon amber">%</span><div><span>تفاوت با خط مبنا</span><strong className={change !== null && change >= 0 ? "positive" : "negative"}>{change === null ? "درصد قابل محاسبه نیست" : pct(change)}</strong><em>{faNumber(audit.estimated_units_difference_vs_baseline.point)} واحد</em></div></article>
              <article className="kpi"><span className="kpi-icon gold">!</span><div><span>وضعیت تصمیم</span><strong className="status-text">{recommendationLabel(audit.recommendation)}</strong><em className="neutral">نیازمند بررسی انسانی</em></div></article>
            </section>
            <DecisionPanel decision={summary.decision_support} />
            <section className="dashboard-grid">
              <article className="panel trend-panel"><div className="panel-heading"><div><h2>روند فروش رویداد منتخب</h2><p>فروش هفتگی همان کالا و فروشگاه؛ ناحیه رنگی دوره کمپین منتخب است</p></div><span className="legend"><i className="legend-dot blue-dot" /> فروش ثبت‌شده</span></div><div className="chart-wrap"><ResponsiveContainer width="100%" height={280}><LineChart data={chartData} margin={{ top: 14, right: 12, left: 0, bottom: 6 }}><CartesianGrid stroke="#e8edf5" vertical={false} /><XAxis dataKey="week_end_date" tickFormatter={(value) => new Intl.DateTimeFormat("fa-IR", { month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(value))} tick={{ fill: "#77839a", fontSize: 11 }} axisLine={false} tickLine={false} interval="preserveStartEnd" /><YAxis tick={{ fill: "#77839a", fontSize: 11 }} axisLine={false} tickLine={false} width={45} /><Tooltip formatter={(value) => [faNumber(Number(value)), "واحد"]} labelFormatter={(label) => `هفته ${label}`} /><ReferenceArea x1={audit.start_date} x2={audit.end_date} fill="#00b6a4" fillOpacity={0.12} /><Line type="monotone" dataKey="units" stroke="#008e85" strokeWidth={3} dot={{ r: 3, fill: "#008e85", strokeWidth: 0 }} activeDot={{ r: 5 }} /></LineChart></ResponsiveContainer></div><div className="chart-caption"><span>پروموشن: {audit.start_date} تا {audit.end_date}</span><span>فروش مشاهده‌شده: {faNumber(audit.observed_units)} واحد</span></div></article>
              <article className="panel findings"><div className="panel-heading"><div><h2>شواهد و یافته‌ها</h2><p>یافته‌های همین رویداد</p></div><button className="link-button" onClick={() => setActive("promotion")}>مشاهده همه</button></div><div className="finding-list">
                {warningItems.filter((warning) => warning.severity === "blocking").concat(warningItems.filter((warning) => warning.severity !== "blocking")).slice(0, 2).map((warning, index) => <Finding key={`${warning.code}-${index}`} tone={warning.severity === "blocking" ? "amber" : "blue"} title={warning.title} text={warning.explanation} />)}
                <Finding tone="blue" title={audit.estimated_units_difference_vs_baseline.point > 0 ? "فروش بالاتر از خط مبنا ثبت شده" : audit.estimated_units_difference_vs_baseline.point < 0 ? "فروش پایین‌تر از خط مبنا ثبت شده" : "فروش برابر با خط مبنا ثبت شده"} text={`تفاوت ثبت‌شده ${faNumber(audit.estimated_units_difference_vs_baseline.point)} واحد است؛ علت این تفاوت هنوز اثبات نشده است.`} />
              </div><div className="next-action"><div><strong>پیشنهاد قدم بعدی</strong><p>{summary.decision_support.explanation}</p></div><button className="secondary" onClick={() => setActive("promotion")}>باز کردن جزئیات</button></div></article>
            </section>
              <article className="panel event-strip"><div><span className="label">رویداد منتخب</span><strong>فروشگاه {audit.store_id} · کالای {audit.upc}</strong></div><div><span className="label">مدت</span><strong>{faNumber(audit.duration_weeks)} هفته</strong></div><div><span className="label">شناسه گزارش</span><strong className="mono">{reportId}</strong></div><div><span className="label">وضعیت داده</span><strong className="ready">● معتبر</strong></div></article>
          </>
        )}
        {summary && active === "readiness" && <Readiness quality={summary.quality} />}
        {summary && audit && active === "promotion" && <><div className="report-toolbar"><span>شناسه گزارش: {reportId}</span></div><Promotion audit={audit} warnings={warningItems} trend={chartData} onDownload={() => window.open(`${API_BASE}/v1/reports/${reportId}/pdf`, "_blank", "noopener,noreferrer")} /></>}
        {active === "history" && <section className="panel"><h2>گزارش‌های ذخیره‌شده</h2>{historyError && <div className="history-error" role="status"><strong>فهرست گزارش‌ها به‌روز نشد</strong><p>{historyError}</p><button className="secondary" onClick={() => void refreshReports()}>تلاش دوباره برای دریافت فهرست</button></div>}{reports.length === 0 && !historyError && <p>هنوز گزارشی ذخیره نشده است.</p>}{reports.map((report) => <div className="report-history-row" key={report.report_id}><span className="mono">{report.report_id}</span><span>{report.analysis_type === "randomized_experiment" ? "آزمایش با گروه کنترل" : "ممیزی خرده‌فروشی"}</span><span>{report.status === "ready" ? "آماده" : report.status === "failed" ? "نیازمند تلاش مجدد" : "در حال پردازش"}</span><a className="secondary" href={reportHref(report)}>باز کردن گزارش</a></div>)}</section>}
      </section>
    </main>
  );
}

function Finding({ tone, title, text }: { tone: string; title: string; text: string }) {
  return <div className="finding"><span className={`finding-icon ${tone}`}>{tone === "amber" ? "!" : tone === "blue" ? "i" : "▣"}</span><div><strong>{title}</strong><p>{text}</p></div><span className={`severity ${tone}`}>{tone === "amber" ? "توجه" : tone === "blue" ? "محدودیت" : "بررسی"}</span></div>;
}

function DecisionPanel({ decision }: { decision: DecisionSupport }) {
  const actionLabels: Record<DecisionOption["action"], string> = {
    repeat: "تکرار",
    modify: "اصلاح",
    more_testing: "آزمایش بیشتر",
    deprioritize: "توقف یا کم‌اولویت‌کردن",
  };
  return <section className="decision-panel"><div className="decision-heading"><div><h2>راهنمای تصمیم بعدی</h2><p>{decision.label}</p></div><span>پیشنهاد پشتیبانی‌شده از داده</span></div><p className="decision-explanation">{decision.explanation}</p><div className="decision-options">{decision.options.map((option) => <article className={option.action === decision.recommended_action ? "decision-option recommended" : "decision-option"} key={option.action}><strong>{actionLabels[option.action]}</strong><span>{option.action === decision.recommended_action ? "پیشنهاد این گزارش" : option.availability === "requires_verified_pilot_and_economics" ? "به شواهد پایلوت و سود نیاز دارد" : option.availability === "requires_human_operational_review" ? "نیازمند بررسی انسانی" : option.availability === "recommended_for_human_review" ? "فقط برای بررسی انسانی" : "در حال حاضر پیشنهاد نمی‌شود"}</span></article>)}</div><small>{decision.limitation}</small></section>;
}

function Readiness({ quality }: { quality: Summary["quality"] }) {
  return <><div className="section-title"><div><p className="eyebrow">DATA READINESS</p><h2>آمادگی داده</h2><p>قبل از تحلیل، کیفیت و ساختار فایل بررسی شده است.</p></div><span className="large-status ready">● {quality.valid ? "داده قابل استفاده است" : "داده نیازمند اصلاح است"}</span></div><div className="readiness-grid"><Metric title="تعداد ردیف" value={faNumber(quality.rows)} hint="ردیف هفتگی فروش" /><Metric title="سری کالا و فروشگاه" value={faNumber(quality.series)} hint="ترکیب‌های قابل تحلیل" /><Metric title="ردیف‌های پروموشن" value={faNumber(quality.promotion_rows)} hint="پرچم پروموشن ثبت شده" /><Metric title="تکرار در دانه داده" value={faNumber(quality.duplicate_grain_rows)} hint="باید صفر باشد" good={quality.duplicate_grain_rows === 0} /></div><article className="panel checklist"><h3>نتیجه کنترل‌های اصلی</h3><div className="check-row"><span className="check good">✓</span><div><strong>دانه داده یکتا است</strong><p>هر ردیف برای یک هفته، فروشگاه و کالا ثبت شده است.</p></div><b>{faNumber(quality.duplicate_grain_rows)} تکرار</b></div><div className="check-row"><span className="check good">✓</span><div><strong>بازه زمانی مشخص است</strong><p>{quality.date_min} تا {quality.date_max}</p></div><b>تأیید شد</b></div></article></>;
}

function Metric({ title, value, hint, good = false }: { title: string; value: string; hint: string; good?: boolean }) { return <article className="metric-card"><span>{title}</span><strong>{value}</strong><em className={good ? "positive" : "neutral"}>{hint}</em></article>; }

function Promotion({ audit, warnings, trend, onDownload }: { audit: Summary["audit"]; warnings: WarningPresentation[]; trend: Array<TrendPoint & { label: string }>; onDownload: () => void }) {
  const intervalDiagnostics = audit.baseline_interval_diagnostics;
  return <>
    <div className="section-title"><div><h2>ممیزی پروموشن</h2><p>فروشگاه {audit.store_id} · کالا {audit.upc} · {audit.start_date} تا {audit.end_date}</p></div><span className="large-status amber">{recommendationLabel(audit.recommendation)}</span></div>
    <section className="audit-layout"><article className="panel"><h3>فروش این رویداد</h3><div className="audit-numbers"><Metric title="فروش مشاهده‌شده" value={faNumber(audit.observed_units)} hint="واحد" /><Metric title="خط مبنا" value={faNumber(audit.baseline_units.point)} hint={`دامنه ${faNumber(audit.baseline_units.lower)} تا ${faNumber(audit.baseline_units.upper)}`} /><Metric title="تفاوت" value={faNumber(audit.estimated_units_difference_vs_baseline.point)} hint="واحد نسبت به مبنا" /></div><p className="explanation">{rationaleLabel(audit.recommendation)}</p>
      {intervalDiagnostics && <div className="notice"><span className="notice-icon">i</span><div><strong>دامنهٔ تجربی برای بررسی</strong><p>این دامنه فاصلهٔ اطمینان نیست. بر پایهٔ {faNumber(intervalDiagnostics.empirical_residual_pairs)} جفت هفتهٔ متوالی محاسبه شده؛ آخرین هفتهٔ مبنا {intervalDiagnostics.last_baseline_date} و فاصله تا شروع کمپین {faNumber(intervalDiagnostics.weeks_from_last_baseline_to_event)} هفته است.{intervalDiagnostics.fallback_used ? " چون جفت هفتگی معتبری نبود، پهنای دامنه از آخرین فروش مشاهده‌شده گرفته شده است." : ""} این کمپین {faNumber(intervalDiagnostics.campaign_duration_weeks)} هفته بوده و در تاریخچه {faNumber(intervalDiagnostics.prior_promotion_weeks_in_history)} هفتهٔ پروموشنی پیشین ثبت شده است.</p></div></div>}
      <h3>پیش از کمپین، هنگام اجرا و پس از آن</h3><div className="table-scroll"><table><thead><tr><th>دوره</th><th>هفته موجود / لازم</th><th>کل فروش</th><th>میانگین هفتگی</th></tr></thead><tbody>{([["قبل", audit.pre_window], ["حین", audit.during_window], ["بعد", audit.post_window]] as [string, WindowSummary][]).map(([label, window]) => <tr key={label}><td>{label}</td><td>{faNumber(window.observed_weeks)} / {faNumber(window.requested_weeks)}</td><td>{faNumber(window.total_units)}</td><td>{window.mean_units === null ? "نامشخص" : faNumber(window.mean_units, 1)}</td></tr>)}</tbody></table></div>
    </article><aside className="panel"><h3>هشدارها و محدودیت‌ها</h3>{warnings.map((warning, index) => <div className="warning-row" key={`${warning.code}-${index}`}><div><strong>{warning.title}</strong><p>{warning.explanation}</p><small>{warning.severity_label} · {warning.next_action}</small><code>{warning.code}</code></div></div>)}<button className="primary full" onClick={onDownload}>دریافت PDF گزارش</button></aside></section>
    <section className="panel"><h3>کالاهای هم‌دسته</h3><p>{audit.cannibalization.status === "no_eligible_neighbors" ? "کالای هم‌دسته‌ای با دادهٔ کامل و شرایط مقایسه پیدا نشد." : audit.cannibalization.eligible_neighbor_count === 0 ? "غربالگری هم‌دسته برای این گزارش انجام نشد." : `${faNumber(audit.cannibalization.eligible_neighbor_count)} کالای هم‌دسته با دادهٔ کافی بررسی شد.`}</p>{audit.cannibalization.candidates.length === 0 ? <p>{audit.cannibalization.status === "no_candidates" ? "کالاهای واجد شرایط بودند، اما افتی مطابق آستانهٔ غربالگری دیده نشد؛ نبود هم‌خوری فروش اثبات نشده است." : "به‌دلیل نبود کالای واجد شرایط، نتیجه‌ای دربارهٔ هم‌خوری نمی‌توان گرفت."}</p> : <div className="table-scroll"><table><thead><tr><th>کالای کمپین</th><th>کالای هم‌دسته</th><th>تغییر هفتگی کمپین</th><th>تغییر هفتگی هم‌دسته</th><th>سطح شواهد</th></tr></thead><tbody>{audit.cannibalization.candidates.map((candidate) => <tr key={candidate.upc}><td>{audit.upc}</td><td>{candidate.upc}</td><td>{candidate.focal_units_change_per_week === null ? "نامشخص" : faNumber(candidate.focal_units_change_per_week, 1)}</td><td>{faNumber(candidate.observed_units_change_per_week, 1)}</td><td>مشاهده‌ای؛ رابطهٔ علّی اثبات نشده</td></tr>)}</tbody></table></div>}</section>
    <section className="panel"><h3>فروش هفتگی قابل بررسی</h3><div className="raw-table"><div className="raw-header"><span>هفته</span><span>فروش</span><span>وضعیت</span></div>{trend.map((point) => <div className="raw-row" key={point.week_end_date}><span>{point.week_end_date}</span><strong>{faNumber(point.units)}</strong><span>{point.promotion_flag ? "پروموشن" : "عادی"}</span></div>)}</div></section>
  </>;
}
