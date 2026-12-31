import fs from "node:fs";
import http from "node:http";
import path from "node:path";

import { createMockApiMiddleware } from "./mock-api-middleware.mjs";

const port = Number(process.env.STUDIO_E2E_PORT ?? 15175);
const distDir = path.resolve(import.meta.dirname, "../dist");
const mockApi = createMockApiMiddleware();

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

const server = http.createServer((req, res) => {
  const url = new URL(req.url ?? "/", `http://127.0.0.1:${port}`);
  if (url.pathname.startsWith("/api/v1/")) {
    void mockApi(req, res, () => {
      res.writeHead(404);
      res.end("Not found");
    });
    return;
  }

  if (url.pathname === "/embed-config.json" && process.env.STUDIO_EMBED_CONFIG_JSON) {
    res.writeHead(200, {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(process.env.STUDIO_EMBED_CONFIG_JSON);
    return;
  }

  const safePath = path.normalize(decodeURIComponent(url.pathname)).replace(/^(\.\.(\/|\\|$))+/, "");
  if (safePath.toLowerCase().endsWith(".map")) {
    res.writeHead(404);
    res.end("Not found");
    return;
  }
  let target = path.join(distDir, safePath === "/" ? "index.html" : safePath);
  const isStaticAssetRequest = safePath.startsWith("/_studio/") || safePath === "/_studio";
  if (!target.startsWith(distDir) || !fs.existsSync(target) || fs.statSync(target).isDirectory()) {
    if (isStaticAssetRequest) {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    target = path.join(distDir, "index.html");
  }
  const ext = path.extname(target).toLowerCase();
  res.writeHead(200, {
    "Content-Type": MIME_TYPES[ext] ?? "application/octet-stream",
    "X-Content-Type-Options": "nosniff",
  });
  fs.createReadStream(target).pipe(res);
});

server.listen(port, "127.0.0.1", () => {
  console.log(`[studio-serve] listening on http://127.0.0.1:${port}`);
});
