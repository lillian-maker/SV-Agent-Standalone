import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const MOCKS_ROOT = path.resolve(import.meta.dirname, "../../../docs/product/studio/mocks");
const SESSION_COOKIE_NAME = "sv_studio_mock_session";

function loadMocks() {
  const manifest = JSON.parse(fs.readFileSync(path.join(MOCKS_ROOT, "manifest.json"), "utf-8"));
  const byId = new Map();
  const okByMethodPath = new Map();

  for (const rel of manifest.endpoint_files) {
    const file = JSON.parse(fs.readFileSync(path.join(MOCKS_ROOT, rel), "utf-8"));
    for (const sample of file.samples) {
      byId.set(sample.id, sample);
      const key = `${sample.method.toUpperCase()} ${sample.path}`;
      if (sample.status >= 200 && sample.status < 400 && !okByMethodPath.has(key)) {
        okByMethodPath.set(key, sample);
      }
    }
  }

  const events = JSON.parse(
    fs.readFileSync(path.join(MOCKS_ROOT, manifest.event_sequence_file), "utf-8"),
  );

  return { manifest, byId, okByMethodPath, events };
}

function parseCookies(header) {
  const out = {};
  if (!header || typeof header !== "string") return out;
  for (const part of header.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    const value = part.slice(idx + 1).trim();
    if (key) out[key] = decodeURIComponent(value);
  }
  return out;
}

function isSafeRelativePath(target) {
  if (typeof target !== "string" || !target.startsWith("/") || target.startsWith("//")) {
    return false;
  }
  if (target.includes("\\") || target.includes("://")) return false;
  return true;
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      if (chunks.length === 0) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf-8")));
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function sendJson(res, status, payload, headers = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    ...headers,
  });
  res.end(body);
}

function sendProblem(res, status, payload, headers = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/problem+json; charset=utf-8",
    "Cache-Control": "no-store",
    ...headers,
  });
  res.end(body);
}

function matchPathPattern(pattern, pathname) {
  const patternParts = pattern.split("/");
  const pathParts = pathname.split("/");
  if (patternParts.length !== pathParts.length) return false;
  for (let i = 0; i < patternParts.length; i += 1) {
    const pp = patternParts[i];
    if (pp.startsWith("{") && pp.endsWith("}")) {
      if (!pathParts[i]) return false;
      continue;
    }
    if (pp !== pathParts[i]) return false;
  }
  return true;
}

export function createMockApiMiddleware() {
  const { byId, okByMethodPath, events } = loadMocks();
  const baseSession = byId.get("auth-switch-ok").response;
  const tenants = baseSession.tenants;
  const sessions = new Map();

  function createSession(activeTenantId = tenants[0].tenant_id) {
    const sid = crypto.randomBytes(18).toString("base64url");
    const csrfToken = `csrf_${crypto.randomBytes(12).toString("base64url")}`;
    const record = { sid, activeTenantId, csrfToken };
    sessions.set(sid, record);
    return record;
  }

  function getSession(req) {
    const cookies = parseCookies(req.headers.cookie);
    const sid = cookies[SESSION_COOKIE_NAME];
    if (!sid) return null;
    return sessions.get(sid) ?? null;
  }

  function buildSessionPayload(record) {
    const active = tenants.find((t) => t.tenant_id === record.activeTenantId) ?? tenants[0];
    return {
      user_id: baseSession.user_id,
      display_name: baseSession.display_name,
      email_masked: baseSession.email_masked,
      active_tenant: active,
      tenants,
      expires_at: baseSession.expires_at,
    };
  }

  function requireSession(req, res) {
    const session = getSession(req);
    if (!session) {
      const sample = byId.get("auth-session-err");
      sendProblem(res, sample.status, sample.response);
      return null;
    }
    return session;
  }

  function requireCsrf(req, res, session) {
    const token = req.headers["x-csrf-token"];
    if (!token || token !== session.csrfToken) {
      sendProblem(res, 403, {
        type: "/problems/csrf-token-invalid",
        title: "CSRF verification failed",
        status: 403,
        detail: "Missing or invalid CSRF token.",
        code: "CSRF_TOKEN_INVALID",
        request_id: "req-mock-csrf",
      });
      return false;
    }
    return true;
  }

  return async function mockApiMiddleware(req, res, next) {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    const { pathname, searchParams } = url;
    const method = (req.method ?? "GET").toUpperCase();

    if (!pathname.startsWith("/api/v1/")) {
      next();
      return;
    }

    if (method === "GET" && pathname === "/api/v1/auth/login") {
      const returnTo = searchParams.get("return_to") ?? "/create";
      if (!isSafeRelativePath(returnTo)) {
        const sample = byId.get("auth-login-err");
        sendProblem(res, sample.status, sample.response);
        return;
      }
      const location = `/api/v1/auth/callback?code=mock-code&state=mock-state&return_to=${encodeURIComponent(returnTo)}`;
      res.writeHead(302, { Location: location, "Cache-Control": "no-store" });
      res.end();
      return;
    }

    if (method === "GET" && pathname === "/api/v1/auth/callback") {
      const returnTo = searchParams.get("return_to") ?? "/create";
      const safeTarget = isSafeRelativePath(returnTo) ? returnTo : "/create";
      const session = createSession();
      res.writeHead(302, {
        Location: safeTarget,
        "Set-Cookie": `${SESSION_COOKIE_NAME}=${encodeURIComponent(session.sid)}; HttpOnly; SameSite=Lax; Path=/`,
        "Cache-Control": "no-store",
      });
      res.end();
      return;
    }

    if (method === "GET" && pathname === "/api/v1/auth/session") {
      const session = requireSession(req, res);
      if (!session) return;
      sendJson(res, 200, buildSessionPayload(session));
      return;
    }

    if (method === "GET" && pathname === "/api/v1/auth/csrf") {
      const session = requireSession(req, res);
      if (!session) return;
      const sample = byId.get("auth-csrf-ok").response;
      sendJson(res, 200, {
        csrf_token: session.csrfToken,
        header_name: sample.header_name,
        expires_at: sample.expires_at,
      });
      return;
    }

    if (method === "POST" && pathname === "/api/v1/auth/tenants/switch") {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const body = await readJsonBody(req).catch(() => ({}));
      const targetTenant = tenants.find((t) => t.tenant_id === body.tenant_id);
      if (!targetTenant) {
        const sample = byId.get("auth-switch-err");
        sendProblem(res, sample.status, sample.response);
        return;
      }
      sessions.delete(session.sid);
      const rotated = createSession(targetTenant.tenant_id);
      sendJson(res, 200, buildSessionPayload(rotated), {
        "Set-Cookie": `${SESSION_COOKIE_NAME}=${encodeURIComponent(rotated.sid)}; HttpOnly; SameSite=Lax; Path=/`,
      });
      return;
    }

    if (method === "POST" && pathname === "/api/v1/auth/logout") {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      sessions.delete(session.sid);
      const sample = byId.get("auth-logout-ok");
      sendJson(res, sample.status, sample.response, {
        "Set-Cookie": `${SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0`,
      });
      return;
    }

    if (method === "POST" && pathname === "/api/v1/auth/resource-tickets") {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const body = await readJsonBody(req).catch(() => ({}));
      if (typeof body.resource_path !== "string" || !body.resource_path.startsWith("/api/v1/")) {
        const err = byId.get("resource-ticket-err");
        sendProblem(res, err.status, err.response);
        return;
      }
      const ok = byId.get("resource-ticket-ok");
      sendJson(res, ok.status, {
        resource_path: body.resource_path,
        expires_in_seconds: ok.response.expires_in_seconds,
      });
      return;
    }

    if (method === "GET" && /^\/api\/v1\/video-projects\/[^/]+\/events\/stream$/.test(pathname)) {
      const session = requireSession(req, res);
      if (!session) return;
      const afterQuery = Number(searchParams.get("after_sequence") ?? "0");
      const lastEventHeader = Number(req.headers["last-event-id"] ?? "0");
      const after = Math.max(
        Number.isFinite(afterQuery) ? afterQuery : 0,
        Number.isFinite(lastEventHeader) ? lastEventHeader : 0,
      );
      res.writeHead(200, {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        Connection: "keep-alive",
        "X-Accel-Buffering": "no",
      });
      for (const evt of events.events) {
        if (evt.sequence <= after) continue;
        res.write(
          `id: ${evt.sequence}\nevent: ${evt.event_type}\nretry: 3000\ndata: ${JSON.stringify(evt)}\n\n`,
        );
      }
      res.end();
      return;
    }

    const session = requireSession(req, res);
    if (!session) return;
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      if (!requireCsrf(req, res, session)) return;
    }

    const exact = okByMethodPath.get(`${method} ${pathname}`);
    let matched = exact;
    if (!matched) {
      for (const sample of okByMethodPath.values()) {
        if (sample.method.toUpperCase() === method && matchPathPattern(sample.path, pathname)) {
          matched = sample;
          break;
        }
      }
    }

    if (!matched) {
      sendProblem(res, 404, {
        type: "/problems/not-found",
        title: "Not found",
        status: 404,
        detail: "No mock endpoint registered for this route.",
        code: "NOT_FOUND",
        request_id: "req-mock-404",
      });
      return;
    }

    if (matched.content_type === "application/json") {
      sendJson(res, matched.status, matched.response);
      return;
    }
    res.writeHead(matched.status, {
      "Content-Type": matched.content_type || "text/plain; charset=utf-8",
      "Cache-Control": "no-store",
    });
    res.end(typeof matched.response === "string" ? matched.response : JSON.stringify(matched.response));
  };
}
