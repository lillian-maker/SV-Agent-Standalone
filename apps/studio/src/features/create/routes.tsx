import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const createRoutes: StudioLazyRoute[] = [
  createLazyRoute("create", () =>
    import("./CreatePage").then((mod) => ({ default: mod.CreatePage })),
  ),
];
