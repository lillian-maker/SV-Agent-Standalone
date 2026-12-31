import { useEffect } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { validateReturnTo } from "../../api/auth";
import { Card } from "../../components/ui/Card";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { useI18n } from "../../i18n/useI18n";
import { useAuth } from "./useAuth";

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
    <main className="flex min-h-screen items-center justify-center bg-surface-canvas p-xl">
      <Card as="section" className="flex w-full max-w-md flex-col gap-md">
        <h1 className="m-0 text-page-title text-on-surface">{t("auth.callbackTitle")}</h1>
        <p role="status" className="m-0 text-body-sm text-on-surface-body">
          {t("auth.callbackDescription")}
        </p>
        <SkeletonCard variant="list" />
      </Card>
    </main>
  );
}
