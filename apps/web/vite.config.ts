import fs from "node:fs";
import path from "node:path";

import react from "@vitejs/plugin-react";
import { configDefaults, defineConfig } from "vitest/config";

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

export default defineConfig({
  base: process.env.VITE_BASE_PATH || "/ops/",
  plugins: [react(), productIdentityHtmlPlugin()],
  define: {
    __PRODUCT_IDENTITY__: JSON.stringify(productIdentity),
  },
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/api/desktop": "http://localhost:8000",
      "/api": "http://localhost:8000",
      "/health": "http://localhost:8000",
    },
  },
  test: {
    environment: "jsdom",
    exclude: [...configDefaults.exclude, "tests/e2e/**"],
    setupFiles: ["./src/test/setup.ts"],
  },
});
