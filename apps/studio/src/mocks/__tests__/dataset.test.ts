import { describe, expect, it } from "vitest";

import {
  ALL_MOCK_SAMPLES,
  LOADED_ENDPOINT_FILES,
  STUDIO_MOCK_MANIFEST,
  findMockSample,
  getMockEventSequence,
} from "../dataset";

describe("W0-2 shared mock dataset loader", () => {
  it("loads every endpoint file declared in docs/product/studio/mocks/manifest.json", () => {
    expect(STUDIO_MOCK_MANIFEST.endpoint_files).toContain("endpoints/05-viral-replication.json");
    expect(STUDIO_MOCK_MANIFEST.endpoint_files).toContain("endpoints/05-batches-aspect-quotas.json");
    for (const rel of STUDIO_MOCK_MANIFEST.endpoint_files) {
      expect(LOADED_ENDPOINT_FILES[rel]).toBeDefined();
      expect(LOADED_ENDPOINT_FILES[rel].samples.length).toBeGreaterThan(0);
    }
    expect(ALL_MOCK_SAMPLES.length).toBeGreaterThan(100);
    expect(findMockSample("viral-replication-create-ok").status).toBe(201);
    expect(findMockSample("batches-create-ok").status).toBe(201);
  });

  it("loads strictly monotonic lifecycle events", () => {
    const seq = getMockEventSequence();
    expect(seq.events.length).toBeGreaterThan(0);
    for (let i = 1; i < seq.events.length; i += 1) {
      expect(seq.events[i].sequence).toBe(seq.events[i - 1].sequence + 1);
    }
  });
});
