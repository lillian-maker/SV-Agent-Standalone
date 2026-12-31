import type { RouteObject } from "react-router-dom";

export const projectsRoutes: RouteObject[] = [
  {
    path: "projects",
    lazy: async () => {
      const mod = await import("./ProjectsPage");
      return { Component: mod.ProjectsPage };
    },
  },
  {
    path: "projects/:projectId",
    lazy: async () => {
      const mod = await import("./workspace/ProjectWorkspacePage");
      return { Component: mod.ProjectWorkspacePage };
    },
  },
];
