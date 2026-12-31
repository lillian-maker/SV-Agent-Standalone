import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { authApi, validateReturnTo } from "../../api/auth";
import {
  ApiProblem,
  clearCsrfToken,
  registerUnauthorizedHandler,
  type UnauthorizedEvent,
} from "../../api/http";
import type { StudioSession } from "../../api/types";
import { AuthContext, SESSION_QUERY_KEY, type AuthContextValue } from "./useAuth";

const EXPIRED_CODES = new Set(["WEB_SESSION_EXPIRED", "WEB_SESSION_REVOKED"]);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();

  const sessionQuery = useQuery<StudioSession>({
    queryKey: SESSION_QUERY_KEY,
    queryFn: ({ signal }) => authApi.getSession({ signal, skipAuthRedirect: true }),
    retry: false,
    staleTime: 30_000,
  });

  const handleUnauthorized = useCallback(
    (event: UnauthorizedEvent) => {
      clearCsrfToken();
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

  const switchTenant = useCallback(
    async (tenantId: string) => {
      const updated = await authApi.switchTenant(tenantId);
      queryClient.setQueryData(SESSION_QUERY_KEY, updated);
      await queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] === "studio" && query.queryKey[1] !== "auth",
      });
      await authApi.getCsrfToken({ forceRefresh: true });
      return updated;
    },
    [queryClient],
  );

  const logout = useCallback(
    async (allDevices = false) => {
      try {
        await authApi.logout(allDevices);
      } catch (err) {
        if (!(err instanceof ApiProblem && err.problem.status === 401)) {
          throw err;
        }
      } finally {
        clearCsrfToken();
        navigate("/login", { replace: true });
        queryClient.clear();
      }
    },
    [navigate, queryClient],
  );

  const refreshSession = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: SESSION_QUERY_KEY });
  }, [queryClient]);

  const isUnauthorizedError =
    sessionQuery.error instanceof ApiProblem && sessionQuery.error.problem.status === 401;
  const session = isUnauthorizedError ? null : (sessionQuery.data ?? null);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      isLoading: sessionQuery.isLoading,
      isAuthenticated: Boolean(session),
      error: isUnauthorizedError ? null : sessionQuery.error,
      switchTenant,
      logout,
      refreshSession,
    }),
    [session, sessionQuery.isLoading, sessionQuery.error, isUnauthorizedError, switchTenant, logout, refreshSession],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
