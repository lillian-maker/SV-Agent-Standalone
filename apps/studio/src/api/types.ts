import type {
  AssetRenditionOutput,
  AssetRenditionRole,
  BatchDetailOutput,
  BatchEstimateOutput,
  BatchListOutput,
  BatchVariantSpecInput,
  CreationIntentInput,
  CreationIntentOutput,
  CreativeComparisonProjection,
  CreativePatternOutput,
  CreditBalanceOutput,
  CreditEstimateInput,
  CreditEstimateOutput,
  CreditLedgerPage,
  CsrfTokenOutput,
  DeriveAspectRatiosOutput,
  DeliveryEnvelopeOutput,
  EcosystemContextPointersModel,
  FactStatus,
  JobEventOutput,
  JobOutput,
  ManualProductCreateInput,
  ManualProductInput,
  MediaAssetDetailOutput,
  MediaAssetKind,
  MediaAssetListOutput,
  MediaAssetProductOptionOutput,
  MediaAssetReviewVerdict,
  MediaAssetRightsStatus,
  MediaAssetUpdateInput,
  MotionReferencePresetInput,
  MotionReferencePresetOutput,
  MotionReferenceUploadOutput,
  ProductDetailOutput,
  ProductFactOutput,
  ProductImportOutput,
  ProductOutput,
  ProductSnapshotWithFactsOutput,
  ProjectCreditUsagePage,
  ResourceTicketOutput,
  SceneKey,
  ScriptGenerationInput,
  ScriptOutput,
  ScriptVersionOutput,
  SessionInfoOutput,
  ShotOutput,
  StoryboardApprovalEventOutput,
  StoryboardApprovalOutput,
  StoryboardPreflight,
  StoryboardPreview,
  StoryboardVersionOutput,
  StudioMediaAssetDetail,
  StudioMediaAssetPage,
  StudioMetadataOutput,
  StudioProductPage,
  StudioProjectCreateInput,
  StudioProjectDetailOutput,
  StudioProjectPage,
  StudioStoryboardBoundFactItem,
  StudioStoryboardGenerationDetailOutput,
  StudioStoryboardGenerationInput,
  StudioStoryboardGenerationOutput,
  StudioStoryboardPreviewOutput,
  StudioStoryboardShotPreview,
  TenantQuotaStatusOutput,
  UploadCompleteOutput,
  UploadInitOutput,
  VersionDiffOutput,
  VideoProjectAssetOutput,
  VideoProjectBriefUpdateInput,
  VideoProjectBudgetOutput,
  VideoProjectDecisionInput,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectLedgerOutput,
  VideoProjectOutput,
  VideoProjectReceiptOutput,
  VideoProjectReviewInput,
  VideoProjectReviewOutput,
  VideoSceneOutput,
  ViralReplicationCreateInput,
  ViralReplicationDetailOutput,
  ViralReplicationPageOutput,
} from "./generated/openapi";

export interface RequestOptions {
  signal?: AbortSignal;
  idempotencyKey?: string;
}

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  request_id: string;
  reason?: string;
  retry_after_seconds?: number;
  promoted_to_project_id?: string;
}

export type StudioSession = SessionInfoOutput;
export type StudioTenant = StudioSession["active_tenant"];
export type CsrfTokenResponse = CsrfTokenOutput;
export type VideoGateDecision = VideoProjectDecisionInput["decision"];

export type BatchCreateOutput = BatchDetailOutput;
export type BatchVariantSpec = BatchVariantSpecInput;
export type CreateStudioProductInput = ManualProductCreateInput;
export type CreditsBalanceOutput = CreditBalanceOutput;
export type CreditsLedgerOutput = CreditLedgerPage;
export type CreditsProjectsUsageOutput = ProjectCreditUsagePage;
export type DirectUploadCompleteOutput = UploadCompleteOutput;
export type DirectUploadCreateOutput = UploadInitOutput;
export type StudioIntentInput = CreationIntentInput;
export type StudioIntentOutput = CreationIntentOutput;
export type StudioProductDetailOutput = ProductDetailOutput;
export type StudioProductListOutput = StudioProductPage;
export type StudioProjectListOutput = StudioProjectPage;
export type StudioQuotasOutput = TenantQuotaStatusOutput;
export type ViralReplicationListOutput = ViralReplicationPageOutput;

export interface ProjectStreamEvent {
  sequence: number;
  event_type: string;
  project_id: string;
  occurred_at: string;
  payload: Record<string, unknown>;
}

export type {
  AssetRenditionOutput,
  AssetRenditionRole,
  BatchEstimateOutput,
  BatchListOutput,
  CreativeComparisonProjection,
  CreativePatternOutput,
  CreditEstimateInput,
  CreditEstimateOutput,
  DeriveAspectRatiosOutput,
  DeliveryEnvelopeOutput,
  EcosystemContextPointersModel,
  FactStatus,
  JobEventOutput,
  JobOutput,
  ManualProductInput,
  MediaAssetDetailOutput,
  MediaAssetKind,
  MediaAssetListOutput,
  MediaAssetProductOptionOutput,
  MediaAssetReviewVerdict,
  MediaAssetRightsStatus,
  MediaAssetUpdateInput,
  MotionReferencePresetInput,
  MotionReferencePresetOutput,
  MotionReferenceUploadOutput,
  ProductFactOutput,
  ProductImportOutput,
  ProductOutput,
  ProductSnapshotWithFactsOutput,
  ResourceTicketOutput,
  SceneKey,
  ScriptGenerationInput,
  ScriptOutput,
  ScriptVersionOutput,
  ShotOutput,
  StoryboardApprovalEventOutput,
  StoryboardApprovalOutput,
  StoryboardPreflight,
  StoryboardPreview,
  StoryboardVersionOutput,
  StudioMediaAssetDetail,
  StudioMediaAssetPage,
  StudioMetadataOutput,
  StudioProjectCreateInput,
  StudioProjectDetailOutput,
  StudioStoryboardBoundFactItem,
  StudioStoryboardGenerationDetailOutput,
  StudioStoryboardGenerationInput,
  StudioStoryboardGenerationOutput,
  StudioStoryboardPreviewOutput,
  StudioStoryboardShotPreview,
  VersionDiffOutput,
  VideoProjectAssetOutput,
  VideoProjectBriefUpdateInput,
  VideoProjectBudgetOutput,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectLedgerOutput,
  VideoProjectOutput,
  VideoProjectReceiptOutput,
  VideoProjectReviewInput,
  VideoProjectReviewOutput,
  VideoSceneOutput,
  ViralReplicationCreateInput,
  ViralReplicationDetailOutput,
};
