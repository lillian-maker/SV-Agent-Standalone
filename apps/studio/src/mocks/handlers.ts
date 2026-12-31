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
  resetStoryboardMockFlow();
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

interface IdempotencyRule {
  pattern: RegExp;
  status: 400 | 422;
  code: "INVALID_REQUEST" | "REQUEST_VALIDATION_FAILED";
  skipWhenDryRun?: boolean;
}

/**
 * Authoritative backend-verified Idempotency-Key requirements (Q5 -> B):
 * - 23 FastAPI required Header(alias="Idempotency-Key", min_length=1, max_length=255)
 *   routes return 422 REQUEST_VALIDATION_FAILED via problems.py:validation_problem_handler.
 * - 2 studio_batches routes manually validated via _require_idempotency_key return
 *   400 INVALID_REQUEST.
 * - POST /api/v1/video-projects/{id}/shots (create_project_shot) is intentionally omitted
 *   here until W4-FIX2 makes it optional on the backend.
 */
const REQUIRED_IDEMPOTENCY_POST_RULES: IdempotencyRule[] = [
  { pattern: /^\/api\/v1\/product-imports$/, status: 422, code: "REQUEST_VALIDATION_FAILED" },
  {
    pattern: /^\/api\/v1\/products\/[^/]+\/promotion-facts$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/products\/[^/]+\/script-generations$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/scripts\/[^/]+\/versions\/[^/]+\/storyboards$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/storyboards\/[^/]+\/approval-events$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/scripts\/[^/]+\/versions\/[^/]+\/derive$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  { pattern: /^\/api\/v1\/viral-replications$/, status: 422, code: "REQUEST_VALIDATION_FAILED" },
  {
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/decompose$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/contract\/freeze$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/adapt$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/viral-replications\/[^/]+\/create-project$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  { pattern: /^\/api\/v1\/studio\/intents$/, status: 422, code: "REQUEST_VALIDATION_FAILED" },
  {
    pattern: /^\/api\/v1\/studio\/storyboard-generations$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/studio\/video-projects$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/budget-override$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/generate-all$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/[^/]+\/generate$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/shots\/[^/]+\/regenerate$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/video-projects\/[^/]+\/assemble$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/studio\/media-assets\/[^/]+\/reuse$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/products\/[^/]+\/fact-translations\/generate$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/products\/[^/]+\/fact-translations\/[^/]+\/confirm$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
  },
  {
    pattern: /^\/api\/v1\/studio\/video-projects\/[^/]+\/derive-locales$/,
    status: 422,
    code: "REQUEST_VALIDATION_FAILED",
    skipWhenDryRun: true,
  },
  { pattern: /^\/api\/v1\/studio\/batches$/, status: 400, code: "INVALID_REQUEST" },
  {
    pattern: /^\/api\/v1\/studio\/video-projects\/[^/]+\/derive-aspect-ratios$/,
    status: 400,
    code: "INVALID_REQUEST",
    skipWhenDryRun: true,
  },
];

async function checkRequiredIdempotencyKey(request: Request): Promise<Response | null> {
  if (request.method.toUpperCase() !== "POST") return null;
  let pathname = "";
  try {
    pathname = new URL(request.url, "http://localhost").pathname;
  } catch {
    return null;
  }
  const rule = REQUIRED_IDEMPOTENCY_POST_RULES.find((item) => item.pattern.test(pathname));
  if (!rule) return null;
  if (rule.skipWhenDryRun) {
    try {
      const cloned = (await request.clone().json()) as { dry_run?: boolean };
      if (cloned?.dry_run === true) return null;
    } catch {
      // fall through to key validation
    }
  }
  const key = request.headers.get("Idempotency-Key");
  if (key && key.trim().length > 0 && key.trim().length <= 255) return null;
  if (rule.status === 400) {
    return HttpResponse.json(
      {
        type: "/problems/invalid_request",
        title: "Idempotency-Key required",
        status: 400,
        detail: "Idempotency-Key header is required for this operation.",
        code: "INVALID_REQUEST",
        request_id: "req-msw-idem-400",
      },
      { status: 400, headers: { "Content-Type": "application/problem+json" } },
    );
  }
  return HttpResponse.json(
    {
      type: "/problems/request-validation",
      title: "Request validation failed",
      status: 422,
      detail: "The request body or parameters are invalid.",
      code: "REQUEST_VALIDATION_FAILED",
      request_id: "req-msw-idem-422",
      errors: [
        {
          type: "missing",
          loc: ["header", "Idempotency-Key"],
          msg: "Field required",
        },
      ],
    },
    { status: 422, headers: { "Content-Type": "application/problem+json" } },
  );
}

function toMswPath(openApiPath: string): string {
  return openApiPath.replace(/\{([^}]+)\}/g, ":$1");
}

function buildGenericHandler(sample: MockSample) {
  const method = sample.method.toLowerCase();
  const path = toMswPath(sample.path);
  const responder = async ({ request }: { request: Request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (["POST", "PUT", "PATCH", "DELETE"].includes(sample.method.toUpperCase())) {
      if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
        return csrfInvalidResponse();
      }
      const idemError = await checkRequiredIdempotencyKey(request);
      if (idemError) return idemError;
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
  "POST /api/v1/studio/storyboard-generations",
  "GET /api/v1/studio/storyboard-generations/{job_id}",
  "POST /api/v1/storyboards/{storyboard_id}/approval-events",
  "POST /api/v1/studio/video-projects",
  "GET /api/v1/studio/video-projects/{project_id}",
  "GET /api/v1/video-projects/{project_id}/shots",
  "GET /api/v1/video-projects/{project_id}/review",
  "GET /api/v1/video-projects/{project_id}/delivery-envelope",
  "POST /api/v1/credits/estimate",
  "POST /api/v1/studio/video-projects/{project_id}/derive-locales",
  "POST /api/v1/studio/video-projects/{project_id}/derive-aspect-ratios",
  "PUT /api/v1/studio/video-projects/{project_id}/ai-disclosure",
]);

interface MockStoryboardJob {
  job_id: string;
  project_id: string;
  product_id: string;
  storyboard_id: string;
  target_duration_seconds: 15 | 30;
  aspect_ratio: "9:16" | "16:9" | "1:1";
  language: "zh-CN" | "en";
  poll_count: number;
  state: "queued" | "succeeded" | "failed";
  error_code?: string | null;
  confirmed_facts: Array<{ fact_id: string; claim: string; status: "confirmed" | "locked" | "rejected" }>;
  approval_status: "unreviewed" | "approved" | "rejected" | "stale";
  created_at: string;
  updated_at: string;
}

const mockStoryboardJobs = new Map<string, MockStoryboardJob>();
const mockDynamicProjects = new Map<string, Record<string, unknown>>();
const mockDynamicShots = new Map<string, Array<Record<string, unknown>>>();
const mockPromotedByDraft = new Map<string, string>();

export function resetStoryboardMockFlow() {
  mockStoryboardJobs.clear();
  mockDynamicProjects.clear();
  mockDynamicShots.clear();
  mockPromotedByDraft.clear();
}

function buildMockDynamicProjectDetail(input: {
  id: string;
  productId: string;
  productTitle: string | null;
  title: string;
  storyboardId: string | null;
  latestStoryboardJobId: string | null;
  latestStoryboardId: string | null;
  targetDurationSeconds: 15 | 30;
  aspectRatio: "9:16" | "16:9" | "1:1";
  gates: Array<{ gate_key: string; status: string; updated_at: string | null }>;
  now: string;
}): Record<string, unknown> {
  return {
    id: input.id,
    title: input.title,
    status: "draft",
    target_duration_seconds: input.targetDurationSeconds,
    aspect_ratio: input.aspectRatio,
    storyboard_id: input.storyboardId,
    latest_storyboard_job_id: input.latestStoryboardJobId,
    latest_storyboard_id: input.latestStoryboardId,
    promoted_to_project_id: null,
    product_id: input.productId,
    product_title: input.productTitle,
    fast_mode: false,
    is_archived: false,
    is_legacy_single_clip: false,
    gates: input.gates,
    credits_reserved: 0,
    credits_settled: 0,
    credits_released: 0,
    provisional: true,
    latest_event_sequence: 0,
    final_video_url: null,
    delivery_envelope_ready: false,
    context_pointers: {
      tenant_id: activeTenantId,
      scope_id: null,
      matter_id: null,
      case_id: null,
      metric_version: null,
    },
    error_code: null,
    created_at: input.now,
    updated_at: input.now,
  };
}

function buildMockStoryboardPreview(job: MockStoryboardJob) {
  const staleIds = job.confirmed_facts
    .filter((f) => f.status === "rejected")
    .map((f) => f.fact_id);
  const effectiveStatus = staleIds.length > 0 ? "stale" : job.approval_status;
  const baseDur = job.target_duration_seconds === 30 ? 6 : 3;
  const shots = Array.from({ length: 5 }, (_, idx) => {
    const fact = job.confirmed_facts[idx % job.confirmed_facts.length];
    return {
      position: idx + 1,
      phase_key: idx === 0 ? "hook" : idx === 4 ? "cta" : "proof",
      duration_seconds: baseDur,
      visual_prompt: `Product showcase frame ${idx + 1}`,
      voiceover_text: fact?.claim ?? "",
      caption_text: fact?.claim ?? "",
      bound_facts: fact
        ? [{ fact_id: fact.fact_id, claim: fact.claim, status: fact.status }]
        : [],
    };
  });
  return {
    id: job.storyboard_id,
    product_id: job.product_id,
    language: job.language,
    target_duration_seconds: job.target_duration_seconds,
    titles: ["Product Showcase"],
    approval_status: effectiveStatus,
    stale_fact_ids: staleIds,
    shots,
    created_at: job.created_at,
  };
}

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
  http.get("/api/v1/video-projects/:projectId/events/stream", ({ params, request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const projectId = String(params.projectId ?? "");
    if (mockDynamicProjects.has(projectId)) {
      const encoder = new TextEncoder();
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(encoder.encode(": heartbeat\n\n"));
        },
      });
      return new HttpResponse(stream, {
        status: 200,
        headers: {
          "Content-Type": "text/event-stream; charset=utf-8",
          "Cache-Control": "no-cache, no-transform",
        },
      });
    }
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
  http.post("/api/v1/studio/storyboard-generations", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const idemError = await checkRequiredIdempotencyKey(request);
    if (idemError) return idemError;
    const body = (await request.json().catch(() => ({}))) as {
      product_id?: string;
      project_id?: string | null;
      target_duration_seconds?: 15 | 30;
      aspect_ratio?: "9:16" | "16:9" | "1:1";
      language?: "zh-CN" | "en";
    };
    const now = new Date().toISOString();
    const productId = body.product_id ?? "10000000-0000-4000-8000-000000000001";
    const projectId = body.project_id ?? `draft-${mockStoryboardJobs.size + 1}`;
    const existingPromoted = mockPromotedByDraft.get(projectId);
    if (existingPromoted) {
      return HttpResponse.json(
        {
          type: "/problems/draft-already-promoted",
          title: "Draft already promoted",
          status: 409,
          detail: "Draft project already promoted.",
          code: "DRAFT_PROJECT_ALREADY_PROMOTED",
          request_id: "req-msw-promoted",
          promoted_to_project_id: existingPromoted,
        },
        { status: 409, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    const jobId = `sbjob-${Date.now()}-${mockStoryboardJobs.size + 1}`;
    const storyboardId = `sb-${Date.now()}-${mockStoryboardJobs.size + 1}`;
    const job: MockStoryboardJob = {
      job_id: jobId,
      project_id: projectId,
      product_id: productId,
      storyboard_id: storyboardId,
      target_duration_seconds: body.target_duration_seconds === 30 ? 30 : 15,
      aspect_ratio: body.aspect_ratio ?? "9:16",
      language: body.language === "en" ? "en" : "zh-CN",
      poll_count: 0,
      state: "queued",
      confirmed_facts: [
        { fact_id: "fact-mock-1", claim: "Confirmed selling point", status: "confirmed" },
      ],
      approval_status: "unreviewed",
      created_at: now,
      updated_at: now,
    };
    mockStoryboardJobs.set(jobId, job);
    mockDynamicProjects.set(
      projectId,
      buildMockDynamicProjectDetail({
        id: projectId,
        productId,
        productTitle: "Product",
        title: "Product",
        storyboardId: null,
        latestStoryboardJobId: jobId,
        latestStoryboardId: null,
        targetDurationSeconds: job.target_duration_seconds,
        aspectRatio: job.aspect_ratio,
        gates: [
          { gate_key: "script", status: "pending", updated_at: null },
          { gate_key: "keyframes", status: "pending", updated_at: null },
          { gate_key: "clips", status: "pending", updated_at: null },
          { gate_key: "final", status: "pending", updated_at: null },
        ],
        now,
      }),
    );
    mockDynamicShots.set(projectId, []);
    return HttpResponse.json(
      {
        job_id: jobId,
        project_id: projectId,
        product_id: productId,
        state: "queued",
        storyboard_id: null,
        credits_charged: 0,
        provisional: true,
        error_code: null,
        error_message: null,
        created_at: now,
        updated_at: now,
      },
      { status: 202 },
    );
  }),
  http.get("/api/v1/studio/storyboard-generations/:jobId", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const jobId = String(params.jobId ?? "");
    const job = mockStoryboardJobs.get(jobId);
    if (!job) {
      const sample = findMockSample("studio-storyboard-generation-detail-ok");
      return HttpResponse.json(sample.response as Record<string, unknown>, {
        status: sample.status,
      });
    }
    job.poll_count += 1;
    if (job.state === "queued" && job.poll_count >= 1) {
      job.state = "succeeded";
      job.updated_at = new Date().toISOString();
    }
    return HttpResponse.json({
      job_id: job.job_id,
      project_id: job.project_id,
      product_id: job.product_id,
      state: job.state,
      storyboard_id: job.state === "succeeded" ? job.storyboard_id : null,
      credits_charged: 0,
      provisional: true,
      error_code: job.error_code ?? null,
      error_message: null,
      storyboard: job.state === "succeeded" ? buildMockStoryboardPreview(job) : null,
      created_at: job.created_at,
      updated_at: job.updated_at,
    });
  }),
  http.post("/api/v1/storyboards/:storyboardId/approval-events", async ({ params, request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const idemError = await checkRequiredIdempotencyKey(request);
    if (idemError) return idemError;
    const sbId = String(params.storyboardId ?? "");
    const job = [...mockStoryboardJobs.values()].find((item) => item.storyboard_id === sbId);
    const body = (await request.json().catch(() => ({}))) as { decision?: "approved" | "rejected" };
    if (job) {
      const preview = buildMockStoryboardPreview(job);
      if (body.decision === "approved" && preview.approval_status === "stale") {
        return HttpResponse.json(
          {
            type: "/problems/storyboard-approval-stale",
            title: "Storyboard stale",
            status: 409,
            detail: "Selling points changed.",
            code: "STORYBOARD_APPROVAL_STALE",
            request_id: "req-msw-stale",
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      job.approval_status = body.decision === "rejected" ? "rejected" : "approved";
    }
    return HttpResponse.json(
      {
        id: `appr-${sbId}`,
        storyboard_id: sbId,
        decision: body.decision ?? "approved",
        created_at: new Date().toISOString(),
      },
      { status: 201 },
    );
  }),
  http.post("/api/v1/studio/video-projects", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const idemError = await checkRequiredIdempotencyKey(request);
    if (idemError) return idemError;
    const body = (await request.json().catch(() => ({}))) as {
      title?: string;
      storyboard_id?: string | null;
      source_draft_project_id?: string | null;
      target_duration_seconds?: number;
      aspect_ratio?: string;
    };
    if (body.source_draft_project_id) {
      const existing = mockPromotedByDraft.get(body.source_draft_project_id);
      if (existing) {
        return HttpResponse.json(
          {
            type: "/problems/draft-already-promoted",
            title: "Draft already promoted",
            status: 409,
            detail: "Draft project already promoted.",
            code: "DRAFT_PROJECT_ALREADY_PROMOTED",
            request_id: "req-msw-promoted",
            promoted_to_project_id: existing,
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      const job = body.storyboard_id
        ? [...mockStoryboardJobs.values()].find((item) => item.storyboard_id === body.storyboard_id)
        : undefined;
      if (job) {
        const preview = buildMockStoryboardPreview(job);
        if (preview.approval_status === "stale") {
          return HttpResponse.json(
            {
              type: "/problems/storyboard-stale",
              title: "Storyboard stale",
              status: 409,
              detail: "Selling points changed.",
              code: "STORYBOARD_STALE",
              request_id: "req-msw-stale",
            },
            { status: 409, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        if (preview.approval_status !== "approved") {
          return HttpResponse.json(
            {
              type: "/problems/storyboard-not-approved",
              title: "Storyboard not approved",
              status: 409,
              detail: "Approve storyboard first.",
              code: "STORYBOARD_NOT_APPROVED",
              request_id: "req-msw-unapproved",
            },
            { status: 409, headers: { "Content-Type": "application/problem+json" } },
          );
        }
      }
      const newId = `proj-promoted-${mockDynamicProjects.size + 1}`;
      mockPromotedByDraft.set(body.source_draft_project_id, newId);
      const draftRec = mockDynamicProjects.get(body.source_draft_project_id);
      if (draftRec) {
        mockDynamicProjects.set(body.source_draft_project_id, {
          ...draftRec,
          promoted_to_project_id: newId,
          archived_at: new Date().toISOString(),
        });
      }
      const now = new Date().toISOString();
      const created = buildMockDynamicProjectDetail({
        id: newId,
        productId: job?.product_id ?? String(draftRec?.product_id ?? ""),
        productTitle: (draftRec?.product_title as string | null | undefined) ?? null,
        title: body.title ?? (draftRec?.title as string | undefined) ?? "Product",
        storyboardId: body.storyboard_id ?? null,
        latestStoryboardJobId: null,
        latestStoryboardId: null,
        targetDurationSeconds: job?.target_duration_seconds ?? (body.target_duration_seconds === 30 ? 30 : 15),
        aspectRatio:
          job?.aspect_ratio ??
          (body.aspect_ratio === "16:9" || body.aspect_ratio === "1:1" ? body.aspect_ratio : "9:16"),
        gates: [
          { gate_key: "script", status: "approved", updated_at: now },
          { gate_key: "keyframes", status: "pending", updated_at: null },
          { gate_key: "clips", status: "pending", updated_at: null },
          { gate_key: "final", status: "pending", updated_at: null },
        ],
        now,
      });
      mockDynamicProjects.set(newId, created);
      if (job) {
        const preview = buildMockStoryboardPreview(job);
        mockDynamicShots.set(
          newId,
          preview.shots.map((s) => ({
            id: `shot-${newId}-${s.position}`,
            position: s.position,
            visual_prompt: s.visual_prompt,
            voiceover_text: s.voiceover_text,
            caption_text: s.caption_text,
            duration_seconds: s.duration_seconds,
            transition_type: "none",
            bound_fact_ids: s.bound_facts.map((f) => f.fact_id),
            bound_facts: s.bound_facts.map((f) => ({
              fact_id: f.fact_id,
              claim: f.claim,
              status: f.status,
            })),
            status: "pending",
            current_version: 0,
            keyframe_url: null,
            clip_url: null,
            credits_used: 0,
            invalidated_downstream: false,
            latest_error_code: null,
            latest_user_message: null,
            updated_at: now,
          })),
        );
      }
      return HttpResponse.json(created, { status: 201 });
    }
    const sample = findMockSample("studio-project-detail-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: 201 });
  }),
  http.get("/api/v1/studio/video-projects/:projectId", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const projectId = String(params.projectId ?? "");
    const dynamic = mockDynamicProjects.get(projectId);
    if (dynamic) return HttpResponse.json(dynamic);
    const sample = findMockSample("studio-project-detail-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: sample.status });
  }),
  http.get("/api/v1/video-projects/:projectId/shots", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const projectId = String(params.projectId ?? "");
    const shots = mockDynamicShots.get(projectId);
    if (shots) {
      return HttpResponse.json({
        project_id: projectId,
        total_duration_seconds: shots.reduce((sum, s) => sum + Number(s.duration_seconds ?? 0), 0),
        is_legacy_single_clip: false,
        items: shots,
      });
    }
    const sample = findMockSample("shots-list-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: sample.status });
  }),
  http.get("/api/v1/video-projects/:projectId/review", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const projectId = String(params.projectId ?? "");
    if (mockDynamicProjects.has(projectId)) {
      return HttpResponse.json(
        {
          type: "/problems/video-project-review-not-found",
          title: "Review not found",
          status: 404,
          detail: "No technical review available yet.",
          code: "VIDEO_PROJECT_REVIEW_NOT_FOUND",
          request_id: "req-msw-review-404",
        },
        { status: 404, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    const sample = findMockSample("review-get-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: sample.status });
  }),
  http.get("/api/v1/video-projects/:projectId/delivery-envelope", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const projectId = String(params.projectId ?? "");
    if (mockDynamicProjects.has(projectId)) {
      return HttpResponse.json(
        {
          type: "/problems/delivery-envelope-not-found",
          title: "Delivery envelope not found",
          status: 404,
          detail: "No delivery envelope available yet.",
          code: "DELIVERY_ENVELOPE_NOT_FOUND",
          request_id: "req-msw-env-404",
        },
        { status: 404, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    const sample = findMockSample("delivery-envelope-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: sample.status });
  }),
  http.get("/api/v1/studio/media-assets/:assetId", ({ params }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    const assetId = String(params.assetId ?? "");
    const listSample = findMockSample("studio-assets-list-ok").response as {
      items?: Array<Record<string, unknown>>;
    };
    const detailSample = findMockSample("studio-asset-detail-ok");
    const detailBase = detailSample.response as Record<string, unknown>;
    const matched = listSample.items?.find((item) => item.id === assetId);
    if (matched) {
      return HttpResponse.json(
        {
          ...detailBase,
          ...matched,
          download_block_reason: matched.download_block_reason ?? null,
          reuse_block_reason: matched.reuse_block_reason ?? null,
        },
        { status: 200 },
      );
    }
    return HttpResponse.json(detailBase, { status: detailSample.status });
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
  http.post("/api/v1/credits/estimate", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const body = (await request.json().catch(() => ({}))) as {
      scope?: "project" | "shots";
      target_duration_seconds?: number;
      shot_specs?: Array<{ duration_seconds?: number }>;
    };
    const scope = body.scope ?? "project";
    const shotSpecs = Array.isArray(body.shot_specs) ? body.shot_specs : null;
    if (scope === "shots") {
      if (!shotSpecs || shotSpecs.length === 0) {
        return HttpResponse.json(
          {
            type: "/problems/request-validation",
            title: "Request validation failed",
            status: 422,
            detail: "shot_specs is required when scope=shots.",
            code: "REQUEST_VALIDATION_FAILED",
            request_id: "req-msw-est-shots-422",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      const sample = findMockSample("credits-estimate-single-shot-ok");
      return HttpResponse.json(sample.response as Record<string, unknown>, { status: 200 });
    }
    if (shotSpecs && shotSpecs.length > 0) {
      const total = shotSpecs.reduce((sum, item) => sum + Number(item?.duration_seconds ?? 0), 0);
      const target = Number(body.target_duration_seconds);
      if (Number.isFinite(target) && total !== target) {
        return HttpResponse.json(
          {
            type: "/problems/request-validation",
            title: "Request validation failed",
            status: 422,
            detail: "Sum of shot_specs durations must equal target_duration_seconds when scope=project.",
            code: "REQUEST_VALIDATION_FAILED",
            request_id: "req-msw-est-sum-422",
          },
          { status: 422, headers: { "Content-Type": "application/problem+json" } },
        );
      }
    }
    const sample = findMockSample("credits-estimate-ok");
    return HttpResponse.json(sample.response as Record<string, unknown>, { status: sample.status });
  }),
  http.post("/api/v1/studio/video-projects/:projectId/derive-locales", async ({ params, request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const projectId = String(params.projectId ?? "");
    const body = (await request.clone().json().catch(() => ({}))) as {
      dry_run?: boolean;
      target_locale?: string;
      target_region?: string;
      derivation_mode?: "dub_only" | "dub_and_lipsync";
      voice_asset_id?: string | null;
      avatar_asset_id?: string | null;
      visible_badge?: boolean | null;
      acknowledge_disclosure_responsibility?: boolean;
    };
    const normRegion = typeof body.target_region === "string" ? body.target_region.trim().toUpperCase() : "";
    if (normRegion && !["CN", "US"].includes(normRegion)) {
      return problemResponse("derive-locales-region-not-enabled-err");
    }
    const base = findMockSample("derive-locales-ok").response as Record<string, unknown>;
    const targetRegion = normRegion || String(base.target_region ?? "US");
    const targetLocale = body.target_locale ?? String(base.target_locale ?? "en-US");
    const visibleBadge = targetRegion === "CN" ? true : body.visible_badge !== false;
    const aiDisclosure = {
      required: true,
      implicit_metadata_applied: true,
      visible_badge_applied: visibleBadge,
      badge_text: visibleBadge ? (targetLocale === "zh-CN" ? "AI 生成" : "AI-generated") : null,
      policy_version: "avatar-rights-v1",
      target_region: targetRegion,
      locale: targetLocale,
      user_opted_out_visible_badge: !visibleBadge,
    };
    if (body.dry_run === true) {
      return HttpResponse.json(
        {
          ...base,
          project_id: null,
          parent_project_id: projectId,
          target_locale: targetLocale,
          target_region: targetRegion,
          derivation_mode: body.derivation_mode ?? base.derivation_mode ?? "dub_only",
          voice_asset_id: body.voice_asset_id ?? base.voice_asset_id ?? null,
          avatar_asset_id: body.avatar_asset_id ?? null,
          status: "dry_run",
          dry_run: true,
          ai_disclosure: aiDisclosure,
        },
        { status: 200 },
      );
    }
    const idemError = await checkRequiredIdempotencyKey(request);
    if (idemError) return idemError;
    return HttpResponse.json(
      {
        ...base,
        parent_project_id: projectId,
        target_locale: targetLocale,
        target_region: targetRegion,
        derivation_mode: body.derivation_mode ?? base.derivation_mode ?? "dub_only",
        voice_asset_id: body.voice_asset_id ?? base.voice_asset_id ?? null,
        avatar_asset_id: body.avatar_asset_id ?? null,
        dry_run: false,
        ai_disclosure: aiDisclosure,
      },
      { status: 201 },
    );
  }),
  http.post("/api/v1/studio/video-projects/:projectId/derive-aspect-ratios", async ({ params, request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const projectId = String(params.projectId ?? "");
    const body = (await request.clone().json().catch(() => ({}))) as {
      dry_run?: boolean;
      mode?: "crop_reframe" | "regenerate";
      target_aspect_ratios?: Array<"9:16" | "16:9" | "1:1">;
    };
    const ratios =
      Array.isArray(body.target_aspect_ratios) && body.target_aspect_ratios.length > 0
        ? body.target_aspect_ratios
        : (["16:9", "1:1"] as const);
    const mode = body.mode ?? "crop_reframe";
    const dims: Record<string, { w: number; h: number }> = {
      "16:9": { w: 1280, h: 720 },
      "1:1": { w: 720, h: 720 },
      "9:16": { w: 720, h: 1280 },
    };
    const base = findMockSample("derive-aspect-ratios-ok").response as Record<string, unknown>;
    const perExport = 20;
    const total = perExport * ratios.length;
    if (body.dry_run === true) {
      return HttpResponse.json(
        {
          source_project_id: projectId,
          derived: ratios.map((ratio) => ({
            project_id: null,
            parent_project_id: projectId,
            aspect_ratio: ratio,
            mode,
            status: "dry_run",
            estimated_credits: perExport,
            width: dims[ratio]?.w ?? 1280,
            height: dims[ratio]?.h ?? 720,
          })),
          total_estimated_credits: total,
          price_card_version: String(base.price_card_version ?? "sell-provisional-v2"),
          provisional: true,
          dry_run: true,
        },
        { status: 200 },
      );
    }
    const idemError = await checkRequiredIdempotencyKey(request);
    if (idemError) return idemError;
    return HttpResponse.json(
      {
        source_project_id: projectId,
        derived: ratios.map((ratio, idx) => ({
          project_id: `11111111-1111-4111-8111-11111111120${idx + 1}`,
          parent_project_id: projectId,
          aspect_ratio: ratio,
          mode,
          status: "completed",
          estimated_credits: perExport,
          width: dims[ratio]?.w ?? 1280,
          height: dims[ratio]?.h ?? 720,
        })),
        total_estimated_credits: total,
        price_card_version: String(base.price_card_version ?? "sell-provisional-v2"),
        provisional: true,
        dry_run: false,
      },
      { status: 201 },
    );
  }),
  http.put("/api/v1/studio/video-projects/:projectId/ai-disclosure", async ({ request }) => {
    if (!signedIn) return problemResponse("auth-session-err");
    if (request.headers.get("X-CSRF-Token") !== currentCsrfToken) {
      return csrfInvalidResponse();
    }
    const body = (await request.json().catch(() => ({}))) as {
      visible_badge?: boolean;
      acknowledge_disclosure_responsibility?: boolean;
    };
    const visible = body.visible_badge !== false;
    if (!visible && body.acknowledge_disclosure_responsibility !== true) {
      return HttpResponse.json(
        {
          type: "/problems/ai-disclosure-ack-required",
          title: "Disclosure acknowledgement required",
          status: 422,
          detail: "Acknowledge disclosure responsibility before disabling visible badge.",
          code: "AI_DISCLOSURE_ACK_REQUIRED",
          request_id: "req-msw-disclosure-ack",
        },
        { status: 422, headers: { "Content-Type": "application/problem+json" } },
      );
    }
    return HttpResponse.json({
      required: true,
      implicit_metadata_applied: true,
      visible_badge_applied: visible,
      badge_text: visible ? "AI-generated" : null,
      target_region: "US",
      locale: "en-US",
      policy_version: "avatar-rights-v1",
      user_opted_out_visible_badge: !visible,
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
