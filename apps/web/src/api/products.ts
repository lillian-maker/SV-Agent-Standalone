import { encodePathSegment, request } from "./http";
import type {
  FactStatus,
  Job,
  ManualProductInput,
  Product,
  ProductFact,
  ProductImportOutput,
  ProductSnapshotWithFacts,
  RequestOptions,
  ScriptGenerationInput,
} from "./types";

export const productsApi = {
  listProducts: (options?: RequestOptions) =>
    request<Product[]>("/api/v1/products", { signal: options?.signal }),
  getProduct: (id: string, options?: RequestOptions) =>
    request<Product>(`/api/v1/products/${encodePathSegment(id)}`, {
      signal: options?.signal,
    }),
  listProductSnapshots: (id: string, options?: RequestOptions) =>
    request<ProductSnapshotWithFacts[]>(
      `/api/v1/products/${encodePathSegment(id)}/snapshots`,
      { signal: options?.signal },
    ),
  createProduct: (input: ManualProductInput, options?: RequestOptions) =>
    request<Product>("/api/v1/products", {
      method: "POST",
      body: JSON.stringify(input),
      signal: options?.signal,
    }),
  transitionFact: (
    productId: string,
    factId: string,
    status: FactStatus,
    options?: RequestOptions,
  ) =>
    request<ProductFact>(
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
    request<ProductFact>(`/api/v1/products/${encodePathSegment(productId)}/facts`, {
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
    request<ProductFact>(
      `/api/v1/products/${encodePathSegment(productId)}/promotion-facts`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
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
    request<Job>(
      `/api/v1/products/${encodePathSegment(productId)}/script-generations`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
};
