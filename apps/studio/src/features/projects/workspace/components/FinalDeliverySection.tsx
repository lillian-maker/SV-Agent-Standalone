import {
  AlertCircle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileArchive,
  FileCheck2,
  Info,
} from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link } from "react-router-dom";

import { ApiProblem, probeAuthorizedResource } from "../../../../api/http";
import { SecondaryButton, PrimaryButton } from "../../../../components/ui/Button";
import { Card } from "../../../../components/ui/Card";
import { StatusBadge } from "../../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../../components/ui/SurfaceWell";
import { useI18n } from "../../../../i18n/useI18n";
import { cn } from "../../../../lib/utils";
import { workspaceApi } from "../../shared/api";
import { getReviewVerdictVariant } from "../../shared/statusMap";
import { localizeProducerRole, localizeReviewCheck } from "../../../shared/backendI18n";
import { localeColon } from "../../../shared/pluralize";
import type {
  DeliveryEnvelopeOutput,
  StudioProjectDetailOutput,
  VideoProjectReviewOutput,
} from "../../shared/types";
import { getAspectMessages } from "../aspectMessages";
import { interpolate, useWorkspaceMessages } from "../workspaceMessages";
import { AuthorizedWorkspacePlayer } from "./AuthorizedWorkspacePlayer";
import type { AiDisclosureInfo, ProjectDerivationCompat } from "../../../talent/w4Fix2Compat";

const LazyAiDisclosureControl = lazy(() => import("../../../talent/components/AiDisclosureControl"));
const LazyLocaleDeriveLink = lazy(() => import("../../../talent/components/LocaleDeriveLink"));

export interface FinalDeliverySectionProps {
  project: StudioProjectDetailOutput;
  review: VideoProjectReviewOutput | null;
  envelope: DeliveryEnvelopeOutput | null;
  captionText?: string;
  onOpenDeliveryInfo: () => void;
  onNotify: (message: string, variant?: "info" | "risk") => void;
  showMultiAspectButton?: boolean;
  onOpenMultiAspect?: () => void;
  showAvatarFeatures?: boolean;
}

/**
 * Final video preview, 13-check quality review, ticket-authorized downloads,
 * and automatic Assets library status (C-09: NO "save to assets" button).
 */
export function FinalDeliverySection({
  project,
  review,
  envelope,
  captionText,
  onOpenDeliveryInfo,
  onNotify,
  showMultiAspectButton = false,
  onOpenMultiAspect,
  showAvatarFeatures = false,
}: FinalDeliverySectionProps) {
  const { locale } = useI18n();
  const m = useWorkspaceMessages();
  const [downloadingVideo, setDownloadingVideo] = useState(false);
  const [downloadingBundle, setDownloadingBundle] = useState(false);
  const initialDisclosure = (project as StudioProjectDetailOutput & ProjectDerivationCompat)
    .ai_disclosure ?? null;
  const [disclosureOverride, setDisclosureOverride] = useState<AiDisclosureInfo | null>(null);
  const activeDisclosure = disclosureOverride ?? initialDisclosure;

  const checks = review?.checks ?? [];
  const passedCount = checks.filter((c) => c.status === "pass").length;
  const totalCount = checks.length;
  const isReviewFailed = review?.verdict === "fail";
  const isDeliveryBlocked = isReviewFailed || envelope?.acceptance_status === "rejected";
  const blockedNoticeId = isDeliveryBlocked ? `final-blocked-reason-${project.id}` : undefined;

  const triggerAuthorizedDownload = async (
    resourcePath: string,
    filename: string,
    setBusy: (busy: boolean) => void,
  ) => {
    if (isDeliveryBlocked) return;
    setBusy(true);
    try {
      const { url } = await workspaceApi.authorizeResourcePath(resourcePath);
      await probeAuthorizedResource(url);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      onNotify(m.actionSuccessDownloadStarted, "info");
    } catch (err) {
      if (
        err instanceof ApiProblem &&
        (err.problem.status === 409 || err.problem.code === "ARTIFACT_WAIVED_NOT_DELIVERABLE")
      ) {
        onNotify(m.failWaivedArtifactHeadline, "risk");
      } else {
        onNotify(m.failAssetRightsHeadline, "risk");
      }
    } finally {
      setBusy(false);
    }
  };

  const aspectRatio =
    project.aspect_ratio === "16:9" || project.aspect_ratio === "1:1"
      ? project.aspect_ratio
      : "9:16";

  const videoArtifactPath = project.final_video_url;
  const videoDownloadPath = videoArtifactPath
    ? `${videoArtifactPath}${videoArtifactPath.includes("?") ? "&" : "?"}disposition=attachment`
    : null;
  const bundleDownloadPath = `/api/v1/video-projects/${encodeURIComponent(project.id)}/delivery-bundle`;

  const numberFormatter = new Intl.NumberFormat(locale);

  return (
    <Card
      as="section"
      aria-labelledby="final-delivery-heading"
      data-testid="final-delivery-section"
      className="flex flex-col gap-lg"
    >
      <div className="flex flex-wrap items-center justify-between gap-md">
        <div className="flex flex-wrap items-center gap-sm">
          <h2 id="final-delivery-heading" className="m-0 text-card-title text-on-surface">
            {totalCount > 0
              ? interpolate(m.finalScoreSummary, {
                  passed: numberFormatter.format(passedCount),
                  total: numberFormatter.format(totalCount),
                })
              : m.finalHeading}
          </h2>
          {review ? (
            <StatusBadge variant={getReviewVerdictVariant(review.verdict)}>
              {review.verdict === "pass"
                ? m.finalReviewPass
                : review.verdict === "fail"
                  ? m.finalReviewFail
                  : m.finalReviewWarn}
            </StatusBadge>
          ) : null}
          {/* C-09: Final videos are auto-saved; never render a manual "Save to Assets" button */}
          <StatusBadge variant="success" data-testid="auto-saved-assets-badge">
            {m.finalAutoSavedBadge}
          </StatusBadge>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          {videoDownloadPath ? (
            <PrimaryButton
              size="sm"
              loading={downloadingVideo}
              disabled={downloadingVideo || isDeliveryBlocked}
              aria-describedby={blockedNoticeId}
              title={isDeliveryBlocked ? m.finalDownloadBlockedNotice : undefined}
              onClick={() => {
                void triggerAuthorizedDownload(
                  videoDownloadPath,
                  "final-video.mp4",
                  setDownloadingVideo,
                );
              }}
              data-testid="btn-download-video"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.finalDownloadVideoButton}</span>
            </PrimaryButton>
          ) : null}

          {project.delivery_envelope_ready ? (
            <SecondaryButton
              size="sm"
              loading={downloadingBundle}
              disabled={downloadingBundle || isDeliveryBlocked}
              aria-describedby={blockedNoticeId}
              title={isDeliveryBlocked ? m.finalDownloadBlockedNotice : undefined}
              onClick={() => {
                void triggerAuthorizedDownload(
                  bundleDownloadPath,
                  "delivery-bundle.sagepack",
                  setDownloadingBundle,
                );
              }}
              data-testid="btn-download-bundle"
            >
              <FileArchive className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.finalDownloadBundleButton}</span>
            </SecondaryButton>
          ) : null}

          <SecondaryButton
            size="sm"
            onClick={onOpenDeliveryInfo}
            data-testid="btn-open-delivery-info"
          >
            <Info className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.finalDeliveryInfoButton}</span>
          </SecondaryButton>

          {showMultiAspectButton && onOpenMultiAspect ? (
            <SecondaryButton
              size="sm"
              disabled={isDeliveryBlocked}
              aria-describedby={blockedNoticeId}
              title={isDeliveryBlocked ? m.finalDownloadBlockedNotice : undefined}
              onClick={onOpenMultiAspect}
              data-testid="btn-open-multi-aspect"
            >
              <span>{getAspectMessages(locale).openDrawerButton}</span>
            </SecondaryButton>
          ) : null}

          {showAvatarFeatures ? (
            <Suspense fallback={null}>
              <LazyLocaleDeriveLink projectId={project.id} disabled={isDeliveryBlocked} />
            </Suspense>
          ) : null}

          <Link
            to="/assets"
            data-testid="link-open-assets"
            className="studio-transition-fast inline-flex h-select-height shrink-0 items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            <span>{m.finalOpenAssetsLink}</span>
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {isDeliveryBlocked ? (
        <div
          id={blockedNoticeId}
          role="alert"
          className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          {isReviewFailed ? m.finalReviewFailNotice : m.finalDownloadBlockedNotice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-lg lg:grid-cols-2">
        <div className="min-w-0">
          {videoArtifactPath ? (
            <AuthorizedWorkspacePlayer
              resourcePath={videoArtifactPath}
              aspectRatio={aspectRatio}
              durationSeconds={project.target_duration_seconds}
              captionText={captionText}
              ariaLabel={m.finalPlayerAriaLabel}
            />
          ) : (
            <SurfaceWell className="flex min-h-48 items-center justify-center text-body-sm text-on-surface-body">
              {m.finalReviewEmpty}
            </SurfaceWell>
          )}
        </div>

        <div className="flex min-w-0 flex-col gap-sm">
          <div className="flex items-center gap-xs">
            <FileCheck2 className="h-4 w-4 text-primary" aria-hidden="true" />
            <h3 className="m-0 text-section-title text-on-surface">{m.finalReviewHeading}</h3>
          </div>

          {checks.length === 0 ? (
            <SurfaceWell className="text-body-sm text-on-surface-body">
              {m.finalReviewEmpty}
            </SurfaceWell>
          ) : (
            <ul className="m-0 grid list-none grid-cols-1 gap-xs p-0">
              {checks.map((check) => {
                const isPass = check.status === "pass";
                const isFail = check.status === "fail";
                const localizedCheck = localizeReviewCheck(check, locale, {
                  targetDurationSeconds: project.target_duration_seconds,
                });
                return (
                  <li
                    key={check.key}
                    data-check-status={check.status}
                    className={cn(
                      "flex items-start justify-between gap-sm rounded-lg border px-md py-sm",
                      isFail
                        ? "border-risk-line bg-risk-soft"
                        : isPass
                          ? "border-chart-steel-tertiary bg-primary-soft"
                          : "border-border bg-surface-canvas",
                    )}
                  >
                    <div className="flex min-w-0 items-start gap-xs">
                      {isFail ? (
                        <AlertCircle
                          className="mt-0.5 h-4 w-4 shrink-0 text-risk"
                          aria-hidden="true"
                        />
                      ) : (
                        <CheckCircle2
                          className="mt-0.5 h-4 w-4 shrink-0 text-primary"
                          aria-hidden="true"
                        />
                      )}
                      <div className="min-w-0">
                        <div className="text-label font-semibold text-on-surface">
                          {localizedCheck.label}
                        </div>
                        <div
                          className={cn(
                            "text-caption",
                            isFail ? "text-risk" : "text-on-surface-body",
                          )}
                        >
                          {localizedCheck.detail}
                        </div>
                      </div>
                    </div>
                    <StatusBadge
                      variant={getReviewVerdictVariant(check.status)}
                      showIcon={false}
                      className="shrink-0"
                    >
                      {isPass
                        ? m.finalReviewPass
                        : isFail
                          ? m.finalReviewFail
                          : m.finalReviewWarn}
                    </StatusBadge>
                  </li>
                );
              })}
            </ul>
          )}

          {envelope ? (
            <SurfaceWell className="flex flex-wrap items-center justify-between gap-xs text-caption text-on-surface-body">
              <span>{`${m.deliveryVersionLabel}${localeColon(locale)}v${envelope.version}`}</span>
              <span>
                {localizeProducerRole(envelope, locale, {
                  defaultRole: m.deliveryProducerDefault,
                  fallbackRole: m.deliveryProducerFallback,
                })}
              </span>
            </SurfaceWell>
          ) : null}

          {showAvatarFeatures && activeDisclosure ? (
            <Suspense fallback={null}>
              <LazyAiDisclosureControl
                projectId={project.id}
                targetRegion={activeDisclosure.target_region}
                visibleBadge={activeDisclosure.visible_badge_applied}
                badgeText={activeDisclosure.badge_text}
                policyInfo={activeDisclosure}
                showNextAssemblyNotice
                onChange={(_next, updated) => {
                  if (updated) setDisclosureOverride(updated);
                }}
              />
            </Suspense>
          ) : null}
        </div>
      </div>
    </Card>
  );
}
