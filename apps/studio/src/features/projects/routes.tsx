import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const projectsRoutes: StudioLazyRoute[] = [
  createLazyRoute("projects", () =>
    import("./list/ProjectListPage").then((mod) => ({ default: mod.ProjectListPage })),
  ),
  createLazyRoute("projects/:projectId", () =>
    import("./workspace/ProjectWorkspacePage").then((mod) => ({
      default: mod.ProjectWorkspacePage,
    })),
  ),
];
