import type { RouteObject } from "react-router-dom";

export const billingRoutes: RouteObject[] = [
  {
    path: "billing",
    lazy: async () => {
      const mod = await import("./BillingPage");
      return { Component: mod.BillingPage };
    },
  },
];
