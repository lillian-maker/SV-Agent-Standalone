import { AlertCircle, Clock, Compass, ShieldAlert } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import { buildLoginUrl, validateReturnTo } from "../api/auth";
import { PrimaryButton, SecondaryButton } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useI18n } from "../i18n/useI18n";

export function NotFoundPage() {
  const { t } = useI18n();
  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
      <Card as="section" className="flex w-full max-w-md flex-col items-center gap-md text-center">
        <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-surface-soft text-on-surface-body">
          <Compass className="h-5 w-5" aria-hidden="true" />
        </span>
        <h1 className="m-0 text-page-title text-on-surface">{t("errors.notFoundTitle")}</h1>
        <p className="m-0 text-body-sm text-on-surface-body">{t("errors.notFoundDescription")}</p>
        <div className="flex flex-wrap items-center justify-center gap-sm">
          <PrimaryButton asChild>
            <Link to="/create" className="no-underline">
              {t("common.goHome")}
            </Link>
          </PrimaryButton>
          <SecondaryButton asChild>
            <Link to="/projects" className="no-underline">
              {t("common.goProjects")}
            </Link>
          </SecondaryButton>
        </div>
      </Card>
    </main>
  );
}

export function ForbiddenPage() {
  const { t } = useI18n();
  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
      <Card as="section" className="flex w-full max-w-md flex-col items-center gap-md text-center">
        <span className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-risk-line bg-risk-soft text-risk">
          <ShieldAlert className="h-5 w-5" aria-hidden="true" />
        </span>
        <h1 className="m-0 text-page-title text-on-surface">{t("errors.forbiddenTitle")}</h1>
        <p className="m-0 text-body-sm text-on-surface-body">{t("errors.forbiddenDescription")}</p>
        <div className="flex flex-wrap items-center justify-center gap-sm">
          <PrimaryButton asChild>
            <Link to="/create" className="no-underline">
              {t("common.goHome")}
            </Link>
          </PrimaryButton>
          <SecondaryButton asChild>
            <Link to="/projects" className="no-underline">
              {t("common.goProjects")}
            </Link>
          </SecondaryButton>
        </div>
      </Card>
    </main>
  );
}

export function SessionExpiredPage() {
  const { t } = useI18n();
  const [searchParams] = useSearchParams();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");
  return (
    <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
      <Card as="section" className="flex w-full max-w-md flex-col items-center gap-md text-center">
        <span className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-risk-line bg-risk-soft text-risk">
          <Clock className="h-5 w-5" aria-hidden="true" />
        </span>
        <h1 className="m-0 text-page-title text-on-surface">{t("errors.sessionExpiredTitle")}</h1>
        <p role="status" className="m-0 flex items-center gap-xs text-body-sm text-on-surface-body">
          <AlertCircle className="h-lg w-lg shrink-0 text-risk" aria-hidden="true" />
          <span>{t("errors.sessionExpiredDescription")}</span>
        </p>
        <PrimaryButton asChild>
          <a href={buildLoginUrl(returnTo)} className="no-underline">
            {t("errors.reloginButton")}
          </a>
        </PrimaryButton>
      </Card>
    </main>
  );
}
