/**
 * Auto-generated from FastAPI OpenAPI 3.1 schema (offline export).
 * Do not edit manually. Regenerate with:
 *   uv run --project apps/api python -m tools.ci.generate_openapi_types
 */

export interface components {
  schemas: {
    AiDisclosureOutput: {
      badge_text?: string | null;
      implicit_metadata_applied: boolean;
      locale: string;
      policy_version: string;
      required: boolean;
      target_region?: string | null;
      user_opted_out_visible_badge: boolean;
      visible_badge_applied: boolean;
    };
    ApprovalAuditOutput: {
      run_revision: number;
      task_revision: number;
    };
    ApprovalCardOutput: {
      audit: components["schemas"]["ApprovalAuditOutput"];
      decided_at: string | null;
      decision: components["schemas"]["ApprovalDecision"] | null;
      decision_state: components["schemas"]["ApprovalDecisionState"];
      evidence: Array<string>;
      explicit_non_effects: Array<string>;
      gate_kind: components["schemas"]["ApprovalGateKind"];
      limitations: Array<string>;
      predicted_effects: Array<string>;
      request_version: number;
      scope_state: components["schemas"]["ApprovalScopeState"];
      stale_conditions: Array<string>;
      target_artifact_type: components["schemas"]["ArtifactType"];
      target_version: number;
    };
    ApprovalDecision: "approve" | "reject" | "request_evidence" | "stop";
    ApprovalDecisionState: "pending" | "decided";
    ApprovalGateKind: "fact" | "replication_contract" | "storyboard" | "reference_rights" | "child_safety" | "media_integrity" | "source_use" | "originality" | "legal" | "commercial" | "platform" | "deployment" | "production";
    ApprovalReplayOutput: {
      approvals: Array<components["schemas"]["ApprovalCardOutput"]>;
      approvals_truncated: boolean;
      authority: "postgresql";
      decision_available: false;
      decision_vocabulary: Array<components["schemas"]["ApprovalDecision"]>;
      explicit_non_effects: Array<string>;
      run: components["schemas"]["ApprovalReplayRunOutput"] | null;
      schema_version: "sv-approval-replay/v1";
      summary: components["schemas"]["ApprovalReplaySummaryOutput"];
      task: components["schemas"]["ApprovalReplayTaskOutput"];
      timeline: components["schemas"]["ReplayTimelineOutput"];
    };
    ApprovalReplayRunOutput: {
      run_id: string;
      run_revision: number;
      state: components["schemas"]["RunState"];
    };
    ApprovalReplaySummaryOutput: {
      decided: number;
      pending: number;
      stale: number;
    };
    ApprovalReplayTaskOutput: {
      subject: string;
      task_id: string;
      task_revision: number;
    };
    ApprovalScopeState: "current" | "stale";
    ArtifactStatus: "draft" | "validated" | "awaiting_approval" | "blocked" | "approved" | "stale" | "superseded" | "final_with_limits";
    ArtifactType: "reference_bundle" | "decomposition_map" | "pattern_hypothesis" | "replication_plan" | "fact_map" | "replication_contract" | "adaptation_package" | "media_integrity_record" | "replication_finding";
    AssembleDispatchOutput: {
      credits_reserved: number | null;
      project_id: string;
      provisional: boolean;
      status: string;
    };
    AssembleInput: {
      enable_background_music?: boolean;
      transition_type?: "none" | "fade" | "dissolve" | "wipe_left" | "slide_left" | null;
      voice_id?: string | null;
    };
    AssetKind: "source_video" | "live_footage";
    AssetRenditionOutput: {
      created_at: string;
      duration_seconds: number | null;
      has_audio: boolean | null;
      height: number | null;
      id: string;
      is_primary: boolean;
      mime_type: string;
      rendition_role: components["schemas"]["AssetRenditionRole"];
      sha256: string | null;
      size_bytes: number | null;
      storage_status: components["schemas"]["MediaAssetStorageStatus"];
      video_codec: string | null;
      width: number | null;
    };
    AssetRenditionRole: "original" | "preview_contact_sheet" | "subtitle_sidecar" | "proxy_thumbnail";
    AssetReuseInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      target_duration_seconds: 15 | 30;
      title: string;
    };
    AudiencePolicyDefinition: {
      allowed_slots?: Array<string>;
      mode?: "record_only" | "server_owned_profile";
      profile_key?: "general" | "study_routine" | "work_routine" | "home_routine" | "on_the_go" | null;
    };
    AuthAccountItem: {
      id: string | null;
      kind: string;
      name: string;
      role: string;
      tenant_id: string;
    };
    AuthAccountsOutput: {
      accounts: Array<components["schemas"]["AuthAccountItem"]>;
      user_id: string;
    };
    AuthMeOutput: {
      auth_source: string;
      email_verified: boolean;
      scopes: Array<string>;
      user_id: string | null;
    };
    BatchCreateInput: {
      aspect_ratios?: Array<"9:16" | "16:9" | "1:1"> | null;
      auto_start?: boolean;
      fact_subsets?: Array<Array<string>> | null;
      hooks?: Array<string> | null;
      product_id: string;
      quality_tier?: "standard" | "high";
      styles?: Array<string> | null;
      target_duration_seconds: 15 | 30;
      title: string;
      variants?: Array<components["schemas"]["BatchVariantSpecInput"]> | null;
      voice_id?: string | null;
    };
    BatchDetailOutput: {
      created_at: string;
      credits_settled_total: number;
      estimated_credits: number;
      id: string;
      latest_event_sequence: number;
      pause_reason: string | null;
      price_card_version: string;
      product_id: string;
      provisional: boolean;
      shared_artifact_count: number;
      status: string;
      title: string;
      updated_at: string;
      variant_count: number;
      variants: Array<components["schemas"]["BatchVariantOutput"]>;
    };
    BatchEstimateOutput: {
      available_credits: number | null;
      estimated_credits: number;
      gross_credits_without_sharing: number;
      price_card_version: string;
      provisional: boolean;
      shared_savings_credits: number;
      sufficient_balance: boolean | null;
      variant_count: number;
    };
    BatchListOutput: {
      has_more: boolean;
      items: Array<components["schemas"]["BatchDetailOutput"]>;
      next_cursor: string | null;
    };
    BatchShotDispatchOutput: {
      dispatched: Array<components["schemas"]["ShotDispatchOutput"]>;
      project_id: string;
      provisional: boolean;
      queued_shot_ids?: Array<string>;
      total_credits_reserved: number | null;
    };
    BatchVariantOutput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      credits_reserved: number;
      credits_settled: number;
      delivery_envelope_ready: boolean;
      label: string;
      project_id: string;
      status: string;
    };
    BatchVariantSpecInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      hook: string;
      label: string;
      selected_fact_ids: Array<string>;
      style: string;
    };
    BillingProductOutput: {
      bill_month?: string | null;
      business_code: string;
      business_code_name: string;
      cash_pay_amount?: string | null;
      incentive_pay_amount?: string | null;
      real_total_cost?: string | null;
      total_cost?: string | null;
      transfer_pay_amount?: string | null;
      voucher_pay_amount?: string | null;
    };
    BillingSummaryOutput: {
      attention?: string;
      currency?: string;
      month: string;
      products: Array<components["schemas"]["BillingProductOutput"]>;
      ready?: number | null;
      source?: string;
      total?: components["schemas"]["BillingTotalOutput"] | null;
    };
    BillingTotalOutput: {
      cash_pay_amount?: string | null;
      incentive_pay_amount?: string | null;
      real_total_cost?: string | null;
      total_cost?: string | null;
      transfer_pay_amount?: string | null;
      voucher_pay_amount?: string | null;
    };
    Body_upload_motion_reference_api_v1_video_projects_motion_references_post: {
      file: string;
    };
    Body_upload_project_asset_api_v1_video_projects__project_id__assets_post: {
      file: string;
      kind: components["schemas"]["AssetKind"];
    };
    BudgetOverrideInput: {
      additional_credits?: number;
      additional_paid_submits?: number;
      additional_video_seconds?: number;
      confirmed: boolean;
      reason: string;
    };
    BudgetOverrideOutput: {
      created_at: string;
      estimated_additional_credits: number;
      max_credits: number;
      max_paid_submits: number;
      max_video_seconds: number;
      override_id: string;
      project_id: string;
      provisional: boolean;
    };
    CandidateProjection: {
      created_at: string;
      draft: components["schemas"]["ScriptDraft"];
      live_validation_report: components["schemas"]["ValidationReport"];
      parent_version_id: string | null;
      stored_validation_report: components["schemas"]["ValidationReport"];
      storyboard_readiness: "ready" | "blocked";
      version_id: string;
    };
    ComparisonFact: {
      availability: "present" | "missing";
      claim: string | null;
      id: string;
      status: components["schemas"]["FactStatus"] | null;
    };
    ComparisonFinding: {
      code: string;
      context: "identity" | "comparability" | "product_truth" | "script_validation" | "storyboard" | "performance" | "experiment" | "asset";
      message: string;
      path?: string | null;
    };
    ConfirmFactTranslationInput: {
      decision: "confirm" | "reject" | "lock";
      target_region?: string | null;
      translated_claim?: string | null;
    };
    CreationIntentInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      fast_mode?: boolean;
      idea_text?: string | null;
      intent_kind: "product_url" | "product_media" | "idea_text" | "reference_video";
      product_url?: string | null;
      target_duration_seconds: 15 | 30;
      upload_ids?: Array<string>;
    };
    CreationIntentOutput: {
      estimated_credits: number;
      import_job_id: string | null;
      next_actions?: Array<"confirm_rights_declaration" | "select_product">;
      next_step: "confirm_facts" | "review_storyboard" | "workspace" | "viral_replication_setup";
      product_id: string | null;
      project_id: string | null;
      proposed_fact_count: number;
      provisional: boolean;
      replication_job_id?: string | null;
    };
    CreativeComparisonProjection: {
      asset_evidence: components["schemas"]["EvidenceAvailabilityProjection"];
      control: components["schemas"]["CandidateProjection"];
      differences: Array<components["schemas"]["SemanticDifference"]>;
      experiment_evidence: components["schemas"]["EvidenceAvailabilityProjection"];
      limitations: Array<components["schemas"]["ComparisonFinding"]>;
      observed_at: string;
      performance_evidence: components["schemas"]["EvidenceAvailabilityProjection"];
      product_truth_gate: components["schemas"]["ProductTruthGateProjection"];
      projection_digest: string;
      readiness: components["schemas"]["ReadinessProjection"];
      schema_version: "creative-comparison-view-v1";
      script_id: string;
      variant: components["schemas"]["CandidateProjection"];
    };
    CreativeDimension: "narrative_arc" | "proof_device" | "experience_pov" | "hook_trigger" | "reveal_cadence" | "caption_cadence" | "visual_contrast" | "sonic_timing" | "objection_resolution" | "promotion_contract" | "cta_invitation" | "action_path" | "trend_signal_binding" | "trend_semantic_frame" | "template_grammar" | "audio_function";
    CreativePatternContractOutput: {
      acceptance_checks: Array<string>;
      audience_policy: components["schemas"]["AudiencePolicyDefinition"];
      contract_version: "p1.3a" | "p1.3b" | "p1.3c";
      cta_policy: components["schemas"]["CtaPolicyDefinition"];
      duration_seconds: number;
      field_policy: components["schemas"]["FieldPolicyDefinition"];
      hook_type: string;
      key: string;
      language: "en" | "en-US" | "zh-CN";
      name: string;
      phases: Array<components["schemas"]["PatternPhaseDefinition"]>;
      preserve_shot_visuals?: boolean;
      server_owned_copy: components["schemas"]["ServerOwnedCopyDefinition"];
      shots: Array<components["schemas"]["PatternShotDefinition"]>;
      speaking_rate: components["schemas"]["SpeakingRateDefinition"];
      version: string;
      voiceover_mode?: "strict_verbatim" | "embedded_claim";
    };
    CreativePatternOutput: {
      contracts: Array<components["schemas"]["CreativePatternContractOutput"]>;
      hook_type: string;
      key: string;
      name: string;
      supported_durations: Array<number>;
      supported_languages: Array<"en" | "en-US" | "zh-CN">;
      version: string;
    };
    CreditBalanceOutput: {
      available_credits: number;
      manage_url: string | null;
      reconciling_credits: number;
      reserved_credits: number;
      unit_note: string;
      updated_at: string;
    };
    CreditEstimateBreakdownItem: {
      credits: number;
      item_key: string;
      label: string;
    };
    CreditEstimateInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      include_voiceover?: boolean;
      quality_tier?: "standard" | "high";
      scope?: "project" | "shots";
      shot_count: number;
      shot_durations?: Array<number> | null;
      shot_specs?: Array<components["schemas"]["CreditEstimateShotSpecInput"]> | null;
      target_duration_seconds: 15 | 30;
    };
    CreditEstimateOutput: {
      available_credits: number | null;
      breakdown: Array<components["schemas"]["CreditEstimateBreakdownItem"]>;
      estimated_credits: number;
      price_card_version: string;
      provisional: boolean;
      sufficient_balance: boolean | null;
    };
    CreditEstimateShotSpecInput: {
      duration_seconds: number;
      lip_sync_enabled?: boolean;
      shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live";
    };
    CreditLedgerEntryItem: {
      created_at: string;
      credits: number;
      entry_type: "reserve" | "settle" | "release";
      id: string;
      price_card_version: string;
      project_id: string | null;
      project_title: string | null;
      provisional: boolean;
      reason_code: string | null;
      sequence: number;
      status_label: string;
    };
    CreditLedgerPage: {
      has_more: boolean;
      items: Array<components["schemas"]["CreditLedgerEntryItem"]>;
      next_cursor: string | null;
    };
    CsrfTokenOutput: {
      csrf_token: string;
      expires_at: string;
      header_name: string;
    };
    CtaPolicyDefinition: {
      mode: "server_generic_no_offer" | "server_promotion_final_cta";
    };
    DeleteAccountOutput: {
      reason: string;
      revoked_tokens_count: number;
      status: string;
    };
    DeliveryContextPointersOutput: {
      case_id: string | null;
      matter_id: string | null;
      metric_version: string | null;
      scope_id: string | null;
      tenant_id: string | null;
    };
    DeliveryEnvelopeOutput: {
      acceptance_status: "pending_review" | "accepted" | "rework_required" | "rejected";
      artifact_id: string;
      case_id: string | null;
      content_hash: string;
      context_pointers: components["schemas"]["DeliveryContextPointersOutput"];
      created_at: string;
      evidence_refs: Array<string>;
      known_unknowns: Array<string>;
      producer_role_label: string;
      schema_ver: string;
      source_project_id: string;
      stage_id: string;
      supersedes_artifact_id: string | null;
      version: number;
    };
    DeriveAspectRatiosDryRunOutput: {
      derived: Array<components["schemas"]["DerivedProjectDryRunSummaryOutput"]>;
      dry_run?: boolean;
      price_card_version: string;
      provisional: boolean;
      source_project_id: string;
      total_estimated_credits: number;
    };
    DeriveAspectRatiosInput: {
      crop_anchor?: "center" | "top" | "bottom";
      dry_run?: boolean;
      mode?: "crop_reframe" | "regenerate";
      target_aspect_ratios: Array<"9:16" | "16:9" | "1:1">;
    };
    DeriveAspectRatiosOutput: {
      derived: Array<components["schemas"]["DerivedProjectSummaryOutput"]>;
      dry_run?: boolean;
      price_card_version: string;
      provisional: boolean;
      source_project_id: string;
      total_estimated_credits: number;
    };
    DeriveLocalesDryRunOutput: {
      ai_disclosure: Record<string, unknown>;
      avatar_asset_id?: string | null;
      derivation_kind: string;
      derivation_mode: "dub_only" | "dub_and_lipsync";
      dry_run?: boolean;
      estimated_credits: number;
      parent_project_id: string;
      price_card_version: string;
      project_id?: string | null;
      provisional: boolean;
      source_locale: string;
      status: string;
      target_locale: string;
      target_region: string;
      voice_asset_id?: string | null;
    };
    DeriveLocalesInput: {
      acknowledge_disclosure_responsibility?: boolean;
      avatar_asset_id?: string | null;
      avatar_owner_scope?: "platform" | "tenant" | null;
      derivation_mode?: "dub_only" | "dub_and_lipsync";
      dry_run?: boolean;
      target_locale: string;
      target_region: string;
      visible_badge?: boolean | null;
      voice_asset_id: string;
      voice_owner_scope?: "platform" | "tenant";
    };
    DeriveLocalesOutput: {
      ai_disclosure: Record<string, unknown>;
      avatar_asset_id?: string | null;
      derivation_kind: string;
      derivation_mode: "dub_only" | "dub_and_lipsync";
      dry_run?: boolean;
      estimated_credits: number;
      parent_project_id: string;
      price_card_version: string;
      project_id: string;
      provisional: boolean;
      source_locale: string;
      status: string;
      target_locale: string;
      target_region: string;
      voice_asset_id?: string | null;
    };
    DeriveVersionInput: {
      fact_bindings: Array<components["schemas"]["FactBindingInput"]>;
    };
    DerivedProjectDryRunSummaryOutput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      estimated_credits: number;
      height: number;
      mode: "crop_reframe" | "regenerate";
      parent_project_id: string;
      project_id?: string | null;
      status: string;
      width: number;
    };
    DerivedProjectSummaryOutput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      estimated_credits: number;
      height: number;
      mode: "crop_reframe" | "regenerate";
      parent_project_id: string;
      project_id: string;
      status: string;
      width: number;
    };
    EcosystemContextPointersModel: {
      case_id?: string | null;
      matter_id?: string | null;
      metric_version?: string | null;
      scope_id?: string | null;
      tenant_id?: string | null;
    };
    EffectClass: "read" | "write";
    EmbedClaimCreateInput: {
      context_pointers?: Record<string, unknown> | null;
      control_version_id?: string | null;
      project_id?: string | null;
      script_id?: string | null;
      subworkbench: string;
      ttl_seconds?: number;
      variant_version_id?: string | null;
    };
    EmbedClaimCreatedOutput: {
      embed_path: string;
      expires_at: string;
      matter_ref: string;
      subworkbench: "review" | "timeline-diff" | "media-upload" | "assets";
    };
    EmbedClaimResolveInput: {
      subworkbench?: string | null;
    };
    EmbedClaimResolvedOutput: {
      context_pointers?: Record<string, unknown> | null;
      control_version_id?: string | null;
      matter_ref: string;
      project_id?: string | null;
      script_id?: string | null;
      subworkbench: "review" | "timeline-diff" | "media-upload" | "assets";
      variant_version_id?: string | null;
    };
    EvidenceArtifactEdgeOutput: {
      kind: "declared_input" | "runtime_verified";
      source_ref: string;
      target_ref: string;
      verification_state: "declared_only" | "verified";
    };
    EvidenceArtifactGraphOutput: {
      edges: Array<components["schemas"]["EvidenceArtifactEdgeOutput"]>;
      limitations: Array<string>;
      nodes: Array<components["schemas"]["EvidenceArtifactNodeOutput"]>;
      public_code: string;
      state: "available" | "unavailable";
    };
    EvidenceArtifactNodeOutput: {
      artifact_type: components["schemas"]["ArtifactType"];
      created_at: string;
      evidence_level: components["schemas"]["EvidenceLevel"];
      is_conclusion: boolean;
      limitations: Array<string>;
      proof_level: components["schemas"]["ProofLevel"];
      ref: string;
      sources: Array<components["schemas"]["EvidenceSourceOutput"]>;
      status: components["schemas"]["ArtifactStatus"];
      subject: components["schemas"]["EvidenceSubjectOutput"];
      version: number;
      window: components["schemas"]["EvidenceWindowOutput"] | null;
    };
    EvidenceArtifactWorkspaceOutput: {
      authority: "postgresql";
      comparison: components["schemas"]["EvidenceComparisonAvailableOutput"] | components["schemas"]["EvidenceComparisonUnavailableOutput"];
      evidence_planes: Array<components["schemas"]["EvidencePlaneOutput"]>;
      explicit_non_effects: Array<string>;
      graph: components["schemas"]["EvidenceArtifactGraphOutput"];
      run: components["schemas"]["EvidenceWorkspaceRunOutput"] | null;
      schema_version: "sv-evidence-artifacts/v1";
      task: components["schemas"]["EvidenceWorkspaceTaskOutput"];
    };
    EvidenceAvailabilityProjection: {
      availability: "available" | "unavailable" | "quarantined";
      limitation: string;
      source_reference: string;
    };
    EvidenceComparisonAvailableOutput: {
      control_version_ref: string;
      limitations: Array<string>;
      public_code: string;
      script_ref: string;
      state: "available";
      variant_version_ref: string;
    };
    EvidenceComparisonUnavailableOutput: {
      control_version_ref: null;
      limitations: Array<string>;
      public_code: "COMPARISON_VERSION_REFS_UNAVAILABLE";
      script_ref: null;
      state: "unavailable";
      variant_version_ref: null;
    };
    EvidenceLevel: "fact" | "inference" | "unknown";
    EvidencePlaneKind: "product_truth" | "performance" | "experiment" | "asset";
    EvidencePlaneOutput: {
      kind: components["schemas"]["EvidencePlaneKind"];
      limitations: Array<string>;
      proof_level: components["schemas"]["ProofLevel"] | null;
      public_code: string;
      source: string;
      state: components["schemas"]["WorkspaceAvailability"];
      subject: components["schemas"]["EvidenceSubjectOutput"] | null;
      window: components["schemas"]["EvidenceWindowOutput"] | null;
    };
    EvidenceSourceOutput: {
      kind: string;
    };
    EvidenceSubjectOutput: {
      limitations: Array<string>;
      locale: string | null;
      market: string | null;
      state: "exact_snapshot" | "reviewed_snapshot_selection" | "reviewed_family_context" | "unresolved" | "conflict" | "not_applicable";
    };
    EvidenceWindowOutput: {
      basis: "artifact_observation" | "task_scope";
      end: string;
      start: string;
      timezone: string;
    };
    EvidenceWorkspaceRunOutput: {
      run_id: string;
      run_revision: number;
      state: components["schemas"]["RunState"];
    };
    EvidenceWorkspaceTaskOutput: {
      performance_window: components["schemas"]["PerformanceWindowOutput"];
      subject: string;
      task_id: string;
      task_revision: number;
    };
    FactBatchStatusInput: {
      fact_ids: Array<string>;
      status: components["schemas"]["FactStatus"];
    };
    FactBatchStatusOutput: {
      impacted_project_ids: Array<string>;
      updated_count: number;
    };
    FactBindingInput: {
      fact_id: string;
      shot_index: number;
    };
    FactClaimEvidenceOutput: {
      excerpt?: string | null;
      kind?: string | null;
      locator?: string | null;
    };
    FactGateClaimOutput: {
      claim_index?: number | null;
      claim_text: string;
      evidence?: components["schemas"]["FactClaimEvidenceOutput"];
      fact_claim_type: string;
      fact_id: string;
      fact_snapshot_id: string;
      fact_status: string;
      location: string;
      stage: "preflight" | "script" | "voiceover" | "subtitle";
      step_key: string;
    };
    FactInput: {
      claim: string;
      claim_type: string;
      evidence_excerpt: string;
      value?: Record<string, unknown>;
    };
    FactReferencedProjectItem: {
      project_id: string;
      title: string;
    };
    FactStatus: "proposed" | "confirmed" | "rejected" | "locked";
    FactStatusInput: {
      status: components["schemas"]["FactStatus"];
    };
    FactTraceabilityOutput: {
      all_bound_facts_valid?: boolean | null;
      binding_mode: "bound" | "exempt" | "legacy_unbound";
      claims?: Array<components["schemas"]["FactGateClaimOutput"]>;
      excluded_fact_ids?: Array<string>;
      fact_snapshot_id?: string | null;
      product_id?: string | null;
      selected_fact_ids?: Array<string>;
      snapshot_digest?: string | null;
    };
    FactTranslationItemOutput: {
      confirmed_at?: string | null;
      confirmed_by?: string | null;
      created_at: string;
      fact_id: string;
      id: string;
      locale: string;
      origin: "machine_draft" | "human_entered" | "human_edited";
      snapshot_id: string;
      source_claim_sha256: string;
      status: "proposed" | "confirmed" | "rejected" | "locked";
      translated_claim: string;
      version: number;
    };
    FactTranslationListOutput: {
      credits_charged?: number | null;
      items: Array<components["schemas"]["FactTranslationItemOutput"]>;
      price_card_version: string;
      provisional: boolean;
    };
    FieldPolicyDefinition: {
      fact_bound: Array<string>;
      server_owned: Array<string>;
    };
    FindingSeverity: "blocking";
    GateDecisionInput: {
      decision: "approved" | "revise" | "rejected";
      rationale?: string | null;
    };
    GateStateSummary: {
      gate_key: "script" | "keyframes" | "clips" | "final";
      status: "pending" | "awaiting_decision" | "approved" | "revise" | "rejected";
      updated_at: string | null;
    };
    GenerateFactTranslationsInput: {
      fact_ids?: Array<string> | null;
      project_id?: string | null;
      target_locale: string;
      target_region?: string | null;
    };
    GoalTrack: "product_replication" | "brand_voice_social_resonance";
    GovernanceSignoffInput: {
      asset_kind: "workflow" | "workbench" | "skill" | "knowledge_base" | "extension_package" | "tool_service";
      candidate_slug: string;
      engine_interface_version: string;
      gates: Record<string, boolean>;
      notes?: string | null;
      review_number: string;
      submitted_by: string;
      target_id?: string | null;
      target_kind?: "video_project" | "sv_task" | "supply_candidate" | null;
      verdict: "publish" | "reject" | "needs_rework";
      verified_by: string;
    };
    GovernanceSignoffOutput: {
      asset_kind: "workflow" | "workbench" | "skill" | "knowledge_base" | "extension_package" | "tool_service";
      candidate_slug: string;
      canonical_version: string;
      created_at: string;
      decided_by: string;
      engine_interface_version: string;
      gates: Record<string, boolean>;
      id: string;
      kind?: "official_review_record";
      notes: string | null;
      record_digest: string;
      review_number: string;
      submitted_by: string;
      target_id: string | null;
      target_kind: "video_project" | "sv_task" | "supply_candidate" | null;
      verdict: "publish" | "reject" | "needs_rework";
      verified_by: string;
    };
    HTTPValidationError: {
      detail?: Array<components["schemas"]["ValidationError"]>;
    };
    HumanReviewOutput: {
      decision: "pass" | "revise" | "reject";
      notes?: string;
      reviewer: string;
      technical_verdict: "pass" | "warn" | "fail";
    };
    ImportAttemptOutput: {
      attempt_sequence: number;
      attempt_token: number;
      created_at: string;
      error_code: string | null;
      id: string;
      job_id: string;
      resolution_digest: string | null;
      response_digest: string | null;
      snapshot_id: string | null;
      source_id: string;
      source_url_digest: string;
      stage: "started" | "parsed" | "succeeded" | "failed";
    };
    JobEventOutput: {
      attempt_count: number;
      created_at: string;
      error_code: string | null;
      error_detail: string | null;
      event_sequence: number;
      event_type: string;
      from_state: components["schemas"]["JobState"] | null;
      id: string;
      to_state: components["schemas"]["JobState"];
    };
    JobOutput: {
      attempt_count: number;
      created_at: string;
      error_code: string | null;
      error_detail: string | null;
      finished_at: string | null;
      id: string;
      job_type: components["schemas"]["JobType"];
      result_id: string | null;
      started_at: string | null;
      state: components["schemas"]["JobState"];
    };
    JobState: "queued" | "fetching" | "parsing" | "generating" | "validating" | "succeeded" | "failed" | "validation_failed";
    JobType: "product_import" | "script_generation";
    LedgerDiscrepancyOutput: {
      detail: string;
      job_id?: string | null;
      kind: "dangling_reservation" | "event_ledger_mismatch" | "price_card_recalc_drift" | "cost_cap_breach_post_hoc" | "external_ledger_drift" | "waiver_daily_limit_exceeded";
      metadata: Record<string, unknown>;
      operation?: string | null;
      project_id?: string | null;
      reservation_id?: string | null;
      step_key?: string | null;
    };
    LedgerReconciliationReportOutput: {
      discrepancies: Array<components["schemas"]["LedgerDiscrepancyOutput"]>;
      ok: boolean;
      report_date: string;
      tenant_id: string;
      total_entries_checked: number;
      total_reservations_checked: number;
    };
    LogoutInput: {
      all_devices?: boolean;
    };
    LogoutOutput: {
      logged_out: boolean;
      redirect_url: string | null;
    };
    ManualProductCreateInput: {
      description?: string | null;
      facts?: Array<components["schemas"]["StudioFactCreateInput"]>;
      title: string;
      upload_ids?: Array<string>;
    };
    ManualProductInput: {
      category_path?: Array<string>;
      description?: string | null;
      facts?: Array<components["schemas"]["FactInput"]>;
      images?: Array<string>;
      price?: components["schemas"]["PriceInput"] | null;
      title: string;
    };
    MediaAssetDetailOutput: {
      archived_at: string | null;
      archived_by: string | null;
      artifact_index: number;
      asset_kind: components["schemas"]["MediaAssetKind"];
      content_duplicate_of_id: string | null;
      created_at: string;
      created_by_user_id: string | null;
      default_reuse_role: components["schemas"]["MediaAssetReuseRole"] | null;
      download_block_reason: string | null;
      downloadable: boolean;
      duration_seconds: number | null;
      effective_rights_status: components["schemas"]["MediaAssetRightsStatus"];
      events: Array<components["schemas"]["MediaAssetEventOutput"]>;
      fact_snapshot_id: string | null;
      has_audio: boolean | null;
      height: number | null;
      human_review_decision: string | null;
      id: string;
      mime_type: string;
      model: string | null;
      product_id: string | null;
      provider: string | null;
      renditions: Array<components["schemas"]["AssetRenditionOutput"]>;
      reusable: boolean;
      reuse_block_reason: string | null;
      review_verdict: components["schemas"]["MediaAssetReviewVerdict"];
      reviewed_at: string | null;
      reviewed_by: string | null;
      rights_expires_at: string | null;
      rights_note: string | null;
      rights_status: components["schemas"]["MediaAssetRightsStatus"];
      scene_key: components["schemas"]["SceneKey"];
      sha256: string | null;
      size_bytes: number | null;
      source_asset_id: string | null;
      source_project_id: string;
      step_key: string;
      step_revision: number;
      storage_status: components["schemas"]["MediaAssetStorageStatus"];
      tags: Array<string>;
      technical_verdict: string | null;
      title: string;
      updated_at: string;
      width: number | null;
    };
    MediaAssetEventOutput: {
      actor_id: string | null;
      created_at: string;
      event_type: components["schemas"]["MediaAssetEventType"];
      payload: Record<string, unknown>;
      sequence: number;
    };
    MediaAssetEventType: "registered" | "backfilled" | "review_synced" | "tags_updated" | "rights_updated" | "title_updated" | "archived" | "unarchived" | "reused";
    MediaAssetItemOutput: {
      archived_at: string | null;
      archived_by: string | null;
      artifact_index: number;
      asset_kind: components["schemas"]["MediaAssetKind"];
      content_duplicate_of_id: string | null;
      created_at: string;
      created_by_user_id: string | null;
      default_reuse_role: components["schemas"]["MediaAssetReuseRole"] | null;
      download_block_reason: string | null;
      downloadable: boolean;
      duration_seconds: number | null;
      effective_rights_status: components["schemas"]["MediaAssetRightsStatus"];
      fact_snapshot_id: string | null;
      has_audio: boolean | null;
      height: number | null;
      human_review_decision: string | null;
      id: string;
      mime_type: string;
      model: string | null;
      product_id: string | null;
      provider: string | null;
      reusable: boolean;
      reuse_block_reason: string | null;
      review_verdict: components["schemas"]["MediaAssetReviewVerdict"];
      reviewed_at: string | null;
      reviewed_by: string | null;
      rights_expires_at: string | null;
      rights_note: string | null;
      rights_status: components["schemas"]["MediaAssetRightsStatus"];
      scene_key: components["schemas"]["SceneKey"];
      sha256: string | null;
      size_bytes: number | null;
      source_asset_id: string | null;
      source_project_id: string;
      step_key: string;
      step_revision: number;
      storage_status: components["schemas"]["MediaAssetStorageStatus"];
      tags: Array<string>;
      technical_verdict: string | null;
      title: string;
      updated_at: string;
      width: number | null;
    };
    MediaAssetKind: "keyframe_image" | "thumbnail_image" | "voiceover_audio" | "subtitle_track" | "video_clip" | "final_video";
    MediaAssetListOutput: {
      has_more: boolean;
      items: Array<components["schemas"]["MediaAssetItemOutput"]>;
      next_cursor: string | null;
    };
    MediaAssetProductOptionOutput: {
      product_id: string;
      title: string;
    };
    MediaAssetReuseRole: "keyframe_reference" | "motion_reference" | "source_video";
    MediaAssetReviewVerdict: "pending" | "passed" | "rejected" | "needs_revision";
    MediaAssetRightsStatus: "unverified" | "authorized" | "restricted" | "expired" | "revoked";
    MediaAssetStorageStatus: "available" | "local_only_degraded" | "missing_artifact";
    MediaAssetUpdateInput: {
      rights_expires_at?: string | null;
      rights_note?: string | null;
      rights_status?: components["schemas"]["MediaAssetRightsStatus"] | null;
      tags?: Array<string> | null;
      title?: string | null;
    };
    MissionArtifactOutput: {
      artifact_type: components["schemas"]["ArtifactType"];
      created_at: string;
      evidence_level: components["schemas"]["EvidenceLevel"];
      proof_level: components["schemas"]["ProofLevel"];
      ref: string;
      status: components["schemas"]["ArtifactStatus"];
      version: number;
    };
    MissionBlockerOutput: {
      code: string;
      message: string;
      source_ref: string;
    };
    MissionCitationOutput: {
      kind: string;
      ref: string;
    };
    MissionControlOutput: {
      authority: "postgresql";
      blockers: Array<components["schemas"]["MissionBlockerOutput"]>;
      current_artifact: components["schemas"]["MissionArtifactOutput"] | null;
      current_stage: components["schemas"]["StageKey"];
      explanation: components["schemas"]["MissionExplanationOutput"];
      next_safe_action: components["schemas"]["MissionNextSafeActionOutput"];
      plan: components["schemas"]["MissionPlanOutput"] | null;
      run: components["schemas"]["MissionRunOutput"] | null;
      schema_version: "sv-mission-control/v1";
      stages: Array<components["schemas"]["MissionStageOutput"]>;
      task: components["schemas"]["MissionTaskOutput"];
      tool_runs: Array<components["schemas"]["MissionToolRunOutput"]>;
      tool_runs_truncated: boolean;
    };
    MissionExplanationOutput: {
      citations: Array<components["schemas"]["MissionCitationOutput"]>;
      summary: string;
    };
    MissionNextSafeActionOutput: {
      basis_refs: Array<string>;
      execution_available: false;
      explicit_non_effects: Array<string>;
      interaction_intent: "provide_input" | "request_plan" | "request_evidence" | "revise_plan" | "advance" | "resume_recovery" | "stop" | null;
      kind: string;
      label: string;
      reason: string;
      reason_code: string;
    };
    MissionPlanOutput: {
      capability_catalog_version: string;
      created_at: string;
      limitations: Array<string>;
      ref: string;
      run_revision: number;
      steps: Array<components["schemas"]["MissionPlanStepOutput"]>;
      version: number;
      workflow_name: string;
      workflow_version: string;
    };
    MissionPlanStepOutput: {
      capability_name: string;
      capability_version: string;
      execution_mode: "planning_only";
      order: number;
      step_id: string;
    };
    MissionRunOutput: {
      creative_dimension: components["schemas"]["CreativeDimension"] | null;
      primary_mechanism: components["schemas"]["PrimaryMechanism"] | null;
      run_id: string;
      run_revision: number;
      state: components["schemas"]["RunState"];
      task_revision: number;
      updated_at: string;
    };
    MissionStageOutput: {
      key: components["schemas"]["StageKey"];
      label: string;
      status: components["schemas"]["StageStatus"];
    };
    MissionTaskOutput: {
      canonical_version?: "legacy_strip_v1" | "strict_v2";
      decision_question: string;
      goal_track: components["schemas"]["GoalTrack"];
      initial_rights_state: components["schemas"]["RightsState"];
      language: string;
      market: string;
      operating_scope?: Record<string, unknown> | null;
      operating_scope_sha256?: string | null;
      performance_window: components["schemas"]["PerformanceWindowOutput"];
      platform: components["schemas"]["TargetPlatform"];
      scope_migration_status?: "native" | "backfilled_legacy" | "needs_manual_scope";
      stop_condition: string;
      subject: string;
      task_id: string;
      task_revision: number;
    };
    MissionToolRunOutput: {
      effect_class: components["schemas"]["EffectClass"];
      finished_at: string | null;
      intent_summary: string;
      recovery_action: string | null;
      ref: string;
      stable_error_code: string | null;
      started_at: string | null;
      status: components["schemas"]["ToolRunStatus"];
      tool_name: string;
      tool_version: string;
      updated_at: string;
    };
    MotionReferencePresetInput: {
      description?: string;
      duration_seconds: number;
      label: string;
      object_key: string;
      preset_key: string;
      storage_scope?: string;
    };
    MotionReferencePresetOutput: {
      description: string;
      duration_seconds: number;
      key: string;
      label: string;
      object_key: string;
      storage_scope: "tenant" | "raw";
    };
    MotionReferenceUploadOutput: {
      download_path: string;
      duration_seconds: number | null;
      filename: string;
      height: number | null;
      object_key: string;
      sha256: string;
      size_bytes: number;
      storage_backend: "cos" | "local" | "local_only_degraded";
      width: number | null;
    };
    PatternPhaseDefinition: {
      fact_role?: "required_selected";
      key: string;
      purpose: string;
      shot_role: string;
    };
    PatternShotDefinition: {
      budget_weight: number;
      fact_role?: "required_selected";
      phase_key: string;
      purpose?: string | null;
      recommended_shot_class?: components["schemas"]["ShotExecutionClassHint"] | null;
      role: string;
    };
    PendingReconciliationOutput: {
      attempt_id: string | null;
      error_code: string | null;
      error_detail: string | null;
      legacy_attempt_sequence: number | null;
      model: string | null;
      operation: "video" | "image" | "tts" | "text" | "avatar_video" | "lip_sync" | "dubbing_tts" | "translation";
      provider: string | null;
      status: string;
      step_key: string;
    };
    PerformanceWindowOutput: {
      end: string;
      start: string;
      timezone: string;
    };
    PointsLedgerEntryOutput: {
      cost_cap_breach_post_hoc?: boolean;
      cost_per_credit_cny: string;
      created_at: string;
      credits: number;
      entry_type: "reserve" | "settle" | "release";
      estimated_cost_cny: string;
      id: string;
      live_charge_applied: boolean;
      model: string;
      operation: "text" | "image" | "video" | "tts";
      outcome: string;
      price_card_version: string;
      pricing_mode: "synthetic" | "live";
      provider: string;
      reason_code?: string | null;
      reporting_mode: string;
      reservation_id: string;
      scope_type: "video_project" | "script_generation" | "standalone";
      sequence: number;
      step_key?: string | null;
      units: Record<string, unknown>;
      usage_estimated?: boolean;
    };
    PriceInput: {
      amount: number | string;
      currency: string;
    };
    PrimaryMechanism: "narrative-transformation" | "proof-demonstration" | "experience-pov" | "attention-grammar" | "conversion-action" | "trend-native";
    ProductDetailOutput: {
      description: string | null;
      facts: Array<components["schemas"]["StudioFactOutput"]>;
      images: Array<string>;
      product_id: string;
      title: string;
      updated_at: string;
    };
    ProductFactOutput: {
      claim: string;
      claim_type: string;
      confidence: string;
      evidence_excerpt: string;
      evidence_kind: string;
      evidence_locator: string;
      id: string;
      snapshot_id: string;
      status: components["schemas"]["FactStatus"];
      updated_at: string;
      value: Record<string, unknown>;
    };
    ProductImportInput: {
      url: string;
    };
    ProductImportOutput: {
      id: string;
      source_id: string;
      state: string;
    };
    ProductOutput: {
      facts: Array<components["schemas"]["ProductFactOutput"]>;
      product_id: string;
      snapshot: components["schemas"]["ProductSnapshotOutput"];
    };
    ProductSnapshotOutput: {
      canonical_digest: string;
      category_path: Array<string>;
      created_at: string;
      description: string | null;
      id: string;
      images: Array<string>;
      price_amount: string | null;
      price_currency: string | null;
      source_id: string;
      title: string;
    };
    ProductSnapshotWithFactsOutput: {
      confirmed_fact_count: number;
      eligible_fact_count: number;
      facts: Array<components["schemas"]["ProductFactOutput"]>;
      locked_fact_count: number;
      snapshot: components["schemas"]["ProductSnapshotOutput"];
    };
    ProductTruthGateProjection: {
      excluded_facts: Array<components["schemas"]["ComparisonFact"]>;
      pattern_key: string;
      pattern_version: string;
      selected_facts: Array<components["schemas"]["ComparisonFact"]>;
      snapshot_id: string;
      status: "pass" | "blocked";
    };
    ProjectCancelOutput: {
      cancelled_shot_ids: Array<string>;
      completed_shot_ids: Array<string>;
      credits_released_total: number | null;
      project_id: string;
      reconciling_shot_ids: Array<string>;
      status: string;
    };
    ProjectCreditUsageItem: {
      credits_released: number;
      credits_reserved: number;
      credits_settled: number;
      is_legacy_unpriced: boolean;
      last_entry_at: string | null;
      price_card_version: string | null;
      project_id: string;
      project_title: string;
      provisional: boolean;
    };
    ProjectCreditUsagePage: {
      has_more: boolean;
      items: Array<components["schemas"]["ProjectCreditUsageItem"]>;
      next_cursor: string | null;
    };
    ProjectUsageAttributionOutput: {
      credits_released: number;
      credits_reserved_active: number;
      credits_settled: number;
      entry_count: number;
      estimated_cost_cny: string | null;
      is_legacy_unpriced: boolean;
      last_entry_at: string | null;
      price_card_versions: Array<string>;
      pricing_mode: "synthetic" | "live" | "legacy_unpriced";
      project_id: string;
      project_title: string;
      scene_key: string;
    };
    ProjectsUsageOutput: {
      currency?: string;
      current_month?: string;
      live_charge_enabled?: boolean;
      month?: string | null;
      period_timezone?: "UTC";
      previous_month?: string;
      projects: Array<components["schemas"]["ProjectUsageAttributionOutput"]>;
      total_credits_released: number;
      total_credits_reserved_active: number;
      total_credits_settled: number;
      total_estimated_cost_cny: string;
    };
    PromotionFactInput: {
      evidence_excerpt: string;
      value: components["schemas"]["PromotionValue"];
    };
    PromotionRender: {
      fact_id: string;
      text: string;
    };
    PromotionValue: {
      amount?: number | string | null;
      channel?: string;
      currency?: string | null;
      effective_from: string;
      effective_to: string;
      kind: "percent_off" | "amount_off";
      market?: string;
      percent?: number | string | null;
      schema_version?: "promotion-v1";
      timezone?: string;
    };
    ProofLevel: "local" | "ci" | "private" | "deployment" | "live" | "production";
    ProviderDeleteOutput: {
      deleted: boolean;
      provider_key: string;
    };
    ProviderKey: "tokenhub" | "vod" | "deepseek" | "openai" | "anthropic" | "poyo" | "seedance" | "siliconflow" | "tencent_mps" | "tencent_vod_aigc" | "elevenlabs";
    ProviderSettingListOutput: {
      can_write_settings?: boolean;
      encryption_configured: boolean;
      live_charge_enabled?: boolean;
      paid_calls_enabled?: boolean;
      paid_calls_source?: string;
      providers: Array<components["schemas"]["ProviderSettingOutput"]>;
      setup_wizard: components["schemas"]["SetupWizardOutput"];
      write_access_mode?: "oidc_governance" | "settings_token_required" | "forbidden";
      write_protected: boolean;
    };
    ProviderSettingOutput: {
      base_url: string;
      candidate_models: Array<string>;
      configured: boolean;
      enabled: boolean;
      kinds: Array<"text" | "image" | "video" | "voice" | "music">;
      label: string;
      last_probe_category?: "ok" | "auth_error" | "rate_limited" | "quota_exceeded" | "timeout" | "network_error" | "endpoint_error" | "unsupported" | null;
      last_probe_detail?: string | null;
      manual_verification_hint?: string | null;
      masked_key: string | null;
      model: string;
      probe_proof_scope?: string;
      probe_supported?: boolean;
      provider_key: string;
      revision: number | null;
      role: string;
      source: "database" | "environment" | null;
      updated_at: string | null;
      verification_status?: "unconfigured" | "configured_unverified" | "verified";
      verified_at?: string | null;
    };
    ProviderSettingUpdateInput: {
      api_key?: string | null;
      base_url: string;
      enabled?: boolean;
      model: string;
    };
    ProviderTestOutput: {
      category?: "ok" | "auth_error" | "rate_limited" | "quota_exceeded" | "timeout" | "network_error" | "endpoint_error" | "unsupported";
      checked_at?: string | null;
      detail: string;
      ok: boolean;
      proof_scope?: string;
      provider_key: string;
    };
    QuotaLimitsOut: {
      batch_credits: number;
      daily_credits: number;
      max_concurrent_projects: number;
      max_concurrent_shots: number;
      max_variants_per_batch: number;
      monthly_credits: number;
      single_run_credits: number;
    };
    ReadinessProjection: {
      blockers: Array<components["schemas"]["ComparisonFinding"]>;
      disposition: "revise" | "collect_evidence" | "stop";
      evidence_needs: Array<components["schemas"]["ComparisonFinding"]>;
      single_variable_status: "unverified";
      state: "blocked" | "needs_evidence" | "reviewable";
    };
    ReconciliationInput: {
      attempt_id?: string | null;
      evidence: string;
      external_task_id?: string | null;
      idempotency_key?: string | null;
      legacy_attempt_sequence?: number | null;
      model?: string | null;
      operator: string;
      provider?: string | null;
      resolution: "attach_task_id" | "confirm_not_charged" | "confirm_charged";
    };
    ReconciliationRecordOutput: {
      attempt_id: string | null;
      created_at: string;
      evidence: string;
      has_external_task_id: boolean;
      id: string;
      legacy_attempt_sequence: number | null;
      operation: "video" | "image" | "tts" | "text" | "avatar_video" | "lip_sync" | "dubbing_tts" | "translation";
      operator: string;
      project_id: string;
      resolution: "attach_task_id" | "confirm_not_charged" | "confirm_charged";
      step_key: string;
    };
    ReconciliationStateOutput: {
      pending: Array<components["schemas"]["PendingReconciliationOutput"]>;
      project_id: string;
      records: Array<components["schemas"]["ReconciliationRecordOutput"]>;
    };
    ReplayTimelineEntryOutput: {
      event_sequence: number;
      event_type: string;
      kind: components["schemas"]["ReplayTimelineKind"];
      run_revision: number | null;
      summary: string;
      task_revision: number;
    };
    ReplayTimelineKind: "task_event" | "plan_revision" | "artifact_revision" | "approval_request" | "tool_run" | "decision";
    ReplayTimelineOutput: {
      entries: Array<components["schemas"]["ReplayTimelineEntryOutput"]>;
      next_after_sequence: number | null;
      snapshot_through_sequence: number;
      truncated: boolean;
    };
    ResourceTicketInput: {
      resource_path: string;
    };
    ResourceTicketOutput: {
      expires_in_seconds: number;
      resource_path: string;
    };
    ReusedAssetInput: {
      asset_id: string;
      role: components["schemas"]["MediaAssetReuseRole"];
    };
    ReviewCheckOutput: {
      detail: string;
      key: string;
      label: string;
      observed: unknown;
      status: "pass" | "warn" | "fail";
      threshold: unknown;
    };
    ReviewFactsOutput: {
      artifact_present: boolean;
      artifact_sha256_matches: boolean;
      audio_truncated: boolean;
      black_seconds: number | null;
      duration_seconds: number | null;
      fact_binding_mode?: "bound" | "exempt" | "legacy_unbound";
      fact_claim_count?: number;
      fact_traceability_valid?: boolean | null;
      failed_steps: number;
      has_audio: boolean | null;
      has_subtitles: boolean;
      max_volume_db: number | null;
      mean_volume_db: number | null;
      quality_available: boolean;
      receipt_count: number;
      receipts_redacted: boolean;
      silence_seconds: number | null;
      subtitle_cue_count: number;
      target_duration_seconds: number;
    };
    RevokeSessionInput: {
      reason?: string;
      revoke_all?: boolean;
    };
    RevokeSessionOutput: {
      revocation_id: string;
      revoke_all: boolean;
    };
    RightsDeclarationInput: {
      accepted: boolean;
      policy_version: string;
      scope?: "analysis_only";
    };
    RightsState: "confirmed_for_analysis" | "analysis_only" | "unknown" | "restricted" | "blocked";
    RunState: "draft" | "planning" | "awaiting_input" | "runnable" | "running" | "awaiting_approval" | "blocked" | "completed_with_limits" | "failed" | "stopped";
    SceneInputKind: "text" | "list" | "asset";
    SceneInputOutput: {
      asset_kind: string | null;
      key: string;
      kind: components["schemas"]["SceneInputKind"];
      label: string;
      required: boolean;
    };
    SceneKey: "product_direct" | "brand_campaign" | "influencer_remix" | "live_shoot_to_video" | "brand_vlog" | "fast_mode";
    SceneStepOutput: {
      gate_after: string | null;
      key: string;
      label: string;
      provider_kind: string | null;
    };
    ScriptDraft: {
      audience: string;
      language: string;
      phases: Array<components["schemas"]["ScriptPhase"]>;
      shooting_list: Array<string>;
      shots: Array<components["schemas"]["ScriptShot"]>;
      snapshot_id?: string | null;
      tags: Array<string>;
      target_duration_seconds: number;
      titles: Array<string>;
      voiceover_mode?: "strict_verbatim" | "embedded_claim";
    };
    ScriptFactContractItem: {
      claim: string;
      id: string;
      snapshot_id: string;
      status: components["schemas"]["FactStatus"];
    };
    ScriptFactContractOutput: {
      excluded: Array<components["schemas"]["ScriptFactContractItem"]>;
      selected: Array<components["schemas"]["ScriptFactContractItem"]>;
    };
    ScriptGenerationInput: {
      audience: "general" | "study_routine" | "work_routine" | "home_routine" | "on_the_go";
      creative_pattern_key: string;
      excluded_fact_ids?: Array<string>;
      language: string;
      promotion_fact_id?: string | null;
      selected_fact_ids: Array<string>;
      target_duration_seconds: number;
    };
    ScriptGenerationOutput: {
      configuration: Record<string, unknown>;
      created_at: string;
      excluded_fact_ids: Array<string>;
      id: string;
      input_digest: string;
      model: string;
      pattern_key: string;
      pattern_version: string;
      prompt_contract_version: string;
      provider: string;
      selected_fact_ids: Array<string>;
      snapshot_id: string;
    };
    ScriptOutput: {
      fact_contract: components["schemas"]["ScriptFactContractOutput"];
      generation: components["schemas"]["ScriptGenerationOutput"];
      versions: Array<components["schemas"]["ScriptVersionOutput"]>;
    };
    ScriptPhase: {
      end_seconds: number;
      key: string;
      purpose: string;
      start_seconds: number;
    };
    ScriptShot: {
      acceptance_shot: string;
      action: string;
      camera?: string | null;
      caption: string;
      end_seconds: number;
      phase_key: string;
      product_claims?: Array<string>;
      promotion?: components["schemas"]["PromotionRender"] | null;
      purpose?: string | null;
      recommended_shot_class?: components["schemas"]["ShotExecutionClassHint"] | null;
      role?: string | null;
      start_seconds: number;
      supported_fact_ids: Array<string>;
      visual: string;
      voiceover: string;
      voiceover_segments?: Array<components["schemas"]["VoiceoverSegment"]>;
    };
    ScriptVersionOutput: {
      actor_kind: "local_operator" | null;
      created_at: string;
      draft: components["schemas"]["ScriptDraft"];
      generation_id: string;
      id: string;
      operation_input_digest: string | null;
      parent_version_id: string | null;
      reason_code: "fact_rebind" | null;
      revision_kind: "fact_rebind" | null;
      validation_report: components["schemas"]["ValidationReport"];
    };
    SemanticDifference: {
      change: "added" | "removed" | "changed";
      control?: unknown;
      control_present: boolean;
      kind: "declared_dimension" | "unexpected_change" | "fact_binding_change" | "unverified";
      path: string;
      section: "script" | "storyboard" | "asset";
      variant?: unknown;
      variant_present: boolean;
    };
    ServerOwnedCopyDefinition: {
      acceptance_shot: string;
      action: string;
      shooting_list: Array<string>;
      tag_suffix: string;
      title: string;
      visual: string;
    };
    SessionInfoOutput: {
      active_tenant: components["schemas"]["TenantSummary"];
      display_name: string;
      email_masked: string | null;
      expires_at: string;
      tenants: Array<components["schemas"]["TenantSummary"]>;
      user_id: string;
    };
    SetupWizardOutput: {
      all_scenes_ready: boolean;
      fast_mode_ready: boolean;
      ready_for_first_project: boolean;
      requirements: Array<components["schemas"]["SetupWizardRequirementOutput"]>;
      scenes: Array<components["schemas"]["SetupWizardSceneReadinessOutput"]>;
    };
    SetupWizardRequirementOutput: {
      description: string;
      key: string;
      optional_backup_provider_keys?: Array<string>;
      provider_key: string;
      required_for: Array<string>;
      status: "unconfigured" | "configured_unverified" | "verified";
      title: string;
    };
    SetupWizardSceneReadinessOutput: {
      label: string;
      missing_providers: Array<string>;
      ready: boolean;
      required_providers: Array<string>;
      scene_code: string;
      scene_key: string;
      unverified_providers: Array<string>;
    };
    ShotBoundFactItem: {
      claim: string;
      fact_id: string;
      status: string;
    };
    ShotCreateRequest: {
      avatar_asset_id?: string | null;
      avatar_owner_scope?: "platform" | "tenant" | null;
      bound_fact_ids?: Array<string>;
      caption_text?: string;
      duration_seconds: number;
      lip_sync_enabled?: boolean;
      locale?: string;
      position?: number | null;
      shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live";
      target_region?: string | null;
      transition_type?: "none" | "fade" | "dissolve" | "wipe_left" | "slide_left";
      visual_prompt: string;
      voice_asset_id?: string | null;
      voice_owner_scope?: "platform" | "tenant" | null;
      voiceover_text?: string;
    };
    ShotDispatchOutput: {
      avatar_asset_id?: string | null;
      avatar_owner_scope?: "platform" | "tenant" | null;
      credits_reserved: number | null;
      lip_sync_enabled?: boolean;
      locale?: string | null;
      project_id: string;
      provisional: boolean;
      shot_id: string;
      shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live";
      status: string;
      target_region?: string | null;
      version: number;
      voice_asset_id?: string | null;
      voice_owner_scope?: "platform" | "tenant" | null;
    };
    ShotExecutionClassHint: "T1_PRODUCT_HERO_I2V" | "T2_HAND_INTERACTION_MID" | "T3_WORN_CONCEALED_LIFESTYLE" | "T4_PAIN_POINT_BROLL" | "T5_EMOTIONAL_PAYOFF" | "T6_STATIC_ENDCARD_PACKSHOT";
    ShotListOutput: {
      is_legacy_single_clip: boolean;
      items: Array<components["schemas"]["ShotOutput"]>;
      project_id: string;
      total_duration_seconds: number;
    };
    ShotOrderInput: {
      shot_ids: Array<string>;
    };
    ShotOutput: {
      avatar_asset_id?: string | null;
      avatar_owner_scope?: "platform" | "tenant" | null;
      bound_fact_ids: Array<string>;
      bound_facts?: Array<components["schemas"]["ShotBoundFactItem"]>;
      caption_text: string;
      clip_url: string | null;
      credits_used: number;
      current_version: number;
      duration_seconds: number;
      id: string;
      invalidated_downstream: boolean;
      keyframe_url: string | null;
      latest_error_code?: string | null;
      latest_user_message?: string | null;
      lip_sync_enabled?: boolean;
      locale?: string | null;
      position: number;
      shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live";
      status: string;
      target_region?: string | null;
      transition_type: "none" | "fade" | "dissolve" | "wipe_left" | "slide_left";
      updated_at: string;
      visual_prompt: string;
      voice_asset_id?: string | null;
      voice_owner_scope?: "platform" | "tenant" | null;
      voiceover_text: string;
    };
    ShotRegenerateInput: {
      reason?: string | null;
    };
    ShotUpdateRequest: {
      avatar_asset_id?: string | null;
      avatar_owner_scope?: "platform" | "tenant" | null;
      bound_fact_ids?: Array<string> | null;
      caption_text?: string | null;
      duration_seconds?: number | null;
      lip_sync_enabled?: boolean | null;
      locale?: string | null;
      shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live" | null;
      target_region?: string | null;
      transition_type?: "none" | "fade" | "dissolve" | "wipe_left" | "slide_left" | null;
      visual_prompt?: string | null;
      voice_asset_id?: string | null;
      voice_owner_scope?: "platform" | "tenant" | null;
      voiceover_text?: string | null;
    };
    ShotVersionOutput: {
      clip_url: string | null;
      created_at: string;
      credits_charged: number;
      error_code: string | null;
      keyframe_url: string | null;
      status: string;
      version: number;
    };
    ShotVersionPage: {
      has_more: boolean;
      items: Array<components["schemas"]["ShotVersionOutput"]>;
      next_cursor: string | null;
    };
    SpeakingRateDefinition: {
      max: number;
      unit: "words_per_second" | "han_characters_per_second";
    };
    StageKey: "reference_admission" | "content_decomposition" | "mechanism_selection" | "fact_and_contract" | "adaptation" | "script_and_storyboard" | "media_integrity_and_finding";
    StageStatus: "completed" | "active" | "waiting" | "blocked" | "unknown";
    StoryboardApprovalEventOutput: {
      approval_digest: string;
      created_at: string;
      decision: "approved" | "rejected";
      event_sequence: number;
      id: string;
      preflight_digest: string;
      reason: string | null;
      storyboard_digest: string;
      storyboard_id: string;
      validation_report: components["schemas"]["ValidationReport"];
    };
    StoryboardApprovalInput: {
      decision: "approved" | "rejected";
      reason?: string | null;
    };
    StoryboardApprovalOutput: {
      latest_event: components["schemas"]["StoryboardApprovalEventOutput"] | null;
      status: "unreviewed" | "approved" | "rejected" | "stale";
    };
    StoryboardFact: {
      claim: string;
      claim_type: string;
      evidence_excerpt: string;
      evidence_kind: string;
      id: string;
      status: components["schemas"]["FactStatus"];
    };
    StoryboardPreflight: {
      excluded_facts: Array<components["schemas"]["StoryboardFact"]>;
      input_digest: string;
      pattern_key: string;
      phases: Array<components["schemas"]["ScriptPhase"]>;
      script_id: string;
      selected_facts: Array<components["schemas"]["StoryboardFact"]>;
      shots: Array<components["schemas"]["ScriptShot"]>;
      snapshot_id: string;
      status: "ready" | "blocked";
      validation_report: components["schemas"]["ValidationReport"];
      version_id: string;
    };
    StoryboardPreview: {
      image_indexes: Array<number>;
      preview_contract_version: string;
      preview_digest: string;
      shots: Array<components["schemas"]["StoryboardPreviewShot"]>;
      storyboard_digest: string;
      storyboard_id: string;
    };
    StoryboardPreviewShot: {
      acceptance_shot: string;
      action: string;
      caption: string;
      end_seconds: number;
      index: number;
      phase_key: string;
      start_seconds: number;
      supported_fact_ids: Array<string>;
      visual: string;
      voiceover: string;
    };
    StoryboardVersionOutput: {
      created_at: string;
      draft: components["schemas"]["ScriptDraft"];
      excluded_fact_ids: Array<string>;
      id: string;
      pattern_key: string;
      pattern_version: string;
      phase_sequence: Array<string>;
      preflight_digest: string;
      preview_contract_version: string;
      script_id?: string | null;
      script_version_id: string;
      selected_fact_ids: Array<string>;
      snapshot_id: string;
      storyboard_digest: string;
      validation_report: components["schemas"]["ValidationReport"];
    };
    StudioFactCreateInput: {
      claim: string;
      claim_type: string;
      evidence_excerpt: string;
    };
    StudioFactOutput: {
      claim: string;
      claim_type: string;
      evidence_excerpt: string;
      evidence_kind: string;
      id: string;
      referenced_project_count?: number;
      referenced_projects?: Array<components["schemas"]["FactReferencedProjectItem"]>;
      status: string;
      updated_at: string;
    };
    StudioFeatureFlagsOutput: {
      avatar_dubbing: boolean;
      batch_variants: boolean;
      multi_aspect_ratio: boolean;
      reference_video_intent: boolean;
      ticket_auth: boolean;
      viral_replication: boolean;
    };
    StudioLinksOutput: {
      billing_manage_url: string | null;
      help_url: string | null;
      privacy_url: string | null;
      terms_url: string | null;
    };
    StudioMediaAssetDetail: {
      aspect_ratio?: string | null;
      asset_kind: string;
      content_hash: string | null;
      created_at: string;
      download_block_reason?: string | null;
      downloadable: boolean;
      duration_seconds: number | null;
      file_url: string;
      id: string;
      known_unknowns: Array<string>;
      mime_type: string;
      reusable: boolean;
      reuse_block_reason?: string | null;
      source_project_id: string;
      source_project_title?: string | null;
      tags: Array<string>;
      thumbnail_url?: string | null;
      title: string;
    };
    StudioMediaAssetItem: {
      aspect_ratio?: string | null;
      asset_kind: string;
      created_at: string;
      download_block_reason?: string | null;
      downloadable: boolean;
      duration_seconds: number | null;
      file_url: string;
      id: string;
      mime_type: string;
      reusable: boolean;
      reuse_block_reason?: string | null;
      source_project_id: string;
      source_project_title?: string | null;
      tags: Array<string>;
      thumbnail_url?: string | null;
      title: string;
    };
    StudioMediaAssetPage: {
      has_more: boolean;
      items: Array<components["schemas"]["StudioMediaAssetItem"]>;
      next_cursor: string | null;
    };
    StudioMetadataOutput: {
      aspect_ratios: Array<"9:16" | "16:9" | "1:1">;
      durations_seconds: Array<number>;
      feature_flags: components["schemas"]["StudioFeatureFlagsOutput"];
      links: components["schemas"]["StudioLinksOutput"];
      quality_tiers: Array<components["schemas"]["StudioOptionItem"]>;
      transitions: Array<components["schemas"]["StudioOptionItem"]>;
      upload_limits: components["schemas"]["StudioUploadLimitsOutput"];
      voices: Array<components["schemas"]["StudioVoiceItem"]>;
    };
    StudioOptionItem: {
      key: string;
      label: string;
    };
    StudioProductPage: {
      has_more: boolean;
      items: Array<components["schemas"]["StudioProductSummary"]>;
      next_cursor: string | null;
    };
    StudioProductSummary: {
      fact_counts: Record<string, number>;
      product_id: string;
      thumbnail_url: string | null;
      title: string;
      updated_at: string;
    };
    StudioProjectCreateInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      context_pointers?: components["schemas"]["EcosystemContextPointersModel"] | null;
      fast_mode?: boolean;
      product_id?: string | null;
      reused_asset_ids?: Array<string>;
      source_draft_project_id?: string | null;
      storyboard_id?: string | null;
      target_duration_seconds: 15 | 30;
      title: string;
    };
    StudioProjectDetailOutput: {
      ai_disclosure?: components["schemas"]["AiDisclosureOutput"] | null;
      aspect_ratio: string;
      context_pointers: components["schemas"]["EcosystemContextPointersModel"];
      created_at: string;
      credits_released: number;
      credits_reserved: number;
      credits_settled: number;
      delivery_envelope_ready: boolean;
      derivation_kind?: "aspect_ratio" | "multilingual_dub" | null;
      error_code?: string | null;
      fast_mode?: boolean;
      final_video_url: string | null;
      gates: Array<components["schemas"]["GateStateSummary"]>;
      id: string;
      is_archived?: boolean;
      is_legacy_single_clip: boolean;
      language?: string;
      latest_event_sequence: number;
      latest_storyboard_id?: string | null;
      latest_storyboard_job_id?: string | null;
      parent_project_id?: string | null;
      product_id?: string | null;
      product_title?: string | null;
      promoted_to_project_id?: string | null;
      provisional: boolean;
      source_locale?: string | null;
      status: string;
      storyboard_id: string | null;
      target_duration_seconds: number;
      title: string;
      updated_at: string;
    };
    StudioProjectPage: {
      has_more: boolean;
      items: Array<components["schemas"]["StudioProjectSummary"]>;
      next_cursor: string | null;
    };
    StudioProjectSummary: {
      aspect_ratio: string;
      completed_shot_count: number;
      credits_used: number;
      derivation_kind?: "aspect_ratio" | "multilingual_dub" | null;
      error_code?: string | null;
      fast_mode?: boolean;
      id: string;
      is_archived?: boolean;
      parent_project_id?: string | null;
      product_title?: string | null;
      provisional: boolean;
      shot_count: number;
      status: string;
      target_duration_seconds: number;
      thumbnail_url: string | null;
      title: string;
      updated_at: string;
    };
    StudioStoryboardBoundFactItem: {
      claim: string;
      fact_id: string;
      status: "proposed" | "confirmed" | "rejected" | "locked";
    };
    StudioStoryboardGenerationDetailOutput: {
      created_at: string;
      credits_charged?: number;
      error_code?: string | null;
      error_message?: string | null;
      job_id: string;
      product_id: string;
      project_id: string;
      provisional?: boolean;
      state: "queued" | "generating" | "validating" | "succeeded" | "failed" | "validation_failed";
      storyboard?: components["schemas"]["StudioStoryboardPreviewOutput"] | null;
      storyboard_id?: string | null;
      updated_at: string;
    };
    StudioStoryboardGenerationInput: {
      aspect_ratio?: "9:16" | "16:9" | "1:1";
      audience?: "general" | "study_routine" | "work_routine" | "home_routine" | "on_the_go";
      creative_pattern_key?: string;
      language?: "zh-CN" | "en";
      product_id: string;
      project_id?: string | null;
      selected_fact_ids?: Array<string> | null;
      target_duration_seconds?: 15 | 30;
    };
    StudioStoryboardGenerationOutput: {
      created_at: string;
      credits_charged?: number;
      error_code?: string | null;
      error_message?: string | null;
      job_id: string;
      product_id: string;
      project_id: string;
      provisional?: boolean;
      state: "queued" | "generating" | "validating" | "succeeded" | "failed" | "validation_failed";
      storyboard_id?: string | null;
      updated_at: string;
    };
    StudioStoryboardPreviewOutput: {
      approval_status: "unreviewed" | "approved" | "rejected" | "stale";
      created_at: string;
      id: string;
      language: "zh-CN" | "en";
      product_id: string;
      shots: Array<components["schemas"]["StudioStoryboardShotPreview"]>;
      stale_fact_ids: Array<string>;
      target_duration_seconds: 15 | 30;
      titles: Array<string>;
    };
    StudioStoryboardShotPreview: {
      bound_facts: Array<components["schemas"]["StudioStoryboardBoundFactItem"]>;
      caption_text: string;
      duration_seconds: number;
      phase_key: string;
      position: number;
      visual_prompt: string;
      voiceover_text: string;
    };
    StudioUploadLimitsOutput: {
      image_max_bytes: number;
      image_mime_types: Array<string>;
      video_max_bytes: number;
      video_mime_types: Array<string>;
    };
    StudioVoiceItem: {
      id: string;
      label: string;
      language: string;
    };
    TalentAssetItemOutput: {
      ai_disclosure_required: boolean;
      allowed_regions: Array<string>;
      allowed_shot_kinds: Array<string>;
      asset_code: string;
      consent_policy_version: string;
      display_label: string;
      id: string;
      owner_scope: "platform";
      review_status: "pending" | "approved" | "rejected";
      rights_expires_at?: string | null;
      rights_status: string;
      subject_type: "avatar_likeness" | "voice";
      supported_locales: Array<string>;
    };
    TalentAssetListOutput: {
      items: Array<components["schemas"]["TalentAssetItemOutput"]>;
      supported_locales: Array<string>;
      tenant_upload_enabled: boolean;
    };
    TargetPlatform: "amazon" | "shopify" | "tiktok_shop" | "meta_ads" | "tiktok_ads" | "google_ads" | "youtube" | "instagram" | "reddit" | "tiktok" | "other";
    TaskInboxItemOutput: {
      active_run_id: string | null;
      active_run_revision: number | null;
      decision_question: string;
      goal_track: components["schemas"]["GoalTrack"];
      lane: components["schemas"]["TaskInboxLane"];
      ordering_reason: components["schemas"]["TaskInboxOrderingReason"];
      pending_decision_count: number;
      pending_gate_kinds: Array<components["schemas"]["ApprovalGateKind"]>;
      priority_at: string;
      run_state: components["schemas"]["RunState"] | null;
      subject: string;
      task_id: string;
      task_revision: number;
    };
    TaskInboxLane: "needs_decision" | "needs_input" | "blocked" | "technical_attention" | "agent_running" | "completed_with_limits" | "stopped" | "not_started";
    TaskInboxOrderingReason: "human_decision_required" | "user_input_required" | "business_blocker_present" | "runtime_integrity_attention" | "technical_failure_requires_review" | "agent_work_in_progress" | "completed_with_declared_limits" | "stopped_by_decision" | "run_not_started";
    TaskInboxOutput: {
      authority: "postgresql";
      items: Array<components["schemas"]["TaskInboxItemOutput"]>;
      ordering_policy_version: "sv-task-inbox-order/v1";
      schema_version: "sv-task-inbox/v1";
      truncated: boolean;
    };
    TenantQuotaOverrideRequest: {
      batch_credit_limit?: number | null;
      daily_credit_limit?: number | null;
      max_concurrent_projects?: number | null;
      max_concurrent_shots?: number | null;
      max_variants_per_batch?: number | null;
      monthly_credit_limit?: number | null;
      quota_timezone?: string | null;
      reason?: string;
      single_run_credit_limit?: number | null;
      tenant_id: string;
    };
    TenantQuotaOverrideResponse: {
      audit_event_id: string;
      limits: components["schemas"]["QuotaLimitsOut"];
      policy_id: string;
      policy_sequence: number;
      policy_source: string;
      tenant_id: string;
      timezone: string;
    };
    TenantQuotaStatusOutput: {
      active_concurrent_projects: number;
      active_concurrent_shots: number;
      batch_credit_limit: number;
      daily_credit_limit: number;
      daily_credits_used: number;
      max_concurrent_projects: number;
      max_concurrent_shots: number;
      max_variants_per_batch: number;
      monthly_credit_limit: number;
      monthly_credits_used: number;
      policy_source: string;
      quota_timezone: string;
      single_run_credit_limit: number;
    };
    TenantSummary: {
      kind: string;
      name: string;
      role: string;
      tenant_id: string;
    };
    TenantSwitchInput: {
      tenant_id: string;
    };
    TicketExchangeInput: {
      ticket: string;
    };
    ToolRunStatus: "pending" | "running" | "completed" | "failed" | "unavailable" | "unknown";
    TtsVoiceListOutput: {
      verified_voice_id: string;
      voices: Array<components["schemas"]["TtsVoiceOutput"]>;
      warning: string;
    };
    TtsVoiceOutput: {
      category?: string | null;
      compatible?: boolean | null;
      gender?: string | null;
      languages?: Array<string>;
      name: string;
      voice_id: string;
    };
    UpdateAiDisclosureInput: {
      acknowledge_disclosure_responsibility?: boolean;
      visible_badge: boolean;
    };
    UploadCompleteInput: {
      expected_sha256?: string | null;
    };
    UploadCompleteOutput: {
      mime_type: string;
      sha256: string;
      size_bytes: number;
      upload_id: string;
      verified: boolean;
    };
    UploadContentAckOutput: {
      received_bytes: number;
      upload_id: string;
    };
    UploadInitInput: {
      content_type: string;
      filename: string;
      purpose: string;
      size_bytes: number;
    };
    UploadInitOutput: {
      expires_at: string;
      max_size_bytes: number;
      method: string;
      required_headers: Record<string, string>;
      upload_id: string;
      upload_url: string;
    };
    ValidationError: {
      ctx?: Record<string, unknown>;
      input?: unknown;
      loc: Array<string | number>;
      msg: string;
      type: string;
    };
    ValidationFinding: {
      evidence?: string | null;
      message: string;
      path: string;
      rule_id: string;
      severity?: components["schemas"]["FindingSeverity"];
    };
    ValidationReport: {
      acceptable: boolean;
      blocking: Array<components["schemas"]["ValidationFinding"]>;
      findings: Array<components["schemas"]["ValidationFinding"]>;
    };
    VersionDiffChangeOutput: {
      left: unknown;
      path: string;
      right: unknown;
    };
    VersionDiffEntryOutput: {
      path: string;
      value: unknown;
    };
    VersionDiffOutput: {
      added: Array<components["schemas"]["VersionDiffEntryOutput"]>;
      changed: Array<components["schemas"]["VersionDiffChangeOutput"]>;
      removed: Array<components["schemas"]["VersionDiffEntryOutput"]>;
    };
    VideoArtifactOutput: {
      duration_seconds: number | null;
      has_audio: boolean | null;
      height: number | null;
      mime_type: string;
      sha256: string;
      size_bytes: number;
      storage_path: string;
      video_codec: string | null;
      width: number | null;
    };
    VideoGenerationInputsOutput: {
      base_video_url: string | null;
      character_orientation: string;
      first_frame_url: string | null;
      last_frame_url: string | null;
      motion_video_url: string | null;
      reference_image_urls: Array<string>;
      reference_video_url: string | null;
    };
    VideoGenerationOutput: {
      artifact: components["schemas"]["VideoArtifactOutput"] | null;
      created_at: string;
      error_code: string | null;
      error_message: string | null;
      fallback_model: string;
      id: string;
      inputs: components["schemas"]["VideoGenerationInputsOutput"];
      model: string;
      prompt: string;
      provider: string | null;
      revision: number;
      scene_key: string;
      status: string;
      updated_at: string;
    };
    VideoProjectAssetOutput: {
      created_at: string;
      duration_seconds: number | null;
      has_audio: boolean | null;
      height: number | null;
      id: string;
      kind: components["schemas"]["AssetKind"];
      mime_type: string;
      sha256: string;
      size_bytes: number;
      storage_sync?: "synced" | "local_only" | "local_only_degraded";
      video_codec: string | null;
      width: number | null;
    };
    VideoProjectBriefUpdateInput: {
      brief?: Record<string, unknown>;
      title?: string | null;
    };
    VideoProjectBudgetOutput: {
      credits_released?: number;
      credits_reserved?: number;
      credits_settled?: number;
      estimated_cost_cny?: string | null;
      exceeded_dimensions?: Array<string>;
      exhausted: boolean;
      is_legacy_unpriced?: boolean;
      limits: Record<string, number>;
      live_charge_enabled?: boolean;
      price_card_version?: string | null;
      price_card_versions?: Array<string>;
      pricing_mode?: "synthetic" | "live" | "legacy_unpriced";
      remaining: Record<string, number | null>;
      usage: Record<string, number>;
    };
    VideoProjectDecisionInput: {
      decision: "approved" | "rejected" | "revise";
      rationale?: string | null;
    };
    VideoProjectDuplicateInput: {
      excluded_fact_ids?: Array<string> | null;
      fact_snapshot_id?: string | null;
      product_id?: string | null;
      selected_fact_ids?: Array<string> | null;
      title?: string | null;
    };
    VideoProjectInput: {
      brief?: Record<string, unknown>;
      context_pointers?: Record<string, unknown> | null;
      excluded_fact_ids?: Array<string>;
      fact_snapshot_id?: string | null;
      product_id?: string | null;
      reused_assets?: Array<components["schemas"]["ReusedAssetInput"]>;
      scene_key: components["schemas"]["SceneKey"];
      selected_fact_ids?: Array<string> | null;
      title: string;
    };
    VideoProjectLedgerOutput: {
      credits_released: number;
      credits_reserved_active: number;
      credits_settled: number;
      entries: Array<components["schemas"]["PointsLedgerEntryOutput"]>;
      entry_count: number;
      estimated_cost_cny: string | null;
      is_legacy_unpriced: boolean;
      live_charge_enabled: boolean;
      price_card_versions: Array<string>;
      pricing_mode: "synthetic" | "live" | "legacy_unpriced";
      project_id: string;
    };
    VideoProjectOutput: {
      assets: Array<components["schemas"]["VideoProjectAssetOutput"]>;
      brief: Record<string, unknown>;
      context_pointers?: Record<string, unknown>;
      created_at: string;
      current_step_index: number;
      excluded_fact_ids?: Array<string>;
      fact_binding_mode?: "bound" | "exempt" | "legacy_unbound";
      fact_snapshot_id?: string | null;
      id: string;
      product_id?: string | null;
      revision: number;
      scene_key: components["schemas"]["SceneKey"];
      selected_fact_ids?: Array<string>;
      status: components["schemas"]["VideoProjectStatus"];
      steps: Array<components["schemas"]["VideoProjectStepOutput"]>;
      title: string;
      updated_at: string;
    };
    VideoProjectReceiptOutput: {
      created_at: string;
      event_type: string;
      payload: Record<string, unknown>;
      sequence: number;
    };
    VideoProjectReviewInput: {
      decision: "pass" | "revise" | "reject";
      notes?: string | null;
      reviewer?: string | null;
    };
    VideoProjectReviewOutput: {
      artifact_present: boolean;
      checks: Array<components["schemas"]["ReviewCheckOutput"]>;
      created_at: string;
      fact_binding_mode?: "bound" | "exempt" | "legacy_unbound";
      fact_snapshot_id?: string | null;
      fact_traceability: components["schemas"]["FactTraceabilityOutput"];
      facts: components["schemas"]["ReviewFactsOutput"];
      human_review: components["schemas"]["HumanReviewOutput"] | null;
      project_id: string;
      scene_key: string;
      subtitle_present: boolean;
      verdict: "pass" | "warn" | "fail";
    };
    VideoProjectSkipInput: {
      reason: string;
    };
    VideoProjectStatus: "draft" | "running" | "awaiting_approval" | "completed" | "failed" | "cancelled";
    VideoProjectStepOutput: {
      error_code: string | null;
      error_message: string | null;
      finished_at: string | null;
      gate_after: string | null;
      key: string;
      label: string;
      output: Record<string, unknown> | null;
      started_at: string | null;
      status: components["schemas"]["VideoStepStatus"];
    };
    VideoSceneOutput: {
      code: string;
      description: string;
      fact_binding_required?: boolean;
      inputs: Array<components["schemas"]["SceneInputOutput"]>;
      key: components["schemas"]["SceneKey"];
      label: string;
      steps: Array<components["schemas"]["SceneStepOutput"]>;
    };
    VideoStepStatus: "pending" | "running" | "completed" | "skipped" | "failed";
    ViralReplicationContractFreezeInput: {
      excluded_fact_ids?: Array<string>;
      primary_mechanism: "narrative-transformation" | "proof-demonstration" | "experience-pov" | "attention-grammar" | "conversion-action" | "trend-native";
      product_id: string;
      rights_declaration?: components["schemas"]["RightsDeclarationInput"] | null;
      selected_component: string;
      selected_fact_ids: Array<string>;
      stop_conditions?: Array<string>;
    };
    ViralReplicationCreateInput: {
      aspect_ratio: "9:16" | "16:9" | "1:1";
      language?: "zh-CN" | "en";
      product_id?: string | null;
      reference_upload_id: string;
      rights_declaration?: components["schemas"]["RightsDeclarationInput"] | null;
      target_duration_seconds: 15 | 30;
    };
    ViralReplicationCreateProjectInput: {
      title?: string | null;
    };
    ViralReplicationCreateProjectOutput: {
      job_id: string;
      script_gate_required: boolean;
      status: string;
      storyboard_version_id: string;
      video_project_id: string;
    };
    ViralReplicationDecomposeInput: {
      rights_declaration?: components["schemas"]["RightsDeclarationInput"] | null;
    };
    ViralReplicationDetailOutput: {
      adapt_credits?: number | null;
      aspect_ratio: string;
      contract_digest?: string | null;
      contract_frozen_at?: string | null;
      created_at: string;
      decompose_credits?: number | null;
      decomposition_summary?: Record<string, unknown> | null;
      error_code?: string | null;
      fact_mapping_summary?: Record<string, unknown> | null;
      has_rights_declaration: boolean;
      job_id: string;
      language: string;
      originality_report?: Record<string, unknown> | null;
      pattern_hypothesis?: Record<string, unknown> | null;
      primary_mechanism?: string | null;
      product_id?: string | null;
      provisional: boolean;
      reference_duration_seconds?: number | null;
      reference_purged: boolean;
      reference_sha256: string;
      reference_upload_id: string;
      rights_declaration?: components["schemas"]["ViralReplicationRightsOutput"] | null;
      script_generation_id?: string | null;
      script_version_id?: string | null;
      selected_component?: string | null;
      sell_price_card_version: string;
      snapshot_id?: string | null;
      status: string;
      storyboard_version_id?: string | null;
      target_duration_seconds: number;
      updated_at: string;
      video_project_id?: string | null;
    };
    ViralReplicationPageOutput: {
      has_more: boolean;
      items: Array<components["schemas"]["ViralReplicationSummaryOutput"]>;
      next_cursor: string | null;
    };
    ViralReplicationRightsOutput: {
      accepted: boolean;
      declared_at: string;
      policy_version: string;
      reference_sha256: string;
      reference_upload_id: string;
      scope: string;
    };
    ViralReplicationStageDispatchOutput: {
      credits_reserved: number;
      job_id: string;
      provisional: boolean;
      sell_price_card_version: string;
      stage: string;
      status: string;
    };
    ViralReplicationSummaryOutput: {
      aspect_ratio: string;
      created_at: string;
      error_code?: string | null;
      job_id: string;
      language: string;
      primary_mechanism?: string | null;
      product_id?: string | null;
      provisional: boolean;
      reference_upload_id: string;
      sell_price_card_version: string;
      status: string;
      storyboard_version_id?: string | null;
      target_duration_seconds: number;
      updated_at: string;
      video_project_id?: string | null;
    };
    VoiceoverSegment: {
      fact_id?: string | null;
      kind: "connective" | "claim";
      text: string;
    };
    WorkspaceAvailability: "available" | "unavailable" | "out_of_scope" | "quarantined";
  };
}

export type AiDisclosureOutput = components["schemas"]["AiDisclosureOutput"];
export type ApprovalAuditOutput = components["schemas"]["ApprovalAuditOutput"];
export type ApprovalCardOutput = components["schemas"]["ApprovalCardOutput"];
export type ApprovalDecision = components["schemas"]["ApprovalDecision"];
export type ApprovalDecisionState = components["schemas"]["ApprovalDecisionState"];
export type ApprovalGateKind = components["schemas"]["ApprovalGateKind"];
export type ApprovalReplayOutput = components["schemas"]["ApprovalReplayOutput"];
export type ApprovalReplayRunOutput = components["schemas"]["ApprovalReplayRunOutput"];
export type ApprovalReplaySummaryOutput = components["schemas"]["ApprovalReplaySummaryOutput"];
export type ApprovalReplayTaskOutput = components["schemas"]["ApprovalReplayTaskOutput"];
export type ApprovalScopeState = components["schemas"]["ApprovalScopeState"];
export type ArtifactStatus = components["schemas"]["ArtifactStatus"];
export type ArtifactType = components["schemas"]["ArtifactType"];
export type AssembleDispatchOutput = components["schemas"]["AssembleDispatchOutput"];
export type AssembleInput = components["schemas"]["AssembleInput"];
export type AssetKind = components["schemas"]["AssetKind"];
export type AssetRenditionOutput = components["schemas"]["AssetRenditionOutput"];
export type AssetRenditionRole = components["schemas"]["AssetRenditionRole"];
export type AssetReuseInput = components["schemas"]["AssetReuseInput"];
export type AudiencePolicyDefinition = components["schemas"]["AudiencePolicyDefinition"];
export type AuthAccountItem = components["schemas"]["AuthAccountItem"];
export type AuthAccountsOutput = components["schemas"]["AuthAccountsOutput"];
export type AuthMeOutput = components["schemas"]["AuthMeOutput"];
export type BatchCreateInput = components["schemas"]["BatchCreateInput"];
export type BatchDetailOutput = components["schemas"]["BatchDetailOutput"];
export type BatchEstimateOutput = components["schemas"]["BatchEstimateOutput"];
export type BatchListOutput = components["schemas"]["BatchListOutput"];
export type BatchShotDispatchOutput = components["schemas"]["BatchShotDispatchOutput"];
export type BatchVariantOutput = components["schemas"]["BatchVariantOutput"];
export type BatchVariantSpecInput = components["schemas"]["BatchVariantSpecInput"];
export type BillingProductOutput = components["schemas"]["BillingProductOutput"];
export type BillingSummaryOutput = components["schemas"]["BillingSummaryOutput"];
export type BillingTotalOutput = components["schemas"]["BillingTotalOutput"];
export type Body_upload_motion_reference_api_v1_video_projects_motion_references_post = components["schemas"]["Body_upload_motion_reference_api_v1_video_projects_motion_references_post"];
export type Body_upload_project_asset_api_v1_video_projects__project_id__assets_post = components["schemas"]["Body_upload_project_asset_api_v1_video_projects__project_id__assets_post"];
export type BudgetOverrideInput = components["schemas"]["BudgetOverrideInput"];
export type BudgetOverrideOutput = components["schemas"]["BudgetOverrideOutput"];
export type CandidateProjection = components["schemas"]["CandidateProjection"];
export type ComparisonFact = components["schemas"]["ComparisonFact"];
export type ComparisonFinding = components["schemas"]["ComparisonFinding"];
export type ConfirmFactTranslationInput = components["schemas"]["ConfirmFactTranslationInput"];
export type CreationIntentInput = components["schemas"]["CreationIntentInput"];
export type CreationIntentOutput = components["schemas"]["CreationIntentOutput"];
export type CreativeComparisonProjection = components["schemas"]["CreativeComparisonProjection"];
export type CreativeDimension = components["schemas"]["CreativeDimension"];
export type CreativePatternContractOutput = components["schemas"]["CreativePatternContractOutput"];
export type CreativePatternOutput = components["schemas"]["CreativePatternOutput"];
export type CreditBalanceOutput = components["schemas"]["CreditBalanceOutput"];
export type CreditEstimateBreakdownItem = components["schemas"]["CreditEstimateBreakdownItem"];
export type CreditEstimateInput = components["schemas"]["CreditEstimateInput"];
export type CreditEstimateOutput = components["schemas"]["CreditEstimateOutput"];
export type CreditEstimateShotSpecInput = components["schemas"]["CreditEstimateShotSpecInput"];
export type CreditLedgerEntryItem = components["schemas"]["CreditLedgerEntryItem"];
export type CreditLedgerPage = components["schemas"]["CreditLedgerPage"];
export type CsrfTokenOutput = components["schemas"]["CsrfTokenOutput"];
export type CtaPolicyDefinition = components["schemas"]["CtaPolicyDefinition"];
export type DeleteAccountOutput = components["schemas"]["DeleteAccountOutput"];
export type DeliveryContextPointersOutput = components["schemas"]["DeliveryContextPointersOutput"];
export type DeliveryEnvelopeOutput = components["schemas"]["DeliveryEnvelopeOutput"];
export type DeriveAspectRatiosDryRunOutput = components["schemas"]["DeriveAspectRatiosDryRunOutput"];
export type DeriveAspectRatiosInput = components["schemas"]["DeriveAspectRatiosInput"];
export type DeriveAspectRatiosOutput = components["schemas"]["DeriveAspectRatiosOutput"];
export type DeriveLocalesDryRunOutput = components["schemas"]["DeriveLocalesDryRunOutput"];
export type DeriveLocalesInput = components["schemas"]["DeriveLocalesInput"];
export type DeriveLocalesOutput = components["schemas"]["DeriveLocalesOutput"];
export type DeriveVersionInput = components["schemas"]["DeriveVersionInput"];
export type DerivedProjectDryRunSummaryOutput = components["schemas"]["DerivedProjectDryRunSummaryOutput"];
export type DerivedProjectSummaryOutput = components["schemas"]["DerivedProjectSummaryOutput"];
export type EcosystemContextPointersModel = components["schemas"]["EcosystemContextPointersModel"];
export type EffectClass = components["schemas"]["EffectClass"];
export type EmbedClaimCreateInput = components["schemas"]["EmbedClaimCreateInput"];
export type EmbedClaimCreatedOutput = components["schemas"]["EmbedClaimCreatedOutput"];
export type EmbedClaimResolveInput = components["schemas"]["EmbedClaimResolveInput"];
export type EmbedClaimResolvedOutput = components["schemas"]["EmbedClaimResolvedOutput"];
export type EvidenceArtifactEdgeOutput = components["schemas"]["EvidenceArtifactEdgeOutput"];
export type EvidenceArtifactGraphOutput = components["schemas"]["EvidenceArtifactGraphOutput"];
export type EvidenceArtifactNodeOutput = components["schemas"]["EvidenceArtifactNodeOutput"];
export type EvidenceArtifactWorkspaceOutput = components["schemas"]["EvidenceArtifactWorkspaceOutput"];
export type EvidenceAvailabilityProjection = components["schemas"]["EvidenceAvailabilityProjection"];
export type EvidenceComparisonAvailableOutput = components["schemas"]["EvidenceComparisonAvailableOutput"];
export type EvidenceComparisonUnavailableOutput = components["schemas"]["EvidenceComparisonUnavailableOutput"];
export type EvidenceLevel = components["schemas"]["EvidenceLevel"];
export type EvidencePlaneKind = components["schemas"]["EvidencePlaneKind"];
export type EvidencePlaneOutput = components["schemas"]["EvidencePlaneOutput"];
export type EvidenceSourceOutput = components["schemas"]["EvidenceSourceOutput"];
export type EvidenceSubjectOutput = components["schemas"]["EvidenceSubjectOutput"];
export type EvidenceWindowOutput = components["schemas"]["EvidenceWindowOutput"];
export type EvidenceWorkspaceRunOutput = components["schemas"]["EvidenceWorkspaceRunOutput"];
export type EvidenceWorkspaceTaskOutput = components["schemas"]["EvidenceWorkspaceTaskOutput"];
export type FactBatchStatusInput = components["schemas"]["FactBatchStatusInput"];
export type FactBatchStatusOutput = components["schemas"]["FactBatchStatusOutput"];
export type FactBindingInput = components["schemas"]["FactBindingInput"];
export type FactClaimEvidenceOutput = components["schemas"]["FactClaimEvidenceOutput"];
export type FactGateClaimOutput = components["schemas"]["FactGateClaimOutput"];
export type FactInput = components["schemas"]["FactInput"];
export type FactReferencedProjectItem = components["schemas"]["FactReferencedProjectItem"];
export type FactStatus = components["schemas"]["FactStatus"];
export type FactStatusInput = components["schemas"]["FactStatusInput"];
export type FactTraceabilityOutput = components["schemas"]["FactTraceabilityOutput"];
export type FactTranslationItemOutput = components["schemas"]["FactTranslationItemOutput"];
export type FactTranslationListOutput = components["schemas"]["FactTranslationListOutput"];
export type FieldPolicyDefinition = components["schemas"]["FieldPolicyDefinition"];
export type FindingSeverity = components["schemas"]["FindingSeverity"];
export type GateDecisionInput = components["schemas"]["GateDecisionInput"];
export type GateStateSummary = components["schemas"]["GateStateSummary"];
export type GenerateFactTranslationsInput = components["schemas"]["GenerateFactTranslationsInput"];
export type GoalTrack = components["schemas"]["GoalTrack"];
export type GovernanceSignoffInput = components["schemas"]["GovernanceSignoffInput"];
export type GovernanceSignoffOutput = components["schemas"]["GovernanceSignoffOutput"];
export type HTTPValidationError = components["schemas"]["HTTPValidationError"];
export type HumanReviewOutput = components["schemas"]["HumanReviewOutput"];
export type ImportAttemptOutput = components["schemas"]["ImportAttemptOutput"];
export type JobEventOutput = components["schemas"]["JobEventOutput"];
export type JobOutput = components["schemas"]["JobOutput"];
export type JobState = components["schemas"]["JobState"];
export type JobType = components["schemas"]["JobType"];
export type LedgerDiscrepancyOutput = components["schemas"]["LedgerDiscrepancyOutput"];
export type LedgerReconciliationReportOutput = components["schemas"]["LedgerReconciliationReportOutput"];
export type LogoutInput = components["schemas"]["LogoutInput"];
export type LogoutOutput = components["schemas"]["LogoutOutput"];
export type ManualProductCreateInput = components["schemas"]["ManualProductCreateInput"];
export type ManualProductInput = components["schemas"]["ManualProductInput"];
export type MediaAssetDetailOutput = components["schemas"]["MediaAssetDetailOutput"];
export type MediaAssetEventOutput = components["schemas"]["MediaAssetEventOutput"];
export type MediaAssetEventType = components["schemas"]["MediaAssetEventType"];
export type MediaAssetItemOutput = components["schemas"]["MediaAssetItemOutput"];
export type MediaAssetKind = components["schemas"]["MediaAssetKind"];
export type MediaAssetListOutput = components["schemas"]["MediaAssetListOutput"];
export type MediaAssetProductOptionOutput = components["schemas"]["MediaAssetProductOptionOutput"];
export type MediaAssetReuseRole = components["schemas"]["MediaAssetReuseRole"];
export type MediaAssetReviewVerdict = components["schemas"]["MediaAssetReviewVerdict"];
export type MediaAssetRightsStatus = components["schemas"]["MediaAssetRightsStatus"];
export type MediaAssetStorageStatus = components["schemas"]["MediaAssetStorageStatus"];
export type MediaAssetUpdateInput = components["schemas"]["MediaAssetUpdateInput"];
export type MissionArtifactOutput = components["schemas"]["MissionArtifactOutput"];
export type MissionBlockerOutput = components["schemas"]["MissionBlockerOutput"];
export type MissionCitationOutput = components["schemas"]["MissionCitationOutput"];
export type MissionControlOutput = components["schemas"]["MissionControlOutput"];
export type MissionExplanationOutput = components["schemas"]["MissionExplanationOutput"];
export type MissionNextSafeActionOutput = components["schemas"]["MissionNextSafeActionOutput"];
export type MissionPlanOutput = components["schemas"]["MissionPlanOutput"];
export type MissionPlanStepOutput = components["schemas"]["MissionPlanStepOutput"];
export type MissionRunOutput = components["schemas"]["MissionRunOutput"];
export type MissionStageOutput = components["schemas"]["MissionStageOutput"];
export type MissionTaskOutput = components["schemas"]["MissionTaskOutput"];
export type MissionToolRunOutput = components["schemas"]["MissionToolRunOutput"];
export type MotionReferencePresetInput = components["schemas"]["MotionReferencePresetInput"];
export type MotionReferencePresetOutput = components["schemas"]["MotionReferencePresetOutput"];
export type MotionReferenceUploadOutput = components["schemas"]["MotionReferenceUploadOutput"];
export type PatternPhaseDefinition = components["schemas"]["PatternPhaseDefinition"];
export type PatternShotDefinition = components["schemas"]["PatternShotDefinition"];
export type PendingReconciliationOutput = components["schemas"]["PendingReconciliationOutput"];
export type PerformanceWindowOutput = components["schemas"]["PerformanceWindowOutput"];
export type PointsLedgerEntryOutput = components["schemas"]["PointsLedgerEntryOutput"];
export type PriceInput = components["schemas"]["PriceInput"];
export type PrimaryMechanism = components["schemas"]["PrimaryMechanism"];
export type ProductDetailOutput = components["schemas"]["ProductDetailOutput"];
export type ProductFactOutput = components["schemas"]["ProductFactOutput"];
export type ProductImportInput = components["schemas"]["ProductImportInput"];
export type ProductImportOutput = components["schemas"]["ProductImportOutput"];
export type ProductOutput = components["schemas"]["ProductOutput"];
export type ProductSnapshotOutput = components["schemas"]["ProductSnapshotOutput"];
export type ProductSnapshotWithFactsOutput = components["schemas"]["ProductSnapshotWithFactsOutput"];
export type ProductTruthGateProjection = components["schemas"]["ProductTruthGateProjection"];
export type ProjectCancelOutput = components["schemas"]["ProjectCancelOutput"];
export type ProjectCreditUsageItem = components["schemas"]["ProjectCreditUsageItem"];
export type ProjectCreditUsagePage = components["schemas"]["ProjectCreditUsagePage"];
export type ProjectUsageAttributionOutput = components["schemas"]["ProjectUsageAttributionOutput"];
export type ProjectsUsageOutput = components["schemas"]["ProjectsUsageOutput"];
export type PromotionFactInput = components["schemas"]["PromotionFactInput"];
export type PromotionRender = components["schemas"]["PromotionRender"];
export type PromotionValue = components["schemas"]["PromotionValue"];
export type ProofLevel = components["schemas"]["ProofLevel"];
export type ProviderDeleteOutput = components["schemas"]["ProviderDeleteOutput"];
export type ProviderKey = components["schemas"]["ProviderKey"];
export type ProviderSettingListOutput = components["schemas"]["ProviderSettingListOutput"];
export type ProviderSettingOutput = components["schemas"]["ProviderSettingOutput"];
export type ProviderSettingUpdateInput = components["schemas"]["ProviderSettingUpdateInput"];
export type ProviderTestOutput = components["schemas"]["ProviderTestOutput"];
export type QuotaLimitsOut = components["schemas"]["QuotaLimitsOut"];
export type ReadinessProjection = components["schemas"]["ReadinessProjection"];
export type ReconciliationInput = components["schemas"]["ReconciliationInput"];
export type ReconciliationRecordOutput = components["schemas"]["ReconciliationRecordOutput"];
export type ReconciliationStateOutput = components["schemas"]["ReconciliationStateOutput"];
export type ReplayTimelineEntryOutput = components["schemas"]["ReplayTimelineEntryOutput"];
export type ReplayTimelineKind = components["schemas"]["ReplayTimelineKind"];
export type ReplayTimelineOutput = components["schemas"]["ReplayTimelineOutput"];
export type ResourceTicketInput = components["schemas"]["ResourceTicketInput"];
export type ResourceTicketOutput = components["schemas"]["ResourceTicketOutput"];
export type ReusedAssetInput = components["schemas"]["ReusedAssetInput"];
export type ReviewCheckOutput = components["schemas"]["ReviewCheckOutput"];
export type ReviewFactsOutput = components["schemas"]["ReviewFactsOutput"];
export type RevokeSessionInput = components["schemas"]["RevokeSessionInput"];
export type RevokeSessionOutput = components["schemas"]["RevokeSessionOutput"];
export type RightsDeclarationInput = components["schemas"]["RightsDeclarationInput"];
export type RightsState = components["schemas"]["RightsState"];
export type RunState = components["schemas"]["RunState"];
export type SceneInputKind = components["schemas"]["SceneInputKind"];
export type SceneInputOutput = components["schemas"]["SceneInputOutput"];
export type SceneKey = components["schemas"]["SceneKey"];
export type SceneStepOutput = components["schemas"]["SceneStepOutput"];
export type ScriptDraft = components["schemas"]["ScriptDraft"];
export type ScriptFactContractItem = components["schemas"]["ScriptFactContractItem"];
export type ScriptFactContractOutput = components["schemas"]["ScriptFactContractOutput"];
export type ScriptGenerationInput = components["schemas"]["ScriptGenerationInput"];
export type ScriptGenerationOutput = components["schemas"]["ScriptGenerationOutput"];
export type ScriptOutput = components["schemas"]["ScriptOutput"];
export type ScriptPhase = components["schemas"]["ScriptPhase"];
export type ScriptShot = components["schemas"]["ScriptShot"];
export type ScriptVersionOutput = components["schemas"]["ScriptVersionOutput"];
export type SemanticDifference = components["schemas"]["SemanticDifference"];
export type ServerOwnedCopyDefinition = components["schemas"]["ServerOwnedCopyDefinition"];
export type SessionInfoOutput = components["schemas"]["SessionInfoOutput"];
export type SetupWizardOutput = components["schemas"]["SetupWizardOutput"];
export type SetupWizardRequirementOutput = components["schemas"]["SetupWizardRequirementOutput"];
export type SetupWizardSceneReadinessOutput = components["schemas"]["SetupWizardSceneReadinessOutput"];
export type ShotBoundFactItem = components["schemas"]["ShotBoundFactItem"];
export type ShotCreateRequest = components["schemas"]["ShotCreateRequest"];
export type ShotDispatchOutput = components["schemas"]["ShotDispatchOutput"];
export type ShotExecutionClassHint = components["schemas"]["ShotExecutionClassHint"];
export type ShotListOutput = components["schemas"]["ShotListOutput"];
export type ShotOrderInput = components["schemas"]["ShotOrderInput"];
export type ShotOutput = components["schemas"]["ShotOutput"];
export type ShotRegenerateInput = components["schemas"]["ShotRegenerateInput"];
export type ShotUpdateRequest = components["schemas"]["ShotUpdateRequest"];
export type ShotVersionOutput = components["schemas"]["ShotVersionOutput"];
export type ShotVersionPage = components["schemas"]["ShotVersionPage"];
export type SpeakingRateDefinition = components["schemas"]["SpeakingRateDefinition"];
export type StageKey = components["schemas"]["StageKey"];
export type StageStatus = components["schemas"]["StageStatus"];
export type StoryboardApprovalEventOutput = components["schemas"]["StoryboardApprovalEventOutput"];
export type StoryboardApprovalInput = components["schemas"]["StoryboardApprovalInput"];
export type StoryboardApprovalOutput = components["schemas"]["StoryboardApprovalOutput"];
export type StoryboardFact = components["schemas"]["StoryboardFact"];
export type StoryboardPreflight = components["schemas"]["StoryboardPreflight"];
export type StoryboardPreview = components["schemas"]["StoryboardPreview"];
export type StoryboardPreviewShot = components["schemas"]["StoryboardPreviewShot"];
export type StoryboardVersionOutput = components["schemas"]["StoryboardVersionOutput"];
export type StudioFactCreateInput = components["schemas"]["StudioFactCreateInput"];
export type StudioFactOutput = components["schemas"]["StudioFactOutput"];
export type StudioFeatureFlagsOutput = components["schemas"]["StudioFeatureFlagsOutput"];
export type StudioLinksOutput = components["schemas"]["StudioLinksOutput"];
export type StudioMediaAssetDetail = components["schemas"]["StudioMediaAssetDetail"];
export type StudioMediaAssetItem = components["schemas"]["StudioMediaAssetItem"];
export type StudioMediaAssetPage = components["schemas"]["StudioMediaAssetPage"];
export type StudioMetadataOutput = components["schemas"]["StudioMetadataOutput"];
export type StudioOptionItem = components["schemas"]["StudioOptionItem"];
export type StudioProductPage = components["schemas"]["StudioProductPage"];
export type StudioProductSummary = components["schemas"]["StudioProductSummary"];
export type StudioProjectCreateInput = components["schemas"]["StudioProjectCreateInput"];
export type StudioProjectDetailOutput = components["schemas"]["StudioProjectDetailOutput"];
export type StudioProjectPage = components["schemas"]["StudioProjectPage"];
export type StudioProjectSummary = components["schemas"]["StudioProjectSummary"];
export type StudioStoryboardBoundFactItem = components["schemas"]["StudioStoryboardBoundFactItem"];
export type StudioStoryboardGenerationDetailOutput = components["schemas"]["StudioStoryboardGenerationDetailOutput"];
export type StudioStoryboardGenerationInput = components["schemas"]["StudioStoryboardGenerationInput"];
export type StudioStoryboardGenerationOutput = components["schemas"]["StudioStoryboardGenerationOutput"];
export type StudioStoryboardPreviewOutput = components["schemas"]["StudioStoryboardPreviewOutput"];
export type StudioStoryboardShotPreview = components["schemas"]["StudioStoryboardShotPreview"];
export type StudioUploadLimitsOutput = components["schemas"]["StudioUploadLimitsOutput"];
export type StudioVoiceItem = components["schemas"]["StudioVoiceItem"];
export type TalentAssetItemOutput = components["schemas"]["TalentAssetItemOutput"];
export type TalentAssetListOutput = components["schemas"]["TalentAssetListOutput"];
export type TargetPlatform = components["schemas"]["TargetPlatform"];
export type TaskInboxItemOutput = components["schemas"]["TaskInboxItemOutput"];
export type TaskInboxLane = components["schemas"]["TaskInboxLane"];
export type TaskInboxOrderingReason = components["schemas"]["TaskInboxOrderingReason"];
export type TaskInboxOutput = components["schemas"]["TaskInboxOutput"];
export type TenantQuotaOverrideRequest = components["schemas"]["TenantQuotaOverrideRequest"];
export type TenantQuotaOverrideResponse = components["schemas"]["TenantQuotaOverrideResponse"];
export type TenantQuotaStatusOutput = components["schemas"]["TenantQuotaStatusOutput"];
export type TenantSummary = components["schemas"]["TenantSummary"];
export type TenantSwitchInput = components["schemas"]["TenantSwitchInput"];
export type TicketExchangeInput = components["schemas"]["TicketExchangeInput"];
export type ToolRunStatus = components["schemas"]["ToolRunStatus"];
export type TtsVoiceListOutput = components["schemas"]["TtsVoiceListOutput"];
export type TtsVoiceOutput = components["schemas"]["TtsVoiceOutput"];
export type UpdateAiDisclosureInput = components["schemas"]["UpdateAiDisclosureInput"];
export type UploadCompleteInput = components["schemas"]["UploadCompleteInput"];
export type UploadCompleteOutput = components["schemas"]["UploadCompleteOutput"];
export type UploadContentAckOutput = components["schemas"]["UploadContentAckOutput"];
export type UploadInitInput = components["schemas"]["UploadInitInput"];
export type UploadInitOutput = components["schemas"]["UploadInitOutput"];
export type ValidationError = components["schemas"]["ValidationError"];
export type ValidationFinding = components["schemas"]["ValidationFinding"];
export type ValidationReport = components["schemas"]["ValidationReport"];
export type VersionDiffChangeOutput = components["schemas"]["VersionDiffChangeOutput"];
export type VersionDiffEntryOutput = components["schemas"]["VersionDiffEntryOutput"];
export type VersionDiffOutput = components["schemas"]["VersionDiffOutput"];
export type VideoArtifactOutput = components["schemas"]["VideoArtifactOutput"];
export type VideoGenerationInputsOutput = components["schemas"]["VideoGenerationInputsOutput"];
export type VideoGenerationOutput = components["schemas"]["VideoGenerationOutput"];
export type VideoProjectAssetOutput = components["schemas"]["VideoProjectAssetOutput"];
export type VideoProjectBriefUpdateInput = components["schemas"]["VideoProjectBriefUpdateInput"];
export type VideoProjectBudgetOutput = components["schemas"]["VideoProjectBudgetOutput"];
export type VideoProjectDecisionInput = components["schemas"]["VideoProjectDecisionInput"];
export type VideoProjectDuplicateInput = components["schemas"]["VideoProjectDuplicateInput"];
export type VideoProjectInput = components["schemas"]["VideoProjectInput"];
export type VideoProjectLedgerOutput = components["schemas"]["VideoProjectLedgerOutput"];
export type VideoProjectOutput = components["schemas"]["VideoProjectOutput"];
export type VideoProjectReceiptOutput = components["schemas"]["VideoProjectReceiptOutput"];
export type VideoProjectReviewInput = components["schemas"]["VideoProjectReviewInput"];
export type VideoProjectReviewOutput = components["schemas"]["VideoProjectReviewOutput"];
export type VideoProjectSkipInput = components["schemas"]["VideoProjectSkipInput"];
export type VideoProjectStatus = components["schemas"]["VideoProjectStatus"];
export type VideoProjectStepOutput = components["schemas"]["VideoProjectStepOutput"];
export type VideoSceneOutput = components["schemas"]["VideoSceneOutput"];
export type VideoStepStatus = components["schemas"]["VideoStepStatus"];
export type ViralReplicationContractFreezeInput = components["schemas"]["ViralReplicationContractFreezeInput"];
export type ViralReplicationCreateInput = components["schemas"]["ViralReplicationCreateInput"];
export type ViralReplicationCreateProjectInput = components["schemas"]["ViralReplicationCreateProjectInput"];
export type ViralReplicationCreateProjectOutput = components["schemas"]["ViralReplicationCreateProjectOutput"];
export type ViralReplicationDecomposeInput = components["schemas"]["ViralReplicationDecomposeInput"];
export type ViralReplicationDetailOutput = components["schemas"]["ViralReplicationDetailOutput"];
export type ViralReplicationPageOutput = components["schemas"]["ViralReplicationPageOutput"];
export type ViralReplicationRightsOutput = components["schemas"]["ViralReplicationRightsOutput"];
export type ViralReplicationStageDispatchOutput = components["schemas"]["ViralReplicationStageDispatchOutput"];
export type ViralReplicationSummaryOutput = components["schemas"]["ViralReplicationSummaryOutput"];
export type VoiceoverSegment = components["schemas"]["VoiceoverSegment"];
export type WorkspaceAvailability = components["schemas"]["WorkspaceAvailability"];

export interface paths {
  "/.well-known/oauth-protected-resource": {
    get: {
      parameters: {
        query: {
          subpath?: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    head: {
      parameters: {
        query: {
          subpath?: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/.well-known/oauth-protected-resource/{subpath}": {
    get: {
      parameters: {
        path: {
          subpath: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    head: {
      parameters: {
        path: {
          subpath: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/auth/account/delete": {
    post: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["DeleteAccountOutput"];
          };
        };
      };
    };
  };
  "/api/v1/auth/accounts": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["AuthAccountsOutput"];
          };
        };
      };
    };
  };
  "/api/v1/auth/callback": {
    get: {
      parameters: {
        query: {
          code?: string | null;
          state?: string | null;
        };
      };
      responses: {
        "302": {
          content?: never;
        };
        "400": {
          content?: never;
        };
        "401": {
          content?: never;
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
        "429": {
          content?: never;
        };
        "503": {
          content?: never;
        };
      };
    };
  };
  "/api/v1/auth/csrf": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["CsrfTokenOutput"];
          };
        };
      };
    };
  };
  "/api/v1/auth/exchange": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["TicketExchangeInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["SessionInfoOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/auth/login": {
    get: {
      parameters: {
        query: {
          return_to?: string | null;
        };
      };
      responses: {
        "302": {
          content?: never;
        };
        "400": {
          content?: never;
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
        "429": {
          content?: never;
        };
        "503": {
          content?: never;
        };
      };
    };
  };
  "/api/v1/auth/logout": {
    post: {
      requestBody?: {
        content: {
          "application/json": components["schemas"]["LogoutInput"] | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["LogoutOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/auth/me": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["AuthMeOutput"];
          };
        };
      };
    };
  };
  "/api/v1/auth/resource-tickets": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["ResourceTicketInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ResourceTicketOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/auth/session": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["SessionInfoOutput"];
          };
        };
      };
    };
  };
  "/api/v1/auth/sessions/revoke": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["RevokeSessionInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["RevokeSessionOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/auth/tenants/switch": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["TenantSwitchInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["SessionInfoOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/billing/ledger/reconciliation": {
    get: {
      parameters: {
        query: {
          date?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["LedgerReconciliationReportOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/billing/projects-usage": {
    get: {
      parameters: {
        query: {
          month?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProjectsUsageOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/billing/summary": {
    get: {
      parameters: {
        query: {
          month: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BillingSummaryOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/creative-patterns": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["CreativePatternOutput"]>;
          };
        };
      };
    };
  };
  "/api/v1/credits/balance": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["CreditBalanceOutput"];
          };
        };
      };
    };
  };
  "/api/v1/credits/estimate": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["CreditEstimateInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["CreditEstimateOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/credits/ledger": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          entry_type?: "reserve" | "settle" | "release" | null;
          limit?: number;
          project_id?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["CreditLedgerPage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/credits/projects-usage": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          limit?: number;
          month?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProjectCreditUsagePage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/diagnostics/bundle": {
    post: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
  };
  "/api/v1/embed/claims": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["EmbedClaimCreateInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["EmbedClaimCreatedOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/embed/claims/{matter_ref}/resolve": {
    post: {
      parameters: {
        path: {
          matter_ref: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["EmbedClaimResolveInput"] | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["EmbedClaimResolvedOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/governance/signoffs": {
    get: {
      parameters: {
        query: {
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["GovernanceSignoffOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["GovernanceSignoffInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["GovernanceSignoffOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/governance/signoffs/{signoff_id}": {
    get: {
      parameters: {
        path: {
          signoff_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["GovernanceSignoffOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/governance/tenants/quotas": {
    put: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["TenantQuotaOverrideRequest"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["TenantQuotaOverrideResponse"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/jobs/{job_id}": {
    get: {
      parameters: {
        path: {
          job_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["JobOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/jobs/{job_id}/events": {
    get: {
      parameters: {
        path: {
          job_id: string;
        };
        query: {
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["JobEventOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/media-assets": {
    get: {
      parameters: {
        query: {
          asset_kind?: components["schemas"]["MediaAssetKind"] | null;
          created_from?: string | null;
          created_to?: string | null;
          cursor?: string | null;
          deduplicate?: boolean;
          include_archived?: boolean;
          limit?: number;
          product_id?: string | null;
          q?: string | null;
          review_verdict?: components["schemas"]["MediaAssetReviewVerdict"] | null;
          rights_status?: components["schemas"]["MediaAssetRightsStatus"] | null;
          scene_key?: components["schemas"]["SceneKey"] | null;
          tags?: Array<string> | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MediaAssetListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/media-assets/products": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["MediaAssetProductOptionOutput"]>;
          };
        };
      };
    };
  };
  "/api/v1/media-assets/{asset_id}": {
    get: {
      parameters: {
        path: {
          asset_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MediaAssetDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    patch: {
      parameters: {
        path: {
          asset_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["MediaAssetUpdateInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MediaAssetDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/media-assets/{asset_id}/archive": {
    post: {
      parameters: {
        path: {
          asset_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MediaAssetDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/media-assets/{asset_id}/file": {
    get: {
      parameters: {
        path: {
          asset_id: string;
        };
        query: {
          disposition?: "inline" | "attachment";
          rendition?: components["schemas"]["AssetRenditionRole"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/media-assets/{asset_id}/unarchive": {
    post: {
      parameters: {
        path: {
          asset_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MediaAssetDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/product-imports": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ProductImportInput"];
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["ProductImportOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/product-imports/{job_id}/attempts": {
    get: {
      parameters: {
        path: {
          job_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["ImportAttemptOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products": {
    get: {
      parameters: {
        query: {
          limit?: number | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["ProductOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["ManualProductInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ProductOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}": {
    get: {
      parameters: {
        path: {
          product_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProductOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/fact-translations": {
    get: {
      parameters: {
        path: {
          product_id: string;
        };
        query: {
          locale?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["FactTranslationListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/fact-translations/generate": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["GenerateFactTranslationsInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["FactTranslationListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/fact-translations/{translation_id}/confirm": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          product_id: string;
          translation_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ConfirmFactTranslationInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["FactTranslationItemOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/facts": {
    post: {
      parameters: {
        path: {
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["FactInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ProductFactOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/facts/batch-status": {
    post: {
      parameters: {
        path: {
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["FactBatchStatusInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["FactBatchStatusOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/facts/{fact_id}": {
    patch: {
      parameters: {
        path: {
          fact_id: string;
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["FactStatusInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProductFactOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/promotion-facts": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["PromotionFactInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ProductFactOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/script-generations": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          product_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ScriptGenerationInput"];
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["JobOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/products/{product_id}/snapshots": {
    get: {
      parameters: {
        path: {
          product_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["ProductSnapshotWithFactsOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}": {
    get: {
      parameters: {
        path: {
          script_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ScriptOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/compare": {
    get: {
      parameters: {
        path: {
          script_id: string;
        };
        query: {
          left: string;
          right: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VersionDiffOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/creative-comparison": {
    get: {
      parameters: {
        path: {
          script_id: string;
        };
        query: {
          control: string;
          variant: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["CreativeComparisonProjection"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions": {
    get: {
      parameters: {
        path: {
          script_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["ScriptVersionOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions/{version_id}": {
    get: {
      parameters: {
        path: {
          script_id: string;
          version_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ScriptVersionOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions/{version_id}/derive": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          script_id: string;
          version_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["DeriveVersionInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ScriptVersionOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions/{version_id}/export": {
    get: {
      parameters: {
        path: {
          script_id: string;
          version_id: string;
        };
        query: {
          format?: "json" | "markdown";
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions/{version_id}/storyboard-preflight": {
    get: {
      parameters: {
        path: {
          script_id: string;
          version_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StoryboardPreflight"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/scripts/{script_id}/versions/{version_id}/storyboards": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          script_id: string;
          version_id: string;
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["StoryboardVersionOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/settings/providers": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProviderSettingListOutput"];
          };
        };
      };
    };
  };
  "/api/v1/settings/providers/tencent_mps/voices": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["TtsVoiceListOutput"];
          };
        };
      };
    };
  };
  "/api/v1/settings/providers/{provider_key}": {
    put: {
      parameters: {
        header: {
          "X-Settings-Token"?: string | null;
        };
        path: {
          provider_key: components["schemas"]["ProviderKey"];
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ProviderSettingUpdateInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProviderSettingOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    delete: {
      parameters: {
        header: {
          "X-Settings-Token"?: string | null;
        };
        path: {
          provider_key: components["schemas"]["ProviderKey"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProviderDeleteOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/settings/providers/{provider_key}/test": {
    post: {
      parameters: {
        header: {
          "X-Settings-Token"?: string | null;
        };
        path: {
          provider_key: components["schemas"]["ProviderKey"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProviderTestOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/storyboards/{storyboard_id}": {
    get: {
      parameters: {
        path: {
          storyboard_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StoryboardVersionOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/storyboards/{storyboard_id}/approval": {
    get: {
      parameters: {
        path: {
          storyboard_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StoryboardApprovalOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/storyboards/{storyboard_id}/approval-events": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          storyboard_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["StoryboardApprovalInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["StoryboardApprovalEventOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/storyboards/{storyboard_id}/preview": {
    get: {
      parameters: {
        path: {
          storyboard_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StoryboardPreview"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BatchListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        header: {
          "Idempotency-Key"?: string | null;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["BatchCreateInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["BatchDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches/estimate": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["BatchCreateInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BatchEstimateOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches/{batch_id}": {
    get: {
      parameters: {
        path: {
          batch_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BatchDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches/{batch_id}/cancel": {
    post: {
      parameters: {
        path: {
          batch_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BatchDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches/{batch_id}/events/stream": {
    get: {
      parameters: {
        header: {
          "Last-Event-ID"?: string | null;
        };
        path: {
          batch_id: string;
        };
        query: {
          after_sequence?: number | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/batches/{batch_id}/resume": {
    post: {
      parameters: {
        path: {
          batch_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BatchDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/intents": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["CreationIntentInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["CreationIntentOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/media-assets": {
    get: {
      parameters: {
        query: {
          asset_kind?: components["schemas"]["MediaAssetKind"] | null;
          cursor?: string | null;
          include_archived?: boolean;
          limit?: number;
          product_id?: string | null;
          q?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioMediaAssetPage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/media-assets/{asset_id}": {
    get: {
      parameters: {
        path: {
          asset_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioMediaAssetDetail"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/media-assets/{asset_id}/reuse": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          asset_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["AssetReuseInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/metadata": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioMetadataOutput"];
          };
        };
      };
    };
  };
  "/api/v1/studio/products": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          limit?: number;
          q?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProductPage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["ManualProductCreateInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ProductDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/products/{product_id}": {
    get: {
      parameters: {
        path: {
          product_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProductDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/quotas": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["TenantQuotaStatusOutput"];
          };
        };
      };
    };
  };
  "/api/v1/studio/storyboard-generations": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["StudioStoryboardGenerationInput"];
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["StudioStoryboardGenerationOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/storyboard-generations/{job_id}": {
    get: {
      parameters: {
        path: {
          job_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioStoryboardGenerationDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/talent-assets": {
    get: {
      parameters: {
        query: {
          locale?: string | null;
          region?: string | null;
          shot_kind?: "standard_gen" | "avatar_talking_head" | "product_holding_live" | null;
          subject_type?: "avatar_likeness" | "voice" | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["TalentAssetListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/video-projects": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          include_archived?: boolean;
          limit?: number;
          parent_project_id?: string | null;
          q?: string | null;
          status?: string | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProjectPage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["StudioProjectCreateInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/video-projects/{project_id}": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/video-projects/{project_id}/ai-disclosure": {
    put: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["UpdateAiDisclosureInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["AiDisclosureOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/video-projects/{project_id}/derive-aspect-ratios": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key"?: string | null;
        };
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["DeriveAspectRatiosInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["DeriveAspectRatiosDryRunOutput"];
          };
        };
        "201": {
          content: {
            "application/json": components["schemas"]["DeriveAspectRatiosOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/studio/video-projects/{project_id}/derive-locales": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key"?: string | null;
        };
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["DeriveLocalesInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["DeriveLocalesDryRunOutput"];
          };
        };
        "201": {
          content: {
            "application/json": components["schemas"]["DeriveLocalesOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/tasks": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["TaskInboxOutput"];
          };
        };
      };
    };
  };
  "/api/v1/tasks/{task_id}": {
    get: {
      parameters: {
        path: {
          task_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["MissionControlOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/tasks/{task_id}/artifacts": {
    get: {
      parameters: {
        path: {
          task_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["EvidenceArtifactWorkspaceOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/tasks/{task_id}/matter-replay": {
    get: {
      parameters: {
        path: {
          task_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Record<string, unknown>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/tasks/{task_id}/replay": {
    get: {
      parameters: {
        path: {
          task_id: string;
        };
        query: {
          after_sequence?: number | null;
          limit?: number;
          through_sequence?: number | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ApprovalReplayOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/uploads": {
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["UploadInitInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["UploadInitOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/uploads/{upload_id}/complete": {
    post: {
      parameters: {
        path: {
          upload_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["UploadCompleteInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["UploadCompleteOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/uploads/{upload_id}/content": {
    put: {
      parameters: {
        path: {
          upload_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["UploadContentAckOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/uploads/{upload_id}/file": {
    get: {
      parameters: {
        path: {
          upload_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-generations": {
    get: {
      parameters: {
        query: {
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["VideoGenerationOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
  };
  "/api/v1/video-generations/{generation_id}": {
    get: {
      parameters: {
        path: {
          generation_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoGenerationOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-generations/{generation_id}/artifact": {
    get: {
      parameters: {
        path: {
          generation_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects": {
    get: {
      parameters: {
        query: {
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["VideoProjectOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["VideoProjectInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/motion-references": {
    post: {
      requestBody: {
        content: {
          "multipart/form-data": components["schemas"]["Body_upload_motion_reference_api_v1_video_projects_motion_references_post"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["MotionReferenceUploadOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/motion-references/presets": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["MotionReferencePresetOutput"]>;
          };
        };
      };
    };
    post: {
      requestBody: {
        content: {
          "application/json": components["schemas"]["MotionReferencePresetInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["MotionReferencePresetOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/motion-references/presets/{preset_key}": {
    delete: {
      parameters: {
        path: {
          preset_key: string;
        };
      };
      responses: {
        "204": {
          content?: never;
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/motion-references/{filename}": {
    get: {
      parameters: {
        path: {
          filename: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/approve": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["VideoProjectDecisionInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/archive": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/artifact": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
        query: {
          disposition?: "inline" | "attachment";
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/assemble": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          project_id: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["AssembleInput"] | null;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["AssembleDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/assets": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "multipart/form-data": components["schemas"]["Body_upload_project_asset_api_v1_video_projects__project_id__assets_post"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["VideoProjectAssetOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/assets/{asset_id}/file": {
    get: {
      parameters: {
        path: {
          asset_id: string;
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/brief": {
    patch: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["VideoProjectBriefUpdateInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/budget": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectBudgetOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/budget-override": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["BudgetOverrideInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["BudgetOverrideOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/cancel": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ProjectCancelOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/delivery-bundle": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/delivery-envelope": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["DeliveryEnvelopeOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/duplicate": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["VideoProjectDuplicateInput"] | null;
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/events/stream": {
    get: {
      parameters: {
        header: {
          "Last-Event-ID"?: string | null;
        };
        path: {
          project_id: string;
        };
        query: {
          after_sequence?: number | null;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/gates/{gate_key}": {
    post: {
      parameters: {
        path: {
          gate_key: "script" | "keyframes" | "clips" | "final";
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["GateDecisionInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/ledger": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectLedgerOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/receipts": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["VideoProjectReceiptOutput"]>;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/reconciliations": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ReconciliationStateOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        header: {
          "Idempotency-Key"?: string | null;
        };
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ReconciliationInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ReconciliationRecordOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/retry-failed": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/review": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectReviewOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["VideoProjectReviewInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectReviewOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/review/bundle": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/review/sagepack": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/run-next": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots": {
    get: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        header: {
          "Idempotency-Key"?: string | null;
        };
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ShotCreateRequest"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ShotOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/generate-all": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          project_id: string;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["BatchShotDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/order": {
    put: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ShotOrderInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}": {
    delete: {
      parameters: {
        path: {
          project_id: string;
          shot_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotListOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    patch: {
      parameters: {
        path: {
          project_id: string;
          shot_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ShotUpdateRequest"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}/cancel": {
    post: {
      parameters: {
        path: {
          project_id: string;
          shot_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}/generate": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          project_id: string;
          shot_id: string;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["ShotDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}/regenerate": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          project_id: string;
          shot_id: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["ShotRegenerateInput"] | null;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["ShotDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions": {
    get: {
      parameters: {
        path: {
          project_id: string;
          shot_id: string;
        };
        query: {
          cursor?: string | null;
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ShotVersionPage"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions/{version_number}/media/{media_kind}": {
    get: {
      parameters: {
        path: {
          media_kind: "clip" | "keyframe";
          project_id: string;
          shot_id: string;
          version_number: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/skip": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["VideoProjectSkipInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["VideoProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-projects/{project_id}/unarchive": {
    post: {
      parameters: {
        path: {
          project_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["StudioProjectDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/video-scenes": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": Array<components["schemas"]["VideoSceneOutput"]>;
          };
        };
      };
    };
  };
  "/api/v1/viral-replications": {
    get: {
      parameters: {
        query: {
          cursor?: string | null;
          limit?: number;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ViralReplicationPageOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ViralReplicationCreateInput"];
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ViralReplicationDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/viral-replications/{job_id}": {
    get: {
      parameters: {
        path: {
          job_id: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ViralReplicationDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/viral-replications/{job_id}/adapt": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          job_id: string;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["ViralReplicationStageDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/viral-replications/{job_id}/contract/freeze": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          job_id: string;
        };
      };
      requestBody: {
        content: {
          "application/json": components["schemas"]["ViralReplicationContractFreezeInput"];
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": components["schemas"]["ViralReplicationDetailOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/viral-replications/{job_id}/create-project": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          job_id: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["ViralReplicationCreateProjectInput"] | null;
        };
      };
      responses: {
        "201": {
          content: {
            "application/json": components["schemas"]["ViralReplicationCreateProjectOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/api/v1/viral-replications/{job_id}/decompose": {
    post: {
      parameters: {
        header: {
          "Idempotency-Key": string;
        };
        path: {
          job_id: string;
        };
      };
      requestBody?: {
        content: {
          "application/json": components["schemas"]["ViralReplicationDecomposeInput"] | null;
        };
      };
      responses: {
        "202": {
          content: {
            "application/json": components["schemas"]["ViralReplicationStageDispatchOutput"];
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
  "/health/live": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": Record<string, string>;
          };
        };
      };
    };
  };
  "/health/ready": {
    get: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
  };
  "/mcp/v1": {
    post: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
    options: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
  };
  "/mcp/v1/": {
    post: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
    options: {
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
      };
    };
  };
  "/mcp/v1/deliverables/{download_token}": {
    get: {
      parameters: {
        path: {
          download_token: string;
        };
      };
      responses: {
        "200": {
          content: {
            "application/json": unknown;
          };
        };
        "422": {
          content: {
            "application/json": components["schemas"]["HTTPValidationError"];
          };
        };
      };
    };
  };
}
