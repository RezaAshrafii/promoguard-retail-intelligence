import { expect, test } from "@playwright/test";
import { retailReport } from "./fixtures/retail-report";

function reportWithId(id: string, upc: string) {
  return {
    ...retailReport,
    report_id: id,
    result: {
      ...retailReport.result,
      audit: { ...retailReport.result.audit, upc },
    },
  };
}

test("a delayed older report cannot overwrite the report opened later", async ({ page }) => {
  await page.route("**/v1/reports/rpt_a", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1200));
    try {
      await route.fulfill({ json: reportWithId("rpt_a", "SKU-A") });
    } catch {
      // The app should cancel this request when report B becomes the active operation.
    }
  });
  await page.route("**/v1/reports/rpt_b", (route) => route.fulfill({ json: reportWithId("rpt_b", "SKU-B") }));
  await page.route("**/v1/reports", (route) => route.fulfill({
    json: { reports: [reportWithId("rpt_a", "SKU-A"), reportWithId("rpt_b", "SKU-B")] },
  }));

  await page.goto("/?report=rpt_a");
  await page.getByRole("button", { name: /گزارش‌های ذخیره‌شده/ }).click();
  await page.locator('a[href="/?report=rpt_b"]').click();
  await expect(page.locator(".event-strip")).toContainText("SKU-B");
  await page.waitForTimeout(1400);
  await expect(page.locator(".event-strip")).toContainText("SKU-B");
  await expect(page).toHaveURL(/report=rpt_b/);
});

test("history refresh failure stays separate from a successfully opened report", async ({ page }) => {
  await page.route("**/v1/reports/rpt_manager", (route) => route.fulfill({ json: retailReport }));
  await page.route("**/v1/reports", (route) => route.fulfill({ status: 503, json: { detail: "history unavailable" } }));
  await page.goto("/?report=rpt_manager");

  await expect(page.getByRole("heading", { name: "نمای کلی عملکرد پروموشن" })).toBeVisible();
  await expect(page.locator(".state-card.error")).toHaveCount(0);
  await page.getByRole("button", { name: /گزارش‌های ذخیره‌شده/ }).click();
  await expect(page.locator(".history-error")).toContainText("فهرست گزارش‌ها به‌روز نشد");
  await expect(page.locator(".state-card.error")).toHaveCount(0);
});

test("bad historical retail payload has actionable recovery and does not render a blank page", async ({ page }) => {
  const broken = reportWithId("rpt_broken", "SKU-X");
  broken.result.trend = "not-an-array" as unknown as typeof broken.result.trend;
  await page.route("**/v1/reports/rpt_broken", (route) => route.fulfill({ json: broken }));
  await page.route("**/v1/reports", (route) => route.fulfill({ json: { reports: [] } }));
  await page.goto("/?report=rpt_broken");

  await expect(page.locator(".state-card.error")).toContainText("ساختار گزارش با تحلیل خرده‌فروشی سازگار نیست");
  await expect(page.getByRole("heading", { name: "نمای کلی عملکرد پروموشن" })).toBeVisible();
});

test("dashboard fits phone and desktop viewports and exposes keyboard focus", async ({ page }) => {
  await page.route("**/v1/reports/rpt_manager", (route) => route.fulfill({ json: retailReport }));
  await page.goto("/?report=rpt_manager");
  await expect(page.getByRole("heading", { name: "نمای کلی عملکرد پروموشن" })).toBeVisible();
  for (const width of [360, 1366]) {
    await page.setViewportSize({ width, height: 900 });
    const dimensions = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      document: document.documentElement.scrollWidth,
    }));
    expect(dimensions.document).toBeLessThanOrEqual(dimensions.viewport);
  }
  await page.keyboard.press("Tab");
  const focus = await page.evaluate(() => {
    const element = document.activeElement;
    return element instanceof HTMLElement ? getComputedStyle(element).outlineWidth : "0px";
  });
  expect(focus).toBe("3px");
});

test("opening a fresh upload clears the prior report ID after report creation fails", async ({ page }) => {
  let oldReportReads = 0;
  await page.route("**/v1/reports/rpt_manager", (route) => {
    oldReportReads += 1;
    return route.fulfill({ json: retailReport });
  });
  await page.route("**/v1/reports", (route) => route.fulfill({ json: { reports: [] } }));
  await page.route("**/v1/datasets", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({ json: { dataset_id: "dataset-new", status: "ready" } });
      return;
    }
    await route.continue();
  });
  await page.route("**/v1/datasets/dataset-new/promotions**", (route) => route.fulfill({
    json: {
      count: 1, returned: 1, offset: 0, limit: 100, has_more: false,
      representative_event_key: '["store-new","sku-new","2024-04-01"]',
      representative_event: null,
      events: [{
        audit_id: "event-new", event_key: '["store-new","sku-new","2024-04-01"]',
        store_id: "store-new", upc: "sku-new", start_date: "2024-04-01", end_date: "2024-04-08",
        duration_weeks: 2, has_pre_promotion_history: true, is_representative: true,
      }],
    },
  }));
  await page.route("**/v1/reports", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({ status: 503, json: { detail: "report creation unavailable" } });
      return;
    }
    await route.fulfill({ json: { reports: [] } });
  });

  await page.goto("/?report=rpt_manager");
  await expect(page.locator(".event-strip")).toContainText("sku-1");
  await page.getByRole("button", { name: "فایل جدید" }).click();
  await page.locator('input[type="file"]').setInputFiles({
    name: "new-sales.csv", mimeType: "text/csv", buffer: Buffer.from("week_end_date,store_id,upc,units,promotion_flag\n"),
  });
  await page.getByRole("button", { name: "بارگذاری و شناسایی رویدادها" }).click();
  await page.getByRole("button", { name: "ساخت گزارش این رویداد" }).click();
  await expect(page.locator(".state-card.error")).toContainText("report creation unavailable");
  await expect(page).not.toHaveURL(/report=rpt_manager/);
  await page.getByRole("button", { name: "بررسی وضعیت" }).click();
  await expect.poll(() => oldReportReads).toBe(1);
});
