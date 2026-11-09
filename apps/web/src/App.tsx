import { lazy, Suspense } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";

import { BillingPage } from "./routes/BillingPage";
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

const DecisionWorkbenchPrototypePage = import.meta.env.DEV
  ? lazy(() => import("./routes/DecisionWorkbenchPrototypePage").then((module) => ({ default: module.DecisionWorkbenchPrototypePage })))
  : null;

export function AppRoutes() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink to="/video-projects" className="brand" aria-label="SV-Agent 首页">
          <span className="brand-mark">FF</span>
          <span>SV-Agent <span className="nav-muted">· FactFrame</span></span>
        </NavLink>
        <nav aria-label="主导航">
          <NavLink to="/video-projects">视频工作台</NavLink>
          <NavLink to="/sv-agent/tasks">SV-Agent</NavLink>
          <NavLink to="/products">商品事实</NavLink>
          <NavLink to="/billing">账单</NavLink>
          <NavLink to="/settings/providers">设置</NavLink>
          <a href="/">短视频工厂</a>
        </nav>
      </header>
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
          <Route path="/sv-agent/tasks" element={<TaskInboxPage />} />
          <Route path="/video-projects" element={<VideoProjectsPage />} />
          <Route path="/video-projects/:projectId" element={<VideoProjectPage />} />
          <Route path="/billing" element={<BillingPage />} />
          <Route path="/sv-agent/tasks/new" element={<NewTaskPage />} />
          <Route path="/sv-agent/tasks/:taskId/approval-replay" element={<ApprovalReplayPage />} />
          <Route path="/sv-agent/tasks/:taskId/evidence" element={<EvidenceArtifactsPage />} />
          <Route path="/sv-agent/tasks/:taskId" element={<MissionControlPage />} />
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
          {DecisionWorkbenchPrototypePage && <Route path="/prototype/momcozy-decision-workbench" element={<Suspense fallback={<div className="state-card">正在打开原型…</div>}><DecisionWorkbenchPrototypePage /></Suspense>} />}
        </Routes>
      </main>
    </div>
  );
}
