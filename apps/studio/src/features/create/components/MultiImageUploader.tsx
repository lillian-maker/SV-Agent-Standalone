import { RotateCcw, X } from "lucide-react";
import { useRef } from "react";

import { RiskBadge } from "../../../components/ui/Badge";
import { SecondaryButton } from "../../../components/ui/Button";
import { ProgressBar } from "../../../components/ui/ProgressBar";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { UploadDropzone } from "../../../components/ui/UploadDropzone";
import {
  DirectUploadClientError,
  precheckImageFile,
  uploadProductImage,
  type UploadLimitsConfig,
} from "../directUpload";
import { useCreateMessages } from "../messages";
import { pluralEn } from "../../shared/pluralize";
import { generateClientId } from "../../operationRecovery";

export type ManagedUploadStatus = "uploading" | "uploaded" | "error";

export interface ManagedUploadItem {
  localId: string;
  file: File;
  fileName: string;
  status: ManagedUploadStatus;
  progress: number;
  uploadId: string | null;
  errorMessage: string | null;
  canRetry: boolean;
}

export interface MultiImageUploaderProps {
  items: ManagedUploadItem[];
  onChange: (updater: (prev: ManagedUploadItem[]) => ManagedUploadItem[]) => void;
  limits: UploadLimitsConfig;
  purpose?: string;
}

export function MultiImageUploader({
  items,
  onChange,
  limits,
  purpose = "product_image",
}: MultiImageUploaderProps) {
  const { t } = useCreateMessages();
  const controllersRef = useRef<Map<string, AbortController>>(new Map());
  const maxMb = Math.max(1, Math.round(limits.imageMaxBytes / (1024 * 1024)));

  const startUpload = async (localId: string, file: File) => {
    const controller = new AbortController();
    controllersRef.current.set(localId, controller);

    onChange((prev) =>
      prev.map((item) =>
        item.localId === localId
          ? { ...item, status: "uploading", progress: 0, errorMessage: null, canRetry: false }
          : item,
      ),
    );

    try {
      const result = await uploadProductImage({
        file,
        limits,
        purpose,
        signal: controller.signal,
        onProgress: (pct) => {
          onChange((prev) =>
            prev.map((item) =>
              item.localId === localId && item.status === "uploading"
                ? { ...item, progress: pct }
                : item,
            ),
          );
        },
      });
      controllersRef.current.delete(localId);
      onChange((prev) =>
        prev.map((item) =>
          item.localId === localId
            ? {
                ...item,
                status: "uploaded",
                progress: 100,
                uploadId: result.uploadId,
                errorMessage: null,
                canRetry: false,
              }
            : item,
        ),
      );
    } catch (err) {
      controllersRef.current.delete(localId);
      if (err instanceof DirectUploadClientError && err.aborted) {
        onChange((prev) => prev.filter((item) => item.localId !== localId));
        return;
      }
      const message =
        err instanceof DirectUploadClientError
          ? err.code === "UPLOAD_PRECHECK_TYPE"
            ? t("uploadPrecheckType")
            : err.code === "UPLOAD_PRECHECK_SIZE"
              ? t("uploadPrecheckSize", { mb: maxMb })
              : t("uploadServerFailed", { detail: err.message })
          : t("uploadServerFailed", { detail: err instanceof Error ? err.message : "" });
      const canRetry = !(
        err instanceof DirectUploadClientError &&
        (err.code === "UPLOAD_PRECHECK_TYPE" || err.code === "UPLOAD_PRECHECK_SIZE")
      );
      onChange((prev) =>
        prev.map((item) =>
          item.localId === localId
            ? {
                ...item,
                status: "error",
                progress: 0,
                uploadId: null,
                errorMessage: message,
                canRetry,
              }
            : item,
        ),
      );
    }
  };

  const handleFileSelect = (file: File) => {
    const localId = generateClientId();
    const precheck = precheckImageFile(file, limits);
    if (!precheck.ok) {
      const errorMessage =
        precheck.reason === "type"
          ? t("uploadPrecheckType")
          : t("uploadPrecheckSize", { mb: maxMb });
      onChange((prev) => [
        ...prev,
        {
          localId,
          file,
          fileName: file.name,
          status: "error",
          progress: 0,
          uploadId: null,
          errorMessage,
          canRetry: false,
        },
      ]);
      return;
    }

    onChange((prev) => [
      ...prev,
      {
        localId,
        file,
        fileName: file.name,
        status: "uploading",
        progress: 0,
        uploadId: null,
        errorMessage: null,
        canRetry: false,
      },
    ]);
    void startUpload(localId, file);
  };

  const handleCancel = (localId: string) => {
    const controller = controllersRef.current.get(localId);
    if (controller) {
      controller.abort();
      controllersRef.current.delete(localId);
      return;
    }
    onChange((prev) => prev.filter((item) => item.localId !== localId));
  };

  const handleRemove = (localId: string) => {
    const controller = controllersRef.current.get(localId);
    if (controller) {
      controller.abort();
      controllersRef.current.delete(localId);
    }
    onChange((prev) => prev.filter((item) => item.localId !== localId));
  };

  const uploadedCount = items.filter((item) => item.status === "uploaded").length;
  const hasPartialFailure = items.some((item) => item.status === "error") && uploadedCount > 0;

  return (
    <div className="flex flex-col gap-md">
      <UploadDropzone
        accept={limits.imageMimeTypes.join(",")}
        acceptedFormatsLabel={t("acceptedFormats")}
        maxSizeBytes={limits.imageMaxBytes}
        maxSizeLabel={t("maxSizeTemplate", { mb: maxMb })}
        onFileSelect={handleFileSelect}
      />

      {hasPartialFailure ? (
        <div
          role="status"
          className="rounded-md border border-risk-line bg-risk-soft px-md py-sm text-label-sm text-risk"
        >
          {t("uploadPartialAlert")}
        </div>
      ) : null}

      {uploadedCount > 0 ? (
        <p className="m-0 text-caption text-on-surface-body tabular-nums">
          {t("uploadCountTemplate", {
            count: uploadedCount,
            imageWord: pluralEn(uploadedCount, "image"),
          })}
        </p>
      ) : null}

      {items.length > 0 ? (
        <ul className="m-0 flex list-none flex-col gap-sm p-0">
          {items.map((item) => (
            <li
              key={item.localId}
              className="flex flex-col gap-xs rounded-md border border-border bg-surface p-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-sm">
                <div className="flex min-w-0 items-center gap-sm">
                  <span className="truncate text-label text-on-surface">{item.fileName}</span>
                  {item.status === "uploaded" ? (
                    <StatusBadge variant="success">{t("uploadVerified")}</StatusBadge>
                  ) : item.status === "error" ? (
                    <RiskBadge>{t("uploadFailedBadge")}</RiskBadge>
                  ) : (
                    <StatusBadge variant="neutral" showIcon={false}>
                      {t("uploadPendingBadge")}
                    </StatusBadge>
                  )}
                </div>

                <div className="flex items-center gap-xs">
                  {item.status === "uploading" ? (
                    <SecondaryButton
                      size="sm"
                      onClick={() => handleCancel(item.localId)}
                    >
                      {t("uploadCancelBtn")}
                    </SecondaryButton>
                  ) : null}
                  {item.status === "error" && item.canRetry ? (
                    <SecondaryButton
                      size="sm"
                      onClick={() => {
                        void startUpload(item.localId, item.file);
                      }}
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t("uploadRetry")}</span>
                    </SecondaryButton>
                  ) : null}
                  {item.status !== "uploading" ? (
                    <SecondaryButton
                      size="sm"
                      aria-label={`${t("uploadRemove")} ${item.fileName}`}
                      onClick={() => handleRemove(item.localId)}
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{t("uploadRemove")}</span>
                    </SecondaryButton>
                  ) : null}
                </div>
              </div>

              {item.status === "uploading" ? (
                <div className="flex items-center gap-sm">
                  <ProgressBar
                    value={item.progress}
                    label={`${t("uploadProgressLabel")} ${item.fileName}`}
                    className="flex-1"
                  />
                  <span className="text-caption text-on-surface-muted tabular-nums">{`${item.progress}%`}</span>
                </div>
              ) : null}

              {item.status === "error" && item.errorMessage ? (
                <p role="alert" className="m-0 text-label-sm text-risk">
                  {item.errorMessage}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
