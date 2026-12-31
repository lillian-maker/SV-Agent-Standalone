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
import {
  formatAspectMessage,
  getAspectMessages,
  localizeAspectError,
} from "../aspectMessages";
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
  const m = getAspectMessages(locale);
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
      onNotify?.(m.notifyStarted, "info");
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

  const availableCredits = balanceQuery.data?.available_credits;
  const confirmDescription =
    availableCredits != null
      ? formatAspectMessage(m.confirmDescWithBalance, {
          credits: numFmt.format(availableCredits),
        })
      : m.confirmDescBase;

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
            {m.drawerTitle}
          </h2>
          <button
            type="button"
            aria-label={m.closeDrawerAria}
            onClick={onClose}
            className="inline-flex h-8 w-8 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <SurfaceWell className="flex flex-col gap-sm">
          <strong className="text-label font-semibold text-on-surface">
            {m.selectRatiosTitle}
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
            {m.modeLabel}
          </span>
          <SegmentedControl<DeriveMode>
            ariaLabel={m.modeLabel}
            value={mode}
            onChange={(next) => {
              setMode(next);
              deriveKeyRef.current = null;
            }}
            options={[
              { value: "crop_reframe", label: m.modeCropReframe },
              { value: "regenerate", label: m.modeRegenerate },
            ]}
          />
        </div>

        {mode === "crop_reframe" ? (
          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface">
              {m.anchorLabel}
            </span>
            <SegmentedControl<CropAnchor>
              ariaLabel={m.anchorLabel}
              value={anchor}
              onChange={setAnchor}
              options={[
                { value: "center", label: m.anchorCenter },
                { value: "top", label: m.anchorTop },
                { value: "bottom", label: m.anchorBottom },
              ]}
            />
          </div>
        ) : null}

        <SurfaceWell className="flex flex-col gap-xs" data-testid="aspect-estimate-box">
          {mode === "crop_reframe" ? (
            <>
              <span className="text-body-sm text-on-surface-body">
                {m.cropEstimateNote}
              </span>
              {availableCredits != null ? (
                <span className="text-caption text-on-surface-muted">
                  {formatAspectMessage(m.availableBalance, {
                    credits: numFmt.format(availableCredits),
                  })}
                </span>
              ) : null}
            </>
          ) : regenEstimateQuery.isLoading ? (
            <span className="text-body-sm text-on-surface-body">
              {m.calculatingEstimate}
            </span>
          ) : regenEstimateQuery.data ? (
            <div className="flex flex-wrap items-center gap-sm">
              <span className="text-body-sm text-on-surface">
                {formatAspectMessage(m.estimatedCredits, {
                  credits: numFmt.format(regenEstimateQuery.data.total),
                })}
              </span>
              {regenEstimateQuery.data.provisional ? (
                <StatusBadge variant="provisional">{m.provisionalBadge}</StatusBadge>
              ) : null}
            </div>
          ) : (
            <span className="text-body-sm text-on-surface-body">
              {m.estimateUnavailable}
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
            <span>{localizeAspectError(errorCode, m)}</span>
          </div>
        ) : null}

        <PrimaryButton
          loading={submitting}
          disabled={selectedRatios.length === 0 || submitting}
          onClick={handlePrimarySubmit}
          data-testid="aspect-derive-submit-btn"
        >
          <span>{m.startButton}</span>
        </PrimaryButton>

        {lastTotalEstimated != null ? (
          <SurfaceWell data-testid="aspect-last-estimated">
            <span className="text-body-sm text-on-surface">
              {formatAspectMessage(m.lastEstimatedTotal, {
                credits: numFmt.format(lastTotalEstimated),
              })}
            </span>
          </SurfaceWell>
        ) : null}

        <div className="flex flex-col gap-sm">
          <strong className="text-section-title text-on-surface">
            {m.derivedHeading}
          </strong>
          {childIds.length === 0 ? (
            <span className="text-body-sm text-on-surface-body">
              {m.derivedEmpty}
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
                        ? m.statusCompleted
                        : failed
                          ? m.statusFailed
                          : m.statusProcessing}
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
                        <span>{m.downloadButton}</span>
                      </SecondaryButton>
                    ) : null}
                    <Link
                      to={`/projects/${encodeURIComponent(cid)}`}
                      className="inline-flex items-center gap-xs text-label-sm font-medium text-primary no-underline hover:underline"
                    >
                      <span>{m.openChildLink}</span>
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
        title={m.confirmTitle}
        description={confirmDescription}
        confirmLabel={m.confirmButton}
        onConfirm={() => {
          void executeDerive();
        }}
      />
    </div>,
    document.body,
  );
}
