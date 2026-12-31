import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Download, ExternalLink, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";

import { ApiProblem, probeAuthorizedResource } from "../../../../api/http";
import { studioApi } from "../../../../api/studio";
import type { StudioProjectDetailOutput } from "../../../../api/types";
import { PrimaryButton, SecondaryButton } from "../../../../components/ui/Button";
import { ConfirmDialog } from "../../../../components/ui/ConfirmDialog";
import { CustomCheckbox } from "../../../../components/ui/CustomCheckbox";
import { SegmentedControl } from "../../../../components/ui/SegmentedControl";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../../components/ui/SurfaceWell";
import { useI18n } from "../../../../i18n/useI18n";
import { generateClientId } from "../../../operationRecovery";
import { QuotaExceededAlert } from "../../../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../../../shared/quotaErrors";
import { workspaceApi } from "../../shared/api";
import {
  aspectApi,
  readDerivedChildIds,
  writeDerivedChildIds,
  type AspectRatioValue,
  type CropAnchor,
  type DeriveMode,
} from "../aspectApi";
import { AuthorizedWorkspacePlayer } from "./AuthorizedWorkspacePlayer";

const ALL_RATIOS: AspectRatioValue[] = ["9:16", "16:9", "1:1"];

export interface MultiAspectDrawerProps {
  open: boolean;
  onClose: () => void;
  sourceProject: StudioProjectDetailOutput;
  shotCount: number;
  onNotify?: (msg: string, tone?: "info" | "risk") => void;
}

export function MultiAspectDrawer({
  open,
  onClose,
  sourceProject,
  shotCount,
  onNotify,
}: MultiAspectDrawerProps) {
  const { locale } = useI18n();
  const isZh = locale === "zh-CN";
  const numFmt = new Intl.NumberFormat(locale);
  const titleId = useId();
  const drawerRef = useRef<HTMLDivElement>(null);
  const deriveKeyRef = useRef<string | null>(null);

  const sourceRatio: AspectRatioValue =
    sourceProject.aspect_ratio === "16:9" || sourceProject.aspect_ratio === "1:1"
      ? sourceProject.aspect_ratio
      : "9:16";
  const candidateRatios = useMemo(
    () => ALL_RATIOS.filter((r) => r !== sourceRatio),
    [sourceRatio],
  );

  const [selectedRatios, setSelectedRatios] = useState<AspectRatioValue[]>([candidateRatios[0]]);
  const [mode, setMode] = useState<DeriveMode>("crop_reframe");
  const [anchor, setAnchor] = useState<CropAnchor>("center");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number | undefined>(undefined);
  const [lastTotalEstimated, setLastTotalEstimated] = useState<number | null>(null);
  const [childIds, setChildIds] = useState<string[]>(() => readDerivedChildIds(sourceProject.id));
  const [childDetails, setChildDetails] = useState<Record<string, StudioProjectDetailOutput>>({});

  const balanceQuery = useQuery({
    queryKey: ["studio", "credits", "balance-for-aspect"],
    queryFn: ({ signal }) => studioApi.getCreditsBalance({ signal }),
    enabled: open,
    retry: false,
  });

  const regenEstimateQuery = useQuery({
    queryKey: ["studio", "aspect-regen-estimate", sourceProject.id, selectedRatios.join(",")],
    queryFn: async ({ signal }) => {
      const results = await Promise.all(
        selectedRatios.map((ratio) =>
          studioApi.estimateCredits(
            {
              target_duration_seconds: sourceProject.target_duration_seconds === 30 ? 30 : 15,
              aspect_ratio: ratio,
              shot_count: Math.max(1, shotCount),
              include_voiceover: false,
            },
            { signal },
          ),
        ),
      );
      return {
        total: results.reduce((sum, r) => sum + r.estimated_credits, 0),
        provisional: results.some((r) => r.provisional),
      };
    },
    enabled: open && mode === "regenerate" && selectedRatios.length > 0,
    retry: false,
  });

  // Escape to close drawer.
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !confirmOpen) {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, confirmOpen, onClose]);

  // Q3: Fetch derived child projects and automatically prune any returning 404/403.
  useEffect(() => {
    if (!open || childIds.length === 0) return;
    let active = true;
    const poll = async () => {
      const kept: string[] = [];
      const nextMap: Record<string, StudioProjectDetailOutput> = {};
      for (const cid of childIds) {
        try {
          const detail = await aspectApi.getChildDetail(cid);
          kept.push(cid);
          nextMap[cid] = detail;
        } catch (err) {
          if (err instanceof ApiProblem && (err.problem.status === 404 || err.problem.status === 403)) {
            continue;
          }
          kept.push(cid);
        }
      }
      if (!active) return;
      if (kept.length !== childIds.length) {
        writeDerivedChildIds(sourceProject.id, kept);
        setChildIds(kept);
      }
      setChildDetails((prev) => ({ ...prev, ...nextMap }));
    };
    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [open, childIds, sourceProject.id]);

  const executeDerive = async () => {
    if (selectedRatios.length === 0 || submitting) return;
    setSubmitting(true);
    setErrorCode(null);
    setRetryAfterSeconds(undefined);
    const key = deriveKeyRef.current ?? generateClientId();
    deriveKeyRef.current = key;
    try {
      const res = await aspectApi.derive(
        sourceProject.id,
        {
          target_aspect_ratios: selectedRatios,
          mode,
          crop_anchor: anchor,
        },
        { idempotencyKey: key },
      );
      deriveKeyRef.current = null;
      setLastTotalEstimated(res.total_estimated_credits);
      const addedIds = res.derived.map((d) => d.project_id);
      const merged = [...new Set([...addedIds, ...childIds])];
      writeDerivedChildIds(sourceProject.id, merged);
      setChildIds(merged);
      onNotify?.(isZh ? "已开始多尺寸派生" : "Aspect ratio derivation started", "info");
    } catch (err) {
      if (err instanceof ApiProblem) {
        setErrorCode(err.problem.code);
        setRetryAfterSeconds(err.problem.retry_after_seconds);
      } else {
        setErrorCode("GENERIC");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handlePrimarySubmit = () => {
    if (selectedRatios.length === 0 || submitting) return;
    // Q2: crop_reframe requires explicit confirmation before POSTing (no dry-run API).
    if (mode === "crop_reframe") {
      setConfirmOpen(true);
      return;
    }
    void executeDerive();
  };

  const handleDownloadChild = async (child: StudioProjectDetailOutput) => {
    if (!child.final_video_url) return;
    const downloadPath = `${child.final_video_url}${child.final_video_url.includes("?") ? "&" : "?"}disposition=attachment`;
    try {
      const { url } = await workspaceApi.authorizeResourcePath(downloadPath);
      await probeAuthorizedResource(url);
      const anchorEl = document.createElement("a");
      anchorEl.href = url;
      anchorEl.download = `derived-${child.aspect_ratio.replace(":", "x")}.mp4`;
      document.body.appendChild(anchorEl);
      anchorEl.click();
      anchorEl.remove();
    } catch (err) {
      if (
        err instanceof ApiProblem &&
        (err.problem.status === 409 || err.problem.code === "ARTIFACT_WAIVED_NOT_DELIVERABLE")
      ) {
        setErrorCode("ARTIFACT_WAIVED_NOT_DELIVERABLE");
      } else {
        setErrorCode("DOWNLOAD_FAILED");
      }
    }
  };

  const errorText = (code: string): string => {
    if (code === "ASPECT_SOURCE_NOT_READY") {
      return isZh ? "源成片尚未就绪，无法派生多尺寸" : "Source video is not ready for derivation";
    }
    if (code === "SOURCE_CLIPS_UNAVAILABLE") {
      return isZh ? "缺少原始无字幕镜头片段，无法执行裁切重排" : "Raw shot clips are unavailable for reframing";
    }
    if (code === "ARTIFACT_WAIVED_NOT_DELIVERABLE") {
      return isZh ? "成片已豁免或冻结，不可派生或下载" : "Artifact is waived or frozen and cannot be derived or downloaded";
    }
    if (code === "INSUFFICIENT_CREDITS") {
      return isZh ? "可用点数不足，本次未扣点" : "Insufficient available credits; no credits charged";
    }
    return isZh ? "派生操作失败，请稍后重试" : "Derivation failed. Please try again";
  };

  const availableCredits = balanceQuery.data?.available_credits;
  const confirmDescription = isZh
    ? availableCredits != null
      ? `提交后立即开始派生，按服务端价格扣点，提交后显示精确点数（当前可用 ${numFmt.format(availableCredits)} 点）`
      : "提交后立即开始派生，按服务端价格扣点，提交后显示精确点数"
    : availableCredits != null
      ? `Derivation starts immediately and charges server pricing; exact credits appear after submitting (available ${numFmt.format(availableCredits)} credits)`
      : "Derivation starts immediately and charges server pricing; exact credits appear after submitting";

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div className="studio-z-drawer fixed inset-0 flex justify-end">
      <div aria-hidden="true" className="studio-backdrop fixed inset-0" onClick={onClose} />
      <aside
        ref={drawerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="multi-aspect-drawer"
        className="relative z-10 flex h-full w-full max-w-md flex-col gap-md overflow-y-auto border-l border-border bg-surface p-xl shadow-card"
      >
        <div className="flex items-center justify-between gap-sm">
          <h2 id={titleId} className="m-0 text-card-title text-on-surface">
            {isZh ? "生成多尺寸版本" : "Derive aspect ratios"}
          </h2>
          <button
            type="button"
            aria-label={isZh ? "关闭多尺寸抽屉" : "Close aspect ratio drawer"}
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <SurfaceWell className="flex flex-col gap-sm">
          <strong className="text-label font-semibold text-on-surface">
            {isZh ? "选择 1 到 2 个目标尺寸" : "Select 1 to 2 target aspect ratios"}
          </strong>
          <div className="flex flex-wrap gap-md">
            {candidateRatios.map((ratio) => (
              <CustomCheckbox
                key={ratio}
                id={`aspect-ratio-${ratio}`}
                checked={selectedRatios.includes(ratio)}
                onChange={(checked) => {
                  setSelectedRatios((prev) =>
                    checked ? [...new Set([...prev, ratio])] : prev.filter((r) => r !== ratio),
                  );
                  deriveKeyRef.current = null;
                }}
                label={ratio}
              />
            ))}
          </div>
        </SurfaceWell>

        <div className="flex flex-col gap-xs">
          <span className="text-label-sm font-medium text-on-surface">
            {isZh ? "派生模式" : "Derivation mode"}
          </span>
          <SegmentedControl<DeriveMode>
            ariaLabel={isZh ? "派生模式" : "Derivation mode"}
            value={mode}
            onChange={(next) => {
              setMode(next);
              deriveKeyRef.current = null;
            }}
            options={[
              { value: "crop_reframe", label: isZh ? "智能裁切重排" : "Smart reframe" },
              { value: "regenerate", label: isZh ? "重生成" : "Regenerate" },
            ]}
          />
        </div>

        {mode === "crop_reframe" ? (
          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface">
              {isZh ? "裁切锚点" : "Crop anchor"}
            </span>
            <SegmentedControl<CropAnchor>
              ariaLabel={isZh ? "裁切锚点" : "Crop anchor"}
              value={anchor}
              onChange={setAnchor}
              options={[
                { value: "center", label: isZh ? "居中" : "Center" },
                { value: "top", label: isZh ? "靠上" : "Top" },
                { value: "bottom", label: isZh ? "靠下" : "Bottom" },
              ]}
            />
          </div>
        ) : null}

        <SurfaceWell className="flex flex-col gap-xs" data-testid="aspect-estimate-box">
          {mode === "crop_reframe" ? (
            <>
              <span className="text-body-sm text-on-surface-body">
                {isZh
                  ? "按服务端暂定价计费，提交后显示精确预估"
                  : "Charged at server provisional rate; exact estimate shown after submitting"}
              </span>
              {availableCredits != null ? (
                <span className="text-caption text-on-surface-muted">
                  {isZh
                    ? `当前可用 ${numFmt.format(availableCredits)} 点`
                    : `Available ${numFmt.format(availableCredits)} credits`}
                </span>
              ) : null}
            </>
          ) : regenEstimateQuery.isLoading ? (
            <span className="text-body-sm text-on-surface-body">
              {isZh ? "正在计算重生成预估" : "Calculating estimate"}
            </span>
          ) : regenEstimateQuery.data ? (
            <div className="flex flex-wrap items-center gap-sm">
              <span className="text-body-sm text-on-surface">
                {isZh
                  ? `预计 ${numFmt.format(regenEstimateQuery.data.total)} 点`
                  : `Estimated ${numFmt.format(regenEstimateQuery.data.total)} credits`}
              </span>
              {regenEstimateQuery.data.provisional ? (
                <StatusBadge variant="provisional">{isZh ? "暂定" : "Provisional"}</StatusBadge>
              ) : null}
            </div>
          ) : (
            <span className="text-body-sm text-on-surface-body">
              {isZh ? "暂无法获取重生成预估" : "Unable to load estimate right now"}
            </span>
          )}
        </SurfaceWell>

        {errorCode && isQuotaErrorCode(errorCode) ? (
          <QuotaExceededAlert code={errorCode} retryAfterSeconds={retryAfterSeconds} />
        ) : errorCode ? (
          <div
            role="alert"
            className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
            <span>{errorText(errorCode)}</span>
          </div>
        ) : null}

        <PrimaryButton
          loading={submitting}
          disabled={selectedRatios.length === 0 || submitting}
          onClick={handlePrimarySubmit}
          data-testid="aspect-derive-submit-btn"
        >
          <span>{isZh ? "开始派生" : "Start derivation"}</span>
        </PrimaryButton>

        {lastTotalEstimated != null ? (
          <SurfaceWell data-testid="aspect-last-estimated">
            <span className="text-body-sm text-on-surface">
              {isZh
                ? `本次派生总预估 ${numFmt.format(lastTotalEstimated)} 点`
                : `Total estimated for this derivation: ${numFmt.format(lastTotalEstimated)} credits`}
            </span>
          </SurfaceWell>
        ) : null}

        <div className="flex flex-col gap-sm">
          <strong className="text-section-title text-on-surface">
            {isZh ? "已派生的尺寸版本" : "Derived versions"}
          </strong>
          {childIds.length === 0 ? (
            <span className="text-body-sm text-on-surface-body">
              {isZh
                ? "选择 1 到 2 个目标尺寸即可生成适配不同画幅的新版本"
                : "Select 1 to 2 target ratios to generate new versions"}
            </span>
          ) : (
            childIds.map((cid) => {
              const child = childDetails[cid];
              if (!child) return null;
              const done = child.status === "completed";
              const failed = child.status === "failed";
              return (
                <div
                  key={cid}
                  data-testid={`aspect-child-${cid}`}
                  className="flex flex-col gap-sm rounded-lg border border-border bg-surface p-md"
                >
                  <div className="flex items-center justify-between gap-sm">
                    <span className="text-label font-semibold text-on-surface">
                      {child.aspect_ratio}
                    </span>
                    <StatusBadge variant={done ? "success" : failed ? "risk" : "provisional"}>
                      {done
                        ? isZh
                          ? "已完成"
                          : "Completed"
                        : failed
                          ? isZh
                            ? "失败"
                            : "Failed"
                          : isZh
                            ? "处理中"
                            : "Processing"}
                    </StatusBadge>
                  </div>

                  {done && child.final_video_url ? (
                    <AuthorizedWorkspacePlayer
                      resourcePath={child.final_video_url}
                      aspectRatio={
                        child.aspect_ratio === "16:9" || child.aspect_ratio === "1:1"
                          ? child.aspect_ratio
                          : "9:16"
                      }
                      durationSeconds={child.target_duration_seconds}
                      ariaLabel={`${child.aspect_ratio}`}
                    />
                  ) : null}

                  <div className="flex flex-wrap items-center gap-sm">
                    {done && child.final_video_url ? (
                      <SecondaryButton
                        size="sm"
                        onClick={() => void handleDownloadChild(child)}
                        data-testid={`aspect-download-${cid}`}
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{isZh ? "下载成片" : "Download video"}</span>
                      </SecondaryButton>
                    ) : null}
                    <Link
                      to={`/projects/${encodeURIComponent(cid)}`}
                      className="inline-flex items-center gap-xs text-label-sm font-medium text-primary no-underline hover:underline"
                    >
                      <span>{isZh ? "打开子项目" : "Open child project"}</span>
                      <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    </Link>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </aside>

      <ConfirmDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title={isZh ? "确认开始智能裁切派生" : "Confirm smart reframe derivation"}
        description={confirmDescription}
        confirmLabel={isZh ? "确认派生" : "Confirm and derive"}
        onConfirm={() => {
          void executeDerive();
        }}
      />
    </div>,
    document.body,
  );
}
