import { expect, test, type Page } from "@playwright/test";

/**
 * Browser tests for the standalone shop-floor client.
 *
 * These exist for one requirement in particular: "the Production Status / Raw
 * Material Availability panel must update in real time when another operator
 * records production concurrently, with no manual refresh." That cannot be proven
 * server-side -- it needs two real browser sessions and no reload -- so it is
 * proven here.
 *
 * Run against the built bundle served by Frappe (same origin as the API):
 *   yarn build && yarn e2e
 */

const BASE = process.env.SHOPFLOOR_URL ?? "http://localhost:8007/assets/outpost_ops/shopfloor/index.html";
// SHOPFLOOR_API_URL, not FRAPPE_URL: the generic name is commonly already set
// in a Frappe developer's shell and pointed at a different bench.
const API = process.env.SHOPFLOOR_API_URL ?? "http://localhost:8007";
const PASSWORD = process.env.SHOPFLOOR_PASSWORD ?? "OutpostOps@2026";

const OPERATOR_ONE = "operator1@sunrise.test";
const OPERATOR_TWO = "operator2@sunrise.test";

async function signIn(page: Page, user: string) {
  await page.goto(BASE);
  await page.getByLabel("Email").fill(user);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("searchbox")).toBeVisible({ timeout: 15_000 });
}

/** Open the first work order that still has something left to produce. */
async function openWorkOrderWithPendingQty(page: Page): Promise<string> {
  const card = page.locator(".wo-card").first();
  await expect(card).toBeVisible({ timeout: 15_000 });
  const name = (await card.locator(".wo-name").innerText()).trim();
  await card.click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  return name;
}

test.describe("shop floor client", () => {
  test("signs in and lists work orders with live progress", async ({ page }) => {
    await signIn(page, OPERATOR_ONE);

    await expect(page.locator(".wo-card").first()).toBeVisible();
    // The connection indicator proves the socket handshake succeeded.
    await expect(page.locator(".conn-connected")).toBeVisible({ timeout: 15_000 });

    const card = page.locator(".wo-card").first();
    await expect(card.getByText("Planned")).toBeVisible();
    await expect(card.getByText("Produced")).toBeVisible();
    await expect(card.getByText("Pending")).toBeVisible();
  });

  test("reserves a batch before production and shows a printable label", async ({ page }) => {
    await signIn(page, OPERATOR_ONE);
    await openWorkOrderWithPendingQty(page);

    const reserve = page.getByRole("button", { name: "Reserve batch" });
    if (await reserve.isVisible()) {
      await page.locator('.inline-form input[type="number"]').fill("5");
      await reserve.click();
      await expect(page.getByText("Batch reserved", { exact: false })).toBeVisible({ timeout: 15_000 });
    }

    // The label is available while produced qty is still zero -- the whole point.
    await page.locator(".batch-list button", { hasText: "Label" }).first().click();

    const modal = page.locator(".modal");
    await expect(modal.getByRole("heading", { name: "Batch label" })).toBeVisible();
    await expect(modal.locator(".label-qr svg")).toBeVisible();
    await expect(modal.getByText("Mfg date")).toBeVisible();
    await expect(modal.getByText("Expiry")).toBeVisible();
    await expect(modal.locator(".label-fields dd").first()).not.toBeEmpty();
  });

  test("shows the server's refusal instead of trusting its own limits", async ({ page }) => {
    await signIn(page, OPERATOR_ONE);
    await openWorkOrderWithPendingQty(page);

    // The form's own `max` is only a hint, and it goes stale the moment another
    // operator produces. Stripping it simulates exactly that, and the request must
    // still be refused -- by the server, with the server's message.
    await page.locator(".form-grid input").first().evaluate((input) => {
      input.removeAttribute("max");
    });
    await page.locator(".form-grid input").first().fill("999999");
    await page.getByRole("button", { name: "Record production" }).click();

    const error = page.locator(".alert-error");
    await expect(error).toBeVisible({ timeout: 15_000 });
    await expect(error).toContainText(/remain on Work Order|reserved|Batch/i);
  });

  test("second operator's production appears without a refresh", async ({ browser }) => {
    // Two independent browser contexts = two independent sessions, like two tablets.
    const watcher = await browser.newContext();
    const recorder = await browser.newContext();
    const watcherPage = await watcher.newPage();
    const recorderPage = await recorder.newPage();

    try {
      await signIn(watcherPage, OPERATOR_ONE);
      const workOrder = await openWorkOrderWithPendingQty(watcherPage);
      await expect(watcherPage.locator(".conn-connected")).toBeVisible({ timeout: 15_000 });

      const producedBefore = Number(
        await watcherPage.locator(".metrics-strip div", { hasText: "Produced" }).locator(".metric-value").innerText(),
      );

      // The other operator works through the API, exactly as their tablet would.
      // `recorder.request` shares the browser context's cookie jar, so these calls
      // are made as the signed-in second operator.
      await signIn(recorderPage, OPERATOR_TWO);

      const bootstrap = await recorder.request.get(
        `${API}/api/method/outpost_ops.shopfloor.api.get_session_context`,
      );
      const csrf = (await bootstrap.json()).message.csrf_token as string;

      const post = (method: string, data: Record<string, unknown>) =>
        recorder.request.post(`${API}/api/method/${method}`, {
          headers: { "X-Frappe-CSRF-Token": csrf },
          data,
        });

      await post("outpost_ops.batch_ops.api.assign_batch", { work_order: workOrder, qty: 2 });
      await post("outpost_ops.shopfloor.api.start_production", { work_order: workOrder });
      const recorded = await post("outpost_ops.shopfloor.api.record_production", {
        work_order: workOrder,
        qty: 2,
      });

      expect(recorded.ok(), `record_production failed: ${await recorded.text()}`).toBeTruthy();

      // No reload, no click: the watcher must repaint on its own.
      await expect(async () => {
        const produced = Number(
          await watcherPage
            .locator(".metrics-strip div", { hasText: "Produced" })
            .locator(".metric-value")
            .innerText(),
        );
        expect(produced).toBeGreaterThan(producedBefore);
      }).toPass({ timeout: 20_000 });

      // And it says who did it.
      await expect(watcherPage.locator(".alert-info")).toContainText(OPERATOR_TWO);
    } finally {
      await watcher.close();
      await recorder.close();
    }
  });
});
