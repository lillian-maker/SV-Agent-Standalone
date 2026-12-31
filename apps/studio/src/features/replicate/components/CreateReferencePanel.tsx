import { AlertCircle, Video, X } from "lucide-react";
import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiProblem } from "../../../api/http";
import type { StudioMetadataOutput } from "../../../api/types";
import { PrimaryButton, SecondaryButton } from "../../../components/ui/Button";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { ProgressBar } from "../../../components/ui/ProgressBar";
import { SegmentedControl } from "../../../components/ui/SegmentedControl";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { UploadDropzone } from "../../../components/ui/UploadDropzone";
import { useI18n } from "../../../i18n/useI18n";
import { generateClientId } from "../../operationRecovery";
import { QuotaExceededAlert } from "../../shared/QuotaExceededAlert";
import { isQuotaErrorCode } from "../../shared/quotaErrors";
import {
  replicateApi,
  resolveVideoUploadLimits,
  uploadReferenceVideo,
} from "../api";
import { VIRAL_REPLICATION_RIGHTS_POLICY_VERSION } from "../constants";
import { getReplicateMessages, localizeReplicateError } from "../messages";

export interface CreateReferencePanelProps {
  metadata?: StudioMetadataOutput | null;
  targetDuration: 15 | 30;
  aspectRatio: "9:16" | "16:9" | "1:1";
}

export function CreateReferencePanel({
  metadata,
  targetDuration,
  aspectRatio,
}: CreateReferencePanelProps) {
  const { locale } = useI18n();
  const m = getReplicateMessages(locale);
  const navigate = useNavigate();

  const [language, setLanguage] = useState<"zh-CN" | "en">(locale === "en-US" ? "en" : "zh-CN");
  const [rightsAccepted, setRightsAccepted] = useState(false);
  const [uploadState, setUploadState] = useState<"idle" | "uploading" | "done" | "error">("idle");
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [uploadedName, setUploadedName] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number | undefined>(undefined);
  const [submitting, setSubmitting] = useState(false);

  const uploadAbortRef = useRef<AbortController | null>(null);
  const createKeyRef = useRef<string | null>(null);
  const decomposeKeyRef = useRef<string | null>(null);

  const limits = resolveVideoUploadLimits(metadata);
  const maxMb = Math.max(1, Math.round(limits.videoMaxBytes / (1024 * 1024)));

  const handleFilesSelected = (files: File[]) => {
    const file = files[0];
    if (!file) return;
    uploadAbortRef.current?.abort();
    const controller = new AbortController();
    uploadAbortRef.current = controller;

    setErrorCode(null);
    setRetryAfterSeconds(undefined);
    setUploadId(null);
    setUploadedName(file.name);
    setUploadState("uploading");
    setUploadProgress(0);
    createKeyRef.current = null;
    decomposeKeyRef.current = null;

    void uploadReferenceVideo({
      file,
      limits,
      onProgress: (pct) => setUploadProgress(pct),
      signal: controller.signal,
    })
      .then((res) => {
        setUploadId(res.uploadId);
        setUploadState("done");
        setUploadProgress(100);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setUploadState("error");
        setUploadId(null);
        setErrorCode(err instanceof ApiProblem ? err.problem.code : "UPLOAD_FAILED");
      });
  };

  const handleRemoveFile = () => {
    uploadAbortRef.current?.abort();
    setUploadId(null);
    setUploadedName(null);
    setUploadState("idle");
    setUploadProgress(0);
    setErrorCode(null);
    createKeyRef.current = null;
    decomposeKeyRef.current = null;
  };

  const handleSubmit = async () => {
    if (!uploadId || !rightsAccepted || submitting) return;
    setSubmitting(true);
    setErrorCode(null);
    setRetryAfterSeconds(undefined);

    const createKey = createKeyRef.current ?? generateClientId();
    createKeyRef.current = createKey;
    const decomposeKey = decomposeKeyRef.current ?? generateClientId();
    decomposeKeyRef.current = decomposeKey;

    try {
      const created = await replicateApi.create(
        {
          reference_upload_id: uploadId,
          target_duration_seconds: targetDuration,
          aspect_ratio: aspectRatio,
          language,
          rights_declaration: {
            accepted: true,
            policy_version: VIRAL_REPLICATION_RIGHTS_POLICY_VERSION,
            scope: "analysis_only",
          },
        },
        { idempotencyKey: createKey },
      );

      await replicateApi.decompose(
        created.job_id,
        {
          rights_declaration: {
            accepted: true,
            policy_version: VIRAL_REPLICATION_RIGHTS_POLICY_VERSION,
            scope: "analysis_only",
          },
        },
        { idempotencyKey: decomposeKey },
      );

      createKeyRef.current = null;
      decomposeKeyRef.current = null;
      navigate(`/replications/${encodeURIComponent(created.job_id)}`);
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

  const canSubmit = Boolean(uploadId) && rightsAccepted && !submitting && uploadState === "done";
  const disabledReasonId = !canSubmit ? "vr-submit-disabled-reason" : undefined;
  const disabledReason = !rightsAccepted
    ? m.createRightsRequiredHint
    : !uploadId
      ? m.createUploadRequiredHint
      : null;

  return (
    <div className="flex flex-col gap-md" data-testid="create-reference-panel">
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <span className="text-label font-medium text-on-surface">{m.createPanelTitle}</span>
        <SegmentedControl<"zh-CN" | "en">
          ariaLabel={m.createLanguageLabel}
          value={language}
          onChange={setLanguage}
          options={[
            { value: "zh-CN", label: m.createLanguageZh },
            { value: "en", label: m.createLanguageEn },
          ]}
        />
      </div>

      {uploadState === "idle" || uploadState === "error" ? (
        <UploadDropzone
          acceptedFormatsLabel={m.createDropzoneHint}
          maxSizeBytes={limits.videoMaxBytes}
          maxSizeLabel={`${maxMb} MB`}
          accept={limits.videoMimeTypes.join(",")}
          state={uploadState === "error" ? "error" : "idle"}
          errorMessage={
            uploadState === "error" && errorCode && !isQuotaErrorCode(errorCode)
              ? localizeReplicateError(errorCode, m)
              : undefined
          }
          onFileSelect={(file) => handleFilesSelected([file])}
        />
      ) : (
        <SurfaceWell className="flex flex-col gap-sm">
          <div className="flex flex-wrap items-center justify-between gap-sm">
            <div className="flex min-w-0 items-center gap-sm">
              <Video className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              <span className="truncate text-label font-medium text-on-surface">
                {uploadedName}
              </span>
              {uploadState === "done" ? (
                <StatusBadge variant="success">{m.createUploadedReady}</StatusBadge>
              ) : (
                <StatusBadge variant="provisional">{m.createUploadingLabel}</StatusBadge>
              )}
            </div>
            <SecondaryButton
              size="sm"
              onClick={handleRemoveFile}
              aria-label={m.createRemoveFileBtn}
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{m.createRemoveFileBtn}</span>
            </SecondaryButton>
          </div>
          {uploadState === "uploading" ? (
            <ProgressBar value={uploadProgress} label={m.createUploadingLabel} />
          ) : null}
        </SurfaceWell>
      )}

      <SurfaceWell className="flex flex-col gap-sm">
        <strong className="text-section-title text-on-surface">{m.createRightsTitle}</strong>
        <p className="m-0 text-body-sm text-on-surface-body">{m.createRightsText}</p>
        <p className="m-0 text-caption text-on-surface-muted">{m.createRetentionNotice}</p>
        <CustomCheckbox
          id="vr-rights-declaration-checkbox"
          checked={rightsAccepted}
          onChange={setRightsAccepted}
          label={m.createRightsCheckboxLabel}
        />
      </SurfaceWell>

      {errorCode && isQuotaErrorCode(errorCode) ? (
        <QuotaExceededAlert code={errorCode} retryAfterSeconds={retryAfterSeconds} />
      ) : errorCode && uploadState !== "error" ? (
        <div
          role="alert"
          data-testid="vr-create-error"
          className="flex items-start gap-sm rounded-lg border border-risk-line bg-risk-soft px-md py-sm text-body-sm text-risk"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-risk" aria-hidden="true" />
          <span>{localizeReplicateError(errorCode, m)}</span>
        </div>
      ) : null}

      <SurfaceWell className="flex flex-wrap items-center justify-between gap-md">
        <span className="text-body-sm text-on-surface-body">{m.createCreditsNote}</span>
        <div className="flex flex-col items-end gap-xs">
          <PrimaryButton
            loading={submitting}
            disabled={!canSubmit}
            aria-describedby={disabledReasonId}
            onClick={() => void handleSubmit()}
            data-testid="vr-create-submit-btn"
          >
            <span>{submitting ? m.createSubmittingBtn : m.createSubmitBtn}</span>
          </PrimaryButton>
          {disabledReason ? (
            <span
              id="vr-submit-disabled-reason"
              className="text-caption text-on-surface-body"
            >
              {disabledReason}
            </span>
          ) : null}
        </div>
      </SurfaceWell>
    </div>
  );
}
