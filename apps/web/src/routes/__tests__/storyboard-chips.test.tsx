import { render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { TestApp } from "../../test/TestApp";
import { server } from "../../test/server";

const shot = {
  start_seconds: 0,
  end_seconds: 15,
  phase_key: "hook",
  voiceover: "This guarantees results.",
  visual: "Show product",
  action: "Hold product",
  caption: "",
  acceptance_shot: "Product visible",
  product_claims: ["Resealable pouch"],
};

function preflightPayload(supportedFactIds: string[]) {
  return {
    status: "blocked",
    script_id: "script-1",
    version_id: "version-1",
    snapshot_id: "snapshot-1",
    pattern_key: "problem_solution",
    input_digest: "a".repeat(64),
    selected_facts: [{ id: "fact-1", claim_type: "description", claim: "Resealable drink mix pouch", evidence_kind: "user_assertion", evidence_excerpt: "Resealable drink mix pouch", status: "locked" }],
    excluded_facts: [],
    phases: [{ key: "hook", purpose: "Hook", start_seconds: 0, end_seconds: 15 }],
    shots: [{ ...shot, supported_fact_ids: supportedFactIds }],
    validation_report: { acceptable: false, findings: [], blocking: [] },
  };
}

describe("storyboard fact chips", () => {
  it("shows the truncated claim when the preflight contract resolves the chip fact", async () => {
    render(<TestApp initialEntries={["/scripts/script-1/versions/version-1/storyboard-preflight"]} />);

    expect(await screen.findByRole("heading", { name: "事实约束分镜预检" })).toBeVisible();
    const chip = screen.getByTitle("Resealable drink mix pouch (fact-1)");
    expect(chip).toHaveTextContent("Resealable drink mix…");
    expect(screen.queryByText(/^fact:fact-1/)).not.toBeInTheDocument();
  });

  it("keeps the short id and 未加载 hint for a fact outside the preflight contract", async () => {
    server.use(
      http.get("/api/desktop/v1/scripts/:scriptId/versions/:versionId/storyboard-preflight", () =>
        HttpResponse.json(preflightPayload(["fact-1", "fact-gone-123"])),
      ),
    );
    render(<TestApp initialEntries={["/scripts/script-1/versions/version-1/storyboard-preflight"]} />);

    expect(await screen.findByRole("heading", { name: "事实约束分镜预检" })).toBeVisible();
    expect(screen.getByTitle("Resealable drink mix pouch (fact-1)")).toBeVisible();
    expect(screen.getByText(/fact:fact-gon/)).toBeVisible();
    expect(screen.getByText("未加载")).toBeVisible();
  });

  it("keeps review-page chips in short-id form because its queries carry no fact claims", async () => {
    const draft = {
      target_duration_seconds: 15,
      language: "en",
      audience: "buyers",
      snapshot_id: "snapshot-1",
      phases: [{ key: "hook", purpose: "Hook", start_seconds: 0, end_seconds: 15 }],
      shots: [{ ...shot, supported_fact_ids: ["fact-1"] }],
      titles: ["Fact-led draft"],
      tags: ["demo"],
      shooting_list: ["Product visible"],
    };
    const storyboard = {
      id: "storyboard-1",
      script_version_id: "version-1",
      snapshot_id: "snapshot-1",
      selected_fact_ids: ["fact-1"],
      excluded_fact_ids: [],
      pattern_key: "problem_solution",
      pattern_version: "1.0",
      phase_sequence: ["hook"],
      draft,
      validation_report: { acceptable: true, findings: [], blocking: [] },
      preflight_digest: "a".repeat(64),
      storyboard_digest: "b".repeat(64),
      preview_contract_version: "p2.0-animatic-v1",
      created_at: "2026-08-10T12:00:00Z",
    };
    server.use(
      http.get("/api/desktop/v1/storyboards/storyboard-1", () => HttpResponse.json(storyboard)),
      http.get("/api/desktop/v1/storyboards/storyboard-1/preview", () =>
        HttpResponse.json({
          storyboard_id: "storyboard-1",
          storyboard_digest: storyboard.storyboard_digest,
          preview_digest: "c".repeat(64),
          preview_contract_version: "p2.0-animatic-v1",
          image_indexes: [0],
          shots: [{ index: 1, ...draft.shots[0] }],
        }),
      ),
      http.get("/api/desktop/v1/storyboards/storyboard-1/approval", () =>
        HttpResponse.json({ status: "unreviewed", latest_event: null }),
      ),
    );
    render(<TestApp initialEntries={["/storyboards/storyboard-1"]} />);

    expect(await screen.findByRole("heading", { name: "审核版分镜" })).toBeVisible();
    expect(screen.getByText("fact:fact-1")).toBeVisible();
    expect(screen.queryByText("未加载")).not.toBeInTheDocument();
  });
});
