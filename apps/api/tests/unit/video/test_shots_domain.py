"""Unit tests for B2 shot domain invariants, fixed multi-shot caps, and cancel guards."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.video.budget import MAX_SHOTS_BY_TARGET_DURATION, BudgetLimits
from app.domain.video.projects import (
    FactBindingMode,
    ProjectCancelledError,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import (
    LEGACY_SINGLE_CLIP_SHOT_NAMESPACE,
    ShotDurationInvalidError,
    ShotDurationSumMismatchError,
    ShotStatus,
    StudioProjectStatus,
    TransitionType,
    VideoShot,
    VoiceoverTooLongError,
    compute_multishot_timeline,
    derive_studio_project_status,
    estimate_voiceover_duration_seconds,
    legacy_single_clip_shot_id,
    max_shots_for_target_duration,
    project_legacy_single_clip_shot,
    shot_version_idempotency_key,
    validate_shot_duration,
    validate_shot_voiceover_duration,
    validate_transition_duration,
)

REPO_ROOT = Path(__file__).resolve().parents[5]


def _make_shot(
    project_id,
    position: int,
    duration: int,
    *,
    transition: TransitionType = TransitionType.NONE,
    transition_duration: float = 0.0,
    status: ShotStatus = ShotStatus.PENDING,
) -> VideoShot:
    now = datetime.now(UTC)
    return VideoShot(
        id=uuid4(),
        project_id=project_id,
        position=position,
        visual_prompt=f"shot {position}",
        voiceover_text="",
        caption_text="",
        duration_seconds=duration,
        transition_type=transition,
        transition_duration_seconds=transition_duration,
        bound_fact_ids=(),
        status=status,
        current_version_id=None,
        current_version_number=0,
        invalidated_downstream=False,
        created_at=now,
        updated_at=now,
    )


def test_fixed_multi_shot_budget_caps_and_price_cards() -> None:
    assert MAX_SHOTS_BY_TARGET_DURATION == {15: 6, 30: 12}
    caps_15 = BudgetLimits.for_multi_shot(target_duration_seconds=15)
    caps_30 = BudgetLimits.for_multi_shot(target_duration_seconds=30)
    assert caps_15.max_images == 12
    assert caps_15.max_video_seconds == 42.0
    assert caps_15.max_tts_characters == 2000
    assert caps_15.max_paid_submits == 38
    assert caps_15.max_credits == 1500

    assert caps_30.max_images == 24
    assert caps_30.max_video_seconds == 84.0
    assert caps_30.max_tts_characters == 2400
    assert caps_30.max_paid_submits == 74
    assert caps_30.max_credits == 3000

    # Zero remains strictly forbidden (never lifted by multi-shot scaling).
    zero_base = BudgetLimits(
        max_images=0,
        max_video_seconds=0.0,
        max_tts_characters=0,
        max_paid_submits=0,
        max_credits=0,
    )
    zero_15 = BudgetLimits.for_multi_shot(target_duration_seconds=15, base=zero_base)
    assert zero_15.max_images == 0
    assert zero_15.max_video_seconds == 0.0
    assert zero_15.max_tts_characters == 0
    assert zero_15.max_paid_submits == 0
    assert zero_15.max_credits == 0

    with pytest.raises(ValueError):
        BudgetLimits.for_multi_shot(target_duration_seconds=20)

    # Verify 15s and 30s projects fit 2 full passes against synthetic price cards v1/v2.
    price_cards = json.loads(
        (REPO_ROOT / "apps/api/app/domain/billing/synthetic_price_cards.json").read_text(
            encoding="utf-8"
        )
    )
    assert len(price_cards["cards"]) >= 2
    for target, caps in ((15, caps_15), (30, caps_30)):
        m = max_shots_for_target_duration(target)
        # 5x3s on H3 (rounded to 4s each = 20s) + regen = 40s <= 42s
        assert 2 * (target + m) <= caps.max_video_seconds


def test_shot_duration_and_transition_validation() -> None:
    for valid in (1, 3, 5, 10, 15):
        assert validate_shot_duration(valid) == valid
    for invalid in (0, -1, 16, True, 3.5):  # type: ignore[arg-type]
        with pytest.raises(ShotDurationInvalidError):
            validate_shot_duration(invalid)

    assert validate_transition_duration(TransitionType.NONE, 0.8) == 0.0
    assert (
        validate_transition_duration(
            TransitionType.DISSOLVE, 0.5, left_shot_seconds=3, right_shot_seconds=3
        )
        == 0.5
    )
    with pytest.raises(ShotDurationInvalidError):
        validate_transition_duration(TransitionType.FADE, 0.1)
    with pytest.raises(ShotDurationInvalidError):
        validate_transition_duration(
            TransitionType.FADE, 0.8, left_shot_seconds=1, right_shot_seconds=3
        )


def test_voiceover_preflight_zh_and_en() -> None:
    assert estimate_voiceover_duration_seconds("") == 0.0
    zh_ok = "这款随行杯恒温十二小时"
    assert validate_shot_voiceover_duration(zh_ok, duration_seconds=3, language="zh-CN") > 0
    zh_too_long = "这是一段非常非常长的中文口播文案，内容包含大量卖点介绍、使用场景说明、材质细节讲解以及优惠促销提醒，显然不可能在短短三秒钟内清晰完整地朗读完毕。"
    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(zh_too_long, duration_seconds=3, language="zh-CN")

    en_ok = "Keep drinks warm for twelve hours"
    assert validate_shot_voiceover_duration(en_ok, duration_seconds=3, language="en-US") > 0
    en_too_long = " ".join(["word"] * 25)
    with pytest.raises(VoiceoverTooLongError):
        validate_shot_voiceover_duration(en_too_long, duration_seconds=3, language="en-US")


def test_multishot_timeline_xfade_compensation_and_sum_mismatch() -> None:
    pid = uuid4()
    shots = [
        _make_shot(pid, 1, 3, transition=TransitionType.DISSOLVE, transition_duration=0.5),
        _make_shot(pid, 2, 3, transition=TransitionType.FADE, transition_duration=0.5),
        _make_shot(pid, 3, 4, transition=TransitionType.NONE, transition_duration=0.0),
        _make_shot(pid, 4, 5, transition=TransitionType.NONE, transition_duration=0.0),
    ]
    windows = compute_multishot_timeline(shots, target_duration_seconds=15)
    assert len(windows) == 4
    assert windows[0].start_seconds == 0.0
    assert windows[0].end_seconds == 3.0
    assert windows[0].prepared_duration_seconds == 3.25
    assert windows[1].prepared_duration_seconds == 3.5
    assert windows[2].prepared_duration_seconds == 4.25
    assert windows[3].prepared_duration_seconds == 5.0
    assert windows[-1].end_seconds == 15.0

    with pytest.raises(ShotDurationSumMismatchError):
        compute_multishot_timeline(shots, target_duration_seconds=30)


def test_legacy_single_clip_uuid5_and_studio_status_derivation() -> None:
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Legacy Fast",
        brief={"prompt": "A cup on a wooden desk"},
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    virtual_id = legacy_single_clip_shot_id(project.id)
    assert virtual_id != project.id
    assert virtual_id == legacy_single_clip_shot_id(project.id)
    assert LEGACY_SINGLE_CLIP_SHOT_NAMESPACE != project.id

    # Populate a completed seedance_clips step and verify read-only projection.
    steps = list(project.steps)
    for idx, step in enumerate(steps):
        if step.key is StepKey.SEEDANCE_CLIPS:
            steps[idx] = type(step)(
                key=step.key,
                label=step.label,
                gate_after=step.gate_after,
                status=VideoStepStatus.COMPLETED,
                output={"data": {"storage_path": "p/clips/seedance_clips.mp4", "duration_seconds": 4}},
            )
    legacy_proj = type(project)(**{**{f: getattr(project, f) for f in project.__slots__}, "steps": tuple(steps)})
    virtual = project_legacy_single_clip_shot(legacy_proj)
    assert virtual is not None
    assert virtual.id == virtual_id
    assert virtual.is_legacy_single_clip is True
    assert virtual.duration_seconds == 4

    assert derive_studio_project_status(project) is StudioProjectStatus.DRAFT
    assert derive_studio_project_status(project, has_unreconciled=True) is StudioProjectStatus.RECONCILING
    cancelled = project.mark_cancelled()
    assert cancelled.status is VideoProjectStatus.CANCELLED
    assert cancelled.cancelled_at is not None
    assert derive_studio_project_status(cancelled) is StudioProjectStatus.CANCELLED

    # Cancelled projects reject all desktop mutation transitions.
    with pytest.raises(ProjectCancelledError):
        cancelled.start_current_step()
    with pytest.raises(ProjectCancelledError):
        cancelled.skip_current_step("nope")
    with pytest.raises(ProjectCancelledError):
        cancelled.retry_failed_step()
    with pytest.raises(ProjectCancelledError):
        cancelled.approve_current_gate(decision="approve", rationale=None)
    with pytest.raises(ProjectCancelledError):
        cancelled.update_brief({"prompt": "changed"})

    key1 = shot_version_idempotency_key(project.id, "seedance_clips", virtual_id, 1, "a" * 64)
    key2 = shot_version_idempotency_key(project.id, "seedance_clips", virtual_id, 2, "a" * 64)
    assert len(key1) == 48
    assert key1 != key2


def test_provider_duration_preflight_rejects_over_cap_and_base_min_cannot_lower_cap() -> None:
    from app.domain.video.consistency import validate_shots_provider_duration_preflight
    from app.domain.video.shots import ShotBudgetPreflightExceededError

    # Lowering non-zero base limits does NOT lower derived multi-shot hard caps (max(base, derived)).
    lower_base = BudgetLimits(max_video_seconds=10.0, max_credits=100, max_paid_submits=2)
    derived_15 = BudgetLimits.for_multi_shot(target_duration_seconds=15, base=lower_base)
    assert derived_15.max_video_seconds == 42.0
    assert derived_15.max_credits == 1500
    assert derived_15.max_paid_submits == 38

    # 15s project with four 12s shots -> 48s > 42s cap MUST be rejected at preflight (free check).
    with pytest.raises(ShotBudgetPreflightExceededError) as exc_15:
        validate_shots_provider_duration_preflight(
            (12, 12, 12, 12),
            scene=SceneKey.S1_PRODUCT_DIRECT,
            target_duration_seconds=15,
            model_id="minimax-video-h3",
        )
    assert exc_15.value.code == "SHOT_PROVIDER_DURATION_EXCEEDS_CAP"

    # 30s project with twelve 8s shots -> 96s > 84s cap MUST be rejected at preflight.
    with pytest.raises(ShotBudgetPreflightExceededError):
        validate_shots_provider_duration_preflight(
            (8,) * 12,
            scene=SceneKey.S1_PRODUCT_DIRECT,
            target_duration_seconds=30,
            model_id="minimax-video-h3",
        )

    # Balanced 15s 5x3s on H3 (rounded to 4s each = 20s <= 42s) passes preflight.
    total = validate_shots_provider_duration_preflight(
        (3,) * 5,
        scene=SceneKey.S1_PRODUCT_DIRECT,
        target_duration_seconds=15,
        model_id="minimax-video-h3",
    )
    assert total == 20
