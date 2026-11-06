import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiProblem, api, type VideoProject } from "../api/client";

const SCENES: Record<string, { code: string; label: string }> = {
  product_direct: { code: "S1", label: "商品直拍" },
  brand_campaign: { code: "S2", label: "品牌宣传片" },
  influencer_remix: { code: "S3", label: "网红二创" },
  live_shoot_to_video: { code: "S4", label: "实拍素材生成" },
  brand_vlog: { code: "S5", label: "品牌VLOG" },
  fast_mode: { code: "FAST", label: "快速模式" },
};

const PROJECT_STATUS: Record<string, string> = {
  draft: "草稿",
  running: "进行中",
  awaiting_approval: "等待审批",
  completed: "已完成",
  failed: "已失败",
};

const STEP_STATUS: Record<string, string> = {
  pending: "待执行",
  running: "执行中",
  completed: "已完成",
  skipped: "已跳过",
  failed: "失败",
};

const GATES: Record<string, string> = {
  script: "脚本 Gate",
  keyframe: "关键帧 Gate",
  clip: "片段 Gate",
  final: "终审 Gate",
};

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

export function VideoProjectPage() {
  const { projectId = "" } = useParams();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("手动跳过当前步骤");
  const [rationale, setRationale] = useState("");
  const project = useQuery({
    queryKey: ["video-project", projectId],
    queryFn: () => api.getVideoProject(projectId),
    enabled: Boolean(projectId),
    refetchInterval: (query) =>
      query.state.data?.status === "running" ? 2000 : false,
  });

  const update = (data: VideoProject) => {
    queryClient.setQueryData(["video-project", projectId], data);
  };
  const run = useMutation({
    mutationFn: () => api.runVideoProjectStep(projectId),
    onSuccess: update,
  });
  const skip = useMutation({
    mutationFn: () => api.skipVideoProjectStep(projectId, reason.trim()),
    onSuccess: update,
  });
  const decide = useMutation({
    mutationFn: (decision: "approved" | "rejected") =>
      api.decideVideoProjectGate(projectId, {
        decision,
        ...(rationale.trim() ? { rationale: rationale.trim() } : {}),
      }),
    onSuccess: update,
  });

  if (project.isPending) {
    return <div className="state-card">正在读取项目…</div>;
  }
  if (project.isError) {
    return (
      <div className="state-card state-error">
        项目读取失败：{problemMessage(project.error)}
      </div>
    );
  }
  if (!project.data) {
    return <div className="state-card state-error">项目不存在。</div>;
  }

  const data = project.data;
  const scene = SCENES[data.scene_key] ?? { code: "S?", label: data.scene_key };
  const current = data.steps[data.current_step_index];
  const stepRunning = current?.status === "running";
  const canRun =
    (data.status === "draft" || data.status === "running") && !stepRunning;
  const isGate = data.status === "awaiting_approval";
  const hasArtifact = data.steps.some((step) => {
    const value = step.output?.["data"];
    return (
      value !== null &&
      typeof value === "object" &&
      typeof (value as { storage_path?: unknown }).storage_path === "string"
    );
  });
  const actionError = problemMessage(
    run.error ?? skip.error ?? decide.error,
  );

  return (
    <section className="page page-wide video-project-page">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            {scene.code} · {scene.label}
          </p>
          <h1>{data.title}</h1>
          <p>项目状态：{PROJECT_STATUS[data.status] ?? data.status}</p>
        </div>
        <Link className="button button-secondary" to="/video-projects">
          返回场景
        </Link>
      </div>

      <div className="project-progress">
        <span>
          当前步骤 {Math.min(data.current_step_index + 1, data.steps.length)} / {data.steps.length}
        </span>
        <div>
          <i
            style={{
              width: `${Math.round(
                (Math.min(data.current_step_index, data.steps.length) /
                  Math.max(data.steps.length, 1)) *
                  100,
              )}%`,
            }}
          />
        </div>
        {current && <strong>{current.label}</strong>}
      </div>

      {hasArtifact && (
        <div className="project-preview">
          <div>
            <p className="eyebrow">FINAL CUT</p>
            <h2>成片预览</h2>
          </div>
          <video
            controls
            src={`/api/v1/video-projects/${data.id}/artifact`}
          />
        </div>
      )}

      <div className="project-layout">
        <div className="project-timeline">
          {data.steps.map((step, index) => (
            <article
              key={step.key}
              className={`step-card step-${step.status} ${
                index === data.current_step_index ? "step-current" : ""
              }`}
            >
              <header>
                <span>{String(index + 1).padStart(2, "0")}</span>
                <div>
                  <h2>{step.label}</h2>
                  <small>{step.key}</small>
                </div>
                <em>{STEP_STATUS[step.status] ?? step.status}</em>
              </header>
              {step.gate_after && (
                <p className="step-gate">{GATES[step.gate_after] ?? step.gate_after}</p>
              )}
              {step.output && (
                <details>
                  <summary>查看输出</summary>
                  <pre>{JSON.stringify(step.output, null, 2)}</pre>
                </details>
              )}
              {step.error_code && (
                <p className="provider-error">
                  {step.error_code} · {step.error_message}
                </p>
              )}
            </article>
          ))}
        </div>

        <aside className="project-sidebar">
          <h2>下一步</h2>
          {(canRun || stepRunning) && current && (
            <>
              <p>
                当前：<strong>{current.label}</strong>
              </p>
              {stepRunning ? (
                <p className="provider-notice">执行中，页面会自动刷新…</p>
              ) : (
                <button
                  className="button button-primary"
                  type="button"
                  onClick={() => run.mutate()}
                  disabled={run.isPending}
                >
                  {run.isPending ? "提交中…" : "运行下一步"}
                </button>
              )}
              <label>
                跳过原因
                <input
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                />
              </label>
              <button
                className="button button-secondary"
                type="button"
                onClick={() => skip.mutate()}
                disabled={!reason.trim() || skip.isPending || stepRunning}
              >
                {skip.isPending ? "跳过中…" : "跳过当前步骤"}
              </button>
            </>
          )}

          {isGate && (
            <>
              <p>
                当前步骤已完成，等待人工审批：
                <strong>{current?.label}</strong>
              </p>
              <label>
                审批说明
                <textarea
                  value={rationale}
                  onChange={(event) => setRationale(event.target.value)}
                  rows={3}
                  placeholder="可选"
                />
              </label>
              <button
                className="button button-primary"
                type="button"
                onClick={() => decide.mutate("approved")}
                disabled={decide.isPending}
              >
                审批通过
              </button>
              <button
                className="button button-secondary provider-danger"
                type="button"
                onClick={() => decide.mutate("rejected")}
                disabled={decide.isPending}
              >
                驳回
              </button>
            </>
          )}

          {(data.status === "completed" || data.status === "failed") && (
            <p>项目已结束，没有可执行的下一步。</p>
          )}

          {actionError && <p className="provider-error">{actionError}</p>}

          <div className="project-note">
            <strong>真实执行已接入。</strong>
            <p>
              文本、视频和合成步骤使用真实 provider；图像与 TTS
              步骤当前会返回 blocked，需要先跳过。视频步骤异步执行，页面每 2
              秒自动刷新。
            </p>
          </div>
        </aside>
      </div>
    </section>
  );
}
