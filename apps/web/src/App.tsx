import { lazy } from "react";
import { Link, Navigate, Route, Routes, useLocation, useMatch } from "react-router-dom";

import { RouteChunkBoundary } from "./components/RouteChunkBoundary";
import { StorageDegradedBanner } from "./components/StorageDegradedBanner";
import { PRODUCT_IDENTITY } from "./config/productIdentity";
import { AccessTokenGate } from "./features/auth/AccessTokenGate";
import { ThemeToggle } from "./features/theme/ThemeToggle";
import { NotFoundPage } from "./routes/NotFoundPage";

const ApprovalReplayPage = lazy(() =>
  import("./routes/ApprovalReplayPage").then((m) => ({ default: m.ApprovalReplayPage })),
);
const BillingPage = lazy(() =>
  import("./routes/BillingPage").then((m) => ({ default: m.BillingPage })),
);
const CompareVersionsPage = lazy(() =>
  import("./routes/CompareVersionsPage").then((m) => ({ default: m.CompareVersionsPage })),
);
const EmbedWorkbenchPage = lazy(() =>
  import("./routes/EmbedWorkbenchPage").then((m) => ({ default: m.EmbedWorkbenchPage })),
);
const EvidenceArtifactsPage = lazy(() =>
  import("./routes/EvidenceArtifactsPage").then((m) => ({ default: m.EvidenceArtifactsPage })),
);
const GenerateScriptPage = lazy(() =>
  import("./routes/GenerateScriptPage").then((m) => ({ default: m.GenerateScriptPage })),
);
const JobPage = lazy(() =>
  import("./routes/JobPage").then((m) => ({ default: m.JobPage })),
);
const MediaAssetsPage = lazy(() =>
  import("./routes/MediaAssetsPage").then((m) => ({ default: m.MediaAssetsPage })),
);
const MissionControlPage = lazy(() =>
  import("./routes/MissionControlPage").then((m) => ({ default: m.MissionControlPage })),
);
const NewProductPage = lazy(() =>
  import("./routes/NewProductPage").then((m) => ({ default: m.NewProductPage })),
);
const NewTaskPage = lazy(() =>
  import("./routes/NewTaskPage").then((m) => ({ default: m.NewTaskPage })),
);
const ProductDetailPage = lazy(() =>
  import("./routes/ProductDetailPage").then((m) => ({ default: m.ProductDetailPage })),
);
const ProductsPage = lazy(() =>
  import("./routes/ProductsPage").then((m) => ({ default: m.ProductsPage })),
);
const ScriptPage = lazy(() =>
  import("./routes/ScriptPage").then((m) => ({ default: m.ScriptPage })),
);
const SettingsPage = lazy(() =>
  import("./routes/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);
const StoryboardPreflightPage = lazy(() =>
  import("./routes/StoryboardPreflightPage").then((m) => ({ default: m.StoryboardPreflightPage })),
);
const StoryboardReviewPage = lazy(() =>
  import("./routes/StoryboardReviewPage").then((m) => ({ default: m.StoryboardReviewPage })),
);
const TaskInboxPage = lazy(() =>
  import("./routes/TaskInboxPage").then((m) => ({ default: m.TaskInboxPage })),
);
const VideoProjectPage = lazy(() =>
  import("./routes/VideoProjectPage").then((m) => ({ default: m.VideoProjectPage })),
);
const VideoProjectsPage = lazy(() =>
  import("./routes/VideoProjectsPage").then((m) => ({ default: m.VideoProjectsPage })),
);

function isVideoNavActive(pathname: string): boolean {
  return (
    pathname === "/" ||
    pathname.startsWith("/video-projects") ||
    /^\/s[1-6](?:\/|$)/.test(pathname) ||
    pathname === "/fast" ||
    pathname.startsWith("/fast/")
  );
}

function isProductsNavActive(pathname: string): boolean {
  return (
    pathname.startsWith("/products") ||
    pathname.startsWith("/scripts") ||
    pathname.startsWith("/storyboards") ||
    pathname.startsWith("/jobs")
  );
}

function navLinkProps(active: boolean) {
  return {
    className: active ? "active" : undefined,
    "aria-current": active ? ("page" as const) : undefined,
  };
}

export function AppRoutes() {
  const location = useLocation();
  const isEmbedRoute = Boolean(useMatch("/embed/*"));
  const showLegacyFactoryLink =
    import.meta.env.VITE_SHOW_LEGACY_FACTORY_LINK === "true";

  if (isEmbedRoute) {
    return (
      <RouteChunkBoundary resetKey={location.pathname}>
        <Routes>
          <Route path="/embed/:subworkbench" element={<EmbedWorkbenchPage />} />
          <Route path="/embed/*" element={<EmbedWorkbenchPage />} />
        </Routes>
      </RouteChunkBoundary>
    );
  }

  const { pathname } = location;

  return (
    <div className="app-shell">
      <header className="topbar">
        <Link
          to="/video-projects"
          className={
            pathname === "/video-projects" || pathname.startsWith("/video-projects/")
              ? "brand active"
              : "brand"
          }
          aria-label={`${PRODUCT_IDENTITY.display_name_zh} 首页`}
        >
          <span className="brand-mark">{PRODUCT_IDENTITY.short_mark}</span>
          <span>{PRODUCT_IDENTITY.display_name_zh}</span>
        </Link>
        <nav aria-label="主导航">
          <Link to="/video-projects" {...navLinkProps(isVideoNavActive(pathname))}>视频工作台</Link>
          <Link to="/assets" {...navLinkProps(pathname.startsWith("/assets"))}>资产库</Link>
          <Link to="/tasks" {...navLinkProps(pathname.startsWith("/tasks"))}>任务中心</Link>
          <Link to="/products" {...navLinkProps(isProductsNavActive(pathname))}>商品事实</Link>
          <Link to="/billing" {...navLinkProps(pathname.startsWith("/billing"))}>账单</Link>
          <Link to="/settings/providers" {...navLinkProps(pathname.startsWith("/settings"))}>设置</Link>
          {showLegacyFactoryLink && <a href="/">短视频工厂</a>}
          <ThemeToggle />
        </nav>
      </header>
      <StorageDegradedBanner />
      <AccessTokenGate />
      <main>
        <RouteChunkBoundary resetKey={pathname}>
          <Routes>
            <Route path="/" element={<Navigate to="/video-projects" replace />} />
            <Route path="/s1" element={<VideoProjectsPage initialSceneKey="product_direct" />} />
            <Route path="/s2" element={<VideoProjectsPage initialSceneKey="brand_campaign" />} />
            <Route path="/s3" element={<VideoProjectsPage initialSceneKey="influencer_remix" />} />
            <Route path="/s4" element={<VideoProjectsPage initialSceneKey="live_shoot_to_video" />} />
            <Route path="/s5" element={<VideoProjectsPage initialSceneKey="brand_vlog" />} />
            <Route path="/s6" element={<VideoProjectsPage initialSceneKey="fast_mode" />} />
            <Route path="/fast" element={<VideoProjectsPage initialSceneKey="fast_mode" />} />
            <Route path="/products" element={<ProductsPage />} />
            <Route path="/tasks" element={<TaskInboxPage />} />
            <Route path="/video-projects" element={<VideoProjectsPage />} />
            <Route path="/video-projects/:projectId" element={<VideoProjectPage />} />
            <Route path="/assets" element={<MediaAssetsPage />} />
            <Route path="/billing" element={<BillingPage />} />
            <Route path="/tasks/new" element={<NewTaskPage />} />
            <Route path="/tasks/:taskId/approval-replay" element={<ApprovalReplayPage />} />
            <Route path="/tasks/:taskId/evidence" element={<EvidenceArtifactsPage />} />
            <Route path="/tasks/:taskId" element={<MissionControlPage />} />
            <Route path="/products/new" element={<NewProductPage />} />
            <Route path="/products/:id" element={<ProductDetailPage />} />
            <Route path="/products/:id/generate" element={<GenerateScriptPage />} />
            <Route path="/jobs/:id" element={<JobPage />} />
            <Route path="/scripts/:id/versions/:versionId/storyboard-preflight" element={<StoryboardPreflightPage />} />
            <Route path="/storyboards/:id" element={<StoryboardReviewPage />} />
            <Route path="/scripts/:id" element={<ScriptPage />} />
            <Route path="/scripts/:id/compare" element={<CompareVersionsPage />} />
            <Route path="/settings" element={<Navigate to="/settings/providers" replace />} />
            <Route path="/settings/providers" element={<SettingsPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </RouteChunkBoundary>
      </main>
    </div>
  );
}
