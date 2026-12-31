import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { validateReturnTo } from "../../api/auth";
import { useI18n } from "../../i18n/useI18n";
import { useAuth } from "./useAuth";

export function RequireAuth({ children }: { children: ReactNode }) {
  const { isLoading, isAuthenticated } = useAuth();
  const { t } = useI18n();
  const location = useLocation();

  if (isLoading) {
    return (
      <main className="mx-auto w-full max-w-7xl p-page-padding">
        <div
          role="status"
          aria-busy="true"
          aria-label={t("common.loading")}
          className="flex flex-col gap-md rounded-xl border border-border bg-surface p-card-padding shadow-card"
        >
          <div className="studio-skeleton-pulse h-2xl w-1/2 rounded-sm bg-surface-soft" />
          <div className="studio-skeleton-pulse h-lg w-2/3 rounded-sm bg-surface-soft" />
        </div>
      </main>
    );
  }

  if (!isAuthenticated) {
    const returnTo = validateReturnTo(`${location.pathname}${location.search}`, "/create");
    return <Navigate to={`/login?return_to=${encodeURIComponent(returnTo)}`} replace />;
  }

  return <>{children}</>;
}
