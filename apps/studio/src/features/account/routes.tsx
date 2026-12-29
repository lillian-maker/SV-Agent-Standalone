import type { RouteObject } from "react-router-dom";

export const accountRoutes: RouteObject[] = [
  {
    path: "account",
    lazy: async () => {
      const mod = await import("./AccountPage");
      return { Component: mod.AccountPage };
    },
  },
];
