import { expect, test } from "@playwright/test";

/**
 * Screenshots of the Desk-side deliverables (HR Central workspace, the batch
 * assignment form, the asset capitalization form). Not an assertion suite -- it
 * documents that the Desk pieces render for a real, non-admin user.
 *
 *   yarn e2e --grep desk
 */

const SITE = process.env.SHOPFLOOR_API_URL ?? "http://localhost:8007";
const PASSWORD = process.env.SHOPFLOOR_PASSWORD ?? "OutpostOps@2026";
const OUT = "../outpost_ops/docs/screenshots";

test.describe("desk", () => {
  test("HR Central workspace renders for an HR Manager", async ({ page }) => {
    await page.goto(`${SITE}/login`);
    await page.fill("#login_email", "hr.manager@sunrise.test");
    await page.fill("#login_password", PASSWORD);
    await page.click("button.btn-login");
    await page.waitForURL(/\/app/, { timeout: 30_000 });

    await page.goto(`${SITE}/app/hr-central`);
    // The dashboard block fetches its numbers, so wait for a tile rather than a
    // fixed delay.
    await expect(page.locator(".hrc-tile").first()).toBeVisible({ timeout: 30_000 });

    const tiles = await page.locator(".hrc-tile").count();
    expect(tiles).toBeGreaterThan(15);
    await expect(page.getByText("Employees", { exact: true })).toBeVisible();
    await expect(page.getByText("Attendance Today")).toBeVisible();

    await page.screenshot({ path: `${OUT}/05-hr-central.png`, fullPage: true });
  });
});
