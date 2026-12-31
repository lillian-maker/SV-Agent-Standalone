import { encodePathSegment, request } from "../../api/http";
import type {
  BatchCreateOutput,
  BatchEstimateOutput,
  BatchListOutput,
  RequestOptions,
} from "../../api/types";

export interface BatchMatrixInput {
  product_id: string;
  title: string;
  target_duration_seconds: 15 | 30;
  quality_tier?: "standard" | "high";
  hooks?: string[];
  fact_subsets?: string[][];
  styles?: string[];
  aspect_ratios?: Array<"9:16" | "16:9" | "1:1">;
  auto_start?: boolean;
}

export const batchApi = {
  // Note: request() automatically attaches X-CSRF-Token on POST /studio/batches/estimate.
  estimate: (input: BatchMatrixInput, options?: RequestOptions) =>
    request<BatchEstimateOutput>("/api/v1/studio/batches/estimate", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  list: (params: { cursor?: string; limit?: number } = {}, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit != null) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<BatchListOutput>(
      `/api/v1/studio/batches${suffix ? `?${suffix}` : ""}`,
      { signal: options?.signal },
    );
  },
  create: (input: BatchMatrixInput, options?: RequestOptions) =>
    request<BatchCreateOutput>("/api/v1/studio/batches", {
      method: "POST",
      headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  get: (batchId: string, options?: RequestOptions) =>
    request<BatchCreateOutput>(
      `/api/v1/studio/batches/${encodePathSegment(batchId)}`,
      { signal: options?.signal },
    ),
  cancel: (batchId: string, options?: RequestOptions) =>
    request<BatchCreateOutput>(
      `/api/v1/studio/batches/${encodePathSegment(batchId)}/cancel`,
      {
        method: "POST",
        signal: options?.signal,
      },
    ),
  resume: (batchId: string, options?: RequestOptions) =>
    request<BatchCreateOutput>(
      `/api/v1/studio/batches/${encodePathSegment(batchId)}/resume`,
      {
        method: "POST",
        signal: options?.signal,
      },
    ),
};
