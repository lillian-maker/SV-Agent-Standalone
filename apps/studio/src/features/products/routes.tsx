import { createLazyRoute, type StudioLazyRoute } from "../../app/routeTypes";

export const productsRoutes: StudioLazyRoute[] = [
  createLazyRoute("products", () =>
    import("./entry").then((mod) => ({ default: mod.ProductsPage })),
  ),
  createLazyRoute("products/:productId", () =>
    import("./entry").then((mod) => ({ default: mod.ProductDetailPage })),
  ),
];
