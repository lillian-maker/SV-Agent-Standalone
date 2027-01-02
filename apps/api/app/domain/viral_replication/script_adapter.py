"""Compile adapted ScriptDraft & CompiledPatternDefinition from confirmed facts only (B7)."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from app.domain.products.entities import FactStatus, ProductFact
from app.domain.scripts.connective_rules import (
    extract_product_name_tokens,
    validate_non_claim_connective,
)
from app.domain.scripts.models import (
    ScriptDraft,
    ScriptPhase,
    ScriptShot,
    ShotExecutionClassHint,
    VoiceoverSegment,
)
from app.domain.scripts.patterns import (
    CompiledPatternDefinition,
    compile_pattern,
    is_v2_pattern_key,
)
from app.domain.scripts.validation import (
    check_shot_voiceover_budget,
    join_voiceover_segments,
    validate_script,
)
from app.domain.video.budget import MAX_SHOTS_BY_TARGET_DURATION

PATTERN_KEY_BY_MECHANISM: dict[str, str] = {
    "narrative-transformation": "before_after",
    "proof-demonstration": "myth_busting",
    "experience-pov": "testimonial",
    "attention-grammar": "listicle",
    "conversion-action": "offer_cta",
    "trend-native": "listicle",
}

V2_PATTERN_KEY_BY_MECHANISM: dict[str, str] = {
    "narrative-transformation": "pov_pain_demo_v2",
    "proof-demonstration": "pov_pain_demo_v2",
    "experience-pov": "discreet_lifestyle_v2",
    "attention-grammar": "benefit_list_v2",
    "conversion-action": "benefit_list_v2",
    "trend-native": "skit_reveal_v2",
}

_V2_SHOT_DEFAULTS: dict[ShotExecutionClassHint, tuple[str, str, str, str]] = {
    ShotExecutionClassHint.T1_PRODUCT_HERO_I2V: (
        "Clean vertical hero frame of the product on a bright countertop",
        "Subtle natural daylight sweeps gently across the product body",
        "Ultra-gentle slow push-in keeping full silhouette inside frame",
        "Full product silhouette and surface detail remain sharp inside frame",
    ),
    ShotExecutionClassHint.T2_HAND_INTERACTION_MID: (
        "Hands-focused kitchen counter medium shot demonstrating everyday use",
        "Hands gently place everyday items beside the product",
        "Slow controlled push-in stopping at medium framing",
        "Hands and product remain naturally visible inside frame margins",
    ),
    ShotExecutionClassHint.T3_WORN_CONCEALED_LIFESTYLE: (
        "Sunlit living room lifestyle shot in modest full-coverage attire",
        "Parent moves comfortably through everyday morning routine",
        "Smooth lateral tracking shot with natural handheld energy",
        "Discreet full-coverage framing with warm natural lighting",
    ),
    ShotExecutionClassHint.T4_PAIN_POINT_BROLL: (
        "Handheld POV vertical shot of a busy everyday countertop scene",
        "Hand enters frame and pauses lightly before introducing the solution",
        "Handheld POV slight tilt down",
        "Opening pain-point context clearly visible in the first second",
    ),
    ShotExecutionClassHint.T5_EMOTIONAL_PAYOFF: (
        "Warm natural-light living room medium shot capturing calm relief",
        "Smiling parent relaxes comfortably in soft morning window light",
        "Gentle handheld drift, waist-up framing",
        "Warm payoff mood with safe natural framing",
    ),
    ShotExecutionClassHint.T6_STATIC_ENDCARD_PACKSHOT: (
        "Clean endcard product packshot with negative space for CTA",
        "Soft ambient daylight hold for endcard legibility",
        "Locked-off static tripod shot",
        "Product and clean CTA space stay legible inside safe margins",
    ),
}


class AdaptationValidationError(ValueError):
    code = "VIRAL_REPLICATION_STATE_INVALID"


def _build_v2_shot_voiceover(
    *,
    confirmed: Sequence[ProductFact],
    shot_index: int,
    duration_seconds: float,
    language: str,
    purpose: str | None,
    product_name: str | None,
    allowed_names: Sequence[str],
) -> tuple[str, list[VoiceoverSegment], list[str], list[UUID]]:
    is_zh = language.lower().startswith("zh")
    if purpose in {"hook", "hook_question"}:
        hook_line = (
            "忙碌的早晨总让人手忙脚乱？"
            if is_zh
            else "Busy mornings feel overwhelming?"
        )
        if not validate_non_claim_connective(
            hook_line,
            path="hook",
            language=language,
            allowed_product_names=allowed_names,
        ):
            ok, _, _ = check_shot_voiceover_budget(
                hook_line, duration_seconds=duration_seconds, language=language
            )
            if ok:
                return (
                    hook_line,
                    [VoiceoverSegment(kind="connective", text=hook_line)],
                    [],
                    [],
                )

    candidates = [
        confirmed[(shot_index + offset) % len(confirmed)]
        for offset in range(len(confirmed))
    ]
    label = f" {product_name.strip()}，" if (is_zh and product_name and product_name.strip()) else (
        f" {product_name.strip()}: " if (product_name and product_name.strip()) else ""
    )
    prefixes = (
        (f"认识一下{label}" if label else "看看这个，", "日常用起来，", "还有，", "")
        if is_zh
        else (f"Meet{label}" if label else "Meet this: ", "Plus, ", "With ", "")
    )
    suffixes = ("。", "") if is_zh else (". Tap below.", ".", "")

    for fact in candidates:
        claim_text = fact.claim.strip()
        for prefix in prefixes:
            if prefix and validate_non_claim_connective(
                prefix,
                path="prefix",
                language=language,
                allowed_product_names=allowed_names,
            ):
                continue
            for suffix in suffixes if purpose in {"payoff_cta", "packshot_cta"} else ("",):
                segs: list[VoiceoverSegment] = []
                if prefix:
                    segs.append(VoiceoverSegment(kind="connective", text=prefix))
                segs.append(
                    VoiceoverSegment(kind="claim", text=claim_text, fact_id=fact.id)
                )
                if suffix:
                    segs.append(VoiceoverSegment(kind="connective", text=suffix))
                joined = join_voiceover_segments(segs)
                ok, _, _ = check_shot_voiceover_budget(
                    joined, duration_seconds=duration_seconds, language=language
                )
                if ok:
                    return joined, segs, [claim_text], [fact.id]

    shortest = min(candidates, key=lambda f: len(f.claim))
    claim_text = shortest.claim.strip()
    return (
        claim_text,
        [VoiceoverSegment(kind="claim", text=claim_text, fact_id=shortest.id)],
        [claim_text],
        [shortest.id],
    )


def build_adapted_script_draft(
    *,
    primary_mechanism: str,
    target_duration_seconds: int,
    language: str,
    snapshot_id: UUID,
    selected_facts: Sequence[ProductFact],
    excluded_facts: Sequence[ProductFact] = (),
    pattern_key: str | None = None,
    use_v2_pattern: bool = False,
    product_name: str | None = None,
) -> tuple[CompiledPatternDefinition, ScriptDraft]:
    """Build a strictly fact-bound ScriptDraft passing validate_script()."""
    if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
        raise AdaptationValidationError("target_duration_seconds must be 15 or 30.")
    confirmed = [
        f for f in selected_facts if f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
    ]
    if not confirmed:
        raise AdaptationValidationError("No confirmed or locked product facts available.")

    use_v2 = use_v2_pattern or (pattern_key is not None and is_v2_pattern_key(pattern_key))
    if pattern_key is not None:
        resolved_pattern_key = pattern_key
    elif use_v2:
        resolved_pattern_key = V2_PATTERN_KEY_BY_MECHANISM.get(
            primary_mechanism, "pov_pain_demo_v2"
        )
    else:
        resolved_pattern_key = PATTERN_KEY_BY_MECHANISM.get(
            primary_mechanism, "before_after"
        )

    compiled = compile_pattern(
        resolved_pattern_key,
        duration_seconds=target_duration_seconds,
        language=language,
    )
    if len(compiled.shots) > MAX_SHOTS_BY_TARGET_DURATION[target_duration_seconds]:
        raise AdaptationValidationError("Compiled pattern shot count exceeds pipeline cap.")

    allowed_names = extract_product_name_tokens(product_name)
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
        if use_v2 or compiled.is_v2_contract:
            shot_class = (
                shot_def.recommended_shot_class
                or ShotExecutionClassHint.T1_PRODUCT_HERO_I2V
            )
            visual, action, camera, acceptance = _V2_SHOT_DEFAULTS[shot_class]
            vo, segs, claims, fact_ids = _build_v2_shot_voiceover(
                confirmed=confirmed,
                shot_index=idx,
                duration_seconds=end_s - start_s,
                language=language,
                purpose=shot_def.purpose,
                product_name=product_name,
                allowed_names=allowed_names,
            )
            shots.append(
                ScriptShot(
                    phase_key=shot_def.phase_key,
                    role=shot_def.role,
                    purpose=shot_def.purpose,
                    recommended_shot_class=shot_class,
                    start_seconds=start_s,
                    end_seconds=end_s,
                    voiceover=vo,
                    voiceover_segments=segs,
                    visual=visual,
                    action=action,
                    camera=camera,
                    caption=claims[0] if claims else vo,
                    acceptance_shot=acceptance,
                    product_claims=claims,
                    supported_fact_ids=fact_ids,
                )
            )
        else:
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
        voiceover_mode="embedded_claim" if compiled.is_v2_contract else "strict_verbatim",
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
        allowed_product_names=allowed_names,
    )
    if not report.acceptable:
        codes = ", ".join(f.rule_id for f in report.findings)
        raise AdaptationValidationError(f"Adapted script failed validation: {codes}")
    return compiled, draft
