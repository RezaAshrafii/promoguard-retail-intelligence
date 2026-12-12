import { expect, test } from "@playwright/test";
import { retailReport } from "./fixtures/retail-report";
export { retailReport } from "./fixtures/retail-report";

test("prioritizes blocking promotion warnings and shows their manager action", async ({ page }) => {
  await page.route("**/v1/reports/rpt_manager", (route) => route.fulfill({ json: retailReport }));
  await page.goto("/?report=rpt_manager");

  await expect(page.locator(".finding-list .finding").first()).toContainText("افت فروش پس از کمپین");
  await expect(page.locator(".finding-list .finding").first()).toContainText("این الگو جابه‌جایی خرید را ثابت نمی‌کند");
  await page.getByRole("button", { name: /جزئیات و محدودیت‌ها/ }).click();
  await expect(page.locator(".warning-row").first()).toContainText("مسدودکننده");
  await expect(page.locator(".warning-row").first()).toContainText("فروش افزایشی قطعی تلقی نکنید");
  await expect(page.locator(".warning-row code").first()).toHaveText("FORWARD_BUY_RISK");
});
