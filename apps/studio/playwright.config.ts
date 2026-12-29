import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.STUDIO_E2E_PORT ?? 15175);
const baseURL = process.env.STUDIO_E2E_BASE_URL ?? `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests/e2e",
  forbidOnly: true,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ["list"],
    ["html", { open: "never" }],
    ["json", { outputFile: "test-results/e2e-report.json" }],
  ],
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: process.env.STUDIO_E2E_BASE_URL
    ? undefined
    : {
        command: "node scripts/serve-dist.mjs",
        url: `${baseURL}/login`,
        reuseExistingServer: false,
        env: {
          STUDIO_E2E_PORT: String(port),
        },
      },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], channel: "chromium" },
    },
  ],
});
