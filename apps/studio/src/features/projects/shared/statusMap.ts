import type { ProjectStreamEvent } from "../../../api/types";
import type { StatusBadgeVariant } from "../../../components/ui/StatusBadge";
import type { Locale } from "../../../i18n/messages";
import type {
  DownstreamInvalidationKind,
  ShotDraftValues,
  ShotListOutput,
  ShotOutput,
  StudioProjectDetailOutput,
  WorkspaceFailureView,
} from "./types";

export interface FailureMessageBundle {
  failShotHeadline: string;
  failShotCreditImpact: string;
  failShotNextAction: string;
  failRateLimitHeadline: string;
  failRateLimitCreditImpact: string;
  failRateLimitNextAction: string;
  failCreditsHeadline: string;
  failCreditsCreditImpact: string;
  failCreditsNextAction: string;
  failFactHeadline: string;
  failFactCreditImpact: string;
  failFactNextAction: string;
  failReconcileHeadline: string;
  failReconcileCreditImpact: string;
  failReconcileNextAction: string;
  failActiveHeadline: string;
  failActiveCreditImpact: string;
  failActiveNextAction: string;
  failShotsIncompleteHeadline: string;
  failShotsIncompleteCreditImpact: string;
  failShotsIncompleteNextAction: string;
  failGateTransitionHeadline: string;
  failGateTransitionCreditImpact: string;
  failGateTransitionNextAction: string;
  failBudgetHeadline: string;
  failBudgetCreditImpact: string;
  failBudgetNextAction: string;
  failStoryboardStaleHeadline: string;
  failStoryboardStaleCreditImpact: string;
  failStoryboardStaleNextAction: string;
  failRunFinishedHeadline: string;
  failRunFinishedCreditImpact: string;
  failRunFinishedNextAction: string;
  failAssetRightsHeadline: string;
  failAssetRightsCreditImpact: string;
  failAssetRightsNextAction: string;
  failWaivedArtifactHeadline: string;
  failWaivedArtifactCreditImpact: string;
  failWaivedArtifactNextAction: string;
  failEnvelopeHeadline: string;
  failEnvelopeCreditImpact: string;
  failEnvelopeNextAction: string;
  failSigningUnavailableHeadline: string;
  failSigningUnavailableCreditImpact: string;
  failSigningUnavailableNextAction: string;
  failUnknownHeadline: string;
  failUnknownCreditImpact: string;
  failUnknownNextAction: string;
}

export function formatCredits(locale: Locale, amount: number | null | undefined): string {
  const safe = typeof amount === "number" && Number.isFinite(amount) ? amount : 0;
  return new Intl.NumberFormat(locale).format(safe);
}

/**
 * G-14 strictly forbids green anywhere: completed/passed states use steel blue ("success"),
 * failures/blocked/reconciliation use coral ("risk"), active/provisional use steel blue ("provisional").
 */
export function getProjectStatusVariant(status: string): StatusBadgeVariant {
  switch (status) {
    case "completed":
    case "succeeded":
      return "success";
    case "running":
    case "awaiting_gate":
    case "generating":
    case "assembling":
      return "provisional";
    case "failed":
    case "reconciling":
    case "pending_reconciliation":
      return "risk";
    default:
      return "neutral";
  }
}

export function getShotStatusVariant(status: string): StatusBadgeVariant {
  switch (status) {
    case "succeeded":
    case "completed":
      return "success";
    case "generating":
    case "regenerating":
    case "queued":
      return "provisional";
    case "failed":
    case "reconciling":
    case "pending_reconciliation":
      return "risk";
    default:
      return "neutral";
  }
}

export function getGateStatusVariant(status: string): StatusBadgeVariant {
  switch (status) {
    case "approved":
      return "success";
    case "awaiting_decision":
      return "provisional";
    case "rejected":
    case "revise":
      return "risk";
    default:
      return "neutral";
  }
}

export function getReviewVerdictVariant(verdict: string): StatusBadgeVariant {
  if (verdict === "pass") return "success";
  if (verdict === "fail") return "risk";
  return "provisional";
}

export function isFactConfirmed(status: string): boolean {
  return status === "confirmed" || status === "locked";
}

export function getEditInvalidationWarning(
  shot: ShotOutput,
  draft: ShotDraftValues,
  hasFinalVideo: boolean,
): DownstreamInvalidationKind {
  const visualChanged =
    draft.visual_prompt.trim() !== shot.visual_prompt.trim() ||
    draft.duration_seconds !== shot.duration_seconds ||
    draft.transition_type !== shot.transition_type;
  const copyChanged =
    draft.voiceover_text.trim() !== shot.voiceover_text.trim() ||
    draft.caption_text.trim() !== shot.caption_text.trim();

  if (!visualChanged && !copyChanged) return "none";

  const hasGeneratedMedia = Boolean(
    shot.clip_url || shot.keyframe_url || shot.status === "succeeded" || hasFinalVideo,
  );
  if (!hasGeneratedMedia) return "none";
  if (visualChanged && copyChanged) return "all_downstream";
  if (copyChanged) return "voiceover_and_final";
  return "shot_and_final";
}

const INTERNAL_NOISE_PATTERNS: RegExp[] = [
  /traceback\s*\(most recent call last\)/i,
  /\bfile\s+"[^"]+",\s+line\s+\d+/i,
  /\bat\s+[A-Za-z0-9_.$]+\s*\([^)]*:\d+:\d+\)/,
  /\b(?:TypeError|ReferenceError|ValueError|RuntimeError|KeyError|HTTPError|Exception):/i,
  /\b(?:tokenhub|pixverse|kling|runway|minimax|openai|bytedance|volcengine|aliyun|seedance)\b/i,
  /\btencent[\s_-]*(?:mps|vod)?\b/i,
  /\btts-l1-v3\b/i,
  /\b(?:cfg|seed)\s*[:=]\s*[\w.-]+/i,
  /成本价|毛利上限|¥\s*0\.025/,
];

export function sanitizeSellerText(raw: string | null | undefined): string | null {
  if (!raw || typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  for (const pattern of INTERNAL_NOISE_PATTERNS) {
    if (pattern.test(trimmed)) return null;
  }
  if (trimmed.includes("\n    at ") || trimmed.length > 220) {
    return null;
  }
  return trimmed;
}

export function classifyWorkspaceFailure(
  errorCode: string | null | undefined,
  rawMessage: string | null | undefined,
  msg: FailureMessageBundle,
  locale: Locale = "zh-CN",
): WorkspaceFailureView {
  const code = (errorCode ?? "UNKNOWN_ERROR").toUpperCase();
  const safeDetail = locale === "en-US" ? null : sanitizeSellerText(rawMessage);

  switch (code) {
    case "SHOT_GENERATION_FAILED":
      return {
        code,
        headline: safeDetail ?? msg.failShotHeadline,
        creditImpact: msg.failShotCreditImpact,
        nextAction: msg.failShotNextAction,
        retryable: true,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "VIDEO_PROVIDER_RATE_LIMITED":
    case "RATE_LIMITED":
      return {
        code,
        headline: safeDetail ?? msg.failRateLimitHeadline,
        creditImpact: msg.failRateLimitCreditImpact,
        nextAction: msg.failRateLimitNextAction,
        retryable: true,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "INSUFFICIENT_CREDITS":
      return {
        code,
        headline: safeDetail ?? msg.failCreditsHeadline,
        creditImpact: msg.failCreditsCreditImpact,
        nextAction: msg.failCreditsNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: true,
      };
    case "FACT_NOT_CONFIRMED":
      return {
        code,
        headline: safeDetail ?? msg.failFactHeadline,
        creditImpact: msg.failFactCreditImpact,
        nextAction: msg.failFactNextAction,
        retryable: false,
        requiresFactConfirm: true,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "SHOT_RECONCILE_REQUIRED":
      return {
        code,
        headline: safeDetail ?? msg.failReconcileHeadline,
        creditImpact: msg.failReconcileCreditImpact,
        nextAction: msg.failReconcileNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "SHOT_SUBMIT_ACTIVE":
      return {
        code,
        headline: safeDetail ?? msg.failActiveHeadline,
        creditImpact: msg.failActiveCreditImpact,
        nextAction: msg.failActiveNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "SHOTS_INCOMPLETE":
      return {
        code,
        headline: safeDetail ?? msg.failShotsIncompleteHeadline,
        creditImpact: msg.failShotsIncompleteCreditImpact,
        nextAction: msg.failShotsIncompleteNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "INVALID_VIDEO_PROJECT_TRANSITION":
      return {
        code,
        headline: safeDetail ?? msg.failGateTransitionHeadline,
        creditImpact: msg.failGateTransitionCreditImpact,
        nextAction: msg.failGateTransitionNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "BUDGET_CAP_EXCEEDED":
    case "PROJECT_BUDGET_EXCEEDED":
      return {
        code,
        headline: safeDetail ?? msg.failBudgetHeadline,
        creditImpact: msg.failBudgetCreditImpact,
        nextAction: msg.failBudgetNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: true,
        requiresBilling: false,
      };
    case "STORYBOARD_STALE":
      return {
        code,
        headline: safeDetail ?? msg.failStoryboardStaleHeadline,
        creditImpact: msg.failStoryboardStaleCreditImpact,
        nextAction: msg.failStoryboardStaleNextAction,
        retryable: false,
        requiresFactConfirm: true,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "RUN_FINISHED":
      return {
        code,
        headline: safeDetail ?? msg.failRunFinishedHeadline,
        creditImpact: msg.failRunFinishedCreditImpact,
        nextAction: msg.failRunFinishedNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "ARTIFACT_WAIVED_NOT_DELIVERABLE":
      return {
        code,
        headline: safeDetail ?? msg.failWaivedArtifactHeadline,
        creditImpact: msg.failWaivedArtifactCreditImpact,
        nextAction: msg.failWaivedArtifactNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "MEDIA_ASSET_RIGHTS_BLOCKED":
      return {
        code,
        headline: safeDetail ?? msg.failAssetRightsHeadline,
        creditImpact: msg.failAssetRightsCreditImpact,
        nextAction: msg.failAssetRightsNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "DELIVERY_ENVELOPE_NOT_READY":
      return {
        code,
        headline: safeDetail ?? msg.failEnvelopeHeadline,
        creditImpact: msg.failEnvelopeCreditImpact,
        nextAction: msg.failEnvelopeNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    case "ACCESS_GUARD_MISCONFIGURED":
      return {
        code,
        headline: safeDetail ?? msg.failSigningUnavailableHeadline,
        creditImpact: msg.failSigningUnavailableCreditImpact,
        nextAction: msg.failSigningUnavailableNextAction,
        retryable: false,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
    default:
      return {
        code,
        headline: safeDetail ?? msg.failUnknownHeadline,
        creditImpact: msg.failUnknownCreditImpact,
        nextAction: msg.failUnknownNextAction,
        retryable: true,
        requiresFactConfirm: false,
        requiresBudgetOverride: false,
        requiresBilling: false,
      };
  }
}

export interface StreamMergeResult<T> {
  next: T;
  needsRefetch: boolean;
}

function readNum(payload: Record<string, unknown>, key: string): number | undefined {
  const value = payload[key];
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function readStr(payload: Record<string, unknown>, key: string): string | undefined {
  const value = payload[key];
  return typeof value === "string" ? value : undefined;
}

function readBool(payload: Record<string, unknown>, key: string): boolean | undefined {
  const value = payload[key];
  return typeof value === "boolean" ? value : undefined;
}

/**
 * Pure server-authoritative reducer for project-level SSE events.
 * Never invents downstream pipeline transitions beyond explicit event fields.
 */
export function applyStreamEventToProject(
  project: StudioProjectDetailOutput | undefined,
  event: ProjectStreamEvent,
): StreamMergeResult<StudioProjectDetailOutput | undefined> {
  if (!project) return { next: project, needsRefetch: true };
  if (event.sequence <= project.latest_event_sequence) {
    return { next: project, needsRefetch: false };
  }
  const needsRefetchGap =
    project.latest_event_sequence > 0 && event.sequence > project.latest_event_sequence + 1;
  const p = event.payload;
  const next: StudioProjectDetailOutput = {
    ...project,
    latest_event_sequence: event.sequence,
    updated_at: event.occurred_at,
  };

  switch (event.event_type) {
    case "project.created": {
      const status = readStr(p, "status");
      if (status) next.status = status;
      break;
    }
    case "gate.awaiting_decision": {
      const gateKey = readStr(p, "gate_key");
      const status = readStr(p, "status") ?? "awaiting_decision";
      if (gateKey) {
        next.gates = next.gates.map((g) =>
          g.gate_key === gateKey
            ? { ...g, status: status as typeof g.status, updated_at: event.occurred_at }
            : g,
        );
        next.status = "awaiting_gate";
      }
      break;
    }
    case "gate.decided": {
      const gateKey = readStr(p, "gate_key");
      const decision = readStr(p, "decision");
      if (gateKey && decision) {
        next.gates = next.gates.map((g) =>
          g.gate_key === gateKey
            ? { ...g, status: decision as typeof g.status, updated_at: event.occurred_at }
            : g,
        );
      }
      break;
    }
    case "shot.generation_started":
    case "shot.regenerating": {
      const reserved = readNum(p, "credits_reserved");
      if (reserved !== undefined) {
        next.credits_reserved = project.credits_reserved + reserved;
      }
      next.status = "running";
      break;
    }
    case "shot.queued": {
      next.status = "running";
      break;
    }
    case "shot.succeeded": {
      const settled = readNum(p, "credits_settled");
      if (settled !== undefined) {
        next.credits_settled = project.credits_settled + settled;
        next.credits_reserved = Math.max(0, project.credits_reserved - settled);
      }
      break;
    }
    case "shot.failed":
    case "shot.cancelled": {
      const released = readNum(p, "credits_released");
      if (released !== undefined) {
        next.credits_released = project.credits_released + released;
        next.credits_reserved = Math.max(0, project.credits_reserved - released);
      }
      break;
    }
    case "assembly.started": {
      next.status = "running";
      break;
    }
    case "assembly.failed": {
      const released = readNum(p, "credits_released");
      if (released !== undefined) {
        next.credits_released = project.credits_released + released;
        next.credits_reserved = Math.max(0, project.credits_reserved - released);
      }
      next.status = "failed";
      next.error_code = readStr(p, "error_code") ?? null;
      break;
    }
    case "review.completed": {
      const released = readNum(p, "credits_released");
      if (released !== undefined && released > 0) {
        next.credits_released = project.credits_released + released;
        next.credits_reserved = Math.max(0, project.credits_reserved - released);
      }
      break;
    }
    case "project.completed": {
      next.status = readStr(p, "status") ?? "completed";
      const totalSettled = readNum(p, "credits_settled_total");
      if (totalSettled !== undefined) {
        next.credits_settled = totalSettled;
        next.credits_reserved = 0;
      }
      if (readStr(p, "envelope_id")) {
        next.delivery_envelope_ready = true;
      }
      next.final_video_url =
        project.final_video_url ?? `/api/v1/video-projects/${encodeURIComponent(project.id)}/artifact`;
      break;
    }
    case "project.cancelled": {
      next.status = "cancelled";
      const releasedTotal = readNum(p, "credits_released_total");
      if (releasedTotal !== undefined) {
        next.credits_released = releasedTotal;
      }
      break;
    }
    default:
      break;
  }

  return { next, needsRefetch: needsRefetchGap };
}

/**
 * Pure reducer applying shot-scoped SSE events while preserving object identity
 * for untouched sibling shots so memoized StoryboardCard instances never re-render.
 */
export function applyStreamEventToShots(
  shotList: ShotListOutput | undefined,
  event: ProjectStreamEvent,
): StreamMergeResult<ShotListOutput | undefined> {
  if (!shotList) {
    return { next: shotList, needsRefetch: event.event_type !== "shot.progress" };
  }
  const p = event.payload;
  const shotId = readStr(p, "shot_id");
  if (!shotId) return { next: shotList, needsRefetch: false };

  const idx = shotList.items.findIndex((item) => item.id === shotId);
  if (idx === -1) {
    return { next: shotList, needsRefetch: true };
  }

  const current = shotList.items[idx];
  let updated: ShotOutput | undefined;

  switch (event.event_type) {
    case "shot.updated": {
      if (current.status === "queued") {
        return { next: shotList, needsRefetch: true };
      }
      const nextPosition = readNum(p, "position") ?? current.position;
      const nextInvalidated = readBool(p, "invalidated_downstream") ?? current.invalidated_downstream;
      updated = {
        ...current,
        position: nextPosition,
        invalidated_downstream: nextInvalidated,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.queued": {
      updated = {
        ...current,
        status: "queued",
        latest_error_code: null,
        latest_user_message: null,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.generation_started": {
      updated = {
        ...current,
        status: "generating",
        current_version: readNum(p, "version") ?? current.current_version,
        latest_error_code: null,
        latest_user_message: null,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.regenerating": {
      updated = {
        ...current,
        status: "generating",
        current_version: readNum(p, "version") ?? current.current_version + 1,
        latest_error_code: null,
        latest_user_message: null,
        invalidated_downstream: false,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.succeeded": {
      updated = {
        ...current,
        status: "succeeded",
        current_version: readNum(p, "version") ?? current.current_version,
        duration_seconds: readNum(p, "duration_seconds") ?? current.duration_seconds,
        keyframe_url: readStr(p, "thumbnail_url") ?? current.keyframe_url,
        credits_used: readNum(p, "credits_settled") ?? current.credits_used,
        invalidated_downstream: false,
        latest_error_code: null,
        latest_user_message: null,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.failed": {
      updated = {
        ...current,
        status: "failed",
        current_version: readNum(p, "version") ?? current.current_version,
        latest_error_code: readStr(p, "error_code") ?? "SHOT_GENERATION_FAILED",
        latest_user_message: sanitizeSellerText(readStr(p, "user_message")),
        credits_used: 0,
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.reconcile_required": {
      updated = {
        ...current,
        status: "reconciling",
        current_version: readNum(p, "version") ?? current.current_version,
        latest_error_code: readStr(p, "reason_code") ?? "SHOT_RECONCILE_REQUIRED",
        updated_at: event.occurred_at,
      };
      break;
    }
    case "shot.cancelled": {
      updated = {
        ...current,
        status: "cancelled",
        current_version: readNum(p, "version") ?? current.current_version,
        credits_used: 0,
        updated_at: event.occurred_at,
      };
      break;
    }
    default:
      return { next: shotList, needsRefetch: false };
  }

  if (!updated) return { next: shotList, needsRefetch: false };
  const nextItems = [...shotList.items];
  nextItems[idx] = updated;
  const totalDuration = nextItems.reduce((sum, item) => sum + item.duration_seconds, 0);
  return {
    next: {
      ...shotList,
      total_duration_seconds: totalDuration,
      items: nextItems,
    },
    needsRefetch: false,
  };
}
