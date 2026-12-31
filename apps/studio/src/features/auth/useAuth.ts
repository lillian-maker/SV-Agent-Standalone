import { createContext, useContext } from "react";

import type { StudioSession } from "../../api/types";

export const SESSION_QUERY_KEY = ["studio", "auth", "session"] as const;

export interface AuthContextValue {
  session: StudioSession | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  error: unknown;
  switchTenant: (tenantId: string) => Promise<StudioSession>;
  logout: (allDevices?: boolean) => Promise<void>;
  refreshSession: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
