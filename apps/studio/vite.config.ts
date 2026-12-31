import fs from "node:fs";
import path from "node:path";

import react from "@vitejs/plugin-react";
import { configDefaults, defineConfig } from "vitest/config";

import { createMockApiMiddleware } from "./scripts/mock-api-middleware.mjs";

const productIdentityPath = path.resolve(
  import.meta.dirname,
  "../../config/product-identity.json",
);
const productIdentity = JSON.parse(
  fs.readFileSync(productIdentityPath, "utf-8"),
) as {
  display_name_zh: string;
  display_name_en: string;
  slug: string;
  short_mark: string;
  api_name_suffix: string;
  service_suffix: string;
  description_zh: string;
};

function escapeHtmlAttr(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function productIdentityHtmlPlugin() {
  return {
    name: "product-identity-html",
    transformIndexHtml(html: string) {
      return html
        .replace(
          /<title>.*?<\/title>/,
          `<title>${escapeHtmlAttr(productIdentity.display_name_zh)}</title>`,
        )
        .replace(
          /<meta name="description" content=".*?" \/>/,
          `<meta name="description" content="${escapeHtmlAttr(productIdentity.description_zh)}" />`,
        );
    },
  };
}

const useMocks = process.env.VITE_USE_MOCKS !== "false";

function studioMockServerPlugin() {
  const middleware = createMockApiMiddleware();
  return {
    name: "studio-mock-api",
    configureServer(server: { middlewares: { use: (fn: (req: unknown, res: unknown, next: () => void) => void) => void } }) {
      server.middlewares.use((req, res, next) => {
        void middleware(req, res, next);
      });
    },
  };
}

export default defineConfig({
  base: process.env.VITE_BASE_PATH || "/",
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  plugins: [
    react(),
    productIdentityHtmlPlugin(),
    ...(useMocks ? [studioMockServerPlugin()] : []),
  ],
  define: {
    __PRODUCT_IDENTITY__: JSON.stringify(productIdentity),
  },
  build: {
    // Underscore-prefixed directory avoids colliding with any SPA route (e.g. /assets library).
    assetsDir: "_studio",
    // Emit hidden sourcemaps strictly on demand for bundle analysis/checks; default builds emit zero .map files.
    sourcemap: process.env.STUDIO_BUILD_SOURCEMAP === "hidden" ? "hidden" : false,
  },
  server: {
    host: "0.0.0.0",
    port: Number(process.env.STUDIO_DEV_PORT ?? 15174),
    fs: {
      allow: [path.resolve(import.meta.dirname, "../..")],
    },
    ...(useMocks
      ? {}
      : {
          proxy: {
            "/api": process.env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000",
            "/health": process.env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000",
          },
        }),
  },
  test: {
    environment: "jsdom",
    exclude: [...configDefaults.exclude, "tests/e2e/**", "tests/visual/**"],
    setupFiles: ["./src/test/setup.ts"],
  },
});
