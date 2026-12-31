import { matchPath } from "react-router-dom";

import type { GlobalTaskItem } from "../components/ui/GlobalTaskBar";

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/**
 * Filter out background task cards for the project currently open in the workspace,
 * since ProjectWorkspacePage already displays inline status and failure banners.
 */
export function filterVisibleGlobalTasks(
  tasks: GlobalTaskItem[],
  pathname: string,
): GlobalTaskItem[] {
  const match = matchPath({ path: "/projects/:projectId", end: true }, pathname);
  const rawProjectId = match?.params.projectId;
  if (!rawProjectId) return tasks;
  const activeProjectId = safeDecode(rawProjectId);
  return tasks.filter((task) => task.projectId !== activeProjectId);
}
