import { lazy, useEffect, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { ApiProblem, api } from "../api/client";
import type { EmbedClaimResolvedOutput, EmbedSubworkbench } from "../api/embed";
import { RouteChunkBoundary } from "../components/RouteChunkBoundary";
import { PRODUCT_IDENTITY } from "../config/productIdentity";
import {
  fetchAllowedFrameAncestors,
  findForbiddenCredentialParam,
  handleEmbedMessageEvent,
  installInMemoryEmbedAuthProvider,
  isAllowedEmbedSubworkbench,
  isValidMatterRef,
  notifyParentEmbedReady,
  type EmbedSessionPayload,
  type InMemoryEmbedAuthHandle,
} from "../features/embed/embedBridge";
import { applyTheme, resolveInitialTheme } from "../features/theme/theme";

const CompareVersionsPage = lazy(() =>
  import("./CompareVersionsPage").then((m) => ({ default: m.CompareVersionsPage })),
);
const MediaAssetsPage = lazy(() =>
  import("./MediaAssetsPage").then((m) => ({ default: m.MediaAssetsPage })),
);
const VideoProjectPage = lazy(() =>
  import("./VideoProjectPage").then((m) => ({ default: m.VideoProjectPage })),
);

const SUBWORKBENCH_LABELS: Record<EmbedSubworkbench, string> = {
  review: "成片审片与质检",
  "timeline-diff": "分镜时间轴与版本对比",
  "media-upload": "大文件素材上传与裁剪",
  assets: "成片资产库",
};

type EmbedState =
  | { status: "refused"; title: string; detail: string }
  | { status: "loading_config" }
  | { status: "awaiting_session"; allowedOrigins: string[] }
  | { status: "resolving" }
  | { status: "error"; title: string; detail: string; code?: string }
  | { status: "ready"; claim: EmbedClaimResolvedOutput };

export function EmbedWorkbenchPage() {
  const { subworkbench: rawSub = "" } = useParams();
  const [searchParams] = useSearchParams();
  const matterRef = searchParams.get("matter_ref") ?? "";
  const forbiddenParam = findForbiddenCredentialParam(
    typeof window !== "undefined" ? window.location.search : "",
    typeof window !== "undefined" ? window.location.hash : "",
  );
  const subAllowed = isAllowedEmbedSubworkbench(rawSub);
  const matterValid = isValidMatterRef(matterRef);

  const authHandleRef = useRef<InMemoryEmbedAuthHandle | null>(null);
  const resolvedRef = useRef(false);

  const [trimStart, setTrimStart] = useState(0);
  const [trimEnd, setTrimEnd] = useState(15);

  const [state, setState] = useState<EmbedState>(() => {
    if (!subAllowed) {
      return {
        status: "refused",
        title: "该页面不支持受控嵌入模式",
        detail:
          "仅允许嵌入 review（成片审片）、timeline-diff（版本对比）和 media-upload（素材上传与裁剪）三个子工作台。",
      };
    }
    if (forbiddenParam) {
      return {
        status: "refused",
        title: "已拒绝携带 URL 凭据的嵌入请求",
        detail: `检测到不允许的 URL 参数「${forbiddenParam}」。请改用一次性 matter_ref 并通过受控 postMessage 下发会话。`,
      };
    }
    if (!matterValid) {
      return {
        status: "refused",
        title: "缺少或无效的 matter_ref",
        detail: "嵌入子工作台需要有效的一次性 matter_ref 引用，不接受匿名或凭据 URL。",
      };
    }
    return { status: "loading_config" };
  });

  useEffect(() => {
    // Strictly zero storage access inside embedded routes.
    applyTheme(resolveInitialTheme({ readStorage: false }), { persist: false });
  }, []);

  useEffect(() => {
    if (!subAllowed || forbiddenParam || !matterValid) {
      return;
    }

    const controller = new AbortController();
    let mounted = true;
    let allowedOrigins: string[] = [];

    const onSession = (session: EmbedSessionPayload) => {
      if (!mounted) return;
      if (authHandleRef.current) {
        authHandleRef.current.updateSession(session);
      } else {
        authHandleRef.current = installInMemoryEmbedAuthProvider(session);
      }

      if (resolvedRef.current) return;
      resolvedRef.current = true;
      setState({ status: "resolving" });

      void api
        .resolveEmbedClaim(
          matterRef,
          { subworkbench: rawSub },
          { signal: controller.signal },
        )
        .then((claim) => {
          if (!mounted) return;
          setState({ status: "ready", claim });
        })
        .catch((error: unknown) => {
          if (!mounted || controller.signal.aborted) return;
          if (error instanceof ApiProblem) {
            setState({
              status: "error",
              title: error.problem.title || "无法核销嵌入凭证",
              detail: error.problem.detail,
              code: error.problem.code,
            });
            return;
          }
          setState({
            status: "error",
            title: "无法核销嵌入凭证",
            detail: error instanceof Error ? error.message : "请从宿主工作台重新打开。",
          });
        });
    };

    const messageListener = (event: MessageEvent) => {
      handleEmbedMessageEvent(event, {
        allowedOrigins,
        onSession,
      });
    };

    window.addEventListener("message", messageListener);

    void fetchAllowedFrameAncestors(controller.signal).then((origins) => {
      if (!mounted) return;
      allowedOrigins = origins;
      if (origins.length === 0) {
        setState({
          status: "refused",
          title: "当前环境未开启受控嵌入白名单",
          detail:
            "REM_WEB_FRAME_ANCESTORS 默认保持为 'none'。请在宿主白名单中显式配置 HTTPS 来源后再打开子工作台。",
        });
        return;
      }
      setState({ status: "awaiting_session", allowedOrigins: origins });
      notifyParentEmbedReady(origins, rawSub, matterRef);
    });

    return () => {
      mounted = false;
      controller.abort();
      window.removeEventListener("message", messageListener);
      authHandleRef.current?.dispose();
      authHandleRef.current = null;
      resolvedRef.current = false;
    };
  }, [forbiddenParam, matterRef, matterValid, rawSub, subAllowed]);

  const titleLabel = subAllowed
    ? SUBWORKBENCH_LABELS[rawSub]
    : "受控嵌入已拒绝";

  return (
    <div className="embed-shell" data-embed-subworkbench={rawSub}>
      <header className="embed-header">
        <div className="embed-header-title">
          <span className="brand-mark">{PRODUCT_IDENTITY.short_mark}</span>
          <span>{titleLabel}</span>
        </div>
        <span className="embed-badge">受控嵌入 · 仅内存会话</span>
      </header>
      <main>
        {state.status === "refused" && (
          <section className="state-card state-error error-state-card" role="alert">
            <h2>{state.title}</h2>
            <p>{state.detail}</p>
          </section>
        )}

        {state.status === "loading_config" && (
          <section className="state-card" role="status">
            正在校验宿主白名单配置…
          </section>
        )}

        {state.status === "awaiting_session" && (
          <section className="state-card" role="status">
            <h2>等待宿主下发内存会话</h2>
            <p>
              已向受控宿主发送就绪信号，正在等待通过 postMessage 下发临时会话。不会读取或写入浏览器本地存储。
            </p>
          </section>
        )}

        {state.status === "resolving" && (
          <section className="state-card" role="status">
            正在核销一次性 matter_ref 引用…
          </section>
        )}

        {state.status === "error" && (
          <section className="state-card state-error error-state-card" role="alert">
            <h2>{state.title}</h2>
            <p>{state.detail}</p>
            {state.code && (
              <p className="error-state-meta">
                错误码：<code>{state.code}</code>
              </p>
            )}
          </section>
        )}

        <RouteChunkBoundary resetKey={rawSub}>
        {state.status === "ready" &&
          state.claim.subworkbench === "review" &&
          state.claim.project_id && (
            <VideoProjectPage
              embeddedProjectId={state.claim.project_id}
              embedMode="review"
            />
          )}

        {state.status === "ready" &&
          state.claim.subworkbench === "media-upload" &&
          state.claim.project_id && (
            <>
              <section className="embed-trim-panel" aria-label="素材裁剪范围">
                <div>
                  <h2>素材裁剪范围</h2>
                  <p>设置需要导入的起止时间（秒），提交后与项目素材上传一起核对。</p>
                </div>
                <div className="embed-trim-controls">
                  <label htmlFor="embed-trim-start">
                    起始时间：{trimStart}s
                    <input
                      id="embed-trim-start"
                      type="range"
                      min={0}
                      max={Math.max(0, trimEnd - 1)}
                      value={trimStart}
                      onChange={(event) => setTrimStart(Number(event.target.value))}
                    />
                  </label>
                  <label htmlFor="embed-trim-end">
                    结束时间：{trimEnd}s
                    <input
                      id="embed-trim-end"
                      type="range"
                      min={trimStart + 1}
                      max={180}
                      value={trimEnd}
                      onChange={(event) => setTrimEnd(Number(event.target.value))}
                    />
                  </label>
                </div>
              </section>
              <VideoProjectPage
                embeddedProjectId={state.claim.project_id}
                embedMode="media-upload"
              />
            </>
          )}

        {state.status === "ready" &&
          state.claim.subworkbench === "timeline-diff" &&
          state.claim.script_id &&
          state.claim.control_version_id &&
          state.claim.variant_version_id && (
            <CompareVersionsPage
              embeddedParams={{
                scriptId: state.claim.script_id,
                control: state.claim.control_version_id,
                variant: state.claim.variant_version_id,
              }}
            />
          )}

        {state.status === "ready" && state.claim.subworkbench === "assets" && (
          <MediaAssetsPage embedded />
        )}
        </RouteChunkBoundary>
      </main>
    </div>
  );
}
