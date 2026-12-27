import type { Page } from "@playwright/test";

export const E2E_OIDC_PORT = process.env.E2E_OIDC_PORT ?? "8090";
export const E2E_BILLING_ACCOUNT_ID =
  process.env.E2E_BILLING_ACCOUNT_ID ?? "22222222-2222-4222-8222-222222222222";
export const E2E_OIDC_BASE_URL =
  process.env.E2E_OIDC_BASE_URL ?? `http://127.0.0.1:${E2E_OIDC_PORT}`;
export const E2E_OPS_BASE_PATH = (process.env.E2E_OPS_BASE_PATH ?? "/ops").replace(/\/+$/, "");

export function opsPath(routePath: string): string {
  const normalized = routePath.startsWith("/") ? routePath : `/${routePath}`;
  return `${E2E_OPS_BASE_PATH}${normalized}`;
}

export async function mintE2eBearerToken(): Promise<string> {
  const response = await fetch(`${E2E_OIDC_BASE_URL}/dev/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sub: "dev-e2e-sub",
      email: "dev-e2e@example.test",
      email_verified: true,
      scope: "desktop.commerce.read desktop.store desktop.governance.write",
    }),
  });
  if (!response.ok) {
    throw new Error(`Failed to mint E2E dev OIDC token: HTTP ${response.status}`);
  }
  const data = (await response.json()) as { access_token: string };
  return data.access_token;
}

export async function getE2eAuthHeaders(): Promise<Record<string, string>> {
  const token = await mintE2eBearerToken();
  return {
    Authorization: `Bearer ${token}`,
    "X-Billing-Account": E2E_BILLING_ACCOUNT_ID,
  };
}

export async function injectAccessToken(
  page: Page,
  token?: string,
  billingAccountId: string = E2E_BILLING_ACCOUNT_ID,
): Promise<void> {
  const bearer = token ?? (await mintE2eBearerToken());
  await page.addInitScript(
    ({ jwtToken, accountId }: { jwtToken: string; accountId: string }) => {
      window.sessionStorage.setItem("product-video-workbench.bearer-token", jwtToken);
      window.sessionStorage.setItem("product-video-workbench.billing-account-id", accountId);
    },
    { jwtToken: bearer, accountId: billingAccountId },
  );
}
