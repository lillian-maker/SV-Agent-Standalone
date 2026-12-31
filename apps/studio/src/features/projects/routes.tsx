import type { RouteObject } from "react-router-dom";

export const projectsRoutes: RouteObject[] = [
  {
    path: "projects",
    lazy: async () => {
      const mod = await import("./list/ProjectListPage");
      return { Component: mod.ProjectListPage };
    },
  },
  {
    path: "projects/:projectId",
    lazy: async () => {
      const mod = await import("./ProjectsPage");
      return { Component: mod.ProjectsPage };
    },
  },
];
