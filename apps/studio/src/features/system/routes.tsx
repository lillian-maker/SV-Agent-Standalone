import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const systemRoutes: StudioLazyRoute[] = [
  createLazyRoute("system", () =>
    import("./SystemPage").then((mod) => ({ default: mod.SystemPage })),
  ),
];
