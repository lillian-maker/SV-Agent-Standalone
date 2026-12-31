import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Download, ExternalLink, Globe, Play } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { issueResourceTicket } from "../../api/auth";
import { apiUrl, probeAuthorizedResource } from "../../api/http";
import { studioApi } from "../../api/studio";
import { videoProjectsApi } from "../../api/videoProjects";
import { NotFoundPage } from "../../app/StatusPages";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { CreditEstimateBar } from "../../components/ui/CreditEstimateBar";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { VideoPlayer, type VideoAspectRatio } from "../../components/ui/VideoPlayer";
import { useI18n } from "../../i18n/useI18n";
import { generateClientId } from "../operationRecovery";
import { useDocumentHidden } from "../polling/useVisibilityPolling";
import {
  filterEligibleTalentAssets,
  formatLicenseExpiryDate,
  talentApi,
  type UpdateAiDisclosureInput,
} from "../talent/api";
import { AiDisclosureControl } from "../talent/components/AiDisclosureControl";
import {
  SUPPORTED_LOCALES,
  TARGET_REGION_OPTIONS,
  type SupportedLocaleCode,
} from "../talent/constants";
import { mapB9Error, mapB9UnknownError } from "../talent/errorMap";
import { getTalentMessages } from "../talent/messages";
import {
  localesApi,
  type DeriveLocalesDryRunOutput,
  type StudioProjectSummary,
} from "./api";
import { getLocalesMessages } from "./messages";
import { isDerivedProjectTerminal, mapDerivedProjectStatus } from "./statusMap";

const POLL_INTERVAL_MS = 4_000;

function toVideoAspectRatio(value: string | null | undefined): VideoAspectRatio {
  if (value === "16:9" || value === "1:1" || value === "9:16") return value;
  return "9:16";
}

export function LocaleDerivationPage() {
  const { projectId = "" } = useParams<{ projectId: string }>();
  const { locale: uiLocale } = useI18n();
  const m = getLocalesMessages(uiLocale);
  const tm = getTalentMessages(uiLocale);
  const hidden = useDocumentHidden();
  const queryClient = useQueryClient();

  const metadataQuery = useQuery({
    queryKey: ["studio", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 5 * 60_000,
  });

  const avatarEnabled = metadataQuery.data?.feature_flags?.avatar_dubbing === true;

  const sourceProjectQuery = useQuery({
    queryKey: ["studio", "projects", "detail", projectId],
    queryFn: ({ signal }) => videoProjectsApi.getStudioProject(projectId, { signal }),
    enabled: Boolean(projectId) && avatarEnabled,
  });

  const sourceProject = sourceProjectQuery.data;
  const sourceLocale = sourceProject?.language || sourceProject?.source_locale || "zh-CN";
  const targetLocaleOptions = useMemo(
    () => SUPPORTED_LOCALES.filter((loc) => loc !== sourceLocale),
    [sourceLocale],
  );

  const [targetLocale, setTargetLocale] = useState<string>("");
  const effectiveTargetLocale = targetLocaleOptions.includes(
    targetLocale as SupportedLocaleCode,
  )
    ? targetLocale
    : (targetLocaleOptions[0] ?? "");
  const [targetRegion, setTargetRegion] = useState<string>("US");
  const [mode, setMode] = useState<"dub_only" | "dub_and_lipsync">("dub_only");
  const [voiceAssetId, setVoiceAssetId] = useState<string>("");
  const [avatarAssetId, setAvatarAssetId] = useState<string>("");
  const [disclosure, setDisclosure] = useState<UpdateAiDisclosureInput>({
    visible_badge: true,
    acknowledge_disclosure_responsibility: false,
  });

  const [estimate, setEstimate] = useState<DeriveLocalesDryRunOutput | null>(null);
  const [isEstimating, setIsEstimating] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [formError, setFormError] = useState<{ code: string; headline: string; action: string } | null>(null);
  const [previewChildId, setPreviewChildId] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [listNotice, setListNotice] = useState<string | null>(null);

  const submitKeyRef = useRef<string | null>(null);
  const voiceSelectRef = useRef<HTMLDivElement | null>(null);
  const formCardRef = useRef<HTMLDivElement | null>(null);

  const assetsQuery = useQuery({
    queryKey: ["studio", "talent-assets", "derive", effectiveTargetLocale, targetRegion, mode],
    queryFn: ({ signal }) =>
      talentApi.listTalentAssets(
        {
          locale: effectiveTargetLocale,
          region: targetRegion,
        },
        { signal },
      ),
    enabled: avatarEnabled && Boolean(targetRegion) && Boolean(effectiveTargetLocale),
    staleTime: 60_000,
  });

  const eligibleVoices = useMemo(
    () =>
      filterEligibleTalentAssets(assetsQuery.data?.items ?? [], {
        subjectType: "voice",
        locale: effectiveTargetLocale,
        region: targetRegion,
      }),
    [assetsQuery.data?.items, effectiveTargetLocale, targetRegion],
  );

  const eligibleAvatars = useMemo(
    () =>
      filterEligibleTalentAssets(assetsQuery.data?.items ?? [], {
        subjectType: "avatar_likeness",
        locale: effectiveTargetLocale,
        region: targetRegion,
        shotKind: "avatar_talking_head",
      }),
    [assetsQuery.data?.items, effectiveTargetLocale, targetRegion],
  );

  const derivedQueryKey = ["studio", "derived-locales", projectId] as const;
  const derivedQuery = useQuery({
    queryKey: derivedQueryKey,
    queryFn: ({ signal }) => localesApi.listDerivedLocaleProjects(projectId, { signal }),
    enabled: avatarEnabled && Boolean(projectId),
    // Q2 -> A: visibility-aware 4s polling ONLY while non-terminal children exist (zero per-child SSE).
    refetchInterval: (query) => {
      if (hidden) return false;
      const items = query.state.data ?? [];
      const hasActive = items.some((item) => !isDerivedProjectTerminal(item.status));
      return hasActive ? POLL_INTERVAL_MS : false;
    },
  });

  // Reset cached dry-run estimate when inputs change.
  const invalidateEstimate = () => {
    setEstimate(null);
    setFormError(null);
    submitKeyRef.current = null;
  };

  const handleEstimate = async () => {
    setFormError(null);
    if (!voiceAssetId) {
      setFormError({
        code: "VOICE_REQUIRED",
        headline: m.voiceMissingHint,
        action: tm.emptyVoicesReason,
      });
      return;
    }
    if (mode === "dub_and_lipsync" && !avatarAssetId) {
      setFormError({
        code: "AVATAR_REQUIRED",
        headline: m.avatarMissingHint,
        action: tm.emptyAvatarsReason,
      });
      return;
    }
    setIsEstimating(true);
    try {
      const res = await localesApi.estimateLocaleDerivation(projectId, {
        target_locale: effectiveTargetLocale,
        target_region: targetRegion,
        derivation_mode: mode,
        voice_asset_id: voiceAssetId,
        voice_owner_scope: "platform",
        avatar_asset_id: avatarAssetId || null,
        avatar_owner_scope: avatarAssetId ? "platform" : null,
        visible_badge: targetRegion === "CN" ? true : disclosure.visible_badge,
        acknowledge_disclosure_responsibility:
          targetRegion === "CN" ? false : disclosure.acknowledge_disclosure_responsibility,
      });
      setEstimate(res);
    } catch (err) {
      const mapped = mapB9UnknownError(err, uiLocale);
      setFormError({ code: mapped.code, headline: mapped.headline, action: mapped.action });
      setEstimate(null);
    } finally {
      setIsEstimating(false);
    }
  };

  const handleSubmit = async () => {
    setFormError(null);
    if (!voiceAssetId) {
      setFormError({
        code: "VOICE_REQUIRED",
        headline: m.voiceMissingHint,
        action: tm.emptyVoicesReason,
      });
      return;
    }
    if (mode === "dub_and_lipsync" && !avatarAssetId) {
      setFormError({
        code: "AVATAR_REQUIRED",
        headline: m.avatarMissingHint,
        action: tm.emptyAvatarsReason,
      });
      return;
    }
    setIsSubmitting(true);
    const key = submitKeyRef.current ?? `derive-locale-${generateClientId()}`;
    submitKeyRef.current = key;
    try {
      await localesApi.deriveProjectLocales(
        projectId,
        {
          target_locale: effectiveTargetLocale,
          target_region: targetRegion,
          derivation_mode: mode,
          voice_asset_id: voiceAssetId,
          voice_owner_scope: "platform",
          avatar_asset_id: avatarAssetId || null,
          avatar_owner_scope: avatarAssetId ? "platform" : null,
          visible_badge: targetRegion === "CN" ? true : disclosure.visible_badge,
          acknowledge_disclosure_responsibility:
            targetRegion === "CN" ? false : disclosure.acknowledge_disclosure_responsibility,
        },
        key,
      );
      submitKeyRef.current = null;
      setEstimate(null);
      await queryClient.invalidateQueries({ queryKey: derivedQueryKey });
    } catch (err) {
      const mapped = mapB9UnknownError(err, uiLocale);
      setFormError({ code: mapped.code, headline: mapped.headline, action: mapped.action });
    } finally {
      setIsSubmitting(false);
    }
  };

  const openAuthorizedArtifact = async (child: StudioProjectSummary, download: boolean) => {
    setListNotice(null);
    const basePath = `/api/v1/video-projects/${encodeURIComponent(child.id)}/artifact`;
    const resourcePath = download ? `${basePath}?disposition=attachment` : basePath;
    try {
      await issueResourceTicket(basePath);
      const url = apiUrl(resourcePath);
      if (download) {
        await probeAuthorizedResource(url);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = `${child.id}-final.mp4`;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      } else {
        setPreviewChildId(child.id);
        setPreviewUrl(url);
      }
    } catch {
      setListNotice(m.downloadFailed);
    }
  };

  // Feature gate: neutral skeleton while loading, strict 404 when off or metadata failed.
  if (metadataQuery.isLoading) {
    return (
      <div className="flex flex-col gap-md">
        <SkeletonCard variant="workspace" />
        <SkeletonCard variant="table" />
      </div>
    );
  }
  if (metadataQuery.isError || !avatarEnabled) {
    return <NotFoundPage />;
  }

  const children = derivedQuery.data ?? [];
  const completedCount = children.filter((c) => c.status === "completed").length;
  const failedItems = children.filter((c) => c.status === "failed");
  const firstFailedId = failedItems[0]?.id ?? null;
  const hasRunning = children.some((c) => !isDerivedProjectTerminal(c.status));
  const productId = sourceProject?.product_id ?? null;

  const regionOptions = TARGET_REGION_OPTIONS.map((code) => ({
    value: code,
    label: tm.regionNames[code] ?? code,
  }));
  const voiceOptions = eligibleVoices.map((item) => ({
    value: item.id,
    label: `${item.display_label} (${tm.regionsPrefix}${item.allowed_regions.join(", ")} · ${tm.expiresPrefix}${formatLicenseExpiryDate(item.rights_expires_at, tm.noExpiry)})`,
  }));
  const avatarOptions = [
    ...(mode === "dub_only" ? [{ value: "", label: tm.noneOption }] : []),
    ...eligibleAvatars.map((item) => ({
      value: item.id,
      label: `${item.display_label} (${tm.regionsPrefix}${item.allowed_regions.join(", ")} · ${tm.expiresPrefix}${formatLicenseExpiryDate(item.rights_expires_at, tm.noExpiry)})`,
    })),
  ];

  return (
    <div className="flex flex-col gap-lg" data-testid="locale-derivation-page">
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <Link
          to={`/projects/${encodeURIComponent(projectId)}`}
          className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{m.backToWorkspace}</span>
        </Link>
      </div>

      <div className="flex flex-col gap-xs">
        <h1 className="m-0 text-page-title text-on-surface">{m.derivePageTitle}</h1>
        <p className="m-0 text-body-sm text-on-surface-muted">{m.derivePageSubtitle}</p>
        {sourceProject ? (
          <p className="m-0 text-caption text-on-surface-body">
            {`${sourceProject.title} · ${m.sourceLocaleLabel}: ${sourceLocale}`}
          </p>
        ) : null}
      </div>

      {sourceProjectQuery.isError ? (
        <Card>
          <EmptyStateBlock
            icon={AlertCircle}
            title={m.noSourceProjectTitle}
            description={m.noSourceProjectDesc}
          />
        </Card>
      ) : (
        <>
          <div ref={formCardRef}>
            <Card className="flex flex-col gap-md">
              <div className="grid grid-cols-1 gap-sm md:grid-cols-3">
                <div className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {m.targetLocaleLabel}
                  </span>
                  <CustomSelect
                    ariaLabel={m.targetLocaleLabel}
                    options={targetLocaleOptions.map((loc) => ({ value: loc, label: loc }))}
                    value={effectiveTargetLocale}
                    onChange={(next) => {
                      setTargetLocale(next);
                      setVoiceAssetId("");
                      setAvatarAssetId("");
                      invalidateEstimate();
                    }}
                  />
                </div>

                <div className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {m.targetRegionLabel}
                  </span>
                  <CustomSelect
                    ariaLabel={m.targetRegionLabel}
                    options={regionOptions}
                    value={targetRegion}
                    onChange={(next) => {
                      setTargetRegion(next);
                      setVoiceAssetId("");
                      setAvatarAssetId("");
                      if (next === "CN") {
                        setDisclosure({
                          visible_badge: true,
                          acknowledge_disclosure_responsibility: false,
                        });
                      }
                      invalidateEstimate();
                    }}
                  />
                </div>

                <div className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {m.deriveModeLabel}
                  </span>
                  <SegmentedControl<"dub_only" | "dub_and_lipsync">
                    ariaLabel={m.deriveModeLabel}
                    value={mode}
                    options={[
                      { value: "dub_only", label: m.modeDubOnly },
                      { value: "dub_and_lipsync", label: m.modeDubLipsync },
                    ]}
                    onChange={(next) => {
                      setMode(next);
                      invalidateEstimate();
                    }}
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-sm md:grid-cols-2">
                <div ref={voiceSelectRef} className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {m.voiceRequiredLabel}
                  </span>
                  {assetsQuery.isLoading ? (
                    <SkeletonCard variant="list" />
                  ) : eligibleVoices.length === 0 ? (
                    <SurfaceWell role="status" className="text-caption text-on-surface-body">
                      {tm.emptyVoicesReason}
                    </SurfaceWell>
                  ) : (
                    <CustomSelect
                      ariaLabel={m.voiceRequiredLabel}
                      placeholder={tm.selectPlaceholder}
                      options={voiceOptions}
                      value={voiceAssetId}
                      onChange={(next) => {
                        setVoiceAssetId(next);
                        invalidateEstimate();
                      }}
                    />
                  )}
                </div>

                <div className="flex flex-col gap-xs">
                  <span className="text-label-sm font-medium text-on-surface-body">
                    {mode === "dub_and_lipsync" ? m.avatarRequiredLabel : m.avatarOptionalLabel}
                  </span>
                  {assetsQuery.isLoading ? (
                    <SkeletonCard variant="list" />
                  ) : eligibleAvatars.length === 0 ? (
                    <SurfaceWell role="status" className="text-caption text-on-surface-body">
                      {tm.emptyAvatarsReason}
                    </SurfaceWell>
                  ) : (
                    <CustomSelect
                      ariaLabel={
                        mode === "dub_and_lipsync" ? m.avatarRequiredLabel : m.avatarOptionalLabel
                      }
                      placeholder={tm.selectPlaceholder}
                      options={avatarOptions}
                      value={avatarAssetId}
                      onChange={(next) => {
                        setAvatarAssetId(next);
                        invalidateEstimate();
                      }}
                    />
                  )}
                </div>
              </div>

              <AiDisclosureControl
                headingLevel="h2"
                targetRegion={targetRegion}
                visibleBadge={disclosure.visible_badge}
                badgeText={effectiveTargetLocale === "zh-CN" ? "AI 生成" : "AI-generated"}
                onChange={(next) => {
                  setDisclosure(next);
                  invalidateEstimate();
                }}
              />

              {formError ? (
                <div
                  role="alert"
                  data-testid="derive-form-error"
                  data-error-code={formError.code}
                  className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
                >
                  <div className="flex items-start gap-xs">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <div className="flex flex-col gap-xs">
                      <strong className="font-semibold">{formError.headline}</strong>
                      <span>{formError.action}</span>
                    </div>
                  </div>
                  {formError.code === "FACT_TRANSLATION_UNCONFIRMED" && productId ? (
                    <Link
                      to={`/products/${encodeURIComponent(productId)}?tab=translations&fromProjectId=${encodeURIComponent(projectId)}`}
                      data-testid="link-go-confirm-translations"
                      className="inline-flex h-8 shrink-0 items-center gap-xs rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft"
                    >
                      <span>{m.goConfirmTranslationsBtn}</span>
                      <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    </Link>
                  ) : null}
                </div>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-md rounded-lg bg-surface-canvas px-md py-sm">
                <div className="min-w-0 flex-1">
                  {estimate ? (
                    <CreditEstimateBar
                      estimatedCredits={estimate.estimated_credits}
                      provisional={estimate.provisional}
                      availableCredits={null}
                    />
                  ) : (
                    <p className="m-0 text-body-sm text-on-surface-body">
                      {isEstimating ? m.estimatingLabel : m.estimateRequiredHint}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-sm">
                  <SecondaryButton
                    loading={isEstimating}
                    disabled={isEstimating || isSubmitting}
                    onClick={() => void handleEstimate()}
                    data-testid="btn-estimate-derive"
                  >
                    <span>{isEstimating ? m.estimatingLabel : m.btnEstimate}</span>
                  </SecondaryButton>
                  <PrimaryButton
                    loading={isSubmitting}
                    disabled={!estimate || isSubmitting}
                    onClick={() => void handleSubmit()}
                    data-testid="btn-submit-derive"
                  >
                    <span>{isSubmitting ? m.submittingDerive : m.btnSubmitDerive}</span>
                  </PrimaryButton>
                </div>
              </div>
            </Card>
          </div>

          <Card className="flex flex-col gap-md">
            <div className="flex flex-wrap items-center justify-between gap-sm">
              <div className="flex flex-col gap-xs">
                <h2 className="m-0 text-card-title text-on-surface">{m.derivedListTitle}</h2>
                {hasRunning ? (
                  <p className="m-0 text-caption text-on-surface-muted">{m.pollHint}</p>
                ) : null}
              </div>

              {completedCount > 0 && failedItems.length > 0 && firstFailedId ? (
                <button
                  type="button"
                  data-testid="partial-failure-summary"
                  onClick={() => {
                    const el = document.getElementById(`derived-child-${firstFailedId}`);
                    el?.scrollIntoView({ behavior: "smooth" });
                    el?.focus();
                  }}
                  className="inline-flex items-center gap-xs rounded-full border border-risk-line bg-risk-soft px-sm py-1 text-badge text-risk cursor-pointer hover:underline"
                >
                  <span>
                    {m.partialSummaryTemplate
                      .replace("{done}", String(completedCount))
                      .replace("{failed}", String(failedItems.length))}
                  </span>
                  <span>{m.partialJumpBtn}</span>
                </button>
              ) : null}
            </div>

            {listNotice ? (
              <div
                role="alert"
                className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
              >
                {listNotice}
              </div>
            ) : null}

            {derivedQuery.isLoading ? (
              <SkeletonCard variant="table" />
            ) : children.length === 0 ? (
              <EmptyStateBlock
                icon={Globe}
                title={m.emptyDerivedTitle}
                description={m.emptyDerivedDesc}
              />
            ) : (
              <div className="grid grid-cols-1 gap-md md:grid-cols-2">
                {children.map((child) => {
                  const st = mapDerivedProjectStatus(child.status, m);
                  const isFailed = child.status === "failed";
                  const isDone = child.status === "completed";
                  const isActive = !isDerivedProjectTerminal(child.status);
                  const failureInfo = isFailed
                    ? mapB9Error(child.error_code, uiLocale)
                    : null;
                  const needsTranslations = child.error_code === "FACT_TRANSLATION_UNCONFIRMED";
                  const needsVoiceChange = Boolean(
                    child.error_code && child.error_code.startsWith("TALENT_LICENSE_"),
                  );

                  return (
                    <article
                      key={child.id}
                      id={`derived-child-${child.id}`}
                      tabIndex={-1}
                      data-testid={`derived-child-${child.id}`}
                      className="flex flex-col gap-sm rounded-xl border border-border bg-surface p-md"
                    >
                      <div className="flex items-center justify-between gap-sm">
                        <h3 className="m-0 truncate text-section-title text-on-surface">
                          {child.title}
                        </h3>
                        <StatusBadge variant={st.variant} showIcon={false}>
                          {st.label}
                        </StatusBadge>
                      </div>

                      {isFailed && failureInfo ? (
                        <div
                          role="alert"
                          data-testid={`derived-child-error-${child.id}`}
                          className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft p-sm text-body-sm text-risk"
                        >
                          <span className="font-semibold">{failureInfo.headline}</span>
                          <span className="text-caption">{failureInfo.action}</span>
                          <div className="flex flex-wrap items-center gap-xs pt-xs">
                            {needsTranslations && productId ? (
                              <Link
                                to={`/products/${encodeURIComponent(productId)}?tab=translations&fromProjectId=${encodeURIComponent(projectId)}`}
                                className="inline-flex h-8 items-center rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft"
                              >
                                {m.goConfirmTranslationsBtn}
                              </Link>
                            ) : null}
                            {needsVoiceChange ? (
                              <SecondaryButton
                                size="sm"
                                onClick={() => {
                                  voiceSelectRef.current?.scrollIntoView({ behavior: "smooth" });
                                }}
                              >
                                {m.btnChangeVoice}
                              </SecondaryButton>
                            ) : null}
                            {!needsTranslations && !needsVoiceChange ? (
                              <SecondaryButton
                                size="sm"
                                onClick={() => {
                                  formCardRef.current?.scrollIntoView({ behavior: "smooth" });
                                }}
                              >
                                {m.btnRetryDerive}
                              </SecondaryButton>
                            ) : null}
                            <Link
                              to={`/projects/${encodeURIComponent(child.id)}`}
                              className="inline-flex h-8 items-center rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-on-surface no-underline hover:bg-surface-soft"
                            >
                              {m.btnOpenWorkspace}
                            </Link>
                          </div>
                        </div>
                      ) : null}

                      {isDone ? (
                        <div className="flex flex-col gap-sm">
                          {previewChildId === child.id && previewUrl ? (
                            <div className="flex flex-col gap-xs">
                              <VideoPlayer
                                src={previewUrl}
                                aspectRatio={toVideoAspectRatio(child.aspect_ratio)}
                              />
                              <SecondaryButton
                                size="sm"
                                onClick={() => {
                                  setPreviewChildId(null);
                                  setPreviewUrl(null);
                                }}
                              >
                                {m.previewCloseLabel}
                              </SecondaryButton>
                            </div>
                          ) : null}
                          <div className="flex flex-wrap items-center gap-xs">
                            <SecondaryButton
                              size="sm"
                              onClick={() => void openAuthorizedArtifact(child, false)}
                              data-testid={`btn-preview-child-${child.id}`}
                            >
                              <Play className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>{m.btnPreview}</span>
                            </SecondaryButton>
                            <PrimaryButton
                              size="sm"
                              onClick={() => void openAuthorizedArtifact(child, true)}
                              data-testid={`btn-download-child-${child.id}`}
                            >
                              <Download className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>{m.btnDownload}</span>
                            </PrimaryButton>
                            <Link
                              to={`/projects/${encodeURIComponent(child.id)}`}
                              className="inline-flex h-8 items-center rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft"
                            >
                              {m.btnOpenWorkspace}
                            </Link>
                          </div>
                        </div>
                      ) : null}

                      {isActive ? (
                        <div>
                          <Link
                            to={`/projects/${encodeURIComponent(child.id)}`}
                            className="inline-flex h-8 items-center rounded-sm border border-border-strong bg-surface px-sm text-label-sm font-medium text-primary no-underline hover:bg-surface-soft"
                          >
                            {m.btnOpenWorkspace}
                          </Link>
                        </div>
                      ) : null}
                    </article>
                  );
                })}
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}

export default LocaleDerivationPage;
