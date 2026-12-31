import {
  ApiProblem,
  apiUrl,
  assertAllowedEndpoint,
  clearCsrfToken,
  encodePathSegment,
  ensureCsrfToken,
  notifyUnauthorized,
  request,
} from "../../api/http";
import { studioApi } from "../../api/studio";
import type {
  ProblemDetails,
  RequestOptions,
  StoryboardApprovalEventOutput,
  StoryboardApprovalOutput,
  StoryboardPreview,
  StudioMetadataOutput,
  ViralReplicationCreateInput,
  ViralReplicationDetailOutput,
  ViralReplicationListOutput,
} from "../../api/types";
import { DEFAULT_VIDEO_MAX_BYTES, DEFAULT_VIDEO_MIME_TYPES } from "./constants";

export interface ViralReplicationStageDispatchOutput {
  job_id: string;
  status: string;
  stage: "decompose" | "adapt";
  credits_reserved: number;
  sell_price_card_version: string;
  provisional: boolean;
}

export interface ViralReplicationCreateProjectOutput {
  job_id: string;
  video_project_id: string;
  storyboard_version_id: string;
  status: string;
  script_gate_required: boolean;
}

export interface ContractFreezeInput {
  product_id: string;
  selected_fact_ids: string[];
  excluded_fact_ids?: string[];
  primary_mechanism: string;
  selected_component: string;
  stop_conditions?: string[];
}

export interface VideoUploadLimits {
  videoMimeTypes: string[];
  videoMaxBytes: number;
}

export function resolveVideoUploadLimits(metadata?: StudioMetadataOutput | null): VideoUploadLimits {
  const mimeTypes = metadata?.upload_limits?.video_mime_types;
  const maxBytes = metadata?.upload_limits?.video_max_bytes;
  return {
    videoMimeTypes: Array.isArray(mimeTypes) && mimeTypes.length > 0 ? mimeTypes : [...DEFAULT_VIDEO_MIME_TYPES],
    videoMaxBytes: typeof maxBytes === "number" && maxBytes > 0 ? maxBytes : DEFAULT_VIDEO_MAX_BYTES,
  };
}

export function precheckVideoFile(
  file: File,
  limits: VideoUploadLimits,
): { ok: true } | { ok: false; reason: "type" | "size" } {
  const mime = (file.type || "").toLowerCase();
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  const allowed = limits.videoMimeTypes.map((t) => t.toLowerCase());
  const mimeOk = mime ? allowed.includes(mime) : false;
  const extOk =
    !mime &&
    ((ext === "mp4" && allowed.includes("video/mp4")) ||
      (ext === "mov" && allowed.includes("video/quicktime")) ||
      (ext === "webm" && allowed.includes("video/webm")));
  if (!mimeOk && !extOk) {
    return { ok: false, reason: "type" };
  }
  if (file.size > limits.videoMaxBytes) {
    return { ok: false, reason: "size" };
  }
  return { ok: true };
}

function buildIdempotentHeaders(idempotencyKey?: string): HeadersInit | undefined {
  return idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined;
}

export const replicateApi = {
  list: (params: { cursor?: string; limit?: number } = {}, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit != null) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<ViralReplicationListOutput>(
      `/api/v1/viral-replications${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  get: (jobId: string, options?: RequestOptions) =>
    request<ViralReplicationDetailOutput>(
      `/api/v1/viral-replications/${encodePathSegment(jobId)}`,
      { signal: options?.signal },
    ),
  create: (input: ViralReplicationCreateInput, options?: RequestOptions) =>
    request<ViralReplicationDetailOutput>("/api/v1/viral-replications", {
      method: "POST",
      headers: buildIdempotentHeaders(options?.idempotencyKey),
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  decompose: (
    jobId: string,
    input: { rights_declaration?: ViralReplicationCreateInput["rights_declaration"] },
    options?: RequestOptions,
  ) =>
    request<ViralReplicationStageDispatchOutput>(
      `/api/v1/viral-replications/${encodePathSegment(jobId)}/decompose`,
      {
        method: "POST",
        headers: buildIdempotentHeaders(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  freezeContract: (
    jobId: string,
    input: ContractFreezeInput,
    options?: RequestOptions,
  ) =>
    request<ViralReplicationDetailOutput>(
      `/api/v1/viral-replications/${encodePathSegment(jobId)}/contract/freeze`,
      {
        method: "POST",
        headers: buildIdempotentHeaders(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  adapt: (jobId: string, options?: RequestOptions) =>
    request<ViralReplicationStageDispatchOutput>(
      `/api/v1/viral-replications/${encodePathSegment(jobId)}/adapt`,
      {
        method: "POST",
        headers: buildIdempotentHeaders(options?.idempotencyKey),
        signal: options?.signal,
      },
    ),
  createProject: (
    jobId: string,
    input: { title?: string | null },
    options?: RequestOptions,
  ) =>
    request<ViralReplicationCreateProjectOutput>(
      `/api/v1/viral-replications/${encodePathSegment(jobId)}/create-project`,
      {
        method: "POST",
        headers: buildIdempotentHeaders(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  getStoryboard: (storyboardId: string, options?: RequestOptions) =>
    request<StoryboardPreview>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}`,
      { signal: options?.signal },
    ),
  getStoryboardApproval: (storyboardId: string, options?: RequestOptions) =>
    request<StoryboardApprovalOutput>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}/approval`,
      { signal: options?.signal },
    ),
  submitStoryboardApproval: (
    storyboardId: string,
    input: { decision: "approved" | "rejected"; note?: string },
    options?: RequestOptions,
  ) =>
    request<StoryboardApprovalEventOutput>(
      `/api/v1/storyboards/${encodePathSegment(storyboardId)}/approval-events`,
      {
        method: "POST",
        headers: buildIdempotentHeaders(options?.idempotencyKey),
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
};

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
        code: typeof rec.code === "string" && rec.code.length > 0 ? rec.code : fallback.code,
        detail: typeof rec.detail === "string" && rec.detail.length > 0 ? rec.detail : fallback.detail,
        title: typeof rec.title === "string" && rec.title.length > 0 ? rec.title : fallback.title,
      };
    }
  } catch {
    // Non-JSON response
  }
  return fallback;
}

function putVideoWithProgress(params: {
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
    const handleAbort = () => xhr.abort();
    if (params.signal.aborted) {
      reject(new ApiProblem({ type: "about:blank", title: "Aborted", status: 0, detail: "Upload aborted", code: "UPLOAD_ABORTED", request_id: "local" }));
      return;
    }
    params.signal.addEventListener("abort", handleAbort, { once: true });
    xhr.open(params.method || "PUT", apiUrl(params.path), true);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-CSRF-Token", params.csrfToken);
    for (const [k, v] of Object.entries(params.requiredHeaders)) {
      if (k.toLowerCase() === "authorization") continue;
      xhr.setRequestHeader(k, v);
    }
    if (!Object.keys(params.requiredHeaders).some((k) => k.toLowerCase() === "content-type")) {
      xhr.setRequestHeader("Content-Type", params.file.type || "video/mp4");
    }
    xhr.upload.onprogress = (evt) => {
      if (evt.lengthComputable && evt.total > 0) {
        params.onProgress(Math.min(95, Math.round((evt.loaded / evt.total) * 95)));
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
      reject(new ApiProblem({ type: "about:blank", title: "Network error", status: 0, detail: "Upload failed", code: "UPLOAD_FAILED", request_id: "local" }));
    };
    xhr.onabort = () => {
      params.signal.removeEventListener("abort", handleAbort);
      reject(new ApiProblem({ type: "about:blank", title: "Aborted", status: 0, detail: "Upload aborted", code: "UPLOAD_ABORTED", request_id: "local" }));
    };
    xhr.send(params.file);
  });
}

export async function uploadReferenceVideo(params: {
  file: File;
  limits: VideoUploadLimits;
  onProgress: (percent: number) => void;
  signal: AbortSignal;
}): Promise<{ uploadId: string; mimeType: string; sizeBytes: number }> {
  const check = precheckVideoFile(params.file, params.limits);
  if (!check.ok) {
    throw new ApiProblem({
      type: "about:blank",
      title: "Invalid video file",
      status: 422,
      detail: check.reason === "type" ? "Unsupported video type." : "Video exceeds size limit.",
      code: check.reason === "type" ? "UPLOAD_PRECHECK_TYPE" : "UPLOAD_PRECHECK_SIZE",
      request_id: "local",
    });
  }
  params.onProgress(5);
  const init = await studioApi.createDirectUpload(
    {
      filename: params.file.name,
      content_type: params.file.type || "video/mp4",
      size_bytes: params.file.size,
      purpose: "reference_video",
    },
    { signal: params.signal },
  );
  const safePath = init.upload_url.startsWith("/")
    ? assertAllowedEndpoint(init.upload_url)
    : assertAllowedEndpoint(`/api/v1/uploads/${encodePathSegment(init.upload_id)}/content`);
  const token = await ensureCsrfToken({ signal: params.signal });
  let putRes = await putVideoWithProgress({
    path: safePath,
    method: init.method || "PUT",
    file: params.file,
    requiredHeaders: init.required_headers ?? {},
    csrfToken: token,
    onProgress: params.onProgress,
    signal: params.signal,
  });
  if (!putRes.ok && putRes.problem.status === 403 && putRes.problem.code === "CSRF_TOKEN_INVALID") {
    clearCsrfToken();
    const refreshed = await ensureCsrfToken({ forceRefresh: true, signal: params.signal });
    putRes = await putVideoWithProgress({
      path: safePath,
      method: init.method || "PUT",
      file: params.file,
      requiredHeaders: init.required_headers ?? {},
      csrfToken: refreshed,
      onProgress: params.onProgress,
      signal: params.signal,
    });
  }
  if (!putRes.ok) {
    if (putRes.problem.status === 401) {
      notifyUnauthorized({
        status: 401,
        code: putRes.problem.code,
        detail: putRes.problem.detail,
        reason: putRes.problem.reason,
      });
    }
    throw new ApiProblem(putRes.problem);
  }
  const done = await studioApi.completeDirectUpload(init.upload_id, {}, { signal: params.signal });
  params.onProgress(100);
  return {
    uploadId: done.upload_id,
    mimeType: done.mime_type,
    sizeBytes: done.size_bytes,
  };
}
