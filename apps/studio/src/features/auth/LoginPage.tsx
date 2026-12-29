import { useSearchParams } from "react-router-dom";

import { buildLoginUrl, validateReturnTo } from "../../api/auth";
import { useI18n } from "../../i18n/I18nContext";

export function LoginPage() {
  const { t } = useI18n();
  const [searchParams] = useSearchParams();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");
  const isExpired = searchParams.get("reason") === "expired";
  const loginHref = buildLoginUrl(returnTo);

  return (
    <main>
      <h1>{t("auth.loginTitle")}</h1>
      <p>{t("auth.loginDescription")}</p>
      {isExpired ? <p role="status">{t("auth.sessionExpiredNotice")}</p> : null}
      <p>
        <a href={loginHref}>{t("auth.signInButton")}</a>
      </p>
      <p>{t("common.skeletonNotice")}</p>
    </main>
  );
}
