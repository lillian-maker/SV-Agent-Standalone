import type { components } from "../../api/generated/openapi";
import { encodePathSegment, request } from "../../api/http";
import type { RequestOptions } from "../../api/types";

export type FactTranslationItem = components["schemas"]["FactTranslationItemOutput"];
export type FactTranslationListOutput = components["schemas"]["FactTranslationListOutput"];
export type GenerateFactTranslationsInput = components["schemas"]["GenerateFactTranslationsInput"];
export type ConfirmFactTranslationInput = components["schemas"]["ConfirmFactTranslationInput"];
export type DeriveLocalesInput = components["schemas"]["DeriveLocalesInput"];
export type DeriveLocalesDryRunOutput = components["schemas"]["DeriveLocalesDryRunOutput"];
export type DeriveLocalesOutput = components["schemas"]["DeriveLocalesOutput"];
export type StudioProjectSummary = components["schemas"]["StudioProjectSummary"];
export type StudioProjectPage = components["schemas"]["StudioProjectPage"];

export const localesApi = {
  listFactTranslations: (
    productId: string,
    locale?: string,
    options?: RequestOptions,
  ) => {
    const qs = locale ? `?locale=${encodeURIComponent(locale)}` : "";
    return request<FactTranslationListOutput>(
      `/api/v1/products/${encodePathSegment(productId)}/fact-translations${qs}`,
      { signal: options?.signal },
    );
  },

  generateFactTranslations: (
    productId: string,
    input: GenerateFactTranslationsInput,
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<FactTranslationListOutput>(
      `/api/v1/products/${encodePathSegment(productId)}/fact-translations/generate`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  confirmFactTranslation: (
    productId: string,
    translationId: string,
    input: ConfirmFactTranslationInput,
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<FactTranslationItem>(
      `/api/v1/products/${encodePathSegment(productId)}/fact-translations/${encodePathSegment(translationId)}/confirm`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),

  estimateLocaleDerivation: (
    projectId: string,
    input: Omit<DeriveLocalesInput, "dry_run">,
    options?: RequestOptions,
  ) =>
    request<DeriveLocalesDryRunOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(projectId)}/derive-locales`,
      {
        method: "POST",
        body: JSON.stringify({ ...input, dry_run: true }),
        signal: options?.signal,
      },
    ),

  deriveProjectLocales: (
    projectId: string,
    input: Omit<DeriveLocalesInput, "dry_run">,
    idempotencyKey: string,
    options?: RequestOptions,
  ) =>
    request<DeriveLocalesOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(projectId)}/derive-locales`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ ...input, dry_run: false }),
        signal: options?.signal,
      },
    ),

  listDerivedLocaleProjects: async (
    parentProjectId: string,
    options?: RequestOptions,
  ): Promise<StudioProjectSummary[]> => {
    const page = await request<StudioProjectPage>(
      `/api/v1/studio/video-projects?parent_project_id=${encodeURIComponent(parentProjectId)}`,
      { signal: options?.signal },
    );
    return (page.items ?? []).filter(
      (item) => item.derivation_kind === "multilingual_dub",
    );
  },
};
