import { encodePathSegment, request } from "./http";
import type {
  ApprovalReplayProjection,
  EvidenceArtifactsProjection,
  MissionControlProjection,
  RequestOptions,
  TaskInboxProjection,
} from "./types";

export const tasksApi = {
  listSvAgentTasks: (options?: RequestOptions) =>
    request<TaskInboxProjection>("/api/v1/tasks", { signal: options?.signal }),
  getSvAgentMissionControl: (taskId: string, options?: RequestOptions) =>
    request<MissionControlProjection>(
      `/api/v1/tasks/${encodePathSegment(taskId)}`,
      { signal: options?.signal },
    ),
  getSvAgentEvidenceArtifacts: (taskId: string, options?: RequestOptions) =>
    request<EvidenceArtifactsProjection>(
      `/api/v1/tasks/${encodePathSegment(taskId)}/artifacts`,
      { signal: options?.signal },
    ),
  getSvAgentApprovalReplay: (taskId: string, options?: RequestOptions) =>
    request<ApprovalReplayProjection>(
      `/api/v1/tasks/${encodePathSegment(taskId)}/replay`,
      { signal: options?.signal },
    ),
};
