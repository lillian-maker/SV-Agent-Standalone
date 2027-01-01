import { describe, expect, it } from "vitest";

import type { ProjectStreamEvent } from "../../../../api/types";
import { applyStreamEventToProject, applyStreamEventToShots } from "../statusMap";
import type { ShotListOutput, ShotOutput, StudioProjectDetailOutput } from "../types";

const PROJECT_ID = "22222222-2222-4222-8222-222222222201";
const SHOT_1_ID = "55555555-5555-4555-8555-555555555501";
const SHOT_2_ID = "55555555-5555-4555-8555-555555555502";

function makeShot(id: string, position: number, overrides: Partial<ShotOutput> = {}): ShotOutput {
  return {
    id,
    position,
    visual_prompt: `Shot ${position} visual`,
    voiceover_text: `Shot ${position} voiceover`,
    caption_text: `Shot ${position} caption`,
    duration_seconds: 3,
    transition_type: "none",
    bound_fact_ids: [],
    bound_facts: [],
    status: "generating",
    current_version: 1,
    keyframe_url: null,
    clip_url: null,
    credits_used: 0,
    invalidated_downstream: false,
    latest_error_code: null,
    latest_user_message: null,
    updated_at: "2026-12-31T08:00:00Z",
    ...overrides,
  };
}

function makeEvent(
  sequence: number,
  event_type: ProjectStreamEvent["event_type"],
  payload: Record<string, unknown>,
): ProjectStreamEvent {
  return {
    sequence,
    event_type,
    project_id: PROJECT_ID,
    occurred_at: "2026-12-31T08:00:03Z",
    payload,
  };
}

describe("statusMap stream reducers (W5-FIX4)", () => {
  it("requests refetch when shot.succeeded arrives before shots cache is hydrated", () => {
    const evt = makeEvent(4, "shot.succeeded", {
      shot_id: SHOT_1_ID,
      version: 1,
      duration_seconds: 3,
      credits_settled: 100,
    });
    expect(applyStreamEventToShots(undefined, evt)).toEqual({
      next: undefined,
      needsRefetch: true,
    });
  });

  it("requests refetch when shot.failed arrives before shots cache is hydrated", () => {
    const evt = makeEvent(5, "shot.failed", {
      shot_id: SHOT_1_ID,
      version: 1,
      error_code: "SHOT_GENERATION_FAILED",
      credits_released: 100,
    });
    expect(applyStreamEventToShots(undefined, evt)).toEqual({
      next: undefined,
      needsRefetch: true,
    });
  });

  it("does not request refetch when ephemeral shot.progress arrives before shots cache is hydrated", () => {
    const evt = makeEvent(3, "shot.progress", {
      shot_id: SHOT_1_ID,
      version: 1,
      stage: "video",
      progress_percent: 75,
    });
    expect(applyStreamEventToShots(undefined, evt)).toEqual({
      next: undefined,
      needsRefetch: false,
    });
  });

  it("updates only the target shot on shot.succeeded while preserving sibling object identity", () => {
    const shot1 = makeShot(SHOT_1_ID, 1);
    const shot2 = makeShot(SHOT_2_ID, 2);
    const list: ShotListOutput = {
      project_id: PROJECT_ID,
      total_duration_seconds: 6,
      is_legacy_single_clip: false,
      items: [shot1, shot2],
    };

    const evt = makeEvent(4, "shot.succeeded", {
      shot_id: SHOT_1_ID,
      version: 1,
      duration_seconds: 3,
      credits_settled: 100,
    });
    const res = applyStreamEventToShots(list, evt);

    expect(res.needsRefetch).toBe(false);
    expect(res.next?.items[0].status).toBe("succeeded");
    expect(res.next?.items[0].credits_used).toBe(100);
    expect(res.next?.items[1]).toBe(shot2);
  });

  it("requests refetch when a project event arrives before project cache is hydrated", () => {
    const evt = makeEvent(2, "shot.generation_started", {
      shot_id: SHOT_1_ID,
      version: 1,
    });
    const res = applyStreamEventToProject(undefined as StudioProjectDetailOutput | undefined, evt);
    expect(res).toEqual({
      next: undefined,
      needsRefetch: true,
    });
  });
});
