import type { RouteObject } from "react-router-dom";

export const createRoutes: RouteObject[] = [
  {
    path: "create",
    lazy: async () => {
      const mod = await import("./CreatePage");
      return { Component: mod.CreatePage };
    },
  },
];
