import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const accountRoutes: StudioLazyRoute[] = [
  createLazyRoute("account", () =>
    import("./AccountPage").then((mod) => ({ default: mod.AccountPage })),
  ),
  createLazyRoute("account/about", () =>
    import("../system/SystemPage").then((mod) => ({ default: mod.SystemPage })),
  ),
];
