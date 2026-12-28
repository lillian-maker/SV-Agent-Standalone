"""Compile adapted ScriptDraft & CompiledPatternDefinition from confirmed facts only (B7)."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact
from app.domain.scripts.models import ScriptDraft, ScriptPhase, ScriptShot
from app.domain.scripts.patterns import CompiledPatternDefinition, compile_pattern
from app.domain.scripts.validation import validate_script
from app.domain.video.budget import MAX_SHOTS_BY_TARGET_DURATION

PATTERN_KEY_BY_MECHANISM: dict[str, str] = {
    "narrative-transformation": "before_after",
    "proof-demonstration": "myth_busting",
    "experience-pov": "testimonial",
    "attention-grammar": "listicle",
    "conversion-action": "offer_cta",
    "trend-native": "listicle",
}


class AdaptationValidationError(ValueError):
    code = "VIRAL_REPLICATION_STATE_INVALID"


def build_adapted_script_draft(
    *,
    primary_mechanism: str,
    target_duration_seconds: int,
    language: str,
    snapshot_id: UUID,
    selected_facts: Sequence[ProductFact],
    excluded_facts: Sequence[ProductFact] = (),
) -> tuple[CompiledPatternDefinition, ScriptDraft]:
    """Build a strictly fact-bound ScriptDraft passing validate_script()."""
    if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
        raise AdaptationValidationError("target_duration_seconds must be 15 or 30.")
    confirmed = [
        f for f in selected_facts if f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
    ]
    if not confirmed:
        raise AdaptationValidationError("No confirmed or locked product facts available.")

    pattern_key = PATTERN_KEY_BY_MECHANISM.get(primary_mechanism, "before_after")
    compiled = compile_pattern(
        pattern_key,
        duration_seconds=target_duration_seconds,
        language=language,
    )
    if len(compiled.shots) > MAX_SHOTS_BY_TARGET_DURATION[target_duration_seconds]:
        raise AdaptationValidationError("Compiled pattern shot count exceeds pipeline cap.")

    copy = compiled.server_owned_copy
    total_weight = sum(s.budget_weight for s in compiled.shots)
    elapsed = 0.0
    shots: list[ScriptShot] = []
    phase_bounds: dict[str, tuple[float, float]] = {}
    for idx, shot_def in enumerate(compiled.shots):
        duration = target_duration_seconds * shot_def.budget_weight / total_weight
        start_s = round(elapsed, 3)
        end_s = (
            float(target_duration_seconds)
            if idx == len(compiled.shots) - 1
            else round(elapsed + duration, 3)
        )
        elapsed = end_s
        prev = phase_bounds.get(shot_def.phase_key)
        phase_bounds[shot_def.phase_key] = (
            start_s if prev is None else min(prev[0], start_s),
            end_s if prev is None else max(prev[1], end_s),
        )
        fact = confirmed[idx % len(confirmed)]
        claim_text = fact.claim.strip()
        shots.append(
            ScriptShot(
                phase_key=shot_def.phase_key,
                role=shot_def.role,
                start_seconds=start_s,
                end_seconds=end_s,
                voiceover=claim_text,
                visual=copy.visual,
                action=copy.action,
                caption=claim_text,
                acceptance_shot=copy.acceptance_shot,
                product_claims=[claim_text],
                supported_fact_ids=[fact.id],
            )
        )

    phases = [
        ScriptPhase(
            key=p.key,
            purpose=p.purpose,
            start_seconds=phase_bounds[p.key][0],
            end_seconds=phase_bounds[p.key][1],
        )
        for p in compiled.phases
        if p.key in phase_bounds
    ]
    draft = ScriptDraft(
        snapshot_id=snapshot_id,
        language=language,
        audience="general",
        target_duration_seconds=target_duration_seconds,
        phases=phases,
        shots=shots,
        titles=[copy.title],
        tags=[compiled.key, copy.tag_suffix],
        shooting_list=list(copy.shooting_list),
    )
    report = validate_script(
        draft,
        {f.id: f for f in confirmed},
        excluded_facts={f.id: f for f in excluded_facts},
        pattern_definition=compiled,
    )
    if not report.acceptable:
        codes = ", ".join(f.rule_id for f in report.findings)
        raise AdaptationValidationError(f"Adapted script failed validation: {codes}")
    return compiled, draft
