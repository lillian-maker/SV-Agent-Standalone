import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const batchRoutes: StudioLazyRoute[] = [
  createLazyRoute("batches", () =>
    import("./BatchListPage").then((mod) => ({ default: mod.BatchListPage })),
  ),
  createLazyRoute("batches/:batchId", () =>
    import("./BatchDetailPage").then((mod) => ({ default: mod.BatchDetailPage })),
  ),
];
