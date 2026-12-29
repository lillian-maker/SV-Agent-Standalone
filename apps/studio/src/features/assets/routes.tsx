import type { RouteObject } from "react-router-dom";

export const assetsRoutes: RouteObject[] = [
  {
    path: "assets",
    lazy: async () => {
      const mod = await import("./AssetsPage");
      return { Component: mod.AssetsPage };
    },
  },
];
