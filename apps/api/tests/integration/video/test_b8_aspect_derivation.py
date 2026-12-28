"""B8 integration tests: async multi-aspect derivation, tenant storage paths, delivery & real regenerate."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.application.aspect_derivation import (
    AspectDerivationError,
    derive_aspect_ratios,
    execute_aspect_reframe_project,
    list_derived_projects,
)
from app.application.points_ledger import PointsLedgerService
from app.application.tenant_quotas import TenantQuotaService
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.contracts import video_route
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_quality import MediaQualityResult
from app.ports.tenant_quota import QuotaExceededError, TenantQuotaOverrideCommand
from app.settings import settings
from tests.integration.api.test_studio_b3_contracts import _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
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
            duration_seconds=15.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


class _PassingQualityProbe:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-16.0,
            max_volume_db=-2.0,
            silence_seconds=0.0,
            black_seconds=0.0,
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
    proj_dir = tmp_path / tenant_project_relative_prefix(SYNTHETIC_TEST_TENANT_ID, project.id)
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
            model=video_route(SceneKey.FAST_MODE).primary,
            resolution="540p",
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


async def test_crop_reframe_async_tenant_path_and_deliverable_via_http(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Items #10 & #11: HTTP/service only reserves & enqueues; worker writes tenants/{tid}/{child}/final.mp4
    and settles 20 cr; delivery-envelope and artifact routes both return 200.
    """
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, _provider, sid, _csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    source, raw_clip, final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9", "1:1"],
        mode="crop_reframe",
        crop_anchor="top",
        output_root=tmp_path,
    )
    await db_session.commit()
    assert len(derived) == 2

    # At request return time: NO FFmpeg has run, projects are `running` with 20 cr reserved (0 settled).
    for item in derived:
        assert item.status == "running"
        assert item.credits_charged == 0
        assert item.estimated_credits == 20
        assert len(item.outbox_ids) == 1
        summary = await PointsLedgerRepository(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).get_project_summary(item.project_id)
        assert summary.credits_reserved_active == 20
        assert summary.credits_settled == 0

    # Execute both async crop_reframe jobs via worker helper outside any tenant lock.
    spy = _SpyAssembler()
    for item, (exp_w, exp_h) in zip(derived, [(1280, 720), (720, 720)], strict=True):
        completed = await execute_aspect_reframe_project(
            factory,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            child_project_id=item.project_id,
            output_root=tmp_path,
            assembler=spy,
            quality_probe=_PassingQualityProbe(),
        )
        assert completed is not None
        assert completed.status is VideoProjectStatus.COMPLETED
        summary = await PointsLedgerRepository(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).get_project_summary(item.project_id)
        assert summary.credits_settled == 20
        assert summary.credits_reserved_active == 0
        out_data = next(
            st.output["data"]
            for st in completed.steps
            if st.key is StepKey.ASSEMBLE_FINAL and isinstance(st.output, dict)
        )
        assert out_data["storage_path"].startswith(
            f"tenants/{SYNTHETIC_TEST_TENANT_ID}/{item.project_id}/"
        )
        assert (out_data["width"], out_data["height"]) == (exp_w, exp_h)

    assert len(spy.requests) == 2
    for req in spy.requests:
        assert req.clips == (raw_clip.resolve(),)
        assert final_mp4.resolve() not in req.clips
        assert req.fit_mode == "crop"
        assert req.crop_anchor == "top"
        assert req.subtitles_path is not None and req.subtitles_path.is_file()
        assert "304 stainless steel liner" in req.subtitles_path.read_text(encoding="utf-8")

    # Verify HTTP delivery envelope & artifact download succeed (Item #10).
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        for item in derived:
            r_env = await client.get(
                f"/api/v1/video-projects/{item.project_id}/delivery-envelope",
                cookies=cookies,
            )
            assert r_env.status_code == 200, r_env.text
            assert r_env.json()["source_project_id"] == str(item.project_id)
            r_art = await client.get(
                f"/api/v1/video-projects/{item.project_id}/artifact",
                cookies=cookies,
            )
            assert r_art.status_code == 200, r_art.text
            assert r_art.content.startswith(b"derived:")

    listing = await list_derived_projects(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, source_project_id=source.id
    )
    assert {r["aspect_ratio"] for r in listing} == {"16:9", "1:1"}


async def test_parent_waiver_blocks_derivation_and_child_delivery(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Q1 lineage: waiving parent blocks derived child delivery AND rejects new derivation."""
    source, _raw_clip, _final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9"],
        mode="crop_reframe",
        output_root=tmp_path,
    )
    child_id = derived[0].project_id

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
            output_root=tmp_path,
        )
    assert exc.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE"


async def test_regenerate_enqueues_shots_reuses_tts_zero_cost_and_honors_quotas(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Item #12: regenerate does NOT fake credits_charged, enqueues cloned shots with routed model,
    and reuses TTS at 0 credits.
    """
    source, _raw_clip, _final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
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
    assert derived[0].status == "running"
    assert derived[0].credits_charged == 0  # NO fake credits_charged at enqueue time!
    assert derived[0].estimated_credits == 375  # 15s * 25 cr/s standard (TTS reused at 0 cr)
    assert len(derived[0].outbox_ids) == 1

    ob = await db_session.scalar(
        select(VideoProjectOutboxEventRecord).where(
            VideoProjectOutboxEventRecord.id == derived[0].outbox_ids[0]
        )
    )
    assert ob is not None
    assert ob.project_id == derived[0].project_id

    s_repo = VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    shots = await s_repo.list_shots(derived[0].project_id)
    assert len(shots) == 1
    assert shots[0].tts_storage_path is not None
    assert shots[0].clip_storage_path is None
    vers = await s_repo.list_project_versions(derived[0].project_id)
    assert vers[0].model == video_route(source.scene).primary
    assert vers[0].tts_storage_path is not None


async def test_i4_crop_reframe_unexpected_put_file_oserror_releases_hold_and_fails_child(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Round 2 I-4: unexpected OSError in object_store.put_file releases 20 cr hold, marks child
    project FAILED with ASPECT_DERIVATION_FAILED, and re-raises for dead-letter visibility.
    """
    class _FailingStore:
        async def put_file(self, _key: str, _path: Path, *, content_type: str = "") -> str:
            raise OSError("disk full")

    source, _raw_clip, _final_mp4 = await _seed_completed_source_project(db_session, tmp_path)
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    derived = await derive_aspect_ratios(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        source_project_id=source.id,
        target_aspect_ratios=["16:9"],
        mode="crop_reframe",
        output_root=tmp_path,
    )
    child_id = derived[0].project_id
    with pytest.raises(OSError, match="disk full"):
        await execute_aspect_reframe_project(
            factory,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            child_project_id=child_id,
            output_root=tmp_path,
            assembler=_SpyAssembler(),
            quality_probe=_PassingQualityProbe(),
            object_store=_FailingStore(),  # type: ignore[arg-type]
        )

    summary = await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get_project_summary(child_id)
    assert summary.credits_reserved_active == 0
    assert summary.credits_released == 20
    assert summary.credits_settled == 0

    child = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(child_id)
    assert child is not None
    assert child.status is VideoProjectStatus.FAILED
    assert child.current_step is not None
    assert child.current_step.error_code == "ASPECT_DERIVATION_FAILED"
