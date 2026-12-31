export type ProjectStatusBadgeKind = "success" | "risk" | "neutral";

export type ProjectStatusLabelKey =
  | "statusCompleted"
  | "statusPartialFailure"
  | "statusFailed"
  | "statusBlocked"
  | "statusRunning"
  | "statusAwaitingGate"
  | "statusCancelled"
  | "statusReconciling"
  | "statusDraft";

export interface ProjectStatusBadgeInput {
  status: string;
  completed_shot_count: number;
  shot_count: number;
}

export interface ProjectStatusBadgeMeta {
  labelKey: ProjectStatusLabelKey;
  kind: ProjectStatusBadgeKind;
  isPartialFailure: boolean;
}

export function resolveProjectStatusBadge({
  status,
  completed_shot_count,
  shot_count,
}: ProjectStatusBadgeInput): ProjectStatusBadgeMeta {
  const isPartialFailure =
    status === "failed" &&
    Number.isFinite(completed_shot_count) &&
    Number.isFinite(shot_count) &&
    shot_count > 0 &&
    completed_shot_count > 0 &&
    completed_shot_count < shot_count;

  if (isPartialFailure) {
    return {
      labelKey: "statusPartialFailure",
      kind: "risk",
      isPartialFailure: true,
    };
  }

  switch (status) {
    case "completed":
      return { labelKey: "statusCompleted", kind: "success", isPartialFailure: false };
    case "failed":
      return { labelKey: "statusFailed", kind: "risk", isPartialFailure: false };
    case "blocked":
      return { labelKey: "statusBlocked", kind: "risk", isPartialFailure: false };
    case "running":
      return { labelKey: "statusRunning", kind: "neutral", isPartialFailure: false };
    case "awaiting_gate":
      return { labelKey: "statusAwaitingGate", kind: "neutral", isPartialFailure: false };
    case "cancelled":
      return { labelKey: "statusCancelled", kind: "neutral", isPartialFailure: false };
    case "pending_reconciliation":
      return { labelKey: "statusReconciling", kind: "neutral", isPartialFailure: false };
    default:
      return { labelKey: "statusDraft", kind: "neutral", isPartialFailure: false };
  }
}
