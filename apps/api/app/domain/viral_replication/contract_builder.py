"""Canonical SV-Agent artifact builders reusing artifact_contracts.py directly (B7 / AD-10)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domain.sv_agent.artifact_contracts import (
    _MECHANISM_COMPONENTS,
    bind_artifact_digest,
    validate_artifact_chain,
)
from app.domain.viral_replication.fact_mapping import FactMappingResult

DEFAULT_COMPONENT_BY_MECHANISM: dict[str, str] = {
    "narrative-transformation": "narrative_arc",
    "proof-demonstration": "proof_device",
    "experience-pov": "experience_pov",
    "attention-grammar": "hook_trigger",
    "conversion-action": "objection_resolution",
    "trend-native": "template_grammar",
}

_DEFAULT_STOP_CONDITIONS = (
    "unsupported_claim_detected",
    "originality_copy_detected",
    "reference_rights_missing",
)
_DEFAULT_ACCEPTANCE_GATES = (
    "fact_binding_verified",
    "originality_delta_verified",
    "storyboard_human_approval",
)


def _artifact_ref(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_id": artifact["artifact_id"],
        "artifact_type": artifact["artifact_type"],
        "task_ref": artifact["task_ref"],
        "run_ref": artifact["run_ref"],
        "version": artifact["version"],
        "content_digest": artifact["content_digest"],
    }


def _utc_str(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _subject_not_applicable() -> dict[str, Any]:
    return {
        "state": "not_applicable",
        "product_snapshot_id": None,
        "product_snapshot_digest": None,
        "market": None,
        "locale": None,
        "limitations": ["Product snapshot not yet bound at decomposition stage."],
    }


def _subject_exact_snapshot(snapshot_id: UUID, snapshot_digest: str) -> dict[str, Any]:
    return {
        "state": "exact_snapshot",
        "product_snapshot_id": str(snapshot_id),
        "product_snapshot_digest": snapshot_digest,
        "market": "CN",
        "locale": "zh-CN",
        "limitations": [],
    }


def _frozen_components_for(primary_mechanism: str, selected_component: str) -> list[str]:
    allowed = _MECHANISM_COMPONENTS[primary_mechanism]
    if selected_component not in allowed:
        raise ValueError(
            f"selected_component '{selected_component}' is invalid for mechanism '{primary_mechanism}'."
        )
    return sorted(allowed - {selected_component})


def _mechanism_observations(
    primary_mechanism: str,
    timeline: Sequence[dict[str, Any]],
    source_ref: str,
) -> dict[str, Any]:
    t0 = float(timeline[0]["start_seconds"]) if timeline else 0.0
    t1 = float(timeline[0]["end_seconds"]) if timeline else 1.0
    if t1 <= t0:
        t1 = round(t0 + 1.0, 3)
    if primary_mechanism == "narrative-transformation":
        return {
            "mechanism": "narrative-transformation",
            "beats": [
                {
                    "role": "hook",
                    "start_seconds": t0,
                    "end_seconds": t1,
                    "observable_function": "Opening narrative beat detected from local timing.",
                    "surface_expression": "timing-only structural slot (raw text excluded)",
                    "surface_disposition": "replace_required",
                    "availability": "observed",
                    "source_refs": [source_ref],
                }
            ],
        }
    if primary_mechanism == "proof-demonstration":
        return {
            "mechanism": "proof-demonstration",
            "steps": [
                {
                    "phase": "setup",
                    "start_seconds": t0,
                    "end_seconds": t1,
                    "proof_device": "visual_demonstration_slot",
                    "observable_function": "Visual demonstration beat detected from local timing.",
                    "observed_phenomenon": "timing-only structural observation (raw media/text excluded)",
                    "allowed_conclusion": "Structural demonstration slot exists; product claims require confirmed facts.",
                    "availability": "observed",
                    "source_refs": [source_ref],
                    "limitations": ["Raw reference transcript/OCR text is discarded."],
                }
            ],
        }
    if primary_mechanism == "experience-pov":
        return {
            "mechanism": "experience-pov",
            "cues": [
                {
                    "cue_type": "pov",
                    "start_seconds": t0,
                    "end_seconds": t1,
                    "observable_function": "Experience framing observed without copying raw pixels.",
                    "surface_expression": "timing-only structural slot (raw media excluded)",
                    "replaceable_fields": ["product_visuals", "voiceover", "caption"],
                    "availability": "observed",
                    "source_refs": [source_ref],
                }
            ],
        }
    if primary_mechanism == "attention-grammar":
        return {
            "mechanism": "attention-grammar",
            "pattern_identity": {"pattern_key": "local_cut_cadence", "pattern_version": 1},
            "observations": [
                {
                    "component": "hook_trigger",
                    "start_seconds": t0,
                    "end_seconds": t1,
                    "carrier": "opening_cut",
                    "observable_function": "Opening cut cadence observed locally.",
                    "surface_modality": "visual",
                    "surface_disposition": "replace_required",
                    "source_refs": [source_ref],
                    "availability": "observed",
                    "shot_or_phase_anchor": "opening_hook",
                }
            ],
        }
    if primary_mechanism == "conversion-action":
        return {
            "mechanism": "conversion-action",
            "reference_surface_is_target_copy": False,
            "observations": [
                {
                    "component": comp,
                    "start_seconds": t0 if comp == "cta_invitation" else None,
                    "end_seconds": t1 if comp == "cta_invitation" else None,
                    "observable_function": f"Conversion component slot '{comp}' assessed locally.",
                    "surface_modality": "text",
                    "surface_disposition": "replace_required",
                    "availability": "observed" if comp == "cta_invitation" else "not_present",
                    "source_refs": [source_ref],
                    "unknowns": [] if comp == "cta_invitation" else ["not_observed_locally"],
                }
                for comp in (
                    "objection_resolution",
                    "promotion_contract",
                    "cta_invitation",
                    "action_path",
                )
            ],
        }
    return {
        "mechanism": "trend-native",
        "observations": [
            {
                "component": comp,
                "start_seconds": t0 if comp == "template_grammar" else None,
                "end_seconds": t1 if comp == "template_grammar" else None,
                "observable_function": f"Trend component slot '{comp}' assessed locally.",
                "surface_modality": "audio" if comp == "audio_function" else "visual",
                "surface_disposition": "replace_required",
                "availability": "observed" if comp == "template_grammar" else "not_present",
                "source_refs": [source_ref],
                "unknowns": [] if comp == "template_grammar" else ["not_observed_locally"],
            }
            for comp in (
                "trend_signal_binding",
                "trend_semantic_frame",
                "template_grammar",
                "audio_function",
            )
        ],
        "source_reuse_boundary": {
            "source_identity": "excluded_from_target",
            "source_audio": "analysis_only",
            "source_template": "analysis_only",
            "target_execution_inclusion": False,
        },
    }


def build_decomposition_artifacts(
    *,
    job_id: UUID,
    reference_upload_id: UUID,
    reference_sha256: str,
    duration_seconds: float,
    primary_mechanism: str,
    timeline: Sequence[dict[str, Any]],
    unsupported_claims: Sequence[str],
    unknowns: Sequence[str],
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build and chain-validate ReferenceBundle, DecompositionMap, and PatternHypothesis."""
    ts = now or datetime.now(UTC)
    task_ref = f"vr-task-{job_id}"
    run_ref = f"vr-run-{job_id}"
    src_ref_id = f"src-{reference_upload_id}"
    source_refs = [{"source_ref": src_ref_id, "source_kind": "local_media", "source_digest": reference_sha256}]
    subject = _subject_not_applicable()

    ref_bundle = bind_artifact_digest(
        {
            "schema_version": "sv.reference-bundle.v1",
            "artifact_id": f"rb-{job_id}",
            "artifact_type": "reference_bundle",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "validated",
            "input_refs": [],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "fact",
            "proof_level": "local",
            "limitations": ["No malware or content-safety scanning performed on upload."],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "reference_id": f"ref-{reference_upload_id}",
            "source_locator": f"media:{reference_upload_id}",
            "source_digest": reference_sha256,
            "platform": "other",
            "performance_window": {
                "start": ts.date().isoformat(),
                "end": ts.date().isoformat(),
                "timezone": "UTC",
            },
            "captured_at": _utc_str(ts),
            "rights_state": "analysis_only",
            "playability_state": "playable",
            "candidate_state": "candidate",
            "observations": [
                {
                    "observation_ref": "obs-duration",
                    "metric": "duration_seconds",
                    "state": "observed",
                    "value": round(float(duration_seconds), 3),
                    "unit": "seconds",
                    "source_refs": [src_ref_id],
                }
            ],
        }
    )

    mech_obs = _mechanism_observations(primary_mechanism, timeline, src_ref_id)
    decomp = bind_artifact_digest(
        {
            "schema_version": "sv.decomposition-map.v1",
            "artifact_id": f"dm-{job_id}",
            "artifact_type": "decomposition_map",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "validated",
            "input_refs": [_artifact_ref(ref_bundle)],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "inference",
            "proof_level": "local",
            "limitations": [
                "Raw transcript and OCR text are discarded; only minimal anti-copy hashes are retained."
            ],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "reference_bundle_ref": _artifact_ref(ref_bundle),
            "timeline": list(timeline),
            "primary_mechanism": primary_mechanism,
            "secondary_mechanisms": [],
            "mechanism_observations": mech_obs,
            "unsupported_claims": list(unsupported_claims),
            "unknowns": list(unknowns),
        }
    )

    hypothesis = bind_artifact_digest(
        {
            "schema_version": "sv.pattern-hypothesis.v1",
            "artifact_id": f"ph-{job_id}",
            "artifact_type": "pattern_hypothesis",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "validated",
            "input_refs": [_artifact_ref(decomp)],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "inference",
            "proof_level": "local",
            "limitations": ["Structural hypothesis only; does not establish causal performance."],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "decomposition_map_ref": _artifact_ref(decomp),
            "primary_mechanism": primary_mechanism,
            "hypothesis": (
                f"Apply structural mechanism '{primary_mechanism}' cadence to seller product "
                "using confirmed/locked facts only."
            ),
            "invariant_elements": [
                "timed_opening_hook",
                "structured_beat_pacing",
                "closing_cta_slot",
            ],
            "replaceable_elements": [
                "seller_product_visuals",
                "confirmed_fact_voiceover",
                "fresh_captions",
                "new_background_audio",
            ],
            "prohibited_elements": [
                "reference_video_frames",
                "reference_audio_or_music",
                "reference_likeness_or_portraits",
                "reference_brand_marks",
                "reference_verbatim_copy",
            ],
            "adaptation_constraints": [
                "only_confirmed_or_locked_facts",
                "no_unsupported_claims",
                "storyboard_approval_required",
            ],
            "evidence_scope": [f"media:{reference_upload_id}"],
            "unknowns": list(unknowns),
        }
    )

    validate_artifact_chain((ref_bundle, decomp, hypothesis))
    return ref_bundle, decomp, hypothesis


def build_contract_artifacts(
    *,
    job_id: UUID,
    reference_bundle: dict[str, Any],
    decomposition_map: dict[str, Any],
    pattern_hypothesis: dict[str, Any],
    snapshot_id: UUID,
    snapshot_digest: str,
    primary_mechanism: str,
    selected_component: str,
    target_duration_seconds: int,
    language: str,
    mapping: FactMappingResult,
    extra_stop_conditions: Sequence[str] = (),
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build and chain-validate ReplicationPlan, FactMap, and immutable ReplicationContract."""
    ts = now or datetime.now(UTC)
    task_ref = reference_bundle["task_ref"]
    run_ref = reference_bundle["run_ref"]
    source_refs = reference_bundle["source_refs"]
    subject = _subject_exact_snapshot(snapshot_id, snapshot_digest)
    frozen_components = _frozen_components_for(primary_mechanism, selected_component)
    stop_conditions = list(dict.fromkeys([*_DEFAULT_STOP_CONDITIONS, *extra_stop_conditions]))
    execution_budget = {
        "max_variants": 1,
        "max_iterations": 1,
        "max_duration_seconds": target_duration_seconds,
        "stop_on_violation": True,
    }
    selected_ids = [str(fid) for fid in mapping.bound_fact_ids]
    excluded_ids = [str(fid) for fid in mapping.excluded_fact_ids]

    plan = bind_artifact_digest(
        {
            "schema_version": "sv.replication-plan.v1",
            "artifact_id": f"rp-{job_id}",
            "artifact_type": "replication_plan",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "validated",
            "input_refs": [
                _artifact_ref(pattern_hypothesis),
                _artifact_ref(reference_bundle),
            ],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "inference",
            "proof_level": "local",
            "limitations": [],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "pattern_hypothesis_ref": _artifact_ref(pattern_hypothesis),
            "control_reference_ref": _artifact_ref(reference_bundle),
            "primary_mechanism": primary_mechanism,
            "selected_component": selected_component,
            "control_id": f"ctrl-{job_id}",
            "variant_id": f"var-{job_id}",
            "changed_dimension": selected_component,
            "frozen_components": frozen_components,
            "target_platform": "other",
            "target_duration_seconds": target_duration_seconds,
            "execution_budget": execution_budget,
            "stop_conditions": stop_conditions,
            "acceptance_gates": list(_DEFAULT_ACCEPTANCE_GATES),
            "rights_state": "analysis_only",
            "requires_human_approval": True,
        }
    )

    claim_mappings = [
        {
            "claim_id": entry.claim_id,
            "claim_text": (
                f"confirmed_fact:{entry.fact_id}"
                if entry.disposition == "bind"
                else "无法支持"
            ),
            "disposition": entry.disposition,
            "fact_id": entry.fact_id,
            "fact_status": entry.fact_status,
            "evidence_refs": [f"fact:{entry.fact_id}"] if entry.fact_id else [],
            "reason": entry.reason,
        }
        for entry in mapping.entries
    ]
    fact_map = bind_artifact_digest(
        {
            "schema_version": "sv.fact-map.v1",
            "artifact_id": f"fm-{job_id}",
            "artifact_type": "fact_map",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "validated",
            "input_refs": [_artifact_ref(plan)],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "fact",
            "proof_level": "local",
            "limitations": [],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "replication_plan_ref": _artifact_ref(plan),
            "claim_scope": "product_claims",
            "product_snapshot_id": str(snapshot_id),
            "product_snapshot_digest": snapshot_digest,
            "claim_mappings": claim_mappings,
            "selected_fact_ids": selected_ids,
            "excluded_fact_ids": excluded_ids,
            "unsupported_claims": list(mapping.unsupported_labels),
        }
    )

    contract = bind_artifact_digest(
        {
            "schema_version": "sv.replication-contract.v1",
            "artifact_id": f"rc-{job_id}",
            "artifact_type": "replication_contract",
            "task_ref": task_ref,
            "run_ref": run_ref,
            "version": 1,
            "status": "approved",
            "input_refs": [
                _artifact_ref(plan),
                _artifact_ref(fact_map),
                _artifact_ref(decomposition_map),
            ],
            "source_refs": source_refs,
            "subject_binding": subject,
            "evidence_level": "fact",
            "proof_level": "local",
            "limitations": ["Contract is frozen and immutable at DB level."],
            "created_at": _utc_str(ts),
            "supersedes_artifact_id": None,
            "replication_plan_ref": _artifact_ref(plan),
            "fact_map_ref": _artifact_ref(fact_map),
            "decomposition_map_ref": _artifact_ref(decomposition_map),
            "primary_mechanism": primary_mechanism,
            "selected_component": selected_component,
            "frozen_components": frozen_components,
            "claim_scope": "product_claims",
            "control_id": plan["control_id"],
            "variant_id": plan["variant_id"],
            "changed_dimension": selected_component,
            "frozen_configuration": {
                "language": language,
                "market": "CN",
                "platform": "other",
                "duration_seconds": target_duration_seconds,
                "model": "server-managed-fake-adapter",
                "material_scope": ["seller_confirmed_facts", "fresh_storyboard_assets"],
                "execution_budget": execution_budget,
            },
            "selected_fact_ids": selected_ids,
            "excluded_fact_ids": excluded_ids,
            "stop_conditions": stop_conditions,
            "acceptance_gates": list(_DEFAULT_ACCEPTANCE_GATES),
            "rights_state": "analysis_only",
            "approval_ref": f"rights-decl:{job_id}",
            "immutable": True,
        }
    )

    validate_artifact_chain(
        (reference_bundle, decomposition_map, pattern_hypothesis, plan, fact_map, contract)
    )
    return plan, fact_map, contract
