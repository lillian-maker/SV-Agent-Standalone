import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const replicateRoutes: StudioLazyRoute[] = [
  createLazyRoute("replications", () =>
    import("./ReplicateListPage").then((mod) => ({ default: mod.ReplicateListPage })),
  ),
  createLazyRoute("replications/:jobId", () =>
    import("./ReplicateDetailPage").then((mod) => ({ default: mod.ReplicateDetailPage })),
  ),
];
