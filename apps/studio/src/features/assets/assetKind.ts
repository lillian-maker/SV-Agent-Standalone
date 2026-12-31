import type { AssetsMessages } from "./messages";

export type NormalizedAssetKind =
  | "final_video"
  | "video_clip"
  | "image"
  | "voiceover_audio"
  | "subtitle_track"
  | "other";

export function normalizeAssetKind(rawKind: string | null | undefined): NormalizedAssetKind {
  const kind = (rawKind ?? "").trim().toLowerCase();
  if (kind === "final_video") return "final_video";
  if (kind === "video_clip" || kind === "clip") return "video_clip";
  if (kind === "keyframe_image" || kind === "thumbnail_image") return "image";
  if (kind === "voiceover_audio") return "voiceover_audio";
  if (kind === "subtitle_track" || kind === "subtitle") return "subtitle_track";
  return "other";
}

export function isVideoAssetKind(rawKind: string | null | undefined): boolean {
  const normalized = normalizeAssetKind(rawKind);
  return normalized === "final_video" || normalized === "video_clip";
}

export function getAssetKindBadge(
  rawKind: string | null | undefined,
  m: AssetsMessages,
): { label: string; isFinal: boolean } {
  const normalized = normalizeAssetKind(rawKind);
  if (normalized === "final_video") return { label: m.badgeFinalVideo, isFinal: true };
  if (normalized === "video_clip") return { label: m.badgeClip, isFinal: false };
  if (normalized === "image") return { label: m.badgeImage, isFinal: false };
  if (normalized === "voiceover_audio") return { label: m.badgeVoiceover, isFinal: false };
  if (normalized === "subtitle_track") return { label: m.badgeSubtitle, isFinal: false };
  return { label: m.badgeOther, isFinal: false };
}
