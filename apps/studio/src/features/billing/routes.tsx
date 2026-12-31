import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const billingRoutes: StudioLazyRoute[] = [
  createLazyRoute("billing", () =>
    import("./BillingPage").then((mod) => ({ default: mod.BillingPage })),
  ),
];
