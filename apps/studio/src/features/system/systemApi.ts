import { studioApi } from "../../api/studio";
import type { RequestOptions, StudioMetadataOutput } from "../../api/types";

export const STUDIO_APP_VERSION = "0.1.0";

export function isSafeExternalUrl(raw: string | null | undefined): raw is string {
  if (!raw || typeof raw !== "string") return false;
  const trimmed = raw.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

export const systemApi = {
  getMetadata: (options?: RequestOptions): Promise<StudioMetadataOutput> =>
    studioApi.getMetadata(options),
};
