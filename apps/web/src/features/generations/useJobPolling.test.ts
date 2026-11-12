import { describe, expect, it } from "vitest";

import {
  jobEventsPollingInterval,
  jobPollingInterval,
} from "./useJobPolling";

describe("jobPollingInterval", () => {
  it("stops for hidden, paused and terminal jobs", () => {
    expect(jobPollingInterval({ pause: false, hidden: true, state: "queued", failureCount: 0 })).toBe(false);
    expect(jobPollingInterval({ pause: true, hidden: false, state: "queued", failureCount: 0 })).toBe(false);
    expect(jobPollingInterval({ pause: false, hidden: false, state: "succeeded", failureCount: 0 })).toBe(false);
    expect(jobPollingInterval({ pause: false, hidden: false, state: "failed", failureCount: 0 })).toBe(false);
    expect(jobPollingInterval({ pause: false, hidden: false, state: "validation_failed", failureCount: 0 })).toBe(false);
  });

  it("backs off failed reads with a finite cap", () => {
    expect(jobPollingInterval({ pause: false, hidden: false, state: "queued", failureCount: 0 })).toBe(1_000);
    expect(jobPollingInterval({ pause: false, hidden: false, state: "queued", failureCount: 2 })).toBe(4_000);
    expect(jobPollingInterval({ pause: false, hidden: false, state: "queued", failureCount: 12 })).toBe(30_000);
  });
});

describe("jobEventsPollingInterval", () => {
  it("stops for hidden pages, terminal jobs and dead-lettered delivery", () => {
    expect(jobEventsPollingInterval({ hidden: true, jobState: "queued", lastEventType: undefined })).toBe(false);
    expect(jobEventsPollingInterval({ hidden: false, jobState: "succeeded", lastEventType: undefined })).toBe(false);
    expect(jobEventsPollingInterval({ hidden: false, jobState: "failed", lastEventType: undefined })).toBe(false);
    expect(jobEventsPollingInterval({ hidden: false, jobState: "validation_failed", lastEventType: undefined })).toBe(false);
    expect(
      jobEventsPollingInterval({ hidden: false, jobState: "queued", lastEventType: "dispatch_dead_lettered" }),
    ).toBe(false);
  });

  it("keeps a bounded one-second cadence while the job is live", () => {
    expect(jobEventsPollingInterval({ hidden: false, jobState: "queued", lastEventType: "job.started" })).toBe(1_000);
    expect(jobEventsPollingInterval({ hidden: false, jobState: undefined, lastEventType: undefined })).toBe(1_000);
  });
});
