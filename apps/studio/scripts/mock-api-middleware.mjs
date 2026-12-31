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
  const dynamicProducts = new Map();
  const dynamicProjects = new Map();
  const dynamicShots = new Map();
  const dynamicStoryboardJobs = new Map();
  const dynamicDerivedByParent = new Map();
  const promotedByDraft = new Map();
  const usedTicketDigests = new Set();

  function buildDynamicProjectDetail({
    id,
    productId,
    productTitle,
    title,
    storyboardId,
    latestStoryboardJobId,
    latestStoryboardId,
    targetDurationSeconds,
    aspectRatio,
    gates,
    now,
    baseContextPointers,
  }) {
    return {
      id,
      title,
      status: "draft",
      target_duration_seconds: targetDurationSeconds,
      aspect_ratio: aspectRatio,
      storyboard_id: storyboardId,
      latest_storyboard_job_id: latestStoryboardJobId,
      latest_storyboard_id: latestStoryboardId,
      promoted_to_project_id: null,
      product_id: productId,
      product_title: productTitle ?? null,
      fast_mode: false,
      is_archived: false,
      is_legacy_single_clip: false,
      gates,
      credits_reserved: 0,
      credits_settled: 0,
      credits_released: 0,
      provisional: true,
      latest_event_sequence: 0,
      final_video_url: null,
      delivery_envelope_ready: false,
      context_pointers: baseContextPointers ?? {
        tenant_id: tenants[0].tenant_id,
        scope_id: null,
        matter_id: null,
        case_id: null,
        metric_version: null,
      },
      error_code: null,
      created_at: now,
      updated_at: now,
    };
  }

  function getOrSeedProduct(productId) {
    if (!dynamicProducts.has(productId)) {
      const sample = byId.get("product-detail-ok")?.response;
      if (sample) {
        dynamicProducts.set(productId, structuredClone({ ...sample, product_id: productId }));
      }
    }
    return dynamicProducts.get(productId) ?? null;
  }

  function buildStoryboardPreview(job) {
    const prod = getOrSeedProduct(job.product_id);
    const factById = new Map((prod?.facts ?? []).map((f) => [f.id, f]));
    const staleIds = [];
    const boundFacts = job.confirmed_fact_ids.map((fid) => {
      const current = factById.get(fid);
      const status = current?.status ?? "confirmed";
      if (status === "rejected" || status === "proposed") {
        staleIds.push(fid);
      }
      return {
        fact_id: fid,
        claim: current?.claim ?? job.fact_claims[fid] ?? "Verified selling point",
        status,
      };
    });
    const approvalStatus = staleIds.length > 0 ? "stale" : job.approval_status;
    const baseDur = job.target_duration_seconds === 30 ? 6 : 3;
    const shots = Array.from({ length: 5 }, (_, idx) => {
      const f = boundFacts[idx % Math.max(1, boundFacts.length)];
      return {
        position: idx + 1,
        phase_key: idx === 0 ? "hook" : idx === 4 ? "cta" : "proof",
        duration_seconds: baseDur,
        visual_prompt: `Clean product showcase frame ${idx + 1}`,
        voiceover_text: f?.claim ?? "",
        caption_text: f?.claim ?? "",
        bound_facts: f ? [f] : [],
      };
    });
    return {
      id: job.storyboard_id,
      product_id: job.product_id,
      language: job.language,
      target_duration_seconds: job.target_duration_seconds,
      titles: [`${prod?.title ?? "Product"} Showcase`],
      approval_status: approvalStatus,
      stale_fact_ids: staleIds,
      shots,
      created_at: job.created_at,
    };
  }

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

    if (method === "POST" && pathname === "/api/v1/auth/exchange") {
      const body = await readJsonBody(req).catch(() => ({}));
      const ticket = typeof body.ticket === "string" ? body.ticket.trim() : "";
      if (ticket.length < 16 || ticket.includes("invalid") || ticket.includes("expired")) {
        sendProblem(res, 401, {
          type: "/problems/ticket-invalid",
          title: "Launch ticket invalid",
          status: 401,
          detail: "The launch ticket is invalid or expired.",
          code: "TICKET_INVALID",
          request_id: "req-mock-ticket-invalid",
        });
        return;
      }
      const digest = crypto.createHash("sha256").update(ticket).digest("hex");
      if (usedTicketDigests.has(digest)) {
        sendProblem(res, 401, {
          type: "/problems/ticket-already-used",
          title: "Launch ticket already used",
          status: 401,
          detail: "This one-time launch ticket has already been redeemed.",
          code: "TICKET_ALREADY_USED",
          request_id: "req-mock-ticket-replay",
        });
        return;
      }
      usedTicketDigests.add(digest);
      const session = createSession();
      sendJson(res, 200, buildSessionPayload(session), {
        "Set-Cookie": `${SESSION_COOKIE_NAME}=${encodeURIComponent(session.sid)}; HttpOnly; SameSite=Lax; Path=/`,
      });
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

    const sseMatch = pathname.match(/^\/api\/v1\/video-projects\/([^/]+)\/events\/stream$/);
    if (method === "GET" && sseMatch) {
      const session = requireSession(req, res);
      if (!session) return;
      const sseProjectId = decodeURIComponent(sseMatch[1]);
      res.writeHead(200, {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        Connection: "keep-alive",
        "X-Accel-Buffering": "no",
      });
      if (dynamicProjects.has(sseProjectId)) {
        res.write(": heartbeat\n\n");
        const hbTimer = setInterval(() => {
          if (!res.writableEnded) {
            res.write(": heartbeat\n\n");
          }
        }, 15000);
        const cleanup = () => clearInterval(hbTimer);
        req.on("close", cleanup);
        res.on("close", cleanup);
        return;
      }
      const afterQuery = Number(searchParams.get("after_sequence") ?? "0");
      const lastEventHeader = Number(req.headers["last-event-id"] ?? "0");
      const after = Math.max(
        Number.isFinite(afterQuery) ? afterQuery : 0,
        Number.isFinite(lastEventHeader) ? lastEventHeader : 0,
      );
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

    // Dynamic stateful overlays for FACC-FIX-P intent-loop E2E (fallback to static mocks otherwise).
    const prodMatch = pathname.match(/^\/api\/v1\/studio\/products\/([^/]+)$/);
    if (method === "GET" && prodMatch) {
      const pid = decodeURIComponent(prodMatch[1]);
      const prod = getOrSeedProduct(pid);
      if (prod) {
        sendJson(res, 200, prod);
        return;
      }
    }

    const factPatchMatch = pathname.match(/^\/api\/v1\/products\/([^/]+)\/facts\/([^/]+)$/);
    if (method === "PATCH" && factPatchMatch) {
      const pid = decodeURIComponent(factPatchMatch[1]);
      const fid = decodeURIComponent(factPatchMatch[2]);
      const body = await readJsonBody(req).catch(() => ({}));
      const prod = getOrSeedProduct(pid);
      const fact = prod?.facts?.find((f) => f.id === fid);
      if (fact && typeof body.status === "string") {
        fact.status = body.status;
        sendJson(res, 200, fact);
        return;
      }
    }

    const factBatchMatch = pathname.match(/^\/api\/v1\/products\/([^/]+)\/facts\/batch-status$/);
    if (method === "POST" && factBatchMatch) {
      const pid = decodeURIComponent(factBatchMatch[1]);
      const body = await readJsonBody(req).catch(() => ({}));
      const prod = getOrSeedProduct(pid);
      if (prod && Array.isArray(body.fact_ids) && typeof body.status === "string") {
        let updated = 0;
        for (const f of prod.facts ?? []) {
          if (body.fact_ids.includes(f.id) && f.status !== "locked") {
            f.status = body.status;
            updated += 1;
          }
        }
        sendJson(res, 200, { updated_count: updated, impacted_project_ids: [] });
        return;
      }
    }

    if (method === "POST" && pathname === "/api/v1/studio/storyboard-generations") {
      const body = await readJsonBody(req).catch(() => ({}));
      const productId = String(body.product_id ?? "10000000-0000-4000-8000-000000000001");
      const prod = getOrSeedProduct(productId);
      const eligibleFacts = (prod?.facts ?? []).filter(
        (f) => (f.status === "confirmed" || f.status === "locked") && f.claim_type !== "promotion",
      );
      if (eligibleFacts.length === 0) {
        sendProblem(res, 409, {
          type: "/problems/facts-not-ready",
          title: "Facts not ready",
          status: 409,
          detail: "Confirm at least one selling point first.",
          code: "FACTS_NOT_READY",
          request_id: "req-mock-facts-not-ready",
        });
        return;
      }
      const now = new Date().toISOString();
      const projectId =
        typeof body.project_id === "string" && body.project_id
          ? body.project_id
          : `draft-${crypto.randomUUID()}`;
      const alreadyPromoted = promotedByDraft.get(projectId);
      if (alreadyPromoted) {
        sendProblem(res, 409, {
          type: "/problems/draft-already-promoted",
          title: "Draft already promoted",
          status: 409,
          detail: "This draft project has already been promoted.",
          code: "DRAFT_PROJECT_ALREADY_PROMOTED",
          request_id: "req-mock-already-promoted",
          promoted_to_project_id: alreadyPromoted,
        });
        return;
      }
      const jobId = `sbjob-${crypto.randomUUID()}`;
      const storyboardId = `sb-${crypto.randomUUID()}`;
      const factClaims = Object.fromEntries(eligibleFacts.map((f) => [f.id, f.claim]));
      const job = {
        job_id: jobId,
        project_id: projectId,
        product_id: productId,
        storyboard_id: storyboardId,
        target_duration_seconds: body.target_duration_seconds === 30 ? 30 : 15,
        aspect_ratio: body.aspect_ratio ?? "9:16",
        language: body.language === "en" ? "en" : "zh-CN",
        confirmed_fact_ids: eligibleFacts.map((f) => f.id),
        fact_claims: factClaims,
        approval_status: "unreviewed",
        poll_count: 0,
        state: "queued",
        created_at: now,
        updated_at: now,
      };
      dynamicStoryboardJobs.set(jobId, job);
      const baseCtx = byId.get("studio-project-detail-ok")?.response?.context_pointers;
      dynamicProjects.set(
        projectId,
        buildDynamicProjectDetail({
          id: projectId,
          productId,
          productTitle: prod?.title ?? null,
          title: prod?.title || "待确认商品视频草稿",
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
          baseContextPointers: baseCtx,
        }),
      );
      dynamicShots.set(projectId, []);
      sendJson(
        res,
        202,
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
      );
      return;
    }

    const sbJobMatch = pathname.match(/^\/api\/v1\/studio\/storyboard-generations\/([^/]+)$/);
    if (method === "GET" && sbJobMatch) {
      const jobId = decodeURIComponent(sbJobMatch[1]);
      const job = dynamicStoryboardJobs.get(jobId);
      if (job) {
        job.poll_count += 1;
        if (job.state === "queued" && job.poll_count >= 1) {
          job.state = "succeeded";
          job.updated_at = new Date().toISOString();
          const draft = dynamicProjects.get(job.project_id);
          if (draft) {
            draft.latest_storyboard_id = job.storyboard_id;
            draft.updated_at = job.updated_at;
          }
        }
        sendJson(res, 200, {
          job_id: job.job_id,
          project_id: job.project_id,
          product_id: job.product_id,
          state: job.state,
          storyboard_id: job.state === "succeeded" ? job.storyboard_id : null,
          credits_charged: 0,
          provisional: true,
          error_code: null,
          error_message: null,
          storyboard: job.state === "succeeded" ? buildStoryboardPreview(job) : null,
          created_at: job.created_at,
          updated_at: job.updated_at,
        });
        return;
      }
    }

    const sbApproveMatch = pathname.match(/^\/api\/v1\/storyboards\/([^/]+)\/approval-events$/);
    if (method === "POST" && sbApproveMatch) {
      const sbId = decodeURIComponent(sbApproveMatch[1]);
      const body = await readJsonBody(req).catch(() => ({}));
      const job = [...dynamicStoryboardJobs.values()].find((item) => item.storyboard_id === sbId);
      if (job) {
        const preview = buildStoryboardPreview(job);
        if (body.decision === "approved" && preview.approval_status === "stale") {
          sendProblem(res, 409, {
            type: "/problems/storyboard-approval-stale",
            title: "Storyboard approval stale",
            status: 409,
            detail: "Linked selling points changed.",
            code: "STORYBOARD_APPROVAL_STALE",
            request_id: "req-mock-sb-stale",
          });
          return;
        }
        job.approval_status = body.decision === "rejected" ? "rejected" : "approved";
        sendJson(
          res,
          201,
          {
            id: `appr-${crypto.randomUUID()}`,
            storyboard_id: sbId,
            decision: job.approval_status,
            created_at: new Date().toISOString(),
          },
        );
        return;
      }
    }

    if (method === "POST" && pathname === "/api/v1/studio/video-projects") {
      const body = await readJsonBody(req).catch(() => ({}));
      if (typeof body.source_draft_project_id === "string" && body.source_draft_project_id) {
        const draftId = body.source_draft_project_id;
        const already = promotedByDraft.get(draftId);
        if (already) {
          sendProblem(res, 409, {
            type: "/problems/draft-already-promoted",
            title: "Draft already promoted",
            status: 409,
            detail: "This draft has already been promoted.",
            code: "DRAFT_PROJECT_ALREADY_PROMOTED",
            request_id: "req-mock-already-promoted",
            promoted_to_project_id: already,
          });
          return;
        }
        const job = body.storyboard_id
          ? [...dynamicStoryboardJobs.values()].find((j) => j.storyboard_id === body.storyboard_id)
          : undefined;
        if (job) {
          const preview = buildStoryboardPreview(job);
          if (preview.approval_status === "stale") {
            sendProblem(res, 409, {
              type: "/problems/storyboard-stale",
              title: "Storyboard stale",
              status: 409,
              detail: "Linked selling points changed.",
              code: "STORYBOARD_STALE",
              request_id: "req-mock-sb-stale",
            });
            return;
          }
          if (preview.approval_status !== "approved") {
            sendProblem(res, 409, {
              type: "/problems/storyboard-not-approved",
              title: "Storyboard not approved",
              status: 409,
              detail: "Approve the storyboard before creating a project.",
              code: "STORYBOARD_NOT_APPROVED",
              request_id: "req-mock-sb-unapproved",
            });
            return;
          }
          const newProjectId = `proj-${crypto.randomUUID()}`;
          const draft = dynamicProjects.get(draftId);
          promotedByDraft.set(draftId, newProjectId);
          if (draft) {
            draft.promoted_to_project_id = newProjectId;
            draft.updated_at = new Date().toISOString();
          }
          const baseCtx = byId.get("studio-project-detail-ok")?.response?.context_pointers;
          const now = new Date().toISOString();
          const newProj = buildDynamicProjectDetail({
            id: newProjectId,
            productId: job.product_id,
            productTitle: draft?.product_title ?? null,
            title: draft?.title ?? body.title ?? "待确认商品视频草稿",
            storyboardId: job.storyboard_id,
            latestStoryboardJobId: null,
            latestStoryboardId: null,
            targetDurationSeconds: job.target_duration_seconds,
            aspectRatio: job.aspect_ratio,
            gates: [
              { gate_key: "script", status: "approved", updated_at: now },
              { gate_key: "keyframes", status: "pending", updated_at: null },
              { gate_key: "clips", status: "pending", updated_at: null },
              { gate_key: "final", status: "pending", updated_at: null },
            ],
            now,
            baseContextPointers: draft?.context_pointers ?? baseCtx,
          });
          dynamicProjects.set(newProjectId, newProj);
          dynamicShots.set(
            newProjectId,
            preview.shots.map((s) => ({
              id: `shot-${crypto.randomUUID()}`,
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
          sendJson(res, 201, newProj);
          return;
        }
      }
      // Direct studio project creation (used by controlled embed onboarding, preserving context_pointers).
      if (body && typeof body.title === "string" && body.title.trim()) {
        const newProjectId = `proj-${crypto.randomUUID()}`;
        const now = new Date().toISOString();
        const incomingCtx =
          body.context_pointers && typeof body.context_pointers === "object"
            ? {
                tenant_id: body.context_pointers.tenant_id ?? tenants[0].tenant_id,
                scope_id: body.context_pointers.scope_id ?? null,
                matter_id: body.context_pointers.matter_id ?? null,
                case_id: body.context_pointers.case_id ?? null,
                metric_version: body.context_pointers.metric_version ?? null,
              }
            : null;
        const newProj = buildDynamicProjectDetail({
          id: newProjectId,
          productId: typeof body.product_id === "string" ? body.product_id : null,
          productTitle: null,
          title: body.title.trim(),
          storyboardId: null,
          latestStoryboardJobId: null,
          latestStoryboardId: null,
          targetDurationSeconds: body.target_duration_seconds === 30 ? 30 : 15,
          aspectRatio:
            body.aspect_ratio === "16:9" || body.aspect_ratio === "1:1" ? body.aspect_ratio : "9:16",
          gates: [
            { gate_key: "script", status: "pending", updated_at: null },
            { gate_key: "keyframes", status: "pending", updated_at: null },
            { gate_key: "clips", status: "pending", updated_at: null },
            { gate_key: "final", status: "pending", updated_at: null },
          ],
          now,
          baseContextPointers: incomingCtx,
        });
        newProj.fast_mode = Boolean(body.fast_mode);
        dynamicProjects.set(newProjectId, newProj);
        dynamicShots.set(newProjectId, []);
        sendJson(res, 201, newProj);
        return;
      }
    }

    const projReviewMatch = pathname.match(/^\/api\/v1\/video-projects\/([^/]+)\/review$/);
    if (method === "GET" && projReviewMatch) {
      const pid = decodeURIComponent(projReviewMatch[1]);
      if (dynamicProjects.has(pid)) {
        sendProblem(res, 404, {
          type: "/problems/video-project-review-not-found",
          title: "Review not found",
          status: 404,
          detail: "No technical review available yet.",
          code: "VIDEO_PROJECT_REVIEW_NOT_FOUND",
          request_id: "req-mock-review-404",
        });
        return;
      }
    }

    const projEnvMatch = pathname.match(/^\/api\/v1\/video-projects\/([^/]+)\/delivery-envelope$/);
    if (method === "GET" && projEnvMatch) {
      const pid = decodeURIComponent(projEnvMatch[1]);
      if (dynamicProjects.has(pid)) {
        sendProblem(res, 404, {
          type: "/problems/delivery-envelope-not-found",
          title: "Delivery envelope not found",
          status: 404,
          detail: "No delivery envelope available yet.",
          code: "DELIVERY_ENVELOPE_NOT_FOUND",
          request_id: "req-mock-env-404",
        });
        return;
      }
    }

    if (method === "POST" && pathname === "/api/v1/credits/estimate") {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const body = await readJsonBody(req).catch(() => ({}));
      const scope = body.scope ?? "project";
      const shotSpecs = Array.isArray(body.shot_specs) ? body.shot_specs : null;
      if (scope === "shots") {
        if (!shotSpecs || shotSpecs.length === 0) {
          sendProblem(res, 422, {
            type: "/problems/request-validation",
            title: "Request validation failed",
            status: 422,
            detail: "shot_specs is required when scope=shots.",
            code: "REQUEST_VALIDATION_FAILED",
            request_id: "req-mock-est-shots-422",
          });
          return;
        }
        const sample = byId.get("credits-estimate-single-shot-ok") ?? byId.get("credits-estimate-ok");
        sendJson(res, 200, sample.response);
        return;
      }
      if (shotSpecs && shotSpecs.length > 0) {
        const total = shotSpecs.reduce((sum, item) => sum + Number(item?.duration_seconds ?? 0), 0);
        const target = Number(body.target_duration_seconds);
        if (Number.isFinite(target) && total !== target) {
          sendProblem(res, 422, {
            type: "/problems/request-validation",
            title: "Request validation failed",
            status: 422,
            detail: "Sum of shot_specs durations must equal target_duration_seconds when scope=project.",
            code: "REQUEST_VALIDATION_FAILED",
            request_id: "req-mock-est-sum-422",
          });
          return;
        }
      }
      const sample = byId.get("credits-estimate-ok");
      sendJson(res, sample.status, sample.response);
      return;
    }

    const deriveLocalesMatch = pathname.match(
      /^\/api\/v1\/studio\/video-projects\/([^/]+)\/derive-locales$/,
    );
    if (method === "POST" && deriveLocalesMatch) {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const pid = decodeURIComponent(deriveLocalesMatch[1]);
      const body = await readJsonBody(req).catch(() => ({}));
      const normRegion =
        typeof body.target_region === "string" ? body.target_region.trim().toUpperCase() : "";
      if (normRegion && !["CN", "US"].includes(normRegion)) {
        const errSample = byId.get("derive-locales-region-not-enabled-err");
        sendProblem(res, errSample.status, errSample.response);
        return;
      }
      const base = byId.get("derive-locales-ok").response;
      const targetRegion = normRegion || base.target_region || "US";
      const targetLocale = body.target_locale || base.target_locale || "en-US";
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
        sendJson(res, 200, {
          ...base,
          project_id: null,
          parent_project_id: pid,
          target_locale: targetLocale,
          target_region: targetRegion,
          derivation_mode: body.derivation_mode || base.derivation_mode || "dub_only",
          voice_asset_id: body.voice_asset_id ?? base.voice_asset_id ?? null,
          avatar_asset_id: body.avatar_asset_id ?? null,
          status: "dry_run",
          dry_run: true,
          ai_disclosure: aiDisclosure,
        });
        return;
      }
      const idemKey = req.headers["idempotency-key"];
      if (!idemKey || typeof idemKey !== "string" || !idemKey.trim()) {
        sendProblem(res, 422, {
          type: "/problems/request-validation",
          title: "Request validation failed",
          status: 422,
          detail: "The request body or parameters are invalid.",
          code: "REQUEST_VALIDATION_FAILED",
          request_id: "req-mock-idem-422",
        });
        return;
      }
      const childId = base.project_id || "88888888-8888-4888-8888-888888888801";
      const now = new Date().toISOString();
      const existing = dynamicDerivedByParent.get(pid) ?? [];
      if (!existing.some((item) => item.id === childId)) {
        existing.unshift({
          id: childId,
          title: `Derived Project [${targetLocale}]`,
          status: "completed",
          target_duration_seconds: 15,
          aspect_ratio: "9:16",
          derivation_kind: "multilingual_dub",
          parent_project_id: pid,
          shot_count: 1,
          credits_settled: base.estimated_credits,
          provisional: true,
          error_code: null,
          created_at: now,
          updated_at: now,
        });
        dynamicDerivedByParent.set(pid, existing);
      }
      sendJson(res, 201, {
        ...base,
        project_id: childId,
        parent_project_id: pid,
        target_locale: targetLocale,
        target_region: targetRegion,
        derivation_mode: body.derivation_mode || base.derivation_mode || "dub_only",
        voice_asset_id: body.voice_asset_id ?? base.voice_asset_id ?? null,
        avatar_asset_id: body.avatar_asset_id ?? null,
        status: "completed",
        dry_run: false,
        ai_disclosure: aiDisclosure,
      });
      return;
    }

    const deriveAspectMatch = pathname.match(
      /^\/api\/v1\/studio\/video-projects\/([^/]+)\/derive-aspect-ratios$/,
    );
    if (method === "POST" && deriveAspectMatch) {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const pid = decodeURIComponent(deriveAspectMatch[1]);
      const body = await readJsonBody(req).catch(() => ({}));
      const ratios =
        Array.isArray(body.target_aspect_ratios) && body.target_aspect_ratios.length > 0
          ? body.target_aspect_ratios
          : ["16:9", "1:1"];
      const mode = body.mode || "crop_reframe";
      const dims = {
        "16:9": { w: 1280, h: 720 },
        "1:1": { w: 720, h: 720 },
        "9:16": { w: 720, h: 1280 },
      };
      const base = byId.get("derive-aspect-ratios-ok").response;
      const perExport = 20;
      const total = perExport * ratios.length;
      if (body.dry_run === true) {
        sendJson(res, 200, {
          source_project_id: pid,
          derived: ratios.map((ratio) => ({
            project_id: null,
            parent_project_id: pid,
            aspect_ratio: ratio,
            mode,
            status: "dry_run",
            estimated_credits: perExport,
            width: dims[ratio]?.w ?? 1280,
            height: dims[ratio]?.h ?? 720,
          })),
          total_estimated_credits: total,
          price_card_version: base.price_card_version,
          provisional: true,
          dry_run: true,
        });
        return;
      }
      const idemKey = req.headers["idempotency-key"];
      if (!idemKey || typeof idemKey !== "string" || !idemKey.trim()) {
        sendProblem(res, 400, {
          type: "/problems/invalid_request",
          title: "Idempotency-Key required",
          status: 400,
          detail: "Idempotency-Key header is required for this operation.",
          code: "INVALID_REQUEST",
          request_id: "req-mock-idem-400",
        });
        return;
      }
      sendJson(res, 201, {
        source_project_id: pid,
        derived: ratios.map((ratio, idx) => ({
          project_id: `11111111-1111-4111-8111-11111111120${idx + 1}`,
          parent_project_id: pid,
          aspect_ratio: ratio,
          mode,
          status: "completed",
          estimated_credits: perExport,
          width: dims[ratio]?.w ?? 1280,
          height: dims[ratio]?.h ?? 720,
        })),
        total_estimated_credits: total,
        price_card_version: base.price_card_version,
        provisional: true,
        dry_run: false,
      });
      return;
    }

    const aiDisclosureMatch = pathname.match(
      /^\/api\/v1\/studio\/video-projects\/([^/]+)\/ai-disclosure$/,
    );
    if (method === "PUT" && aiDisclosureMatch) {
      const session = requireSession(req, res);
      if (!session || !requireCsrf(req, res, session)) return;
      const body = await readJsonBody(req).catch(() => ({}));
      const visible = body.visible_badge !== false;
      if (!visible && body.acknowledge_disclosure_responsibility !== true) {
        sendProblem(res, 422, {
          type: "/problems/ai-disclosure-ack-required",
          title: "Disclosure acknowledgement required",
          status: 422,
          detail: "Acknowledge disclosure responsibility before disabling visible badge.",
          code: "AI_DISCLOSURE_ACK_REQUIRED",
          request_id: "req-mock-disclosure-ack",
        });
        return;
      }
      sendJson(res, 200, {
        required: true,
        implicit_metadata_applied: true,
        visible_badge_applied: visible,
        badge_text: visible ? "AI-generated" : null,
        target_region: "US",
        locale: "en-US",
        policy_version: "avatar-rights-v1",
        user_opted_out_visible_badge: !visible,
      });
      return;
    }

    if (method === "GET" && pathname === "/api/v1/studio/video-projects" && searchParams.has("parent_project_id")) {
      const session = requireSession(req, res);
      if (!session) return;
      const parentId = searchParams.get("parent_project_id") ?? "";
      const items = dynamicDerivedByParent.get(parentId) ?? [];
      sendJson(res, 200, { items, next_cursor: null, has_more: false });
      return;
    }

    const projDetailMatch = pathname.match(/^\/api\/v1\/studio\/video-projects\/([^/]+)$/);
    if (method === "GET" && projDetailMatch) {
      const pid = decodeURIComponent(projDetailMatch[1]);
      if (dynamicProjects.has(pid)) {
        sendJson(res, 200, dynamicProjects.get(pid));
        return;
      }
    }

    const projShotsMatch = pathname.match(/^\/api\/v1\/video-projects\/([^/]+)\/shots$/);
    if (method === "GET" && projShotsMatch) {
      const pid = decodeURIComponent(projShotsMatch[1]);
      if (dynamicShots.has(pid)) {
        const items = dynamicShots.get(pid);
        sendJson(res, 200, {
          project_id: pid,
          total_duration_seconds: items.reduce((sum, item) => sum + item.duration_seconds, 0),
          is_legacy_single_clip: false,
          items,
        });
        return;
      }
    }

    const assetDetailMatch = pathname.match(/^\/api\/v1\/studio\/media-assets\/([^/]+)$/);
    if (method === "GET" && assetDetailMatch) {
      const session = requireSession(req, res);
      if (!session) return;
      const assetId = decodeURIComponent(assetDetailMatch[1]);
      const listItems = byId.get("studio-assets-list-ok")?.response?.items ?? [];
      const detailSample = byId.get("studio-asset-detail-ok");
      const detailBase = detailSample?.response ?? {};
      const matchedAsset = listItems.find((item) => item.id === assetId);
      if (matchedAsset) {
        sendJson(res, 200, {
          ...detailBase,
          ...matchedAsset,
          download_block_reason: matchedAsset.download_block_reason ?? null,
          reuse_block_reason: matchedAsset.reuse_block_reason ?? null,
        });
        return;
      }
      if (detailSample) {
        sendJson(res, detailSample.status, detailBase);
        return;
      }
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
