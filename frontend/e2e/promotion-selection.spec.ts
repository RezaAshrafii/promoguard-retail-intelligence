import { expect, test } from "@playwright/test";

const representative = {
  audit_id: "same-display-id",
  event_key: "[\"store-later\",\"sku-later\",\"2024-01-08\"]",
  store_id: "store-later",
  upc: "sku-later",
  start_date: "2024-01-08",
  end_date: "2024-01-15",
  duration_weeks: 2,
  has_pre_promotion_history: true,
  is_representative: true,
};

test("selects the eligible event by collision-free key and pages through the event list", async ({ page }) => {
  const submitted: unknown[] = [];
  await page.route("**/v1/reports", (route) => route.fulfill({ json: { reports: [] } }));
  await page.route("**/v1/datasets", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({ json: { dataset_id: "dataset-test", status: "ready" } });
      return;
    }
    await route.continue();
  });
  await page.route("**/v1/datasets/dataset-test/promotions**", async (route) => {
    const url = new URL(route.request().url());
    const offset = Number(url.searchParams.get("offset"));
    if (offset === 0) {
      await route.fulfill({
        json: {
          count: 2,
          returned: 1,
          offset: 0,
          limit: 1,
          has_more: true,
          representative_event_key: representative.event_key,
          representative_event: representative,
          events: [{
            ...representative,
            event_key: "[\"store-first\",\"sku-first\",\"2024-01-01\"]",
            store_id: "store-first",
            upc: "sku-first",
            start_date: "2024-01-01",
            has_pre_promotion_history: false,
            is_representative: false,
          }],
        },
      });
      return;
    }
    await route.fulfill({
      json: {
        count: 2,
        returned: 1,
        offset: 1,
        limit: 1,
        has_more: false,
        representative_event_key: representative.event_key,
        representative_event: representative,
        events: [{
          ...representative,
          event_key: "[\"store-second\",\"sku-second\",\"2024-01-15\"]",
          store_id: "store-second",
          upc: "sku-second",
          start_date: "2024-01-15",
          has_pre_promotion_history: true,
          is_representative: false,
        }],
      },
    });
  });
  await page.route("**/v1/reports", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { reports: [] } });
      return;
    }
    submitted.push(route.request().postDataJSON());
    await route.fulfill({ status: 422, json: { detail: "test-only report stop" } });
  });

  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles({
    name: "panel.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("week_end_date,store_id,upc,units,promotion_flag\n"),
  });
  await page.getByRole("button", { name: "بارگذاری و شناسایی رویدادها" }).click();

  const picker = page.locator(".event-picker select");
  await expect(picker).toHaveValue(representative.event_key);
  await expect(picker.locator("option").first()).toHaveAttribute("disabled", "");
  await page.getByRole("button", { name: "صفحهٔ بعد" }).click();
  await expect(picker).toHaveValue("[\"store-second\",\"sku-second\",\"2024-01-15\"]");
  await page.getByRole("button", { name: "ساخت گزارش این رویداد" }).click();
  await expect(page.getByText("test-only report stop")).toBeVisible();
  expect(submitted).toEqual([{
    dataset_id: "dataset-test",
    store_id: "store-second",
    upc: "sku-second",
    start_date: "2024-01-15",
  }]);
});
