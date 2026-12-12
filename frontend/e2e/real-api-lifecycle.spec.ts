import { expect, test } from "@playwright/test";

function weeklyCsv(invalid = false) {
  const lines = ["week_end_date,store_id,upc,units,promotion_flag"];
  for (let week = 0; week < 70; week += 1) {
    const day = new Date(Date.UTC(2023, 0, 1 + week * 7)).toISOString().slice(0, 10);
    const promoted = week === 55 || week === 56;
    const units = invalid ? "not-a-number" : promoted ? 35 : 20 + (week % 3);
    lines.push(`${day},store-e2e,sku-e2e,${units},${promoted ? 1 : 0}`);
  }
  return Buffer.from(`${lines.join("\n")}\n`, "utf8");
}

test("real API: upload, audit, PDF, history, reload, and reject invalid CSV", async ({ page }, testInfo) => {
  const upload = page.locator('input[type="file"]');
  await page.goto("/");
  await upload.setInputFiles({ name: "weekly-retail.csv", mimeType: "text/csv", buffer: weeklyCsv() });
  await page.getByRole("button", { name: "بارگذاری و شناسایی رویدادها" }).click();

  const eventSelect = page.getByLabel("رویداد");
  await expect(eventSelect).toBeVisible({ timeout: 15_000 });
  await expect(eventSelect.locator("option")).not.toHaveCount(0);
  await page.getByRole("button", { name: "ساخت گزارش این رویداد" }).click();
  const eventStrip = page.locator(".event-strip");
  await expect(eventStrip).toBeVisible({ timeout: 30_000 });

  const reportId = (await eventStrip.innerText()).match(/rpt_[a-f0-9]+/)?.[0];
  expect(reportId).toBeTruthy();
  await page.getByRole("button", { name: "ممیزی پروموشن" }).click();
  const popupPromise = page.waitForEvent("popup");
  const pdfResponsePromise = page.context().waitForEvent(
    "response",
    (response) => response.url().includes(`/v1/reports/${reportId}/pdf`),
  );
  await page.getByRole("button", { name: "دریافت PDF گزارش" }).click();
  const [popup, pdfResponse] = await Promise.all([popupPromise, pdfResponsePromise]);
  expect(pdfResponse.status()).toBe(200);
  expect(pdfResponse.headers()["content-type"]).toContain("application/pdf");
  expect(pdfResponse.headers()["content-disposition"]).toContain(`${reportId}.pdf`);
  await popup.close();

  await page.getByRole("button", { name: "گزارش‌های ذخیره‌شده" }).click();
  const savedReport = page.locator(".report-history-row").filter({ hasText: reportId! });
  await expect(savedReport).toBeVisible();
  await expect(savedReport.getByRole("link", { name: "باز کردن گزارش" })).toHaveAttribute("href", `/?report=${reportId}`);
  await page.reload();
  await expect(page.getByRole("heading", { name: "نمای کلی عملکرد پروموشن" })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("real-api-dashboard.png"), fullPage: true });

  await page.getByRole("button", { name: "فایل جدید" }).click();
  await upload.setInputFiles({ name: "invalid-weekly.csv", mimeType: "text/csv", buffer: weeklyCsv(true) });
  await page.getByRole("button", { name: "بارگذاری و شناسایی رویدادها" }).click();
  await expect(page.locator(".state-card.error[role='alert']")).toContainText("کنترل کیفیت", { timeout: 15_000 });
});
