import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const assetsRoutes: StudioLazyRoute[] = [
  createLazyRoute("assets", () =>
    import("./AssetsPage").then((mod) => ({ default: mod.AssetsPage })),
  ),
];
