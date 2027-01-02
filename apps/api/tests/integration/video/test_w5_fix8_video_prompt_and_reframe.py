"""W5-FIX8 integration tests: B7 replication subject injection, multi-shot lock, M2/M3b/B8, blur_pad reframe."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.providers.fake_viral_providers import (
    FakeAsrTranscriptionProvider,
    FakeVisualUnderstandingProvider,
)
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.application.aspect_derivation import (
    derive_aspect_ratios,
    execute_aspect_reframe_project,
)
from app.application.products import FactCommand, ProductService
from app.application.storyboard_reviews import StoryboardReviewService
from app.application.video_batches import create_batch
from app.application.video_project_facts import verify_bound_facts_for_update
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import (
    ShotCreateInput,
    VideoShotService,
)
from app.application.viral_replication import ViralReplicationService
from app.application.viral_replication_executor import ViralReplicationExecutor
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.products.entities import FactStatus
from app.domain.video.asset_hygiene import make_synthetic_png
from app.domain.video.contracts import VideoTaskState, video_route
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.domain.viral_replication.rights import CURRENT_RIGHTS_POLICY_VERSION
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)
from app.ports.viral_replication import SceneAnalysisResult, SceneCut, TranscriptSegment
from app.settings import settings

_MINIMAL_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 128
_PRODUCT_NAME = "星云便携双层钛杯"
_PRODUCT_IMAGE = "https://cdn.example.test/products/nebula-titanium-cup.jpg"
_CLEAN_PNG_BYTES = make_synthetic_png(32, 32, bg_rgb=(250, 248, 245))
_CLEAN_PNG_SHA256 = hashlib.sha256(_CLEAN_PNG_BYTES).hexdigest()
_CLEAN_PRODUCT_IMAGE_URI = (
    "data:image/png;base64," + base64.b64encode(_CLEAN_PNG_BYTES).decode("ascii")
)
_CLAIMS = (
    "纯钛双层真空结构",
    "12小时长效保温保冷",
    "整杯仅重180克轻便随行",
)


class _SpyVideoProvider:
    provider_label = "tokenhub"

    def __init__(self) -> None:
        self.requests: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.requests.append(request)
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"spy-task-{len(self.requests)}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://cdn.example.test/out/{submission.task_id}.mp4",
        )


class _FakeIntake:
    async def download(self, url: str, target_dir: Path, **_: object) -> DownloadedMedia:
        del url
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / "downloaded.mp4"
        out.write_bytes(_MINIMAL_MP4)
        return DownloadedMedia(
            path=out,
            sha256=hashlib.sha256(_MINIMAL_MP4).hexdigest(),
            size_bytes=len(_MINIMAL_MP4),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        del media
        return MediaProbeResult(
            duration_seconds=5.0,
            width=768,
            height=1344,
            has_audio=False,
            video_codec="h264",
        )


class _SpyAssembler:
    def __init__(self) -> None:
        self.requests: list[MediaAssemblyRequest] = []

    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = f"derived:{request.width}x{request.height}:{request.fit_mode}".encode()
        request.output_path.write_bytes(payload)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            duration_seconds=15.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


class _PassQuality:
    async def measure(self, _path: Path) -> MediaQualityResult:
        return MediaQualityResult(
            mean_volume_db=-16.0,
            max_volume_db=-2.0,
            silence_seconds=0.0,
            black_seconds=0.0,
            has_audio=True,
        )


class _FakeSceneDetector:
    async def analyze_media(
        self, source: Path, *, duration_seconds: float | None = None
    ) -> SceneAnalysisResult:
        del source
        dur = duration_seconds if (duration_seconds and duration_seconds > 0) else 9.0
        return SceneAnalysisResult(
            duration_seconds=dur,
            cuts=(SceneCut(start_seconds=0.0, end_seconds=dur, degraded=True),),
            degraded=True,
            frame_dhashes=("0f0f0f0f0f0f0f0f",),
            audio_fingerprint=(0.5, 0.5),
            has_audio=True,
        )


async def _seed_tenant(session: AsyncSession) -> UUID:
    tid = uuid4()
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'organization', :name, 'active')"
        ),
        {"id": tid, "name": f"W5-FIX8 {tid.hex[:8]}"},
    )
    bind_session_tenant(session, tid)
    await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(50_000)
    return tid


async def _seed_nebula_product(session: AsyncSession, *, tenant_id: UUID) -> tuple[UUID, UUID, list[UUID]]:
    with tenant_scope(tenant_id):
        svc = ProductService(session)
        view = await svc.create_manual_product(
            title=_PRODUCT_NAME,
            description="双层真空杯体，通勤便携设计",
            category_path=("户外饮具", "保温杯"),
            images=(_PRODUCT_IMAGE,),
            price_amount=Decimal("299.00"),
            price_currency="CNY",
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim=claim,
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual-form",
                    evidence_excerpt=claim,
                    confidence=Decimal(1),
                )
                for claim in _CLAIMS
            ],
        )
        confirmed_ids: list[UUID] = []
        for fact in view.facts:
            updated = await svc.transition_fact(
                view.product_id, fact.id, FactStatus.CONFIRMED
            )
            confirmed_ids.append(updated.id)
        return view.product_id, view.snapshot.id, confirmed_ids


def _attested_hygiene(url: str | None = None) -> list[dict[str, str]]:
    del url
    return [
        {
            "original_sha256": "a" * 64,
            "cleaned_sha256": _CLEAN_PNG_SHA256,
            "grade": "CLEAN_RAW",
            "cleaned_image_url": _CLEAN_PRODUCT_IMAGE_URI,
            "claim_free_attested_by": "test-reviewer",
            "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
        }
    ]


def _make_shot_executor(
    *,
    factory: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
    output_root: Path,
    video_provider: _SpyVideoProvider,
) -> VideoShotExecutor:
    async def _fact_loader(project: VideoProject):
        async with factory() as s:
            bind_session_tenant(s, tenant_id)
            return await verify_bound_facts_for_update(s, project)

    return VideoShotExecutor(
        session_factory=factory,
        video_provider=video_provider,
        intake=_FakeIntake(),  # type: ignore[arg-type]
        probe=_FakeProbe(),  # type: ignore[arg-type]
        assembler=_SpyAssembler(),  # type: ignore[arg-type]
        journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
        output_root=output_root,
        poll_interval_seconds=0.01,
        max_polls=5,
        requeue_on_poll_pending=False,
        tenant_id=tenant_id,
        fact_loader=_fact_loader,
    )


@pytest.mark.asyncio
async def test_b7_viral_replication_injects_product_identity_and_reference_image(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item 1 red-light: V1 B7 replication must inject product name, specs, and primary image."""
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)

    tid = await _seed_tenant(db_session)
    product_id, _snap_id, fact_ids = await _seed_nebula_product(db_session, tenant_id=tid)

    upload_id = uuid4()
    obj_key = f"tenants/{tid}/uploads/{upload_id}/ref.mp4"
    ref_path = tmp_path / obj_key
    ref_path.parent.mkdir(parents=True, exist_ok=True)
    ref_path.write_bytes(_MINIMAL_MP4)
    now = datetime.now(UTC)
    db_session.add(
        DirectUploadRecord(
            id=upload_id,
            tenant_id=tid,
            object_key=obj_key,
            filename="ref.mp4",
            declared_content_type="video/mp4",
            declared_size_bytes=len(_MINIMAL_MP4),
            max_size_bytes=1024 * 1024,
            purpose="reference_video",
            storage_backend="local",
            signature_nonce=uuid4().hex,
            status="verified",
            actual_size_bytes=len(_MINIMAL_MP4),
            verified_mime_type="video/mp4",
            sha256=hashlib.sha256(_MINIMAL_MP4).hexdigest(),
            duration_seconds=9.0,
            expires_at=now + timedelta(minutes=15),
            verified_at=now,
            purge_after=now + timedelta(days=7),
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()

    with tenant_scope(tid):
        vr_svc = ViralReplicationService(db_session, tenant_id=tid)
        job = await vr_svc.create_job(
            reference_upload_id=upload_id,
            product_id=product_id,
            target_duration_seconds=15,
            aspect_ratio="9:16",
            language="zh-CN",
            rights_declaration_input={
                "accepted": True,
                "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
                "scope": "analysis_only",
            },
            created_by_user_id="tester",
            idempotency_key=f"vr-{upload_id}",
        )
        await vr_svc.request_decompose(job_id=job.id, actor_user_id="tester")
        vr_exec = ViralReplicationExecutor(
            db_session,
            tenant_id=tid,
            output_root=tmp_path,
            scene_detector=_FakeSceneDetector(),
            asr_provider=FakeAsrTranscriptionProvider(
                fixtures_by_sha256={
                    hashlib.sha256(_MINIMAL_MP4).hexdigest(): [
                        TranscriptSegment(start_seconds=0.0, end_seconds=9.0, text="这是一段参考视频话术内容测试")
                    ]
                }
            ),
            visual_provider=FakeVisualUnderstandingProvider(),
        )
        assert await vr_exec.execute_decompose(job.id) == "decomposed"
        await vr_svc.freeze_contract(
            job_id=job.id,
            product_id=product_id,
            selected_fact_ids=fact_ids,
            excluded_fact_ids=[],
            primary_mechanism="proof-demonstration",
            selected_component="proof_device",
            actor_user_id="tester",
        )
        await vr_svc.request_adapt(job_id=job.id)
        assert await vr_exec.execute_adapt(job.id) == "adapted"
        job_row = await vr_svc.get_job(job.id)
        assert job_row.storyboard_version_id is not None
        await StoryboardReviewService(db_session).approve(
            storyboard_id=job_row.storyboard_version_id,
            decision="approved",
            reason="approved for test",
            operation_key=f"approve-{job.id}",
        )
        created = await vr_svc.create_project_from_replicated_storyboard(
            job_id=job.id, created_by_user_id="tester"
        )
        p_repo_b7 = VideoProjectRepository(db_session, tenant_id=tid)
        await p_repo_b7.update_brief_fields(
            created.video_project_id,
            {"product_image_hygiene": _attested_hygiene(_PRODUCT_IMAGE)},
            updated_at=now,
        )
        shot_svc = VideoShotService(db_session, tenant_id=tid)
        shots = await shot_svc.list_shots(created.video_project_id)
        assert shots
        dispatch = await shot_svc.dispatch_shot_generation(
            created.video_project_id,
            shots[0].id,
            model="minimax-video-h3",
            resolution="768P",
            aspect_ratio="9:16",
        )
        await db_session.commit()

        factory = async_sessionmaker(
            db_session.bind,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        spy = _SpyVideoProvider()
        shot_exec = _make_shot_executor(
            factory=factory, tenant_id=tid, output_root=tmp_path, video_provider=spy
        )
        await shot_exec.execute_shot_version(
            created.video_project_id, dispatch.version.id, tenant_id=tid
        )

    assert len(spy.requests) == 1
    req = spy.requests[0]
    assert _PRODUCT_NAME in req.prompt, f"Product name missing from B7 prompt: {req.prompt!r}"
    assert any(c in req.prompt for c in _CLAIMS), f"No confirmed spec in B7 prompt: {req.prompt!r}"
    assert req.reference_image_urls == [_CLEAN_PRODUCT_IMAGE_URI], (
        f"Expected attested primary product reference image, got {req.reference_image_urls!r}"
    )


@pytest.mark.asyncio
async def test_multishot_appearance_lock_across_3_shots_m2_regen_and_m3b_regen(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item 4: 3-shot project, M2 single-shot regen, and M3b regenerate share identical appearance lock & image."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)

    tid = await _seed_tenant(db_session)
    product_id, snap_id, fact_ids = await _seed_nebula_product(db_session, tenant_id=tid)
    now = datetime.now(UTC)

    with tenant_scope(tid):
        p_repo = VideoProjectRepository(db_session, tenant_id=tid)
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="钛杯三镜一致性",
            brief={
                "product_name": _PRODUCT_NAME,
                "selling_points": list(_CLAIMS),
                "usage_scene": "通勤办公",
                "tone": "factual",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "product_image_hygiene": _attested_hygiene(_PRODUCT_IMAGE),
            },
            now=now,
            product_id=product_id,
            fact_snapshot_id=snap_id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=tuple(fact_ids),
            target_duration_seconds=15,
            sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        )
        await p_repo.add(project)
        shot_svc = VideoShotService(db_session, tenant_id=tid)
        shots = []
        for idx, visual in enumerate(
            ("Desk wide shot", "Hand holding cup macro", "Commute bag insert"), start=1
        ):
            shots.append(
                await shot_svc.create_shot(
                    project.id,
                    ShotCreateInput(
                        visual_prompt=visual,
                        voiceover_text="",
                        caption_text=_CLAIMS[idx - 1],
                        duration_seconds=5,
                        bound_fact_ids=(fact_ids[idx - 1],),
                    ),
                )
            )

        ver_ids = []
        for s in shots:
            d = await shot_svc.dispatch_shot_generation(
                project.id, s.id, model="minimax-video-h3", resolution="768P", aspect_ratio="9:16"
            )
            ver_ids.append(d.version.id)
        await db_session.commit()

        factory = async_sessionmaker(
            db_session.bind,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        spy = _SpyVideoProvider()
        shot_exec = _make_shot_executor(
            factory=factory, tenant_id=tid, output_root=tmp_path, video_provider=spy
        )
        for vid in ver_ids:
            await shot_exec.execute_shot_version(project.id, vid, tenant_id=tid)

        assert len(spy.requests) == 3
        lock_prefixes = [r.prompt.split("] ", 1)[0] + "]" for r in spy.requests]
        assert len(set(lock_prefixes)) == 1, f"Inconsistent lock prefixes: {lock_prefixes!r}"
        expected_lock = lock_prefixes[0]
        assert _PRODUCT_NAME in expected_lock
        for r in spy.requests:
            assert r.reference_image_urls == [_CLEAN_PRODUCT_IMAGE_URI]
        persisted_vers = [
            await VideoShotRepository(db_session, tenant_id=tid).get_shot_version(vid)
            for vid in ver_ids
        ]
        assert all(v is not None and v.consistency_mode == "reference_images" for v in persisted_vers)

        # M2 single-shot regenerate on shot 2
        m2 = await shot_svc.dispatch_shot_generation(
            project.id,
            shots[1].id,
            model="minimax-video-h3",
            resolution="768P",
            aspect_ratio="9:16",
            regenerate_reason="improve framing",
        )
        await db_session.commit()
        await shot_exec.execute_shot_version(project.id, m2.version.id, tenant_id=tid)
        assert spy.requests[-1].prompt.startswith(expected_lock)
        assert spy.requests[-1].reference_image_urls == [_CLEAN_PRODUCT_IMAGE_URI]

        # Mark project completed to run M3b regenerate derivation
        cur = await p_repo.get(project.id)
        assert cur is not None
        completed_steps = tuple(
            replace(
                st,
                status=VideoStepStatus.COMPLETED,
                started_at=now,
                finished_at=now,
                output={"step": st.key.value, "data": {}},
            )
            for st in cur.steps
        )
        await p_repo.save(
            replace(
                cur,
                status=VideoProjectStatus.COMPLETED,
                steps=completed_steps,
                current_step_index=len(completed_steps) - 1,
                revision=cur.revision + 1,
            )
        )
        derived = await derive_aspect_ratios(
            db_session,
            tenant_id=tid,
            source_project_id=project.id,
            target_aspect_ratios=["16:9"],
            mode="regenerate",
            output_root=tmp_path,
        )
        assert len(derived) == 1
        child_id = derived[0].project_id
        assert child_id is not None
        child_shots = await VideoShotRepository(db_session, tenant_id=tid).list_shots(child_id)
        assert child_shots and child_shots[0].current_version_id is not None
        await db_session.commit()

        await shot_exec.execute_shot_version(
            child_id, child_shots[0].current_version_id, tenant_id=tid
        )
        assert spy.requests[-1].prompt.startswith(expected_lock)
        assert spy.requests[-1].reference_image_urls == [_CLEAN_PRODUCT_IMAGE_URI]


@pytest.mark.asyncio
async def test_b8_batch_variant_includes_product_name_and_reference_image(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item 1: B8 batch variant video request includes snapshot title, appearance lock, and product image."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)

    tid = await _seed_tenant(db_session)
    product_id, _snap_id, fact_ids = await _seed_nebula_product(db_session, tenant_id=tid)
    with tenant_scope(tid):
        batch = await create_batch(
            db_session,
            tenant_id=tid,
            product_id=product_id,
            title="周末促销批次",
            target_duration_seconds=15,
            variants=[
                {
                    "hook": _CLAIMS[0],
                    "style": "clean_studio",
                    "aspect_ratio": "9:16",
                    "selected_fact_ids": [str(fact_ids[0])],
                }
            ],
            auto_start=True,
        )
        child_id = UUID(batch["variants"][0]["project_id"])
        await VideoProjectRepository(db_session, tenant_id=tid).update_brief_fields(
            child_id,
            {"product_image_hygiene": _attested_hygiene(_PRODUCT_IMAGE)},
            updated_at=datetime.now(UTC),
        )
        shots = await VideoShotRepository(db_session, tenant_id=tid).list_shots(child_id)
        assert shots and shots[0].current_version_id is not None
        await db_session.commit()

        factory = async_sessionmaker(
            db_session.bind,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        spy = _SpyVideoProvider()
        shot_exec = _make_shot_executor(
            factory=factory, tenant_id=tid, output_root=tmp_path, video_provider=spy
        )
        await shot_exec.execute_shot_version(
            child_id, shots[0].current_version_id, tenant_id=tid
        )
        assert len(spy.requests) == 1
        assert _PRODUCT_NAME in spy.requests[0].prompt
        assert spy.requests[0].reference_image_urls == [_CLEAN_PRODUCT_IMAGE_URI]


@pytest.mark.asyncio
async def test_aspect_reframe_uses_blur_pad_for_opposite_orientation_and_crop_otherwise(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item 3: opposite orientation (9:16<->16:9) uses blur_pad; same/square (9:16->1:1) stays crop."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = await _seed_tenant(db_session)
    now = datetime.now(UTC)

    with tenant_scope(tid):
        p_repo = VideoProjectRepository(db_session, tenant_id=tid)
        s_repo = VideoShotRepository(db_session, tenant_id=tid)
        for src_ratio, tgt_ratio, expected_fit in (
            ("9:16", "16:9", "blur_pad"),
            ("16:9", "9:16", "blur_pad"),
            ("9:16", "1:1", "crop"),
        ):
            src = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title=f"Reframe {src_ratio}->{tgt_ratio}",
                brief={"prompt": "Cup", "aspect_ratio": src_ratio, "duration_seconds": 15},
                now=now,
                fact_binding_mode=FactBindingMode.EXEMPT,
                target_duration_seconds=15,
                sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
            )
            proj_dir = tmp_path / tenant_project_relative_prefix(tid, src.id)
            raw_clip = proj_dir / "shots" / "raw.mp4"
            raw_clip.parent.mkdir(parents=True, exist_ok=True)
            raw_clip.write_bytes(_MINIMAL_MP4)
            rel = str(raw_clip.relative_to(tmp_path))
            steps = tuple(
                replace(
                    st,
                    status=VideoStepStatus.COMPLETED,
                    started_at=now,
                    finished_at=now,
                    output={"step": st.key.value, "data": {"storage_path": rel}},
                )
                for st in src.steps
            )
            await p_repo.add(
                replace(
                    src,
                    status=VideoProjectStatus.COMPLETED,
                    steps=steps,
                    current_step_index=len(steps) - 1,
                )
            )
            shot_id = uuid4()
            ver_id = uuid4()
            await s_repo.add_shot(
                VideoShot(
                    id=shot_id,
                    project_id=src.id,
                    position=1,
                    visual_prompt="Cup",
                    voiceover_text="Cup",
                    caption_text="Cup",
                    duration_seconds=15,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(),
                    status=ShotStatus.SUCCEEDED,
                    current_version_id=None,
                    current_version_number=1,
                    invalidated_downstream=False,
                    clip_storage_path=rel,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s_repo.create_shot_version(
                VideoShotVersion(
                    id=ver_id,
                    shot_id=shot_id,
                    project_id=src.id,
                    version_number=1,
                    status=ShotStatus.SUCCEEDED,
                    prompt_snapshot="Cup",
                    voiceover_snapshot="Cup",
                    caption_snapshot="Cup",
                    duration_seconds=15,
                    requested_provider_duration_seconds=15,
                    bound_fact_ids_snapshot=(),
                    model=video_route(SceneKey.FAST_MODE).primary,
                    resolution="540p",
                    aspect_ratio=src_ratio,
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest="b" * 64,
                    idempotency_key=f"rf:{shot_id}:v1",
                    keyframe_storage_path=None,
                    keyframe_sha256=None,
                    clip_storage_path=rel,
                    clip_sha256=hashlib.sha256(_MINIMAL_MP4).hexdigest(),
                    clip_duration_seconds=5.0,
                    tts_storage_path=None,
                    tts_sha256=None,
                    tts_duration_seconds=None,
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
            await s_repo.update_shot(src.id, shot_id, values={"current_version_id": ver_id})
            derived = await derive_aspect_ratios(
                db_session,
                tenant_id=tid,
                source_project_id=src.id,
                target_aspect_ratios=[tgt_ratio],
                mode="crop_reframe",
                output_root=tmp_path,
            )
            await db_session.commit()
            factory = async_sessionmaker(
                db_session.bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            spy = _SpyAssembler()
            await execute_aspect_reframe_project(
                factory,
                tenant_id=tid,
                child_project_id=derived[0].project_id,  # type: ignore[arg-type]
                output_root=tmp_path,
                assembler=spy,
                quality_probe=_PassQuality(),
            )
            assert len(spy.requests) == 1
            assert spy.requests[0].fit_mode == expected_fit, (
                f"{src_ratio}->{tgt_ratio}: expected {expected_fit}, got {spy.requests[0].fit_mode}"
            )
