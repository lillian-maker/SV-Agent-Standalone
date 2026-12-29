import { Navigate, Outlet, createBrowserRouter, type RouteObject } from "react-router-dom";

import { accountRoutes } from "../features/account/routes";
import { assetsRoutes } from "../features/assets/routes";
import { AuthProvider } from "../features/auth/AuthContext";
import { AuthCallbackPage } from "../features/auth/AuthCallbackPage";
import { LoginPage } from "../features/auth/LoginPage";
import { RequireAuth } from "../features/auth/RequireAuth";
import { billingRoutes } from "../features/billing/routes";
import { createRoutes } from "../features/create/routes";
import { productsRoutes } from "../features/products/routes";
import { projectsRoutes } from "../features/projects/routes";
import { ShellLayout } from "./ShellLayout";
import { ForbiddenPage, NotFoundPage, SessionExpiredPage } from "./StatusPages";

function AuthRoot() {
  return (
    <AuthProvider>
      <Outlet />
    </AuthProvider>
  );
}

export const studioRoutes: RouteObject[] = [
  {
    element: <AuthRoot />,
    children: [
      { path: "/login", element: <LoginPage /> },
      { path: "/auth/callback", element: <AuthCallbackPage /> },
      { path: "/403", element: <ForbiddenPage /> },
      { path: "/session-expired", element: <SessionExpiredPage /> },
      {
        path: "/",
        element: (
          <RequireAuth>
            <ShellLayout />
          </RequireAuth>
        ),
        children: [
          { index: true, element: <Navigate to="/create" replace /> },
          ...createRoutes,
          ...projectsRoutes,
          ...productsRoutes,
          ...assetsRoutes,
          ...billingRoutes,
          ...accountRoutes,
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];

export function createStudioRouter() {
  return createBrowserRouter(studioRoutes);
}
