import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, Film } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiProblem, probeAuthorizedResource } from "../../api/http";
import { NeutralBadge } from "../../components/ui/Badge";
import { PrimaryButton } from "../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/Card";
import { CustomCheckbox } from "../../components/ui/CustomCheckbox";
import { DataTable, type DataTableColumn } from "../../components/ui/DataTable";
import { EmptyStateBlock } from "../../components/ui/EmptyStateBlock";
import { SkeletonCard } from "../../components/ui/SkeletonCard";
import { StatusBadge } from "../../components/ui/StatusBadge";
import { SurfaceWell } from "../../components/ui/SurfaceWell";
import { useI18n } from "../../i18n/useI18n";
import { generateClientId } from "../operationRecovery";
import { QuotaExceededAlert } from "../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../shared/quotaErrors";
import { replicateApi } from "./api";
import { ContractFreezeCard } from "./components/ContractFreezeCard";
import { ReplicateGate } from "./components/ReplicateGate";
import { StoryboardReviewCard } from "./components/StoryboardReviewCard";
import { VIRAL_REPLICATION_RIGHTS_POLICY_VERSION } from "./constants";
import {
  getReplicateMessages,
  localizeComponent,
  localizeDimension,
  localizeMechanism,
  localizeReplicateError,
} from "./messages";
import { resolveReplicationStatus } from "./statusMap";

interface TimelineRow {
  key: string;
  range: string;
  dimension: string;
  observed: boolean;
}

function ReplicateDetailContent() {
  const { jobId = "" } = useParams();
  const { locale, t } = useI18n();
  const m = getReplicateMessages(locale);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const numFmt = new Intl.NumberFormat(locale);
  const listSep = t("common.listSeparator");

  const [rightsChecked, setRightsChecked] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionErrorCode, setActionErrorCode] = useState<string | null>(null);
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number | undefined>(undefined);
  const [previewRestricted, setPreviewRestricted] = useState(false);

  const decomposeKeyRef = useRef<string | null>(null);
  const adaptKeyRef = useRef<string | null>(null);
  const createProjectKeyRef = useRef<string | null>(null);

  const detailQuery = useQuery({
    queryKey: ["studio", "replication", jobId],
    queryFn: ({ signal }) => replicateApi.get(jobId, { signal }),
    enabled: Boolean(jobId),
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return s === "decomposing" || s === "adapting" ? 2500 : false;
    },
    retry: false,
  });

  const job = detailQuery.data;

  // Attempt inline preview probe only when not purged; gracefully degrade on 403.
  useEffect(() => {
    if (!job || job.reference_purged) return;
    let active = true;
    void probeAuthorizedResource(
      `/api/v1/uploads/${encodeURIComponent(job.reference_upload_id)}/file`,
    )
      .then(() => {
        if (active) setPreviewRestricted(false);
      })
      .catch(() => {
        if (active) setPreviewRestricted(true);
      });
    return () => {
      active = false;
    };
  }, [job]);

  const invalidateJob = () => {
    void queryClient.invalidateQueries({ queryKey: ["studio", "replication", jobId] });
  };

  const handleActionError = (err: unknown) => {
    if (err instanceof ApiProblem) {
      setActionErrorCode(err.problem.code);
      setRetryAfterSeconds(err.problem.retry_after_seconds);
    } else {
      setActionErrorCode("GENERIC");
    }
  };

  const handleDecompose = async () => {
    if (!job || job.reference_purged || actionBusy) return;
    if (!job.has_rights_declaration && !rightsChecked) {
      setActionErrorCode("REFERENCE_RIGHTS_REQUIRED");
      return;
    }
    setActionBusy(true);
    setActionErrorCode(null);
    const key = decomposeKeyRef.current ?? generateClientId();
    decomposeKeyRef.current = key;
    try {
      await replicateApi.decompose(
        job.job_id,
        job.has_rights_declaration
          ? {}
          : {
              rights_declaration: {
                accepted: true,
                policy_version: VIRAL_REPLICATION_RIGHTS_POLICY_VERSION,
                scope: "analysis_only",
              },
            },
        { idempotencyKey: key },
      );
      decomposeKeyRef.current = null;
      invalidateJob();
    } catch (err) {
      handleActionError(err);
    } finally {
      setActionBusy(false);
    }
  };

  const handleAdapt = async () => {
    if (!job || actionBusy) return;
    setActionBusy(true);
    setActionErrorCode(null);
    const key = adaptKeyRef.current ?? generateClientId();
    adaptKeyRef.current = key;
    try {
      await replicateApi.adapt(job.job_id, { idempotencyKey: key });
      adaptKeyRef.current = null;
      invalidateJob();
    } catch (err) {
      handleActionError(err);
    } finally {
      setActionBusy(false);
    }
  };

  const handleCreateProject = async () => {
    if (!job || actionBusy) return;
    setActionBusy(true);
    setActionErrorCode(null);
    const key = createProjectKeyRef.current ?? generateClientId();
    createProjectKeyRef.current = key;
    try {
      const created = await replicateApi.createProject(job.job_id, {}, { idempotencyKey: key });
      createProjectKeyRef.current = null;
      navigate(`/projects/${encodeURIComponent(created.video_project_id)}`);
    } catch (err) {
      handleActionError(err);
    } finally {
      setActionBusy(false);
    }
  };

  if (detailQuery.isLoading) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label={m.loadingLabel}
        className="flex flex-col gap-md"
      >
        <SkeletonCard variant="list" />
        <SkeletonCard variant="list" />
      </div>
    );
  }

  if (detailQuery.isError || !job) {
    const status = detailQuery.error instanceof ApiProblem ? detailQuery.error.problem.status : null;
    return (
      <Card>
        <EmptyStateBlock
          icon={Film}
          title={status === 403 ? m.forbiddenTitle : m.errorTitle}
          description={status === 403 ? m.forbiddenBody : m.errorFallback}
          actionLabel={m.retryBtn}
          onAction={() => void detailQuery.refetch()}
        />
      </Card>
    );
  }

  const st = resolveReplicationStatus(job.status, m);
  const decomp = job.decomposition_summary as Record<string, unknown> | null | undefined;
  const rawSegments = Array.isArray(decomp?.timeline_segments)
    ? (decomp.timeline_segments as Array<Record<string, unknown>>)
    : [];
  const transcriptAvail = typeof decomp?.transcript_availability === "string"
    ? decomp.transcript_availability
    : null;
  const cutDegraded = Boolean(decomp?.cut_degraded);
  const cutCount = typeof decomp?.cut_count === "number" ? decomp.cut_count : null;
  const decompUnknowns = Array.isArray(decomp?.unknowns)
    ? (decomp.unknowns as unknown[]).filter((x): x is string => typeof x === "string")
    : [];

  const timelineRows: TimelineRow[] = rawSegments.map((seg, idx) => {
    const avail = typeof seg.availability === "string" ? seg.availability : "observed";
    const s = typeof seg.start_seconds === "number" ? seg.start_seconds.toFixed(1) : "0.0";
    const e = typeof seg.end_seconds === "number" ? seg.end_seconds.toFixed(1) : "0.0";
    return {
      key: `${idx}-${s}-${e}`,
      range: `${s}s - ${e}s`,
      dimension: localizeDimension(
        typeof seg.dimension === "string" ? seg.dimension : null,
        m,
      ),
      observed: avail === "observed",
    };
  });

  const timelineColumns: DataTableColumn<TimelineRow>[] = [
    { key: "range", header: m.timelineColRange, render: (row) => row.range },
    { key: "dimension", header: m.timelineColDimension, render: (row) => row.dimension },
    {
      key: "availability",
      header: m.timelineColAvailability,
      render: (row) => (
        <StatusBadge variant={row.observed ? "success" : "neutral"}>
          {row.observed ? m.timelineObserved : m.unknownLabel}
        </StatusBadge>
      ),
    },
  ];

  const pattern = job.pattern_hypothesis as Record<string, unknown> | null | undefined;
  const keepItems = Array.isArray(pattern?.invariant_elements)
    ? (pattern.invariant_elements as string[])
    : [];
  const replaceItems = Array.isArray(pattern?.replaceable_elements)
    ? (pattern.replaceable_elements as string[])
    : [];
  const prohibitItems = Array.isArray(pattern?.prohibited_elements)
    ? (pattern.prohibited_elements as string[])
    : [];

  const factSummary = job.fact_mapping_summary as Record<string, unknown> | null | undefined;
  const unsupportedClaims = Array.isArray(factSummary?.unsupported_claims)
    ? (factSummary.unsupported_claims as string[])
    : [];
  const boundCount = typeof factSummary?.bound_count === "number" ? factSummary.bound_count : 0;
  const excludedCount = typeof factSummary?.excluded_count === "number" ? factSummary.excluded_count : 0;

  const originality = job.originality_report as Record<string, unknown> | null | undefined;
  const originalityPassed = originality?.passed === true;
  const originalityFailed = originality?.passed === false || job.error_code === "ORIGINALITY_COPY_DETECTED";

  const canDecompose = (job.status === "draft" || job.status === "failed") && !job.reference_purged;
  const canFreeze = job.status === "decomposed" || job.status === "contract_frozen" || job.status === "adapted";
  const canAdapt = job.status === "contract_frozen";

  return (
    <div className="flex flex-col gap-lg" data-testid="replicate-detail-page">
      <div className="flex flex-wrap items-center justify-between gap-md">
        <div className="flex flex-wrap items-center gap-sm">
          <Link
            to="/replications"
            className="inline-flex items-center gap-xs text-label-sm font-medium text-primary no-underline hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{m.backToList}</span>
          </Link>
          <h1 className="m-0 text-page-title text-on-surface">{m.detailTitle}</h1>
          <StatusBadge variant={st.variant} data-testid="vr-job-status-badge">
            {st.label}
          </StatusBadge>
          {job.provisional ? <StatusBadge variant="provisional">{m.provisionalBadge}</StatusBadge> : null}
        </div>
      </div>

      {actionErrorCode && isQuotaErrorCode(actionErrorCode) ? (
        <QuotaExceededAlert code={actionErrorCode} retryAfterSeconds={retryAfterSeconds} />
      ) : actionErrorCode ? (
        <div
          role="alert"
          data-testid="vr-action-error"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
          <span>{localizeReplicateError(actionErrorCode, m)}</span>
        </div>
      ) : null}

      {job.error_code && job.status === "failed" ? (
        <div
          role="alert"
          data-testid="vr-job-error-banner"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
          <span>{localizeReplicateError(job.error_code, m)}</span>
        </div>
      ) : null}

      {job.reference_purged ? (
        <div
          role="alert"
          data-testid="vr-purged-banner"
          className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <strong className="text-label font-semibold text-risk">{m.purgedBannerTitle}</strong>
          <span className="text-on-surface-body">{m.purgedBannerBody}</span>
        </div>
      ) : previewRestricted ? (
        <div
          role="status"
          data-testid="vr-preview-restricted-banner"
          className="flex flex-col gap-xs rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
        >
          <strong className="text-label font-semibold text-primary">
            {m.previewUnavailableTitle}
          </strong>
          <span className="text-on-surface-body">{m.previewUnavailableBody}</span>
        </div>
      ) : null}

      {job.status === "reconciling" ? (
        <div
          role="status"
          className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <strong className="text-label font-semibold text-risk">{m.reconcilingBannerTitle}</strong>
          <span className="text-on-surface-body">{m.reconcilingBannerBody}</span>
        </div>
      ) : null}

      {/* Summary & Decompose */}
      <Card>
        <CardHeader>
          <CardTitle>{m.summaryHeading}</CardTitle>
          {canDecompose ? (
            <div className="flex flex-col items-end gap-xs">
              <PrimaryButton
                size="sm"
                loading={actionBusy}
                disabled={actionBusy || job.reference_purged || (!job.has_rights_declaration && !rightsChecked)}
                aria-describedby={!job.has_rights_declaration && !rightsChecked ? "vr-decompose-rights-hint" : undefined}
                onClick={() => void handleDecompose()}
                data-testid="vr-decompose-btn"
              >
                <span>{m.decomposeBtn}</span>
              </PrimaryButton>
              {!job.has_rights_declaration && !rightsChecked ? (
                <span id="vr-decompose-rights-hint" className="text-caption text-on-surface-muted">
                  {m.decomposeDisabledRights}
                </span>
              ) : null}
            </div>
          ) : job.reference_purged && job.status === "draft" ? (
            <span className="text-caption text-on-surface-muted">{m.decomposeDisabledPurged}</span>
          ) : null}
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          <div className="grid grid-cols-2 gap-md md:grid-cols-4">
            <SurfaceWell>
              <span className="text-caption text-on-surface-muted">{m.durationLabel}</span>
              <span className="text-label font-semibold text-on-surface">
                {`${job.target_duration_seconds} ${m.secondsUnit}`}
              </span>
            </SurfaceWell>
            <SurfaceWell>
              <span className="text-caption text-on-surface-muted">{m.aspectRatioLabel}</span>
              <span className="text-label font-semibold text-on-surface">{job.aspect_ratio}</span>
            </SurfaceWell>
            <SurfaceWell>
              <span className="text-caption text-on-surface-muted">{m.creditsDecomposeLabel}</span>
              <span className="text-label font-semibold text-on-surface">
                {job.decompose_credits != null
                  ? `${numFmt.format(job.decompose_credits)} ${m.creditsUnit}`
                  : m.unknownLabel}
              </span>
            </SurfaceWell>
            <SurfaceWell>
              <span className="text-caption text-on-surface-muted">{m.creditsAdaptLabel}</span>
              <span className="text-label font-semibold text-on-surface">
                {job.adapt_credits != null
                  ? `${numFmt.format(job.adapt_credits)} ${m.creditsUnit}`
                  : m.unknownLabel}
              </span>
            </SurfaceWell>
          </div>

          {!job.has_rights_declaration && !job.reference_purged ? (
            <SurfaceWell className="flex flex-col gap-sm">
              <strong className="text-label font-semibold text-on-surface">
                {m.createRightsTitle}
              </strong>
              <p className="m-0 text-body-sm text-on-surface-body">{m.createRightsText}</p>
              <CustomCheckbox
                id="vr-detail-rights-checkbox"
                checked={rightsChecked}
                onChange={setRightsChecked}
                label={m.createRightsCheckboxLabel}
              />
            </SurfaceWell>
          ) : null}

          <p className="m-0 text-caption text-on-surface-muted">{m.createRetentionNotice}</p>
        </CardContent>
      </Card>

      {/* Decomposition Timeline */}
      <Card data-testid="vr-decomposition-card">
        <CardHeader>
          <CardTitle>{m.decompositionHeading}</CardTitle>
          <div className="flex flex-wrap items-center gap-xs">
            {cutCount != null ? (
              <NeutralBadge>{`${m.cutCountLabel}: ${numFmt.format(cutCount)}`}</NeutralBadge>
            ) : null}
            {cutDegraded ? <StatusBadge variant="risk">{m.cutDegradedBadge}</StatusBadge> : null}
            <NeutralBadge data-testid="vr-transcript-availability">
              {`${m.transcriptLabel}: ${transcriptAvail === "observed" ? m.transcriptObserved : m.unknownLabel}`}
            </NeutralBadge>
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-md">
          {timelineRows.length === 0 ? (
            <p className="m-0 text-body-sm text-on-surface-body">{m.timelineEmpty}</p>
          ) : (
            <DataTable
              columns={timelineColumns}
              rows={timelineRows}
              getRowKey={(r) => r.key}
              caption={m.timelineCaption}
            />
          )}
          {decompUnknowns.length > 0 ? (
            <SurfaceWell>
              <strong className="text-label font-semibold text-on-surface">
                {m.unknownsHeading}
              </strong>
              <span className="text-body-sm text-on-surface-body">
                {decompUnknowns.join(listSep)}
              </span>
            </SurfaceWell>
          ) : null}
        </CardContent>
      </Card>

      {/* Pattern hypothesis 3 columns */}
      {pattern ? (
        <Card data-testid="vr-pattern-card">
          <CardHeader>
            <CardTitle>{m.patternHeading}</CardTitle>
            {job.primary_mechanism ? (
              <NeutralBadge>{localizeMechanism(job.primary_mechanism, m)}</NeutralBadge>
            ) : null}
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-md md:grid-cols-3">
            <div className="flex flex-col gap-xs rounded-lg border border-border bg-surface p-md">
              <strong className="text-section-title text-on-surface">{m.patternKeepTitle}</strong>
              {keepItems.length > 0 ? (
                <ul className="m-0 flex flex-col gap-xs pl-lg text-body-sm text-on-surface-body">
                  {keepItems.map((it) => (
                    <li key={it}>{it}</li>
                  ))}
                </ul>
              ) : (
                <span className="text-body-sm text-on-surface-muted">{m.patternEmpty}</span>
              )}
            </div>

            <div className="flex flex-col gap-xs rounded-lg border border-border bg-surface p-md">
              <strong className="text-section-title text-on-surface">{m.patternReplaceTitle}</strong>
              {replaceItems.length > 0 ? (
                <ul className="m-0 flex flex-col gap-xs pl-lg text-body-sm text-on-surface-body">
                  {replaceItems.map((it) => (
                    <li key={it}>{it}</li>
                  ))}
                </ul>
              ) : (
                <span className="text-body-sm text-on-surface-muted">{m.patternEmpty}</span>
              )}
            </div>

            <div className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft p-md">
              <strong className="text-section-title text-risk">{m.patternProhibitTitle}</strong>
              {prohibitItems.length > 0 ? (
                <ul className="m-0 flex flex-col gap-xs pl-lg text-body-sm text-risk">
                  {prohibitItems.map((it) => (
                    <li key={it}>{it}</li>
                  ))}
                </ul>
              ) : (
                <span className="text-body-sm text-risk">{m.patternEmpty}</span>
              )}
            </div>
          </CardContent>
        </Card>
      ) : null}

      {/* Fact mapping & unsupported claims */}
      {factSummary ? (
        <Card data-testid="vr-fact-mapping-card">
          <CardHeader>
            <CardTitle>{m.mappingHeading}</CardTitle>
            <Link
              to={job.product_id ? `/products/${encodeURIComponent(job.product_id)}` : "/products"}
              className="text-label-sm font-medium text-primary hover:underline"
              data-testid="vr-go-add-facts-link"
            >
              {m.goAddFactsLink}
            </Link>
          </CardHeader>
          <CardContent className="flex flex-col gap-md">
            <div className="flex flex-wrap items-center gap-sm">
              <StatusBadge variant="success">
                {`${m.mappingBoundLabel}: ${numFmt.format(boundCount)}`}
              </StatusBadge>
              <NeutralBadge>
                {`${m.mappingExcludedLabel}: ${numFmt.format(excludedCount)}`}
              </NeutralBadge>
              <StatusBadge variant={unsupportedClaims.length > 0 ? "risk" : "neutral"}>
                {`${m.mappingUnsupportedLabel}: ${numFmt.format(unsupportedClaims.length)}`}
              </StatusBadge>
            </div>

            {unsupportedClaims.length > 0 ? (
              <div
                role="alert"
                data-testid="vr-unsupported-claims-list"
                className="flex flex-col gap-xs rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
              >
                {unsupportedClaims.map((claim, idx) => (
                  <div key={`${idx}-${claim}`}>
                    <strong>{`${m.unsupportedPrefix}: `}</strong>
                    <span>{claim}</span>
                  </div>
                ))}
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {/* Contract freeze */}
      {canFreeze ? (
        <ContractFreezeCard
          jobId={job.job_id}
          initialProductId={job.product_id ?? null}
          initialMechanism={job.primary_mechanism ?? null}
          isFrozen={job.status !== "decomposed"}
          m={m}
          onFrozen={invalidateJob}
          onError={(code, retry) => {
            setActionErrorCode(code);
            setRetryAfterSeconds(retry);
          }}
        />
      ) : null}

      {/* Adapt & Originality */}
      {(canAdapt || job.status === "adapting" || job.status === "adapted" || originalityFailed) ? (
        <Card data-testid="vr-adapt-card">
          <CardHeader>
            <CardTitle>{m.adaptHeading}</CardTitle>
            {canAdapt ? (
              <PrimaryButton
                size="sm"
                loading={actionBusy}
                disabled={actionBusy}
                onClick={() => void handleAdapt()}
                data-testid="vr-adapt-btn"
              >
                <span>{m.adaptBtn}</span>
              </PrimaryButton>
            ) : null}
          </CardHeader>
          <CardContent className="flex flex-col gap-sm">
            <span className="text-body-sm text-on-surface-body">{m.adaptHint}</span>
            {job.selected_component ? (
              <NeutralBadge>
                {`${m.componentLabel}: ${localizeComponent(job.selected_component, m)}`}
              </NeutralBadge>
            ) : null}
            {originality ? (
              <div
                role={originalityPassed ? "status" : "alert"}
                data-testid="vr-originality-report"
                className={
                  originalityPassed
                    ? "rounded-lg border border-chart-steel-tertiary bg-primary-soft px-md py-sm text-body-sm text-primary"
                    : "rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
                }
              >
                <strong>{`${m.originalityHeading}: `}</strong>
                <span>{originalityPassed ? m.originalityPassed : m.originalityBlocked}</span>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {/* Inline storyboard review & create project (Q6) */}
      {job.storyboard_version_id ? (
        <StoryboardReviewCard
          storyboardId={job.storyboard_version_id}
          m={m}
          onApprovalChanged={invalidateJob}
          onCreateProject={() => void handleCreateProject()}
          creatingProject={actionBusy}
          hasProject={Boolean(job.video_project_id)}
          onOpenProject={() => {
            if (job.video_project_id) {
              navigate(`/projects/${encodeURIComponent(job.video_project_id)}`);
            }
          }}
          onError={(code, retry) => {
            setActionErrorCode(code);
            setRetryAfterSeconds(retry);
          }}
        />
      ) : null}
    </div>
  );
}

export function ReplicateDetailPage() {
  return (
    <ReplicateGate>
      <ReplicateDetailContent />
    </ReplicateGate>
  );
}

export default ReplicateDetailPage;
