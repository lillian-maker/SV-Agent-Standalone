import { encodePathSegment, request } from "../../../api/http";
import type {
  DeriveAspectRatiosOutput,
  RequestOptions,
  StudioProjectDetailOutput,
} from "../../../api/types";
import { safeSessionGetItem, safeSessionSetItem } from "../../operationRecovery";

export type AspectRatioValue = "9:16" | "16:9" | "1:1";
export type DeriveMode = "crop_reframe" | "regenerate";
export type CropAnchor = "center" | "top" | "bottom";

export interface DeriveAspectInput {
  target_aspect_ratios: AspectRatioValue[];
  mode: DeriveMode;
  crop_anchor: CropAnchor;
}

// Q3: Store only non-sensitive derived child UUIDs keyed by parent project ID (never tokens).
function storageKey(parentProjectId: string): string {
  return `sv.studio.workspace.derived.${parentProjectId}`;
}

export function readDerivedChildIds(parentProjectId: string): string[] {
  const raw = safeSessionGetItem(storageKey(parentProjectId));
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((id): id is string => typeof id === "string" && id.length > 0);
  } catch {
    return [];
  }
}

export function writeDerivedChildIds(parentProjectId: string, childIds: string[]): void {
  const unique = [...new Set(childIds.filter((id) => id.length > 0))];
  safeSessionSetItem(storageKey(parentProjectId), JSON.stringify(unique));
}

export const aspectApi = {
  derive: (
    parentProjectId: string,
    input: DeriveAspectInput,
    options?: RequestOptions,
  ) =>
    request<DeriveAspectRatiosOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(parentProjectId)}/derive-aspect-ratios`,
      {
        method: "POST",
        headers: options?.idempotencyKey ? { "Idempotency-Key": options.idempotencyKey } : undefined,
        body: JSON.stringify(input),
        signal: options?.signal,
      },
    ),
  getChildDetail: (childProjectId: string, options?: RequestOptions) =>
    request<StudioProjectDetailOutput>(
      `/api/v1/studio/video-projects/${encodePathSegment(childProjectId)}`,
      { signal: options?.signal },
    ),
};
