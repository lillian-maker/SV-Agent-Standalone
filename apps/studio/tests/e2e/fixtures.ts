import { test as base, expect, type Page } from "@playwright/test";

const chunkDelayMs = Number(process.env.STUDIO_E2E_CHUNK_DELAY_MS ?? "0");

export const test = base.extend({
  page: async ({ page }, use) => {
    if (Number.isFinite(chunkDelayMs) && chunkDelayMs > 0) {
      await page.route("**/_studio/*.js", async (route) => {
        const url = route.request().url();
        if (/\/_studio\/index-[^/]+\.js(?:$|\?)/.test(url)) {
          await route.fallback();
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, chunkDelayMs));
        if (page.isClosed()) return;
        try {
          await route.fallback();
        } catch {
          // Ignore teardown errors when a test finishes while a delayed chunk is still in flight.
        }
      });
    }
    // eslint-disable-next-line react-hooks/rules-of-hooks
    await use(page);
  },
});

export { expect, type Page };
