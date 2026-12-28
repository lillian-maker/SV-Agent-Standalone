"""B8 integration tests: multi-aspect-ratio derivation, raw-clip recompose & lineage waivers."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.aspect_derivation import (
    AspectDerivationError,
    derive_aspect_ratios,
    list_derived_projects,
)
from app.application.points_ledger import PointsLedgerService
from app.application.tenant_quotas import TenantQuotaService
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.tenant_quota import QuotaExceededError, TenantQuotaOverrideCommand
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _SpyAssembler:
    """Records exact inputs handed to compose() so we prove raw clips (never final.mp4) are used."""

    def __init__(self) -> None:
        self.requests: list[MediaAssemblyRequest] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        content = f"derived:{request.width}x{request.height}:{request.crop_anchor}".encode()
        request.output_path.write_bytes(content)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            duration_seconds=5.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


async def _seed_completed_source_project(
    db_session: AsyncSession,
    tmp_path: Path,
    *,
    aspect_ratio: str = "9:16",
) -> tuple[VideoProject, Path, Path]:
    now = datetime.now(UTC)
    p_repo = VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    s_repo = VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)

    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Source Vertical Video",
        brief={"prompt": "Portable cup demo", "aspect_ratio": aspect_ratio, "duration_seconds": 15},
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    proj_dir = tmp_path / str(SYNTHETIC_TEST_TENANT_ID) / str(project.id)
    raw_clip = proj_dir / "shots" / "raw_clip_1.mp4"
    raw_vo = proj_dir / "shots" / "raw_vo_1.mp3"
    final_mp4 = proj_dir / "final.mp4"
    raw_clip.parent.mkdir(parents=True, exist_ok=True)
    raw_clip.write_bytes(b"RAW-CLIP-NO-SUBTITLES")
    raw_vo.write_bytes(b"RAW-VO")
    final_mp4.write_bytes(b"BAKED-FINAL-WITH-SUBTITLES")

    final_sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()
    final_rel = str(final_mp4.relative_to(tmp_path))
    clip_rel = str(raw_clip.relative_to(tmp_path))
    vo_rel = str(raw_vo.relative_to(tmp_path))

    completed_steps = tuple(
        replace(
            st,
            status=VideoStepStatus.COMPLETED,
            started_at=now,
            finished_at=now,
            output=(
                {"step": "assemble_final", "data": {"storage_path": final_rel, "sha256": final_sha}}
                if st.key is StepKey.ASSEMBLE_FINAL
                else {"step": st.key.value, "data": {}}
            ),
        )
        for st in project.steps
    )
    project = replace(
        project,
        status=VideoProjectStatus.COMPLETED,
        steps=completed_steps,
        current_step_index=len(completed_steps) - 1,
    )
    await p_repo.add(project)

    shot_id = uuid4()
    ver_id = uuid4()
    await s_repo.add_shot(
        VideoShot(
            id=shot_id,
            project_id=project.id,
            position=1,
            visual_prompt="cup close-up",
            voiceover_text="304 stainless steel liner",
            caption_text="304 stainless steel liner",
            duration_seconds=15,
            transition_type=TransitionType.NONE,
            transition_duration_seconds=0.0,
            bound_fact_ids=(),
            status=ShotStatus.SUCCEEDED,
            current_version_id=None,
            current_version_number=1,
            invalidated_downstream=False,
            clip_storage_path=clip_rel,
            tts_storage_path=vo_rel,
            created_at=now,
            updated_at=now,
        )
    )
    await s_repo.create_shot_version(
        VideoShotVersion(
            id=ver_id,
            shot_id=shot_id,
            project_id=project.id,
            version_number=1,
            status=ShotStatus.SUCCEEDED,
            prompt_snapshot="cup close-up",
            voiceover_snapshot="304 stainless steel liner",
            caption_snapshot="304 stainless steel liner",
            duration_seconds=15,
            requested_provider_duration_seconds=15,
            bound_fact_ids_snapshot=(),
            model="seedance-default",
            resolution="720x1280",
            aspect_ratio=aspect_ratio,
            seed=None,
            consistency_mode="text_only",
            degraded_fields=(),
            input_digest="a" * 64,
            idempotency_key=f"src:{shot_id}:v1",
            keyframe_storage_path=None,
            keyframe_sha256=None,
            clip_storage_path=clip_rel,
            clip_sha256=hashlib.sha256(b"RAW-CLIP-NO-SUBTITLES").hexdigest(),
            clip_duration_seconds=5.0,
            tts_storage_path=vo_rel,
            tts_sha256=hashlib.sha256(b"RAW-VO").hexdigest(),
            tts_duration_seconds=4.0,
            credits_reserved=0,
            credits_settled=0,
            credits_released=0,
            error_code=None,
            error_detail=None,
            regenerate_reason=None,
            created_at=now,
            updated_at=now,
        )
    )
    await s_repo.update_shot(project.id, shot_id, values={"current_version_id": ver_id})
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    await db_session.flush()
    return project, raw_clip, final_mp4


async def test_crop_reframe_uses_raw_clips_charges_20cr_and_creates_child_lineage(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Q1=A & M1=A: crop_reframe re-composes from raw clips, re-burns SRT, charges 20 cr/export."""
    source, raw_clip, final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    spy = _SpyAssembler()

    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9", "1:1"],
        mode="crop_reframe",
        crop_anchor="top",
        assembler=spy,
        output_root=tmp_path,
    )
    assert len(derived) == 2
    assert len(spy.requests) == 2

    for item, req, (exp_w, exp_h) in zip(
        derived, spy.requests, [(1280, 720), (720, 720)], strict=True
    ):
        assert item.parent_project_id == source.id
        assert item.credits_charged == 20
        assert item.sell_price_card_version == DEFAULT_B8_SELL_PRICE_CARD_VERSION
        assert (item.width, item.height) == (exp_w, exp_h)
        # MUST compose from raw shot clip, NEVER baked final.mp4!
        assert req.clips == (raw_clip.resolve(),)
        assert final_mp4.resolve() not in req.clips
        assert req.fit_mode == "crop"
        assert req.crop_anchor == "top"
        assert req.subtitles_path is not None and req.subtitles_path.is_file()
        assert "304 stainless steel liner" in req.subtitles_path.read_text(encoding="utf-8")

    listing = await list_derived_projects(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, source_project_id=source.id
    )
    assert {r["aspect_ratio"] for r in listing} == {"16:9", "1:1"}


async def test_parent_waiver_blocks_derivation_and_child_delivery(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Q1 lineage: waiving parent blocks derived child delivery AND rejects new derivation."""
    source, _raw_clip, _final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    spy = _SpyAssembler()
    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9"],
        mode="crop_reframe",
        assembler=spy,
        output_root=tmp_path,
    )
    child_id = derived[0].project_id

    # Seed a settled ledger entry on source and waive it.
    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    res_id = uuid4()
    await ledger.reserve_sell(
        reservation_id=res_id,
        idempotency_key=f"src-res:{source.id}",
        scope_type="video_project",
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        project_id=source.id,
        aspect_ratio="16:9",
    )
    await ledger.settle(
        reservation_id=res_id,
        actual_units={"exports": 1},
        outcome="succeeded",
    )
    source_sha = next(
        s.output["data"]["sha256"]
        for s in source.steps
        if s.key is StepKey.ASSEMBLE_FINAL and isinstance(s.output, dict)
    )
    await ledger.waive_single_reservation(
        res_id,
        reason_code="WAIVER_TECH_REVIEW_FAILED",
        metadata={"assembled_sha256": source_sha},
    )

    assert await ledger.is_project_artifact_blocked(source.id) is True
    assert await ledger.is_project_artifact_blocked(child_id) is True

    with pytest.raises(AspectDerivationError) as exc:
        await derive_aspect_ratios(
            db_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            source_project_id=source.id,
            target_aspect_ratios=["1:1"],
            mode="crop_reframe",
            assembler=spy,
            output_root=tmp_path,
        )
    assert exc.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE"


async def test_regenerate_reuses_tts_zero_cost_and_counts_against_quotas(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Q1 & M1: regenerate clones shots with reused TTS (0 cr) and enforces quota concurrency."""
    source, _raw_clip, _final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    # Tighten concurrent project cap to 1 via append-only override; deriving 2 ratios must fail.
    await TenantQuotaService(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=1, reason="b8-test"),
        actor_id="ops-test",
        actor_channel="ops_cli",
    )
    with pytest.raises(QuotaExceededError) as q_exc:
        await derive_aspect_ratios(
            db_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            source_project_id=source.id,
            target_aspect_ratios=["16:9", "1:1"],
            mode="regenerate",
            output_root=tmp_path,
        )
    assert q_exc.value.code == "CONCURRENT_PROJECT_LIMIT_REACHED"

    # Widen cap to 5 and derive 16:9 in regenerate mode.
    await TenantQuotaService(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=5, reason="b8-test-widen"),
        actor_id="ops-test",
        actor_channel="ops_cli",
    )
    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9"],
        mode="regenerate",
        output_root=tmp_path,
    )
    assert len(derived) == 1
    # 15 seconds * 25 cr/sec standard = 375 cr (TTS reused at 0 cr!)
    assert derived[0].credits_charged == 375
    shots = await VideoShotRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_shots(derived[0].project_id)
    assert len(shots) == 1
    assert shots[0].tts_storage_path is not None
    assert shots[0].clip_storage_path is None
