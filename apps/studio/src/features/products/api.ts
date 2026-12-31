import { encodePathSegment, request } from "../../api/http";
import { productsApi } from "../../api/products";
import type {
  CreateStudioProductInput,
  FactStatus,
  JobOutput,
  RequestOptions,
  StudioProductListOutput,
} from "../../api/types";

export function listStudioProductsFiltered(
  params: { cursor?: string; limit?: number; q?: string },
  options?: RequestOptions,
): Promise<StudioProductListOutput> {
  const query = new URLSearchParams();
  if (params.cursor) query.set("cursor", params.cursor);
  if (params.limit != null) query.set("limit", String(params.limit));
  if (params.q && params.q.trim()) query.set("q", params.q.trim());
  const suffix = query.toString();
  return request<StudioProductListOutput>(`/api/v1/studio/products${suffix ? `?${suffix}` : ""}`, {
    signal: options?.signal,
  });
}

export function getImportJob(jobId: string, options?: RequestOptions): Promise<JobOutput> {
  return request<JobOutput>(`/api/v1/jobs/${encodePathSegment(jobId)}`, {
    signal: options?.signal,
  });
}

export const getStudioProduct = (productId: string, options?: RequestOptions) =>
  productsApi.getStudioProduct(productId, options);

export const createStudioProduct = (input: CreateStudioProductInput, options?: RequestOptions) =>
  productsApi.createStudioProduct(input, options);

export const importProductLink = (url: string, idempotencyKey: string, options?: RequestOptions) =>
  productsApi.importProduct(url, idempotencyKey, options);

export const createProductFact = (
  productId: string,
  input: {
    claim_type: string;
    claim: string;
    value: Record<string, unknown>;
    evidence_excerpt: string;
  },
  options?: RequestOptions,
) => productsApi.createFact(productId, input, options);

export const transitionProductFact = (
  productId: string,
  factId: string,
  status: FactStatus,
  options?: RequestOptions,
) => productsApi.transitionFact(productId, factId, status, options);

export const batchUpdateProductFactStatus = (
  productId: string,
  factIds: string[],
  status: FactStatus,
  options?: RequestOptions,
) => productsApi.batchUpdateFactStatus(productId, factIds, status, options);
