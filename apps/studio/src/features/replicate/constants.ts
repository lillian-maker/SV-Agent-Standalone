// 待法务定稿: policy version constant synced with apps/api/app/domain/viral_replication/rights.py
export const VIRAL_REPLICATION_RIGHTS_POLICY_VERSION = "vr-rights-v1";

export const VIRAL_REPLICATION_MECHANISMS = [
  "narrative-transformation",
  "proof-demonstration",
  "experience-pov",
  "attention-grammar",
  "conversion-action",
  "trend-native",
] as const;

export type ViralReplicationMechanism = (typeof VIRAL_REPLICATION_MECHANISMS)[number];

export const MECHANISM_COMPONENTS: Record<ViralReplicationMechanism, readonly string[]> = {
  "narrative-transformation": ["narrative_arc"],
  "proof-demonstration": ["proof_device"],
  "experience-pov": ["experience_pov"],
  "attention-grammar": [
    "hook_trigger",
    "reveal_cadence",
    "caption_cadence",
    "visual_contrast",
    "sonic_timing",
  ],
  "conversion-action": [
    "objection_resolution",
    "promotion_contract",
    "cta_invitation",
    "action_path",
  ],
  "trend-native": [
    "trend_signal_binding",
    "trend_semantic_frame",
    "template_grammar",
    "audio_function",
  ],
};

export const DEFAULT_VIDEO_MIME_TYPES = ["video/mp4", "video/quicktime", "video/webm"] as const;
export const DEFAULT_VIDEO_MAX_BYTES = 200 * 1024 * 1024;
