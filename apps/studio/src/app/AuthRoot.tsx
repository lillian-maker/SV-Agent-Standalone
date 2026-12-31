import { Outlet } from "react-router-dom";

import { AuthProvider } from "../features/auth/AuthContext";

export function AuthRoot() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  );
}
