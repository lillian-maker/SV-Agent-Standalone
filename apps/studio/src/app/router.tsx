import { lazy, Suspense } from "react";
import { matchPath, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { accountRoutes } from "../features/account/routes";
import { assetsRoutes } from "../features/assets/routes";
import { RequireAuth } from "../features/auth/RequireAuth";
import { preloadLoginPage } from "../features/auth/preloadLoginPage";
import { batchRoutes } from "../features/batch/routes";
import { billingRoutes } from "../features/billing/routes";
import { createRoutes } from "../features/create/routes";
import { localesRoutes } from "../features/locales/routes";
import { productsRoutes } from "../features/products/routes";
import { projectsRoutes } from "../features/projects/routes";
import { replicateRoutes } from "../features/replicate/routes";
import { useI18n } from "../i18n/useI18n";
import { AuthRoot } from "./AuthRoot";
import { ErrorBoundary } from "./ErrorBoundary";
import { trackLazyLoad } from "./navigationProgress";
import { NavigationProgressBar } from "./NavigationProgressBar";

/*
 * Reserved roadmap routes (do NOT render any menu item, tab, or hidden button here):
 * - B7 (F4): /replications, /replications/:jobId — gated by feature_flags.reference_video_intent && feature_flags.viral_replication
 * - B8 (F4): /batches, /batches/:batchId — gated by feature_flags.batch_variants; multi-aspect drawer gated by feature_flags.multi_aspect_ratio
 * - B9 (F6): /projects/:projectId/locales — gated by feature_flags.avatar_dubbing
 */

const DevComponentShowcase = import.meta.env.DEV
  ? lazy(() =>
      trackLazyLoad(
        import("../features/dev/ComponentShowcasePage").then((mod) => ({
          default: mod.ComponentShowcasePage,
        })),
      ),
    )
  : null;

const LoginPage = lazy(() =>
  trackLazyLoad(preloadLoginPage().then((mod) => ({ default: mod.LoginPage }))),
);
const EmbedStudioPage = lazy(() =>
  trackLazyLoad(
    import("../features/embed/EmbedStudioPage").then((mod) => ({ default: mod.EmbedStudioPage })),
  ),
);
const AuthCallbackPage = lazy(() =>
  trackLazyLoad(
    import("../features/auth/AuthCallbackPage").then((mod) => ({ default: mod.AuthCallbackPage })),
  ),
);
const ForbiddenPage = lazy(() =>
  trackLazyLoad(import("./StatusPages").then((mod) => ({ default: mod.ForbiddenPage }))),
);
const SessionExpiredPage = lazy(() =>
  trackLazyLoad(import("./StatusPages").then((mod) => ({ default: mod.SessionExpiredPage }))),
);
const NotFoundPage = lazy(() =>
  trackLazyLoad(import("./StatusPages").then((mod) => ({ default: mod.NotFoundPage }))),
);

const AuthenticatedShell = lazy(() =>
  trackLazyLoad(
    Promise.all([import("./ShellLayout"), import("./GlobalTaskContext")]).then(
      ([shellMod, taskMod]) => ({
        default: function AuthenticatedShellView() {
          return (
            <taskMod.GlobalTaskProvider>
              <shellMod.ShellLayout />
            </taskMod.GlobalTaskProvider>
          );
        },
      }),
    ),
  ),
);

const authenticatedFeatureRoutes = [
  ...createRoutes,
  ...projectsRoutes,
  ...localesRoutes,
  ...replicateRoutes,
  ...batchRoutes,
  ...productsRoutes,
  ...assetsRoutes,
  ...billingRoutes,
  ...accountRoutes,
];

function AuthenticatedShellWithPreload() {
  const { pathname } = useLocation();
  // Kick off the matched feature chunk in the same tick as AuthenticatedShell so
  // shell and route chunks download in parallel (never runs when unauthenticated).
  for (const route of authenticatedFeatureRoutes) {
    if (matchPath({ path: `/${route.path}`, end: true }, pathname)) {
      void route.preload();
      break;
    }
  }
  return <AuthenticatedShell />;
}

function ProtectedShellGate() {
  return (
    <RequireAuth>
      <AuthenticatedShellWithPreload />
    </RequireAuth>
  );
}

function RouteFallbackSkeleton() {
  const { t } = useI18n();
  return (
    <main className="mx-auto w-full max-w-7xl p-page-padding">
      <div
        role="status"
        aria-busy="true"
        aria-label={t("common.loading")}
        className="flex flex-col gap-md rounded-xl border border-border bg-surface p-card-padding shadow-card"
      >
        <div className="studio-skeleton-pulse h-6 w-1/2 rounded-sm bg-surface-soft" />
        <div className="studio-skeleton-pulse h-4 w-2/3 rounded-sm bg-surface-soft" />
      </div>
    </main>
  );
}

export function StudioRoutes() {
  const { pathname } = useLocation();

  return (
    <ErrorBoundary resetKey={pathname}>
      <NavigationProgressBar />
      <Suspense fallback={<RouteFallbackSkeleton />}>
        <Routes>
          {DevComponentShowcase ? (
            <Route path="/dev/components" element={<DevComponentShowcase />} />
          ) : null}
          <Route path="/embed-studio" element={<EmbedStudioPage />} />
          <Route element={<AuthRoot />}>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/auth/callback" element={<AuthCallbackPage />} />
            <Route path="/403" element={<ForbiddenPage />} />
            <Route path="/session-expired" element={<SessionExpiredPage />} />
            <Route path="/" element={<ProtectedShellGate />}>
              <Route index element={<Navigate to="/create" replace />} />
              {authenticatedFeatureRoutes.map(({ path, Component }) => (
                <Route key={path} path={path} element={<Component />} />
              ))}
            </Route>
            <Route path="*" element={<NotFoundPage />} />
          </Route>
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}
