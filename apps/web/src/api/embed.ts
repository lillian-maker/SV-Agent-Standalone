import { encodePathSegment, request } from "./http";
import type {
  EmbedClaimCreateInput,
  EmbedClaimCreatedOutput,
  EmbedClaimResolvedOutput,
  EmbedClaimResolveInput,
} from "./generated/openapi";
import type { RequestOptions } from "./types";

export type EmbedSubworkbench = "review" | "timeline-diff" | "media-upload" | "assets";

export type {
  EmbedClaimCreateInput,
  EmbedClaimCreatedOutput,
  EmbedClaimResolvedOutput,
  EmbedClaimResolveInput,
};

export const embedApi = {
  createEmbedClaim: (payload: EmbedClaimCreateInput, options?: RequestOptions) =>
    request<EmbedClaimCreatedOutput>("/api/v1/embed/claims", {
      method: "POST",
      body: JSON.stringify(payload),
      signal: options?.signal,
    }),
  resolveEmbedClaim: (
    matterRef: string,
    payload?: EmbedClaimResolveInput,
    options?: RequestOptions,
  ) =>
    request<EmbedClaimResolvedOutput>(
      `/api/v1/embed/claims/${encodePathSegment(matterRef)}/resolve`,
      {
        method: "POST",
        body: JSON.stringify(payload ?? {}),
        signal: options?.signal,
      },
    ),
};
