import { expect, test } from "@playwright/test";

/**
 * Captures the screenshots used in the documentation. Not an assertion suite --
 * run it when the UI changes:
 *   yarn e2e --grep screenshots
 */

const BASE = process.env.SHOPFLOOR_URL ?? "http://localhost:8007/assets/outpost_ops/shopfloor/index.html";
const PASSWORD = process.env.SHOPFLOOR_PASSWORD ?? "OutpostOps@2026";
const OUT = "../outpost_ops/docs/screenshots";

test.describe("screenshots", () => {
  test("capture the shop-floor screens", async ({ page }) => {
    await page.goto(BASE);
    await page.screenshot({ path: `${OUT}/01-login.png` });

    await page.getByLabel("Email").fill("operator1@sunrise.test");
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();

    await expect(page.locator(".wo-card").first()).toBeVisible({ timeout: 15_000 });
    await expect(page.locator(".conn-connected")).toBeVisible({ timeout: 15_000 });
    await page.screenshot({ path: `${OUT}/02-work-orders.png` });

    await page.locator(".wo-card").first().click();
    await expect(page.locator(".metrics-strip")).toBeVisible();
    await page.screenshot({ path: `${OUT}/03-work-order.png`, fullPage: true });

    const label = page.locator(".batch-list button", { hasText: "Label" }).first();
    if (await label.isVisible()) {
      await label.click();
      await expect(page.locator(".modal .label-qr svg")).toBeVisible();
      await page.screenshot({ path: `${OUT}/04-batch-label.png` });
    }
  });
});
