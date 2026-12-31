import { createContext, useContext } from "react";

import type { GlobalTaskItem } from "../components/ui/GlobalTaskBar";

export interface TrackProjectInput {
  projectId: string;
  title: string;
  initialSequence?: number;
}

export interface GlobalTaskContextValue {
  tasks: GlobalTaskItem[];
  trackedProjectId: string | null;
  getTrackedSequence: (projectId: string) => number;
  trackProject: (input: TrackProjectInput) => void;
  untrackProject: (projectId: string) => void;
  upsertTask: (task: GlobalTaskItem) => void;
  dismissTask: (taskId: string) => void;
}

export const GlobalTaskContext = createContext<GlobalTaskContextValue | null>(null);

export function useGlobalTasks(): GlobalTaskContextValue {
  const ctx = useContext(GlobalTaskContext);
  if (!ctx) {
    throw new Error("useGlobalTasks must be used within GlobalTaskProvider");
  }
  return ctx;
}
