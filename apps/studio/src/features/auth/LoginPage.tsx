import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { buildLoginUrl, validateReturnTo } from "../../api/auth";
import { PrimaryButton } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import type { TranslationKey } from "../../i18n/messages";
import { useI18n } from "../../i18n/useI18n";

const AUTH_ERROR_KEY_MAP: Record<string, TranslationKey> = {
  oidc_upstream_unavailable: "auth.authErrorOidcUpstreamUnavailable",
  oidc_state_mismatch: "auth.authErrorOidcStateMismatch",
  oidc_nonce_mismatch: "auth.authErrorOidcNonceMismatch",
  oidc_code_exchange_failed: "auth.authErrorOidcCodeExchangeFailed",
  oidc_token_invalid: "auth.authErrorOidcTokenInvalid",
  auth_rate_limited: "auth.authErrorRateLimited",
  auth_rate_limiter_unavailable: "auth.authErrorRateLimiterUnavailable",
  web_auth_disabled: "auth.authErrorWebAuthDisabled",
  https_required: "auth.authErrorHttpsRequired",
  access_denied: "auth.authErrorAccessDenied",
  oidc_access_denied: "auth.authErrorAccessDenied",
};

function resolveAuthErrorMessageKey(rawCode: string | null): TranslationKey | null {
  if (!rawCode) return null;
  const normalized = rawCode.trim().toLowerCase();
  if (!normalized) return null;
  if (Object.hasOwn(AUTH_ERROR_KEY_MAP, normalized)) {
    return AUTH_ERROR_KEY_MAP[normalized];
  }
  return "auth.authErrorGeneric";
}

export function LoginPage() {
  const { locale, t } = useI18n();
  const [searchParams, setSearchParams] = useSearchParams();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");
  const isExpired = searchParams.get("reason") === "expired";
  const isLogoutLocalOnly = searchParams.get("reason") === "logout_local_only";
  const rawAuthError = searchParams.get("auth_error");
  const [authErrorKey, setAuthErrorKey] = useState<TranslationKey | null>(() =>
    resolveAuthErrorMessageKey(rawAuthError),
  );
  const loginHref = buildLoginUrl(returnTo);
  const productName =
    locale === "en-US" ? PRODUCT_IDENTITY.display_name_en : PRODUCT_IDENTITY.display_name_zh;

  useEffect(() => {
    if (!searchParams.has("auth_error")) return;
    const resolved = resolveAuthErrorMessageKey(searchParams.get("auth_error"));
    if (resolved) {
      queueMicrotask(() => setAuthErrorKey(resolved));
    }
    const next = new URLSearchParams(searchParams);
    next.delete("auth_error");
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
      <Card as="section" className="flex w-full max-w-md flex-col gap-lg p-2xl">
        <div className="flex items-center gap-md">
          <span className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-primary text-badge text-on-primary">
            {PRODUCT_IDENTITY.short_mark}
          </span>
          <div className="min-w-0">
            <p className="m-0 text-label-sm text-on-surface-muted">{productName}</p>
            <h1 className="m-0 text-page-title text-on-surface">{t("auth.loginTitle")}</h1>
          </div>
        </div>

        <p className="m-0 text-body-sm text-on-surface-body">{t("auth.loginDescription")}</p>

        {authErrorKey ? (
          <div
            role="alert"
            data-testid="login-auth-error"
            className="rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-label-sm text-risk"
          >
            {t(authErrorKey)}
          </div>
        ) : null}

        {isExpired ? (
          <div
            role="status"
            className="rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-label-sm text-risk"
          >
            {t("auth.sessionExpiredNotice")}
          </div>
        ) : null}

        {isLogoutLocalOnly ? (
          <div
            role="alert"
            className="rounded-lg border border-risk-line bg-risk-soft px-md py-well-py text-label-sm text-risk"
          >
            {t("auth.logoutLocalOnlyNotice")}
          </div>
        ) : null}

        <PrimaryButton asChild className="w-full">
          <a href={loginHref} className="no-underline">
            {t("auth.signInButton")}
          </a>
        </PrimaryButton>
      </Card>
    </main>
  );
}
