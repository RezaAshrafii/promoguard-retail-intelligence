// Pure presentation rules shared by the pages and their regression tests.
export function reportHref(report) {
  const experiment = report.analysis_type === "randomized_experiment" || report.result?.benchmark === "hillstrom-email-analytics-2008";
  return `${experiment ? "/experiments" : "/"}?report=${encodeURIComponent(report.report_id)}`;
}

export function isRetailResult(result) {
  const finite = value => typeof value === "number" && Number.isFinite(value);
  const isoDate = value => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)
    && !Number.isNaN(Date.parse(`${value}T00:00:00Z`))
    && new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;
  const interval = value => value && finite(value.point) && finite(value.lower)
    && finite(value.upper) && value.lower <= value.point && value.point <= value.upper;
  const audit = result?.audit;
  const quality = result?.quality;
  const decision = result?.decision_support;
  const trend = result?.trend;
  if (!audit || !quality || !decision || !Array.isArray(trend)) return false;
  if (typeof audit.audit_id !== "string" || typeof audit.store_id !== "string"
    || typeof audit.upc !== "string" || !isoDate(audit.start_date)
    || !isoDate(audit.end_date) || audit.end_date < audit.start_date
    || !finite(audit.duration_weeks) || audit.duration_weeks < 1
    || !finite(audit.observed_units) || !interval(audit.baseline_units)
    || !interval(audit.estimated_units_difference_vs_baseline)
    || !new Set(["candidate_for_controlled_test", "needs_more_evidence", "deprioritize_and_investigate"]).has(audit.recommendation)
    || !Array.isArray(audit.warnings) || !audit.pre_window || !audit.during_window || !audit.post_window
    || !audit.cannibalization) return false;
  for (const warning of audit.warnings) {
    if (!warning || typeof warning.code !== "string"
      || !new Set(["blocking", "warning", "info"]).has(warning.severity)
      || typeof warning.message !== "string") return false;
  }
  for (const window of [audit.pre_window, audit.during_window, audit.post_window]) {
    if (!finite(window.requested_weeks) || !finite(window.observed_weeks)
      || !finite(window.total_units) || !finite(window.promotion_weeks)
      || (window.mean_units !== null && !finite(window.mean_units))) return false;
  }
  if (typeof quality.valid !== "boolean" || !finite(quality.rows)
    || !finite(quality.series) || !finite(quality.promotion_rows)
    || !finite(quality.duplicate_grain_rows) || !Array.isArray(quality.columns)
    || !Array.isArray(quality.warnings)) return false;
  if (!new Set(["repeat", "modify", "more_testing", "deprioritize"]).has(decision.recommended_action)
    || typeof decision.label !== "string" || typeof decision.explanation !== "string"
    || !Array.isArray(decision.options)) return false;
  let previousDate = "";
  for (const point of trend) {
    if (!point || !isoDate(point.week_end_date)
      || point.week_end_date <= previousDate || !finite(point.units) || point.units < 0
      || ![0, 1].includes(point.promotion_flag)) return false;
    previousDate = point.week_end_date;
  }
  return true;
}

export function createOperationGate() {
  let sequence = 0;
  let active = null;
  return {
    begin() {
      active?.controller.abort();
      const controller = new AbortController();
      active = { id: ++sequence, controller };
      return { id: active.id, signal: controller.signal };
    },
    current() {
      return active ? { id: active.id, signal: active.controller.signal } : null;
    },
    isCurrent(id) {
      return active?.id === id && !active.controller.signal.aborted;
    },
    cancel() {
      active?.controller.abort();
      active = null;
      sequence += 1;
    },
  };
}

export function abortableDelay(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Operation aborted", "AbortError"));
      return;
    }
    const timeout = setTimeout(done, milliseconds);
    function done() {
      signal?.removeEventListener("abort", abort);
      resolve();
    }
    function abort() {
      clearTimeout(timeout);
      reject(new DOMException("Operation aborted", "AbortError"));
    }
    signal?.addEventListener("abort", abort, { once: true });
  });
}

export function outcomeLabel(outcome) {
  return outcome === "spend" ? "درآمد ناخالص" : outcome === "conversion" ? "نرخ خرید" : "نرخ بازدید";
}

export function directionText(comparison, outcome) {
  if (comparison.statistical_direction_status === "insufficient_sample") return "تعداد نمونه برای قضاوت کافی نیست";
  const direct = comparison.contrast_type === "treatment_vs_treatment";
  if (comparison.statistical_direction_status === "positive_evidence_vs_zero") return direct ? "نسخهٔ اول بالاتر است" : `افزایش ${outcomeLabel(outcome)} دیده شده`;
  if (comparison.statistical_direction_status === "negative_evidence_vs_zero") return direct ? "نسخهٔ دوم بالاتر است" : `کاهش ${outcomeLabel(outcome)} دیده شده`;
  return direct ? "تفاوت روشن نیست" : "نتیجه هنوز روشن نیست";
}

export function goalText(comparison, configured) {
  if (comparison.contrast_type === "treatment_vs_treatment") return "هدف تجاری برای مقایسهٔ مستقیم تعریف نشده";
  if (comparison.business_goal_status === "insufficient_sample") return "نمونه برای بررسی هدف کافی نیست";
  if (!configured) return "هدف تجاری تعیین نشده";
  const labels = {
    goal_supported: "به هدف تعیین‌شده رسیده",
    goal_not_supported: "به هدف تعیین‌شده نرسیده",
    inconclusive_vs_goal: "رسیدن به هدف هنوز روشن نیست",
  };
  return labels[comparison.business_goal_status] ?? "وضعیت هدف در این گزارش ثبت نشده";
}

export function experimentNarrative(summary) {
  const names = {"Mens E-Mail": "ایمیل محصولات مردانه", "Womens E-Mail": "ایمیل محصولات زنانه", "No E-Mail": "بدون ایمیل"};
  return summary.comparisons.map(item => `${names[item.treatment_arm] ?? item.treatment_arm} در برابر ${names[item.control_arm] ?? item.control_arm}: ${directionText(item, summary.primary_outcome.name)}.${item.contrast_type === "treatment_vs_control" ? ` ${goalText(item, summary.primary_outcome.business_goal_configured)}.` : ""}`).join(" ");
}

export function reportFormValues(report) {
  const config = report.configuration?.analysis ?? {};
  const outcome = config.primary_outcome ?? report.result?.primary_outcome?.name ?? "spend";
  const threshold = config.minimum_effect_per_person ?? report.result?.primary_outcome?.minimum_effect_per_person;
  const financial = config.financial_assumptions;
  return {
    outcome,
    threshold: threshold == null ? "" : String(threshold),
    marginPercent: financial ? String(Number((financial.common_contribution_margin * 100).toPrecision(12))) : "",
    marginSource: financial?.margin_source ?? "",
    mensCost: financial ? String(financial.mens_campaign_cost_per_1000) : "",
    mensCostSource: financial?.mens_cost_source ?? "",
    womensCost: financial ? String(financial.womens_campaign_cost_per_1000) : "",
    womensCostSource: financial?.womens_cost_source ?? "",
  };
}
