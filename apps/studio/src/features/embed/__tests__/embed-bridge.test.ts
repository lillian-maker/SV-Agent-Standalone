import { afterEach, describe, expect, it, vi } from "vitest";

import type { DeliveryEnvelopeOutput } from "../../../api/types";
import {
  EMBED_PROTOCOL,
  buildDeliverableHandbackPayload,
  contextPointersMatch,
  findForbiddenCredentialParam,
  formatVisibleContextParts,
  isAuxiliaryHostOriginMismatched,
  parseAllowedFrameAncestors,
  parseHostEmbedMessage,
  postDeliverableToHost,
  resolveReadyTargetOrigins,
  sanitizeEmbedBrowserUrl,
} from "../embedBridge";

const SAMPLE_ENVELOPE: DeliveryEnvelopeOutput = {
  artifact_id: "env-test-v1",
  source_project_id: "22222222-2222-4222-8222-222222222201",
  case_id: "case-demo-01",
  stage_id: "STG-05",
  producer_role_label: "视觉视频与素材生产",
  schema_ver: "video-delivery-envelope.v1",
  version: 1,
  supersedes_artifact_id: null,
  content_hash: "a".repeat(64),
  evidence_refs: ["ev-01"],
  known_unknowns: [],
  acceptance_status: "accepted",
  context_pointers: {
    tenant_id: "11111111-1111-4111-8111-111111111101",
    scope_id: "scope-demo",
    matter_id: "MAT-DEMO-01",
    case_id: "case-demo-01",
    metric_version: "v1.4",
  },
  created_at: "2026-12-31T00:00:00Z",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("embedBridge security & protocol", () => {
  it("matches forbidden credential params strictly by exact name without false positives on key", () => {
    expect(findForbiddenCredentialParam("?token=ephemeral", "")).toBe("token");
    expect(findForbiddenCredentialParam("?ACCESS_TOKEN=ephemeral", "")).toBe("access_token");
    expect(findForbiddenCredentialParam("?api_key=ephemeral", "")).toBe("api_key");
    expect(findForbiddenCredentialParam("?csrf_token=ephemeral", "")).toBe("csrf_token");
    expect(findForbiddenCredentialParam("", "#ticket=ephemeral")).toBe("ticket");
    expect(findForbiddenCredentialParam("", "#/embed-studio?bearer=ephemeral")).toBe("bearer");
    expect(findForbiddenCredentialParam("?session_id=abc", "")).toBe("session_id");

    // Ordinary parameters (including generic `key`) must NOT be falsely blocked.
    expect(findForbiddenCredentialParam("?key=demo", "")).toBeNull();
    expect(findForbiddenCredentialParam("?sort_key=updated_at&keyword=video", "")).toBeNull();
    expect(findForbiddenCredentialParam("?matter_id=MAT-01&entry=embed-studio", "")).toBeNull();
  });

  it("sanitizes query and hash from browser URL via history.replaceState", () => {
    const spy = vi.spyOn(window.history, "replaceState");
    window.history.replaceState(null, "", "/embed-studio?token=ephemeral#frag");
    spy.mockClear();

    sanitizeEmbedBrowserUrl();
    expect(spy).toHaveBeenCalledWith(null, "", "/embed-studio");
    expect(window.location.search).toBe("");
    expect(window.location.hash).toBe("");
  });

  it("parses strict frame ancestor origins and fails closed on invalid inputs", () => {
    expect(parseAllowedFrameAncestors(null)).toEqual([]);
    expect(parseAllowedFrameAncestors({})).toEqual([]);
    expect(
      parseAllowedFrameAncestors({
        allowed_frame_ancestors: [
          "https://shell.example.test",
          "https://shell.example.test/",
          "http://127.0.0.1:15486",
          "*",
          "https://*.example.test",
          "javascript:alert(1)",
          "https://shell.example.test/subpath",
          "https://shell.example.test?foo=1",
        ],
      }),
    ).toEqual(["https://shell.example.test", "http://127.0.0.1:15486"]);
  });

  it("treats referrer and ancestorOrigins as auxiliary only (Q4 amendment #1)", () => {
    const allowed = ["https://shell.example.test", "http://127.0.0.1:15486"];

    // Empty referrer and empty ancestorOrigins MUST NOT block.
    expect(isAuxiliaryHostOriginMismatched(allowed, [], "", "https://studio.example.test")).toBe(
      false,
    );
    expect(
      isAuxiliaryHostOriginMismatched(allowed, undefined, undefined, "https://studio.example.test"),
    ).toBe(false);

    // Self-origin referrer (e.g. after in-frame redirect or reload) MUST be ignored.
    expect(
      isAuxiliaryHostOriginMismatched(
        allowed,
        [],
        "https://studio.example.test/embed-studio",
        "https://studio.example.test",
      ),
    ).toBe(false);
    expect(
      isAuxiliaryHostOriginMismatched(
        allowed,
        [],
        "https://studio.example.test/projects/123",
        "https://studio.example.test",
      ),
    ).toBe(false);

    // Explicit mismatched origin MUST block.
    expect(
      isAuxiliaryHostOriginMismatched(
        allowed,
        ["https://evil.example.test"],
        "",
        "https://studio.example.test",
      ),
    ).toBe(true);
    expect(
      isAuxiliaryHostOriginMismatched(
        allowed,
        [],
        "https://evil.example.test/matter",
        "https://studio.example.test",
      ),
    ).toBe(true);

    // Matching origin passes.
    expect(
      isAuxiliaryHostOriginMismatched(
        allowed,
        ["https://shell.example.test"],
        "https://shell.example.test/matter",
        "https://studio.example.test",
      ),
    ).toBe(false);

    // Prefer ancestorOrigins[0] when allowlisted; otherwise fall back to allowlist without `*`.
    expect(resolveReadyTargetOrigins(allowed, ["http://127.0.0.1:15486"])).toEqual([
      "http://127.0.0.1:15486",
    ]);
    expect(resolveReadyTargetOrigins(allowed, [])).toEqual(allowed);
    expect(resolveReadyTargetOrigins([...allowed, "*"], [])).toEqual(allowed);
  });

  it("silently ignores postMessage from disallowed origins, non-parent sources, or malformed payloads", () => {
    const allowed = ["https://shell.example.test"];
    const parentSource = {} as MessageEventSource;
    const otherSameOriginWindow = {} as MessageEventSource;

    // Same allowlisted origin, but sent by another window (popup / sibling iframe) MUST be ignored.
    expect(
      parseHostEmbedMessage(
        {
          origin: "https://shell.example.test",
          source: otherSameOriginWindow,
          data: {
            protocol: EMBED_PROTOCOL,
            type: "sage.embed.session",
            ticket: "a".repeat(24),
          },
        },
        allowed,
        parentSource,
      ),
    ).toBeNull();

    // Missing source MUST be ignored.
    expect(
      parseHostEmbedMessage(
        {
          origin: "https://shell.example.test",
          source: null,
          data: {
            protocol: EMBED_PROTOCOL,
            type: "sage.embed.session",
            ticket: "a".repeat(24),
          },
        },
        allowed,
        parentSource,
      ),
    ).toBeNull();

    expect(
      parseHostEmbedMessage(
        {
          origin: "https://evil.example.test",
          source: parentSource,
          data: {
            protocol: EMBED_PROTOCOL,
            type: "sage.embed.session",
            ticket: "a".repeat(24),
          },
        },
        allowed,
        parentSource,
      ),
    ).toBeNull();

    expect(
      parseHostEmbedMessage(
        {
          origin: "https://shell.example.test",
          source: parentSource,
          data: { protocol: "unknown-proto", type: "sage.embed.cancel" },
        },
        allowed,
        parentSource,
      ),
    ).toBeNull();

    expect(
      parseHostEmbedMessage(
        {
          origin: "https://shell.example.test",
          source: parentSource,
          data: { protocol: EMBED_PROTOCOL, type: "sage.embed.session", ticket: "short" },
        },
        allowed,
        parentSource,
      ),
    ).toBeNull();

    const parsed = parseHostEmbedMessage(
      {
        origin: "https://shell.example.test",
        source: parentSource,
        data: {
          protocol: EMBED_PROTOCOL,
          type: "sage.embed.session",
          ticket: "t".repeat(32),
          project_id: "proj-1",
          locale: "en-US",
          context_pointers: SAMPLE_ENVELOPE.context_pointers,
        },
      },
      allowed,
      parentSource,
    );
    expect(parsed).toEqual({
      type: "session",
      origin: "https://shell.example.test",
      ticket: "t".repeat(32),
      projectId: "proj-1",
      locale: "en-US",
      contextPointers: SAMPLE_ENVELOPE.context_pointers,
    });
  });

  it("omits cookie-gated URLs, tokens, and session IDs from deliverable handback payload (Q4 amendment #2)", () => {
    const payload = buildDeliverableHandbackPayload(SAMPLE_ENVELOPE);
    const serialized = JSON.stringify(payload);

    expect(payload.protocol).toBe(EMBED_PROTOCOL);
    expect(payload.type).toBe("sage.embed.deliverable");
    expect(payload.deliverable.artifact_id).toBe("env-test-v1");
    expect(payload.deliverable.context_pointers).toEqual(SAMPLE_ENVELOPE.context_pointers);
    expect(serialized).not.toContain("delivery_envelope_url");
    expect(serialized).not.toContain("delivery_bundle_url");
    expect(serialized).not.toContain("token");
    expect(serialized).not.toContain("cookie");
    expect(serialized).not.toContain("session_id");
  });

  it("hides tenant_id UUID from visible context summary and checks pointer equality", () => {
    const visible = formatVisibleContextParts(SAMPLE_ENVELOPE.context_pointers);
    expect(visible).toEqual(["MAT-DEMO-01", "case-demo-01", "scope-demo", "v1.4"]);
    expect(visible.join(" ")).not.toContain("11111111-1111-4111-8111-111111111101");

    expect(
      contextPointersMatch(SAMPLE_ENVELOPE.context_pointers, SAMPLE_ENVELOPE.context_pointers),
    ).toBe(true);
    expect(
      contextPointersMatch(SAMPLE_ENVELOPE.context_pointers, {
        ...SAMPLE_ENVELOPE.context_pointers,
        matter_id: "OTHER",
      }),
    ).toBe(false);
  });

  it("refuses postDeliverableToHost with wildcard or non-allowlisted targetOrigin", () => {
    const parentPost = vi.fn();
    const fakeParent = { postMessage: parentPost } as unknown as Window;
    vi.spyOn(window, "parent", "get").mockReturnValue(fakeParent);

    expect(postDeliverableToHost("*", ["https://shell.example.test"], SAMPLE_ENVELOPE)).toBe(false);
    expect(
      postDeliverableToHost(
        "https://evil.example.test",
        ["https://shell.example.test"],
        SAMPLE_ENVELOPE,
      ),
    ).toBe(false);
    expect(parentPost).not.toHaveBeenCalled();

    expect(
      postDeliverableToHost(
        "https://shell.example.test",
        ["https://shell.example.test"],
        SAMPLE_ENVELOPE,
      ),
    ).toBe(true);
    expect(parentPost).toHaveBeenCalledTimes(1);
    expect(parentPost).toHaveBeenCalledWith(
      expect.objectContaining({ type: "sage.embed.deliverable" }),
      "https://shell.example.test",
    );
  });
});
