import type {
  ApprovalDecision as GeneratedApprovalDecision,
  ApprovalDecisionState as GeneratedApprovalDecisionState,
  ApprovalGateKind as GeneratedApprovalGateKind,
  ApprovalReplayOutput,
  ApprovalScopeState as GeneratedApprovalScopeState,
  ArtifactStatus as GeneratedArtifactStatus,
  ArtifactType as GeneratedArtifactType,
  AssetKind,
  AssetRenditionOutput,
  AssetRenditionRole,
  BillingProductOutput,
  BillingSummaryOutput,
  BillingTotalOutput,
  CandidateProjection,
  PointsLedgerEntryOutput,
  ProjectUsageAttributionOutput,
  ProjectsUsageOutput,
  SetupWizardOutput,
  SetupWizardRequirementOutput,
  SetupWizardSceneReadinessOutput,
  VideoProjectLedgerOutput,
  ComparisonFact as GeneratedComparisonFact,
  ComparisonFinding as GeneratedComparisonFinding,
  CreativeComparisonProjection as GeneratedCreativeComparisonProjection,
  CreativePatternContractOutput,
  CreativePatternOutput,
  EvidenceArtifactWorkspaceOutput,
  EvidenceAvailabilityProjection,
  EvidenceComparisonAvailableOutput,
  EvidenceComparisonUnavailableOutput,
  EvidenceLevel as GeneratedEvidenceLevel,
  EvidencePlaneKind as GeneratedEvidencePlaneKind,
  EvidenceSubjectOutput,
  EvidenceWindowOutput,
  FactClaimEvidenceOutput,
  FactGateClaimOutput,
  FactStatus as GeneratedFactStatus,
  FactTraceabilityOutput,
  FindingSeverity,
  HumanReviewOutput,
  JobEventOutput,
  JobOutput,
  ManualProductInput as GeneratedManualProductInput,
  MediaAssetDetailOutput,
  MediaAssetEventOutput,
  MediaAssetEventType,
  MediaAssetItemOutput,
  MediaAssetKind,
  MediaAssetListOutput,
  MediaAssetProductOptionOutput,
  MediaAssetReuseRole,
  MediaAssetReviewVerdict,
  MediaAssetRightsStatus,
  MediaAssetStorageStatus,
  MediaAssetUpdateInput,
  MissionControlOutput,
  MissionNextSafeActionOutput,
  MissionPlanStepOutput,
  MotionReferencePresetInput as GeneratedMotionReferencePresetInput,
  MotionReferencePresetOutput,
  MotionReferenceUploadOutput,
  PendingReconciliationOutput,
  ProductFactOutput,
  ProductImportOutput as GeneratedProductImportOutput,
  ProductOutput,
  ProductSnapshotOutput,
  ProductSnapshotWithFactsOutput,
  ProofLevel as GeneratedProofLevel,
  ProviderDeleteOutput,
  ProviderSettingListOutput,
  ProviderSettingOutput,
  ProviderSettingUpdateInput,
  ProviderTestOutput,
  ReconciliationInput,
  ReconciliationRecordOutput,
  ReconciliationStateOutput,
  ReplayTimelineKind as GeneratedReplayTimelineKind,
  ResourceTicketOutput as GeneratedResourceTicketOutput,
  ReviewCheckOutput,
  ReviewFactsOutput,
  ReusedAssetInput,
  RunState,
  SceneKey,
  SceneInputOutput,
  SceneStepOutput,
  ScriptDraft as GeneratedScriptDraft,
  ScriptGenerationInput as GeneratedScriptGenerationInput,
  ScriptOutput,
  ScriptPhase as GeneratedScriptPhase,
  ScriptShot as GeneratedScriptShot,
  ScriptVersionOutput,
  SemanticDifference as GeneratedSemanticDifference,
  StageKey,
  StageStatus,
  StoryboardApprovalEventOutput,
  StoryboardApprovalOutput,
  StoryboardFact as GeneratedStoryboardFact,
  StoryboardPreflight as GeneratedStoryboardPreflight,
  StoryboardPreview as GeneratedStoryboardPreview,
  StoryboardPreviewShot as GeneratedStoryboardPreviewShot,
  StoryboardVersionOutput,
  TaskInboxItemOutput,
  TaskInboxLane as GeneratedTaskInboxLane,
  TaskInboxOrderingReason as GeneratedTaskInboxOrderingReason,
  TaskInboxOutput,
  TtsVoiceListOutput,
  TtsVoiceOutput,
  ValidationFinding as GeneratedValidationFinding,
  ValidationReport as GeneratedValidationReport,
  VersionDiffOutput,
  VideoProjectAssetOutput,
  VideoProjectBriefUpdateInput,
  VideoProjectBudgetOutput,
  VideoProjectDecisionInput,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectOutput,
  VideoProjectReceiptOutput,
  VideoProjectReviewInput,
  VideoProjectReviewOutput,
  VideoProjectStatus as GeneratedVideoProjectStatus,
  VideoProjectStepOutput,
  VideoSceneOutput,
  VideoStepStatus as GeneratedVideoStepStatus,
  WorkspaceAvailability,
} from "./generated/openapi";

export type {
  AssetKind,
  EvidenceComparisonAvailableOutput,
  EvidenceComparisonUnavailableOutput,
  FactClaimEvidenceOutput,
  FindingSeverity,
  GeneratedManualProductInput as ManualProductInput,
  GeneratedProductImportOutput as ProductImportOutput,
  GeneratedResourceTicketOutput as ResourceTicketOutput,
  GeneratedScriptDraft as ScriptDraft,
  GeneratedScriptGenerationInput as ScriptGenerationInput,
  GeneratedValidationReport as ValidationReport,
  VideoProjectBriefUpdateInput,
  VideoProjectDecisionInput,
  VideoProjectDuplicateInput,
  VideoProjectInput,
  VideoProjectReviewInput,
};

export interface RequestOptions {
  signal?: AbortSignal;
}

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  request_id: string;
  reason?: string;
}

export interface SoulRefusedEnvelope {
  state: "refused";
  code: string;
}

export interface SoulErrorBody {
  code: string;
  message: string;
  field?: string;
  reason_code?: string;
  reason?: string;
}

export interface SoulErrorEnvelope {
  error: SoulErrorBody;
  request_id?: string;
}

export type FactStatus = GeneratedFactStatus;
export type ProductFact = ProductFactOutput;
export type ProductSnapshot = ProductSnapshotOutput;
export type Product = ProductOutput;
export type ProductSnapshotWithFacts = ProductSnapshotWithFactsOutput;

export type TaskInboxLane = GeneratedTaskInboxLane;
export type TaskInboxOrderingReason = GeneratedTaskInboxOrderingReason;
export type TaskInboxItem = TaskInboxItemOutput;
export type TaskInboxProjection = TaskInboxOutput;

export type MissionControlRunState = RunState;
export type MissionControlStageStatus = StageStatus;
export type MissionControlStageKey = StageKey;
export type AgentCommandIntent = NonNullable<
  MissionNextSafeActionOutput["interaction_intent"]
>;
export type MissionPlanStep = MissionPlanStepOutput;
export type MissionControlProjection = MissionControlOutput;

export type EvidenceArtifactType = GeneratedArtifactType;
export type EvidenceArtifactStatus = GeneratedArtifactStatus;
export type EvidenceLevel = GeneratedEvidenceLevel;
export type ProofLevel = GeneratedProofLevel;
export type EvidencePlaneKind = GeneratedEvidencePlaneKind;
export type EvidenceAvailabilityState = WorkspaceAvailability;
export type EvidenceSubjectSummary = EvidenceSubjectOutput;
export type EvidenceWindowSummary = EvidenceWindowOutput;
export type EvidenceComparison =
  | EvidenceComparisonAvailableOutput
  | EvidenceComparisonUnavailableOutput;
export type EvidenceArtifactsProjection = EvidenceArtifactWorkspaceOutput;

export type ApprovalDecision = GeneratedApprovalDecision;
export type ApprovalDecisionState = GeneratedApprovalDecisionState;
export type ApprovalScopeState = GeneratedApprovalScopeState;
export type ApprovalGateKind = GeneratedApprovalGateKind;
export type ReplayTimelineKind = GeneratedReplayTimelineKind;
export type ApprovalReplayProjection = ApprovalReplayOutput;

export type Job = JobOutput;
export type JobEvent = JobEventOutput;

export type CreativePattern = CreativePatternOutput;
export type PatternDefinition = CreativePatternContractOutput;
export type ScriptPhase = GeneratedScriptPhase;
export type ScriptShot = GeneratedScriptShot;
export type ValidationFinding = GeneratedValidationFinding;
export type ScriptVersion = ScriptVersionOutput;
export type ScriptResource = ScriptOutput;

export type StoryboardFact = GeneratedStoryboardFact;
export type StoryboardPreflight = GeneratedStoryboardPreflight;
export type StoryboardVersion = StoryboardVersionOutput;
export type StoryboardPreviewShot = GeneratedStoryboardPreviewShot;
export type StoryboardPreview = GeneratedStoryboardPreview;
export type StoryboardApprovalEvent = StoryboardApprovalEventOutput;
export type StoryboardApproval = StoryboardApprovalOutput;

export type VersionDiff = VersionDiffOutput;
export type ComparisonFinding = GeneratedComparisonFinding;
export type ComparisonCandidate = CandidateProjection;
export type SemanticDifference = GeneratedSemanticDifference;
export type ComparisonFact = GeneratedComparisonFact;
export type ComparisonEvidence = EvidenceAvailabilityProjection;
export type CreativeComparisonProjection = GeneratedCreativeComparisonProjection;

export type VideoProjectStatus = GeneratedVideoProjectStatus;
export type VideoGateDecision = VideoProjectDecisionInput["decision"];
export type VideoStepStatus = GeneratedVideoStepStatus;
export type VideoProjectStep = VideoProjectStepOutput;
export type VideoProjectAsset = VideoProjectAssetOutput;
export type FactBindingMode = NonNullable<VideoProjectOutput["fact_binding_mode"]>;
export type FactGateClaim = FactGateClaimOutput;
export type FactTraceability = FactTraceabilityOutput;
export type VideoProject = VideoProjectOutput;
export type SceneInputKind = SceneInputOutput["kind"];
export type SceneInput = SceneInputOutput;
export type SceneStepDefinition = SceneStepOutput;
export type VideoScene = VideoSceneOutput;
export type VideoProjectReceipt = VideoProjectReceiptOutput;

export interface FactGateFinding {
  stage: FactGateClaim["stage"];
  path: string;
  rule_id: string;
  message: string;
  offending_text: string | null;
  missing_fact_id: string | null;
  missing_fact_claim: string | null;
  missing_fact_status: string | null;
  confirm_path: string | null;
}

export interface FactGateReport {
  passed: boolean;
  stage: FactGateClaim["stage"];
  binding_mode: FactBindingMode;
  product_id: string | null;
  fact_snapshot_id: string | null;
  confirm_path: string | null;
  claims: FactGateClaim[];
  findings: FactGateFinding[];
}

export type ReconciliationOperation = PendingReconciliationOutput["operation"];
export type ReconciliationResolution = ReconciliationRecordOutput["resolution"];
export type PendingReconciliationItem = PendingReconciliationOutput;
export type ReconciliationRecord = ReconciliationRecordOutput;
export type ReconciliationState = ReconciliationStateOutput;
export type ReconcileStepInput = ReconciliationInput;

export type VideoProjectBudget = VideoProjectBudgetOutput;
export type ReviewCheck = ReviewCheckOutput;
export type ReviewFacts = ReviewFactsOutput;
export type HumanReview = HumanReviewOutput;
export type VideoProjectReview = VideoProjectReviewOutput;

export type ProviderKind = ProviderSettingOutput["kinds"][number];
export type ProviderSetting = ProviderSettingOutput;
export type ProviderSettingList = ProviderSettingListOutput;
export type ProviderSettingUpdate = ProviderSettingUpdateInput;
export type ProviderTestResult = ProviderTestOutput;
export type ProviderDeleteResult = ProviderDeleteOutput;
export type TtsVoice = TtsVoiceOutput;
export type TtsVoiceList = TtsVoiceListOutput;

export type BillingTotal = BillingTotalOutput;
export type BillingProductTotal = BillingProductOutput;
export type BillingSummary = BillingSummaryOutput;
export type ProjectsUsage = ProjectsUsageOutput;
export type ProjectUsageAttribution = ProjectUsageAttributionOutput;
export type PointsLedgerEntry = PointsLedgerEntryOutput;
export type VideoProjectLedger = VideoProjectLedgerOutput;
export type SetupWizard = SetupWizardOutput;
export type SetupWizardRequirement = SetupWizardRequirementOutput;
export type SetupWizardSceneReadiness = SetupWizardSceneReadinessOutput;

export type MotionReferencePreset = MotionReferencePresetOutput;
export type MotionReferencePresetInput = GeneratedMotionReferencePresetInput;
export type MotionReferenceUpload = MotionReferenceUploadOutput;

export type {
  AssetRenditionOutput,
  AssetRenditionRole,
  MediaAssetDetailOutput,
  MediaAssetEventOutput,
  MediaAssetEventType,
  MediaAssetItemOutput,
  MediaAssetKind,
  MediaAssetListOutput,
  MediaAssetProductOptionOutput,
  MediaAssetReuseRole,
  MediaAssetReviewVerdict,
  MediaAssetRightsStatus,
  MediaAssetStorageStatus,
  MediaAssetUpdateInput,
  ReusedAssetInput,
  SceneKey,
};
