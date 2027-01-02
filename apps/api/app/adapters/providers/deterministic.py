from app.domain.scripts.connective_rules import validate_non_claim_connective
from app.domain.scripts.creative_contract import (
    SAFE_ACCEPTANCE_SHOT,
    SAFE_ACTION,
    SAFE_SHOOTING_LIST,
    SAFE_TAG,
    SAFE_TITLE,
    SAFE_VISUAL,
)
from app.domain.scripts.models import (
    ScriptDraft,
    ScriptPhase,
    ScriptShot,
    ShotExecutionClassHint,
    VoiceoverSegment,
)
from app.domain.scripts.validation import (
    check_shot_voiceover_budget,
    join_voiceover_segments,
)
from app.ports.script_provider import ScriptGenerationRequest, SupportedFact

_V2_SHOT_DEFAULTS: dict[ShotExecutionClassHint, tuple[str, str, str, str]] = {
    ShotExecutionClassHint.T1_PRODUCT_HERO_I2V: (
        "Clean vertical hero frame of the product on a bright wood counter",
        "Subtle natural daylight sweeps across the product body",
        "Ultra-gentle slow push-in keeping full silhouette inside frame",
        "Full product silhouette and surface detail remain sharp and undistorted",
    ),
    ShotExecutionClassHint.T2_HAND_INTERACTION_MID: (
        "Waist-up kitchen counter medium shot focusing on hands interacting with the product",
        "Hands gently place or position everyday items beside the product",
        "Slow controlled push-in stopping at medium framing",
        "Hands and product remain naturally proportioned inside frame margins",
    ),
    ShotExecutionClassHint.T3_WORN_CONCEALED_LIFESTYLE: (
        "Bright sunlit home living room lifestyle shot in modest full-coverage attire",
        "Parent moves comfortably through everyday morning routine",
        "Smooth lateral tracking shot with natural handheld energy",
        "Discreet full-coverage framing with natural lighting and motion",
    ),
    ShotExecutionClassHint.T4_PAIN_POINT_BROLL: (
        "Handheld POV vertical shot of a busy everyday countertop scene",
        "Hand enters frame and pauses lightly before switching to the solution",
        "Handheld POV slight tilt down",
        "Clear opening problem context visible in the first second",
    ),
    ShotExecutionClassHint.T5_EMOTIONAL_PAYOFF: (
        "Warm natural-light living room medium shot capturing calm everyday relief",
        "Smiling parent relaxes comfortably in soft morning window light",
        "Gentle handheld drift, waist-up framing",
        "Warm authentic payoff mood with clean framing",
    ),
    ShotExecutionClassHint.T6_STATIC_ENDCARD_PACKSHOT: (
        "Clean endcard product packshot composition with generous CTA negative space",
        "Subtle soft ambient light hold for endcard clarity",
        "Locked-off static tripod shot",
        "Product and clean CTA space stay fully legible inside safe margins",
    ),
}


def _pick_v2_segments(
    *,
    facts: list[SupportedFact],
    shot_index: int,
    duration_seconds: float,
    language: str,
    purpose: str | None,
) -> tuple[str, list[VoiceoverSegment], list[str], list]:
    is_zh = language.lower().startswith("zh")
    if purpose in {"hook", "hook_question"}:
        hook_text = (
            "忙碌的早晨总让人手忙脚乱？"
            if is_zh
            else "Tired of the daily routine?"
        )
        if not validate_non_claim_connective(
            hook_text, path="hook", language=language
        ):
            ok, _, _ = check_shot_voiceover_budget(
                hook_text, duration_seconds=duration_seconds, language=language
            )
            if ok:
                return (
                    hook_text,
                    [VoiceoverSegment(kind="connective", text=hook_text)],
                    [],
                    [],
                )

    candidates = [
        facts[(shot_index + offset) % len(facts)]
        for offset in range(len(facts))
    ]
    prefixes = (
        ("看看这个，", "日常用起来，", "还有，", "")
        if is_zh
        else ("Meet this: ", "Plus, ", "With ", "")
    )
    suffixes = (
        ("。", "！", "")
        if is_zh
        else (". Tap below.", ".", "")
    )
    for fact in candidates:
        claim_text = fact.claim.strip()
        for prefix in prefixes:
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

    fallback = min(candidates, key=lambda f: len(f.claim))
    claim_text = fallback.claim.strip()
    return (
        claim_text,
        [VoiceoverSegment(kind="claim", text=claim_text, fact_id=fallback.id)],
        [claim_text],
        [fallback.id],
    )


class DeterministicScriptProvider:
    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        pattern = request.pattern_definition
        if not pattern.shots:
            raise ValueError(f"unknown creative pattern: {pattern.key}")

        is_v2 = pattern.is_v2_contract or pattern.voiceover_mode == "embedded_claim"
        duration = request.target_duration_seconds
        phases: list[ScriptPhase] = []
        shots: list[ScriptShot] = []
        total_weight = sum(shot.budget_weight for shot in pattern.shots)
        timed_shots: list[tuple[float, float]] = []
        elapsed = 0.0
        for index, shot_definition in enumerate(pattern.shots):
            start = elapsed
            end = (
                float(duration)
                if index == len(pattern.shots) - 1
                else elapsed + duration * shot_definition.budget_weight / total_weight
            )
            elapsed = end
            timed_shots.append((start, end))
            if is_v2:
                shot_class = (
                    shot_definition.recommended_shot_class
                    or ShotExecutionClassHint.T1_PRODUCT_HERO_I2V
                )
                visual, action, camera, acceptance = _V2_SHOT_DEFAULTS[shot_class]
                vo, segs, claims, fact_ids = _pick_v2_segments(
                    facts=list(request.facts),
                    shot_index=index,
                    duration_seconds=end - start,
                    language=request.language,
                    purpose=shot_definition.purpose,
                )
                shots.append(
                    ScriptShot(
                        start_seconds=start,
                        end_seconds=end,
                        phase_key=shot_definition.phase_key,
                        role=shot_definition.role,
                        purpose=shot_definition.purpose,
                        recommended_shot_class=shot_class,
                        voiceover=vo,
                        voiceover_segments=segs,
                        visual=visual,
                        action=action,
                        camera=camera,
                        caption=claims[0] if claims else vo,
                        acceptance_shot=acceptance,
                        supported_fact_ids=fact_ids,
                        product_claims=claims,
                    )
                )
            else:
                fact = request.facts[index % len(request.facts)]
                shots.append(
                    ScriptShot(
                        start_seconds=start,
                        end_seconds=end,
                        phase_key=shot_definition.phase_key,
                        role=shot_definition.role,
                        voiceover=fact.claim,
                        visual=SAFE_VISUAL,
                        action=SAFE_ACTION,
                        caption=fact.claim,
                        acceptance_shot=SAFE_ACCEPTANCE_SHOT,
                        supported_fact_ids=[fact.id],
                        product_claims=[fact.claim],
                    )
                )

        for phase_definition in pattern.phases:
            phase_windows = [
                window
                for shot_definition, window in zip(pattern.shots, timed_shots)
                if shot_definition.phase_key == phase_definition.key
            ]
            if not phase_windows:
                raise ValueError(
                    f"pattern phase has no shots: {phase_definition.key}"
                )
            phases.append(
                ScriptPhase(
                    key=phase_definition.key,
                    purpose=phase_definition.purpose,
                    start_seconds=phase_windows[0][0],
                    end_seconds=phase_windows[-1][1],
                )
            )

        copy = pattern.server_owned_copy
        return ScriptDraft(
            target_duration_seconds=duration,
            language=request.language,
            audience=request.audience,
            snapshot_id=request.snapshot_id,
            voiceover_mode="embedded_claim" if is_v2 else "strict_verbatim",
            phases=phases,
            shots=shots,
            titles=[copy.title if is_v2 else SAFE_TITLE],
            tags=[pattern.key, copy.tag_suffix if is_v2 else SAFE_TAG],
            shooting_list=list(copy.shooting_list if is_v2 else SAFE_SHOOTING_LIST),
        )
