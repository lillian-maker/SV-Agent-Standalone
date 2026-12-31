import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.STUDIO_VISUAL_PORT ?? 15275);
const devPort = Number(process.env.STUDIO_VISUAL_DEV_PORT ?? 15276);
const baseURL = process.env.STUDIO_VISUAL_BASE_URL ?? `http://127.0.0.1:${port}`;
const devBaseURL = process.env.STUDIO_VISUAL_DEV_BASE_URL ?? `http://127.0.0.1:${devPort}`;

process.env.STUDIO_VISUAL_DEV_BASE_URL = devBaseURL;

export default defineConfig({
  testDir: "./tests/visual",
  snapshotPathTemplate: "{testDir}/__snapshots__/{testFilePath}/{arg}{ext}",
  forbidOnly: true,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ["list"],
    ["json", { outputFile: "test-results/visual-report.json" }],
  ],
  expect: {
    toHaveScreenshot: {
      animations: "disabled",
      scale: "css",
      maxDiffPixelRatio: 0.015,
    },
  },
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    reducedMotion: "reduce",
  },
  webServer: [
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
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
