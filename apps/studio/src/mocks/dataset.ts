import authAndIntents from "../../../../docs/product/studio/mocks/endpoints/01-auth-and-intents.json";
import productsAndProjects from "../../../../docs/product/studio/mocks/endpoints/02-products-and-projects.json";
import shotsAndGates from "../../../../docs/product/studio/mocks/endpoints/03-shots-and-gates.json";
import assetsUploadsCreditsMetadata from "../../../../docs/product/studio/mocks/endpoints/04-assets-uploads-credits-metadata.json";
import batchesAspectQuotas from "../../../../docs/product/studio/mocks/endpoints/05-batches-aspect-quotas.json";
import viralReplication from "../../../../docs/product/studio/mocks/endpoints/05-viral-replication.json";
import avatarDubbing from "../../../../docs/product/studio/mocks/endpoints/06-avatar-dubbing.json";
import lifecycleEvents from "../../../../docs/product/studio/mocks/events/project-lifecycle-events.json";
import manifest from "../../../../docs/product/studio/mocks/manifest.json";

export interface MockSample {
  id: string;
  method: string;
  path: string;
  status: number;
  content_type: string;
  request?: unknown;
  response: unknown;
}

export interface MockEventEnvelope {
  sequence: number;
  event_type: string;
  project_id: string;
  occurred_at: string;
  payload: Record<string, unknown>;
}

export interface MockEventSequenceFile {
  project_id: string;
  title: string;
  credit_unit: string;
  provisional: boolean;
  events: MockEventEnvelope[];
}

export const STUDIO_MOCK_MANIFEST = manifest;

export const LOADED_ENDPOINT_FILES: Record<string, { samples: MockSample[] }> = {
  "endpoints/01-auth-and-intents.json": authAndIntents,
  "endpoints/02-products-and-projects.json": productsAndProjects,
  "endpoints/03-shots-and-gates.json": shotsAndGates,
  "endpoints/04-assets-uploads-credits-metadata.json": assetsUploadsCreditsMetadata,
  "endpoints/05-viral-replication.json": viralReplication,
  "endpoints/05-batches-aspect-quotas.json": batchesAspectQuotas,
  "endpoints/06-avatar-dubbing.json": avatarDubbing,
};

export const ALL_MOCK_SAMPLES: MockSample[] = manifest.endpoint_files.flatMap((rel) => {
  const file = LOADED_ENDPOINT_FILES[rel];
  if (!file) {
    throw new Error(`Missing mock endpoint file loader for ${rel}`);
  }
  return file.samples;
});

const SAMPLE_MAP = new Map<string, MockSample>(
  ALL_MOCK_SAMPLES.map((sample) => [sample.id, sample]),
);

export function findMockSample(id: string): MockSample {
  const found = SAMPLE_MAP.get(id);
  if (!found) {
    throw new Error(`Unknown W0-2 mock sample id: ${id}`);
  }
  return found;
}

export function getMockEventSequence(): MockEventSequenceFile {
  return lifecycleEvents;
}
