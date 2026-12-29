import { encodePathSegment, request } from "./http";
import type {
  CreateStudioProductInput,
  FactStatus,
  JobOutput,
  ManualProductInput,
  ProductFactOutput,
  ProductImportOutput,
  ProductOutput,
  ProductSnapshotWithFactsOutput,
  RequestOptions,
  ScriptGenerationInput,
  StudioProductDetailOutput,
  StudioProductListOutput,
} from "./types";

export const productsApi = {
  listStudioProducts: (params?: { cursor?: string; limit?: number }, options?: RequestOptions) => {
    const query = new URLSearchParams();
    if (params?.cursor) query.set("cursor", params.cursor);
    if (params?.limit != null) query.set("limit", String(params.limit));
    const suffix = query.toString();
    return request<StudioProductListOutput>(`/api/v1/studio/products${suffix ? `?${suffix}` : ""}`, {
      signal: options?.signal,
    });
  },
  getStudioProduct: (id: string, options?: RequestOptions) =>
    request<StudioProductDetailOutput>(`/api/v1/studio/products/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  createStudioProduct: (input: CreateStudioProductInput, options?: RequestOptions) =>
    request<StudioProductDetailOutput>("/api/v1/studio/products", {
      method: "POST",
      headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  batchUpdateFactStatus: (
    productId: string,
    factIds: string[],
    status: FactStatus,
    options?: RequestOptions,
  ) =>
    request<{ updated_count: number; impacted_project_ids: string[] }>(
      `/api/v1/products/${encodePathSegment(productId)}/facts/batch-status`,
      {
        method: "POST",
        body: JSON.stringify({ fact_ids: factIds, status }),
        signal: options?.signal,
      },
    ),
  listProducts: (options?: RequestOptions) =>
    request<ProductOutput[]>("/api/v1/products", { signal: options?.signal }),
  getProduct: (id: string, options?: RequestOptions) =>
    request<ProductOutput>(`/api/v1/products/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  listProductSnapshots: (id: string, options?: RequestOptions) =>
    request<ProductSnapshotWithFactsOutput[]>(
      `/api/v1/products/${encodePathSegment(id)}/snapshots`,
      { signal: options?.signal },
    ),
  createProduct: (input: ManualProductInput, options?: RequestOptions) =>
    request<ProductOutput>("/api/v1/products", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  transitionFact: (productId: string, factId: string, status: FactStatus, options?: RequestOptions) =>
    request<ProductFactOutput>(
      `/api/v1/products/${encodePathSegment(productId)}/facts/${encodePathSegment(factId)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ status }),
        signal: options?.signal,
      },
    ),
  createFact: (
    productId: string,
    input: {
      claim_type: string;
      claim: string;
      value: Record<string, unknown>;
      evidence_excerpt: string;
    },
    options?: RequestOptions,
  ) =>
    request<ProductFactOutput>(`/api/v1/products/${encodePathSegment(productId)}/facts`, {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  createPromotionFact: (
    productId: string,
    input: { value: Record<string, unknown>; evidence_excerpt: string },
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<ProductFactOutput>(`/api/v1/products/${encodePathSegment(productId)}/promotion-facts`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  importProduct: (url: string, idempotencyKey: string, options?: RequestOptions) =>
    request<ProductImportOutput>("/api/v1/product-imports", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ url }),
      signal: options?.signal,
    }),
  createGeneration: (
    productId: string,
    input: ScriptGenerationInput,
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<JobOutput>(`/api/v1/products/${encodePathSegment(productId)}/script-generations`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
};
