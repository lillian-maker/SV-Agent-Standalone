import { encodePathSegment, request } from "./http";
import type {
  BatchCreateOutput,
  BatchEstimateOutput,
  BatchListOutput,
  BatchVariantSpec,
  CreditEstimateInput,
  CreditEstimateOutput,
  CreditsBalanceOutput,
  CreditsLedgerOutput,
  CreditsProjectsUsageOutput,
  DeriveAspectRatiosOutput,
  DirectUploadCompleteOutput,
  DirectUploadCreateOutput,
  RequestOptions,
  StudioIntentInput,
  StudioIntentOutput,
  StudioMetadataOutput,
  StudioQuotasOutput,
  StudioStoryboardGenerationDetailOutput,
  StudioStoryboardGenerationInput,
  StudioStoryboardGenerationOutput,
  ViralReplicationCreateInput,
  ViralReplicationDetailOutput,
  ViralReplicationListOutput,
} from "./types";

export const studioApi = {
  createIntent: (input: StudioIntentInput, options?: RequestOptions) =>
    request<StudioIntentOutput>("/api/v1/studio/intents", {
      method: "POST",
      headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  createStoryboardGeneration: (
    input: StudioStoryboardGenerationInput,
    options?: RequestOptions,
  ) =>
    request<StudioStoryboardGenerationOutput>("/api/v1/studio/storyboard-generations", {
      method: "POST",
      headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  getStoryboardGeneration: (jobId: string, options?: RequestOptions) =>
    request<StudioStoryboardGenerationDetailOutput>(
      `/api/v1/studio/storyboard-generations/${encodePathSegment(jobId)}`,
      { signal: options?.signal },
    ),
  getMetadata: (options?: RequestOptions) =>
    request<StudioMetadataOutput>("/api/v1/studio/metadata", { signal: options?.signal }),
  getCreditsBalance: (options?: RequestOptions) =>
    request<CreditsBalanceOutput>("/api/v1/credits/balance", { signal: options?.signal }),
  getCreditsProjectsUsage: (options?: RequestOptions) =>
    request<CreditsProjectsUsageOutput>("/api/v1/credits/projects-usage", {
      signal: options?.signal,
    }),
  getCreditsLedger: (options?: RequestOptions) =>
    request<CreditsLedgerOutput>("/api/v1/credits/ledger", { signal: options?.signal }),
  estimateCredits: (input: CreditEstimateInput, options?: RequestOptions) =>
    request<CreditEstimateOutput>("/api/v1/credits/estimate", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  createDirectUpload: (
    input: { filename: string; content_type: string; size_bytes: number; purpose: string },
    options?: RequestOptions,
  ) =>
    request<DirectUploadCreateOutput>("/api/v1/uploads", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  completeDirectUpload: (
    uploadId: string,
    input: { expected_sha256?: string },
    options?: RequestOptions,
  ) =>
    request<DirectUploadCompleteOutput>(
      `/api/v1/uploads/${encodePathSegment(uploadId)}/complete`,
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  getQuotas: (options?: RequestOptions) =>
    request<StudioQuotasOutput>("/api/v1/studio/quotas", { signal: options?.signal }),
  listViralReplications: (options?: RequestOptions) =>
    request<ViralReplicationListOutput>("/api/v1/viral-replications", { signal: options?.signal }),
  createViralReplication: (input: ViralReplicationCreateInput, options?: RequestOptions) =>
    request<ViralReplicationDetailOutput>("/api/v1/viral-replications", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  estimateBatch: (input: { variants: BatchVariantSpec[] }, options?: RequestOptions) =>
    request<BatchEstimateOutput>("/api/v1/studio/batches/estimate", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  listBatches: (options?: RequestOptions) =>
    request<BatchListOutput>("/api/v1/studio/batches", { signal: options?.signal }),
  createBatch: (input: Record<string, unknown>, options?: RequestOptions) =>
    request<BatchCreateOutput>("/api/v1/studio/batches", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  deriveAspectRatios: (projectId: string, input: Record<string, unknown>, options?: RequestOptions) =>
    request<DeriveAspectRatiosOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(projectId)}/derive-aspect-ratios`,
      {
        method: "POST",
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
};
