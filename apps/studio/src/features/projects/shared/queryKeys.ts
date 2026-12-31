/**
 * Shared TanStack Query keys for video project pages.
 * `projectDetail` and `projectShots` MUST stay aligned with the invalidation
 * keys inside `src/features/events/useProjectEventStream.ts`.
 */
export const projectQueryKeys = {
  projectDetail: (projectId: string) => ["studio", "project", projectId] as const,
  projectShots: (projectId: string) => ["studio", "shots", projectId] as const,
  projectReview: (projectId: string) => ["studio", "project-review", projectId] as const,
  projectDeliveryEnvelope: (projectId: string) =>
    ["studio", "project-delivery-envelope", projectId] as const,
  shotVersions: (projectId: string, shotId: string) =>
    ["studio", "shot-versions", projectId, shotId] as const,
  studioMetadata: () => ["studio", "metadata"] as const,
  creditsBalance: () => ["studio", "credits-balance"] as const,
  creditEstimate: (specKey: string) => ["studio", "credit-estimate", specKey] as const,
};
