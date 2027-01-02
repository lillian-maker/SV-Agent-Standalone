"""W6-I2 red-light unit tests: camera propagation, ShotExecutionClass routing, visual appearance lock, prompt compiler, and 3-model TokenHub payload snapshots."""

from __future__ import annotations

import base64
import hashlib
import json
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.providers.tokenhub_video import (
    TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS,
    TOKENHUB_VIDEO_ENDPOINT_DOCS,
    TokenHubVideoProvider,
)
from app.application.video_project_executor import _video_prompt
from app.application.video_shots import compose_shot_visual_prompt
from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.video.consistency import (
    ShotExecutionClass,
    resolve_shot_video_request,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.prompt_compiler import (
    BREAST_PUMP_SAFETY_NEGATIVES,
    PromptCompileInput,
    compile_video_prompt,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.subject_prompt import (
    BoundProductIdentityMissingError,
    build_product_appearance_lock,
    build_product_subject_spec,
    compose_bound_video_prompt,
    sanitize_visual_appearance_text,
)
from app.ports.video_provider import VideoGenerationRequest


class _PublicResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        return ("93.184.216.34",)


def _make_provider(calls: list[tuple[str, dict[str, Any]]]) -> TokenHubVideoProvider:
    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, body))
        if "/wand/kling/" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {"id": "k-snap-1"}})
        if "/wand/minimax-video-v2/" in request.url.path:
            return httpx.Response(200, json={"task_id": "m-snap-1"})
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": "p-snap-1"}})

    return TokenHubVideoProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://tokenhub.example/v1",
        api_key="test-key",
        ssrf_guard=SsrfGuard(_PublicResolver()),
    )


def test_camera_and_action_preserved_in_visual_prompt_and_legacy_video_prompt() -> None:
    raw_shot = {
        "index": 1,
        "visual": "Countertop baby bottle washer on warm oak counter",
        "action": "hands gently place two clean baby bottles beside the washer",
        "camera": "slow push-in stopping at medium shot",
    }
    composed = compose_shot_visual_prompt(raw_shot, index=1)
    assert "slow push-in stopping at medium shot" in composed
    assert "hands gently place two clean baby bottles beside the washer" in composed
    assert "Countertop baby bottle washer" in composed

    # Legacy single-clip _video_prompt MUST include ALL shots (not just shots[0].visual) plus camera & action.
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="KleanPal Pro",
        brief={
            "product_name": "Momcozy KleanPal Pro",
            "selling_points": ["wash and dry"],
            "usage_scene": "kitchen",
            "tone": "warm",
            "duration_seconds": 15,
        },
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    sb_idx = next(i for i, s in enumerate(project.steps) if s.key is StepKey.STORYBOARDS)
    steps = list(project.steps)
    from dataclasses import replace

    steps[sb_idx] = replace(
        steps[sb_idx],
        output={
            "step": "storyboards",
            "data": {
                "shots": [
                    raw_shot,
                    {
                        "index": 2,
                        "visual": "Smiling mother in sunlit living room",
                        "action": "cradles her dressed baby peacefully",
                        "camera": "gentle handheld lateral drift",
                    },
                ]
            },
        },
    )
    project = replace(project, steps=tuple(steps), current_step_index=sb_idx + 1)
    legacy_prompt = _video_prompt(project)
    assert "slow push-in stopping at medium shot" in legacy_prompt
    assert "hands gently place two clean baby bottles beside the washer" in legacy_prompt
    assert "Smiling mother in sunlit living room" in legacy_prompt
    assert "gentle handheld lateral drift" in legacy_prompt


def test_pure_visual_appearance_lock_strips_numbers_efficacy_certs_and_rankings() -> None:
    pid = uuid4()
    snapshot = ProductSnapshot.create(
        source_id=pid,
        title="Momcozy KleanPal Pro",
        description=(
            "glossy white rounded-rectangular countertop bottle washer, clear domed lid with "
            "sage-green handle knob, 22,000Pa water pressure, Rapid Wash in 19 minutes, "
            "212°F steam sterilization, 28.2% efficiency boost, Global No.1 brand, FDA approved"
        ),
        category_path=("Baby Care", "Bottle Washer"),
        images=(),
        price_amount=Decimal("299.99"),
        price_currency="USD",
    )
    dirty_claims = [
        "22,000Pa water pressure, 26 multi-angle jets",
        "boosting pumping efficiency by 28.2% based on internal user feedback",
        "Global No.1 Wearable Breast Pump Brand*",
        "Trusted by over 600,000 families worldwide",
        "Uses 86.7% less water than hand washing",
    ]
    facts = [
        ProductFact.create(
            snapshot_id=snapshot.id,
            claim_type="feature",
            claim=c,
            value={},
            evidence_kind="user_assertion",
            evidence_locator="manual-form",
            evidence_excerpt=c,
            confidence=Decimal(1),
        ).transition_to(FactStatus.CONFIRMED)
        for c in dirty_claims
    ]
    spec = build_product_subject_spec(
        snapshot=snapshot,
        selected_facts=facts,
        is_bound=True,
    )
    assert spec is not None
    lock = build_product_appearance_lock(spec)
    assert "Momcozy KleanPal Pro" in lock
    for forbidden in ("22,000Pa", "28.2%", "No.1", "600,000", "86.7%", "FDA", "19 minutes", "212°F"):
        assert forbidden not in lock, f"Non-visual token {forbidden!r} leaked into lock: {lock!r}"

    cleaned_desc = sanitize_visual_appearance_text(
        "matte white egg-shaped shell with dusty-rose bezel, 22,000Pa, 28.2%, No.1"
    )
    assert "matte white egg-shaped shell" in cleaned_desc
    assert "22,000Pa" not in cleaned_desc
    assert "28.2%" not in cleaned_desc
    assert "No.1" not in cleaned_desc

    # Product identity guard remains strictly enforced.
    with pytest.raises(BoundProductIdentityMissingError):
        compose_bound_video_prompt(
            base_prompt="Show washer on counter.",
            appearance_lock="[Product: Other Item]",
            product_name="Momcozy KleanPal Pro",
        )


def test_shot_execution_class_routing_modes() -> None:
    attested_img = "data:image/png;base64," + base64.b64encode(b"fake-clean-png").decode("ascii")

    t1 = resolve_shot_video_request(
        model="kling-video-v4",
        duration_seconds=4,
        resolution="720p",
        aspect_ratio="9:16",
        product_primary_image_url=attested_img,
        execution_class=ShotExecutionClass.T1_PRODUCT_HERO_I2V,
    )
    assert t1.mode == "first_frame"
    assert t1.first_frame_url == attested_img
    assert t1.reference_image_urls == ()

    t2 = resolve_shot_video_request(
        model="minimax-video-h3",
        duration_seconds=4,
        resolution="768P",
        aspect_ratio="9:16",
        product_primary_image_url=attested_img,
        execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
    )
    assert t2.mode == "reference_images"
    assert t2.reference_image_urls == (attested_img,)

    for cls in (
        ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE,
        ShotExecutionClass.T4_PAIN_POINT_BROLL,
        ShotExecutionClass.T5_EMOTIONAL_PAYOFF,
    ):
        dec = resolve_shot_video_request(
            model="kling-video-v4",
            duration_seconds=4,
            resolution="720p",
            aspect_ratio="9:16",
            product_primary_image_url=attested_img,
            execution_class=cls,
        )
        assert dec.mode == "text_only"
        assert dec.first_frame_url is None
        assert dec.reference_image_urls == ()

    t6 = resolve_shot_video_request(
        model="kling-video-v4",
        duration_seconds=4,
        resolution="720p",
        aspect_ratio="9:16",
        product_primary_image_url=attested_img,
        execution_class=ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT,
    )
    assert t6.mode == "local_ffmpeg"
    assert t6.first_frame_url is None
    assert t6.reference_image_urls == ()


def test_prompt_compiler_sensitive_category_and_model_dialects() -> None:
    lock = "[Product: Momcozy M5 Smart | Visual: compact egg-shaped matte white wearable breast pump pair with dusty-rose top bezel]"
    shared_light = "Bright modern American living room, warm morning window light (5200K)."

    # Sensitive category (wearable_breast_pump) MUST inject full-coverage constraint + all safety negatives.
    m5_kling_ref = compile_video_prompt(
        PromptCompileInput(
            model_id="kling-video-v4",
            execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
            input_mode="reference_images",
            visual_description="Kitchen counter waist-up hands-only pour shot.",
            action="hands pour milk smoothly from detached collector cup into glass bottle",
            camera="slow push-in stopping at medium shot",
            appearance_lock=lock,
            product_name="Momcozy M5 Smart",
            shared_scene_lighting=shared_light,
            sensitive_category="wearable_breast_pump",
            reference_image_count=1,
        )
    )
    assert m5_kling_ref.prompt.startswith(lock)
    assert "@image_1" in m5_kling_ref.prompt
    assert "slow push-in stopping at medium shot" in m5_kling_ref.prompt
    assert "opaque" in m5_kling_ref.prompt.lower()
    assert "modest" in m5_kling_ref.prompt.lower() or "full-coverage" in m5_kling_ref.prompt.lower()
    for neg in BREAST_PUMP_SAFETY_NEGATIVES:
        assert neg in m5_kling_ref.negative_prompt
        assert neg in m5_kling_ref.prompt  # folded in since TokenHub Kling has no negative_prompt param
    assert m5_kling_ref.supports_negative_prompt_field is False

    # Kling text_only MUST NOT emit @image_1.
    m5_kling_txt = compile_video_prompt(
        PromptCompileInput(
            model_id="kling-video-v4",
            execution_class=ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE,
            input_mode="text_only",
            visual_description="Mother walks through bright living room holding dressed baby.",
            action="walks calmly across the room",
            camera="subtle lateral tracking shot",
            appearance_lock=lock,
            product_name="Momcozy M5 Smart",
            shared_scene_lighting=shared_light,
            sensitive_category="wearable_breast_pump",
            reference_image_count=0,
        )
    )
    assert "@image_1" not in m5_kling_txt.prompt

    # MiniMax H3 MUST emit bracketed camera tag between scene/action and lighting.
    mm = compile_video_prompt(
        PromptCompileInput(
            model_id="minimax-video-h3",
            execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
            input_mode="reference_images",
            visual_description="Bottle washer on warm oak counter.",
            action="hands place two clean clear bottles beside the washer",
            camera="slow push-in stopping at medium shot",
            appearance_lock="[Product: Momcozy KleanPal Pro | Visual: glossy white countertop bottle washer]",
            product_name="Momcozy KleanPal Pro",
            shared_scene_lighting=shared_light,
            sensitive_category=None,
            reference_image_count=1,
        )
    )
    assert "[Push in]" in mm.prompt
    assert mm.prompt.index("hands place two clean") < mm.prompt.index("[Push in]") < mm.prompt.index(shared_light)
    assert "slow push-in stopping at medium shot" in mm.prompt
    # Non-sensitive product MUST NOT include breast-pump safety negatives.
    for neg in ("cleavage", "lingerie", "bra strap", "lifted shirt"):
        assert neg not in mm.prompt.lower()
        assert neg not in mm.negative_prompt.lower()

    # PixVerse C1 MUST lead with action after lock (action-first dialect).
    pv = compile_video_prompt(
        PromptCompileInput(
            model_id="pixverse-video-c1",
            execution_class=ShotExecutionClass.T4_PAIN_POINT_BROLL,
            input_mode="text_only",
            visual_description="Bright kitchen sink piled with clear baby bottles.",
            action="tired parent hand holding bottle brush enters and pauses",
            camera="locked-off static tripod shot",
            appearance_lock="[Product: Momcozy KleanPal Pro | Visual: glossy white countertop bottle washer]",
            product_name="Momcozy KleanPal Pro",
            shared_scene_lighting=shared_light,
            sensitive_category=None,
            reference_image_count=0,
        )
    )
    assert pv.model_dialect == "pixverse-c1"
    body = pv.prompt.split("] ", 1)[1]
    assert body.startswith("tired parent hand")
    assert pv.supports_negative_prompt_field is False
    assert "Avoid:" in pv.prompt


async def test_three_model_payload_snapshots_match_official_tokenhub_docs() -> None:
    assert TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS == frozenset()
    for family in ("kling", "minimax", "pixverse"):
        assert family in TOKENHUB_VIDEO_ENDPOINT_DOCS
        assert "https://" in TOKENHUB_VIDEO_ENDPOINT_DOCS[family]["cn_doc"]
        assert "https://" in TOKENHUB_VIDEO_ENDPOINT_DOCS[family]["intl_doc"]
        assert TOKENHUB_VIDEO_ENDPOINT_DOCS[family]["supports_negative_prompt"] is False

    calls: list[tuple[str, dict[str, Any]]] = []
    provider = _make_provider(calls)
    ref_url = "https://cdn.example.test/cleaned/kp_1.png"

    # 1. Kling V4 omni-video with @image_1
    kling_compiled = compile_video_prompt(
        PromptCompileInput(
            model_id="kling-video-v4",
            execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
            input_mode="reference_images",
            visual_description="Bottle washer on kitchen counter.",
            action="hands place baby bottle gently",
            camera="slow push-in stopping at medium shot",
            appearance_lock="[Product: Momcozy KleanPal Pro | Visual: glossy white bottle washer]",
            product_name="Momcozy KleanPal Pro",
            reference_image_count=1,
        )
    )
    await provider.submit(
        VideoGenerationRequest(
            model="kling-video-v4",
            prompt=kling_compiled.prompt,
            duration_seconds=4,
            resolution="720p",
            aspect_ratio="9:16",
            reference_image_urls=[ref_url],
            idempotency_key="snap-kling-1",
            required_product_name="Momcozy KleanPal Pro",
        )
    )

    # 2. MiniMax H3 generation with [Push in]
    mm_compiled = compile_video_prompt(
        PromptCompileInput(
            model_id="minimax-video-h3",
            execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
            input_mode="reference_images",
            visual_description="Bottle washer on kitchen counter.",
            action="hands place baby bottle gently",
            camera="slow push-in stopping at medium shot",
            appearance_lock="[Product: Momcozy KleanPal Pro | Visual: glossy white bottle washer]",
            product_name="Momcozy KleanPal Pro",
            reference_image_count=1,
        )
    )
    await provider.submit(
        VideoGenerationRequest(
            model="minimax-video-h3",
            prompt=mm_compiled.prompt,
            duration_seconds=4,
            resolution="768P",
            aspect_ratio="9:16",
            reference_image_urls=[ref_url],
            idempotency_key="snap-mm-1",
            required_product_name="Momcozy KleanPal Pro",
        )
    )

    # 3. PixVerse C1 reference-to-video (W5-FIX10 endpoint, no undocumented negative_prompt field)
    pv_compiled = compile_video_prompt(
        PromptCompileInput(
            model_id="pixverse-video-c1",
            execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID,
            input_mode="reference_images",
            visual_description="Bottle washer on kitchen counter.",
            action="hands place baby bottle gently",
            camera="slow push-in stopping at medium shot",
            appearance_lock="[Product: Momcozy KleanPal Pro | Visual: glossy white bottle washer]",
            product_name="Momcozy KleanPal Pro",
            reference_image_count=1,
        )
    )
    await provider.submit(
        VideoGenerationRequest(
            model="pixverse-video-c1",
            prompt=pv_compiled.prompt,
            duration_seconds=4,
            resolution="720p",
            aspect_ratio="9:16",
            reference_image_urls=[ref_url],
            idempotency_key="snap-pv-1",
            required_product_name="Momcozy KleanPal Pro",
        )
    )

    assert len(calls) == 3

    k_path, k_body = calls[0]
    assert k_path == "/v1/wand/kling/omni-video"
    assert set(k_body.keys()) == {"model", "contents", "settings", "options"}
    assert "negative_prompt" not in k_body
    assert "@image_1" in k_body["contents"][0]["text"]
    assert k_body["contents"][1] == {"type": "refer_image", "url": ref_url}

    m_path, m_body = calls[1]
    assert m_path == "/v1/wand/minimax-video-v2/generation"
    assert set(m_body.keys()) == {"model", "content", "resolution", "duration", "ratio"}
    assert "negative_prompt" not in m_body
    assert "[Push in]" in m_body["content"][0]["text"]

    p_path, p_body = calls[2]
    assert p_path == "/v1/wand/pixverse/reference-to-video"
    assert set(p_body.keys()) == {
        "model",
        "prompt",
        "image_references",
        "aspect_ratio",
        "duration",
        "quality",
        "generate_audio_switch",
    }
    assert "negative_prompt" not in p_body
    assert p_body["image_references"] == [{"img_id": ref_url, "type": "subject"}]
    assert p_body["aspect_ratio"] == "9:16"
    assert hashlib.sha256(b"ok").hexdigest()


@pytest.mark.parametrize(
    ("model_id", "expected_limit"),
    [
        ("kling-video-v3", 2500),
        ("kling-video-motion-control-v3.0", 2500),
        ("pixverse-video-c1", 5000),
        ("minimax-video-h3", 7000),
        ("kling-video-v4", 11000),
    ],
)
def test_b5_truncation_preserves_safety_constraints_and_respects_per_model_limits(
    model_id: str,
    expected_limit: int,
) -> None:
    """B5 red-light: overlong visual truncates first; safety negatives, modesty, framing & product name survive."""
    from app.domain.video.prompt_compiler import BREAST_PUMP_MODESTY_CONSTRAINT

    lock = "[Product: Momcozy M5 Smart | Visual: compact egg-shaped matte white wearable breast pump pair]"
    framing = "Vertical 9:16 safe waist-up framing with generous margins."
    long_8shot_visual = " | ".join(
        f"Shot {i}: " + ("Warm sunlit kitchen countertop lifestyle detail with soft bokeh. " * 32)
        for i in range(1, 9)
    )
    assert len(long_8shot_visual) > expected_limit + 2000

    res = compile_video_prompt(
        PromptCompileInput(
            model_id=model_id,
            execution_class=ShotExecutionClass.T3_WORN_CONCEALED_LIFESTYLE,
            input_mode="text_only",
            visual_description=long_8shot_visual,
            action="walks calmly across sunlit living room",
            camera="smooth lateral tracking shot",
            appearance_lock=lock,
            product_name="Momcozy M5 Smart",
            framing_boundary=framing,
            shared_scene_lighting="Bright sunlit modern American home, morning window light (5200K).",
            sensitive_category="wearable_breast_pump",
        )
    )
    assert len(res.prompt) <= expected_limit
    assert "Momcozy M5 Smart" in res.prompt
    assert BREAST_PUMP_MODESTY_CONSTRAINT in res.prompt
    assert framing in res.prompt
    for neg in BREAST_PUMP_SAFETY_NEGATIVES:
        assert neg in res.prompt, f"Safety negative {neg!r} truncated for {model_id}!"


def test_m1_sanitize_visual_preserves_double_seal_and_heavy_texture_while_stripping_numeric_weight() -> None:
    """M1 red-light: narrow Chinese weight regex so '双重密封' and '厚重质感' stay intact."""
    from app.domain.video.subject_prompt import is_pure_visual_descriptor

    raw = "纯钛双重密封杯体，厚重质感，整杯仅重180克，外壳重 250g，净重1.2千克"
    cleaned = sanitize_visual_appearance_text(raw)
    assert "双重密封" in cleaned
    assert "厚重质感" in cleaned
    assert "180克" not in cleaned
    assert "仅重" not in cleaned
    assert "250g" not in cleaned
    assert "1.2千克" not in cleaned
    assert is_pure_visual_descriptor("双重密封厚重质感") is True
