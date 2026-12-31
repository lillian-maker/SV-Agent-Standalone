import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  Pause,
  Play,
  Recycle,
  ShieldCheck,
  X,
} from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate } from "react-router-dom";

import { ApiProblem } from "../../api/http";
import { getAuthorizedMediaUrl } from "../../api/media";
import { AuthorizedVideo } from "../../components/AuthorizedVideo";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { useI18n } from "../../i18n/useI18n";
import { formatIsoDate } from "../billing/formatters";
import { localizeKnownUnknowns } from "../shared/backendI18n";
import { resolveAssetBlockCopy, resolveFinalVideoStatusBadge } from "./assetAvailability";
import { getAssetKindBadge, isVideoAssetKind } from "./assetKind";
import {
  assetsApi,
  classifyAssetDownloadError,
  downloadAssetWithTicket,
  type ReuseAssetPayload,
} from "./assetsApi";
import { AuthorizedLazyThumbnail } from "./AuthorizedLazyThumbnail";
import type { AssetsMessages } from "./messages";
import { ReuseAssetDialog } from "./ReuseAssetDialog";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function formatSeconds(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

interface AssetDetailDrawerProps {
  assetId: string | null;
  tenantId: string;
  m: AssetsMessages;
  onClose: () => void;
}

function AuthorizedAudioPreview({
  assetId,
  durationSeconds,
  m,
}: {
  assetId: string;
  durationSeconds: number | null;
  m: AssetsMessages;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [urlState, setUrlState] = useState<{ key: string; url: string | null; error: boolean } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [playing, setPlaying] = useState(false);

  const reqKey = `${assetId}:${attempt}`;

  useEffect(() => {
    const controller = new AbortController();
    getAuthorizedMediaUrl({ kind: "media_asset_file", assetId }, { signal: controller.signal })
      .then((url) => {
        if (!controller.signal.aborted) {
          setUrlState({ key: reqKey, url, error: false });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setUrlState({ key: reqKey, url: null, error: true });
        }
      });
    return () => controller.abort();
  }, [assetId, reqKey]);

  const current = urlState?.key === reqKey ? urlState : null;

  if (current?.error) {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
      >
        <span>{m.audioError}</span>
        <SecondaryButton
          size="sm"
          variant="destructive"
          onClick={() => setAttempt((prev) => prev + 1)}
        >
          {m.audioRetry}
        </SecondaryButton>
      </div>
    );
  }

  if (!current?.url) {
    return (
      <SurfaceWell className="text-body-sm text-on-surface-body">{m.audioLoading}</SurfaceWell>
    );
  }

  const toggleAudio = () => {
    const el = audioRef.current;
    if (!el) return;
    if (el.paused) {
      const playRes = el.play();
      if (playRes && typeof playRes.catch === "function") {
        playRes.catch(() => setPlaying(false));
      }
      setPlaying(true);
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  return (
    <SurfaceWell className="flex items-center justify-between gap-md">
      <audio
        ref={audioRef}
        src={current.url}
        preload="metadata"
        onEnded={() => setPlaying(false)}
      />
      <SecondaryButton size="sm" onClick={toggleAudio}>
        {playing ? (
          <Pause className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <Play className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
        <span>{playing ? m.audioPause : m.audioPlay}</span>
      </SecondaryButton>
      {durationSeconds != null ? (
        <span className="text-caption text-on-surface-body tabular-nums">
          {formatSeconds(durationSeconds)}
        </span>
      ) : null}
    </SurfaceWell>
  );
}

function mapEvidenceRef(raw: string, m: AssetsMessages): string {
  if (raw.startsWith("snapshot:")) return m.deliveryEvidenceSnapshot;
  if (raw.startsWith("review:")) return m.deliveryEvidenceReview;
  if (raw.startsWith("fact:")) return m.deliveryEvidenceFact;
  return m.deliveryEvidenceGeneric;
}

function mapAcceptanceLabel(status: string, m: AssetsMessages): {
  label: string;
  variant: "success" | "neutral" | "risk";
} {
  if (status === "accepted") return { label: m.deliveryAcceptanceAccepted, variant: "success" };
  if (status === "rework_required") return { label: m.deliveryAcceptanceRework, variant: "risk" };
  if (status === "rejected") return { label: m.deliveryAcceptanceRejected, variant: "risk" };
  return { label: m.deliveryAcceptancePending, variant: "neutral" };
}

function assetKindLabel(kind: string, m: AssetsMessages): string {
  return getAssetKindBadge(kind, m).label;
}

export function AssetDetailDrawer({ assetId, tenantId, m, onClose }: AssetDetailDrawerProps) {
  const { locale } = useI18n();
  const titleId = useId();
  const drawerRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [fingerprintOpen, setFingerprintOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [reuseOpen, setReuseOpen] = useState(false);

  const open = Boolean(assetId);

  const detailQuery = useQuery({
    queryKey: ["studio", "assets", tenantId, "detail", assetId],
    queryFn: ({ signal }) => assetsApi.getAssetDetail(assetId as string, { signal }),
    enabled: open,
    retry: false,
  });

  const sourceProjectId = detailQuery.data?.source_project_id;
  const shouldFetchEnvelope = Boolean(
    open && sourceProjectId && detailQuery.data?.asset_kind === "final_video",
  );

  const envelopeQuery = useQuery({
    queryKey: ["studio", "assets", tenantId, "envelope", sourceProjectId],
    queryFn: ({ signal }) => assetsApi.getDeliveryEnvelope(sourceProjectId as string, { signal }),
    enabled: shouldFetchEnvelope,
    retry: false,
  });

  const reuseMutation = useMutation({
    mutationFn: (payload: ReuseAssetPayload) =>
      assetsApi.reuseAsset(assetId as string, payload),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ["studio", "projects"] });
      setReuseOpen(false);
      onClose();
      navigate(`/projects/${encodeURIComponent(created.id)}`);
    },
  });

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const timer = window.setTimeout(() => {
      const first = drawerRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      first?.focus();
    }, 0);

    const onKeyDown = (event: KeyboardEvent) => {
      if (reuseOpen) return;
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab" && drawerRef.current) {
        const focusables = [...drawerRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)];
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("keydown", onKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, reuseOpen, onClose]);

  if (!open || typeof document === "undefined") return null;

  const detail = detailQuery.data;
  const detailFinalBadge =
    detail && detail.asset_kind === "final_video" ? resolveFinalVideoStatusBadge(detail, m) : null;
  const detailBlockCopy = detail ? resolveAssetBlockCopy(detail, m) : null;
  const envelope = envelopeQuery.data;
  const fingerprint = envelope?.content_hash ?? detail?.content_hash ?? null;
  const rawKnownUnknowns = Array.from(
    new Set([...(envelope?.known_unknowns ?? []), ...(detail?.known_unknowns ?? [])]),
  );
  const knownUnknowns = localizeKnownUnknowns(rawKnownUnknowns, locale);
  const evidenceLabels = Array.from(
    new Set((envelope?.evidence_refs ?? []).map((ref) => mapEvidenceRef(ref, m))),
  );
  const acceptanceInfo = envelope ? mapAcceptanceLabel(envelope.acceptance_status, m) : null;
  const isNotFound =
    detailQuery.error instanceof ApiProblem && detailQuery.error.problem.status === 404;

  const handleDownload = async () => {
    if (!detail || !detail.downloadable) return;
    setDownloadError(null);
    setDownloading(true);
    try {
      await downloadAssetWithTicket(detail.id, detail.title);
    } catch (err) {
      setDownloadError(classifyAssetDownloadError(err, m));
    } finally {
      setDownloading(false);
    }
  };

  const handleCopyFingerprint = () => {
    if (!fingerprint) return;
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(fingerprint).then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1800);
      });
    }
  };

  return createPortal(
    <>
      <div className="studio-z-drawer fixed inset-0 flex justify-end">
        <div
          aria-hidden="true"
          className="studio-backdrop fixed inset-0"
          onClick={onClose}
        />
        <div
          ref={drawerRef}
          role="dialog"
          aria-modal="true"
          aria-label={m.detailDrawerLabel}
          className="relative z-10 flex h-full w-full max-w-md flex-col gap-md overflow-y-auto border-l border-border bg-surface p-xl shadow-card"
        >
          <div className="flex items-start justify-between gap-sm border-b border-border pb-md">
            <div className="min-w-0">
              <h2 id={titleId} className="m-0 text-card-title text-on-surface">
                {detail ? detail.title : m.detailDrawerLabel}
              </h2>
              {detail ? (
                <div className="mt-xs flex flex-wrap items-center gap-xs">
                  <NeutralBadge>{assetKindLabel(detail.asset_kind, m)}</NeutralBadge>
                  {detailFinalBadge ? (
                    detailFinalBadge.isPassed ? (
                      <StatusBadge variant="success">{m.autoSavedBadge}</StatusBadge>
                    ) : (
                      <StatusBadge
                        variant={detailFinalBadge.variant}
                        showIcon={detailFinalBadge.showIcon}
                      >
                        {detailFinalBadge.label}
                      </StatusBadge>
                    )
                  ) : null}
                </div>
              ) : null}
            </div>
            <button
              type="button"
              aria-label={m.detailCloseLabel}
              onClick={onClose}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-on-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {detailQuery.isLoading ? (
            <SkeletonCard variant="workspace" />
          ) : detailQuery.isError ? (
            <div
              role="alert"
              className="flex flex-col gap-sm rounded-lg border border-risk-line bg-risk-soft p-md text-body-sm text-risk"
            >
              <span className="inline-flex items-center gap-sm">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{isNotFound ? m.detailNotFound : m.detailError}</span>
              </span>
              {!isNotFound ? (
                <div>
                  <SecondaryButton
                    size="sm"
                    variant="destructive"
                    onClick={() => void detailQuery.refetch()}
                  >
                    {m.retry}
                  </SecondaryButton>
                </div>
              ) : null}
            </div>
          ) : detail ? (
            <div className="flex flex-col gap-lg">
              {isVideoAssetKind(detail.asset_kind) ? (
                <AuthorizedVideo
                  resource={{ kind: "media_asset_file", assetId: detail.id }}
                  aspectRatio={
                    detail.aspect_ratio === "9:16" || detail.aspect_ratio === "1:1"
                      ? detail.aspect_ratio
                      : "16:9"
                  }
                  durationSeconds={detail.duration_seconds ?? undefined}
                />
              ) : detail.asset_kind === "voiceover_audio" ? (
                <AuthorizedAudioPreview
                  assetId={detail.id}
                  durationSeconds={detail.duration_seconds}
                  m={m}
                />
              ) : (
                <AuthorizedLazyThumbnail
                  thumbnailUrl={detail.thumbnail_url ?? detail.file_url}
                  assetKind={detail.asset_kind}
                  aspectRatio={detail.aspect_ratio}
                  tenantId={tenantId}
                  alt={detail.title}
                  unavailableLabel={m.thumbnailUnavailable}
                  eager
                />
              )}

              <dl className="m-0 grid grid-cols-2 gap-sm text-body-sm">
                <SurfaceWell className="flex flex-col gap-xs">
                  <dt className="text-caption text-on-surface-muted">{m.detailCreatedLabel}</dt>
                  <dd className="m-0 font-semibold text-on-surface tabular-nums">
                    {formatIsoDate(detail.created_at)}
                  </dd>
                </SurfaceWell>
                <SurfaceWell className="flex flex-col gap-xs">
                  <dt className="text-caption text-on-surface-muted">{m.detailDurationLabel}</dt>
                  <dd className="m-0 font-semibold text-on-surface tabular-nums">
                    {detail.duration_seconds != null ? formatSeconds(detail.duration_seconds) : "—"}
                  </dd>
                </SurfaceWell>
              </dl>

              <SurfaceWell className="flex items-center justify-between gap-sm">
                <div className="min-w-0">
                  <p className="m-0 text-caption text-on-surface-muted">{m.sourceProjectLabel}</p>
                  <p className="m-0 truncate text-label text-on-surface">
                    {detail.source_project_title ?? m.viewSourceProject}
                  </p>
                </div>
                <Link
                  to={`/projects/${encodeURIComponent(detail.source_project_id)}`}
                  onClick={onClose}
                  className="inline-flex shrink-0 items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:text-primary-hover focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <span>{m.viewSourceProject}</span>
                  <ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                </Link>
              </SurfaceWell>

              <div className="flex flex-col gap-xs">
                <span className="text-caption text-on-surface-muted">{m.detailTagsLabel}</span>
                {detail.tags.length > 0 ? (
                  <div className="flex flex-wrap gap-xs">
                    {detail.tags.map((tag) => (
                      <NeutralBadge key={tag}>{tag}</NeutralBadge>
                    ))}
                  </div>
                ) : (
                  <span className="text-body-sm text-on-surface-muted">{m.detailNoTags}</span>
                )}
              </div>

              {detail.asset_kind === "final_video" || fingerprint || knownUnknowns.length > 0 ? (
                <section className="flex flex-col gap-sm border-t border-border pt-md">
                  <div className="flex flex-wrap items-center justify-between gap-sm">
                    <h3 className="m-0 inline-flex items-center gap-xs text-section-title text-on-surface">
                      <ShieldCheck className="h-4 w-4 text-primary" aria-hidden="true" />
                      <span>{m.deliveryTitle}</span>
                    </h3>
                    {envelope ? (
                      <NeutralBadge>
                        {`${m.deliveryVersionPrefix} ${envelope.version} ${m.deliveryVersionSuffix}`.trim()}
                      </NeutralBadge>
                    ) : null}
                  </div>

                  {detail.asset_kind === "final_video" ? (
                    <p className="m-0 text-caption text-on-surface-muted">
                      {detail.download_block_reason === "MEDIA_ASSET_REVIEW_NOT_PASSED"
                        ? m.deliveryPendingReviewNote
                        : detailFinalBadge?.isPassed
                          ? m.deliveryAutoSavedNote
                          : detailBlockCopy?.summaryNote ?? m.assetGenericBlockedNote}
                    </p>
                  ) : null}

                  {acceptanceInfo ? (
                    <div className="flex items-center justify-between gap-sm">
                      <span className="text-body-sm text-on-surface-body">
                        {m.deliveryAcceptanceLabel}
                      </span>
                      <StatusBadge variant={acceptanceInfo.variant}>
                        {acceptanceInfo.label}
                      </StatusBadge>
                    </div>
                  ) : null}

                  <div className="flex flex-col gap-xs">
                    <button
                      type="button"
                      aria-expanded={fingerprintOpen}
                      onClick={() => setFingerprintOpen((prev) => !prev)}
                      className="inline-flex items-center justify-between gap-sm rounded-sm border border-border-strong bg-surface px-tooltip-px py-sm text-left text-label-sm text-on-surface cursor-pointer hover:bg-surface-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                    >
                      <span>
                        {fingerprintOpen ? m.deliveryFingerprintHide : m.deliveryFingerprintShow}
                      </span>
                      {fingerprintOpen ? (
                        <ChevronUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      )}
                    </button>
                    {fingerprintOpen ? (
                      <SurfaceWell className="flex flex-col gap-sm">
                        <span className="text-caption text-on-surface-muted">
                          {m.deliveryFingerprintLabel}
                        </span>
                        {fingerprint ? (
                          <div className="flex items-center justify-between gap-sm">
                            <span className="min-w-0 break-all text-caption text-on-surface tabular-nums">
                              {fingerprint}
                            </span>
                            <SecondaryButton size="sm" onClick={handleCopyFingerprint}>
                              {copied ? (
                                <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                              ) : (
                                <Copy className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                              )}
                              <span>
                                {copied ? m.deliveryFingerprintCopied : m.deliveryFingerprintCopy}
                              </span>
                            </SecondaryButton>
                          </div>
                        ) : (
                          <span className="text-body-sm text-on-surface-body">
                            {m.deliveryFingerprintEmpty}
                          </span>
                        )}
                      </SurfaceWell>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-xs">
                    <span className="text-label-sm font-semibold text-on-surface">
                      {m.deliveryEvidenceLabel}
                    </span>
                    {evidenceLabels.length > 0 ? (
                      <ul className="m-0 flex list-none flex-col gap-xs p-0">
                        {evidenceLabels.map((label) => (
                          <li
                            key={label}
                            className="flex items-center gap-xs text-body-sm text-on-surface-body"
                          >
                            <Check className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                            <span>{label}</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="text-body-sm text-on-surface-muted">
                        {envelopeQuery.isError
                          ? m.deliveryEnvelopeUnavailable
                          : m.deliveryEvidenceEmpty}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-col gap-xs">
                    <span className="text-label-sm font-semibold text-on-surface">
                      {m.deliveryUnknownsTitle}
                    </span>
                    {knownUnknowns.length > 0 ? (
                      <ul className="m-0 flex list-disc flex-col gap-xs pl-lg text-body-sm text-on-surface-body">
                        {knownUnknowns.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <span className="text-body-sm text-on-surface-muted">
                        {m.deliveryUnknownsEmpty}
                      </span>
                    )}
                  </div>
                </section>
              ) : null}

              {downloadError ? (
                <div
                  role="alert"
                  className="rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
                >
                  {downloadError}
                </div>
              ) : null}

              {detailBlockCopy?.summaryNote ? (
                <p className="m-0 text-caption text-on-surface-muted">
                  {detailBlockCopy.summaryNote}
                </p>
              ) : null}

              <div className="mt-auto flex flex-wrap items-center gap-sm border-t border-border pt-md">
                <SecondaryButton
                  disabled={!detail.downloadable || downloading}
                  title={detailBlockCopy?.downloadTooltip}
                  onClick={() => void handleDownload()}
                  className="flex-1"
                >
                  <Download className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{m.downloadAction}</span>
                </SecondaryButton>
                <PrimaryButton
                  disabled={!detail.reusable}
                  title={detailBlockCopy?.reuseTooltip}
                  onClick={() => {
                    reuseMutation.reset();
                    setReuseOpen(true);
                  }}
                  className="flex-1"
                >
                  <Recycle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{m.reuseAction}</span>
                </PrimaryButton>
              </div>
            </div>
          ) : null}
        </div>
      </div>

      {detail ? (
        <ReuseAssetDialog
          open={reuseOpen}
          defaultTitle={detail.title}
          defaultAspectRatio={detail.aspect_ratio}
          m={m}
          submitting={reuseMutation.isPending}
          error={reuseMutation.error}
          onClose={() => setReuseOpen(false)}
          onSubmit={(payload) => reuseMutation.mutate(payload)}
        />
      ) : null}
    </>,
    document.body,
  );
}
