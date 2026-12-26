import { NavLink, Navigate, Route, Routes, useMatch } from "react-router-dom";

import { StorageDegradedBanner } from "./components/StorageDegradedBanner";
import { PRODUCT_IDENTITY } from "./config/productIdentity";
import { AccessTokenGate } from "./features/auth/AccessTokenGate";
import { ThemeToggle } from "./features/theme/ThemeToggle";
import { BillingPage } from "./routes/BillingPage";
import { EmbedWorkbenchPage } from "./routes/EmbedWorkbenchPage";
import { NewProductPage } from "./routes/NewProductPage";
import { NewTaskPage } from "./routes/NewTaskPage";
import { CompareVersionsPage } from "./routes/CompareVersionsPage";
import { ApprovalReplayPage } from "./routes/ApprovalReplayPage";
import { GenerateScriptPage } from "./routes/GenerateScriptPage";
import { EvidenceArtifactsPage } from "./routes/EvidenceArtifactsPage";
import { JobPage } from "./routes/JobPage";
import { MissionControlPage } from "./routes/MissionControlPage";
import { ProductDetailPage } from "./routes/ProductDetailPage";
import { ProductsPage } from "./routes/ProductsPage";
import { ScriptPage } from "./routes/ScriptPage";
import { SettingsPage } from "./routes/SettingsPage";
import { StoryboardPreflightPage } from "./routes/StoryboardPreflightPage";
import { StoryboardReviewPage } from "./routes/StoryboardReviewPage";
import { TaskInboxPage } from "./routes/TaskInboxPage";
import { VideoProjectPage } from "./routes/VideoProjectPage";
import { VideoProjectsPage } from "./routes/VideoProjectsPage";


export function AppRoutes() {
  const isEmbedRoute = Boolean(useMatch("/embed/*"));
  const showLegacyFactoryLink =
    import.meta.env.VITE_SHOW_LEGACY_FACTORY_LINK === "true";

  if (isEmbedRoute) {
    return (
      <Routes>
        <Route path="/embed/:subworkbench" element={<EmbedWorkbenchPage />} />
        <Route path="/embed/*" element={<EmbedWorkbenchPage />} />
      </Routes>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink
          to="/video-projects"
          className="brand"
          aria-label={`${PRODUCT_IDENTITY.display_name_zh} 首页`}
        >
          <span className="brand-mark">{PRODUCT_IDENTITY.short_mark}</span>
          <span>{PRODUCT_IDENTITY.display_name_zh}</span>
        </NavLink>
        <nav aria-label="主导航">
          <NavLink to="/video-projects">视频工作台</NavLink>
          <NavLink to="/tasks">任务中心</NavLink>
          <NavLink to="/products">商品事实</NavLink>
          <NavLink to="/billing">账单</NavLink>
          <NavLink to="/settings/providers">设置</NavLink>
          {showLegacyFactoryLink && <a href="/">短视频工厂</a>}
          <ThemeToggle />
        </nav>
      </header>
      <StorageDegradedBanner />
      <AccessTokenGate />
      <main>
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
        </Routes>
      </main>
    </div>
  );
}
