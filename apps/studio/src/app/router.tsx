import { Navigate, createBrowserRouter, type RouteObject } from "react-router-dom";

import { accountRoutes } from "../features/account/routes";
import { assetsRoutes } from "../features/assets/routes";
import { RequireAuth } from "../features/auth/RequireAuth";
import { billingRoutes } from "../features/billing/routes";
import { createRoutes } from "../features/create/routes";
import { productsRoutes } from "../features/products/routes";
import { projectsRoutes } from "../features/projects/routes";
import { AuthRoot } from "./AuthRoot";

/*
 * Reserved roadmap routes (do NOT render any menu item, tab, or hidden button here):
 * - B7 (F4): /replications, /replications/:jobId — gated by feature_flags.reference_video_intent && feature_flags.viral_replication
 * - B8 (F4): /batches, /batches/:batchId — gated by feature_flags.batch_variants; multi-aspect drawer gated by feature_flags.multi_aspect_ratio
 * - B9 (F6): /projects/:projectId/locales — gated by feature_flags.avatar_dubbing
 */

const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: "/dev/components",
        lazy: async () => {
          const mod = await import("../features/dev/ComponentShowcasePage");
          return { Component: mod.ComponentShowcasePage };
        },
      },
    ]
  : [];

export const studioRoutes: RouteObject[] = [
  ...devRoutes,
  {
    element: <AuthRoot />,
    children: [
      {
        path: "/login",
        lazy: async () => {
          const mod = await import("../features/auth/LoginPage");
          return { Component: mod.LoginPage };
        },
      },
      {
        path: "/auth/callback",
        lazy: async () => {
          const mod = await import("../features/auth/AuthCallbackPage");
          return { Component: mod.AuthCallbackPage };
        },
      },
      {
        path: "/403",
        lazy: async () => {
          const mod = await import("./StatusPages");
          return { Component: mod.ForbiddenPage };
        },
      },
      {
        path: "/session-expired",
        lazy: async () => {
          const mod = await import("./StatusPages");
          return { Component: mod.SessionExpiredPage };
        },
      },
      {
        path: "/",
        lazy: async () => {
          const [shellMod, taskMod] = await Promise.all([
            import("./ShellLayout"),
            import("./GlobalTaskContext"),
          ]);
          const ShellWithAuth = () => (
            <RequireAuth>
              <taskMod.GlobalTaskProvider>
                <shellMod.ShellLayout />
              </taskMod.GlobalTaskProvider>
            </RequireAuth>
          );
          return { Component: ShellWithAuth };
        },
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
      {
        path: "*",
        lazy: async () => {
          const mod = await import("./StatusPages");
          return { Component: mod.NotFoundPage };
        },
      },
    ],
  },
];

export function createStudioRouter() {
  return createBrowserRouter(studioRoutes);
}
