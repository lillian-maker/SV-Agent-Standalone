import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import {
  DEFAULT_MAX_BACKOFF_MS,
  pollingIntervalWithBackoff,
  useDocumentHidden,
  useRefetchOnVisible,
} from "../polling/useVisibilityPolling";

const TERMINAL = new Set(["succeeded", "failed", "validation_failed"]);

export { useDocumentHidden };

export function isTerminalJobState(state: string | undefined): boolean {
  return state !== undefined && TERMINAL.has(state);
}

export function jobEventsPollingInterval({
  hidden,
  jobState,
  lastEventType,
  failureCount = 0,
}: {
  hidden: boolean;
  jobState: string | undefined;
  lastEventType: string | undefined;
  failureCount?: number;
}): number | false {
  const active =
    !isTerminalJobState(jobState) && lastEventType !== "dispatch_dead_lettered";
  return pollingIntervalWithBackoff({
    active,
    hidden,
    baseMs: 1_000,
    failureCount,
    maxMs: DEFAULT_MAX_BACKOFF_MS,
  });
}

export function jobPollingInterval({
  pause,
  hidden,
  state,
  failureCount,
}: {
  pause: boolean;
  hidden: boolean;
  state: string | undefined;
  failureCount: number;
}): number | false {
  const active = !pause && !(state && TERMINAL.has(state));
  return pollingIntervalWithBackoff({
    active,
    hidden,
    baseMs: 1_000,
    failureCount,
    maxMs: DEFAULT_MAX_BACKOFF_MS,
  });
}

export function useJobPolling(jobId: string, pause = false) {
  const hidden = useDocumentHidden();
  const query = useQuery({
    queryKey: ["job", jobId],
    queryFn: ({ signal }) => api.getJob(jobId, { signal }),
    enabled: Boolean(jobId) && !hidden && !pause,
    refetchInterval: (q) =>
      jobPollingInterval({
        pause,
        hidden,
        state: q.state.data?.state,
        failureCount: q.state.fetchFailureCount,
      }),
  });
  const active =
    Boolean(jobId) && !pause && !isTerminalJobState(query.data?.state);
  useRefetchOnVisible(hidden, active, () => {
    void query.refetch();
  });
  return query;
}
