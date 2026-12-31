import {
  ApiProblem,
  apiUrl,
  assertAllowedEndpoint,
  clearCsrfToken,
  ensureCsrfToken,
  notifyUnauthorized,
} from "../../api/http";
import { studioApi } from "../../api/studio";
import type { ProblemDetails, StudioMetadataOutput } from "../../api/types";

export const DEFAULT_IMAGE_MIME_TYPES = ["image/png", "image/jpeg", "image/webp"] as const;
export const DEFAULT_IMAGE_MAX_BYTES = 20 * 1024 * 1024;

export interface UploadLimitsConfig {
  imageMimeTypes: string[];
  imageMaxBytes: number;
}

export function resolveImageUploadLimits(metadata?: StudioMetadataOutput | null): UploadLimitsConfig {
  const types = metadata?.upload_limits?.image_mime_types;
  const maxBytes = metadata?.upload_limits?.image_max_bytes;
  return {
    imageMimeTypes: Array.isArray(types) && types.length > 0 ? types : [...DEFAULT_IMAGE_MIME_TYPES],
    imageMaxBytes: typeof maxBytes === "number" && maxBytes > 0 ? maxBytes : DEFAULT_IMAGE_MAX_BYTES,
  };
}

export function precheckImageFile(
  file: File,
  limits: UploadLimitsConfig,
): { ok: true } | { ok: false; reason: "type" | "size" } {
  const mime = (file.type || "").toLowerCase();
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  const allowedMimes = limits.imageMimeTypes.map((item) => item.toLowerCase());
  const mimeAllowed = mime ? allowedMimes.includes(mime) : false;
  const extAllowed =
    !mime &&
    ((ext === "png" && allowedMimes.includes("image/png")) ||
      ((ext === "jpg" || ext === "jpeg") && allowedMimes.includes("image/jpeg")) ||
      (ext === "webp" && allowedMimes.includes("image/webp")));

  if (!mimeAllowed && !extAllowed) {
    return { ok: false, reason: "type" };
  }
  if (file.size > limits.imageMaxBytes) {
    return { ok: false, reason: "size" };
  }
  return { ok: true };
}

export class DirectUploadClientError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly options?: { aborted?: boolean; status?: number },
  ) {
    super(message);
    this.name = "DirectUploadClientError";
  }

  get aborted(): boolean {
    return this.options?.aborted === true;
  }
}

const CSRF_RETRY_CODES = new Set(["CSRF_TOKEN_INVALID", "CSRF_VALIDATION_FAILED"]);

function resolveSameOriginUploadPath(uploadUrl: string, uploadId: string): string {
  const fallbackPath = `/api/v1/uploads/${encodeURIComponent(uploadId)}/content`;
  if (uploadUrl.startsWith("/")) {
    return assertAllowedEndpoint(uploadUrl);
  }
  try {
    const parsed = new URL(uploadUrl);
    if (parsed.pathname.startsWith("/api/v1/uploads/")) {
      return assertAllowedEndpoint(`${parsed.pathname}${parsed.search}`);
    }
  } catch {
    return assertAllowedEndpoint(fallbackPath);
  }
  return assertAllowedEndpoint(fallbackPath);
}

async function computeSha256Hex(file: File): Promise<string | undefined> {
  if (typeof globalThis.crypto?.subtle?.digest !== "function") {
    return undefined;
  }
  try {
    const buffer = await file.arrayBuffer();
    const digest = await globalThis.crypto.subtle.digest("SHA-256", buffer);
    return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
  } catch {
    return undefined;
  }
}

function parseXhrProblem(xhr: XMLHttpRequest): ProblemDetails {
  const fallback: ProblemDetails = {
    type: "about:blank",
    title: "Upload failed",
    status: xhr.status || 0,
    detail: `HTTP ${xhr.status || 0}`,
    code: "UPLOAD_FAILED",
    request_id: xhr.getResponseHeader("X-Request-Id") ?? "unknown",
  };
  try {
    const raw: unknown = JSON.parse(xhr.responseText);
    if (raw && typeof raw === "object") {
      const rec = raw as Record<string, unknown>;
      return {
        ...fallback,
        detail: typeof rec.detail === "string" && rec.detail.length > 0 ? rec.detail : fallback.detail,
        code: typeof rec.code === "string" && rec.code.length > 0 ? rec.code : fallback.code,
        title: typeof rec.title === "string" && rec.title.length > 0 ? rec.title : fallback.title,
      };
    }
  } catch {
    // Non-JSON error body
  }
  return fallback;
}

function putFileWithProgress(params: {
  path: string;
  method: string;
  file: File;
  requiredHeaders: Record<string, string>;
  csrfToken: string;
  onProgress: (percent: number) => void;
  signal: AbortSignal;
}): Promise<{ ok: true } | { ok: false; problem: ProblemDetails }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const handleAbort = () => {
      xhr.abort();
    };
    if (params.signal.aborted) {
      reject(new DirectUploadClientError("UPLOAD_ABORTED", "Upload aborted", { aborted: true }));
      return;
    }
    params.signal.addEventListener("abort", handleAbort, { once: true });

    xhr.open(params.method || "PUT", apiUrl(params.path), true);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-CSRF-Token", params.csrfToken);

    for (const [headerName, headerValue] of Object.entries(params.requiredHeaders)) {
      if (headerName.toLowerCase() === "authorization") continue;
      xhr.setRequestHeader(headerName, headerValue);
    }
    if (!Object.keys(params.requiredHeaders).some((k) => k.toLowerCase() === "content-type")) {
      xhr.setRequestHeader("Content-Type", params.file.type || "application/octet-stream");
    }

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        const pct = Math.min(95, Math.round((event.loaded / event.total) * 95));
        params.onProgress(pct);
      }
    };

    xhr.onload = () => {
      params.signal.removeEventListener("abort", handleAbort);
      if (xhr.status >= 200 && xhr.status < 300) {
        params.onProgress(95);
        resolve({ ok: true });
        return;
      }
      resolve({ ok: false, problem: parseXhrProblem(xhr) });
    };

    xhr.onerror = () => {
      params.signal.removeEventListener("abort", handleAbort);
      reject(new DirectUploadClientError("UPLOAD_NETWORK_ERROR", "Network error during upload."));
    };

    xhr.onabort = () => {
      params.signal.removeEventListener("abort", handleAbort);
      reject(new DirectUploadClientError("UPLOAD_ABORTED", "Upload aborted", { aborted: true }));
    };

    xhr.send(params.file);
  });
}

export interface DirectUploadResult {
  uploadId: string;
  mimeType: string;
  sizeBytes: number;
}

export async function uploadProductImage(params: {
  file: File;
  limits: UploadLimitsConfig;
  purpose?: string;
  onProgress: (percent: number) => void;
  signal: AbortSignal;
}): Promise<DirectUploadResult> {
  const { file, limits, purpose = "product_image", onProgress, signal } = params;
  const check = precheckImageFile(file, limits);
  if (!check.ok) {
    throw new DirectUploadClientError(
      check.reason === "type" ? "UPLOAD_PRECHECK_TYPE" : "UPLOAD_PRECHECK_SIZE",
      check.reason === "type" ? "Unsupported file type." : "File exceeds maximum allowed size.",
    );
  }

  onProgress(5);
  try {
    const init = await studioApi.createDirectUpload(
      {
        filename: file.name,
        content_type: file.type || "image/png",
        size_bytes: file.size,
        purpose,
      },
      { signal },
    );

    const uploadPath = resolveSameOriginUploadPath(init.upload_url, init.upload_id);
    const csrfToken = await ensureCsrfToken({ signal });
    let putResult = await putFileWithProgress({
      path: uploadPath,
      method: init.method || "PUT",
      file,
      requiredHeaders: init.required_headers ?? {},
      csrfToken,
      onProgress,
      signal,
    });

    if (!putResult.ok && putResult.problem.status === 403 && CSRF_RETRY_CODES.has(putResult.problem.code)) {
      clearCsrfToken();
      const refreshed = await ensureCsrfToken({ forceRefresh: true, signal });
      putResult = await putFileWithProgress({
        path: uploadPath,
        method: init.method || "PUT",
        file,
        requiredHeaders: init.required_headers ?? {},
        csrfToken: refreshed,
        onProgress,
        signal,
      });
    }

    if (!putResult.ok) {
      if (putResult.problem.status === 401) {
        notifyUnauthorized({
          status: 401,
          code: putResult.problem.code,
          detail: putResult.problem.detail,
          reason: putResult.problem.reason,
        });
      }
      throw new DirectUploadClientError(putResult.problem.code, putResult.problem.detail, {
        status: putResult.problem.status,
      });
    }

    const expectedSha256 = await computeSha256Hex(file);
    const completed = await studioApi.completeDirectUpload(
      init.upload_id,
      expectedSha256 ? { expected_sha256: expectedSha256 } : {},
      { signal },
    );

    onProgress(100);
    return {
      uploadId: completed.upload_id,
      mimeType: completed.mime_type,
      sizeBytes: completed.size_bytes,
    };
  } catch (err) {
    if (err instanceof DirectUploadClientError) {
      throw err;
    }
    if (err instanceof ApiProblem) {
      throw new DirectUploadClientError(err.problem.code, err.problem.detail, {
        status: err.problem.status,
      });
    }
    if (signal.aborted || (err instanceof Error && err.name === "AbortError")) {
      throw new DirectUploadClientError("UPLOAD_ABORTED", "Upload aborted", { aborted: true });
    }
    throw new DirectUploadClientError(
      "UPLOAD_FAILED",
      err instanceof Error ? err.message : "Upload failed.",
    );
  }
}
