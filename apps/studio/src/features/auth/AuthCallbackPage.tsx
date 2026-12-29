import { useEffect } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { validateReturnTo } from "../../api/auth";
import { useI18n } from "../../i18n/I18nContext";
import { useAuth } from "./AuthContext";

export function AuthCallbackPage() {
  const { t } = useI18n();
  const { refreshSession, isAuthenticated, isLoading } = useAuth();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const returnTo = validateReturnTo(searchParams.get("return_to"), "/create");

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    if (!isLoading && isAuthenticated) {
      navigate(returnTo, { replace: true });
    }
  }, [isAuthenticated, isLoading, navigate, returnTo]);

  return (
    <main>
      <h1>{t("auth.callbackTitle")}</h1>
      <p role="status">{t("auth.callbackDescription")}</p>
    </main>
  );
}
