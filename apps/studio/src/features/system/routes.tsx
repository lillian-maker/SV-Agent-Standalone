import type { RouteObject } from "react-router-dom";

export const systemRoutes: RouteObject[] = [
  {
    path: "system",
    lazy: async () => {
      const mod = await import("./SystemPage");
      return { Component: mod.SystemPage };
    },
  },
];
