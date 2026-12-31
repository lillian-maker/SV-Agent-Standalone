import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const localesRoutes: StudioLazyRoute[] = [
  createLazyRoute("projects/:projectId/locales", () =>
    import("./LocaleDerivationPage").then((mod) => ({ default: mod.LocaleDerivationPage })),
  ),
];
