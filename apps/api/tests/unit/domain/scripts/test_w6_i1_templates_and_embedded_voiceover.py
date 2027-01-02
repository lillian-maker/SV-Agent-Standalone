"""W6-I1 red-first tests: v2 ad templates, bilingual embedded-claim gate, and voiceover budget.

Uses synthetic text-only Momcozy KleanPal Pro & M5 Smart metadata fixtures.
NO official images, videos, or external network calls.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.adapters.providers.deterministic import DeterministicScriptProvider
from app.adapters.providers.openai_compatible import OpenAICompatibleScriptProvider
from app.application import video_project_executor as vpe_mod
from app.application.video_project_executor import VideoProjectStepExecutor
from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.scripts.connective_rules import (
    EN_CONNECTIVE_RULES,
    ZH_CONNECTIVE_RULES,
    extract_product_name_tokens,
    validate_non_claim_connective,
)
from app.domain.scripts.creative_contract import enforce_creative_contract
from app.domain.scripts.models import (
    ScriptDraft,
    ScriptPhase,
    ScriptShot,
    ShotExecutionClassHint,
    VoiceoverSegment,
)
from app.domain.scripts.patterns import (
    CREATIVE_PATTERNS,
    V2_CREATIVE_PATTERNS,
    compile_pattern,
)
from app.domain.scripts.validation import (
    VOICEOVER_BREATH_MARGIN_SECONDS,
    estimate_spoken_duration_seconds,
    shot_voiceover_max_units,
    validate_script,
)
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    validate_script_step_output,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import (
    VoiceoverTooLongError,
    estimate_voiceover_duration_seconds,
    validate_shot_voiceover_duration,
)
from app.domain.viral_replication.script_adapter import (
    V2_PATTERN_KEY_BY_MECHANISM,
    build_adapted_script_draft,
)
from app.ports.script_provider import ScriptGenerationRequest, SupportedFact
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult

V2_KEYS = (
    "pov_pain_demo_v2",
    "discreet_lifestyle_v2",
    "skit_reveal_v2",
    "benefit_list_v2",
)


def _make_fact(
    snapshot_id: UUID,
    claim: str,
    *,
    claim_type: str = "feature",
    status: FactStatus = FactStatus.CONFIRMED,
) -> ProductFact:
    fact = ProductFact.create(
        snapshot_id=snapshot_id,
        claim_type=claim_type,
        claim=claim,
        value={"text": claim},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt=claim,
        confidence=Decimal(1),
    )
    return fact.transition_to(status) if status is not FactStatus.PROPOSED else fact


def _kleanpal_bundle(
    *, locale: str = "en-US"
) -> tuple[FactSnapshotBundle, dict[str, ProductFact], dict[str, ProductFact]]:
    product_id = uuid4()
    if locale.startswith("zh"):
        snapshot = ProductSnapshot.create(
            source_id=product_id,
            title="Momcozy KleanPal Pro 奶瓶清洗机",
            description="合成文字测试夹具（不含官网图片）",
            category_path=("母婴", "奶瓶清洗机"),
            images=(),
            price_amount=Decimal("299.99"),
            price_currency="USD",
        )
        confirmed = {
            "cycle": _make_fact(snapshot.id, "一次全自动完成清洗、消毒、烘干和存放"),
            "rapid": _make_fact(snapshot.id, "19分钟快洗"),
            "steam": _make_fact(snapshot.id, "212°F蒸汽消毒"),
            "storage": _make_fact(snapshot.id, "72小时洁净存放"),
        }
        proposed = _make_fact(snapshot.id, "支持9种清洗模式组合", status=FactStatus.PROPOSED)
    else:
        snapshot = ProductSnapshot.create(
            source_id=product_id,
            title="Momcozy KleanPal Pro",
            description="Synthetic text-only fixture for Momcozy KleanPal Pro (no images).",
            category_path=("Baby", "Bottle Washer"),
            images=(),
            price_amount=Decimal("299.99"),
            price_currency="USD",
        )
        confirmed = {
            "cycle": _make_fact(
                snapshot.id,
                "wash, sterilize, dry, and store up to 4 bottles in one fully automatic cycle",
            ),
            "rapid": _make_fact(snapshot.id, "Rapid Wash in as little as 19 minutes"),
            "steam": _make_fact(snapshot.id, "212°F steam sterilization"),
            "storage": _make_fact(snapshot.id, "up to 72 hours of hygienic storage"),
        }
        proposed = _make_fact(snapshot.id, "9 mode combinations", status=FactStatus.PROPOSED)

    excluded = {
        "families": _make_fact(snapshot.id, "600,000 families"),
        "water": _make_fact(snapshot.id, "86.7% less water"),
        "global_no1": _make_fact(snapshot.id, "Global No.1"),
        "sales_no1": _make_fact(snapshot.id, "SALES NO.1"),
    }
    selected = {fact.id: fact for fact in confirmed.values()}
    excluded_map = {fact.id: fact for fact in excluded.values()}
    all_facts = {**selected, **excluded_map, proposed.id: proposed}
    bundle = FactSnapshotBundle(
        product_id=product_id,
        snapshot=snapshot,
        selected_facts=selected,
        excluded_facts=excluded_map,
        all_snapshot_facts=all_facts,
        locale=locale,
        source_locale=locale,
        market_code="CN" if locale.startswith("zh") else "US",
    )
    return bundle, confirmed, {**excluded, "proposed": proposed}


def _m5_bundle(
    *, locale: str = "en-US"
) -> tuple[FactSnapshotBundle, dict[str, ProductFact], dict[str, ProductFact]]:
    product_id = uuid4()
    if locale.startswith("zh"):
        snapshot = ProductSnapshot.create(
            source_id=product_id,
            title="Momcozy M5 Smart 穿戴式吸奶器",
            description="合成文字测试夹具（不含官网图片）",
            category_path=("母婴", "吸奶器"),
            images=(),
            price_amount=Decimal("179.99"),
            price_currency="USD",
        )
        confirmed = {
            "hands_free": _make_fact(snapshot.id, "无管免手持吸奶"),
            "parts": _make_fact(snapshot.id, "4个部件易清洗"),
            "auto_stop": _make_fact(snapshot.id, "30分钟自动停止"),
        }
    else:
        snapshot = ProductSnapshot.create(
            source_id=product_id,
            title="Momcozy M5 Smart",
            description="Synthetic text-only fixture for Momcozy M5 Smart (no images).",
            category_path=("Baby", "Breast Pump"),
            images=(),
            price_amount=Decimal("179.99"),
            price_currency="USD",
        )
        confirmed = {
            "hands_free": _make_fact(snapshot.id, "cord-free, hands-free pumping"),
            "parts": _make_fact(snapshot.id, "Only 4 parts to clean"),
            "auto_stop": _make_fact(snapshot.id, "30-minute auto stop"),
        }
    excluded = {
        "efficiency": _make_fact(snapshot.id, "28.2% based on internal user feedback"),
        "global_no1": _make_fact(snapshot.id, "Global No.1"),
        "sales_no1": _make_fact(snapshot.id, "SALES NO.1"),
    }
    selected = {fact.id: fact for fact in confirmed.values()}
    excluded_map = {fact.id: fact for fact in excluded.values()}
    all_facts = {**selected, **excluded_map}
    bundle = FactSnapshotBundle(
        product_id=product_id,
        snapshot=snapshot,
        selected_facts=selected,
        excluded_facts=excluded_map,
        all_snapshot_facts=all_facts,
        locale=locale,
        source_locale=locale,
        market_code="CN" if locale.startswith("zh") else "US",
    )
    return bundle, confirmed, excluded


# ---------------------------------------------------------------------------
# 1. 4 v2 templates & creative contract non-override
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pattern_key", V2_KEYS)
@pytest.mark.parametrize(
    ("duration", "expected_weights"),
    [
        (15, (3, 4, 4, 4)),
        (30, (3, 5, 6, 6, 5, 5)),
    ],
)
@pytest.mark.parametrize("language", ["en-US", "zh-CN"])
def test_v2_templates_compile_durations_languages_and_metadata(
    pattern_key: str,
    duration: int,
    expected_weights: tuple[int, ...],
    language: str,
) -> None:
    assert len(V2_CREATIVE_PATTERNS) == 4
    assert len(CREATIVE_PATTERNS) == 7  # legacy v1 registry untouched
    compiled = compile_pattern(pattern_key, duration_seconds=duration, language=language)

    assert compiled.is_v2_contract is True
    assert compiled.voiceover_mode == "embedded_claim"
    assert compiled.preserve_shot_visuals is True
    assert compiled.language == language
    assert compiled.duration_seconds == duration
    assert tuple(shot.budget_weight for shot in compiled.shots) == expected_weights
    assert sum(shot.budget_weight for shot in compiled.shots) == duration
    for shot in compiled.shots:
        assert shot.purpose and shot.purpose.strip()
        assert isinstance(shot.recommended_shot_class, ShotExecutionClassHint)
    if language == "zh-CN":
        assert compiled.speaking_rate.unit == "han_characters_per_second"
        assert compiled.speaking_rate.max == 4.0
    else:
        assert compiled.speaking_rate.unit == "words_per_second"
        assert compiled.speaking_rate.max == 2.5


def test_v2_creative_contract_preserves_visual_action_camera_while_v1_stays_locked() -> None:
    bundle, confirmed, _ = _kleanpal_bundle(locale="en-US")
    v2_pattern = compile_pattern("pov_pain_demo_v2", duration_seconds=15, language="en-US")
    raw_shots = [
        ScriptShot(
            start_seconds=0,
            end_seconds=3,
            phase_key="hook",
            role="problem",
            voiceover="Tired of scrubbing bottles every night?",
            voiceover_segments=[
                VoiceoverSegment(kind="connective", text="Tired of scrubbing bottles every night?")
            ],
            visual="Handheld POV into sink piled with baby bottles",
            action="Parent hand enters holding brush and pauses",
            camera="Handheld POV slight tilt down",
            caption="Tired of scrubbing bottles every night?",
            acceptance_shot="Sink clutter and hand are clearly visible",
            supported_fact_ids=[],
            product_claims=[],
        ),
        ScriptShot(
            start_seconds=3,
            end_seconds=7,
            phase_key="solution",
            role="demo",
            voiceover="KleanPal Pro brings 212°F steam sterilization home.",
            voiceover_segments=[
                VoiceoverSegment(kind="connective", text="KleanPal Pro brings "),
                VoiceoverSegment(
                    kind="claim",
                    text=confirmed["steam"].claim,
                    fact_id=confirmed["steam"].id,
                ),
                VoiceoverSegment(kind="connective", text=" home."),
            ],
            visual="Hands place clean bottles beside glossy white washer on wood counter",
            action="Hands close clear domed lid softly by sage-green knob",
            camera="Slow controlled push-in stopping at medium shot",
            caption=confirmed["steam"].claim,
            acceptance_shot="Full appliance visible inside frame margins",
            supported_fact_ids=[confirmed["steam"].id],
            product_claims=[confirmed["steam"].claim],
        ),
        ScriptShot(
            start_seconds=7,
            end_seconds=11,
            phase_key="solution",
            role="hero",
            voiceover="Plus, Rapid Wash in as little as 19 minutes",
            voiceover_segments=[
                VoiceoverSegment(kind="connective", text="Plus, "),
                VoiceoverSegment(
                    kind="claim",
                    text=confirmed["rapid"].claim,
                    fact_id=confirmed["rapid"].id,
                ),
            ],
            visual="First-frame product hero shot with soft morning light sweep",
            action="Faint soft steam drifts lightly inside upper dome",
            camera="Ultra-gentle 5% slow push-in",
            caption=confirmed["rapid"].claim,
            acceptance_shot="Lid knob, bezel and tank remain undistorted",
            supported_fact_ids=[confirmed["rapid"].id],
            product_claims=[confirmed["rapid"].claim],
        ),
        ScriptShot(
            start_seconds=11,
            end_seconds=15,
            phase_key="cta",
            role="cta",
            voiceover="up to 72 hours of hygienic storage. Tap below.",
            voiceover_segments=[
                VoiceoverSegment(
                    kind="claim",
                    text=confirmed["storage"].claim,
                    fact_id=confirmed["storage"].id,
                ),
                VoiceoverSegment(kind="connective", text=". Tap below."),
            ],
            visual="Warm living-room medium shot of mother cradling dressed baby",
            action="Mother relaxes on sofa with gentle smile",
            camera="Gentle handheld drift, waist-up framing",
            caption=confirmed["storage"].claim,
            acceptance_shot="Warm payoff mood and safe baby framing",
            supported_fact_ids=[confirmed["storage"].id],
            product_claims=[confirmed["storage"].claim],
        ),
    ]
    phases = [
        ScriptPhase(key="hook", purpose="Hook", start_seconds=0, end_seconds=3),
        ScriptPhase(key="solution", purpose="Solution", start_seconds=3, end_seconds=11),
        ScriptPhase(key="cta", purpose="Cta", start_seconds=11, end_seconds=15),
    ]
    draft = ScriptDraft(
        target_duration_seconds=15,
        language="en-US",
        audience="general",
        snapshot_id=bundle.snapshot.id,
        voiceover_mode="embedded_claim",
        phases=phases,
        shots=raw_shots,
        titles=["tampered title"],
        tags=["tampered-tag"],
        shooting_list=["tampered-prop"],
    )

    enforced = enforce_creative_contract(draft, pattern=v2_pattern)
    assert enforced.voiceover_mode == "embedded_claim"
    # Visuals, actions, cameras are preserved — NOT overwritten with "Show the product clearly..."
    for orig, out in zip(raw_shots, enforced.shots, strict=True):
        assert out.visual == orig.visual
        assert "Show the product clearly" not in out.visual
        assert out.action == orig.action
        assert out.camera == orig.camera
        assert out.purpose is not None
        assert isinstance(out.recommended_shot_class, ShotExecutionClassHint)
    # Server-owned metadata still locked
    assert enforced.titles == [v2_pattern.server_owned_copy.title]
    assert enforced.tags == [v2_pattern.key, v2_pattern.server_owned_copy.tag_suffix]
    assert enforced.shooting_list == list(v2_pattern.server_owned_copy.shooting_list)

    report = validate_script(
        enforced,
        bundle.selected_facts,
        excluded_facts=bundle.excluded_facts,
        pattern_definition=v2_pattern,
    )
    assert report.acceptable is True, report.findings

    # Legacy v1 still overwrites visual/action and defaults to strict_verbatim
    v1_pattern = compile_pattern("problem_solution", duration_seconds=15, language="en")
    assert v1_pattern.voiceover_mode == "strict_verbatim"
    assert v1_pattern.is_v2_contract is False
    v1_enforced = enforce_creative_contract(draft, pattern=v1_pattern)
    assert v1_enforced.shots[0].visual.startswith("Show the product clearly")


# ---------------------------------------------------------------------------
# 2. Bilingual embedded-claim 4-layer gate (L1–L4)
# ---------------------------------------------------------------------------


def test_connective_word_lists_exist_and_are_separate() -> None:
    assert len(EN_CONNECTIVE_RULES) >= 2
    assert len(ZH_CONNECTIVE_RULES) >= 2
    tokens = extract_product_name_tokens("Momcozy M5 Smart")
    assert "M5" in tokens
    assert "Momcozy M5 Smart" in tokens


def test_embedded_claim_allows_momcozy_en_and_zh_samples_across_all_stages() -> None:
    # EN KleanPal Pro long claim in 8s shot (14-word claim + 10-word connective = 24 words? Wait: use 12s shot so within 2.5*(12-0.25)=29 words)
    kp_en, kp_en_conf, kp_en_excl = _kleanpal_bundle(locale="en-US")
    kp_en_cycle = kp_en_conf["cycle"]
    kp_en_connective = "Tired of scrubbing tiny bottle parts? Meet KleanPal Pro — "
    kp_en_vo = kp_en_connective + kp_en_cycle.claim
    kp_en_segs = [
        {"kind": "connective", "text": kp_en_connective},
        {"kind": "claim", "text": kp_en_cycle.claim, "fact_id": str(kp_en_cycle.id)},
    ]

    script_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": kp_en_vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 12.0,
                    "visual": "Kitchen counter washer demo",
                    "voiceover": kp_en_vo,
                    "voiceover_segments": kp_en_segs,
                    "product_claims": [kp_en_cycle.claim],
                    "supported_fact_ids": [str(kp_en_cycle.id)],
                }
            ],
            "summary": "Natural intro with verbatim claim",
            "items": [],
            "notes": "",
        },
        bundle=kp_en,
    )
    assert script_res.passed is True, script_res.findings

    sb_res = validate_script_step_output(
        step_key=StepKey.STORYBOARDS,
        voiceover_mode="embedded_claim",
        data={
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 12.0,
                    "visual": "Kitchen counter washer demo",
                    "action": "Hands place bottles beside unit",
                    "camera": "Slow push-in",
                    "on_screen_text": kp_en_cycle.claim,
                    "voiceover": kp_en_vo,
                    "voiceover_segments": kp_en_segs,
                    "product_claims": [kp_en_cycle.claim],
                    "supported_fact_ids": [str(kp_en_cycle.id)],
                }
            ],
            "notes": "",
        },
        bundle=kp_en,
        upstream_shots=[{"voiceover": kp_en_vo}],
    )
    assert sb_res.passed is True, sb_res.findings

    tts_res = validate_voiceover_for_tts(
        voiceover_text=kp_en_vo,
        upstream_claims=[{"fact_id": str(kp_en_cycle.id), "claim_text": kp_en_cycle.claim}],
        bundle=kp_en,
        voiceover_mode="embedded_claim",
        voiceover_segments=kp_en_segs,
    )
    assert tts_res.passed is True, tts_res.findings

    sub_res = validate_subtitle_cues(
        cues=[(0.0, 12.0, kp_en_vo)],
        has_cta_cue=False,
        bundle=kp_en,
        voiceover_mode="embedded_claim",
        cue_segments=[kp_en_segs],
    )
    assert sub_res.passed is True, sub_res.findings

    # EN M5 Smart sample (contains model token "M5" inside product name)
    m5_en, m5_en_conf, _ = _m5_bundle(locale="en-US")
    m5_claim = m5_en_conf["hands_free"]
    m5_vo = f"Meet M5 Smart: {m5_claim.claim} anywhere."
    m5_segs = [
        {"kind": "connective", "text": "Meet M5 Smart: "},
        {"kind": "claim", "text": m5_claim.claim, "fact_id": str(m5_claim.id)},
        {"kind": "connective", "text": " anywhere."},
    ]
    m5_res = validate_voiceover_for_tts(
        voiceover_text=m5_vo,
        upstream_claims=[{"fact_id": str(m5_claim.id), "claim_text": m5_claim.claim}],
        bundle=m5_en,
        voiceover_mode="embedded_claim",
        voiceover_segments=m5_segs,
    )
    assert m5_res.passed is True, m5_res.findings

    # ZH KleanPal Pro sample
    kp_zh, kp_zh_conf, _ = _kleanpal_bundle(locale="zh-CN")
    kp_zh_claim = kp_zh_conf["cycle"]
    kp_zh_conn = "还在每天手洗奶瓶配件吗？认识一下 KleanPal Pro，"
    kp_zh_vo = kp_zh_conn + kp_zh_claim.claim
    kp_zh_segs = [
        {"kind": "connective", "text": kp_zh_conn},
        {"kind": "claim", "text": kp_zh_claim.claim, "fact_id": str(kp_zh_claim.id)},
    ]
    zh_script = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": kp_zh_vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 10.0,
                    "visual": "明亮厨房台面手持近景",
                    "voiceover": kp_zh_vo,
                    "voiceover_segments": kp_zh_segs,
                    "product_claims": [kp_zh_claim.claim],
                    "supported_fact_ids": [str(kp_zh_claim.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=kp_zh,
    )
    assert zh_script.passed is True, zh_script.findings
    assert validate_voiceover_for_tts(
        voiceover_text=kp_zh_vo,
        upstream_claims=[{"fact_id": str(kp_zh_claim.id), "claim_text": kp_zh_claim.claim}],
        bundle=kp_zh,
        voiceover_mode="embedded_claim",
        voiceover_segments=kp_zh_segs,
    ).passed is True
    assert validate_subtitle_cues(
        cues=[(0.0, 10.0, kp_zh_vo)],
        has_cta_cue=False,
        bundle=kp_zh,
        voiceover_mode="embedded_claim",
        cue_segments=[kp_zh_segs],
    ).passed is True

    # Ensure excluded facts aren't mistakenly allowed
    assert kp_en_excl["families"].id in kp_en.excluded_facts


@pytest.mark.parametrize(
    ("bad_connective", "expected_rule"),
    [
        ("saves you 2 hours every night ", "CONNECTIVE_NUMERIC_FORBIDDEN"),
        ("antibacterial ", "CONNECTIVE_CLAIM_FORBIDDEN"),
        ("#1 ", "CONNECTIVE_CLAIM_FORBIDDEN"),
        ("better than hand washing ", "CONNECTIVE_CLAIM_FORBIDDEN"),
        ("吊打手洗，", "CONNECTIVE_CLAIM_FORBIDDEN"),
        ("省下两小时，", "CONNECTIVE_NUMERIC_FORBIDDEN"),
    ],
)
def test_l2_connective_rules_block_numbers_claims_and_comparatives_across_stages(
    bad_connective: str,
    expected_rule: str,
) -> None:
    is_zh = any("\u3400" <= ch <= "\u9fff" for ch in bad_connective)
    bundle, confirmed, _ = _kleanpal_bundle(locale="zh-CN" if is_zh else "en-US")
    claim = confirmed["rapid"]
    vo = bad_connective + claim.claim
    segs = [
        {"kind": "connective", "text": bad_connective},
        {"kind": "claim", "text": claim.claim, "fact_id": str(claim.id)},
    ]

    direct = validate_non_claim_connective(
        bad_connective,
        path="shots[0].voiceover_segments[0].text",
        language=bundle.locale,
        market_code=bundle.market_code,
    )
    direct_rules = {f.rule_id for f in direct}
    assert expected_rule in direct_rules or (
        bad_connective.strip() == "#1" and "CONNECTIVE_NUMERIC_FORBIDDEN" in direct_rules
    ), direct

    # All 3 fact_gate stages must block the exact same connective violation
    script_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 10.0,
                    "visual": "Kitchen counter",
                    "voiceover": vo,
                    "voiceover_segments": segs,
                    "product_claims": [claim.claim],
                    "supported_fact_ids": [str(claim.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert script_res.passed is False
    assert any(f.rule_id.startswith("CONNECTIVE_") for f in script_res.findings), script_res.findings

    tts_res = validate_voiceover_for_tts(
        voiceover_text=vo,
        upstream_claims=[{"fact_id": str(claim.id), "claim_text": claim.claim}],
        bundle=bundle,
        voiceover_mode="embedded_claim",
        voiceover_segments=segs,
    )
    assert tts_res.passed is False
    assert any(f.rule_id.startswith("CONNECTIVE_") for f in tts_res.findings), tts_res.findings

    sub_res = validate_subtitle_cues(
        cues=[(0.0, 10.0, vo)],
        has_cta_cue=False,
        bundle=bundle,
        voiceover_mode="embedded_claim",
        cue_segments=[segs],
    )
    assert sub_res.passed is False
    assert any(f.rule_id.startswith("CONNECTIVE_") for f in sub_res.findings), sub_res.findings


@pytest.mark.parametrize(
    "excluded_phrase",
    [
        "600,000 families",
        "28.2% based on internal user feedback",
        "86.7% less water",
        "Global No.1",
        "SALES NO.1",
    ],
)
def test_l3_excluded_momcozy_claims_hard_blocked_in_all_fields_and_stages(
    excluded_phrase: str,
) -> None:
    if "28.2%" in excluded_phrase:
        bundle, confirmed, _ = _m5_bundle(locale="en-US")
        claim = confirmed["hands_free"]
    else:
        bundle, confirmed, _ = _kleanpal_bundle(locale="en-US")
        claim = confirmed["steam"]

    bad_vo = f"Trusted by {excluded_phrase} — {claim.claim}"
    bad_segs = [
        {"kind": "connective", "text": f"Trusted by {excluded_phrase} — "},
        {"kind": "claim", "text": claim.claim, "fact_id": str(claim.id)},
    ]

    # Script stage (consumer connective + internal notes)
    res_conn = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": bad_vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 12.0,
                    "visual": "Kitchen shot",
                    "voiceover": bad_vo,
                    "voiceover_segments": bad_segs,
                    "product_claims": [claim.claim],
                    "supported_fact_ids": [str(claim.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert res_conn.passed is False
    assert any(f.rule_id == "FACT_EXCLUDED" for f in res_conn.findings), res_conn.findings

    res_note = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": claim.claim,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 6.0,
                    "visual": "Kitchen shot",
                    "voiceover": claim.claim,
                    "voiceover_segments": [
                        {"kind": "claim", "text": claim.claim, "fact_id": str(claim.id)}
                    ],
                    "product_claims": [claim.claim],
                    "supported_fact_ids": [str(claim.id)],
                }
            ],
            "summary": f"note mentions {excluded_phrase}",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert res_note.passed is False
    assert any(f.rule_id == "FACT_EXCLUDED" for f in res_note.findings)

    # TTS & subtitle stages
    tts_res = validate_voiceover_for_tts(
        voiceover_text=bad_vo,
        upstream_claims=[{"fact_id": str(claim.id), "claim_text": claim.claim}],
        bundle=bundle,
        voiceover_mode="embedded_claim",
        voiceover_segments=bad_segs,
    )
    assert tts_res.passed is False
    assert any(f.rule_id == "FACT_EXCLUDED" for f in tts_res.findings)

    sub_res = validate_subtitle_cues(
        cues=[(0.0, 12.0, bad_vo)],
        has_cta_cue=False,
        bundle=bundle,
        voiceover_mode="embedded_claim",
        cue_segments=[bad_segs],
    )
    assert sub_res.passed is False
    assert any(f.rule_id == "FACT_EXCLUDED" for f in sub_res.findings)


def test_l1_blocks_tampered_concat_paraphrased_claim_and_unconfirmed_fact_id() -> None:
    bundle, confirmed, extras = _kleanpal_bundle(locale="en-US")
    steam = confirmed["steam"]
    proposed = extras["proposed"]

    # 1) Concat mismatch
    mismatch = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": "Tampered sentence completely different",
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 6.0,
                    "visual": "Kitchen",
                    "voiceover": "Tampered sentence completely different",
                    "voiceover_segments": [
                        {"kind": "connective", "text": "Meet it: "},
                        {"kind": "claim", "text": steam.claim, "fact_id": str(steam.id)},
                    ],
                    "product_claims": [steam.claim],
                    "supported_fact_ids": [str(steam.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert mismatch.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in mismatch.findings)

    # 2) Paraphrased claim segment
    para_vo = "Meet KleanPal Pro — hot steam cleaning"
    para = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": para_vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 6.0,
                    "visual": "Kitchen",
                    "voiceover": para_vo,
                    "voiceover_segments": [
                        {"kind": "connective", "text": "Meet KleanPal Pro — "},
                        {"kind": "claim", "text": "hot steam cleaning", "fact_id": str(steam.id)},
                    ],
                    "product_claims": [steam.claim],
                    "supported_fact_ids": [str(steam.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert para.passed is False
    assert any(f.rule_id == "FACT_CLAIM_MISMATCH" for f in para.findings)

    # 3) Unconfirmed fact_id in claim segment
    unconf_vo = f"Meet KleanPal Pro — {proposed.claim}"
    unconf = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": unconf_vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 6.0,
                    "visual": "Kitchen",
                    "voiceover": unconf_vo,
                    "voiceover_segments": [
                        {"kind": "connective", "text": "Meet KleanPal Pro — "},
                        {"kind": "claim", "text": proposed.claim, "fact_id": str(proposed.id)},
                    ],
                    "product_claims": [proposed.claim],
                    "supported_fact_ids": [str(proposed.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert unconf.passed is False
    assert any(f.rule_id == "FACT_UNCONFIRMED" for f in unconf.findings)


def test_l3_w5_fix8_prohibited_warn_only_on_internal_notes_preserved() -> None:
    bundle, confirmed, _ = _kleanpal_bundle(locale="zh-CN")
    rapid = confirmed["rapid"]
    vo = f"忙完回家，{rapid.claim}"
    ok = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": vo,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 6.0,
                    "visual": "厨房台面近景",
                    "voiceover": vo,
                    "voiceover_segments": [
                        {"kind": "connective", "text": "忙完回家，"},
                        {"kind": "claim", "text": rapid.claim, "fact_id": str(rapid.id)},
                    ],
                    "product_claims": [rapid.claim],
                    "supported_fact_ids": [str(rapid.id)],
                }
            ],
            "summary": "保证构图简洁清晰",
            "items": ["画面留白保证文字可读"],
            "notes": "保证光线柔和",
        },
        bundle=bundle,
    )
    assert ok.passed is True, ok.findings
    assert {w.path for w in ok.warnings} >= {"summary", "items[0]", "notes"}


# ---------------------------------------------------------------------------
# 3. Speaking-rate hard budget (VOICEOVER_OVER_BUDGET & shots.py tightening)
# ---------------------------------------------------------------------------


def test_speaking_rate_budget_formula_and_19_words_in_4s_blocked() -> None:
    assert VOICEOVER_BREATH_MARGIN_SECONDS == 0.25
    assert shot_voiceover_max_units(3, "en-US") == 6
    assert shot_voiceover_max_units(4, "en-US") == 9
    assert shot_voiceover_max_units(5, "en-US") == 11
    assert shot_voiceover_max_units(6, "en-US") == 14
    assert shot_voiceover_max_units(3, "zh-CN") == 11
    assert shot_voiceover_max_units(4, "zh-CN") == 15
    assert shot_voiceover_max_units(5, "zh-CN") == 19
    assert shot_voiceover_max_units(6, "zh-CN") == 23

    # Exact boundary checks on domain/video/shots.py::validate_shot_voiceover_duration (strict_budget=True)
    assert (
        validate_shot_voiceover_duration(
            "one two three four five six",
            duration_seconds=3,
            language="en-US",
            strict_budget=True,
        )
        > 0
    )
    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(
            "one two three four five six seven",
            duration_seconds=3,
            language="en-US",
            strict_budget=True,
        )

    assert (
        validate_shot_voiceover_duration(
            "一二三四五六七八九十甲",
            duration_seconds=3,
            language="zh-CN",
            strict_budget=True,
        )
        > 0
    )
    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(
            "一二三四五六七八九十甲乙",
            duration_seconds=3,
            language="zh-CN",
            strict_budget=True,
        )

    # Mandatory red-first case: 19 words in a 4s shot -> VOICEOVER_OVER_BUDGET
    nineteen_clean = (
        "tired of scrubbing bottles every single night when you could relax "
        "on the sofa with your smiling baby right"
    )
    assert len(nineteen_clean.split()) == 19

    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(
            nineteen_clean,
            duration_seconds=4,
            language="en-US",
            strict_budget=True,
        )

    bundle, confirmed, _ = _kleanpal_bundle(locale="en-US")
    steam = confirmed["steam"]
    res_script = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": nineteen_clean,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Kitchen",
                    "voiceover": nineteen_clean,
                    "voiceover_segments": [{"kind": "connective", "text": nineteen_clean}],
                    "product_claims": [],
                    "supported_fact_ids": [],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert res_script.passed is False
    assert any(
        f.rule_id == "VOICEOVER_OVER_BUDGET" and f.path == "shots[0].voiceover"
        for f in res_script.findings
    ), res_script.findings

    res_sb = validate_script_step_output(
        step_key=StepKey.STORYBOARDS,
        voiceover_mode="embedded_claim",
        data={
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 4.0,
                    "visual": "Kitchen",
                    "action": "Hands pause",
                    "camera": "Static",
                    "on_screen_text": "",
                    "voiceover": nineteen_clean,
                    "voiceover_segments": [{"kind": "connective", "text": nineteen_clean}],
                    "product_claims": [],
                    "supported_fact_ids": [],
                }
            ],
            "notes": "",
        },
        bundle=bundle,
    )
    assert res_sb.passed is False
    assert any(
        f.rule_id == "VOICEOVER_OVER_BUDGET" and f.path == "shots[0].voiceover"
        for f in res_sb.findings
    ), res_sb.findings

    # Also check validate_script emits VOICEOVER_OVER_BUDGET under v2 pattern
    v2_pattern = compile_pattern("pov_pain_demo_v2", duration_seconds=15, language="en-US")
    draft = ScriptDraft(
        target_duration_seconds=15,
        language="en-US",
        audience="general",
        snapshot_id=bundle.snapshot.id,
        voiceover_mode="embedded_claim",
        phases=[
            ScriptPhase(key="hook", purpose="Hook", start_seconds=0, end_seconds=3),
            ScriptPhase(key="solution", purpose="Solution", start_seconds=3, end_seconds=11),
            ScriptPhase(key="cta", purpose="Cta", start_seconds=11, end_seconds=15),
        ],
        shots=[
            ScriptShot(
                start_seconds=0,
                end_seconds=3,
                phase_key="hook",
                role="problem",
                voiceover="Tired of scrubbing bottles?",
                voiceover_segments=[VoiceoverSegment(kind="connective", text="Tired of scrubbing bottles?")],
                visual="Sink",
                action="Pause",
                camera="POV",
                caption="",
                acceptance_shot="Visible",
                supported_fact_ids=[],
                product_claims=[],
            ),
            ScriptShot(
                start_seconds=3,
                end_seconds=7,
                phase_key="solution",
                role="demo",
                voiceover=nineteen_clean,
                voiceover_segments=[VoiceoverSegment(kind="connective", text=nineteen_clean)],
                visual="Counter",
                action="Place bottle",
                camera="Push in",
                caption="",
                acceptance_shot="Visible",
                supported_fact_ids=[],
                product_claims=[],
            ),
            ScriptShot(
                start_seconds=7,
                end_seconds=11,
                phase_key="solution",
                role="hero",
                voiceover=steam.claim,
                voiceover_segments=[VoiceoverSegment(kind="claim", text=steam.claim, fact_id=steam.id)],
                visual="Hero",
                action="Light sweep",
                camera="Slow push",
                caption=steam.claim,
                acceptance_shot="Visible",
                supported_fact_ids=[steam.id],
                product_claims=[steam.claim],
            ),
            ScriptShot(
                start_seconds=11,
                end_seconds=15,
                phase_key="cta",
                role="cta",
                voiceover="Tap below.",
                voiceover_segments=[VoiceoverSegment(kind="connective", text="Tap below.")],
                visual="Living room",
                action="Smile",
                camera="Drift",
                caption="Tap below.",
                acceptance_shot="Visible",
                supported_fact_ids=[],
                product_claims=[],
            ),
        ],
        titles=[v2_pattern.server_owned_copy.title],
        tags=[v2_pattern.key, v2_pattern.server_owned_copy.tag_suffix],
        shooting_list=list(v2_pattern.server_owned_copy.shooting_list),
    )
    report = validate_script(draft, bundle.selected_facts, pattern_definition=v2_pattern)
    assert any(
        f.rule_id == "VOICEOVER_OVER_BUDGET" and f.path == "shots[1].voiceover"
        for f in report.blocking
    ), report.findings


def test_legacy_v1_2s_8char_claim_passes_while_v2_embedded_blocks_over_budget() -> None:
    """Coordinator review regression test: v1 15s 2s shot + 8-char Chinese claim passes, v2 blocks."""
    snap_id = uuid4()
    prod_id = uuid4()
    snap = ProductSnapshot.create(
        source_id=prod_id,
        title="星云便携双层钛杯",
        description="Synthetic fixture",
        category_path=("户外",),
        images=(),
        price_amount=Decimal("299.00"),
        price_currency="CNY",
    )
    claim_8 = "纯钛双层真空结构"
    fact = _make_fact(snap.id, claim_8)
    bundle = FactSnapshotBundle(
        product_id=prod_id,
        snapshot=snap,
        selected_facts={fact.id: fact},
        excluded_facts={},
        all_snapshot_facts={fact.id: fact},
        locale="zh-CN",
        source_locale="zh-CN",
        market_code="CN",
    )

    # 1) Legacy v1 15s myth_busting (2s opening shot) + 8-char claim -> PASSES
    v1_pattern = compile_pattern("myth_busting", duration_seconds=15, language="zh-CN")
    assert v1_pattern.shots[0].budget_weight == 2
    assert validate_shot_voiceover_duration(claim_8, duration_seconds=2, language="zh-CN") == pytest.approx(2.0)
    _, v1_draft = build_adapted_script_draft(
        primary_mechanism="proof-demonstration",
        target_duration_seconds=15,
        language="zh-CN",
        snapshot_id=snap.id,
        selected_facts=[fact],
    )
    v1_report = validate_script(v1_draft, {fact.id: fact}, pattern_definition=v1_pattern)
    assert v1_report.acceptable is True, v1_report.findings

    # 2) v2 embedded_claim with same 2s shot + 8-char claim -> VOICEOVER_OVER_BUDGET
    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(
            claim_8, duration_seconds=2, language="zh-CN", strict_budget=True
        )
    v2_script_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        voiceover_mode="embedded_claim",
        data={
            "voiceover_mode": "embedded_claim",
            "voiceover": claim_8,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 2.0,
                    "visual": "产品桌面近景",
                    "voiceover": claim_8,
                    "voiceover_segments": [
                        {"kind": "claim", "text": claim_8, "fact_id": str(fact.id)}
                    ],
                    "product_claims": [claim_8],
                    "supported_fact_ids": [str(fact.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert v2_script_res.passed is False
    assert any(
        f.rule_id == "VOICEOVER_OVER_BUDGET" and f.path == "shots[0].voiceover"
        for f in v2_script_res.findings
    ), v2_script_res.findings

    v2_draft = ScriptDraft(
        target_duration_seconds=15,
        language="zh-CN",
        audience="general",
        snapshot_id=snap.id,
        voiceover_mode="embedded_claim",
        phases=[
            ScriptPhase(key="hook", purpose="Hook", start_seconds=0, end_seconds=2),
            ScriptPhase(key="solution", purpose="Solution", start_seconds=2, end_seconds=15),
        ],
        shots=[
            ScriptShot(
                start_seconds=0,
                end_seconds=2,
                phase_key="hook",
                voiceover=claim_8,
                voiceover_segments=[
                    VoiceoverSegment(kind="claim", text=claim_8, fact_id=fact.id)
                ],
                visual="桌面特写",
                action="轻推",
                camera="慢推",
                caption=claim_8,
                acceptance_shot="清晰",
                supported_fact_ids=[fact.id],
                product_claims=[claim_8],
            ),
            ScriptShot(
                start_seconds=2,
                end_seconds=15,
                phase_key="solution",
                voiceover=claim_8,
                voiceover_segments=[
                    VoiceoverSegment(kind="claim", text=claim_8, fact_id=fact.id)
                ],
                visual="台面演示",
                action="拿起杯子",
                camera="平视",
                caption=claim_8,
                acceptance_shot="清晰",
                supported_fact_ids=[fact.id],
                product_claims=[claim_8],
            ),
        ],
        titles=["t"],
        tags=["pov_pain_demo_v2"],
        shooting_list=["cup"],
    )
    v2_report = validate_script(v2_draft, {fact.id: fact})
    assert any(
        f.rule_id == "VOICEOVER_OVER_BUDGET" and f.path == "shots[0].voiceover"
        for f in v2_report.blocking
    ), v2_report.findings
    assert snap_id != prod_id


@pytest.mark.parametrize(
    ("text", "language", "speed"),
    [
        ("这款随行杯恒温十二小时", "zh-CN", 1.0),
        ("Keep drinks warm for twelve hours", "en-US", 1.0),
        ("KleanPal Pro 19分钟快洗", "zh-CN", 1.0),
        ("KleanPal Pro 19分钟快洗", "zh-CN", 1.25),
        ("Keep drinks warm for twelve hours", "en-US", 0.8),
    ],
)
def test_estimate_voiceover_duration_equivalence_with_legacy_formula(
    text: str,
    language: str,
    speed: float,
) -> None:
    """Prove shared estimate_spoken_duration_seconds matches legacy shots.py formula exactly."""
    import re

    stripped = text.strip()
    effective_speed = speed if speed > 0 else 1.0
    cjk_re = re.compile(r"[\u3400-\u9fff]")
    latin_re = re.compile(r"\b[\w'-]+\b")
    cjk_count = len(cjk_re.findall(stripped))
    latin_words = len(latin_re.findall(cjk_re.sub(" ", stripped)))
    if language.lower().startswith("zh") or cjk_count > 0:
        expected = ((cjk_count / 4.0) + (latin_words / 2.5)) / effective_speed
    else:
        expected = (latin_words / 2.5) / effective_speed

    assert estimate_spoken_duration_seconds(text, language=language, speed=speed) == expected
    assert estimate_voiceover_duration_seconds(text, language=language, speed=speed) == expected


# ---------------------------------------------------------------------------
# 4. Text prompts & schemas (video_project_executor & openai_compatible)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_executor_v2_prompts_and_schemas_support_embedded_voiceover_and_camera_action(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(vpe_mod, "ensure_paid_calls_enabled", _allow_paid)

    bundle, confirmed, _ = _kleanpal_bundle(locale="en-US")
    steam = confirmed["steam"]
    vo = f"Meet KleanPal Pro: {steam.claim}"
    segs = [
        {"kind": "connective", "text": "Meet KleanPal Pro: "},
        {"kind": "claim", "text": steam.claim, "fact_id": str(steam.id)},
    ]
    captured: list[tuple[StepKey, TextGenerationRequest]] = []

    class _SpyTextProvider:
        provider_label = "fake-text"

        async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
            captured.append((current_step, request))
            if current_step is StepKey.SCRIPTS:
                content = json.dumps(
                    {
                        "voiceover_mode": "embedded_claim",
                        "voiceover": vo,
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 6.0,
                                "purpose": "demo",
                                "recommended_shot_class": "T2_HAND_INTERACTION_MID",
                                "visual": "Hands place bottles beside washer",
                                "action": "Close clear lid softly",
                                "camera": "Slow controlled push-in",
                                "voiceover": vo,
                                "voiceover_segments": segs,
                                "product_claims": [steam.claim],
                                "supported_fact_ids": [str(steam.id)],
                            }
                        ],
                        "summary": "ok",
                        "items": [],
                        "notes": "",
                    }
                )
            else:
                content = json.dumps(
                    {
                        "voiceover_mode": "embedded_claim",
                        "shots": [
                            {
                                "index": 1,
                                "duration_seconds": 6.0,
                                "purpose": "demo",
                                "recommended_shot_class": "T2_HAND_INTERACTION_MID",
                                "visual": "Hands place bottles beside washer",
                                "action": "Close clear lid softly",
                                "camera": "Slow controlled push-in",
                                "on_screen_text": steam.claim,
                                "voiceover": vo,
                                "voiceover_segments": segs,
                                "product_claims": [steam.claim],
                                "supported_fact_ids": [str(steam.id)],
                            }
                        ],
                        "notes": "",
                    }
                )
            return TextGenerationResult(
                model="fake-v2",
                content=content,
                usage={"prompt_tokens": 10, "completion_tokens": 10},
            )

    class _NoopJournal:
        async def record_provider_completed(self, *args: Any, **kwargs: Any) -> None:
            return None

    class _Noop:
        provider_label = "fake"

    executor = VideoProjectStepExecutor(
        text_provider=_SpyTextProvider(),  # type: ignore[arg-type]
        video_provider=_Noop(),  # type: ignore[arg-type]
        intake=_Noop(),  # type: ignore[arg-type]
        probe=_Noop(),  # type: ignore[arg-type]
        assembler=_Noop(),  # type: ignore[arg-type]
        journal=_NoopJournal(),  # type: ignore[arg-type]
        output_root=tmp_path,
    )
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="KleanPal Pro v2",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": [steam.claim],
            "usage_scene": "kitchen countertop",
            "tone": "warm natural",
            "pattern_key": "pov_pain_demo_v2",
            "voiceover_mode": "embedded_claim",
            "language": "en-US",
            "duration_seconds": 15,
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=(steam.id,),
    )
    for step_key in (StepKey.SCRIPTS, StepKey.STORYBOARDS):
        current_step = step_key
        step = next(s for s in project.steps if s.key is step_key)
        await executor._text(project, step, fact_bundle=bundle)

    assert len(captured) == 2
    script_req = captured[0][1]
    sb_req = captured[1][1]
    assert "voiceover_segments" in script_req.system_prompt
    assert "connective" in script_req.system_prompt
    assert script_req.json_schema is not None
    script_shot_props = script_req.json_schema["properties"]["shots"]["items"]["properties"]
    assert "voiceover_segments" in script_shot_props
    assert "0.25" in script_req.user_prompt
    assert "60 Chinese characters" in script_req.user_prompt  # 15 * 4.0

    assert sb_req.json_schema is not None
    sb_shot_props = sb_req.json_schema["properties"]["shots"]["items"]["properties"]
    assert "camera" in sb_shot_props
    assert "action" in sb_shot_props
    assert "voiceover_segments" in sb_shot_props


async def test_openai_compatible_v2_prompt_allows_embedded_claim_segments() -> None:
    captured_messages: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured_messages.extend(payload["messages"])
        v2_draft = ScriptDraft(
            target_duration_seconds=15,
            language="en-US",
            audience="general",
            snapshot_id=UUID("00000000-0000-0000-0000-000000000020"),
            voiceover_mode="embedded_claim",
            phases=[ScriptPhase(key="hook", purpose="Hook", start_seconds=0, end_seconds=15)],
            shots=[
                ScriptShot(
                    start_seconds=0,
                    end_seconds=15,
                    phase_key="hook",
                    voiceover="Meet KleanPal Pro: 212°F steam sterilization",
                    voiceover_segments=[
                        VoiceoverSegment(kind="connective", text="Meet KleanPal Pro: "),
                        VoiceoverSegment(
                            kind="claim",
                            text="212°F steam sterilization",
                            fact_id=UUID("00000000-0000-0000-0000-000000000021"),
                        ),
                    ],
                    visual="Washer on kitchen counter",
                    action="Close lid softly",
                    camera="Slow push-in",
                    caption="212°F steam sterilization",
                    acceptance_shot="Unit visible",
                    supported_fact_ids=[UUID("00000000-0000-0000-0000-000000000021")],
                    product_claims=["212°F steam sterilization"],
                )
            ],
            titles=["t"],
            tags=["pov_pain_demo_v2"],
            shooting_list=["washer"],
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(v2_draft.model_dump(mode="json"))}}]},
        )

    provider = OpenAICompatibleScriptProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://provider.example/v1",
        model="script-model",
        api_key="test-secret",
    )
    req = ScriptGenerationRequest(
        snapshot_id=UUID("00000000-0000-0000-0000-000000000020"),
        title="Momcozy KleanPal Pro",
        facts=[
            SupportedFact(
                id=UUID("00000000-0000-0000-0000-000000000021"),
                claim="212°F steam sterilization",
                claim_type="feature",
            )
        ],
        target_duration_seconds=15,
        language="en-US",
        audience="general",
        pattern_definition=compile_pattern("pov_pain_demo_v2", duration_seconds=15, language="en-US"),
    )
    await provider.generate(req)
    sys_msg = captured_messages[0]["content"]
    assert "voiceover_segments" in sys_msg
    assert "connective" in sys_msg
    assert "0.25" in sys_msg
    provider_input = json.loads(captured_messages[1]["content"])
    assert "audience" not in provider_input
    assert "server_owned_copy" not in provider_input["pattern_definition"]


# ---------------------------------------------------------------------------
# 5. B7 script_adapter & DeterministicScriptProvider under v2
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["en-US", "zh-CN"])
@pytest.mark.parametrize("mechanism", list(V2_PATTERN_KEY_BY_MECHANISM.keys()))
def test_b7_script_adapter_v2_produces_segmented_natural_voiceover(
    language: str,
    mechanism: str,
) -> None:
    bundle, confirmed, _ = _kleanpal_bundle(locale=language)
    compiled, draft = build_adapted_script_draft(
        primary_mechanism=mechanism,
        target_duration_seconds=15,
        language=language,
        snapshot_id=bundle.snapshot.id,
        selected_facts=list(confirmed.values()),
        excluded_facts=list(bundle.excluded_facts.values()),
        use_v2_pattern=True,
        product_name=bundle.snapshot.title,
    )
    assert compiled.is_v2_contract is True
    assert draft.voiceover_mode == "embedded_claim"
    assert len(draft.shots) == 4
    assert [int(s.end_seconds - s.start_seconds) for s in draft.shots] == [3, 4, 4, 4]
    assert any(s.voiceover_segments for s in draft.shots)
    # Not just raw verbatim fact.claim for every shot
    assert any(any(seg.kind == "connective" for seg in s.voiceover_segments) for s in draft.shots)
    assert all("Show the product clearly" not in s.visual for s in draft.shots)
    assert all(s.camera for s in draft.shots)
    assert all(isinstance(s.recommended_shot_class, ShotExecutionClassHint) for s in draft.shots)


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en-US", "zh-CN"])
async def test_deterministic_provider_supports_v2_embedded_voiceover(language: str) -> None:
    bundle, confirmed, _ = _m5_bundle(locale=language)
    pattern = compile_pattern("discreet_lifestyle_v2", duration_seconds=15, language=language)
    request = ScriptGenerationRequest(
        snapshot_id=bundle.snapshot.id,
        title=bundle.snapshot.title,
        facts=[
            SupportedFact(id=f.id, claim=f.claim, claim_type=f.claim_type)
            for f in confirmed.values()
        ],
        target_duration_seconds=15,
        language=language,
        audience="general",
        pattern_definition=pattern,
    )
    draft = await DeterministicScriptProvider().generate(request)
    assert draft.voiceover_mode == "embedded_claim"
    assert all("Show the product clearly" not in s.visual for s in draft.shots)
    assert all(s.voiceover_segments for s in draft.shots)
    report = validate_script(
        draft,
        bundle.selected_facts,
        excluded_facts=bundle.excluded_facts,
        pattern_definition=pattern,
    )
    assert report.acceptable is True, report.findings
