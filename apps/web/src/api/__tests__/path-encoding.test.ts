import { describe, expect, it } from "vitest";

import {
  ApiProblem,
  api,
  buildMediaPath,
  desktopApiUrl,
  type MediaResource,
} from "../client";
import { requestVoid } from "../http";

const SPECIAL = "id/with spaces?a=1#frag&b=2%20";
const ENC = encodeURIComponent(SPECIAL);
const SPECIAL_2 = "other/seg?x=9#z";
const ENC_2 = encodeURIComponent(SPECIAL_2);

interface CapturedCall {
  url: string;
  method: string;
}

async function captureFetch(run: () => Promise<unknown>): Promise<CapturedCall> {
  const originalFetch = globalThis.fetch;
  let captured: CapturedCall | null = null;
  globalThis.fetch = async (input, init) => {
    captured = {
      url: typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url,
      method: init?.method ?? "GET",
    };
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    await run();
  } finally {
    globalThis.fetch = originalFetch;
  }
  if (!captured) {
    throw new Error("Expected fetch to be called");
  }
  return captured;
}

describe("Path parameter encoding (table-driven across all parameterized API methods)", () => {
  const cases: Array<{
    name: string;
    expectedUrl: string;
    expectedMethod: string;
    call: () => Promise<unknown>;
  }> = [
    {
      name: "getMediaAsset",
      expectedUrl: `/api/desktop/v1/media-assets/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getMediaAsset(SPECIAL),
    },
    {
      name: "updateMediaAsset",
      expectedUrl: `/api/desktop/v1/media-assets/${ENC}`,
      expectedMethod: "PATCH",
      call: () => api.updateMediaAsset(SPECIAL, { tags: ["demo"] }),
    },
    {
      name: "archiveMediaAsset",
      expectedUrl: `/api/desktop/v1/media-assets/${ENC}/archive`,
      expectedMethod: "POST",
      call: () => api.archiveMediaAsset(SPECIAL),
    },
    {
      name: "unarchiveMediaAsset",
      expectedUrl: `/api/desktop/v1/media-assets/${ENC}/unarchive`,
      expectedMethod: "POST",
      call: () => api.unarchiveMediaAsset(SPECIAL),
    },
    // productsApi (6)
    {
      name: "getProduct",
      expectedUrl: `/api/desktop/v1/products/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getProduct(SPECIAL),
    },
    {
      name: "listProductSnapshots",
      expectedUrl: `/api/desktop/v1/products/${ENC}/snapshots`,
      expectedMethod: "GET",
      call: () => api.listProductSnapshots(SPECIAL),
    },
    {
      name: "transitionFact",
      expectedUrl: `/api/desktop/v1/products/${ENC}/facts/${ENC_2}`,
      expectedMethod: "PATCH",
      call: () => api.transitionFact(SPECIAL, SPECIAL_2, "confirmed"),
    },
    {
      name: "createFact",
      expectedUrl: `/api/desktop/v1/products/${ENC}/facts`,
      expectedMethod: "POST",
      call: () =>
        api.createFact(SPECIAL, {
          claim_type: "feature",
          claim: "c",
          value: {},
          evidence_excerpt: "e",
        }),
    },
    {
      name: "createPromotionFact",
      expectedUrl: `/api/desktop/v1/products/${ENC}/promotion-facts`,
      expectedMethod: "POST",
      call: () => api.createPromotionFact(SPECIAL, { value: {}, evidence_excerpt: "e" }, "k"),
    },
    {
      name: "createGeneration",
      expectedUrl: `/api/desktop/v1/products/${ENC}/script-generations`,
      expectedMethod: "POST",
      call: () =>
        api.createGeneration(
          SPECIAL,
          {
            target_duration_seconds: 15,
            language: "en",
            audience: "general",
            creative_pattern_key: "p",
            selected_fact_ids: [],
          },
          "k",
        ),
    },
    // scriptsApi (12)
    {
      name: "getJob",
      expectedUrl: `/api/desktop/v1/jobs/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getJob(SPECIAL),
    },
    {
      name: "getJobEvents",
      expectedUrl: `/api/desktop/v1/jobs/${ENC}/events`,
      expectedMethod: "GET",
      call: () => api.getJobEvents(SPECIAL),
    },
    {
      name: "getStoryboardPreflight",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}/versions/${ENC_2}/storyboard-preflight`,
      expectedMethod: "GET",
      call: () => api.getStoryboardPreflight(SPECIAL, SPECIAL_2),
    },
    {
      name: "createStoryboard",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}/versions/${ENC_2}/storyboards`,
      expectedMethod: "POST",
      call: () => api.createStoryboard(SPECIAL, SPECIAL_2, "k"),
    },
    {
      name: "getStoryboard",
      expectedUrl: `/api/desktop/v1/storyboards/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getStoryboard(SPECIAL),
    },
    {
      name: "getStoryboardPreview",
      expectedUrl: `/api/desktop/v1/storyboards/${ENC}/preview`,
      expectedMethod: "GET",
      call: () => api.getStoryboardPreview(SPECIAL),
    },
    {
      name: "getStoryboardApproval",
      expectedUrl: `/api/desktop/v1/storyboards/${ENC}/approval`,
      expectedMethod: "GET",
      call: () => api.getStoryboardApproval(SPECIAL),
    },
    {
      name: "createStoryboardApproval",
      expectedUrl: `/api/desktop/v1/storyboards/${ENC}/approval-events`,
      expectedMethod: "POST",
      call: () => api.createStoryboardApproval(SPECIAL, { decision: "approved" }, "k"),
    },
    {
      name: "getScript",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getScript(SPECIAL),
    },
    {
      name: "deriveVersion",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}/versions/${ENC_2}/derive`,
      expectedMethod: "POST",
      call: () => api.deriveVersion(SPECIAL, SPECIAL_2, { fact_bindings: [] }, "k"),
    },
    {
      name: "compareVersions",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}/compare?left=${ENC_2}&right=${ENC}`,
      expectedMethod: "GET",
      call: () => api.compareVersions(SPECIAL, SPECIAL_2, SPECIAL),
    },
    {
      name: "getCreativeComparison",
      expectedUrl: `/api/desktop/v1/scripts/${ENC}/creative-comparison?control=${ENC_2}&variant=${ENC}`,
      expectedMethod: "GET",
      call: () => api.getCreativeComparison(SPECIAL, SPECIAL_2, SPECIAL),
    },
    // tasksApi (3)
    {
      name: "getSvAgentMissionControl",
      expectedUrl: `/api/desktop/v1/tasks/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getSvAgentMissionControl(SPECIAL),
    },
    {
      name: "getSvAgentEvidenceArtifacts",
      expectedUrl: `/api/desktop/v1/tasks/${ENC}/artifacts`,
      expectedMethod: "GET",
      call: () => api.getSvAgentEvidenceArtifacts(SPECIAL),
    },
    {
      name: "getSvAgentApprovalReplay",
      expectedUrl: `/api/desktop/v1/tasks/${ENC}/replay`,
      expectedMethod: "GET",
      call: () => api.getSvAgentApprovalReplay(SPECIAL),
    },
    // videoProjectsApi (15)
    {
      name: "deleteMotionReferencePreset",
      expectedUrl: `/api/desktop/v1/video-projects/motion-references/presets/${ENC}`,
      expectedMethod: "DELETE",
      call: () => api.deleteMotionReferencePreset(SPECIAL),
    },
    {
      name: "uploadVideoProjectAsset",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/assets`,
      expectedMethod: "POST",
      call: () =>
        api.uploadVideoProjectAsset(SPECIAL, "source_video", new File(["x"], "a.mp4")),
    },
    {
      name: "getVideoProject",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}`,
      expectedMethod: "GET",
      call: () => api.getVideoProject(SPECIAL),
    },
    {
      name: "getVideoProjectReceipts",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/receipts`,
      expectedMethod: "GET",
      call: () => api.getVideoProjectReceipts(SPECIAL),
    },
    {
      name: "getVideoProjectBudget",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/budget`,
      expectedMethod: "GET",
      call: () => api.getVideoProjectBudget(SPECIAL),
    },
    {
      name: "getVideoProjectReconciliations",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/reconciliations`,
      expectedMethod: "GET",
      call: () => api.getVideoProjectReconciliations(SPECIAL),
    },
    {
      name: "reconcileVideoProjectStep",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/reconciliations`,
      expectedMethod: "POST",
      call: () =>
        api.reconcileVideoProjectStep(SPECIAL, {
          resolution: "confirm_not_charged",
          operator: "op",
          evidence: "ev",
        }),
    },
    {
      name: "getVideoProjectReview",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/review`,
      expectedMethod: "GET",
      call: () => api.getVideoProjectReview(SPECIAL),
    },
    {
      name: "recordVideoProjectReview",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/review`,
      expectedMethod: "POST",
      call: () => api.recordVideoProjectReview(SPECIAL, { reviewer: "r", decision: "pass" }),
    },
    {
      name: "runVideoProjectStep",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/run-next`,
      expectedMethod: "POST",
      call: () => api.runVideoProjectStep(SPECIAL),
    },
    {
      name: "skipVideoProjectStep",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/skip`,
      expectedMethod: "POST",
      call: () => api.skipVideoProjectStep(SPECIAL, "why"),
    },
    {
      name: "retryVideoProjectFailed",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/retry-failed`,
      expectedMethod: "POST",
      call: () => api.retryVideoProjectFailed(SPECIAL),
    },
    {
      name: "decideVideoProjectGate",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/approve`,
      expectedMethod: "POST",
      call: () => api.decideVideoProjectGate(SPECIAL, { decision: "approved" }),
    },
    {
      name: "duplicateVideoProject",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/duplicate`,
      expectedMethod: "POST",
      call: () => api.duplicateVideoProject(SPECIAL),
    },
    {
      name: "updateVideoProjectBrief",
      expectedUrl: `/api/desktop/v1/video-projects/${ENC}/brief`,
      expectedMethod: "PATCH",
      call: () => api.updateVideoProjectBrief(SPECIAL, { brief: {} }),
    },
    // settingsApi (4)
    {
      name: "getBillingSummary",
      expectedUrl: `/api/desktop/v1/billing/summary?month=${ENC}`,
      expectedMethod: "GET",
      call: () => api.getBillingSummary(SPECIAL),
    },
    {
      name: "updateProviderSetting",
      expectedUrl: `/api/desktop/v1/settings/providers/${ENC}`,
      expectedMethod: "PUT",
      call: () =>
        api.updateProviderSetting(SPECIAL, {
          base_url: "https://example.test",
          model: "m",
          enabled: true,
        }),
    },
    {
      name: "deleteProviderSetting",
      expectedUrl: `/api/desktop/v1/settings/providers/${ENC}`,
      expectedMethod: "DELETE",
      call: () => api.deleteProviderSetting(SPECIAL),
    },
    {
      name: "testProviderSetting",
      expectedUrl: `/api/desktop/v1/settings/providers/${ENC}/test`,
      expectedMethod: "POST",
      call: () => api.testProviderSetting(SPECIAL),
    },
  ];

  it.each(cases)("$name encodes special characters in URL", async ({ expectedUrl, expectedMethod, call }) => {
    const result = await captureFetch(call);
    expect(result.url).toBe(expectedUrl);
    expect(result.method).toBe(expectedMethod);
    expect(result.url).not.toContain(SPECIAL);
  });

  const mediaCases: Array<{ name: string; resource: MediaResource; expected: string }> = [
    {
      name: "video_project_artifact",
      resource: { kind: "video_project_artifact", projectId: SPECIAL },
      expected: `/api/v1/video-projects/${ENC}/artifact`,
    },
    {
      name: "video_project_review_bundle",
      resource: { kind: "video_project_review_bundle", projectId: SPECIAL },
      expected: `/api/v1/video-projects/${ENC}/review/bundle`,
    },
    {
      name: "video_project_review_sagepack",
      resource: { kind: "video_project_review_sagepack", projectId: SPECIAL },
      expected: `/api/v1/video-projects/${ENC}/review/sagepack`,
    },
    {
      name: "video_project_asset",
      resource: { kind: "video_project_asset", projectId: SPECIAL, assetId: SPECIAL_2 },
      expected: `/api/v1/video-projects/${ENC}/assets/${ENC_2}/file`,
    },
    {
      name: "motion_reference",
      resource: { kind: "motion_reference", filename: SPECIAL },
      expected: `/api/v1/video-projects/motion-references/${ENC}`,
    },
    {
      name: "script_export",
      resource: { kind: "script_export", scriptId: SPECIAL, versionId: SPECIAL_2 },
      expected: `/api/v1/scripts/${ENC}/versions/${ENC_2}/export`,
    },
    {
      name: "video_generation_artifact",
      resource: { kind: "video_generation_artifact", generationId: SPECIAL },
      expected: `/api/v1/video-generations/${ENC}/artifact`,
    },
    {
      name: "media_asset_file",
      resource: { kind: "media_asset_file", assetId: SPECIAL },
      expected: `/api/v1/media-assets/${ENC}/file`,
    },
  ];

  it.each(mediaCases)("buildMediaPath($name) encodes every segment", ({ resource, expected }) => {
    expect(buildMediaPath(resource)).toBe(expected);
  });
});

describe("desktopApiUrl, Soul envelopes, and HTTP 204 requestVoid", () => {
  it("preserves DEC-M2-15 /api/desktop/v1 prefix", () => {
    expect(desktopApiUrl("/api/v1/products")).toBe("/api/desktop/v1/products");
    expect(desktopApiUrl("/api/v1")).toBe("/api/desktop/v1");
  });

  it("parses Soul RefusedEnvelope with X-Sage-Auth-Reason header", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ state: "refused", code: "desktop-bearer-required" }), {
        status: 401,
        headers: {
          "Content-Type": "application/json",
          "X-Request-Id": "req-refused-1",
          "X-Sage-Auth-Reason": "account_deleted",
        },
      });
    try {
      await expect(api.listProducts()).rejects.toMatchObject({
        problem: {
          status: 401,
          code: "desktop-bearer-required",
          request_id: "req-refused-1",
          reason: "account_deleted",
        },
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("parses Soul ErrorEnvelope preferring reason_code", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          error: {
            code: "INVALID_REQUEST",
            reason_code: "HOST_VERSION_UNSUPPORTED",
            message: "Desktop version too old",
          },
          request_id: "req-err-1",
        }),
        { status: 426, headers: { "Content-Type": "application/json" } },
      );
    try {
      let caught: unknown;
      try {
        await api.listProducts();
      } catch (err) {
        caught = err;
      }
      expect(caught).toBeInstanceOf(ApiProblem);
      if (caught instanceof ApiProblem) {
        expect(caught.problem.code).toBe("HOST_VERSION_UNSUPPORTED");
        expect(caught.problem.detail).toBe("Desktop version too old");
        expect(caught.problem.request_id).toBe("req-err-1");
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("handles 204 No Content in requestVoid without calling response.json()", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => new Response(null, { status: 204 });
    try {
      await expect(
        requestVoid("/api/v1/video-projects/motion-references/presets/demo", {
          method: "DELETE",
        }),
      ).resolves.toBeUndefined();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
