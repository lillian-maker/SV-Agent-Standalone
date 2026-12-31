import type { components } from "../../../api/generated/openapi";

export type StudioProjectDetailOutput = components["schemas"]["StudioProjectDetailOutput"];
export type StudioProjectCreateInput = components["schemas"]["StudioProjectCreateInput"];
export type StudioStoryboardBoundFactItem = components["schemas"]["StudioStoryboardBoundFactItem"];
export type StudioStoryboardGenerationDetailOutput =
  components["schemas"]["StudioStoryboardGenerationDetailOutput"];
export type StudioStoryboardGenerationInput = components["schemas"]["StudioStoryboardGenerationInput"];
export type StudioStoryboardGenerationOutput =
  components["schemas"]["StudioStoryboardGenerationOutput"];
export type StudioStoryboardPreviewOutput = components["schemas"]["StudioStoryboardPreviewOutput"];
export type StudioStoryboardShotPreview = components["schemas"]["StudioStoryboardShotPreview"];
export type GateStateSummary = components["schemas"]["GateStateSummary"];
export type ShotListOutput = components["schemas"]["ShotListOutput"];
export type ShotOutput = components["schemas"]["ShotOutput"];
export type ShotBoundFactItem = components["schemas"]["ShotBoundFactItem"];
export type ShotCreateRequest = components["schemas"]["ShotCreateRequest"];
export type ShotUpdateRequest = components["schemas"]["ShotUpdateRequest"];
export type ShotOrderInput = components["schemas"]["ShotOrderInput"];
export type ShotDispatchOutput = components["schemas"]["ShotDispatchOutput"];
export type BatchShotDispatchOutput = components["schemas"]["BatchShotDispatchOutput"];
export type ShotRegenerateInput = components["schemas"]["ShotRegenerateInput"];
export type ShotVersionOutput = components["schemas"]["ShotVersionOutput"];
export type ShotVersionPage = components["schemas"]["ShotVersionPage"];
export type GateDecisionInput = components["schemas"]["GateDecisionInput"];
export type AssembleInput = components["schemas"]["AssembleInput"];
export type AssembleDispatchOutput = components["schemas"]["AssembleDispatchOutput"];
export type ProjectCancelOutput = components["schemas"]["ProjectCancelOutput"];
export type BudgetOverrideInput = components["schemas"]["BudgetOverrideInput"];
export type BudgetOverrideOutput = components["schemas"]["BudgetOverrideOutput"];
export type DeliveryEnvelopeOutput = components["schemas"]["DeliveryEnvelopeOutput"];
export type VideoProjectReviewOutput = components["schemas"]["VideoProjectReviewOutput"];
export type ReviewCheckOutput = components["schemas"]["ReviewCheckOutput"];
export type CreditEstimateInput = components["schemas"]["CreditEstimateInput"];
export type CreditEstimateOutput = components["schemas"]["CreditEstimateOutput"];
export type StudioMetadataOutput = components["schemas"]["StudioMetadataOutput"];
export type CreditBalanceOutput = components["schemas"]["CreditBalanceOutput"];

export type GateKey = GateStateSummary["gate_key"];
export type TransitionType = ShotOutput["transition_type"];

export type DownstreamInvalidationKind =
  | "none"
  | "voiceover_and_final"
  | "shot_and_final"
  | "all_downstream";

export interface WorkspaceFailureView {
  code: string;
  headline: string;
  creditImpact: string;
  nextAction: string;
  retryable: boolean;
  requiresFactConfirm: boolean;
  requiresBudgetOverride: boolean;
  requiresBilling: boolean;
}

export interface ProjectCancelSummary {
  completedCount: number;
  cancelledCount: number;
  reconcilingCount: number;
  creditsReleasedTotal: number | null;
}

export interface ShotDraftValues {
  visual_prompt: string;
  voiceover_text: string;
  caption_text: string;
  duration_seconds: number;
  transition_type: TransitionType;
  bound_fact_ids: string[];
}
