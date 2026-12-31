import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { I18nProvider } from "../../../i18n/I18nContext";
import { LoginPage } from "../LoginPage";

function LocationProbe() {
  const loc = useLocation();
  return (
    <span data-testid="login-location">
      {loc.pathname}
      {loc.search}
    </span>
  );
}

function renderLogin(initialEntry: string, locale: "zh-CN" | "en-US" = "zh-CN") {
  return render(
    <I18nProvider initialLocale={locale}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <LocationProbe />
        <Routes>
          <Route path="/login" element={<LoginPage />} />
        </Routes>
      </MemoryRouter>
    </I18nProvider>,
  );
}

describe("LoginPage auth_error handling (F-ACC-012)", () => {
  it("renders specific bilingual message for known codes and strips auth_error while keeping return_to", async () => {
    const { unmount } = renderLogin(
      "/login?auth_error=oidc_upstream_unavailable&return_to=%2Fassets",
      "zh-CN",
    );
    const alertZh = await screen.findByTestId("login-auth-error");
    expect(alertZh).toHaveAttribute("role", "alert");
    expect(alertZh).toHaveTextContent("登录服务暂时不可用");
    expect(alertZh.textContent).not.toContain("oidc_upstream_unavailable");
    await waitFor(() =>
      expect(screen.getByTestId("login-location")).toHaveTextContent(/^\/login\?return_to=%2Fassets$/),
    );
    unmount();

    renderLogin("/login?auth_error=oidc_upstream_unavailable&return_to=%2Fbilling", "en-US");
    const alertEn = await screen.findByTestId("login-auth-error");
    expect(alertEn).toHaveTextContent("sign-in service is temporarily unavailable");
    expect(alertEn.textContent).not.toContain("oidc_upstream_unavailable");
    await waitFor(() =>
      expect(screen.getByTestId("login-location")).toHaveTextContent(/^\/login\?return_to=%2Fbilling$/),
    );
  });

  it("maps all supported internal auth error codes without leaking raw codes", async () => {
    const codes: Array<[string, RegExp]> = [
      ["oidc_state_mismatch", /过期|不匹配/],
      ["oidc_nonce_mismatch", /校验未通过/],
      ["oidc_code_exchange_failed", /凭证交换失败|未能完成登录验证/],
      ["oidc_token_invalid", /凭证无效/],
      ["auth_rate_limited", /过于频繁/],
      ["auth_rate_limiter_unavailable", /暂时无法处理登录请求/],
      ["web_auth_disabled", /未开启|停用/],
      ["https_required", /安全连接|HTTPS/],
      ["access_denied", /已取消|拒绝/],
      ["oidc_access_denied", /已取消|拒绝/],
    ];

    for (const [code, pattern] of codes) {
      const { unmount } = renderLogin(`/login?auth_error=${code}`, "zh-CN");
      const alert = await screen.findByTestId("login-auth-error");
      expect(alert.textContent ?? "", code).toMatch(pattern);
      expect(alert.textContent ?? "", code).not.toContain(code);
      unmount();
    }
  });

  it("shows generic message and never renders raw unknown values, XSS payloads, or prototype keys", async () => {
    const payloads = [
      "unknown_vendor_err_999",
      encodeURIComponent("<img src=x onerror=alert(1)>"),
      "constructor",
      "__proto__",
    ];

    for (const raw of payloads) {
      const { unmount } = renderLogin(`/login?auth_error=${raw}`, "zh-CN");
      const alert = await screen.findByTestId("login-auth-error");
      expect(alert).toHaveTextContent("登录未能完成");
      expect(document.body.innerHTML).not.toContain("<img");
      expect(alert.textContent ?? "").not.toContain("unknown_vendor_err_999");
      expect(alert.textContent ?? "").not.toContain("constructor");
      expect(alert.textContent ?? "").not.toContain("__proto__");
      await waitFor(() =>
        expect(screen.getByTestId("login-location")).toHaveTextContent(/^\/login$/),
      );
      unmount();
    }
  });
});
