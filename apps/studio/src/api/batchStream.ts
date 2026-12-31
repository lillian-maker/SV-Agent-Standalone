import { apiUrl, assertAllowedEndpoint, encodePathSegment } from "./http";

/**
 * Opens the single batch-level SSE progress stream (never open per-variant project streams).
 */
export function openBatchEventStream(
  batchId: string,
  afterSequence: number,
  signal: AbortSignal,
): Promise<Response> {
  const path = `/api/v1/studio/batches/${encodePathSegment(batchId)}/events/stream?after_sequence=${Math.max(0, Math.floor(afterSequence))}`;
  const headers = new Headers({ Accept: "text/event-stream" });
  if (afterSequence > 0) {
    headers.set("Last-Event-ID", String(Math.floor(afterSequence)));
  }
  return fetch(apiUrl(assertAllowedEndpoint(path)), {
    method: "GET",
    credentials: "same-origin",
    headers,
    signal,
  });
}
