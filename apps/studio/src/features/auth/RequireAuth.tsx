import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { validateReturnTo } from "../../api/auth";
import { useI18n } from "../../i18n/I18nContext";
import { useAuth } from "./AuthContext";

export function RequireAuth({ children }: { children: ReactNode }) {
  const { isLoading, isAuthenticated } = useAuth();
  const { t } = useI18n();
  const location = useLocation();

  if (isLoading) {
    return (
      <main>
        <p>{t("common.loading")}</p>
      </main>
    );
  }

  if (!isAuthenticated) {
    const returnTo = validateReturnTo(`${location.pathname}${location.search}`, "/create");
    return <Navigate to={`/login?return_to=${encodeURIComponent(returnTo)}`} replace />;
  }

  return <>{children}</>;
}
