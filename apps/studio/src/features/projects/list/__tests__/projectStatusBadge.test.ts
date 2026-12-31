import { describe, expect, it } from "vitest";

import { createMessagesByLocale } from "../../../create/messages";
import { projectListMessagesByLocale } from "../messages";
import { resolveProjectStatusBadge } from "../projectStatusBadge";

describe("resolveProjectStatusBadge", () => {
  it("maps completed status without partial failure flag", () => {
    expect(
      resolveProjectStatusBadge({
        status: "completed",
        completed_shot_count: 5,
        shot_count: 5,
      }),
    ).toEqual({
      labelKey: "statusCompleted",
      kind: "success",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "completed",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusCompleted",
      kind: "success",
      isPartialFailure: false,
    });
  });

  it("distinguishes failed with zero completed shots from partial failure", () => {
    expect(
      resolveProjectStatusBadge({
        status: "failed",
        completed_shot_count: 0,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusFailed",
      kind: "risk",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "failed",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusPartialFailure",
      kind: "risk",
      isPartialFailure: true,
    });

    expect(
      resolveProjectStatusBadge({
        status: "failed",
        completed_shot_count: 2,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusPartialFailure",
      kind: "risk",
      isPartialFailure: true,
    });
  });

  it("treats out-of-range and invalid failed shot counts as plain failed", () => {
    const boundaryCases = [
      { completed_shot_count: 3, shot_count: 3 },
      { completed_shot_count: 4, shot_count: 3 },
      { completed_shot_count: 0, shot_count: 0 },
      { completed_shot_count: -1, shot_count: 3 },
      { completed_shot_count: Number.NaN, shot_count: 3 },
      { completed_shot_count: 1, shot_count: Number.NaN },
    ];

    for (const counts of boundaryCases) {
      expect(
        resolveProjectStatusBadge({
          status: "failed",
          ...counts,
        }),
      ).toEqual({
        labelKey: "statusFailed",
        kind: "risk",
        isPartialFailure: false,
      });
    }
  });

  it("maps remaining known and unknown statuses", () => {
    expect(
      resolveProjectStatusBadge({
        status: "blocked",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusBlocked",
      kind: "risk",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "running",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusRunning",
      kind: "neutral",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "awaiting_gate",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusAwaitingGate",
      kind: "neutral",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "cancelled",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusCancelled",
      kind: "neutral",
      isPartialFailure: false,
    });

    expect(
      resolveProjectStatusBadge({
        status: "pending_reconciliation",
        completed_shot_count: 1,
        shot_count: 3,
      }),
    ).toEqual({
      labelKey: "statusReconciling",
      kind: "neutral",
      isPartialFailure: false,
    });

    for (const status of ["draft", "unexpected_status", ""]) {
      expect(
        resolveProjectStatusBadge({
          status,
          completed_shot_count: 1,
          shot_count: 3,
        }),
      ).toEqual({
        labelKey: "statusDraft",
        kind: "neutral",
        isPartialFailure: false,
      });
    }
  });

  it("keeps zh-CN and en-US partial failure copy aligned in both features", () => {
    expect(createMessagesByLocale["zh-CN"].statusPartialFailure).toBe("部分失败");
    expect(createMessagesByLocale["en-US"].statusPartialFailure).toBe("Partial failure");
    expect(projectListMessagesByLocale["zh-CN"].statusPartialFailure).toBe("部分失败");
    expect(projectListMessagesByLocale["en-US"].statusPartialFailure).toBe("Partial failure");
  });
});
