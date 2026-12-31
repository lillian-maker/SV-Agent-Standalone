import {
  safeSessionGetItem,
  safeSessionRemoveItem,
  safeSessionSetItem,
} from "../../operationRecovery";

export interface WorkspaceUiState {
  selectedShotId: string | null;
  drawerOpen: boolean;
  selectedShotIds: string[];
}

export type InflightActionKind =
  | "generate_all"
  | "generate_shot"
  | "regenerate_shot"
  | "assemble"
  | "budget_override";

export interface WorkspaceInflightRecord {
  action: InflightActionKind;
  idempotencyKey: string;
  shotId?: string;
  startedAt: string;
}

// Keep storage keys strictly free of sensitive terms (token/auth/session/csrf/etc.).
function uiKey(projectId: string): string {
  return `sv.studio.workspace.ui.${projectId}`;
}

function inflightKey(projectId: string): string {
  return `sv.studio.workspace.inflight.${projectId}`;
}

export function readWorkspaceUiState(projectId: string): WorkspaceUiState {
  const raw = safeSessionGetItem(uiKey(projectId));
  if (!raw) {
    return { selectedShotId: null, drawerOpen: false, selectedShotIds: [] };
  }
  try {
    const parsed = JSON.parse(raw) as Partial<WorkspaceUiState>;
    return {
      selectedShotId: typeof parsed.selectedShotId === "string" ? parsed.selectedShotId : null,
      drawerOpen: parsed.drawerOpen === true,
      selectedShotIds: Array.isArray(parsed.selectedShotIds)
        ? parsed.selectedShotIds.filter((id): id is string => typeof id === "string")
        : [],
    };
  } catch {
    return { selectedShotId: null, drawerOpen: false, selectedShotIds: [] };
  }
}

export function writeWorkspaceUiState(projectId: string, state: WorkspaceUiState): void {
  safeSessionSetItem(uiKey(projectId), JSON.stringify(state));
}

export function readWorkspaceInflight(projectId: string): WorkspaceInflightRecord | null {
  const raw = safeSessionGetItem(inflightKey(projectId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<WorkspaceInflightRecord>;
    if (
      typeof parsed.action === "string" &&
      typeof parsed.idempotencyKey === "string" &&
      typeof parsed.startedAt === "string"
    ) {
      return {
        action: parsed.action as InflightActionKind,
        idempotencyKey: parsed.idempotencyKey,
        shotId: typeof parsed.shotId === "string" ? parsed.shotId : undefined,
        startedAt: parsed.startedAt,
      };
    }
    return null;
  } catch {
    return null;
  }
}

export function writeWorkspaceInflight(
  projectId: string,
  record: WorkspaceInflightRecord,
): void {
  safeSessionSetItem(inflightKey(projectId), JSON.stringify(record));
}

export function clearWorkspaceInflight(projectId: string): void {
  safeSessionRemoveItem(inflightKey(projectId));
}
