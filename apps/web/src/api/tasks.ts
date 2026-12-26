import { encodePathSegment, request } from "./http";
import type {
  ApprovalReplayProjection,
  EvidenceArtifactsProjection,
  MissionControlProjection,
  RequestOptions,
  TaskInboxProjection,
} from "./types";

export interface ApprovalReplayQueryParams {
  after_sequence?: number;
  through_sequence?: number;
  limit?: number;
}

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
  getSvAgentApprovalReplay: (
    taskId: string,
    options?: RequestOptions & ApprovalReplayQueryParams,
  ) => {
    const query = new URLSearchParams();
    if (options?.after_sequence !== undefined) {
      query.set("after_sequence", String(options.after_sequence));
    }
    if (options?.through_sequence !== undefined) {
      query.set("through_sequence", String(options.through_sequence));
    }
    if (options?.limit !== undefined) {
      query.set("limit", String(options.limit));
    }
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return request<ApprovalReplayProjection>(
      `/api/v1/tasks/${encodePathSegment(taskId)}/replay${suffix}`,
      { signal: options?.signal },
    );
  },
};
