"""W5-FIX8 unit tests: trailing claim punctuation normalization, subject prompt lock, and model fallback."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.application.video_project_executor import VideoProjectStepExecutor
from app.domain.products.entities import FactStatus, ProductFact, ProductSnapshot
from app.domain.scripts.validation import normalize_claim, validate_bound_claim_unit
from app.domain.video.asset_hygiene import make_synthetic_png
from app.domain.video.consistency import resolve_shot_video_request
from app.domain.video.fact_gate import (
    FactSnapshotBundle,
    normalize_localized_claim,
    validate_script_step_output,
    validate_subtitle_cues,
    validate_voiceover_for_tts,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.video_provider import VideoGenerationRequest


def _nebula_bundle() -> tuple[FactSnapshotBundle, list[ProductFact]]:
    product_id = uuid4()
    snapshot = ProductSnapshot.create(
        source_id=product_id,
        title="星云便携双层钛杯",
        description="双层真空杯体，通勤便携设计",
        category_path=("户外饮具", "保温杯"),
        images=("https://cdn.example.test/products/nebula-titanium-cup.jpg",),
        price_amount=Decimal("299.00"),
        price_currency="CNY",
    )
    claims = [
        ("material", "纯钛双层真空结构"),
        ("feature", "12小时长效保温保冷"),
        ("weight", "整杯仅重180克轻便随行"),
    ]
    facts = [
        ProductFact.create(
            snapshot_id=snapshot.id,
            claim_type=claim_type,
            claim=claim,
            value={},
            evidence_kind="user_assertion",
            evidence_locator="manual-form",
            evidence_excerpt=claim,
            confidence=Decimal(1),
        ).transition_to(FactStatus.CONFIRMED)
        for claim_type, claim in claims
    ]
    selected = {fact.id: fact for fact in facts}
    bundle = FactSnapshotBundle(
        product_id=product_id,
        snapshot=snapshot,
        selected_facts=selected,
        excluded_facts={},
        all_snapshot_facts=selected,
    )
    return bundle, facts


@pytest.mark.parametrize(
    "rendered",
    [
        "12小时长效保温保冷",
        "12小时长效保温保冷。",
        "12小时长效保温保冷！",
        " 12小时长效保温保冷 ",
        "\u300012小时长效保温保冷？\u3000",
        "12小时长效保温保冷；",
        "12小时长效保温保冷…",
        "12小时长效保温保冷.!",
    ],
)
def test_trailing_punctuation_normalization_passes_all_stages(rendered: str) -> None:
    """Item 2: trailing punctuation and outer whitespace normalize cleanly across all stages."""
    bundle, facts = _nebula_bundle()
    target = facts[1]
    assert target.claim == "12小时长效保温保冷"

    assert normalize_claim(rendered) == normalize_claim(target.claim)
    assert normalize_localized_claim(rendered) == normalize_localized_claim(target.claim)

    unit_findings = validate_bound_claim_unit(
        rendered_fields={"voiceover": rendered, "caption": rendered},
        product_claims=[target.claim],
        supported_fact_ids=[target.id],
        facts=bundle.all_snapshot_facts,
        snapshot_id=bundle.snapshot.id,
        path_prefix="shots[0]",
    )
    assert unit_findings == []

    script_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": rendered,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "星云便携双层钛杯置于桌面",
                    "voiceover": rendered,
                    "product_claims": [target.claim],
                    "supported_fact_ids": [str(target.id)],
                }
            ],
            "summary": "s",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert script_res.passed is True, script_res.findings

    sb_res = validate_script_step_output(
        step_key=StepKey.STORYBOARDS,
        data={
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "星云便携双层钛杯特写",
                    "voiceover": rendered,
                    "on_screen_text": rendered,
                    "product_claims": [target.claim],
                    "supported_fact_ids": [str(target.id)],
                }
            ],
        },
        bundle=bundle,
        upstream_shots=[{"voiceover": target.claim}],
    )
    assert sb_res.passed is True, sb_res.findings

    tts_res = validate_voiceover_for_tts(
        voiceover_text=rendered,
        upstream_claims=[{"fact_id": str(target.id), "claim_text": target.claim}],
        bundle=bundle,
    )
    assert tts_res.passed is True, tts_res.findings

    sub_res = validate_subtitle_cues(
        cues=[(0.0, 4.0, rendered)],
        has_cta_cue=False,
        bundle=bundle,
    )
    assert sub_res.passed is True, sub_res.findings


@pytest.mark.parametrize(
    "bad_rendered",
    [
        "12小时超长效保温保冷",
        "12小时长效保温",
        "12小时，长效保温保冷",
        "。12小时长效保温保冷",
    ],
)
def test_mid_sentence_or_leading_diff_still_blocked(bad_rendered: str) -> None:
    """Item 2 negative test: mid-sentence changes and leading punctuation remain rejected."""
    bundle, facts = _nebula_bundle()
    target = facts[1]

    script_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": bad_rendered,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "星云便携双层钛杯置于桌面",
                    "voiceover": bad_rendered,
                    "product_claims": [target.claim],
                    "supported_fact_ids": [str(target.id)],
                }
            ],
            "summary": "s",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert script_res.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in script_res.findings)

    tts_res = validate_voiceover_for_tts(
        voiceover_text=bad_rendered,
        upstream_claims=[{"fact_id": str(target.id), "claim_text": target.claim}],
        bundle=bundle,
    )
    assert tts_res.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in tts_res.findings)

    sub_res = validate_subtitle_cues(
        cues=[(0.0, 4.0, bad_rendered)],
        has_cta_cue=False,
        bundle=bundle,
    )
    assert sub_res.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in sub_res.findings)


@pytest.mark.asyncio
async def test_scripts_and_storyboards_system_prompt_forbids_trailing_punctuation(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 2: scripts and storyboards system prompts instruct verbatim claim copy without trailing punctuation."""
    from app.application import video_project_executor as vpe_mod

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(vpe_mod, "ensure_paid_calls_enabled", _allow_paid)

    captured: list[tuple[StepKey, str]] = []
    bundle, facts = _nebula_bundle()
    target = facts[1]

    class _SpyTextProvider:
        provider_label = "fake-text"

        async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
            captured.append((current_step, request.system_prompt))
            if current_step is StepKey.SCRIPTS:
                content = (
                    f'{{"voiceover":"{target.claim}","shots":[{{"index":1,"duration_seconds":5.0,'
                    f'"visual":"cup","voiceover":"{target.claim}","product_claims":["{target.claim}"],'
                    f'"supported_fact_ids":["{target.id}"]}}],"summary":"ok","items":[],"notes":""}}'
                )
            else:
                content = (
                    f'{{"shots":[{{"index":1,"duration_seconds":5.0,"visual":"cup",'
                    f'"voiceover":"{target.claim}","on_screen_text":"{target.claim}",'
                    f'"camera":"static","product_claims":["{target.claim}"],'
                    f'"supported_fact_ids":["{target.id}"]}}]}}'
                )
            return TextGenerationResult(
                model="deepseek-v4.1-flash",
                content=content,
                usage={"prompt_tokens": 10, "completion_tokens": 10},
            )

    class _NoopJournal:
        async def record_provider_completed(self, *args: Any, **kwargs: Any) -> None:
            return None

    class _NoopIntake:
        pass

    class _NoopProbe:
        pass

    class _NoopAssembler:
        pass

    class _NoopVideo:
        provider_label = "fake-video"

    executor = VideoProjectStepExecutor(
        text_provider=_SpyTextProvider(),  # type: ignore[arg-type]
        video_provider=_NoopVideo(),  # type: ignore[arg-type]
        intake=_NoopIntake(),  # type: ignore[arg-type]
        probe=_NoopProbe(),  # type: ignore[arg-type]
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        journal=_NoopJournal(),  # type: ignore[arg-type]
        output_root=tmp_path,
    )
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="钛杯测试",
        brief={
            "product_name": "星云便携双层钛杯",
            "selling_points": ["12小时长效保温保冷"],
            "usage_scene": "通勤办公",
            "tone": "factual",
            "duration_seconds": 5,
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=(target.id,),
    )
    for step_key in (StepKey.SCRIPTS, StepKey.STORYBOARDS):
        current_step = step_key
        step = next(s for s in project.steps if s.key is step_key)
        await executor._text(project, step, fact_bundle=bundle)

    assert len(captured) == 2
    for step_key, sys_prompt in captured:
        assert "句末标点" in sys_prompt or "trailing punctuation" in sys_prompt.lower(), (
            f"{step_key.value} system prompt missing trailing punctuation rule: {sys_prompt!r}"
        )


def test_video_generation_request_required_product_name_guard() -> None:
    """Item 1 guard: constructing a bound VideoGenerationRequest without product name raises."""
    with pytest.raises((ValidationError, ValueError)):
        VideoGenerationRequest(
            model="minimax-video-h3",
            prompt="Show the product clearly in a clean everyday setting.",
            duration_seconds=4,
            resolution="768P",
            aspect_ratio="9:16",
            idempotency_key="guard-test-1",
            required_product_name="星云便携双层钛杯",  # type: ignore[call-arg]
        )

    ok = VideoGenerationRequest(
        model="minimax-video-h3",
        prompt="[Product: 星云便携双层钛杯] Show the product clearly.",
        duration_seconds=4,
        resolution="768P",
        aspect_ratio="9:16",
        idempotency_key="guard-test-2",
        required_product_name="星云便携双层钛杯",  # type: ignore[call-arg]
    )
    assert "required_product_name" not in ok.model_dump()


def test_consistency_attaches_product_image_or_falls_back_with_reason() -> None:
    """Item 1: reference-capable models attach product image; others fall back cleanly with reason."""
    img = "https://cdn.example.test/products/nebula-titanium-cup.jpg"

    h3 = resolve_shot_video_request(
        model="minimax-video-h3",
        duration_seconds=4,
        resolution="768P",
        aspect_ratio="9:16",
        product_primary_image_url=img,  # type: ignore[call-arg]
    )
    assert h3.reference_image_urls == (img,)
    assert h3.mode == "reference_images"
    assert h3.fallback_reason is None  # type: ignore[attr-defined]

    k3 = resolve_shot_video_request(
        model="kling-video-v3",
        duration_seconds=5,
        resolution="720p",
        aspect_ratio="9:16",
        product_primary_image_url=img,  # type: ignore[call-arg]
    )
    assert k3.reference_image_urls == ()
    assert k3.first_frame_url == img
    assert k3.mode == "first_frame"
    assert k3.fallback_reason is not None  # type: ignore[attr-defined]


def test_reframe_fit_mode_and_filter_helpers() -> None:
    """Item 3: opposite orientations select blur_pad; same-orientation and square keep crop."""
    from app.domain.video.aspect_ratio import (
        build_subtitle_force_style,
        build_video_fit_filter,
        resolve_reframe_fit_mode,
    )

    assert (
        resolve_reframe_fit_mode(
            source_width=720, source_height=1280, target_width=1280, target_height=720
        )
        == "blur_pad"
    )
    assert (
        resolve_reframe_fit_mode(
            source_width=1280, source_height=720, target_width=720, target_height=1280
        )
        == "blur_pad"
    )
    assert (
        resolve_reframe_fit_mode(
            source_width=720, source_height=1280, target_width=720, target_height=900
        )
        == "crop"
    )
    assert (
        resolve_reframe_fit_mode(
            source_width=1280, source_height=720, target_width=960, target_height=720
        )
        == "crop"
    )
    assert (
        resolve_reframe_fit_mode(
            source_width=720, source_height=1280, target_width=720, target_height=720
        )
        == "crop"
    )

    vf = build_video_fit_filter(width=1280, height=720, fit_mode="blur_pad")
    assert "split=2[bg][fg]" in vf
    assert "gblur=sigma=20" in vf
    assert "overlay=(W-w)/2:(H-h)/2" in vf

    style_land = build_subtitle_force_style(font_name="Noto Sans CJK SC", width=1280, height=720)
    style_port = build_subtitle_force_style(font_name="Noto Sans CJK SC", width=720, height=1280)
    assert "FontSize=20" in style_land
    assert "FontSize=18" in style_port


def test_subject_spec_excludes_unconfirmed_excluded_and_prohibited_claims() -> None:
    """Item 1: appearance lock only uses confirmed/locked facts and drops excluded/prohibited text."""
    from app.domain.video.subject_prompt import (
        build_product_appearance_lock,
        build_product_subject_spec,
        compose_bound_video_prompt,
    )

    product_id = uuid4()
    snapshot = ProductSnapshot.create(
        source_id=product_id,
        title="星云便携双层钛杯",
        description="全网最低 Guaranteed cheapest 保证不烫手",
        category_path=("户外饮具", "保温杯"),
        images=("/api/v1/uploads/local-only/file",),
        price_amount=Decimal("299.00"),
        price_currency="CNY",
    )
    confirmed = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="material",
        claim="纯钛双层真空结构",
        value={},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="纯钛双层真空结构",
        confidence=Decimal(1),
    ).transition_to(FactStatus.CONFIRMED)
    proposed = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="feature",
        claim="未确认卖点不应出现",
        value={},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="未确认",
        confidence=Decimal(1),
    )
    excluded = ProductFact.create(
        snapshot_id=snapshot.id,
        claim_type="feature",
        claim="已排除卖点不应出现",
        value={},
        evidence_kind="user_assertion",
        evidence_locator="manual-form",
        evidence_excerpt="排除",
        confidence=Decimal(1),
    ).transition_to(FactStatus.CONFIRMED)

    spec = build_product_subject_spec(
        snapshot=snapshot,
        selected_facts=[confirmed, proposed, excluded],
        excluded_facts={excluded.id: excluded},
        is_bound=True,
    )
    assert spec is not None
    assert spec.appearance_notes is None
    assert spec.confirmed_specs == ("纯钛双层真空结构",)
    assert spec.primary_image_url is None
    assert spec.image_unavailable_reason == "product_image_url_not_provider_accessible"

    lock = build_product_appearance_lock(spec)
    assert "星云便携双层钛杯" in lock
    assert "纯钛双层真空结构" in lock
    assert "未确认卖点不应出现" not in lock
    assert "已排除卖点不应出现" not in lock
    assert "全网最低" not in lock

    composed = compose_bound_video_prompt(
        base_prompt="Show the product clearly in a clean everyday setting.",
        appearance_lock=lock,
        product_name=spec.product_name,
    )
    # Idempotent prefixing
    assert (
        compose_bound_video_prompt(
            base_prompt=composed,
            appearance_lock=lock,
            product_name=spec.product_name,
        )
        == composed
    )


@pytest.mark.asyncio
async def test_legacy_single_clip_video_executor_injects_subject_and_records_fallback(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 1: VideoProjectStepExecutor._video injects subject, attaches image, and records fallback reason."""
    import hashlib

    from app.application import video_project_executor as vpe_mod
    from app.domain.video.consistency import MODEL_CONSISTENCY_MATRIX, ModelConsistencyCapabilities
    from app.domain.video.contracts import VideoTaskState
    from app.ports.media_intake import DownloadedMedia, MediaProbeResult
    from app.ports.video_provider import VideoSubmission, VideoTaskStatus

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(vpe_mod, "ensure_paid_calls_enabled", _allow_paid)

    captured_requests: list[VideoGenerationRequest] = []
    recorded_events: list[dict[str, Any]] = []
    bundle, facts = _nebula_bundle()
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64

    class _SpyVideo:
        provider_label = "tokenhub"

        async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
            captured_requests.append(request)
            return VideoSubmission(
                provider="tokenhub",
                model=request.model,
                task_id=f"legacy-{len(captured_requests)}",
                state=VideoTaskState.QUEUED,
            )

        async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
            return VideoTaskStatus(
                task_id=submission.task_id,
                state=VideoTaskState.SUCCEEDED,
                output_url="https://cdn.example.test/legacy.mp4",
            )

    class _DummyText:
        provider_label = "fake-text"

    class _FakeIntake:
        async def download(self, url: str, target_dir: Any, **_: Any) -> DownloadedMedia:
            del url
            target_dir.mkdir(parents=True, exist_ok=True)
            out = target_dir / "dl.mp4"
            out.write_bytes(mp4_bytes)
            return DownloadedMedia(
                path=out,
                sha256=hashlib.sha256(mp4_bytes).hexdigest(),
                size_bytes=len(mp4_bytes),
                mime_type="video/mp4",
            )

    class _FakeProbe:
        async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
            del media
            return MediaProbeResult(
                duration_seconds=4.0, width=768, height=1344, video_codec="h264", has_audio=False
            )

    class _NoopAssembler:
        pass

    class _SpyJournal:
        async def reserve_video_submit(self, *args: Any, **kwargs: Any) -> Any:
            del args, kwargs

            class _Res:
                attempt_id = None
                kind = "submit"
                submission = None

            return _Res()

        async def record_submitted(self, *args: Any, **kwargs: Any) -> None:
            return None

        async def record_provider_completed(
            self, project_id: Any, step_key: str, payload: dict[str, Any]
        ) -> None:
            del project_id, step_key
            recorded_events.append(payload)

    executor = VideoProjectStepExecutor(
        text_provider=_DummyText(),  # type: ignore[arg-type]
        video_provider=_SpyVideo(),  # type: ignore[arg-type]
        intake=_FakeIntake(),  # type: ignore[arg-type]
        probe=_FakeProbe(),  # type: ignore[arg-type]
        assembler=_NoopAssembler(),  # type: ignore[arg-type]
        journal=_SpyJournal(),  # type: ignore[arg-type]
        output_root=tmp_path,
        poll_interval_seconds=0.01,
    )
    import base64

    clean_png = make_synthetic_png(32, 32, bg_rgb=(250, 248, 245))
    clean_sha = hashlib.sha256(clean_png).hexdigest()
    clean_data_uri = "data:image/png;base64," + base64.b64encode(clean_png).decode("ascii")

    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Legacy bound test",
        brief={
            "product_name": "星云便携双层钛杯",
            "selling_points": [facts[0].claim],
            "usage_scene": "通勤办公",
            "tone": "factual",
            "duration_seconds": 4,
            "aspect_ratio": "9:16",
            "product_image_hygiene": [
                {
                    "original_sha256": "a" * 64,
                    "cleaned_sha256": clean_sha,
                    "grade": "CLEAN_RAW",
                    "cleaned_image_url": clean_data_uri,
                    "claim_free_attested_by": "test-reviewer",
                    "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                }
            ],
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(f.id for f in facts),
    )
    step = next(s for s in project.steps if s.key is StepKey.SEEDANCE_CLIPS)

    out1 = await executor._video(project, step, fact_bundle=bundle)
    assert "星云便携双层钛杯" in captured_requests[0].prompt
    assert captured_requests[0].reference_image_urls == [clean_data_uri]
    assert out1["data"]["consistency_mode"] == "reference_images"
    assert out1["data"]["reference_image_fallback_reason"] is None

    # Now simulate a model that supports neither reference images nor first_frame -> text_only + reason
    orig_caps = MODEL_CONSISTENCY_MATRIX["minimax-video-h3"]
    monkeypatch.setitem(
        MODEL_CONSISTENCY_MATRIX,
        "minimax-video-h3",
        ModelConsistencyCapabilities(
            model_id="minimax-video-h3",
            supports_first_frame=False,
            supports_last_frame=False,
            supports_reference_images=False,
            frames_and_refs_mutually_exclusive=True,
            max_reference_images=0,
            supports_seed=False,
            supports_native_audio=True,
            supports_motion_control=False,
        ),
    )
    out2 = await executor._video(project, step, fact_bundle=bundle)
    assert orig_caps.model_id == "minimax-video-h3"
    assert captured_requests[1].reference_image_urls == []
    assert captured_requests[1].first_frame_url is None
    assert out2["data"]["consistency_mode"] == "text_only"
    assert "does_not_support_reference_images" in str(
        out2["data"]["reference_image_fallback_reason"]
    )
    assert "reference_image_urls" in out2["data"]["degraded_fields"]
    assert recorded_events[-1]["reference_image_fallback_reason"] == out2["data"][
        "reference_image_fallback_reason"
    ]


@pytest.mark.asyncio
async def test_item5_verbatim_voiceover_prompt_and_schema_and_paraphrase_rejected(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 5: scripts/storyboards system prompts & JSON schemas enforce verbatim single-claim voiceover."""
    from app.application import video_project_executor as vpe_mod

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(vpe_mod, "ensure_paid_calls_enabled", _allow_paid)

    captured: list[tuple[StepKey, str, dict[str, Any] | None]] = []
    bundle, facts = _nebula_bundle()
    target = facts[1]

    class _SpyTextProvider:
        provider_label = "fake-text"

        async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
            captured.append((current_step, request.system_prompt, request.json_schema))
            if current_step is StepKey.SCRIPTS:
                content = (
                    f'{{"voiceover":"{target.claim}","shots":[{{"index":1,"duration_seconds":5.0,'
                    f'"visual":"cup","voiceover":"{target.claim}","product_claims":["{target.claim}"],'
                    f'"supported_fact_ids":["{target.id}"]}}],"summary":"ok","items":[],"notes":""}}'
                )
            else:
                content = (
                    f'{{"shots":[{{"index":1,"duration_seconds":5.0,"visual":"cup",'
                    f'"voiceover":"{target.claim}","on_screen_text":"{target.claim}",'
                    f'"camera":"static","product_claims":["{target.claim}"],'
                    f'"supported_fact_ids":["{target.id}"]}}],"notes":""}}'
                )
            return TextGenerationResult(
                model="deepseek-v4.1-flash",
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
        title="钛杯测试",
        brief={
            "product_name": "星云便携双层钛杯",
            "selling_points": [f.claim for f in facts],
            "usage_scene": "通勤办公",
            "tone": "factual",
            "duration_seconds": 5,
        },
        product_id=bundle.product_id,
        fact_snapshot_id=bundle.snapshot.id,
        fact_binding_mode=FactBindingMode.BOUND,
        selected_fact_ids=tuple(f.id for f in facts),
    )
    for step_key in (StepKey.SCRIPTS, StepKey.STORYBOARDS):
        current_step = step_key
        step = next(s for s in project.steps if s.key is step_key)
        await executor._text(project, step, fact_bundle=bundle)

    assert len(captured) == 2
    for step_key, sys_prompt, schema in captured:
        assert "不得改写" in sys_prompt or "without paraphrasing" in sys_prompt.lower()
        assert "合并" in sys_prompt
        assert "缩写" in sys_prompt
        assert "正例" in sys_prompt and "反例" in sys_prompt
        assert schema is not None
        vo_prop = schema["properties"]["shots"]["items"]["properties"]["voiceover"]
        assert "product_claims" in str(vo_prop.get("description", "")), (
            f"{step_key.value} schema voiceover missing product_claims description: {vo_prop!r}"
        )

    # V1 run4 exact paraphrased/merged voiceover MUST still be rejected.
    paraphrased = "纯钛双层，轻180克，保温12小时。"
    res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": paraphrased,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "1:1商品直拍",
                    "voiceover": paraphrased,
                    "product_claims": [f.claim for f in facts],
                    "supported_fact_ids": [str(f.id) for f in facts],
                }
            ],
            "summary": "ok",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert res.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in res.findings)

    tts_res = validate_voiceover_for_tts(
        voiceover_text=paraphrased,
        upstream_claims=[{"fact_id": str(f.id), "claim_text": f.claim} for f in facts],
        bundle=bundle,
    )
    assert tts_res.passed is False
    assert any(f.rule_id == "FACT_RENDER_MISMATCH" for f in tts_res.findings)


def test_item6_prohibited_words_block_consumer_visible_and_warn_internal_notes() -> None:
    """Item 6: internal planning notes (items/summary/notes) only warn; consumer-visible fields block."""
    from app.domain.video.fact_gate import validate_exempt_text_output

    bundle, facts = _nebula_bundle()
    target = facts[1]

    # Exact V1 run4 internal note containing "保证" must NOT block.
    ok_res = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": target.claim,
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "星云便携双层钛杯置于办公桌面",
                    "voiceover": target.claim,
                    "product_claims": [target.claim],
                    "supported_fact_ids": [str(target.id)],
                }
            ],
            "summary": "保证构图简洁清晰",
            "items": [
                "主视觉：星云便携双层钛杯居中置于办公桌面",
                "文案主线：仅使用已确认卖点",
                "文案排布：主标题突出产品名",
                "视觉重点：以单图承载全部信息，画面留白保证文字可读，避免堆叠过多元素",
            ],
            "notes": "内部拍摄说明：保证光线柔和",
        },
        bundle=bundle,
    )
    assert ok_res.passed is True, ok_res.findings
    assert ok_res.findings == ()
    warn_paths = {w.path: w.rule_id for w in ok_res.warnings}  # type: ignore[attr-defined]
    assert warn_paths.get("items[3]") == "CLAIM_GUARANTEE"
    assert warn_paths.get("summary") == "CLAIM_GUARANTEE"
    assert warn_paths.get("notes") == "CLAIM_GUARANTEE"

    # Exempt FAST_DRAFT also warns on internal notes and blocks on consumer prompt.
    exempt_warn = validate_exempt_text_output(
        step_key=StepKey.FAST_DRAFT,
        data={"prompt": "简洁杯体展示", "items": ["画面留白保证文字可读"]},
    )
    assert exempt_warn.passed is True
    assert any(w.path == "items[0]" and w.rule_id == "CLAIM_GUARANTEE" for w in exempt_warn.warnings)  # type: ignore[attr-defined]

    # Consumer-visible fields MUST still block.
    blocked_vo = validate_script_step_output(
        step_key=StepKey.SCRIPTS,
        data={
            "voiceover": "保证12小时保温",
            "shots": [
                {
                    "index": 1,
                    "duration_seconds": 5.0,
                    "visual": "星云便携双层钛杯置于办公桌面",
                    "voiceover": "保证12小时保温",
                    "product_claims": [target.claim],
                    "supported_fact_ids": [str(target.id)],
                }
            ],
            "summary": "",
            "items": [],
            "notes": "",
        },
        bundle=bundle,
    )
    assert blocked_vo.passed is False
    assert any(f.rule_id == "CLAIM_GUARANTEE" and f.path == "shots[0].voiceover" for f in blocked_vo.findings)

    for field_name, bad_payload in (
        ("on_screen_text", {"shots": [{"index": 1, "duration_seconds": 5.0, "visual": "cup", "voiceover": target.claim, "on_screen_text": "保证12小时保温", "product_claims": [target.claim], "supported_fact_ids": [str(target.id)]}]}),
        ("titles[0]", {"voiceover": target.claim, "titles": ["全网最低钛杯"], "shots": [{"index": 1, "duration_seconds": 5.0, "visual": "cup", "voiceover": target.claim, "product_claims": [target.claim], "supported_fact_ids": [str(target.id)]}]}),
        ("tags[0]", {"voiceover": target.claim, "tags": ["全网最低"], "shots": [{"index": 1, "duration_seconds": 5.0, "visual": "cup", "voiceover": target.claim, "product_claims": [target.claim], "supported_fact_ids": [str(target.id)]}]}),
    ):
        res_bad = validate_script_step_output(
            step_key=StepKey.STORYBOARDS if field_name == "on_screen_text" else StepKey.SCRIPTS,
            data=bad_payload,
            bundle=bundle,
        )
        assert res_bad.passed is False, f"{field_name} should be blocked"
        assert any(field_name in f.path for f in res_bad.findings), res_bad.findings
