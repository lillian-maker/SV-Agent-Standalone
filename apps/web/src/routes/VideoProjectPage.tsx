import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { AuthorizedVideo } from "../features/auth/AuthorizedVideo";
import { ConfirmDialog } from "../components/ConfirmDialog";
import {
  pollingIntervalWithBackoff,
  useDocumentHidden,
  useRefetchOnVisible,
} from "../features/polling/useVisibilityPolling";
import {
  ApiProblem,
  api,
  getAuthorizedMediaUrl,
  getMediaDirectUrl,
  type FactGateReport,
  type MediaResource,
  type VideoGateDecision,
  type VideoProject,
  type VideoProjectReceipt,
  type VideoProjectStep,
} from "../api/client";
import { VideoStepReconciliationPanel } from "../components/VideoStepReconciliationPanel";

const SCENES: Record<string, { code: string; label: string }> = {
  product_direct: { code: "S1", label: "商品直拍" },
  brand_campaign: { code: "S2", label: "品牌宣传片" },
  influencer_remix: { code: "S3", label: "网红二创" },
  live_shoot_to_video: { code: "S4", label: "实拍素材生成" },
  brand_vlog: { code: "S5", label: "品牌VLOG" },
  fast_mode: { code: "FAST", label: "快速模式" },
};

const SCENE_ROUTES: Record<string, string> = {
  product_direct: "/s1",
  brand_campaign: "/s2",
  influencer_remix: "/s3",
  live_shoot_to_video: "/s4",
  brand_vlog: "/s5",
  fast_mode: "/s6",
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

const ASSET_KINDS: Record<string, "source_video" | "live_footage"> = {
  influencer_remix: "source_video",
  live_shoot_to_video: "live_footage",
};

const ASSET_LABELS: Record<string, string> = {
  source_video: "源视频",
  live_footage: "实拍素材",
};

const HUMAN_VERDICTS: Record<string, string> = {
  pass: "通过",
  revise: "需修改",
  reject: "驳回",
};

const CHECK_STATUS: Record<string, string> = {
  pass: "通过",
  warn: "警告",
  fail: "失败",
};

const CHECK_STATUS_RANK: Record<string, number> = {
  fail: 0,
  warn: 1,
  pass: 2,
};

const RECEIPT_OPERATIONS: Record<string, string> = {
  image: "图像",
  video: "视频",
  tts: "配音",
};

const RECEIPT_UNITS: Record<string, string> = {
  images: "张",
  seconds: "秒",
  characters: "字符",
};

const RECEIPT_STATUS: Record<string, string> = {
  succeeded: "成功",
  failed: "失败",
};

const RECEIPT_COST_BASIS: Record<string, string> = {
  unpriced: "未计价",
};

const COMPLIANCE_STEP_KEY = "compliance";

const UNRECONCILED_ERROR_CODES = new Set([
  "VIDEO_SUBMIT_UNRECONCILED",
  "IMAGE_SUBMIT_UNRECONCILED",
  "TTS_SUBMIT_UNRECONCILED",
]);

const PAID_PROVIDER_KINDS = new Set(["image", "video", "voice", "music"]);

const FINAL_ASSEMBLY_STEP_KEY = "assemble_final";

function enumLabel(map: Record<string, string>, value: string): ReactNode {
  return map[value] ?? <code className="enum-fallback">{value}</code>;
}

function stepSkipReason(step: VideoProjectStep): string | null {
  const reason = step.output?.["reason"];
  if (typeof reason !== "string" || reason.trim().length === 0) return null;
  return reason;
}

function stepHasStorageArtifact(step: VideoProjectStep): boolean {
  const value = step.output?.["data"];
  return (
    value !== null &&
    typeof value === "object" &&
    typeof (value as { storage_path?: unknown }).storage_path === "string"
  );
}

function formatStepElapsed(startedAt: string, nowMs: number): string | null {
  const startedMs = Date.parse(startedAt);
  if (Number.isNaN(startedMs)) return null;
  const totalSeconds = Math.max(0, Math.floor((nowMs - startedMs) / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function formatStartedAt(startedAt: string): string {
  const parsed = new Date(startedAt);
  if (Number.isNaN(parsed.getTime())) return startedAt;
  return parsed.toLocaleString();
}

function problemMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) {
    if (error.problem.code.startsWith("FACT_")) {
      return `${error.problem.code}：${error.problem.detail}`;
    }
    return error.problem.detail;
  }
  if (error instanceof Error) return error.message;
  return null;
}

function receiptUnits(receipt: VideoProjectReceipt): Record<string, number> {
  const units = receipt.payload.units;
  if (!units || typeof units !== "object") return {};
  return Object.fromEntries(
    Object.entries(units).filter(([, value]) => typeof value === "number"),
  );
}

function receiptOperation(receipt: VideoProjectReceipt): string {
  const operation = receipt.payload.operation;
  return typeof operation === "string" ? operation : "unknown";
}

function receiptTotals(receipts: VideoProjectReceipt[]) {
  return receipts
    .filter((receipt) => receipt.event_type.endsWith("provider_completed"))
    .reduce(
      (totals, receipt) => {
        const units = receiptUnits(receipt);
        const operation = receiptOperation(receipt);
        if (operation === "image") totals.images += units.images ?? 0;
        if (operation === "video") totals.videoSeconds += units.seconds ?? 0;
        if (operation === "tts") {
          totals.ttsCharacters += units.characters ?? 0;
          totals.ttsSeconds += units.seconds ?? 0;
        }
        return totals;
      },
      {
        images: 0,
        videoSeconds: 0,
        ttsCharacters: 0,
        ttsSeconds: 0,
      },
    );
}

const FACT_STAGE_LABELS: Record<string, string> = {
  preflight: "执行前事实复验",
  script: "脚本",
  voiceover: "配音",
  subtitle: "字幕",
};

const BINDING_MODE_LABELS: Record<string, string> = {
  bound: "已绑定商品事实快照",
  exempt: "快速模式豁免（未绑定商品事实）",
  legacy_unbound: "存量未绑定项目",
};

function stepFactGate(step: VideoProjectStep): FactGateReport | null {
  const raw = step.output?.fact_gate;
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw as Partial<FactGateReport>;
  if (typeof candidate.passed !== "boolean" || !Array.isArray(candidate.findings)) {
    return null;
  }
  return candidate as FactGateReport;
}

export interface VideoProjectPageProps {
  embeddedProjectId?: string;
  embedMode?: "review" | "media-upload";
}

export function VideoProjectPage({
  embeddedProjectId,
  embedMode,
}: VideoProjectPageProps = {}) {
  const { projectId: routeProjectId = "" } = useParams();
  const projectId = embeddedProjectId ?? routeProjectId;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [rationale, setRationale] = useState("");
  const [promptDraft, setPromptDraft] = useState<string | null>(null);
  const [briefNotice, setBriefNotice] = useState<string | null>(null);
  const [assetFile, setAssetFile] = useState<File | null>(null);
  const [autoAdvance, setAutoAdvance] = useState(false);
  const [reviewer, setReviewer] = useState("");
  const [reviewDecisionChoice, setReviewDecisionChoice] = useState<{
    signature: string;
    decision: "pass" | "revise" | "reject";
  } | null>(null);
  const [checksToggle, setChecksToggle] = useState<{
    signature: string;
    open: boolean;
  } | null>(null);
  const [reviewNotes, setReviewNotes] = useState("");
  const [confirmAction, setConfirmAction] = useState<
    "skip_compliance" | "revise_gate" | "reject_gate" | null
  >(null);
  const hidden = useDocumentHidden();
  const project = useQuery({
    queryKey: ["video-project", projectId],
    queryFn: ({ signal }) => api.getVideoProject(projectId, { signal }),
    enabled: Boolean(projectId),
    refetchInterval: (query) =>
      pollingIntervalWithBackoff({
        active: query.state.data?.status === "running",
        hidden,
        baseMs: 2000,
        failureCount: query.state.fetchFailureCount,
      }),
  });
  const projectRunning = project.data?.status === "running";
  const receipts = useQuery({
    queryKey: ["video-project-receipts", projectId],
    queryFn: ({ signal }) => api.getVideoProjectReceipts(projectId, { signal }),
    enabled: Boolean(projectId),
    refetchInterval: (query) =>
      pollingIntervalWithBackoff({
        active: projectRunning,
        hidden,
        baseMs: 3000,
        failureCount: query.state.fetchFailureCount,
      }),
  });
  useRefetchOnVisible(hidden, Boolean(projectId) && projectRunning, () => {
    void project.refetch();
    void receipts.refetch();
  });
  const scenes = useQuery({
    queryKey: ["video-scenes"],
    queryFn: api.listVideoScenes,
    staleTime: 5 * 60 * 1000,
  });
  const anyStepRunning = Boolean(
    project.data?.steps.some((step) => step.status === "running"),
  );
  const hasArtifact = Boolean(
    project.data?.steps.some(
      (step) =>
        step.key === FINAL_ASSEMBLY_STEP_KEY &&
        step.status === "completed" &&
        stepHasStorageArtifact(step),
    ),
  );
  const review = useQuery({
    queryKey: ["video-project-review", projectId],
    queryFn: ({ signal }) => api.getVideoProjectReview(projectId, { signal }),
    enabled: Boolean(projectId) && hasArtifact,
  });
  const reviewData = review.data;
  const hasFailedChecks = Boolean(
    reviewData &&
      (reviewData.verdict === "fail" ||
        reviewData.checks.some((check) => check.status === "fail")),
  );
  const reviewSignature = reviewData
    ? `${reviewData.created_at}:${reviewData.verdict}:${reviewData.checks
        .map((check) => `${check.key}:${check.status}`)
        .join(",")}`
    : "";
  const rawReviewDecision =
    reviewDecisionChoice && reviewDecisionChoice.signature === reviewSignature
      ? reviewDecisionChoice.decision
      : "revise";
  const effectiveReviewDecision: "pass" | "revise" | "reject" =
    hasFailedChecks && rawReviewDecision === "pass" ? "revise" : rawReviewDecision;
  const defaultChecksExpanded = Boolean(
    reviewData &&
      (reviewData.verdict === "fail" || reviewData.verdict === "warn"),
  );
  const checksExpanded =
    checksToggle && checksToggle.signature === reviewSignature
      ? checksToggle.open
      : defaultChecksExpanded;
  const sortedReviewChecks = reviewData
    ? [...reviewData.checks].sort(
        (left, right) =>
          (CHECK_STATUS_RANK[left.status] ?? 9) -
          (CHECK_STATUS_RANK[right.status] ?? 9),
      )
    : [];
  const budget = useQuery({
    queryKey: ["video-project-budget", projectId],
    queryFn: ({ signal }) => api.getVideoProjectBudget(projectId, { signal }),
    enabled: Boolean(projectId),
    refetchInterval: (query) =>
      pollingIntervalWithBackoff({
        active: anyStepRunning,
        hidden,
        baseMs: 3000,
        failureCount: query.state.fetchFailureCount,
      }),
  });
  useRefetchOnVisible(hidden, Boolean(projectId) && anyStepRunning, () => {
    void budget.refetch();
  });
  const currentForQuery = project.data?.steps[project.data.current_step_index];
  const isGateRejectedForQuery = Boolean(
    project.data &&
      project.data.status === "failed" &&
      currentForQuery?.status === "completed" &&
      currentForQuery.output?.["gate_decision"] === "rejected",
  );
  const reconciliations = useQuery({
    queryKey: ["video-project-reconciliations", projectId],
    queryFn: ({ signal }) => api.getVideoProjectReconciliations(projectId, { signal }),
    enabled: Boolean(projectId) && isGateRejectedForQuery,
  });
  const [clockNowMs, setClockNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!anyStepRunning || hidden) return;
    const timer = window.setInterval(() => setClockNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [anyStepRunning, hidden]);
  useRefetchOnVisible(hidden, anyStepRunning, () => {
    setClockNowMs(Date.now());
  });

  const update = (data: VideoProject) => {
    queryClient.setQueryData(["video-project", projectId], data);
    void queryClient.invalidateQueries({
      queryKey: ["video-project-budget", projectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["video-project-receipts", projectId],
    });
  };
  const run = useMutation({
    mutationFn: () => api.runVideoProjectStep(projectId),
    onSuccess: update,
    onError: () => setAutoAdvance(false),
  });
  const skip = useMutation({
    mutationFn: () => api.skipVideoProjectStep(projectId, reason.trim()),
    onSuccess: (data) => {
      update(data);
      setReason("");
    },
  });
  const decide = useMutation({
    mutationFn: (decision: VideoGateDecision) =>
      api.decideVideoProjectGate(projectId, {
        decision,
        ...(rationale.trim() ? { rationale: rationale.trim() } : {}),
      }),
    onSuccess: update,
  });
  const retry = useMutation({
    mutationFn: () => api.retryVideoProjectFailed(projectId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["video-project", projectId] });
      void queryClient.invalidateQueries({
        queryKey: ["video-project-budget", projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["video-project-receipts", projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["video-project-reconciliations", projectId],
      });
    },
  });
  const duplicate = useMutation({
    mutationFn: () => api.duplicateVideoProject(projectId),
    onSuccess: (created) => {
      navigate(`/video-projects/${created.id}`);
    },
  });
  const updateBrief = useMutation({
    mutationFn: (nextPrompt: string) =>
      api.updateVideoProjectBrief(projectId, {
        brief: { prompt: nextPrompt },
      }),
    onSuccess: (data) => {
      update(data);
      setPromptDraft(null);
      setBriefNotice("已保存补充说明，可继续运行当前步骤。");
    },
  });
  const uploadAsset = useMutation({
    mutationFn: ({
      kind,
      file,
    }: {
      kind: string;
      file: File;
      autoStart?: boolean;
    }) => api.uploadVideoProjectAsset(projectId, kind, file),
    onSuccess: async (_asset, variables) => {
      setAssetFile(null);
      await queryClient.invalidateQueries({
        queryKey: ["video-project", projectId],
      });
      if (variables.autoStart) {
        run.mutate();
      }
    },
  });
  const submitReview = useMutation({
    mutationFn: () =>
      api.recordVideoProjectReview(projectId, {
        reviewer: reviewer.trim(),
        decision: effectiveReviewDecision,
        ...(reviewNotes.trim() ? { notes: reviewNotes.trim() } : {}),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(
        ["video-project-review", projectId],
        data,
      );
      setReviewNotes("");
    },
  });

  const projectData = project.data;
  const activeStep = projectData?.steps[projectData.current_step_index];
  const activeStepRunning = activeStep?.status === "running";
  const activeAssetKind = projectData ? ASSET_KINDS[projectData.scene_key] : undefined;
  const activeHasAsset =
    !activeAssetKind ||
    Boolean(projectData?.assets.some((asset) => asset.kind === activeAssetKind));
  const activeNeedsAsset =
    Boolean(activeStep) &&
    (activeStep?.key === "video_analysis" ||
      (projectData?.scene_key === "live_shoot_to_video" &&
        activeStep?.key === "assemble_final"));
  const activeBlockedByAsset =
    activeNeedsAsset && Boolean(activeAssetKind) && !activeHasAsset;
  const activeCanRun =
    Boolean(projectData) &&
    (projectData?.status === "draft" || projectData?.status === "running") &&
    activeStep?.status === "pending" &&
    !activeStepRunning &&
    !activeBlockedByAsset;

  const budgetExhausted = Boolean(budget.data?.exhausted);
  const budgetExceededSet = new Set<string>(
    budget.data?.exceeded_dimensions && budget.data.exceeded_dimensions.length > 0
      ? budget.data.exceeded_dimensions
      : budget.data
        ? Object.entries(budget.data.remaining)
            .filter(([, rem]) => rem !== null && rem <= 0)
            .map(([key]) => key)
        : [],
  );
  const BUDGET_DIMENSION_LABELS: Record<string, string> = {
    images: "图像",
    video_seconds: "视频秒数",
    tts_characters: "TTS 字符",
    paid_submits: "付费提交",
    text_calls: "文本调用",
    credits: "点数",
  };
  const exceededLabels = Array.from(budgetExceededSet).map(
    (dim) => BUDGET_DIMENSION_LABELS[dim] ?? dim,
  );
  const formatLimit = (limit: number | undefined, suffix = "") => {
    if (limit === undefined) return "—";
    if (limit === 0) return `0${suffix}（已禁止）`;
    return `${limit}${suffix}`;
  };

  const effectiveAutoAdvance = autoAdvance && !budgetExhausted;
  const runMutate = run.mutate;
  const runIsPending = run.isPending;

  useEffect(() => {
    if (!effectiveAutoAdvance || !projectData) return;
    if (
      projectData.status === "awaiting_approval" ||
      projectData.status === "completed" ||
      projectData.status === "failed" ||
      activeBlockedByAsset
    ) {
      return;
    }
    if (activeCanRun && !runIsPending) {
      runMutate();
    }
  }, [
    effectiveAutoAdvance,
    projectData,
    activeBlockedByAsset,
    activeCanRun,
    runIsPending,
    runMutate,
  ]);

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
  const totals = receiptTotals(receipts.data ?? []);
  const providerReceipts = (receipts.data ?? []).filter((receipt) =>
    receipt.event_type.endsWith("provider_completed"),
  );
  const scene = SCENES[data.scene_key] ?? { code: "S?", label: data.scene_key };
  const providerKindByStepKey = new Map(
    (scenes.data ?? [])
      .find((entry) => entry.key === data.scene_key)
      ?.steps.map((entry) => [entry.key, entry.provider_kind] as const) ?? [],
  );
  const stepIsPaid = (step: VideoProjectStep): boolean => {
    const kind = providerKindByStepKey.get(step.key);
    return kind !== null && kind !== undefined && PAID_PROVIDER_KINDS.has(kind);
  };
  const paidCallsInSpan = (() => {
    if (data.status !== "draft" && data.status !== "running") return 0;
    let count = 0;
    for (let index = data.current_step_index; index < data.steps.length; index += 1) {
      const step = data.steps[index];
      if (!step) break;
      if (step.status !== "pending") break;
      if (stepIsPaid(step)) count += 1;
      if (step.gate_after) break;
    }
    return count;
  })();
  const current = data.steps[data.current_step_index];
  // Single source of truth: the top-level derivation (activeStepRunning /
  // activeBlockedByAsset / activeCanRun) also drives autoAdvance, so the
  // action bar can never disagree with it about whether a run is possible.
  const isGate = data.status === "awaiting_approval";
  const isGateRejected =
    data.status === "failed" &&
    current?.status === "completed" &&
    current.output?.["gate_decision"] === "rejected";
  const archivedPendingReconciliation =
    isGateRejected && (reconciliations.data?.pending.length ?? 0) > 0;
  const isStepUnreconciled =
    data.status === "failed" &&
    !isGateRejected &&
    ((retry.error instanceof ApiProblem &&
      UNRECONCILED_ERROR_CODES.has(retry.error.problem.code)) ||
      (current?.error_code !== undefined &&
        current?.error_code !== null &&
        UNRECONCILED_ERROR_CODES.has(current.error_code)));
  const currentBriefPrompt =
    typeof data.brief?.["prompt"] === "string" ? data.brief["prompt"] : "";
  const effectivePrompt = promptDraft ?? currentBriefPrompt;
  const statusDisplay = isGateRejected
    ? "已终止归档"
    : PROJECT_STATUS[data.status] ?? data.status;
  const assemblyData = data.steps.find(
    (step) => step.key === "assemble_final",
  )?.output?.["data"] as Record<string, unknown> | undefined;
  const quality = assemblyData?.["quality"] as
    | Record<string, unknown>
    | undefined;
  const subtitleCount =
    typeof assemblyData?.["subtitle_cue_count"] === "number"
      ? assemblyData["subtitle_cue_count"]
      : 0;
  const hasSubtitles = assemblyData?.["has_subtitles"] === true;
  const qualityNumber = (key: string): number | null =>
    typeof quality?.[key] === "number" ? (quality[key] as number) : null;
  const actionError = problemMessage(
    run.error ??
      skip.error ??
      decide.error ??
      uploadAsset.error ??
      duplicate.error ??
      updateBrief.error,
  );

  return (
    <section
      className="page page-wide video-project-page"
      data-embed-mode={embedMode}
    >
      <div className="page-heading">
        <div>
          <h1>{data.title}</h1>
          <p>
            场景 {scene.code} · {scene.label} · 项目状态：{statusDisplay}
          </p>
          <p className="project-fact-binding-badge">
            {BINDING_MODE_LABELS[data.fact_binding_mode ?? "legacy_unbound"] ??
              "存量未绑定项目"}
            {data.fact_snapshot_id ? (
              <>
                {" "}
                · 快照 <code>{data.fact_snapshot_id.slice(0, 8)}</code>
              </>
            ) : null}
            {data.product_id ? (
              <>
                {" "}
                ·{" "}
                <Link to={`/products/${data.product_id}`}>
                  查看并确认商品事实
                </Link>
              </>
            ) : null}
          </p>
        </div>
        {!embedMode && (
          <Link
            className="button button-secondary"
            to={SCENE_ROUTES[data.scene_key] ?? "/video-projects"}
          >
            返回{scene.label}场景
          </Link>
        )}
      </div>

      {(() => {
        const completedSteps = data.steps.filter(
          (step) => step.status === "completed" || step.status === "skipped",
        ).length;
        const totalSteps = data.steps.length;
        const percent = Math.round((completedSteps / Math.max(totalSteps, 1)) * 100);
        return (
          <div className="project-progress">
            <span>
              已完成 {completedSteps} / {totalSteps} 步
            </span>
            <div
              role="progressbar"
              aria-label="项目执行进度"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
            >
              <i style={{ width: `${percent}%` }} />
            </div>
            {current && <strong>{current.label}</strong>}
          </div>
        );
      })()}

      <section className="project-action-bar" aria-label="当前下一步行动">
        <div className="project-action-summary">
          <strong>
            {isGate
              ? `等待人工审批：${current?.label ?? "当前 Gate"}`
              : isGateRejected
                ? "项目已终止归档（只读）"
                : data.status === "failed"
                  ? `步骤执行失败：${current?.label ?? "当前步骤"}`
                  : activeBlockedByAsset
                    ? `等待上传${ASSET_LABELS[activeAssetKind ?? ""] ?? "素材"}`
                    : activeStepRunning
                      ? `正在执行：${current?.label ?? "当前步骤"}`
                      : activeCanRun && current
                        ? `待执行：${current.label}`
                        : data.status === "completed"
                          ? "全部步骤已完成，请查看成片与质量评审"
                          : "项目已停止"}
          </strong>
          <span>
            {isGate
              ? "请在右侧审批区选择“审批通过”、“退回修改”或“终止归档”。"
              : isGateRejected
                ? archivedPendingReconciliation
                  ? "该项目已终止归档（不可恢复），但仍有待对账的付费提交；请先在右侧完成人工对账，如需重新开始可复制为新项目。"
                  : "该项目为终态且不可恢复，可在右侧点击“复制为新项目”重新开始。"
                : data.status === "failed"
                  ? isStepUnreconciled
                    ? "请先完成右侧提示的人工对账，再决定后续操作。"
                    : "请在右侧失败恢复区点击“重试失败步骤”。"
                  : activeBlockedByAsset
                    ? `请先在右侧上传${ASSET_LABELS[activeAssetKind ?? ""] ?? "素材"}后再运行当前步骤。`
                    : activeStepRunning
                      ? "步骤正在执行，页面会自动刷新。"
                      : data.status === "completed"
                        ? "请查看成片预览与下方质量评审面板。"
                        : effectiveAutoAdvance && activeCanRun
                          ? "已开启连续推进，将在遇到下一个人工 Gate 或完成时自动暂停。"
                          : "非 Gate 步骤可一键连续运行至下一个人工 Gate。"}
            {paidCallsInSpan > 0 && !activeStepRunning && !isGate && activeCanRun
              ? ` 含 ${paidCallsInSpan} 次付费调用。`
              : ""}
          </span>
        </div>
        <div className="project-action-buttons">
          {(activeCanRun || activeStepRunning) && (
            <button
              className="button button-secondary"
              type="button"
              onClick={() => {
                const next = !effectiveAutoAdvance;
                setAutoAdvance(next);
                if (next && activeCanRun && !run.isPending) {
                  run.mutate();
                }
              }}
              disabled={activeBlockedByAsset || budgetExhausted}
            >
              {effectiveAutoAdvance && (activeCanRun || activeStepRunning)
                ? "停止自动运行"
                : "连续运行至下一个 Gate"}
            </button>
          )}
        </div>
      </section>

      {hasArtifact && (
        <div className="project-preview">
          <div>
            <h2>成片预览</h2>
          </div>
          <AuthorizedVideo
            resource={{ kind: "video_project_artifact", projectId: data.id }}
          />
        </div>
      )}

      {budget.isError && (
        <div className="state-card state-error" role="alert">
          预算面板加载失败：{(budget.error as ApiProblem | null)?.message ?? "请稍后重试。"}
        </div>
      )}

      {budget.data && (
        <div className="project-budget" data-testid="project-budget-panel">
          <div
            data-dimension="images"
            data-exceeded={budgetExceededSet.has("images") ? "true" : "false"}
            className={budgetExceededSet.has("images") ? "budget-exceeded" : undefined}
          >
            <span>图像{budgetExceededSet.has("images") ? "（已触顶）" : ""}</span>
            <strong>
              {budget.data.usage.images ?? 0} /{" "}
              {formatLimit(budget.data.limits.images)}
            </strong>
          </div>
          <div
            data-dimension="video_seconds"
            data-exceeded={budgetExceededSet.has("video_seconds") ? "true" : "false"}
            className={budgetExceededSet.has("video_seconds") ? "budget-exceeded" : undefined}
          >
            <span>视频秒数{budgetExceededSet.has("video_seconds") ? "（已触顶）" : ""}</span>
            <strong>
              {(budget.data.usage.video_seconds ?? 0).toFixed(1)}s /{" "}
              {budget.data.limits.video_seconds === 0
                ? "0s（已禁止）"
                : budget.data.limits.video_seconds !== undefined
                  ? `${budget.data.limits.video_seconds.toFixed(0)}s`
                  : "—"}
            </strong>
          </div>
          <div
            data-dimension="tts_characters"
            data-exceeded={budgetExceededSet.has("tts_characters") ? "true" : "false"}
            className={budgetExceededSet.has("tts_characters") ? "budget-exceeded" : undefined}
          >
            <span>TTS 字符{budgetExceededSet.has("tts_characters") ? "（已触顶）" : ""}</span>
            <strong>
              {budget.data.usage.tts_characters ?? 0} /{" "}
              {formatLimit(budget.data.limits.tts_characters)}
            </strong>
          </div>
          <div
            data-dimension="paid_submits"
            data-exceeded={budgetExceededSet.has("paid_submits") ? "true" : "false"}
            className={budgetExceededSet.has("paid_submits") ? "budget-exceeded" : undefined}
          >
            <span>付费提交{budgetExceededSet.has("paid_submits") ? "（已触顶）" : ""}</span>
            <strong>
              {budget.data.usage.paid_submits ?? 0} /{" "}
              {formatLimit(budget.data.limits.paid_submits)}
            </strong>
          </div>
          {budget.data.limits.text_calls !== undefined && (
            <div
              data-dimension="text_calls"
              data-exceeded={budgetExceededSet.has("text_calls") ? "true" : "false"}
              className={budgetExceededSet.has("text_calls") ? "budget-exceeded" : undefined}
            >
              <span>文本调用{budgetExceededSet.has("text_calls") ? "（已触顶）" : ""}</span>
              <strong>
                {budget.data.usage.text_calls ?? 0} /{" "}
                {formatLimit(budget.data.limits.text_calls)}
              </strong>
            </div>
          )}
          {budget.data.limits.credits !== undefined && (
            <div
              data-dimension="credits"
              data-exceeded={budgetExceededSet.has("credits") ? "true" : "false"}
              className={budgetExceededSet.has("credits") ? "budget-exceeded" : undefined}
            >
              <span>点数{budgetExceededSet.has("credits") ? "（已触顶）" : ""}</span>
              <strong>
                {budget.data.usage.credits ?? 0} /{" "}
                {formatLimit(budget.data.limits.credits)}
              </strong>
              <small className="budget-meta">
                {budget.data.is_legacy_unpriced
                  ? "历史未计价"
                  : budget.data.price_card_version
                    ? `价卡 ${budget.data.price_card_version} · 合成计量 ¥${budget.data.estimated_cost_cny ?? "0.000000"}`
                    : "合成计量"}
              </small>
            </div>
          )}
        </div>
      )}
      {budgetExhausted && (
        <p className="provider-notice budget-exhausted-banner" role="alert">
          项目付费用量已达配置上限
          {exceededLabels.length > 0 ? `（超限项：${exceededLabels.join("、")}）` : ""}
          。已有任务仍可恢复，新的付费调用会在提交前被拒绝，自动推进已停止。
        </p>
      )}

      {assemblyData && (
        <div className="project-quality">
          <div>
            <span>字幕</span>
            <strong>{hasSubtitles ? `${subtitleCount} 条` : "无"}</strong>
          </div>
          <div>
            <span>平均音量</span>
            <strong>
              {qualityNumber("mean_volume_db") !== null
                ? `${qualityNumber("mean_volume_db")} dB`
                : "—"}
            </strong>
          </div>
          <div>
            <span>峰值</span>
            <strong>
              {qualityNumber("max_volume_db") !== null
                ? `${qualityNumber("max_volume_db")} dB`
                : "—"}
            </strong>
          </div>
          <div>
            <span>静音 / 黑帧</span>
            <strong>
              {qualityNumber("silence_seconds") ?? "—"}s /{" "}
              {qualityNumber("black_seconds") ?? "—"}s
            </strong>
          </div>
        </div>
      )}

      {review.isError && (
        <div className="state-card state-error" role="alert">
          技术检查面板加载失败：{(review.error as ApiProblem | null)?.message ?? "请稍后重试。"}
        </div>
      )}

      {review.data && (
        <div className="project-review">
          {data.scene_key === "fast_mode" && (
            <p className="provider-notice">
              快速模式不含人工 Gate，成片未经过人工评审。
            </p>
          )}
          <div className="review-heading">
            <div>
              <h2>质量评审</h2>
            </div>
            <span className={`review-verdict review-${review.data.verdict}`}>
              {review.data.verdict === "pass"
                ? "技术检查通过"
                : review.data.verdict === "warn"
                  ? "有警告"
                  : "技术检查失败"}
            </span>
          </div>
          <p>
            人工结论：
            <strong>
              {review.data.human_review
                ? enumLabel(HUMAN_VERDICTS, review.data.human_review.decision)
                : "待评审"}
            </strong>
            {review.data.human_review
              ? ` · ${review.data.human_review.reviewer}`
              : ""}
          </p>
          <a
            className="button button-secondary"
            href={getMediaDirectUrl({
              kind: "video_project_review_bundle",
              projectId: data.id,
            })}
            onClick={(event) => {
              event.preventDefault();
              const resource: MediaResource = {
                kind: "video_project_review_bundle",
                projectId: data.id,
              };
              void getAuthorizedMediaUrl(resource).then((url) => {
                const link = document.createElement("a");
                link.href = url;
                link.click();
              });
            }}
          >
            下载评审包
          </a>
          <details
            open={checksExpanded}
            onToggle={(event) =>
              setChecksToggle({
                signature: reviewSignature,
                open: event.currentTarget.open,
              })
            }
          >
            <summary>查看检查项</summary>
            <ul className="review-checks">
              {sortedReviewChecks.map((check) => (
                <li key={check.key} className={`review-check-${check.status}`}>
                  <strong>{check.label}</strong>
                  <span>{enumLabel(CHECK_STATUS, check.status)}</span>
                  <p>{check.detail}</p>
                </li>
              ))}
            </ul>
          </details>
          {review.data.fact_traceability && (
            <div className="review-fact-traceability">
              <h3>商品事实追溯链</h3>
              <p>
                绑定模式：
                <strong>
                  {BINDING_MODE_LABELS[
                    review.data.fact_traceability.binding_mode
                  ] ?? review.data.fact_traceability.binding_mode}
                </strong>
                {review.data.fact_snapshot_id ? (
                  <>
                    {" "}
                    · 快照 ID：<code>{review.data.fact_snapshot_id}</code>
                  </>
                ) : null}
              </p>
              {(review.data.fact_traceability.claims ?? []).length > 0 ? (
                <ul>
                  {(review.data.fact_traceability.claims ?? []).map((claim, idx) => (
                    <li key={`${claim.fact_id}-${claim.stage}-${idx}`}>
                      <span>
                        [{FACT_STAGE_LABELS[claim.stage] ?? claim.stage}]{" "}
                        {claim.claim_text}
                      </span>{" "}
                      <small>
                        → 事实 <code>{claim.fact_id.slice(0, 8)}</code>（
                        {claim.fact_status} · {claim.evidence?.locator ?? "—"}）
                      </small>
                    </li>
                  ))}
                </ul>
              ) : (
                <small>暂无可追溯的商品声明记录。</small>
              )}
            </div>
          )}
          <form
            className="review-form"
            onSubmit={(event) => {
              event.preventDefault();
              if (hasFailedChecks && effectiveReviewDecision === "pass") return;
              submitReview.mutate();
            }}
          >
            <label>
              评审人
              <input
                value={reviewer}
                onChange={(event) => setReviewer(event.target.value)}
                required
              />
            </label>
            <label>
              人工结论
              <select
                value={effectiveReviewDecision}
                onChange={(event) =>
                  setReviewDecisionChoice({
                    signature: reviewSignature,
                    decision: event.target.value as "pass" | "revise" | "reject",
                  })
                }
              >
                <option value="pass" disabled={hasFailedChecks}>
                  通过
                </option>
                <option value="revise">需要修改</option>
                <option value="reject">拒绝</option>
              </select>
            </label>
            {hasFailedChecks && (
              <p className="provider-notice">技术检查未通过，不能选择通过</p>
            )}
            <label>
              备注
              <textarea
                value={reviewNotes}
                onChange={(event) => setReviewNotes(event.target.value)}
                rows={2}
              />
            </label>
            <button
              className="button button-primary"
              type="submit"
              disabled={
                !reviewer.trim() ||
                submitReview.isPending ||
                (hasFailedChecks && effectiveReviewDecision === "pass")
              }
            >
              {submitReview.isPending ? "记录中…" : "记录人工结论"}
            </button>
            {problemMessage(submitReview.error) && (
              <p className="provider-error">
                {problemMessage(submitReview.error)}
              </p>
            )}
          </form>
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
                <span>{index + 1}</span>
                <div>
                  <h2>{step.label}</h2>
                  <small>{step.key}</small>
                </div>
                <em>{STEP_STATUS[step.status] ?? step.status}</em>
                {stepIsPaid(step) && <em>付费</em>}
              </header>
              {step.status === "skipped" && stepSkipReason(step) && (
                <small>跳过原因：{stepSkipReason(step)}</small>
              )}
              {step.gate_after && (
                <p className="step-gate">{GATES[step.gate_after] ?? step.gate_after}</p>
              )}
              {step.status === "running" && step.started_at && (
                <p className="provider-notice">
                  已执行 {formatStepElapsed(step.started_at, clockNowMs) ?? "--:--"} · 开始于{" "}
                  {formatStartedAt(step.started_at)}
                </p>
              )}
              {(() => {
                const factGate = stepFactGate(step);
                if (!factGate || factGate.passed) return null;
                return (
                  <div className="fact-gate-alert state-error" role="alert">
                    <strong>
                      事实门禁已拦截（
                      {FACT_STAGE_LABELS[factGate.stage] ?? factGate.stage}）
                    </strong>
                    <ul>
                      {factGate.findings.map((finding, fIdx) => (
                        <li key={`${finding.rule_id}-${finding.path}-${fIdx}`}>
                          {finding.offending_text ? (
                            <p>
                              问题文本：<mark>{finding.offending_text}</mark>
                            </p>
                          ) : null}
                          <p>
                            {finding.missing_fact_id ? (
                              <>
                                关联未确认/降级事实：
                                <strong>
                                  {finding.missing_fact_claim ??
                                    finding.missing_fact_id}
                                </strong>
                                （状态：{finding.missing_fact_status ?? "unknown"}）
                              </>
                            ) : (
                              "快照中无对应的已确认或已锁定事实。"
                            )}
                          </p>
                          <small>{finding.message}</small>
                          {finding.confirm_path && (
                            <p>
                              <Link to={finding.confirm_path}>
                                前往商品事实页确认
                              </Link>
                            </p>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })()}
              {step.error_code && (
                <p className="provider-error">
                  {step.error_message || "步骤执行失败，请查看技术详情。"}
                </p>
              )}
              {(step.output || step.error_code) && (
                <details>
                  <summary>查看技术详情</summary>
                  {step.error_code && (
                    <p className="error-state-meta">
                      错误码：<code>{step.error_code}</code>
                    </p>
                  )}
                  {step.output && (
                    <pre>{JSON.stringify(step.output, null, 2)}</pre>
                  )}
                </details>
              )}
            </article>
          ))}
        </div>

        <aside className="project-sidebar">
          {activeAssetKind && (
            <div className="project-assets">
              <h2>{ASSET_LABELS[activeAssetKind] ?? "素材"}</h2>
              <p>
                {activeHasAsset
                  ? "素材已就绪，视频分析会抽帧读取。"
                  : `该场景需要上传${ASSET_LABELS[activeAssetKind] ?? "素材"}后才能运行分析或合成。`}
              </p>
              {data.assets
                .filter((asset) => asset.kind === activeAssetKind)
                .map((asset) => (
                  <div className="asset-row" key={asset.id}>
                    <span>
                      {asset.width ?? "?"}×{asset.height ?? "?"} ·{" "}
                      {asset.duration_seconds?.toFixed(1) ?? "?"}s ·{" "}
                      {(asset.size_bytes / 1024 / 1024).toFixed(1)}MB
                    </span>
                    <a
                      href={getMediaDirectUrl({
                        kind: "video_project_asset",
                        projectId: data.id,
                        assetId: asset.id,
                      })}
                      target="_blank"
                      rel="noreferrer"
                      onClick={(event) => {
                        event.preventDefault();
                        const resource: MediaResource = {
                          kind: "video_project_asset",
                          projectId: data.id,
                          assetId: asset.id,
                        };
                        void getAuthorizedMediaUrl(resource).then((url) => {
                          window.open(url, "_blank", "noreferrer");
                        });
                      }}
                    >
                      查看
                    </a>
                  </div>
                ))}
              <input
                type="file"
                aria-label={`上传${ASSET_LABELS[activeAssetKind] ?? "素材"}`}
                accept="video/mp4,video/quicktime,video/webm,video/x-m4v"
                onChange={(event) =>
                  setAssetFile(event.target.files?.[0] ?? null)
                }
              />
              <div className="asset-upload-actions">
                <button
                  className="button button-primary"
                  type="button"
                  onClick={() => {
                    if (assetFile) {
                      uploadAsset.mutate({
                        kind: activeAssetKind,
                        file: assetFile,
                        autoStart: true,
                      });
                    }
                  }}
                  disabled={!assetFile || uploadAsset.isPending}
                >
                  {uploadAsset.isPending ? "上传中…" : "上传并开始运行"}
                </button>
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={() => {
                    if (assetFile) {
                      uploadAsset.mutate({
                        kind: activeAssetKind,
                        file: assetFile,
                      });
                    }
                  }}
                  disabled={!assetFile || uploadAsset.isPending}
                >
                  {uploadAsset.isPending ? "上传中…" : "上传素材"}
                </button>
              </div>
            </div>
          )}

          <h2>下一步</h2>
          {activeBlockedByAsset && (
            <p className="provider-notice">
              当前步骤需要先上传
              {ASSET_LABELS[activeAssetKind ?? ""] ?? "素材"}。
            </p>
          )}
          {(activeCanRun || activeStepRunning || activeBlockedByAsset) && current && (
            <>
              <p>
                当前：<strong>{current.label}</strong>
              </p>
              {activeStepRunning ? (
                <p className="provider-notice">执行中，页面会自动刷新…</p>
              ) : (
                <>
                  <button
                    className="button button-primary"
                    type="button"
                    onClick={() => run.mutate()}
                    disabled={run.isPending || activeBlockedByAsset || budgetExhausted}
                  >
                    {run.isPending ? "提交中…" : "运行下一步"}
                  </button>
                  {activeCanRun && (
                    <form
                      className="brief-update-form"
                      onSubmit={(event) => {
                        event.preventDefault();
                        setBriefNotice(null);
                        updateBrief.mutate(effectivePrompt.trim());
                      }}
                    >
                      <label>
                        补充说明（可修改后重跑）
                        <textarea
                          value={effectivePrompt}
                          onChange={(event) => {
                            setPromptDraft(event.target.value);
                            setBriefNotice(null);
                          }}
                          rows={2}
                          placeholder="调整本步执行时的补充方向"
                        />
                      </label>
                      <button
                        className="button button-secondary"
                        type="submit"
                        disabled={
                          updateBrief.isPending ||
                          effectivePrompt.trim() === currentBriefPrompt.trim()
                        }
                      >
                        {updateBrief.isPending ? "保存中…" : "保存补充说明"}
                      </button>
                      {briefNotice && (
                        <p className="provider-notice" role="status">
                          {briefNotice}
                        </p>
                      )}
                    </form>
                  )}
                </>
              )}
              <label>
                跳过原因
                <input
                  value={reason}
                  placeholder="必填，说明为什么跳过该步骤"
                  onChange={(event) => setReason(event.target.value)}
                />
              </label>
              <button
                className="button button-secondary"
                type="button"
                onClick={() => {
                  if (current.key === COMPLIANCE_STEP_KEY) {
                    setConfirmAction("skip_compliance");
                    return;
                  }
                  skip.mutate();
                }}
                disabled={!reason.trim() || skip.isPending || activeStepRunning}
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
                className="button button-secondary"
                type="button"
                onClick={() => setConfirmAction("revise_gate")}
                disabled={decide.isPending || !rationale.trim()}
              >
                退回修改
              </button>
              <p className="provider-hint">
                退回修改后可调整补充说明并重跑当前步骤；已消耗的付费预算不会清零。
              </p>
              <button
                className="button button-secondary provider-danger"
                type="button"
                onClick={() => setConfirmAction("reject_gate")}
                disabled={decide.isPending}
              >
                终止归档
              </button>
            </>
          )}

          {data.status === "completed" && (
            <p>项目已结束，没有可执行的下一步。</p>
          )}

          {isGateRejected && (
            <div className="project-recovery">
              <h2>项目已终止归档</h2>
              <p className="provider-notice">
                当前步骤在 Gate 已终止归档（终态，不可恢复）。如需基于当前输入重新开始，请复制为新项目。
              </p>
              <button
                className="button button-primary"
                type="button"
                onClick={() => duplicate.mutate()}
                disabled={duplicate.isPending}
              >
                {duplicate.isPending ? "正在复制…" : "复制为新项目"}
              </button>
              {archivedPendingReconciliation && (
                <>
                  <p className="provider-notice">
                    归档项目不可恢复运行，但仍需完成以下待对账记录的账务核销。
                  </p>
                  <VideoStepReconciliationPanel projectId={data.id} />
                </>
              )}
            </div>
          )}

          {data.status === "failed" && !isGateRejected && current && (
            <div className="project-recovery">
              <h2>失败恢复</h2>
              <p>
                失败步骤：<strong>{current.label}</strong>
              </p>
              {current.error_code && <p>错误码：{current.error_code}</p>}
              {(() => {
                if (isStepUnreconciled) {
                  return (
                    <>
                      <p className="provider-notice">
                        上一次提交可能已到达 provider，需人工对账后才能重试。
                      </p>
                      <VideoStepReconciliationPanel projectId={data.id} />
                    </>
                  );
                }
                if (current.status === "failed") {
                  return (
                    <button
                      className="button button-primary"
                      type="button"
                      onClick={() => retry.mutate()}
                      disabled={retry.isPending}
                    >
                      {retry.isPending ? "正在恢复…" : "重试失败步骤"}
                    </button>
                  );
                }
                return (
                  <p className="provider-notice">
                    当前步骤无法直接重试，请在右侧确认状态或返回场景页重新创建项目。
                  </p>
                );
              })()}
              {retry.error instanceof ApiProblem &&
                !UNRECONCILED_ERROR_CODES.has(retry.error.problem.code) && (
                  <p className="provider-error">
                    {problemMessage(retry.error)}
                  </p>
                )}
            </div>
          )}

          {actionError && <p className="provider-error">{actionError}</p>}

          <div className="project-note">
            <strong>真实执行已接入。</strong>
            <p>
              文本、图像、视频、TTS 与合成步骤均使用真实 provider；图像和视频异步执行，页面每 2
              秒自动刷新。费用金额等待账单 API，当前只记录用量。
            </p>
          </div>
        </aside>
      </div>

      <div className="project-receipts">
        <div className="page-heading">
          <div>
            <h2>Provider 用量</h2>
            <p>
              只统计 provider_completed；恢复执行不重复计量。费用金额等待账单 API。
            </p>
          </div>
        </div>
        <div className="receipt-summary">
          <div>
            <span>图片</span>
            <strong>{totals.images}</strong>
          </div>
          <div>
            <span>视频</span>
            <strong>{totals.videoSeconds.toFixed(1)}s</strong>
          </div>
          <div>
            <span>配音字符</span>
            <strong>{totals.ttsCharacters}</strong>
          </div>
          <div>
            <span>配音时长</span>
            <strong>{totals.ttsSeconds.toFixed(1)}s</strong>
          </div>
        </div>
        {receipts.isError && (
          <p className="provider-error">
            回执读取失败：{problemMessage(receipts.error)}
          </p>
        )}
        {!receipts.isError && providerReceipts.length === 0 && (
          <p className="provider-notice">还没有 provider 完成回执。</p>
        )}
        {providerReceipts.length > 0 && (
          <div className="receipt-list">
            {providerReceipts.map((receipt) => {
              const operation = receiptOperation(receipt);
              const provider =
                typeof receipt.payload.provider === "string"
                  ? receipt.payload.provider
                  : "provider";
              const model =
                typeof receipt.payload.model === "string"
                  ? receipt.payload.model
                  : "—";
              const status =
                typeof receipt.payload.status === "string"
                  ? receipt.payload.status
                  : "—";
              const units = receiptUnits(receipt);
              const costBasis =
                typeof receipt.payload.cost_basis === "string"
                  ? receipt.payload.cost_basis
                  : null;
              const estimatedCost =
                typeof receipt.payload.estimated_cost === "number"
                  ? receipt.payload.estimated_cost
                  : null;
              return (
                <div className="receipt-row" key={receipt.sequence}>
                  <div>
                    <strong>{enumLabel(RECEIPT_OPERATIONS, operation)}</strong>
                    <span>
                      {provider} · {model}
                    </span>
                  </div>
                  <div>
                    {Object.entries(units).length > 0
                      ? Object.entries(units).map(([key, value], index) => (
                          <span key={key}>
                            {index > 0 ? " · " : ""}
                            {enumLabel(RECEIPT_UNITS, key)} {value}
                          </span>
                        ))
                      : "恢复执行，不重复计量"}
                  </div>
                  <div>
                    <span>{enumLabel(RECEIPT_STATUS, status)}</span>
                    {estimatedCost !== null ? (
                      <em>
                        {estimatedCost}{" "}
                        {typeof receipt.payload.currency === "string"
                          ? receipt.payload.currency
                          : ""}
                      </em>
                    ) : (
                      costBasis && <em>{enumLabel(RECEIPT_COST_BASIS, costBasis)}</em>
                    )}
                    {receipt.payload.resumed === true && <em>已恢复</em>}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <ConfirmDialog
        open={confirmAction !== null}
        title={
          confirmAction === "skip_compliance"
            ? "跳过合规步骤"
            : confirmAction === "revise_gate"
              ? "退回修改"
              : "终止归档项目"
        }
        description={
          confirmAction === "skip_compliance"
            ? "合规步骤用于权利与儿童安全检查，跳过将削弱证据链。确定跳过吗？"
            : confirmAction === "revise_gate"
              ? "退回修改将重跑当前步骤，上游已付费产物保留。确定退回吗？"
              : "终止归档后项目将变为只读终态且不可恢复，已产生的素材与费用不会退回；后续可复制为新项目。确定终止归档吗？"
        }
        confirmLabel={
          confirmAction === "skip_compliance"
            ? "确定跳过"
            : confirmAction === "revise_gate"
              ? "确定退回"
              : "确定终止归档"
        }
        variant="danger"
        onConfirm={() => {
          const action = confirmAction;
          setConfirmAction(null);
          if (action === "skip_compliance") {
            skip.mutate();
          } else if (action === "revise_gate") {
            decide.mutate("revise");
          } else if (action === "reject_gate") {
            decide.mutate("rejected");
          }
        }}
        onCancel={() => setConfirmAction(null)}
      />
    </section>
  );
}
