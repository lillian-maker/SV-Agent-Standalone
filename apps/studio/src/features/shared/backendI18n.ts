import type { Locale } from "../../i18n/messages";
import { pluralEn } from "./pluralize";

export interface ReviewCheckLike {
  key: string;
  label: string;
  detail: string;
  status: string;
}

export interface ReviewCheckContext {
  targetDurationSeconds?: number | null;
}

interface CheckCopy {
  label: string;
  pass: string;
  warn: string;
  fail: string;
}

const REVIEW_CHECK_EN_MAP: Record<string, CheckCopy> = {
  duration_tolerance: {
    label: "Final duration within target",
    pass: "Duration matches the target specification.",
    warn: "Duration is slightly outside the target specification.",
    fail: "Final duration does not meet the target specification.",
  },
  duration: {
    label: "Final duration within target",
    pass: "Duration matches the target specification.",
    warn: "Duration is slightly outside the target specification.",
    fail: "Final duration does not meet the target specification.",
  },
  fact_traceability: {
    label: "Selling point traceability",
    pass: "All voiceover lines and captions trace to confirmed selling points.",
    warn: "Some lines need selling point review.",
    fail: "Some voiceover lines or captions are missing confirmed selling point references.",
  },
  artifact_present: {
    label: "Final video artifact present",
    pass: "Playable final video file is ready.",
    warn: "Final video file requires verification.",
    fail: "Final video file is missing.",
  },
  artifact_sha256: {
    label: "File integrity verified",
    pass: "Final video checksum matches the recorded fingerprint.",
    warn: "File checksum could not be fully confirmed.",
    fail: "Final video checksum verification failed.",
  },
  failed_steps: {
    label: "Pipeline step completion",
    pass: "No failed generation steps remain.",
    warn: "Some steps required recovery during generation.",
    fail: "One or more generation steps failed.",
  },
  audio_present: {
    label: "Audio track present",
    pass: "Voiceover audio track is included.",
    warn: "Audio track requires review.",
    fail: "Audio track is missing.",
  },
  audio_not_truncated: {
    label: "Audio completeness",
    pass: "Audio track runs through the full video duration.",
    warn: "Audio track may end slightly early.",
    fail: "Audio track appears truncated.",
  },
  subtitles: {
    label: "Captions included",
    pass: "Captions are present and aligned with the video.",
    warn: "Caption timing may need a quick review.",
    fail: "Captions are missing or invalid.",
  },
  quality_available: {
    label: "Audio quality check available",
    pass: "Audio quality metrics were evaluated.",
    warn: "Audio quality check was partially available.",
    fail: "Audio quality metrics are unavailable.",
  },
  peak_level: {
    label: "Audio peak level",
    pass: "Peak loudness stays within the safe range.",
    warn: "Peak loudness is close to the limit.",
    fail: "Audio peak level exceeds the safe range.",
  },
  fast_mode_silent: {
    label: "Audio mode check",
    pass: "Audio configuration matches the selected mode.",
    warn: "Audio configuration differs from the selected mode.",
    fail: "Audio configuration failed mode verification.",
  },
  silence_ratio: {
    label: "Silence ratio",
    pass: "Silence ratio is within the expected range.",
    warn: "Silence ratio is slightly higher than usual.",
    fail: "Video contains too much silence.",
  },
  black_frames: {
    label: "Black frame check",
    pass: "No unexpected black frames detected.",
    warn: "Brief dark frames detected; please preview.",
    fail: "Unexpected black frames detected.",
  },
  receipts_present: {
    label: "Verification records present",
    pass: "Required production records are attached.",
    warn: "Some optional records are not attached.",
    fail: "Required production records are missing.",
  },
  receipts_redacted: {
    label: "Seller-safe record redaction",
    pass: "Delivery records exclude internal details.",
    warn: "Delivery records should be reviewed before sharing.",
    fail: "Internal details detected in delivery records.",
  },
  shots_complete: {
    label: "Shot completion",
    pass: "All planned shots are completed.",
    warn: "Shot completion requires review.",
    fail: "Some planned shots are incomplete.",
  },
  voiceover_present: {
    label: "Voiceover present",
    pass: "Voiceover track is attached.",
    warn: "Voiceover track requires review.",
    fail: "Voiceover track is missing.",
  },
  lip_sync_alignment: {
    label: "Lip-sync alignment",
    pass: "Lip movement aligns with the voiceover track.",
    warn: "Minor lip-sync offset detected.",
    fail: "Lip-sync alignment failed verification.",
  },
  translation_fact_consistency: {
    label: "Translated selling point consistency",
    pass: "Translated copy matches confirmed selling points.",
    warn: "Translated copy needs a quick check.",
    fail: "Translated copy diverges from confirmed selling points.",
  },
  talent_rights_valid: {
    label: "Talent rights valid",
    pass: "Talent usage authorization is valid.",
    warn: "Talent usage authorization is nearing review.",
    fail: "Talent usage authorization is missing or expired.",
  },
};

export function localizeReviewCheck(
  check: ReviewCheckLike,
  locale: Locale,
  ctx?: ReviewCheckContext,
): { label: string; detail: string } {
  if (locale !== "en-US") {
    return { label: check.label, detail: check.detail };
  }

  const key = (check.key ?? "").trim().toLowerCase();
  const status = (check.status ?? "").trim().toLowerCase();
  const mapped = REVIEW_CHECK_EN_MAP[key];

  if (!mapped) {
    return {
      label: "Technical quality check",
      detail:
        status === "pass"
          ? "Passed verification."
          : status === "warn"
            ? "Passed with a review note."
            : "Requires attention before delivery.",
    };
  }

  if (
    (key === "duration_tolerance" || key === "duration") &&
    status === "pass" &&
    typeof ctx?.targetDurationSeconds === "number" &&
    Number.isFinite(ctx.targetDurationSeconds) &&
    ctx.targetDurationSeconds > 0
  ) {
    return {
      label: mapped.label,
      detail: `Matches the target duration (${ctx.targetDurationSeconds}s).`,
    };
  }

  return {
    label: mapped.label,
    detail: status === "pass" ? mapped.pass : status === "warn" ? mapped.warn : mapped.fail,
  };
}

export interface DeliveryProducerLike {
  producer_role_label?: string | null;
  stage_id?: string | null;
  schema_ver?: string | null;
}

export interface ProducerRoleLabels {
  defaultRole: string;
  fallbackRole: string;
}

export function localizeProducerRole(
  envelope: DeliveryProducerLike,
  locale: Locale,
  labels: ProducerRoleLabels,
): string {
  if (locale !== "en-US") {
    return envelope.producer_role_label?.trim() || labels.fallbackRole;
  }
  if (
    envelope.stage_id === "STG-05" ||
    envelope.schema_ver === "video-delivery-envelope.v1"
  ) {
    return labels.defaultRole;
  }
  return labels.fallbackRole;
}

export function localizeEstimateBreakdownLabel(
  item: { item_key: string; label: string },
  locale: Locale,
): string {
  if (locale !== "en-US") {
    return item.label;
  }
  const key = (item.item_key ?? "").trim().toLowerCase();
  if (key === "shots") {
    return "Shot generation";
  }
  if (key === "assembly_voiceover") {
    return "Assembly, voiceover & captions";
  }
  return "Additional generation step";
}

const TRANSITION_EN_MAP: Record<string, string> = {
  none: "No transition",
  fade: "Fade",
  dissolve: "Soft dissolve",
  wipe_left: "Wipe left",
  slide_left: "Slide left",
};

export function localizeTransitionLabel(
  item: { key: string; label: string },
  locale: Locale,
): string {
  if (locale !== "en-US") {
    return item.label;
  }
  const key = (item.key ?? "").trim().toLowerCase();
  return TRANSITION_EN_MAP[key] ?? "Standard transition";
}

const QUALITY_TIER_EN_MAP: Record<string, string> = {
  standard: "Standard quality",
  high: "High quality",
};

export function localizeQualityTierLabel(
  item: { key: string; label: string },
  locale: Locale,
): string {
  if (locale !== "en-US") {
    return item.label;
  }
  const key = (item.key ?? "").trim().toLowerCase();
  return QUALITY_TIER_EN_MAP[key] ?? "Standard quality";
}

const VOICE_EN_MAP: Record<string, string> = {
  "voice-warm-zh-1": "Warm female voice (zh-CN)",
};

export function localizeVoiceLabel(
  item: { id: string; label: string; language?: string | null },
  locale: Locale,
): string {
  if (locale !== "en-US") {
    return item.label;
  }
  const mapped = VOICE_EN_MAP[item.id];
  if (mapped) {
    return mapped;
  }
  if (item.language && item.language.trim()) {
    return `Voice option (${item.language.trim()})`;
  }
  return "Default voice";
}

export function localizeKnownUnknowns(
  items: readonly string[],
  locale: Locale,
): string[] {
  if (locale !== "en-US") {
    return [...items];
  }
  if (items.length === 0) {
    return [];
  }
  const count = items.length;
  const noteWord = pluralEn(count, "note", "notes");
  const beVerb = count === 1 ? "is" : "are";
  return [
    `${count} server verification ${noteWord} ${beVerb} currently available in Chinese only. Review confirmed selling points before publishing.`,
  ];
}
