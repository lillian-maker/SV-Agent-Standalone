import { Upload, X } from "lucide-react";
import { useRef, useState, type ChangeEvent, type DragEvent } from "react";

import { useI18n } from "../../i18n/useI18n";
import { cn } from "../../lib/utils";
import { SecondaryButton } from "./Button";
import { ProgressBar } from "./ProgressBar";
import { StatusBadge } from "./StatusBadge";

export type UploadDropzoneState = "idle" | "uploading" | "uploaded" | "error";

export interface UploadDropzoneProps {
  accept?: string;
  acceptedFormatsLabel: string;
  maxSizeBytes?: number;
  maxSizeLabel: string;
  state?: UploadDropzoneState;
  progress?: number;
  fileName?: string;
  errorMessage?: string;
  onFileSelect?: (file: File) => void;
  onCancel?: () => void;
  onClear?: () => void;
  className?: string;
}

/**
 * Upload dropzone (F0 G-06): dashed white surface, dragover steel-blue highlight,
 * inline validation error, direct-upload progress bar, and uploaded status badge.
 */
export function UploadDropzone({
  accept,
  acceptedFormatsLabel,
  maxSizeBytes,
  maxSizeLabel,
  state = "idle",
  progress = 0,
  fileName,
  errorMessage,
  onFileSelect,
  onCancel,
  onClear,
  className,
}: UploadDropzoneProps) {
  const { t } = useI18n();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  const displayError = errorMessage ?? localError;
  const effectiveState: UploadDropzoneState = displayError ? "error" : state;

  const validateAndEmit = (file: File | undefined) => {
    if (!file) return;
    setLocalError(null);
    if (accept) {
      const patterns = accept.split(",").map((item) => item.trim().toLowerCase()).filter(Boolean);
      const ext = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
      const mime = file.type.toLowerCase();
      const matched = patterns.some((pattern) => {
        if (pattern.startsWith(".")) return ext === pattern;
        if (pattern.endsWith("/*")) return mime.startsWith(pattern.slice(0, -1));
        return mime === pattern;
      });
      if (!matched) {
        setLocalError(t("common.uploadFormatError"));
        return;
      }
    }
    if (maxSizeBytes && file.size > maxSizeBytes) {
      setLocalError(t("common.uploadSizeError"));
      return;
    }
    onFileSelect?.(file);
  };

  const handleChange = (event: ChangeEvent<HTMLInputElement>) => {
    validateAndEmit(event.target.files?.[0]);
    event.target.value = "";
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    validateAndEmit(event.dataTransfer.files?.[0]);
  };

  return (
    <div
      onDragOver={(event) => {
        event.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
      className={cn(
        "studio-transition-fast flex flex-col items-center gap-sm rounded-lg border p-xl text-center transition-colors",
        dragOver
          ? "border-solid border-primary bg-primary-soft"
          : effectiveState === "error"
            ? "border-solid border-risk-line bg-risk-soft"
            : "border-dashed border-border-strong bg-surface",
        className,
      )}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        tabIndex={-1}
        aria-hidden="true"
        className="sr-only"
        onChange={handleChange}
      />

      {effectiveState === "uploading" ? (
        <div className="flex w-full max-w-md flex-col gap-sm">
          <div className="flex items-center justify-between gap-sm">
            <span className="truncate text-label text-on-surface">{fileName ?? t("common.uploadUploading")}</span>
            <span className="text-caption text-on-surface-muted tabular-nums">{`${Math.round(progress)}%`}</span>
          </div>
          <ProgressBar value={progress} label={t("common.uploadUploading")} />
          {onCancel ? (
            <div className="flex justify-center">
              <SecondaryButton size="sm" onClick={onCancel}>
                {t("common.uploadCancel")}
              </SecondaryButton>
            </div>
          ) : null}
        </div>
      ) : effectiveState === "uploaded" ? (
        <div className="flex flex-wrap items-center justify-center gap-sm">
          <StatusBadge variant="success">{t("common.uploadDone")}</StatusBadge>
          {fileName ? <span className="text-label text-on-surface">{fileName}</span> : null}
          {onClear ? (
            <SecondaryButton size="sm" onClick={onClear}>
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t("common.uploadClear")}</span>
            </SecondaryButton>
          ) : null}
        </div>
      ) : (
        <>
          <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-surface-soft text-on-surface-body">
            <Upload className="h-5 w-5" aria-hidden="true" />
          </span>
          <p className="m-0 text-label text-on-surface">{t("common.uploadDropHint")}</p>
          <p className={cn("m-0 text-caption", effectiveState === "error" ? "text-risk" : "text-on-surface-muted")}>
            {acceptedFormatsLabel} · {maxSizeLabel}
          </p>
          {displayError ? (
            <p role="alert" className="m-0 text-label-sm text-risk">
              {displayError}
            </p>
          ) : null}
          <SecondaryButton size="sm" onClick={() => inputRef.current?.click()}>
            {t("common.uploadChooseFile")}
          </SecondaryButton>
        </>
      )}
    </div>
  );
}
