import { expect, test } from "@playwright/test";

const warningPresentations = [
  {
    code: "FORWARD_BUY_RISK",
    severity: "blocking",
    severity_label: "مسدودکننده",
    title: "افت فروش پس از کمپین دیده شده",
    explanation: "فروش پس از رویداد از حد سیاست کمتر است؛ این الگو جابه‌جایی خرید را ثابت نمی‌کند.",
    next_action: "افت را با موجودی و قیمت بررسی کنید و فروش افزایشی قطعی تلقی نکنید.",
  },
  {
    code: "OBSERVATIONAL_ONLY",
    severity: "warning",
    severity_label: "هشدار",
    title: "مقایسه مشاهده‌ای است",
    explanation: "اختلاف فروش اثر خود پروموشن را ثابت نمی‌کند.",
    next_action: "یک گروه مقایسه یا آزمون کنترل‌شده طراحی کنید.",
  },
];

const report = {
  report_id: "rpt_manager",
  dataset_id: "dataset-manager",
  status: "ready",
  progress: 100,
  result: {
    quality: {
      valid: true, rows: 100, series: 1, promotion_rows: 2, duplicate_grain_rows: 0,
      date_min: "2024-01-01", date_max: "2024-06-01", warnings: [],
    },
    audit: {
      audit_id: "event-1", store_id: "store-1", upc: "sku-1",
      start_date: "2024-04-01", end_date: "2024-04-08", duration_weeks: 2,
      observed_units: 130,
      baseline_units: { point: 120, lower: 100, upper: 140 },
      estimated_units_difference_vs_baseline: { point: 10, lower: -20, upper: 40 },
      recommendation: "needs_more_evidence", recommendation_rationale: "interval crosses zero",
      claim_language: "observational", warnings: [
        { code: "OBSERVATIONAL_ONLY", severity: "warning", message: "observational" },
        { code: "FORWARD_BUY_RISK", severity: "blocking", message: "post decline" },
      ],
      pre_window: { requested_weeks: 4, observed_weeks: 4, total_units: 160, mean_units: 40, promotion_weeks: 0 },
      during_window: { requested_weeks: 2, observed_weeks: 2, total_units: 130, mean_units: 65, promotion_weeks: 2 },
      post_window: { requested_weeks: 4, observed_weeks: 4, total_units: 100, mean_units: 25, promotion_weeks: 0 },
      cannibalization: { status: "not_assessed", eligible_neighbor_count: 0, limitation: "not assessed", candidates: [] },
    },
    decision_support: {
      recommended_action: "more_testing", label: "آزمایش بیشتر؛ هنوز برای تکرار زود است",
      explanation: "فاصله اطمینان جهت را روشن نمی‌کند.", evidence_basis: "test", limitation: "test",
      options: [],
    },
    warning_presentations: warningPresentations,
    trend: [],
  },
};

test("prioritizes blocking promotion warnings and shows their manager action", async ({ page }) => {
  await page.route("**/v1/reports/rpt_manager", (route) => route.fulfill({ json: report }));
  await page.goto("/?report=rpt_manager");

  await expect(page.locator(".finding-list .finding").first()).toContainText("افت فروش پس از کمپین");
  await expect(page.locator(".finding-list .finding").first()).toContainText("این الگو جابه‌جایی خرید را ثابت نمی‌کند");
  await page.getByRole("button", { name: "جزئیات و محدودیت‌ها" }).click();
  await expect(page.locator(".warning-row").first()).toContainText("مسدودکننده");
  await expect(page.locator(".warning-row").first()).toContainText("فروش افزایشی قطعی تلقی نکنید");
  await expect(page.locator(".warning-row code").first()).toHaveText("FORWARD_BUY_RISK");
});
