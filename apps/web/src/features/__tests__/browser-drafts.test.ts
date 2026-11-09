import { describe, expect, it } from "vitest";

import type { BrowserNewTaskDraft } from "../sv-agent/state/browserNewTaskDrafts";
import {
  NEW_TASK_DRAFT_STORAGE_KEY,
  clearUnreadableBrowserDrafts as clearUnreadableBrowserNewTaskDrafts,
  readBrowserNewTaskDrafts,
} from "../sv-agent/state/browserNewTaskDrafts";
import {
  TASK_DRAFT_STORAGE_KEY,
  clearUnreadableBrowserDrafts,
  readBrowserTaskDrafts,
  removeBrowserTaskDraft,
} from "../sv-agent/state/browserTaskDrafts";

function legacyDraft(draftId: string) {
  return {
    draft_id: draftId,
    subject: `Subject ${draftId}`,
    decision_question: "Which moment should the brief explore?",
    updated_at: "2026-10-21T13:00:00Z",
  };
}

function seedV1(drafts: unknown[]) {
  window.sessionStorage.setItem(
    TASK_DRAFT_STORAGE_KEY,
    JSON.stringify({ schema_version: "sv-task-drafts/v1", drafts }),
  );
}

function readV1Envelope(): { schema_version: string; drafts: unknown[] } {
  const raw = window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY);
  if (!raw) throw new Error("v1 envelope missing");
  return JSON.parse(raw) as { schema_version: string; drafts: unknown[] };
}

function validV2Draft(draftId: string): BrowserNewTaskDraft {
  return {
    draft_id: draftId,
    created_at: "2026-10-20T10:00:00Z",
    updated_at: "2026-10-21T10:00:00Z",
    goal_track: "brand_voice_social_resonance",
    decision_question: "哪个反应机制值得继续研究？",
    reference_url: "https://www.tiktok.com/@reference/video/111",
    subject: `Subject ${draftId}`,
    platform: "tiktok",
    market: "US",
    language: "zh-CN",
    performance_window: {
      start: "2026-10-01",
      end: "2026-10-07",
      timezone: "UTC",
    },
    stop_condition: "收集到 3 条可用素材后停止",
    claim_scope: "no_product_claims",
    product_snapshot_id: null,
    initial_rights_state: "unknown",
    initial_child_safety_state: "unknown",
    boundary_acknowledgements: {
      rights_requires_separate_human_gate: true,
      child_safety_requires_separate_human_gate: true,
    },
  };
}

function seedV2(drafts: unknown[]) {
  window.sessionStorage.setItem(
    NEW_TASK_DRAFT_STORAGE_KEY,
    JSON.stringify({ schema_version: "sv-new-task-drafts/v2", drafts }),
  );
}

function denyingStorage(getValue: string | null): Storage {
  return {
    getItem: () => getValue,
    setItem: () => {
      throw new DOMException("Storage denied", "SecurityError");
    },
    removeItem: () => {
      throw new DOMException("Storage denied", "SecurityError");
    },
  } as unknown as Storage;
}

describe("removeBrowserTaskDraft", () => {
  it("removes exactly the targeted draft and keeps the envelope version", () => {
    seedV1([legacyDraft("draft-1"), legacyDraft("draft-2")]);

    expect(removeBrowserTaskDraft(window.sessionStorage, "draft-1")).toBe(true);

    const envelope = readV1Envelope();
    expect(envelope.schema_version).toBe("sv-task-drafts/v1");
    expect(envelope.drafts).toEqual([legacyDraft("draft-2")]);
    expect(readBrowserTaskDrafts(window.sessionStorage)).toEqual({
      drafts: [legacyDraft("draft-2")],
      invalidDraftIgnored: false,
    });
  });

  it("returns false and writes nothing when the draft id is absent", () => {
    seedV1([legacyDraft("draft-1")]);
    const before = window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY);

    expect(removeBrowserTaskDraft(window.sessionStorage, "draft-missing")).toBe(false);
    expect(window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY)).toBe(before);
  });

  it("returns false when there is nothing stored or no storage at all", () => {
    expect(removeBrowserTaskDraft(window.sessionStorage, "draft-1")).toBe(false);
    expect(removeBrowserTaskDraft(null, "draft-1")).toBe(false);
  });

  it("returns false and does not throw when storage denies the write", () => {
    const stored = JSON.stringify({
      schema_version: "sv-task-drafts/v1",
      drafts: [legacyDraft("draft-1")],
    });
    expect(() =>
      removeBrowserTaskDraft(denyingStorage(stored), "draft-1"),
    ).not.toThrow();
    expect(removeBrowserTaskDraft(denyingStorage(stored), "draft-1")).toBe(false);
  });
});

describe("clearUnreadableBrowserDrafts (v1)", () => {
  it("drops invalid entries and keeps valid ones with the same envelope version", () => {
    seedV1([
      legacyDraft("draft-1"),
      { draft_id: "broken" },
      legacyDraft("draft-2"),
    ]);

    expect(clearUnreadableBrowserDrafts(window.sessionStorage)).toBe(true);

    const envelope = readV1Envelope();
    expect(envelope.schema_version).toBe("sv-task-drafts/v1");
    expect(envelope.drafts).toEqual([legacyDraft("draft-1"), legacyDraft("draft-2")]);
    expect(readBrowserTaskDrafts(window.sessionStorage).invalidDraftIgnored).toBe(false);
  });

  it("removes the key when the envelope is unparseable as a whole", () => {
    window.sessionStorage.setItem(TASK_DRAFT_STORAGE_KEY, "{not-json");

    expect(clearUnreadableBrowserDrafts(window.sessionStorage)).toBe(true);
    expect(window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY)).toBeNull();
    expect(readBrowserTaskDrafts(window.sessionStorage).invalidDraftIgnored).toBe(false);
  });

  it("removes the key when the envelope schema does not match", () => {
    window.sessionStorage.setItem(
      TASK_DRAFT_STORAGE_KEY,
      JSON.stringify({ schema_version: "sv-task-drafts/v0", drafts: [] }),
    );

    expect(clearUnreadableBrowserDrafts(window.sessionStorage)).toBe(true);
    expect(window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY)).toBeNull();
  });

  it("returns false when every stored entry is already readable", () => {
    seedV1([legacyDraft("draft-1")]);
    const before = window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY);

    expect(clearUnreadableBrowserDrafts(window.sessionStorage)).toBe(false);
    expect(window.sessionStorage.getItem(TASK_DRAFT_STORAGE_KEY)).toBe(before);
  });

  it("returns false and does not throw when storage denies removal", () => {
    expect(() => clearUnreadableBrowserDrafts(denyingStorage("{not-json"))).not.toThrow();
    expect(clearUnreadableBrowserDrafts(denyingStorage("{not-json"))).toBe(false);
  });

  it("returns false and does not throw when storage denies the rewrite", () => {
    const stored = JSON.stringify({
      schema_version: "sv-task-drafts/v1",
      drafts: [{ draft_id: "broken" }],
    });
    expect(() => clearUnreadableBrowserDrafts(denyingStorage(stored))).not.toThrow();
    expect(clearUnreadableBrowserDrafts(denyingStorage(stored))).toBe(false);
  });
});

describe("clearUnreadableBrowserDrafts (v2)", () => {
  it("drops invalid entries and keeps valid v2 drafts", () => {
    seedV2([
      validV2Draft("draft-v2-1"),
      { draft_id: "broken" },
      validV2Draft("draft-v2-2"),
    ]);

    expect(clearUnreadableBrowserNewTaskDrafts(window.sessionStorage)).toBe(true);

    const read = readBrowserNewTaskDrafts(window.sessionStorage);
    expect(read.invalidDraftIgnored).toBe(false);
    expect(read.drafts.map((draft) => draft.draft_id)).toEqual([
      "draft-v2-1",
      "draft-v2-2",
    ]);
    const raw = window.sessionStorage.getItem(NEW_TASK_DRAFT_STORAGE_KEY);
    expect(raw).not.toBeNull();
    expect((JSON.parse(raw as string) as { schema_version: string }).schema_version).toBe(
      "sv-new-task-drafts/v2",
    );
  });

  it("removes the key when the envelope is unparseable as a whole", () => {
    window.sessionStorage.setItem(NEW_TASK_DRAFT_STORAGE_KEY, "%%%");

    expect(clearUnreadableBrowserNewTaskDrafts(window.sessionStorage)).toBe(true);
    expect(window.sessionStorage.getItem(NEW_TASK_DRAFT_STORAGE_KEY)).toBeNull();
    expect(readBrowserNewTaskDrafts(window.sessionStorage).invalidDraftIgnored).toBe(false);
  });

  it("returns false and does not throw when storage denies the write", () => {
    const stored = JSON.stringify({
      schema_version: "sv-new-task-drafts/v2",
      drafts: [{ draft_id: "broken" }],
    });
    expect(() =>
      clearUnreadableBrowserNewTaskDrafts(denyingStorage(stored)),
    ).not.toThrow();
    expect(clearUnreadableBrowserNewTaskDrafts(denyingStorage(stored))).toBe(false);
  });
});
