import { defineConfig } from "@playwright/test";

const port = Number(process.env.E2E_FRONTEND_PORT ?? 5187);

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.pw.mjs",
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  retries: process.env.CI ? 1 : 0,
  outputDir: "../logs/e2e-results",
  reporter: [["list"], ["html", { outputFolder: "../logs/e2e-report", open: "never" }]],
  globalSetup: "./e2e/global-setup.mjs",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1440, height: 1000 },
    channel: process.env.E2E_BROWSER_CHANNEL || undefined,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
