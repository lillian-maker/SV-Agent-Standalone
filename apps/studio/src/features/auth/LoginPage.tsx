import { useSearchParams } from "react-router-dom";

import { buildLoginUrl, validateReturnTo } from "../../api/auth";
import { PrimaryButton } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { PRODUCT_IDENTITY } from "../../config/productIdentity";
import { useI18n } from "../../i18n/useI18n";

export function LoginPage() {
  const { locale, t } = useI18n();
  const [searchParams] = useSearchParams();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");
  const isExpired = searchParams.get("reason") === "expired";
  const isLogoutLocalOnly = searchParams.get("reason") === "logout_local_only";
  const loginHref = buildLoginUrl(returnTo);
  const productName =
    locale === "en-US" ? PRODUCT_IDENTITY.display_name_en : PRODUCT_IDENTITY.display_name_zh;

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
