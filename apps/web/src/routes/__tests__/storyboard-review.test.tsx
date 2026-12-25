import { beforeEach, describe, expect, it, vitest } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const storyboardId = "sb-1";

const shot = {
  start_seconds: 0,
  end_seconds: 3,
  phase_key: "hook",
  role: null,
  voiceover: "Introducing the pouch",
  visual: "Bottle closeup",
  action: "Product closeup",
  caption: "",
  acceptance_shot: "",
  supported_fact_ids: [],
  product_claims: [],
};

function mockStoryboardEndpoints(posts: { decision: string }[]) {
  server.use(
    http.get(`/api/desktop/v1/storyboards/${storyboardId}`, () =>
      HttpResponse.json({
        id: storyboardId,
        script_version_id: "sv-1",
        snapshot_id: "snap-1",
        selected_fact_ids: [],
        excluded_fact_ids: [],
        pattern_key: "problem_solution",
        pattern_version: "1.3",
        phase_sequence: ["hook"],
        draft: { shots: [shot] },
        validation_report: { acceptable: true, findings: [], blocking: [], notes: "" },
        preflight_digest: "c".repeat(64),
        storyboard_digest: "a".repeat(64),
        preview_contract_version: "storyboard-preview/v1",
        created_at: "2026-11-11T00:00:00Z",
      }),
    ),
    http.get(`/api/desktop/v1/storyboards/${storyboardId}/preview`, () =>
      HttpResponse.json({
        storyboard_id: storyboardId,
        storyboard_digest: "a".repeat(64),
        preview_digest: "d".repeat(64),
        preview_contract_version: "storyboard-preview/v1",
        image_indexes: [],
        shots: [
          {
            index: 1,
            start_seconds: 0,
            end_seconds: 3,
            phase_key: "hook",
            visual: "Bottle closeup",
            supported_fact_ids: [],
            caption: "",
          },
        ],
      }),
    ),
    http.get(`/api/desktop/v1/storyboards/${storyboardId}/approval`, () =>
      HttpResponse.json(
        posts.length === 0
          ? { status: "unreviewed", latest_event: null }
          : {
              status: "approved",
              latest_event: {
                decision: "approved",
                event_sequence: 1,
                reason: null,
              },
            },
      ),
    ),
    http.post(`/api/desktop/v1/storyboards/${storyboardId}/approval-events`, async ({ request }) => {
      const body = (await request.json()) as { decision: string };
      posts.push(body);
      return HttpResponse.json({ decision: body.decision, event_sequence: 1, reason: null });
    }),
  );
}

beforeEach(() => {
  sessionStorage.clear();
});

describe("storyboard review page", () => {
  it("approves through a denied-sessionStorage environment fail-soft", async () => {
    const posts: { decision: string }[] = [];
    mockStoryboardEndpoints(posts);
    const deny = () => {
      throw new DOMException("denied", "SecurityError");
    };
    const getItem = sessionStorage.getItem.bind(sessionStorage);
    const setItem = sessionStorage.setItem.bind(sessionStorage);
    vitest
      .spyOn(Storage.prototype, "getItem")
      .mockImplementation((key: string) => {
        deny();
        return getItem(key);
      });
    vitest
      .spyOn(Storage.prototype, "setItem")
      .mockImplementation((key: string, value: string) => {
        deny();
        setItem(key, value);
      });

    render(<TestApp initialEntries={[`/storyboards/${storyboardId}`]} />);

    expect(await screen.findByRole("heading", { name: "人工审核" })).toBeVisible();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "批准" }));

    expect(await screen.findByText("已批准用于未来报价门禁")).toBeVisible();
    expect(posts).toHaveLength(1);
    expect(posts[0].decision).toBe("approved");
  });
});
