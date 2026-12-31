import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowRight, Film, Info, RotateCcw } from "lucide-react";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type KeyboardEvent,
} from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { ApiProblem, isAbortError } from "../../api/client";
import { studioApi } from "../../api/studio";
import type {
  CreditsBalanceOutput,
  CreditEstimateOutput,
  StudioIntentInput,
  StudioIntentOutput,
  StudioMetadataOutput,
  StudioProjectListOutput,
} from "../../api/types";
import { videoProjectsApi } from "../../api/videoProjects";
import { NeutralBadge, RiskBadge } from "../../components/ui/Badge";
import { PrimaryButton, SecondaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { CreditEstimateBar } from "../../components/ui/CreditEstimateBar";
import { CustomCheckbox } from "../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../components/ui/CustomSelect";
import { GlassTooltip } from "../../components/ui/GlassTooltip";
import { SegmentedControl } from "../../components/ui/SegmentedControl";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { Textarea, TextInput } from "../../components/ui/TextField";
import { isUnknownOperationFailure } from "../operationRecovery";
import { resolveProjectStatusBadge } from "../projects/list/projectStatusBadge";
import { MultiImageUploader, type ManagedUploadItem } from "./components/MultiImageUploader";
import { formatCreditsUnit, pluralEn } from "../shared/pluralize";
import { QuotaExceededAlert } from "../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../shared/quotaErrors";
import { localizeEstimateBreakdownLabel } from "../shared/backendI18n";
import { SafeThumbnail } from "./components/SafeThumbnail";
import { resolveImageUploadLimits } from "./directUpload";
import {
  classifyLinkImportError,
  isValidPublicHttpUrl,
  looksLikeUrl,
  type LinkImportErrorCategory,
} from "./inputDetection";
import {
  clearPendingIntent,
  createPendingIntent,
  markPendingIntentUnknown,
  readPendingIntent,
  type PendingIntentRecord,
} from "./intentRecovery";
import { formatIsoDate, useCreateMessages, type CreateMessageKey } from "./messages";

type AllowedIntentKind = "product_url" | "product_media" | "idea_text" | "reference_video";
type AspectRatio = "9:16" | "16:9" | "1:1";
type DurationSeconds = 15 | 30;
type ProjectSummaryItem = StudioProjectListOutput["items"][number];

const CreateReferencePanel = lazy(() =>
  import("../replicate/components/CreateReferencePanel").then((mod) => ({
    default: mod.CreateReferencePanel,
  })),
);
const CreateBatchPanel = lazy(() =>
  import("../batch/components/CreateBatchPanel").then((mod) => ({
    default: mod.CreateBatchPanel,
  })),
);

const DEFAULT_SHOT_COUNT = 5;

function linkErrorTitleKey(category: LinkImportErrorCategory): CreateMessageKey {
  switch (category) {
    case "unsupported_data":
      return "errorLinkUnsupportedTitle";
    case "security_blocked":
      return "errorLinkBlockedTitle";
    case "timeout":
      return "errorLinkTimeoutTitle";
    default:
      return "errorLinkGenericTitle";
  }
}

function linkErrorBodyKey(category: LinkImportErrorCategory): CreateMessageKey {
  switch (category) {
    case "unsupported_data":
      return "errorLinkUnsupportedBody";
    case "security_blocked":
      return "errorLinkBlockedBody";
    case "timeout":
      return "errorLinkTimeoutBody";
    default:
      return "errorLinkGenericBody";
  }
}

function navigateFromIntent(
  navigate: ReturnType<typeof useNavigate>,
  res: StudioIntentOutput,
  fastMode: boolean,
) {
  if (res.next_step === "confirm_facts" && res.product_id) {
    navigate(`/products/${res.product_id}`, {
      state: {
        fromProjectId: res.project_id,
        importJobId: res.import_job_id,
        fastModePaused: fastMode,
      },
    });
    return;
  }
  if (res.project_id) {
    navigate(`/projects/${res.project_id}`);
    return;
  }
  if (res.product_id) {
    navigate(`/products/${res.product_id}`);
    return;
  }
  navigate("/projects");
}

function RecentProjectCard({ project }: { project: ProjectSummaryItem }) {
  const { locale, t, formatCredits } = useCreateMessages();
  const badge = resolveProjectStatusBadge(project);

  return (
    <Link
      to={`/projects/${project.id}`}
      className="group block min-w-0 no-underline focus-visible:rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    >
      <Card as="article" interactive compact className="flex h-full flex-col gap-sm">
        <SafeThumbnail
          src={project.thumbnail_url}
          alt={project.title}
          fallbackLabel={t("thumbnailFallbackLabel")}
          className="h-24 w-full"
        />
        <div className="flex min-w-0 flex-1 flex-col gap-xs">
          <div className="flex items-start justify-between gap-xs">
            <h3 className="m-0 line-clamp-2 text-section-title text-on-surface">
              {project.title}
            </h3>
            {badge.kind === "success" ? (
              <StatusBadge variant="success" className="shrink-0">
                {t(badge.labelKey)}
              </StatusBadge>
            ) : badge.kind === "risk" ? (
              <RiskBadge className="shrink-0">{t(badge.labelKey)}</RiskBadge>
            ) : (
              <NeutralBadge className="shrink-0">{t(badge.labelKey)}</NeutralBadge>
            )}
          </div>
          {project.product_title ? (
            <p className="m-0 truncate text-caption text-on-surface-muted">
              {project.product_title}
            </p>
          ) : null}
          <div className="mt-auto flex flex-wrap items-center gap-xs pt-xs text-caption text-on-surface-body tabular-nums">
            <span>{t("paramsDurationUnit", { n: project.target_duration_seconds })}</span>
            <span>{project.aspect_ratio}</span>
            <span>
              {t("recentShotsTemplate", {
                done: project.completed_shot_count,
                total: project.shot_count,
                shotWord: pluralEn(project.shot_count, "shot"),
              })}
            </span>
            {project.fast_mode ? (
              <NeutralBadge>{t("recentFastMode")}</NeutralBadge>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-xs text-caption text-on-surface-muted tabular-nums">
            <span>
              {t("recentCreditsTemplate", {
                n: formatCredits(project.credits_used),
                creditWord: formatCreditsUnit(locale, project.credits_used),
              })}
              {project.provisional ? ` (${t("recentProvisional")})` : ""}
            </span>
            <span>{formatIsoDate(project.updated_at)}</span>
          </div>
        </div>
      </Card>
    </Link>
  );
}

export function CreatePage() {
  const { locale, t, formatCredits } = useCreateMessages();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const initialRecovery = useMemo(() => readPendingIntent(), []);
  const requestedMode = searchParams.get("mode");

  const [batchMode, setBatchMode] = useState(() => requestedMode === "batch");
  const [quotaError, setQuotaError] = useState<{ code: string; retryAfter?: number } | null>(null);
  const [intentKind, setIntentKind] = useState<AllowedIntentKind>(() => {
    if (requestedMode === "reference_video") return "reference_video";
    const k = initialRecovery?.input.intent_kind;
    return k === "product_url" || k === "product_media" || k === "idea_text" ? k : "product_url";
  });
  const [productUrl, setProductUrl] = useState(() => initialRecovery?.input.product_url ?? "");
  const [ideaText, setIdeaText] = useState(() => initialRecovery?.input.idea_text ?? "");
  const [mediaNote, setMediaNote] = useState("");
  const [uploads, setUploads] = useState<ManagedUploadItem[]>([]);
  const [duration, setDuration] = useState<DurationSeconds>(() =>
    initialRecovery?.input.target_duration_seconds === 30 ? 30 : 15,
  );
  const [aspectRatio, setAspectRatio] = useState<AspectRatio>(() => {
    const r = initialRecovery?.input.aspect_ratio;
    return r === "9:16" || r === "16:9" || r === "1:1" ? r : "9:16";
  });
  const [fastMode, setFastMode] = useState(() => Boolean(initialRecovery?.input.fast_mode));

  const [autoSwitchedNotice, setAutoSwitchedNotice] = useState<string | null>(null);
  const [manualOverrideIdea, setManualOverrideIdea] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<{
    kind: "link" | "forbidden" | "generic";
    category?: LinkImportErrorCategory;
    detail?: string;
  } | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [pendingRecovery, setPendingRecovery] = useState<PendingIntentRecord | null>(initialRecovery);

  const submittingRef = useRef(false);
  const autoRecoveredRef = useRef(false);

  const metadataQuery = useQuery<StudioMetadataOutput>({
    queryKey: ["studio", "metadata"],
    queryFn: ({ signal }) => studioApi.getMetadata({ signal }),
    staleTime: 60_000,
  });

  const balanceQuery = useQuery<CreditsBalanceOutput>({
    queryKey: ["studio", "credits", "balance"],
    queryFn: ({ signal }) => studioApi.getCreditsBalance({ signal }),
    staleTime: 15_000,
  });

  const recentQuery = useQuery<StudioProjectListOutput>({
    queryKey: ["studio", "projects", "recent"],
    queryFn: ({ signal }) => videoProjectsApi.listStudioProjects({ limit: 4 }, { signal }),
    staleTime: 15_000,
  });

  const shotCount = duration === 30 ? 6 : DEFAULT_SHOT_COUNT;
  const estimateQuery = useQuery<CreditEstimateOutput>({
    queryKey: ["studio", "credits", "estimate", duration, aspectRatio, shotCount],
    queryFn: ({ signal }) =>
      studioApi.estimateCredits(
        {
          target_duration_seconds: duration,
          aspect_ratio: aspectRatio,
          shot_count: shotCount,
          quality_tier: "standard",
          include_voiceover: true,
        },
        { signal },
      ),
    retry: false,
    staleTime: 10_000,
  });

  const uploadLimits = useMemo(
    () => resolveImageUploadLimits(metadataQuery.data),
    [metadataQuery.data],
  );

  const durationOptions = useMemo(() => {
    const raw = metadataQuery.data?.durations_seconds ?? [15, 30];
    const valid = raw.filter((d): d is DurationSeconds => d === 15 || d === 30);
    const list = valid.length > 0 ? valid : ([15, 30] as DurationSeconds[]);
    return list.map((d) => ({
      value: String(d),
      label: t("paramsDurationUnit", { n: d }),
    }));
  }, [metadataQuery.data?.durations_seconds, t]);

  const aspectOptions = useMemo(() => {
    const raw = metadataQuery.data?.aspect_ratios ?? ["9:16", "16:9", "1:1"];
    const labelMap: Record<AspectRatio, string> = {
      "9:16": t("aspect916"),
      "16:9": t("aspect169"),
      "1:1": t("aspect11"),
    };
    return raw.map((ratio) => ({
      value: ratio,
      label: labelMap[ratio] ?? ratio,
    }));
  }, [metadataQuery.data?.aspect_ratios, t]);

  const executeIntent = useCallback(
    async (record: PendingIntentRecord) => {
      if (submittingRef.current) return;
      submittingRef.current = true;
      setIsSubmitting(true);
      setSubmitError(null);

      try {
        const res = await studioApi.createIntent(record.input, {
          idempotencyKey: record.idempotency_key,
        });
        clearPendingIntent();
        setPendingRecovery(null);
        await queryClient.invalidateQueries({ queryKey: ["studio", "projects"] });
        navigateFromIntent(navigate, res, Boolean(record.input.fast_mode));
      } catch (err) {
        if (isAbortError(err)) {
          return;
        }
        if (isUnknownOperationFailure(err)) {
          const updated = markPendingIntentUnknown(record);
          setPendingRecovery(updated);
          setSubmitError({
            kind: "generic",
            detail: err instanceof ApiProblem ? err.problem.detail : t("errorSubmitFallback"),
          });
          return;
        }
        clearPendingIntent();
        setPendingRecovery(null);
        if (err instanceof ApiProblem) {
          if (isQuotaErrorCode(err.problem.code)) {
            setQuotaError({
              code: err.problem.code,
              retryAfter: err.problem.retry_after_seconds,
            });
            return;
          }
          if (err.problem.status === 403) {
            setSubmitError({ kind: "forbidden", detail: err.problem.detail });
            return;
          }
          if (record.input.intent_kind === "product_url") {
            setSubmitError({
              kind: "link",
              category: classifyLinkImportError(err.problem.code),
              detail: err.problem.detail,
            });
            return;
          }
          setSubmitError({ kind: "generic", detail: err.problem.detail });
          return;
        }
        setSubmitError({ kind: "generic", detail: t("errorSubmitFallback") });
      } finally {
        submittingRef.current = false;
        setIsSubmitting(false);
      }
    },
    [navigate, queryClient, t],
  );

  // Automatically replay an interrupted "submitting" record once after reload.
  useEffect(() => {
    if (autoRecoveredRef.current) return;
    if (pendingRecovery && pendingRecovery.state === "submitting") {
      autoRecoveredRef.current = true;
      const timer = window.setTimeout(() => {
        void executeIntent(pendingRecovery);
      }, 0);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [executeIntent, pendingRecovery]);

  const estimate = estimateQuery.data ?? null;
  const availableCredits =
    estimate?.available_credits ?? balanceQuery.data?.available_credits ?? null;
  const isInsufficient =
    estimate !== null &&
    (estimate.sufficient_balance === false ||
      (availableCredits !== null && availableCredits < estimate.estimated_credits));
  const shortfall =
    isInsufficient && estimate !== null && availableCredits !== null
      ? Math.max(0, estimate.estimated_credits - availableCredits)
      : 0;
  const hasUploadingFiles = uploads.some((u) => u.status === "uploading");
  const verifiedUploadIds = useMemo(
    () => uploads.filter((u) => u.status === "uploaded" && u.uploadId).map((u) => u.uploadId as string),
    [uploads],
  );

  const estimateBlocked = estimateQuery.isError || !estimate;
  const submitDisabled = isSubmitting || estimateBlocked || isInsufficient || hasUploadingFiles;

  const handleIdeaChange = (value: string) => {
    setIdeaText(value);
    setValidationError(null);
    setSubmitError(null);
    if (!manualOverrideIdea && !looksLikeUrl(value)) {
      setAutoSwitchedNotice(null);
    }
  };

  const handleIdeaPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    if (manualOverrideIdea) return;
    const pasted = event.clipboardData.getData("text").trim();
    if (!looksLikeUrl(pasted)) return;
    event.preventDefault();
    setProductUrl(pasted);
    setIdeaText(pasted);
    setIntentKind("product_url");
    setAutoSwitchedNotice(t("urlDetectedSwitch"));
    window.setTimeout(() => {
      document.getElementById("create-product-url")?.focus();
    }, 0);
  };

  const handleUrlChange = (value: string) => {
    setProductUrl(value);
    setValidationError(null);
    setSubmitError(null);
    setAutoSwitchedNotice(null);
  };

  const handleModeChange = (next: AllowedIntentKind) => {
    setIntentKind(next);
    setValidationError(null);
    setSubmitError(null);
    setQuotaError(null);
    setAutoSwitchedNotice(null);
    if (next === "reference_video") {
      setBatchMode(false);
    }
    if (next !== "idea_text") {
      setManualOverrideIdea(false);
    }
  };

  const handleSubmit = () => {
    if (submittingRef.current || submitDisabled) return;
    setValidationError(null);
    setSubmitError(null);

    let payload: StudioIntentInput;
    if (intentKind === "product_url") {
      const trimmed = productUrl.trim();
      if (!trimmed) {
        setValidationError(t("errorUrlRequired"));
        document.getElementById("create-product-url")?.focus();
        return;
      }
      if (!isValidPublicHttpUrl(trimmed)) {
        setValidationError(t("errorUrlInvalid"));
        document.getElementById("create-product-url")?.focus();
        return;
      }
      payload = {
        intent_kind: "product_url",
        product_url: trimmed,
        target_duration_seconds: duration,
        aspect_ratio: aspectRatio,
        fast_mode: fastMode,
      };
    } else if (intentKind === "product_media") {
      if (hasUploadingFiles) {
        setValidationError(t("errorMediaUploading"));
        return;
      }
      if (verifiedUploadIds.length === 0) {
        setValidationError(t("errorMediaRequired"));
        return;
      }
      payload = {
        intent_kind: "product_media",
        upload_ids: verifiedUploadIds,
        idea_text: mediaNote.trim() || null,
        target_duration_seconds: duration,
        aspect_ratio: aspectRatio,
        fast_mode: fastMode,
      };
    } else {
      const trimmed = ideaText.trim();
      if (!trimmed) {
        setValidationError(t("errorIdeaRequired"));
        document.getElementById("create-idea-text")?.focus();
        return;
      }
      payload = {
        intent_kind: "idea_text",
        idea_text: trimmed,
        target_duration_seconds: duration,
        aspect_ratio: aspectRatio,
        fast_mode: fastMode,
      };
    }

    const record = createPendingIntent(payload);
    setPendingRecovery(record);
    void executeIntent(record);
  };

  const handleInputKeyDown = (event: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      handleSubmit();
    }
  };

  const recentItems = (recentQuery.data?.items ?? []).filter((item) => !item.is_archived).slice(0, 4);
  const recentErrorStatus =
    recentQuery.error instanceof ApiProblem ? recentQuery.error.problem.status : null;
  const textInUrlLooksLikeProse =
    intentKind === "product_url" && productUrl.trim().length > 0 && !looksLikeUrl(productUrl);

  return (
    <div className="flex flex-col gap-xl" data-testid="create-page">
      <div className="flex flex-col gap-xs">
        <h1 className="m-0 text-page-title text-on-surface">{t("pageTitle")}</h1>
        <p className="m-0 text-body-sm text-on-surface-muted">{t("pageSubtitle")}</p>
      </div>

      {pendingRecovery && !isSubmitting ? (
        <div
          role="status"
          data-testid="intent-recovery-banner"
          className="flex flex-wrap items-center justify-between gap-md rounded-xl border border-chart-steel-tertiary bg-primary-soft px-lg py-md text-on-surface"
        >
          <div className="flex flex-col gap-xs">
            <strong className="text-section-title text-primary">{t("recoveryBannerTitle")}</strong>
            <span className="text-body-sm text-on-surface-body">{t("recoveryBannerBody")}</span>
          </div>
          <div className="flex flex-wrap items-center gap-sm">
            <PrimaryButton size="sm" onClick={() => void executeIntent(pendingRecovery)}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("recoveryRetryBtn")}</span>
            </PrimaryButton>
            <SecondaryButton
              size="sm"
              onClick={() => {
                clearPendingIntent();
                setPendingRecovery(null);
              }}
            >
              {t("recoveryDiscardBtn")}
            </SecondaryButton>
          </div>
        </div>
      ) : null}

      <Card className="flex flex-col gap-lg">
        <CardHeader className="mb-0 flex flex-wrap items-center justify-between gap-sm">
          <SegmentedControl<AllowedIntentKind>
            ariaLabel={t("modeGroupLabel")}
            value={
              intentKind === "reference_video" &&
              !(
                metadataQuery.data?.feature_flags?.reference_video_intent &&
                metadataQuery.data?.feature_flags?.viral_replication
              )
                ? "product_url"
                : intentKind
            }
            onChange={handleModeChange}
            options={[
              { value: "product_url", label: t("modeUrl") },
              { value: "product_media", label: t("modeMedia") },
              { value: "idea_text", label: t("modeIdea") },
              ...(metadataQuery.data?.feature_flags?.reference_video_intent &&
              metadataQuery.data?.feature_flags?.viral_replication
                ? [{ value: "reference_video" as AllowedIntentKind, label: t("modeReference") }]
                : []),
            ]}
          />
          {metadataQuery.data?.feature_flags?.batch_variants &&
          intentKind !== "reference_video" ? (
            <CustomCheckbox
              id="create-batch-mode-toggle"
              checked={batchMode}
              onChange={(checked) => {
                setBatchMode(checked);
                setQuotaError(null);
              }}
              label={t("batchToggleLabel")}
            />
          ) : null}
        </CardHeader>

        <CardContent className="flex flex-col gap-lg">
          {quotaError ? (
            <QuotaExceededAlert
              code={quotaError.code}
              retryAfterSeconds={quotaError.retryAfter}
            />
          ) : null}

          {intentKind === "reference_video" &&
          metadataQuery.data?.feature_flags?.reference_video_intent &&
          metadataQuery.data?.feature_flags?.viral_replication ? (
            <Suspense fallback={<SkeletonCard variant="list" />}>
              <CreateReferencePanel
                metadata={metadataQuery.data}
                targetDuration={duration}
                aspectRatio={aspectRatio}
              />
            </Suspense>
          ) : batchMode && metadataQuery.data?.feature_flags?.batch_variants ? (
            <Suspense fallback={<SkeletonCard variant="list" />}>
              <CreateBatchPanel targetDuration={duration} />
            </Suspense>
          ) : (
            <>
          {autoSwitchedNotice ? (
            <div
              role="status"
              aria-live="polite"
              className="flex flex-wrap items-center justify-between gap-sm rounded-md bg-primary-soft px-md py-sm text-label-sm text-primary"
            >
              <span>{autoSwitchedNotice}</span>
              <SecondaryButton
                size="sm"
                onClick={() => {
                  setIdeaText(productUrl);
                  setManualOverrideIdea(true);
                  setIntentKind("idea_text");
                  setAutoSwitchedNotice(null);
                }}
              >
                {t("urlSwitchBackIdea")}
              </SecondaryButton>
            </div>
          ) : null}

          {intentKind === "product_url" ? (
            <div className="flex flex-col gap-sm">
              <TextInput
                id="create-product-url"
                label={t("urlLabel")}
                placeholder={t("urlPlaceholder")}
                hint={t("urlHint")}
                error={validationError ?? undefined}
                value={productUrl}
                onChange={(event) => handleUrlChange(event.target.value)}
                onKeyDown={handleInputKeyDown}
                inputMode="url"
                autoComplete="off"
              />
              {textInUrlLooksLikeProse ? (
                <div className="flex flex-wrap items-center justify-between gap-sm rounded-md bg-surface-canvas px-md py-sm text-label-sm text-on-surface-body">
                  <span>{t("textInUrlHint")}</span>
                  <SecondaryButton
                    size="sm"
                    onClick={() => {
                      setIdeaText(productUrl);
                      setManualOverrideIdea(true);
                      setIntentKind("idea_text");
                      setValidationError(null);
                    }}
                  >
                    {t("switchToIdeaBtn")}
                  </SecondaryButton>
                </div>
              ) : null}
            </div>
          ) : null}

          {intentKind === "product_media" ? (
            <div className="flex flex-col gap-md">
              <div className="flex flex-col gap-xs">
                <span className="text-label text-on-surface-body">{t("mediaLabel")}</span>
                <p className="m-0 text-caption text-on-surface-muted">{t("mediaHint")}</p>
              </div>
              <MultiImageUploader
                items={uploads}
                onChange={setUploads}
                limits={uploadLimits}
                purpose="product_image"
              />
              {validationError ? (
                <p role="alert" className="m-0 text-label-sm text-risk">
                  {validationError}
                </p>
              ) : null}
              <Textarea
                id="create-media-note"
                label={t("mediaNoteLabel")}
                placeholder={t("mediaNotePlaceholder")}
                value={mediaNote}
                onChange={(event) => setMediaNote(event.target.value)}
                onKeyDown={handleInputKeyDown}
                rows={2}
              />
            </div>
          ) : null}

          {intentKind === "idea_text" ? (
            <Textarea
              id="create-idea-text"
              label={t("ideaLabel")}
              placeholder={t("ideaPlaceholder")}
              hint={t("ideaHint")}
              error={validationError ?? undefined}
              value={ideaText}
              onChange={(event) => handleIdeaChange(event.target.value)}
              onPaste={handleIdeaPaste}
              onKeyDown={handleInputKeyDown}
              rows={4}
            />
          ) : null}

          {submitError ? (
            <div
              role="alert"
              data-testid="create-submit-error"
              className="flex flex-col gap-sm rounded-lg border border-risk-line bg-risk-soft p-md text-risk"
            >
              <div className="flex items-start gap-sm">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div className="flex min-w-0 flex-1 flex-col gap-xs">
                  <strong className="text-section-title text-risk">
                    {submitError.kind === "link"
                      ? t(linkErrorTitleKey(submitError.category ?? "generic"))
                      : submitError.kind === "forbidden"
                        ? t("errorForbiddenTitle")
                        : t("errorSubmitFallback")}
                  </strong>
                  <p className="m-0 text-body-sm text-on-surface-body">
                    {submitError.kind === "link"
                      ? `${t(linkErrorBodyKey(submitError.category ?? "generic"))}${submitError.detail ? ` ${submitError.detail}` : ""}`
                      : submitError.kind === "forbidden"
                        ? t("errorForbiddenBody")
                        : (submitError.detail ?? t("errorSubmitFallback"))}
                  </p>
                </div>
              </div>
              {submitError.kind === "link" ? (
                <div className="flex flex-wrap items-center gap-sm">
                  <SecondaryButton
                    size="sm"
                    onClick={() => {
                      setIntentKind("product_media");
                      setSubmitError(null);
                    }}
                  >
                    {t("errorSwitchToMedia")}
                  </SecondaryButton>
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-md border-t border-border pt-lg">
            <div className="flex flex-wrap items-center gap-lg">
              <div className="flex items-center gap-sm">
                <span className="text-label-sm text-on-surface-body">{t("paramsDurationLabel")}</span>
                <SegmentedControl
                  ariaLabel={t("paramsDurationLabel")}
                  value={String(duration)}
                  onChange={(next) => setDuration(Number(next) === 30 ? 30 : 15)}
                  options={durationOptions}
                />
              </div>

              <div className="flex items-center gap-sm">
                <label htmlFor="create-aspect-select" className="text-label-sm text-on-surface-body">
                  {t("paramsAspectLabel")}
                </label>
                <CustomSelect
                  id="create-aspect-select"
                  testId="create-aspect-select"
                  ariaLabel={t("paramsAspectLabel")}
                  value={aspectRatio}
                  onChange={(next) => {
                    if (next === "9:16" || next === "16:9" || next === "1:1") {
                      setAspectRatio(next);
                    }
                  }}
                  options={aspectOptions}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-xs">
              <CustomCheckbox
                id="create-fast-mode"
                checked={fastMode}
                onChange={setFastMode}
                label={t("fastModeLabel")}
              />
              <GlassTooltip content={t("fastModeTooltipBody")}>
                <button
                  type="button"
                  aria-label={t("fastModeTooltipLabel")}
                  className="inline-flex h-6 w-6 items-center justify-center rounded-full border-0 bg-transparent text-on-surface-body cursor-pointer hover:bg-surface-soft hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
                >
                  <Info className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </GlassTooltip>
              <span className="w-full text-caption text-on-surface-muted sm:w-auto">
                {t("fastModeHint")}
              </span>
            </div>
          </div>

          {estimateQuery.isLoading ? (
            <SurfaceWell role="status" className="flex flex-wrap items-center justify-between gap-md">
              <span className="text-label-sm text-on-surface-body">{t("creditEstimateLoading")}</span>
              <PrimaryButton disabled>{t("submitButton")}</PrimaryButton>
            </SurfaceWell>
          ) : estimateQuery.isError || !estimate ? (
            <div
              role="alert"
              data-testid="estimate-error-banner"
              className="flex flex-wrap items-center justify-between gap-md rounded-lg border border-risk-line bg-risk-soft px-lg py-md"
            >
              <div className="flex min-w-0 flex-1 flex-col gap-xs">
                <strong className="text-label text-risk">{t("creditEstimateErrorTitle")}</strong>
                <span className="text-caption text-on-surface-body">
                  {estimateQuery.error instanceof ApiProblem
                    ? estimateQuery.error.problem.detail
                    : t("creditEstimateErrorFallback")}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-sm">
                <SecondaryButton size="sm" onClick={() => void estimateQuery.refetch()}>
                  {t("creditEstimateRetry")}
                </SecondaryButton>
                <PrimaryButton disabled>{t("submitButton")}</PrimaryButton>
              </div>
            </div>
          ) : (
            <div className="flex flex-col gap-sm">
              <CreditEstimateBar
                estimatedCredits={estimate.estimated_credits}
                provisional={estimate.provisional}
                availableCredits={availableCredits}
                unitNote={locale === "zh-CN" ? balanceQuery.data?.unit_note : undefined}
                insufficient={isInsufficient}
                actionSlot={
                  <PrimaryButton
                    data-testid="create-submit-btn"
                    loading={isSubmitting}
                    disabled={submitDisabled}
                    onClick={handleSubmit}
                  >
                    <span>{isSubmitting ? t("submittingButton") : t("submitButton")}</span>
                    {!isSubmitting ? <ArrowRight className="h-4 w-4" aria-hidden="true" /> : null}
                  </PrimaryButton>
                }
              />

              <div className="flex flex-wrap items-center justify-between gap-sm px-xs text-caption text-on-surface-muted">
                <div className="flex flex-wrap items-center gap-md tabular-nums">
                  {estimate.breakdown.length > 0 ? (
                    <>
                      <span className="font-semibold text-on-surface-body">
                        {t("creditBreakdownLabel")}
                      </span>
                      {estimate.breakdown.map((item) => (
                        <span key={item.item_key}>
                          {localizeEstimateBreakdownLabel(item, locale)}:{" "}
                          {t("creditUnitTemplate", {
                            value: formatCredits(item.credits),
                            creditWord: formatCreditsUnit(locale, item.credits),
                          })}
                        </span>
                      ))}
                    </>
                  ) : null}
                </div>
                {estimate.provisional ? <span>{t("creditProvisionalNote")}</span> : null}
              </div>

              {isInsufficient ? (
                <div
                  role="alert"
                  data-testid="insufficient-balance-banner"
                  className="flex flex-wrap items-center justify-between gap-sm rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
                >
                  <span>
                    {t("creditInsufficientTitle", { shortfall: formatCredits(shortfall) })}
                  </span>
                  <div className="flex flex-wrap items-center gap-sm">
                    <Link
                      to="/billing"
                      className="text-label-sm font-semibold text-primary no-underline hover:underline"
                    >
                      {t("creditGoBilling")}
                    </Link>
                    {balanceQuery.data?.manage_url ? (
                      <a
                        href={balanceQuery.data.manage_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-label-sm font-semibold text-primary no-underline hover:underline"
                      >
                        {t("creditManageLink")}
                      </a>
                    ) : null}
                  </div>
                </div>
              ) : null}
            </div>
          )}
            </>
          )}
        </CardContent>
      </Card>

      <section aria-labelledby="recent-projects-heading" className="flex flex-col gap-md">
        <div className="flex flex-wrap items-center justify-between gap-sm">
          <CardTitle as="h2" id="recent-projects-heading">
            {t("recentTitle")}
          </CardTitle>
          <Link
            to="/projects"
            className="inline-flex items-center gap-xs text-label-sm font-semibold text-primary no-underline hover:underline"
          >
            <span>{t("recentViewAll")}</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>

        {recentQuery.isLoading ? (
          <div className="grid grid-cols-1 gap-card-gap sm:grid-cols-2 xl:grid-cols-4">
            <SkeletonCard variant="list" />
            <SkeletonCard variant="list" />
            <SkeletonCard variant="list" />
            <SkeletonCard variant="list" />
          </div>
        ) : recentQuery.isError ? (
          <SurfaceWell role="alert" className="flex flex-wrap items-center justify-between gap-sm">
            <span className="text-body-sm text-risk">
              {recentErrorStatus === 403 ? t("recentForbidden") : t("recentError")}
            </span>
            {recentErrorStatus !== 403 ? (
              <SecondaryButton size="sm" onClick={() => void recentQuery.refetch()}>
                {t("recentRetry")}
              </SecondaryButton>
            ) : null}
          </SurfaceWell>
        ) : recentItems.length === 0 ? (
          <SurfaceWell className="flex items-center gap-sm text-body-sm text-on-surface-body">
            <Film className="h-4 w-4 shrink-0 text-on-surface-body" aria-hidden="true" />
            <span>{t("recentEmpty")}</span>
          </SurfaceWell>
        ) : (
          <div className="grid grid-cols-1 gap-card-gap sm:grid-cols-2 xl:grid-cols-4">
            {recentItems.map((proj) => (
              <RecentProjectCard key={proj.id} project={proj} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export default CreatePage;
