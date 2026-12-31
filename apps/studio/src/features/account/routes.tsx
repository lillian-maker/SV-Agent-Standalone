import type { RouteObject } from "react-router-dom";

export const accountRoutes: RouteObject[] = [
  {
    path: "account",
    lazy: async () => {
      const mod = await import("./AccountPage");
      return { Component: mod.AccountPage };
    },
  },
  {
    path: "account/about",
    lazy: async () => {
      const mod = await import("../system/SystemPage");
      return { Component: mod.SystemPage };
    },
  },
];
