import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.STUDIO_E2E_PORT ?? 15175);
const devPort = Number(process.env.STUDIO_DEV_E2E_PORT ?? 15176);
const rawChunkDelayMs = Number(process.env.STUDIO_E2E_CHUNK_DELAY_MS ?? "0");
const chunkDelayMs = Number.isFinite(rawChunkDelayMs) && rawChunkDelayMs > 0 ? rawChunkDelayMs : 0;
const baseURL = process.env.STUDIO_E2E_BASE_URL ?? `http://127.0.0.1:${port}`;
const devBaseURL = process.env.STUDIO_DEV_E2E_BASE_URL ?? `http://127.0.0.1:${devPort}`;

process.env.STUDIO_DEV_E2E_BASE_URL = devBaseURL;

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: chunkDelayMs > 0 ? Math.max(90_000, 30_000 + chunkDelayMs * 40) : 30_000,
  expect: {
    timeout: chunkDelayMs > 0 ? Math.max(20_000, 5_000 + chunkDelayMs * 8) : 5_000,
  },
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
    : [
        {
          command: "node scripts/serve-dist.mjs",
          url: `${baseURL}/login`,
          reuseExistingServer: false,
          env: {
            STUDIO_E2E_PORT: String(port),
          },
        },
        {
          command: `npx vite --host 127.0.0.1 --port ${devPort} --strictPort`,
          url: `${devBaseURL}/dev/components`,
          reuseExistingServer: false,
          env: {
            STUDIO_DEV_PORT: String(devPort),
          },
        },
      ],
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], channel: "chromium" },
    },
  ],
});
