import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { authApi, validateReturnTo } from "../../api/auth";
import {
  ApiProblem,
  clearCsrfToken,
  registerUnauthorizedHandler,
  type UnauthorizedEvent,
} from "../../api/http";
import type { StudioSession } from "../../api/types";
import { clearStudioRecoveryStorage, setActiveRecoveryScope } from "../operationRecovery";
import { preloadLoginPage } from "./preloadLoginPage";
import { AuthContext, SESSION_QUERY_KEY, type AuthContextValue } from "./useAuth";

const EXPIRED_CODES = new Set(["WEB_SESSION_EXPIRED", "WEB_SESSION_REVOKED"]);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const loggingOutRef = useRef(false);

  const sessionQuery = useQuery<StudioSession>({
    queryKey: SESSION_QUERY_KEY,
    queryFn: ({ signal }) => authApi.getSession({ signal, skipAuthRedirect: true }),
    enabled: !isLoggingOut,
    retry: false,
    staleTime: 30_000,
  });

  useEffect(() => {
    if (isLoggingOut && location.pathname === "/login") {
      loggingOutRef.current = false;
      const timer = setTimeout(() => setIsLoggingOut(false), 0);
      return () => clearTimeout(timer);
    }
    return undefined;
  }, [isLoggingOut, location.pathname]);

  const handleUnauthorized = useCallback(
    (event: UnauthorizedEvent) => {
      if (loggingOutRef.current) {
        return;
      }
      clearCsrfToken();
      setActiveRecoveryScope(null);
      queryClient.setQueryData(SESSION_QUERY_KEY, null);
      const currentPath = validateReturnTo(`${location.pathname}${location.search}`, "/create");
      if (location.pathname === "/login" || location.pathname === "/session-expired") {
        return;
      }
      if (EXPIRED_CODES.has(event.code)) {
        navigate(`/session-expired?return_to=${encodeURIComponent(currentPath)}`, {
          replace: true,
        });
        return;
      }
      navigate(`/login?return_to=${encodeURIComponent(currentPath)}`, { replace: true });
    },
    [location.pathname, location.search, navigate, queryClient],
  );

  useEffect(() => {
    registerUnauthorizedHandler(handleUnauthorized);
    return () => {
      registerUnauthorizedHandler(null);
    };
  }, [handleUnauthorized]);

  const isUnauthorizedError =
    sessionQuery.error instanceof ApiProblem && sessionQuery.error.problem.status === 401;
  const session = isUnauthorizedError ? null : (sessionQuery.data ?? null);
  const effectivelyLoggingOut = isLoggingOut && location.pathname !== "/login";

  const activeScope = useMemo(
    () =>
      !effectivelyLoggingOut && session
        ? { tenant_id: session.active_tenant.tenant_id, user_id: session.user_id }
        : null,
    [effectivelyLoggingOut, session],
  );
  // Sync synchronously during render (idempotent) so any child render/useMemo/useEffect
  // inside RequireAuth observes the authenticated scope on the very first frame.
  setActiveRecoveryScope(activeScope);

  useEffect(() => {
    setActiveRecoveryScope(activeScope);
  }, [activeScope]);

  const switchTenant = useCallback(
    async (tenantId: string) => {
      const updated = await authApi.switchTenant(tenantId);
      setActiveRecoveryScope({
        tenant_id: updated.active_tenant.tenant_id,
        user_id: updated.user_id,
      });
      queryClient.setQueryData(SESSION_QUERY_KEY, updated);
      const filter = {
        predicate: (q: { queryKey: readonly unknown[] }) =>
          !(q.queryKey[0] === "studio" && q.queryKey[1] === "auth"),
      };
      queryClient.removeQueries(filter);
      await queryClient.invalidateQueries(filter);
      await authApi.getCsrfToken({ forceRefresh: true });
      return updated;
    },
    [queryClient],
  );

  const logout = useCallback(
    async (allDevices = false) => {
      loggingOutRef.current = true;
      setIsLoggingOut(true);
      const loginChunkReady = preloadLoginPage().catch(() => undefined);
      let serverLogoutFailed = false;
      try {
        await authApi.logout(allDevices);
      } catch (err) {
        if (!(err instanceof ApiProblem && err.problem.status === 401)) {
          serverLogoutFailed = true;
        }
      } finally {
        clearCsrfToken();
        setActiveRecoveryScope(null);
        clearStudioRecoveryStorage();
        await queryClient.cancelQueries();
        queryClient.clear();
        await loginChunkReady;
        const target = serverLogoutFailed ? "/login?reason=logout_local_only" : "/login";
        navigate(target, { replace: true });
      }
    },
    [navigate, queryClient],
  );

  const refreshSession = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: SESSION_QUERY_KEY });
  }, [queryClient]);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      isLoading: sessionQuery.isLoading || effectivelyLoggingOut,
      isAuthenticated: !effectivelyLoggingOut && Boolean(session),
      error: isUnauthorizedError ? null : sessionQuery.error,
      switchTenant,
      logout,
      refreshSession,
    }),
    [session, sessionQuery.isLoading, effectivelyLoggingOut, sessionQuery.error, isUnauthorizedError, switchTenant, logout, refreshSession],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
