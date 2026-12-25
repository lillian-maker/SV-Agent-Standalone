import type { Page } from "@playwright/test";

export const E2E_ACCESS_TOKEN =
  process.env.E2E_ACCESS_TOKEN ?? "local-dev-access-token";

export async function injectAccessToken(
  page: Page,
  token: string = E2E_ACCESS_TOKEN,
): Promise<void> {
  await page.addInitScript((value: string) => {
    window.sessionStorage.setItem("sv-agent.access-token", value);
  }, token);
}
