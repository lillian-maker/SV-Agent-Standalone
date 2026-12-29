import { Link, useSearchParams } from "react-router-dom";

import { buildLoginUrl, validateReturnTo } from "../api/auth";
import { useI18n } from "../i18n/I18nContext";

export function NotFoundPage() {
  const { t } = useI18n();
  return (
    <main>
      <h1>{t("errors.notFoundTitle")}</h1>
      <p>{t("errors.notFoundDescription")}</p>
      <p>
        <Link to="/create">{t("common.goHome")}</Link>
      </p>
    </main>
  );
}

export function ForbiddenPage() {
  const { t } = useI18n();
  return (
    <main>
      <h1>{t("errors.forbiddenTitle")}</h1>
      <p>{t("errors.forbiddenDescription")}</p>
      <p>
        <Link to="/create">{t("common.goHome")}</Link>
      </p>
    </main>
  );
}

export function SessionExpiredPage() {
  const { t } = useI18n();
  const [searchParams] = useSearchParams();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");
  return (
    <main>
      <h1>{t("errors.sessionExpiredTitle")}</h1>
      <p role="status">{t("errors.sessionExpiredDescription")}</p>
      <p>
        <a href={buildLoginUrl(returnTo)}>{t("errors.reloginButton")}</a>
      </p>
    </main>
  );
}
