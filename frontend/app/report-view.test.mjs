import test from "node:test";
import assert from "node:assert/strict";
import { reportHref, isRetailResult, directionText, goalText, experimentNarrative, reportFormValues, createOperationGate, abortableDelay } from "./report-view.mjs";

const comparison = { treatment_arm: "Mens E-Mail", control_arm: "No E-Mail", contrast_type: "treatment_vs_control", statistical_direction_status: "positive_evidence_vs_zero", business_goal_status: "inconclusive_vs_goal" };
const validRetailResult = {
  trend: [{ week_end_date: "2024-01-01", units: 3, promotion_flag: 0 }],
  audit: {
    audit_id: "event-1", store_id: "1", upc: "10", start_date: "2024-01-08", end_date: "2024-01-15", duration_weeks: 2,
    observed_units: 11,
    baseline_units: { point: 10, lower: 8, upper: 12 },
    estimated_units_difference_vs_baseline: { point: 1, lower: -1, upper: 3 },
    recommendation: "needs_more_evidence",
    warnings: [],
    pre_window: { requested_weeks: 4, observed_weeks: 4, total_units: 20, mean_units: 5 },
    during_window: { requested_weeks: 2, observed_weeks: 2, total_units: 11, mean_units: 5.5 },
    post_window: { requested_weeks: 4, observed_weeks: 4, total_units: 18, mean_units: 4.5 },
    cannibalization: { status: "not_assessed", eligible_neighbor_count: 0, limitation: "not assessed", candidates: [] },
  },
  quality: { valid: true, rows: 10, series: 1, promotion_rows: 2, duplicate_grain_rows: 0, columns: [], warnings: [], date_min: "2024-01-01", date_max: "2024-02-01" },
  decision_support: { recommended_action: "more_testing", label: "آزمایش بیشتر", explanation: "بررسی", evidence_basis: "test", limitation: "test", options: [] },
};
for (const window of [validRetailResult.audit.pre_window, validRetailResult.audit.during_window, validRetailResult.audit.post_window]) window.promotion_weeks = 0;

test("routes experiment, retail, and legacy IDs without treating an experiment as a trend", () => {
  assert.equal(reportHref({report_id:"rpt_A",analysis_type:"randomized_experiment"}), "/experiments?report=rpt_A");
  assert.equal(reportHref({report_id:"rpt_B"}), "/?report=rpt_B");
  assert.equal(reportHref({report_id:"a&b",result:{benchmark:"hillstrom-email-analytics-2008"}}), "/experiments?report=a%26b");
  assert.equal(isRetailResult({benchmark:"hillstrom-email-analytics-2008"}), false);
  assert.equal(isRetailResult(validRetailResult),true);
  assert.equal(isRetailResult({...validRetailResult, trend:"broken"}),false);
  assert.equal(isRetailResult({...validRetailResult, audit:{...validRetailResult.audit, baseline_units:{point:1,lower:2,upper:3}}}),false);
  assert.equal(isRetailResult({...validRetailResult, trend:[...validRetailResult.trend,{...validRetailResult.trend[0]}]}),false);
  assert.equal(isRetailResult({...validRetailResult, audit:{...validRetailResult.audit,start_date:"2024-02-31"}}),false);
});

test("new report operations cancel stale work and only the active token can commit", async () => {
  const gate = createOperationGate();
  const first = gate.begin();
  const second = gate.begin();
  assert.equal(first.signal.aborted, true);
  assert.equal(gate.isCurrent(first.id), false);
  assert.equal(gate.isCurrent(second.id), true);
  gate.cancel();
  assert.equal(second.signal.aborted, true);
  assert.equal(gate.isCurrent(second.id), false);
  await assert.rejects(abortableDelay(1000, second.signal), { name: "AbortError" });
});

test("positive change never silently becomes successful commercial goal", () => {
  assert.match(directionText(comparison,"spend"), /افزایش/);
  assert.equal(goalText(comparison,true),"رسیدن به هدف هنوز روشن نیست");
  for (const [status,expected] of [["goal_supported","به هدف تعیین‌شده رسیده"],["goal_not_supported","به هدف تعیین‌شده نرسیده"],["insufficient_sample","نمونه برای بررسی هدف کافی نیست"]]) {
    assert.equal(goalText({...comparison,business_goal_status:status},true),expected);
  }
  assert.equal(goalText(comparison,false),"هدف تجاری تعیین نشده");
  assert.equal(goalText({...comparison,contrast_type:"treatment_vs_treatment"},true),"هدف تجاری برای مقایسهٔ مستقیم تعریف نشده");
});

test("narrative follows actual outcome and direct comparison, not fixed spend copy", () => {
  const summary={primary_outcome:{name:"conversion",business_goal_configured:false},comparisons:[comparison,{...comparison,control_arm:"Womens E-Mail",contrast_type:"treatment_vs_treatment"}]};
  assert.match(experimentNarrative(summary),/نرخ خرید/);
  assert.match(experimentNarrative(summary),/نسخهٔ اول بالاتر است/);
  assert.doesNotMatch(experimentNarrative(summary),/درآمد/);
  assert.equal(directionText({...comparison,statistical_direction_status:"negative_evidence_vs_zero"},"visit"),"کاهش نرخ بازدید دیده شده");
  assert.equal(directionText({...comparison,statistical_direction_status:"insufficient_sample"},"spend"),"تعداد نمونه برای قضاوت کافی نیست");
});

test("restores all persisted assumptions including zero and clears old finances", () => {
  const report={configuration:{analysis:{primary_outcome:"spend",minimum_effect_per_person:0,financial_assumptions:{common_contribution_margin:0.3,margin_source:"margin",mens_campaign_cost_per_1000:0,mens_cost_source:"mens",womens_campaign_cost_per_1000:60,womens_cost_source:"womens"}}}};
  assert.deepEqual(reportFormValues(report), {outcome:"spend",threshold:"0",marginPercent:"30",marginSource:"margin",mensCost:"0",mensCostSource:"mens",womensCost:"60",womensCostSource:"womens"});
  const legacy=reportFormValues({result:{primary_outcome:{name:"visit",minimum_effect_per_person:0.01}}});
  assert.equal(legacy.outcome,"visit"); assert.equal(legacy.threshold,"0.01");
  assert.equal(legacy.marginSource,""); assert.equal(legacy.mensCost,"");
});
