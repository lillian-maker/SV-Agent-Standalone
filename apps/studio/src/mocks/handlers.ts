import { http, HttpResponse } from "msw";

import {
  ALL_MOCK_SAMPLES,
  findMockSample,
  getMockEventSequence,
  type MockSample,
} from "./dataset";

interface MockTenant {
  tenant_id: string;
  name: string;
  kind: string;
  role: string;
}

interface MockSessionPayload {
  user_id: string;
  display_name: string;
  email_masked: string;
  active_tenant: MockTenant;
  tenants: MockTenant[];
  expires_at: string;
}

interface MockCsrfPayload {
  csrf_token: string;
  header_name: string;
  expires_at: string;
}

const baseSwitch = findMockSample("auth-switch-ok").response as MockSessionPayload;
const baseCsrf = findMockSample("auth-csrf-ok").response as MockCsrfPayload;

let signedIn = false;
let activeTenantId = baseSwitch.tenants[0].tenant_id;
let csrfCounter = 1;
let currentCsrfToken = baseCsrf.csrf_token;

export function resetStudioMockState(options?: { signedIn?: boolean; tenantId?: string }) {
  signedIn = options?.signedIn ?? false;
  activeTenantId = options?.tenantId ?? baseSwitch.tenants[0].tenant_id;
  csrfCounter = 1;
  currentCsrfToken = baseCsrf.csrf_token;
}

export function getStudioMockSessionState() {
  return { signedIn, activeTenantId, currentCsrfToken };
}

function buildSession(): MockSessionPayload {
  const active =
    baseSwitch.tenants.find((t) => t.tenant_id === activeTenantId) ?? baseSwitch.tenants[0];
  return {
    ...baseSwitch,
    active_tenant: active,
  };
}

function problemResponse(sampleId: string) {
  const sample = findMockSample(sampleId);
  return HttpResponse.json(sample.response as Record<string, unknown>, {
    status: sample.status,
    headers: { "Content-Type": sample.content_type },
  });
}

function csrfInvalidResponse() {
  return HttpResponse.json(
    {
      type: "/problems/csrf-token-invalid",
      title: "CSRF verification failed",
      status: 403,
      detail: "Missing or invalid CSRF token.",
      code: "CSRF_TOKEN_INVALID",
      request_id: "req-msw-csrf",
    },
    { status: 403, headers: { "Content-Type": "application/problem+json" } },
  );
}

function toMswPath(openApiPath: string): string {
  return openApiPath.replace(/\{([^}]+)\}/g, ":$1");
}

function buildGenericHandler(sample: MockSample) {
  const method = sample.method.toLowerCase();
  const path = toMswPath(sample.path);
  const responder = ({ request }: { request: Request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (["POST", "PUT", "PATCH", "DELETE"].includes(sample.method.toUpperCase())) {
      if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
        return csrfInvalidResponse();
      }
    }
    if (sample.content_type === "application/json") {
      return HttpResponse.json(sample.response as Record<string, unknown>, {
        status: sample.status,
      });
    }
    return new HttpResponse(
      typeof sample.response === "string" ? sample.response : JSON.stringify(sample.response),
      {
        status: sample.status,
        headers: { "Content-Type": sample.content_type },
      },
    );
  };

  switch (method) {
    case "get":
      return http.get(path, responder);
    case "post":
      return http.post(path, responder);
    case "put":
      return http.put(path, responder);
    case "patch":
      return http.patch(path, responder);
    case "delete":
      return http.delete(path, responder);
    default:
      return null;
  }
}

const handledKeys = new Set([
  "GET /api/v1/auth/session",
  "GET /api/v1/auth/csrf",
  "POST /api/v1/auth/tenants/switch",
  "POST /api/v1/auth/logout",
  "POST /api/v1/auth/resource-tickets",
  "GET /api/v1/video-projects/{project_id}/events/stream",
]);

const genericHandlers = ALL_MOCK_SAMPLES.filter((sample) => {
  const key = `${sample.method.toUpperCase()} ${sample.path}`;
  if (sample.status < 200 || sample.status >= 400) return false;
  if (handledKeys.has(key)) return false;
  handledKeys.add(key);
  return true;
})
  .map(buildGenericHandler)
  .filter((h): h is NonNullable<typeof h> => h !== null);

export const handlers = [
  http.get("/api/v1/auth/session", () => {
    if (!signedIn) return problemResponse("auth-session-err");
    return HttpResponse.json(buildSession());
  }),
  http.get("/api/v1/auth/csrf", () => {
    if (!signedIn) return problemResponse("auth-csrf-err");
    return HttpResponse.json({
      ...baseCsrf,
      csrf_token: currentCsrfToken,
    });
  }),
  http.post("/api/v1/auth/tenants/switch", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const body = (await request.json().catch(() => ({}))) as { tenant_id?: string };
    const next = baseSwitch.tenants.find((t) => t.tenant_id === body.tenant_id);
    if (!next) return problemResponse("auth-switch-err");
    activeTenantId = next.tenant_id;
    csrfCounter += 1;
    currentCsrfToken = `${baseCsrf.csrf_token}_r${csrfCounter}`;
    return HttpResponse.json(buildSession());
  }),
  http.post("/api/v1/auth/logout", ({ request }) => {
    if (!signedIn) return problemResponse("auth-logout-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    signedIn = false;
    const sample = findMockSample("auth-logout-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, {
      status: sample.status,
    });
  }),
  http.post("/api/v1/auth/resource-tickets", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const body = (await request.json().catch(() => ({}))) as { resource_path?: string };
    if (!body.resource_path || !body.resource_path.startsWith("/api/v1/")) {
      return problemResponse("resource-ticket-err");
    }
    const ok = findMockSample("resource-ticket-ok").response as { expires_in_seconds: number };
    return HttpResponse.json({
      resource_path: body.resource_path,
      expires_in_seconds: ok.expires_in_seconds,
    });
  }),
  http.get("/api/v1/video-projects/:projectId/events/stream", ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const url = new URL(request.url);
    const afterQuery = Number(url.searchParams.get("after_sequence") ?? "0");
    const lastId = Number(request.headers.get("Last-Event-ID") ?? "0");
    const after = Math.max(
      Number.isFinite(afterQuery) ? afterQuery : 0,
      Number.isFinite(lastId) ? lastId : 0,
    );
    const seq = getMockEventSequence();
    const body = seq.events
      .filter((evt) => evt.sequence > after)
      .map(
        (evt) =>
          `id: ${evt.sequence}\nevent: ${evt.event_type}\nretry: 3000\ndata: ${JSON.stringify(evt)}\n\n`,
      )
      .join("");
    return new HttpResponse(body, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
      },
    });
  }),
  http.get("/api/v1/media-assets/:assetId/file", ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const isRange = request.headers.has("Range");
    return new HttpResponse(new Uint8Array([0]), {
      status: isRange ? 206 : 200,
      headers: { "Content-Type": "application/octet-stream" },
    });
  }),
  http.get("/api/v1/video-projects/:projectId/artifact", ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const isRange = request.headers.has("Range");
    return new HttpResponse(new Uint8Array([0]), {
      status: isRange ? 206 : 200,
      headers: { "Content-Type": "video/mp4" },
    });
  }),
  http.get("/api/v1/video-projects/:projectId/delivery-bundle", ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const isRange = request.headers.has("Range");
    return new HttpResponse(new Uint8Array([0]), {
      status: isRange ? 206 : 200,
      headers: { "Content-Type": "application/octet-stream" },
    });
  }),
  ...genericHandlers,
];
