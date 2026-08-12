import { defineConfig, devices } from "@playwright/test";

/**
 * Runs against the built bundle served by Frappe, so the test exercises the same
 * same-origin setup as production (no Vite dev server required).
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    ...devices["Desktop Chrome"],
    baseURL: process.env.SHOPFLOOR_API_URL ?? "http://localhost:8007",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    viewport: { width: 1280, height: 900 },
  },
});
