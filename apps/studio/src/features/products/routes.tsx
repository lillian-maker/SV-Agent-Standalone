import type { RouteObject } from "react-router-dom";

export const productsRoutes: RouteObject[] = [
  {
    path: "products",
    lazy: async () => {
      const mod = await import("./ProductsPage");
      return { Component: mod.ProductsPage };
    },
  },
  {
    path: "products/:productId",
    lazy: async () => {
      const mod = await import("./ProductsPage");
      return { Component: mod.ProductsPage };
    },
  },
];
