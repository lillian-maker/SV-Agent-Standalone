"""B8 integration tests: batch expansion, shared video+TTS execution, queueing, pause/resume & delivery."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.batch_quota_models import BatchSharedArtifactRecord, VideoBatchRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.points_ledger import PointsLedgerService
from app.application.products import FactCommand, ProductService
from app.application.tenant_quotas import TenantQuotaService
from app.application.video_batches import (
    VideoBatchError,
    acquire_or_reuse_shared_artifact,
    cancel_batch,
    complete_shared_artifact,
    compute_shared_artifact_digest,
    create_batch,
    estimate_batch,
    expand_variant_specs,
    handoff_or_cancel_owned_shared_artifacts,
    pause_batch_insufficient_credits,
    resume_batch,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.products.entities import FactStatus
from app.domain.video.contracts import video_route
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.tenant_quota import TenantQuotaOverrideCommand
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderError,
    VideoSubmission,
    VideoTaskState,
    VideoTaskStatus,
)
from app.settings import settings
from tests.integration.api.test_studio_b3_contracts import _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _FakeVideoProvider:
    provider_label = "tokenhub"

    def __init__(self, *, fail_first_pre_accept: bool = False) -> None:
        self.submit_calls = 0
        self.fail_first_pre_accept = fail_first_pre_accept

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submit_calls += 1
        if self.fail_first_pre_accept and self.submit_calls == 1:
            raise VideoProviderError(
                "Simulated pre-accept failure",
                submit_outcome="not_accepted",
            )
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"vid-{self.submit_calls}-{uuid4().hex[:8]}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.invalid/clip.mp4",
        )


class _FakeTtsProvider:
    provider_label = "tencent_mps"

    def __init__(self) -> None:
        self.synth_calls = 0

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.synth_calls += 1
        return TtsResult(
            model=request.model,
            audio=b"fake-tts-audio-bytes",
            mime_type="audio/mpeg",
            duration_seconds=4.0,
        )


class _FakeIntake:
    async def download(self, _url: str, dest: Path) -> DownloadedMedia:
        data = b"fake-video-clip-bytes"
        out_file = dest / "downloaded.mp4" if dest.is_dir() or not dest.suffix else dest
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(data)
        return DownloadedMedia(
            path=out_file,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


class _FakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        data = b"fake-batch-final-mp4"
        request.output_path.write_bytes(data)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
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


async def _seed_confirmed_product(
    db_session: AsyncSession, *, credit_limit: int = 50_000
) -> tuple[UUID, list[UUID]]:
    svc = ProductService(db_session)
    view = await svc.create_manual_product(
        title="B8 Travel Mug",
        description="Vacuum insulated travel mug",
        category_path=("home", "drinkware"),
        images=(),
        price_amount=None,
        price_currency=None,
        facts=[
            FactCommand(
                claim_type="feature",
                claim="304 stainless steel liner",
                value={},
                evidence_kind="user_assertion",
                evidence_locator="test",
                evidence_excerpt="304 stainless steel liner",
                confidence=Decimal(1),
            ),
            FactCommand(
                claim_type="feature",
                claim="Keeps hot for 6 hours",
                value={},
                evidence_kind="user_assertion",
                evidence_locator="test",
                evidence_excerpt="Keeps hot for 6 hours",
                confidence=Decimal(1),
            ),
        ],
    )
    fids: list[UUID] = []
    for fact in view.facts:
        await svc.transition_fact(view.product_id, fact.id, FactStatus.CONFIRMED)
        fids.append(fact.id)
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(credit_limit)
    return view.product_id, fids


def _make_executor(
    factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    video_provider: _FakeVideoProvider,
    tts_provider: _FakeTtsProvider,
) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=video_provider,
        tts_provider=tts_provider,
        tts_model="tts-l1-v3",
        default_voice_id="voice-warm-zh-1",
        intake=_FakeIntake(),
        probe=_FakeProbe(),
        assembler=_FakeAssembler(),
        journal=DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID),
        output_root=tmp_path,
        quality_probe=_PassingQualityProbe(),
        requeue_on_poll_pending=False,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
    )


def test_input_digest_sensitive_to_every_generation_field() -> None:
    """Coordinator Q2: changing ANY single generation field changes input_digest (no sharing)."""
    base_video = {
        "prompt": "mug on wooden desk",
        "model": "minimax-video-h3",
        "provider": "tokenhub",
        "resolution": "768P",
        "aspect_ratio": "9:16",
        "duration_seconds": 5,
        "seed": 42,
        "style": "clean",
        "keyframe_digest": "abc",
        "camera_motion": "pan_right",
    }
    base_digest = compute_shared_artifact_digest("video_clip", base_video)
    for key, alt in (
        ("prompt", "mug on marble desk"),
        ("model", "kling-video-v4"),
        ("provider", "other"),
        ("resolution", "2K"),
        ("aspect_ratio", "16:9"),
        ("duration_seconds", 10),
        ("seed", 43),
        ("style", "warm"),
        ("keyframe_digest", "xyz"),
        ("camera_motion", "zoom_in"),
    ):
        mutated = dict(base_video)
        mutated[key] = alt
        assert compute_shared_artifact_digest("video_clip", mutated) != base_digest, key

    base_tts = {
        "voiceover_text": "hello world",
        "voice_id": "v1",
        "tts_speed": "1.00",
        "language": "zh-CN",
        "tts_model": "tts-l1-v3",
        "provider": "tencent_mps",
    }
    base_tts_digest = compute_shared_artifact_digest("tts", base_tts)
    for key, alt in (
        ("voiceover_text", "hello world!"),
        ("voice_id", "v2"),
        ("tts_speed", "1.20"),
        ("language", "en-US"),
        ("tts_model", "tts-2"),
        ("provider", "other"),
    ):
        mutated = dict(base_tts)
        mutated[key] = alt
        assert compute_shared_artifact_digest("tts", mutated) != base_tts_digest, key


async def test_30s_batch_creates_six_shots_using_routed_model(
    db_session: AsyncSession,
) -> None:
    """Item #17: 30s batch creates 6×5s shots (total 30s) using routed model (not seedance-default)."""
    product_id, fids = await _seed_confirmed_product(db_session)
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="30s Batch",
        target_duration_seconds=30,
        variants=[
            {
                "label": "v1",
                "hook": "Opening hook",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
        ],
        auto_start=False,
    )
    proj_id = UUID(detail["variants"][0]["project_id"])
    s_repo = VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    shots = await s_repo.list_shots(proj_id)
    assert len(shots) == 6
    assert sum(s.duration_seconds for s in shots) == 30
    vers = await s_repo.list_project_versions(proj_id)
    expected_model = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    assert all(v.model == expected_model and v.model != "seedance-default" for v in vers)


async def test_five_variant_batch_queues_respecting_concurrent_project_limit(
    db_session: AsyncSession,
) -> None:
    """Item #6: with max_concurrent_projects=2, 5-variant batch starts only 2 RUNNING & 3 DRAFT."""
    product_id, fids = await _seed_confirmed_product(db_session)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    # Offset by any pre-existing committed running rows (e.g. test_worker_reliability.py).
    baseline_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=baseline_active + 2, reason="cap 2"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    variants = [
        {
            "label": f"v{i}",
            "hook": f"Hook {i}",
            "selected_fact_ids": fids[:1],
            "style": "clean",
            "aspect_ratio": "9:16",
        }
        for i in range(1, 6)
    ]
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="Queued 5 Batch",
        target_duration_seconds=15,
        variants=variants,
        auto_start=True,
    )
    statuses = [v["status"] for v in detail["variants"]]
    assert statuses.count("running") == 2, statuses
    assert statuses.count("draft") == 3, statuses

    # Queued DRAFT variants occupy 0 active project slots, so active increases by exactly 2.
    snap = await q_svc.get_usage_snapshot()
    assert snap.active_projects == baseline_active + 2


async def test_batch_two_variants_shared_tts_end_to_end_exact_settled_and_deliverable(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Items #4, #5 & #7: 2-variant batch sharing TTS (different style -> distinct video, same TTS):
    - Consumer runs first -> waits in PENDING (0 shot slot);
    - Owner succeeds -> wakes Consumer -> Consumer reuses TTS at 0 cr;
    - SUM(settled) == estimate;
    - Auto-assembles both variants to COMPLETED, batch reaches `completed`, HTTP delivery returns 200!
    """
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    app, _provider, sid, _csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async with factory() as s, s.begin():
        product_id, fids = await _seed_confirmed_product(s, credit_limit=50_000)
        q_svc = TenantQuotaService(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        base_active = (await q_svc.get_usage_snapshot()).active_projects
        await q_svc.set_tenant_quota_override(
            TenantQuotaOverrideCommand(
                max_concurrent_projects=base_active + 4,
                reason="ensure headroom past leaked rows from prior committed tests",
            ),
            actor_id="ops",
            actor_channel="ops_cli",
        )
        # Same hook & facts & voice_id, different style -> distinct video clips, SHARED TTS!
        variants = [
            {"label": "v1", "hook": "Shared Opening", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
            {"label": "v2", "hook": "Shared Opening", "selected_fact_ids": fids[:1], "style": "warm", "aspect_ratio": "9:16"},
        ]
        est = await estimate_batch(
            s,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            product_id=product_id,
            target_duration_seconds=15,
            variants=variants,
        )
        detail = await create_batch(
            s,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            product_id=product_id,
            title="Shared TTS E2E",
            target_duration_seconds=15,
            variants=variants,
            auto_start=True,
        )
    batch_id = UUID(detail["id"])
    estimate = detail["estimated_credits"]
    assert est["gross_credits_without_sharing"] > estimate
    v1_pid = UUID(detail["variants"][0]["project_id"])
    v2_pid = UUID(detail["variants"][1]["project_id"])
    # Resolve actual owner/consumer from shared TTS artifact (UUID sort order may swap v1/v2).
    async with factory() as s:
        sa_tts = await s.scalar(
            select(BatchSharedArtifactRecord)
            .where(
                BatchSharedArtifactRecord.batch_id == batch_id,
                BatchSharedArtifactRecord.artifact_kind == "tts",
                BatchSharedArtifactRecord.shared_across_count == 2,
            )
            .limit(1)
        )
        assert sa_tts is not None
        owner_pid = sa_tts.owner_project_id
        consumer_pid = UUID(sa_tts.consumer_project_ids[0])
        v1_pid, v2_pid = owner_pid, consumer_pid

    vp = _FakeVideoProvider()
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp, tp)

    # Execute Consumer v2's shots FIRST -> video runs, TTS waits in PENDING (0 shot slot)!
    async with factory() as s:
        v2_shots = await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(v2_pid)
        v1_shots = await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(v1_pid)
    for sh in v2_shots:
        assert sh.current_version_id is not None
        res = await ex.execute_shot_version(v2_pid, sh.current_version_id)
        assert res.status is ShotStatus.PENDING
    assert tp.synth_calls == 0  # Consumer did NOT generate TTS!

    # Execute Owner v1's shots -> generates video + TTS and wakes up Consumer v2's shots!
    for sh in v1_shots:
        assert sh.current_version_id is not None
        res = await ex.execute_shot_version(v1_pid, sh.current_version_id)
        assert res.status is ShotStatus.SUCCEEDED
    # 15s with 1 confirmed fact produces 2 unique voiceover texts:
    # shot 1 = "Shared Opening"; shots 2 & 3 = fact[0] (deduplicated across BOTH shots & BOTH variants!).
    assert tp.synth_calls == 2  # Only 2 unique TTS calls across 6 shots (NOT 6!).

    # Verify wake-up outbox rows were created for Consumer v2.
    async with factory() as s:
        wake_count = len(
            (
                await s.scalars(
                    select(VideoProjectOutboxEventRecord).where(
                        VideoProjectOutboxEventRecord.project_id == v2_pid,
                        VideoProjectOutboxEventRecord.event_type
                        == "video_project.shot.dispatch.v1",
                    )
                )
            ).all()
        )
        assert wake_count >= 6  # initial 3 + re-enqueued 3

    # Run Consumer v2's woken shots -> reuses TTS at 0 cr, auto-assembles & finalizes batch!
    for sh in v2_shots:
        assert sh.current_version_id is not None
        res = await ex.execute_shot_version(v2_pid, sh.current_version_id)
        assert res.status is ShotStatus.SUCCEEDED
    assert tp.synth_calls == 2  # Still 2! Consumer reused TTS at 0 credits!

    async with factory() as s:
        batch = await s.scalar(select(VideoBatchRecord).where(VideoBatchRecord.id == batch_id))
        assert batch is not None and batch.status == "completed"
        ledger_repo = PointsLedgerRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        s1 = await ledger_repo.get_project_summary(v1_pid)
        s2 = await ledger_repo.get_project_summary(v2_pid)
        assert int(s1.credits_settled + s2.credits_settled) == estimate, (
            s1.credits_settled,
            s2.credits_settled,
            estimate,
        )

    # Deliverable via HTTP!
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        for pid in (v1_pid, v2_pid):
            r_env = await client.get(f"/api/v1/video-projects/{pid}/delivery-envelope", cookies=cookies)
            assert r_env.status_code == 200, r_env.text
            r_art = await client.get(f"/api/v1/video-projects/{pid}/artifact", cookies=cookies)
            assert r_art.status_code == 200, r_art.text


async def test_owner_shot_failure_hands_off_to_consumer_and_accepted_owner_cancel_does_not_handoff(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Items #4 & #9:
    1) Owner shot fails pre-accept -> shared artifact hands off to Consumer, Consumer generates once.
    2) Owner has accepted provider task then cancels -> NO handoff, NO second charge!
    """
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    # Part 1: pre-accept owner shot failure -> handoff to Consumer v2.
    async with factory() as s, s.begin():
        prod_id, fids = await _seed_confirmed_product(s)
        q_svc = TenantQuotaService(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        base_active = (await q_svc.get_usage_snapshot()).active_projects
        await q_svc.set_tenant_quota_override(
            TenantQuotaOverrideCommand(
                max_concurrent_projects=base_active + 6,
                reason="ensure headroom past leaked rows from prior committed tests",
            ),
            actor_id="ops",
            actor_channel="ops_cli",
        )
        identical = [
            {"label": "v1", "hook": "H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
            {"label": "v2", "hook": "H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        ]
        detail = await create_batch(
            s,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            product_id=prod_id,
            title="Handoff On Shot Failure",
            target_duration_seconds=15,
            variants=identical,
            auto_start=True,
        )
    async with factory() as s:
        sa_v = await s.scalar(
            select(BatchSharedArtifactRecord)
            .where(
                BatchSharedArtifactRecord.batch_id == UUID(detail["id"]),
                BatchSharedArtifactRecord.artifact_kind == "video_clip",
                BatchSharedArtifactRecord.shared_across_count == 2,
            )
            .limit(1)
        )
        assert sa_v is not None
        v1_pid = sa_v.owner_project_id
        v2_pid = UUID(sa_v.consumer_project_ids[0])
        v1_shot1 = (await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(v1_pid))[0]
        v2_shot1 = (await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(v2_pid))[0]
    assert v1_shot1.current_version_id is not None and v2_shot1.current_version_id is not None

    vp_fail = _FakeVideoProvider(fail_first_pre_accept=True)
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp_fail, tp)
    res_fail = await ex.execute_shot_version(v1_pid, v1_shot1.current_version_id)
    assert res_fail.status is ShotStatus.FAILED

    async with factory() as s:
        shared = await s.scalar(
            select(BatchSharedArtifactRecord).where(
                BatchSharedArtifactRecord.batch_id == UUID(detail["id"]),
                BatchSharedArtifactRecord.artifact_kind == "video_clip",
                BatchSharedArtifactRecord.owner_project_id == v2_pid,
            )
        )
        assert shared is not None

    res_v2 = await ex.execute_shot_version(v2_pid, v2_shot1.current_version_id)
    assert res_v2.status is ShotStatus.SUCCEEDED
    assert vp_fail.submit_calls == 2  # 1 failed pre-accept + 1 succeeded by new owner

    # Part 2: Item #9 — Owner has accepted provider task then cancels -> NO handoff!
    async with factory() as s, s.begin():
        detail2 = await create_batch(
            s,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            product_id=prod_id,
            title="Accepted Cancel No Handoff",
            target_duration_seconds=15,
            variants=identical,
            auto_start=True,
        )
    b2_id = UUID(detail2["id"])
    # Resolve actual owner from shared video_clip artifact (UUID sort order may swap variants).
    async with factory() as s, s.begin():
        sa_v_init = await s.scalar(
            select(BatchSharedArtifactRecord)
            .where(
                BatchSharedArtifactRecord.batch_id == b2_id,
                BatchSharedArtifactRecord.artifact_kind == "video_clip",
                BatchSharedArtifactRecord.shared_across_count == 2,
            )
            .limit(1)
        )
        assert sa_v_init is not None
        o_pid = sa_v_init.owner_project_id
        o_shot = (await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(o_pid))[0]
        assert o_shot.current_version_id is not None
        from datetime import UTC, datetime

        now_att = datetime.now(UTC)
        s.add(
            VideoProjectSubmitAttemptRecord(
                id=uuid4(),
                project_id=o_pid,
                shot_id=o_shot.id,
                shot_version_id=o_shot.current_version_id,
                step_key="seedance_clips",
                operation="video",
                input_digest="d" * 64,
                idempotency_key=f"accepted:{o_shot.current_version_id}",
                provider="tokenhub",
                model="minimax-video-h3",
                status="accepted",
                external_task_id="ext-accepted-1",
                created_at=now_att,
                updated_at=now_att,
            )
        )
        await s.flush()
        handoffs = await handoff_or_cancel_owned_shared_artifacts(
            s, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=o_pid
        )
        sa_v = await s.scalar(
            select(BatchSharedArtifactRecord).where(
                BatchSharedArtifactRecord.batch_id == b2_id,
                BatchSharedArtifactRecord.artifact_kind == "video_clip",
                BatchSharedArtifactRecord.owner_shot_version_id == o_shot.current_version_id,
            )
        )
        assert sa_v is not None
        assert sa_v.owner_project_id == o_pid  # NOT handed off!
        assert sa_v.id not in {aid for aid, _ in handoffs}


async def test_insufficient_credits_pauses_batch_without_failing_shot_and_resumes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item #8: insufficient credits pauses batch & reverts shot to PENDING; queued shot
    during pause charges 0 cr; after top-up, resume runs batch to `completed`.
    """
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async with factory() as s, s.begin():
        prod_id, fids = await _seed_confirmed_product(s, credit_limit=50_000)
        detail = await create_batch(
            s,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            product_id=prod_id,
            title="Pause Resume E2E",
            target_duration_seconds=15,
            variants=[
                {"label": "v1", "hook": "H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"}
            ],
            auto_start=True,
        )
        # Drop credit limit below 1 shot cost (125 cr) right before execution.
        await PointsLedgerRepository(
            s, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).set_tenant_synthetic_credit_limit(10)
    batch_id = UUID(detail["id"])
    proj_id = UUID(detail["variants"][0]["project_id"])
    async with factory() as s:
        shots = await VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(proj_id)

    vp = _FakeVideoProvider()
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp, tp)

    # Shot #1 hits INSUFFICIENT_CREDITS -> batch pauses, shot stays PENDING (NOT FAILED!).
    r1 = await ex.execute_shot_version(proj_id, shots[0].current_version_id)  # type: ignore[arg-type]
    assert r1.status is ShotStatus.PENDING
    assert vp.submit_calls == 0

    async with factory() as s:
        batch = await s.scalar(select(VideoBatchRecord).where(VideoBatchRecord.id == batch_id))
        assert batch is not None and batch.status == "paused_insufficient_credits"

    # Already-enqueued shot #2 runs while paused -> 0 charge, 0 submit, stays PENDING!
    r2_paused = await ex.execute_shot_version(proj_id, shots[1].current_version_id)  # type: ignore[arg-type]
    assert r2_paused.status is ShotStatus.PENDING
    assert vp.submit_calls == 0

    # Top up & resume -> runs to `completed`!
    async with factory() as s, s.begin():
        await PointsLedgerRepository(
            s, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).set_tenant_synthetic_credit_limit(50_000)
        resumed = await resume_batch(s, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id)
        assert resumed["status"] == "running"

    for sh in shots:
        assert sh.current_version_id is not None
        res = await ex.execute_shot_version(proj_id, sh.current_version_id)
        assert res.status is ShotStatus.SUCCEEDED

    async with factory() as s:
        batch = await s.scalar(select(VideoBatchRecord).where(VideoBatchRecord.id == batch_id))
        assert batch is not None and batch.status == "completed"


async def test_batch_dedup_pricing_single_owner_handoff_and_waiver_propagation(
    db_session: AsyncSession,
) -> None:
    """M2=A & Q2=A: dedup original price, reuse 0 cr, handoff before success, waiver blocks consumer."""
    product_id, fids = await _seed_confirmed_product(db_session)
    variants = [
        {"label": "v1", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v2", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v3", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "16:9"},
    ]
    est = await estimate_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        target_duration_seconds=15,
        variants=variants,
    )
    assert est["variant_count"] == 3
    assert est["price_card_version"] == DEFAULT_B8_SELL_PRICE_CARD_VERSION
    assert est["shared_savings_credits"] > 0
    assert est["estimated_credits"] < est["gross_credits_without_sharing"]

    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="Travel Mug Launch",
        target_duration_seconds=15,
        variants=variants,
        auto_start=False,
    )
    batch_id = UUID(detail["id"])
    shared_video = await db_session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.batch_id == batch_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
            BatchSharedArtifactRecord.shared_across_count == 2,
        )
        .limit(1)
    )
    assert shared_video is not None
    v1_pid = shared_video.owner_project_id
    v2_pid = UUID(shared_video.consumer_project_ids[0])
    assert v1_pid != v2_pid

    handoffs = await handoff_or_cancel_owned_shared_artifacts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=v1_pid
    )
    assert any(aid == shared_video.id and new_owner == v2_pid for aid, new_owner in handoffs)
    await db_session.refresh(shared_video)
    assert shared_video.owner_project_id == v2_pid
    assert shared_video.status == "pending"

    await complete_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=shared_video.id,
        storage_path="tenants/shared/clip.mp4",
        sha256="b" * 64,
        duration_seconds=5.0,
        credits_charged=125,
    )
    post_handoffs = await handoff_or_cancel_owned_shared_artifacts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=v2_pid
    )
    assert shared_video.id not in {aid for aid, _ in post_handoffs}
    await db_session.refresh(shared_video)
    assert shared_video.status == "succeeded"

    reuse_dec = await acquire_or_reuse_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=shared_video.id,
        project_id=v1_pid,
        shot_id=uuid4(),
        shot_version_id=uuid4(),
    )
    assert reuse_dec.reused is True and reuse_dec.should_generate is False

    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    res_id = uuid4()
    await ledger.reserve_sell(
        reservation_id=res_id,
        idempotency_key=f"owner-waive:{v2_pid}",
        scope_type="video_project",
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        project_id=v2_pid,
        aspect_ratio="9:16",
    )
    await ledger.settle(reservation_id=res_id, actual_units={"exports": 1}, outcome="succeeded")
    v2_rec = await db_session.scalar(select(VideoProjectRecord).where(VideoProjectRecord.id == v2_pid))
    assert v2_rec is not None
    v2_steps = [dict(st) for st in v2_rec.steps]
    for st in v2_steps:
        if st.get("key") == "assemble_final":
            st["status"] = "completed"
            st["output"] = {"step": "assemble_final", "data": {"sha256": "c" * 64}}
    await db_session.execute(
        update(VideoProjectRecord).where(VideoProjectRecord.id == v2_pid).values(steps=v2_steps)
    )
    await db_session.flush()
    await ledger.waive_single_reservation(
        res_id, reason_code="WAIVER_TECH_REVIEW_FAILED", metadata={"assembled_sha256": "c" * 64}
    )
    shared_video.consumer_project_ids = [str(v1_pid)]
    await db_session.flush()
    assert await ledger.is_project_artifact_blocked(v2_pid) is True
    assert await ledger.is_project_artifact_blocked(v1_pid) is True


async def test_batch_pause_resume_and_cancel(db_session: AsyncSession) -> None:
    """Mid-run pause due to insufficient credits -> resume -> cancel lifecycle."""
    product_id, fids = await _seed_confirmed_product(db_session)
    specs = expand_variant_specs(
        hooks=["H1", "H2"],
        fact_subsets=[fids[:1]],
        styles=["minimal"],
        aspect_ratios=["9:16"],
    )
    assert len(specs) == 2

    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="Matrix Batch",
        target_duration_seconds=15,
        hooks=["H1", "H2"],
        fact_subsets=[fids[:1]],
        styles=["minimal"],
        aspect_ratios=["9:16"],
        auto_start=True,
    )
    batch_id = UUID(detail["id"])
    assert detail["status"] == "running"

    with pytest.raises(VideoBatchError) as exc:
        await resume_batch(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id)
    assert exc.value.code == "BATCH_NOT_PAUSED"

    await pause_batch_insufficient_credits(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    resumed = await resume_batch(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    assert resumed["status"] == "running"
    assert resumed["pause_reason"] is None

    cancelled = await cancel_batch(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    assert cancelled["status"] == "cancelled"


async def test_batch_sse_single_lease_and_format_frame(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch SSE enforces max 1 concurrent lease per batch and formats monotonic frames."""
    from datetime import UTC, datetime

    from app.adapters.db.web_session_models import WebSessionRecord
    from app.application.studio_limits import (
        RateLimitExceededError,
        acquire_sse_connection_lease,
        release_sse_connection_lease,
    )
    from app.application.studio_sse import format_batch_sse_frame
    from tests.integration.api.test_studio_b3_contracts import _login_web_client

    _app, _provider, _raw_sid, _csrf = await _login_web_client(db_session, monkeypatch)
    ws = await db_session.scalar(
        select(WebSessionRecord)
        .where(WebSessionRecord.current_tenant_id == SYNTHETIC_TEST_TENANT_ID)
        .order_by(WebSessionRecord.created_at.desc())
        .limit(1)
    )
    assert ws is not None
    sid = ws.id
    now = datetime.now(UTC)

    product_id, fids = await _seed_confirmed_product(db_session)
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="SSE Lease Batch",
        target_duration_seconds=15,
        variants=[
            {
                "label": "v1",
                "hook": "H1",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
        ],
        auto_start=False,
    )
    batch_id = UUID(detail["id"])

    lease1 = await acquire_sse_connection_lease(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        batch_id=batch_id,
        session_id=sid,
        client_ip_hash="a" * 64,
        max_concurrent=5,
        ttl_seconds=30.0,
    )
    with pytest.raises(RateLimitExceededError):
        await acquire_sse_connection_lease(
            db_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            batch_id=batch_id,
            session_id=sid,
            client_ip_hash="a" * 64,
            max_concurrent=5,
            ttl_seconds=30.0,
        )
    await release_sse_connection_lease(
        db_session, lease_id=lease1, tenant_id=SYNTHETIC_TEST_TENANT_ID
    )
    frame = format_batch_sse_frame(
        sequence=1,
        event_type="batch.created",
        batch_id=batch_id,
        occurred_at=now,
        payload={"batch_id": str(batch_id), "status": "pending"},
    )
    assert "id: 1\n" in frame
    assert "event: batch.created\n" in frame
    assert str(batch_id) in frame


async def test_b1_five_variants_worst_case_uuid_and_draft_owner_handoff_completes_without_deadlock(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Round 2 B-1: cap=3, 5 identical variants where consumers acquire while owner is DRAFT.
    Consumer MUST take ownership (and demote old DRAFT owner to consumer) so batch never deadlocks;
    promotion MUST also prioritize owners ahead of consumers deterministically by variant_index.
    """
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    product_id, fids = await _seed_confirmed_product(db_session, credit_limit=50_000)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    base_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=base_active + 3, reason="b1 cap 3"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    variants = [
        {
            "label": f"v{i}",
            "hook": "Shared B1 Hook",
            "selected_fact_ids": fids[:1],
            "style": "clean",
            "aspect_ratio": "9:16",
        }
        for i in range(1, 6)
    ]
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="B1 Deadlock Check",
        target_duration_seconds=15,
        variants=variants,
        auto_start=True,
    )
    batch_id = UUID(detail["id"])

    # Owner MUST be among the promoted RUNNING variants (not stranded in DRAFT).
    sa_v = await db_session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.batch_id == batch_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
        )
        .limit(1)
    )
    assert sa_v is not None
    owner_proj = await db_session.get(VideoProjectRecord, sa_v.owner_project_id)
    assert owner_proj is not None and owner_proj.status == "running"

    # Explicit worst-case: simulate owner forced back to DRAFT while a RUNNING consumer calls acquire.
    consumer_pid: UUID | None = None
    for raw_cid in sa_v.consumer_project_ids or []:
        cand = UUID(str(raw_cid))
        cp = await db_session.get(VideoProjectRecord, cand)
        if cp is not None and cp.status == "running":
            consumer_pid = cand
            break
    assert consumer_pid is not None
    c_shot = (
        await VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(
            consumer_pid
        )
    )[0]
    assert c_shot.current_version_id is not None
    old_owner_pid = sa_v.owner_project_id
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == old_owner_pid)
        .values(status="draft")
    )
    await db_session.flush()
    decision = await acquire_or_reuse_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=sa_v.id,
        project_id=consumer_pid,
        shot_id=c_shot.id,
        shot_version_id=c_shot.current_version_id,
    )
    assert decision.should_generate is True
    assert decision.wait_for_owner is False
    assert decision.handed_off_from == old_owner_pid
    assert str(old_owner_pid) in (sa_v.consumer_project_ids or [])

    # Restore old owner to RUNNING and drive all 5 variants to completed.
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == old_owner_pid)
        .values(status="running")
    )
    await db_session.flush()
    vp = _FakeVideoProvider()
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp, tp)
    for _ in range(10):
        async with factory() as s:
            b_row = await s.get(VideoBatchRecord, batch_id)
            if b_row is not None and b_row.status == "completed":
                break
            running_projs = list(
                (
                    await s.scalars(
                        select(VideoProjectRecord).where(
                            VideoProjectRecord.batch_id == batch_id,
                            VideoProjectRecord.status == "running",
                        )
                    )
                ).all()
            )
            todo: list[tuple[UUID, UUID]] = []
            for rp in running_projs:
                shots = await VideoShotRepository(
                    s, tenant_id=SYNTHETIC_TEST_TENANT_ID
                ).list_shots(rp.id)
                for sh in shots:
                    if sh.status is ShotStatus.PENDING and sh.current_version_id is not None:
                        todo.append((rp.id, sh.current_version_id))
        if not todo:
            break
        for pid, vid in todo:
            await ex.execute_shot_version(pid, vid)

    b_final = await db_session.get(VideoBatchRecord, batch_id, populate_existing=True)
    projs_dbg = list(
        (
            await db_session.scalars(
                select(VideoProjectRecord).where(VideoProjectRecord.batch_id == batch_id)
            )
        ).all()
    )
    assert b_final is not None and b_final.status == "completed", (
        b_final.status if b_final else None,
        [(str(p.id)[:8], p.status, [(sh.position, sh.status.value, sh.clip_storage_path is not None, sh.tts_storage_path is not None) for sh in await VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).list_shots(p.id)]) for p in projs_dbg],
    )


async def test_b2_normal_projects_filling_slots_then_completing_promotes_batch_via_reconciler(
    db_session: AsyncSession,
) -> None:
    """Round 2 B-2: 3 non-batch RUNNING projects occupy all slots -> batch starts 0 variants (all DRAFT);
    after normal projects complete, reconciler promotes DRAFT variants and enqueues shots.
    """
    from app.adapters.db.video_project_repository import VideoProjectRepository
    from app.application.video_batches import reconcile_queued_batch_promotions
    from app.domain.video.projects import FactBindingMode, VideoProject

    product_id, fids = await _seed_confirmed_product(db_session)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    base_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=base_active + 3, reason="b2 cap 3"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    p_repo = VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    normal_ids: list[UUID] = []
    for i in range(3):
        p = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title=f"Normal Blocker {i}",
            brief={"prompt": "normal", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
        ).start_current_step()
        await p_repo.add(p)
        normal_ids.append(p.id)
    await db_session.flush()

    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="B2 Waiting Batch",
        target_duration_seconds=15,
        variants=[
            {
                "label": f"v{i}",
                "hook": f"Hook {i}",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
            for i in range(1, 3)
        ],
        auto_start=True,
    )
    batch_id = UUID(detail["id"])
    assert all(v["status"] == "draft" for v in detail["variants"])

    # Mark the 3 non-batch projects completed (no direct promote call).
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id.in_(normal_ids))
        .values(status="completed")
    )
    await db_session.flush()

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    promoted = await reconcile_queued_batch_promotions(factory)
    assert promoted >= 2

    projs = list(
        (
            await db_session.scalars(
                select(VideoProjectRecord).where(VideoProjectRecord.batch_id == batch_id)
            )
        ).all()
    )
    assert all(p.status == "running" for p in projs)
    outbox_cnt = len(
        list(
            (
                await db_session.scalars(
                    select(VideoProjectOutboxEventRecord).where(
                        VideoProjectOutboxEventRecord.project_id.in_([p.id for p in projs])
                    )
                )
            ).all()
        )
    )
    assert outbox_cnt >= 6


async def test_i2_same_variant_duplicate_voiceover_charges_tts_once_and_reuses_audio(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Round 2 I-2: 30s single variant has duplicate voiceover across shots; owner project MUST NOT
    be listed in its own consumer_project_ids; sibling shots wait and reuse owner TTS (charged once).
    """
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    product_id, fids = await _seed_confirmed_product(db_session, credit_limit=50_000)
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="I2 Same Variant Dedup TTS",
        target_duration_seconds=30,
        variants=[
            {
                "label": "v1",
                "hook": "Unique Intro",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
        ],
        auto_start=True,
    )
    batch_id = UUID(detail["id"])
    pid = UUID(detail["variants"][0]["project_id"])

    tts_shared_rows = list(
        (
            await db_session.scalars(
                select(BatchSharedArtifactRecord).where(
                    BatchSharedArtifactRecord.batch_id == batch_id,
                    BatchSharedArtifactRecord.artifact_kind == "tts",
                )
            )
        ).all()
    )
    # Never add owner project to its own consumer list.
    for row in tts_shared_rows:
        assert str(row.owner_project_id) not in (row.consumer_project_ids or [])

    # Find the shared TTS artifact whose voiceover is repeated across shots 2..6.
    dup_tts = next(r for r in tts_shared_rows if r.owner_shot_id is not None)
    shots = await VideoShotRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_shots(pid)
    # Shots 2..6 all share the same fact voiceover in a 1-fact 30s plan.
    fact_shots = [s for s in shots if s.position >= 2]
    assert len(fact_shots) >= 2
    s_owner = next(s for s in fact_shots if s.id == dup_tts.owner_shot_id) if dup_tts.owner_shot_id in {s.id for s in fact_shots} else fact_shots[0]
    s_sibling = next(s for s in fact_shots if s.id != s_owner.id)
    assert s_owner.current_version_id is not None and s_sibling.current_version_id is not None

    vp = _FakeVideoProvider()
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp, tp)

    # Execute sibling BEFORE owner -> sibling waits PENDING (0 TTS synth calls!).
    r_sib1 = await ex.execute_shot_version(pid, s_sibling.current_version_id)
    assert r_sib1.status is ShotStatus.PENDING
    assert tp.synth_calls == 0

    # Execute owner -> exactly 1 TTS synth call!
    r_own = await ex.execute_shot_version(pid, s_owner.current_version_id)
    assert r_own.status is ShotStatus.SUCCEEDED
    assert tp.synth_calls == 1

    # Execute sibling again -> reuses owner's audio at 0 extra TTS charge!
    r_sib2 = await ex.execute_shot_version(pid, s_sibling.current_version_id)
    assert r_sib2.status is ShotStatus.SUCCEEDED
    assert tp.synth_calls == 1
    assert r_sib2.tts_storage_path == r_own.tts_storage_path
    assert r_sib2.tts_sha256 == r_own.tts_sha256

    tts_settled = sum(
        int(e.credits)
        for e in (
            await PointsLedgerRepository(
                db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
            ).list_project_entries(pid)
        )
        if e.entry_type == "settle" and e.operation == "tts"
    )
    assert tts_settled == 4  # Charged ONCE (4 cr), NOT 8 cr!


async def test_i3_owner_accepted_then_provider_fails_hands_off_to_consumer(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Round 2 I-3a: owner's video submit was accepted, then provider definitively failed & hold released
    -> shared artifact MUST mark failed and hand off to consumer (never stuck PENDING forever).
    """
    from datetime import UTC, datetime

    from app.application.video_batches import fail_and_handoff_shared_artifact

    prod_id, fids = await _seed_confirmed_product(db_session, credit_limit=50_000)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    base_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=base_active + 4, reason="i3a"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    identical = [
        {"label": "v1", "hook": "I3 H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v2", "hook": "I3 H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
    ]
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=prod_id,
        title="I3 Accepted Then Failed",
        target_duration_seconds=15,
        variants=identical,
        auto_start=True,
    )
    b_id = UUID(detail["id"])
    sa_v = await db_session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.batch_id == b_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
            BatchSharedArtifactRecord.shared_across_count == 2,
        )
        .limit(1)
    )
    assert sa_v is not None
    o_pid = sa_v.owner_project_id
    c_pid = UUID(sa_v.consumer_project_ids[0])
    o_ver_id = sa_v.owner_shot_version_id
    assert o_ver_id is not None
    now = datetime.now(UTC)

    # Record accepted attempt that later deterministically FAILED (DB trigger requires attempt terminal).
    db_session.add(
        VideoProjectSubmitAttemptRecord(
            id=uuid4(),
            project_id=o_pid,
            shot_id=sa_v.owner_shot_id,
            shot_version_id=o_ver_id,
            step_key="seedance_clips",
            operation="video",
            input_digest="e" * 64,
            idempotency_key=f"i3a-accepted-fail:{o_ver_id}",
            provider="tokenhub",
            model="minimax-video-h3",
            status="reconciled_not_charged",
            external_task_id="ext-fail-after-accept",
            created_at=now,
            updated_at=now,
        )
    )
    await VideoShotRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).update_shot_version(
        o_ver_id,
        values={"status": ShotStatus.FAILED.value, "error_code": "VIDEO_PROVIDER_FAILED", "finished_at": now},
        updated_at=now,
    )
    await db_session.flush()

    new_owner = await fail_and_handoff_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=sa_v.id,
        failed_project_id=o_pid,
        failed_shot_version_id=o_ver_id,
    )
    assert new_owner == c_pid


async def test_i3_owner_unreconciled_past_timeout_marks_reconciling_and_fails_consumers(
    db_session: AsyncSession,
) -> None:
    """Round 2 I-3b: genuinely unknown owner task past timeout marks artifact reconciling
    and fails waiting consumer shots with SHARED_ARTIFACT_OWNER_TIMEOUT (no infinite PENDING).
    """
    from datetime import UTC, datetime, timedelta

    from app.application.video_batches import reconcile_timed_out_shared_artifacts

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    prod_id, fids = await _seed_confirmed_product(db_session, credit_limit=50_000)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    base_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=base_active + 4, reason="i3b"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    identical = [
        {"label": "v1", "hook": "I3 Timeout H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v2", "hook": "I3 Timeout H", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
    ]
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=prod_id,
        title="I3 Unreconciled Timeout",
        target_duration_seconds=15,
        variants=identical,
        auto_start=True,
    )
    b_id = UUID(detail["id"])
    sa_v = await db_session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.batch_id == b_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
            BatchSharedArtifactRecord.shared_across_count == 2,
        )
        .limit(1)
    )
    assert sa_v is not None
    o_pid = sa_v.owner_project_id
    c_pid = UUID(sa_v.consumer_project_ids[0])
    old_ts = datetime.now(UTC) - timedelta(seconds=3600)

    db_session.add(
        VideoProjectSubmitAttemptRecord(
            id=uuid4(),
            project_id=o_pid,
            shot_id=sa_v.owner_shot_id,
            shot_version_id=sa_v.owner_shot_version_id,
            step_key="seedance_clips",
            operation="video",
            input_digest="f" * 64,
            idempotency_key=f"i3b-unknown:{sa_v.owner_shot_version_id}",
            provider="tokenhub",
            model="minimax-video-h3",
            status="unreconciled",
            created_at=old_ts,
            updated_at=old_ts,
        )
    )
    sa_v.status = "generating"
    sa_v.updated_at = old_ts
    await db_session.flush()

    recovered = await reconcile_timed_out_shared_artifacts(factory, timeout_seconds=900)
    assert recovered >= 1

    await db_session.refresh(sa_v)
    assert sa_v.status == "reconciling"
    c_shots = await VideoShotRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_shots(c_pid)
    failed_c = [s for s in c_shots if s.status is ShotStatus.FAILED]
    assert len(failed_c) >= 1


async def test_item9_e2e_accepted_owner_cancelled_completes_once_consumer_reuses_zero_duplicate_billing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Round 2 Item #9 E2E: owner accepted -> owner cancelled -> owner completes & settles ONCE ->
    consumer reuses completed clip at 0 cr -> total settled video credits across batch == 1x clip.
    """
    from datetime import UTC, datetime

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    prod_id, fids = await _seed_confirmed_product(db_session, credit_limit=50_000)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    base_active = (await q_svc.get_usage_snapshot()).active_projects
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=base_active + 4, reason="item9 e2e"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    identical = [
        {"label": "v1", "hook": "Item9 Hook", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v2", "hook": "Item9 Hook", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
    ]
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=prod_id,
        title="Item9 Accepted Cancel E2E",
        target_duration_seconds=15,
        variants=identical,
        auto_start=True,
    )
    b_id = UUID(detail["id"])
    sa_v = await db_session.scalar(
        select(BatchSharedArtifactRecord)
        .where(
            BatchSharedArtifactRecord.batch_id == b_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
            BatchSharedArtifactRecord.shared_across_count == 2,
        )
        .limit(1)
    )
    assert sa_v is not None
    o_pid = sa_v.owner_project_id
    c_pid = UUID(sa_v.consumer_project_ids[0])
    o_ver_id = sa_v.owner_shot_version_id
    assert o_ver_id is not None

    # Owner's provider call accepted (simulate mid-flight before cancel).
    now = datetime.now(UTC)
    db_session.add(
        VideoProjectSubmitAttemptRecord(
            id=uuid4(),
            project_id=o_pid,
            shot_id=sa_v.owner_shot_id,
            shot_version_id=o_ver_id,
            step_key="seedance_clips",
            operation="video",
            input_digest="9" * 64,
            idempotency_key=f"item9-e2e:{o_ver_id}",
            provider="tokenhub",
            model="minimax-video-h3",
            status="accepted",
            external_task_id="ext-item9-ok",
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == o_pid)
        .values(cancelled_at=now)
    )
    await db_session.flush()

    # Cancel hook MUST NOT hand off because task is already accepted.
    handoffs = await handoff_or_cancel_owned_shared_artifacts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=o_pid
    )
    assert sa_v.id not in {aid for aid, _ in handoffs}

    # Owner completes & settles once -> consumer reuses at 0 cr!
    clip_path = tmp_path / "owner_clip.mp4"
    clip_path.write_bytes(b"fake-video")
    await PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    ).reserve_sell(
        reservation_id=(res_id := uuid4()),
        idempotency_key=f"item9-res:{o_ver_id}",
        scope_type="video_project",
        operation="video",
        provider="tokenhub",
        model="minimax-video-h3",
        units={"seconds": 5},
        resolution="768P",
        project_id=o_pid,
        step_key="seedance_clips",
        lock_tenant=True,
    )
    await PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    ).settle(reservation_id=res_id, actual_units={"seconds": 5})
    await complete_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=sa_v.id,
        storage_path=str(clip_path),
        sha256="a" * 64,
        duration_seconds=5.0,
        credits_charged=125,
        reservation_id=res_id,
    )
    # Also mark the shared TTS artifact completed by the owner so consumer finishes SUCCEEDED.
    tts_path = tmp_path / "owner_tts.mp3"
    tts_path.write_bytes(b"fake-tts")
    sa_tts_rows = list(
        (
            await db_session.scalars(
                select(BatchSharedArtifactRecord).where(
                    BatchSharedArtifactRecord.batch_id == b_id,
                    BatchSharedArtifactRecord.artifact_kind == "tts",
                )
            )
        ).all()
    )
    for sa_t in sa_tts_rows:
        await complete_shared_artifact(
            db_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            shared_artifact_id=sa_t.id,
            storage_path=str(tts_path),
            sha256="b" * 64,
            duration_seconds=4.0,
            credits_charged=4,
        )

    c_vers = await VideoShotRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_project_versions(c_pid)
    c_ver = next(v for v in c_vers if v.shared_artifact_id == sa_v.id)
    vp = _FakeVideoProvider()
    tp = _FakeTtsProvider()
    ex = _make_executor(factory, tmp_path, vp, tp)
    c_res = await ex.execute_shot_version(c_pid, c_ver.id)
    assert c_res.status is ShotStatus.SUCCEEDED
    assert vp.submit_calls == 0  # Reused owner clip — NO second paid video generation!

    ledger_repo = PointsLedgerRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    total_video_settled = 0
    for pid in (o_pid, c_pid):
        for e in await ledger_repo.list_project_entries(pid):
            if e.entry_type == "settle" and e.operation == "video":
                total_video_settled += int(e.credits)
    assert total_video_settled == 125  # Charged ONCE (125 cr), NOT 250 cr!


def test_m2_sell_provisional_v2_effective_from_preserved() -> None:
    """Round 2 M-2: sell-provisional-v2 effective_from stays B7's 2026-12-28T00:00:00Z."""
    import json
    from pathlib import Path

    cards_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "domain"
        / "billing"
        / "sell_price_cards.json"
    )
    data = json.loads(cards_path.read_text(encoding="utf-8"))
    v2 = next(c for c in data["cards"] if c["version"] == "sell-provisional-v2")
    assert v2["effective_from"] == "2026-12-28T00:00:00Z"


async def test_m4_stalled_auto_assembly_recovered_by_reconciler(
    db_session: AsyncSession,
) -> None:
    """Round 2 M-4: stalled assemble_final RUNNING step past lease timeout is failed by reconciler
    with ASSEMBLY_LEASE_EXPIRED, metric incremented, and batch reconciled.
    """
    from datetime import UTC, datetime, timedelta

    from app.application.video_batches import reconcile_stalled_auto_assemblies
    from app.observability.metrics import METRICS_REGISTRY

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    prod_id, fids = await _seed_confirmed_product(db_session)
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=prod_id,
        title="M4 Stalled Assembly",
        target_duration_seconds=15,
        variants=[
            {
                "label": "v1",
                "hook": "Stalled Hook",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
        ],
        auto_start=True,
    )
    pid = UUID(detail["variants"][0]["project_id"])
    old_ts = (datetime.now(UTC) - timedelta(seconds=1200)).isoformat()
    proj = await db_session.get(VideoProjectRecord, pid)
    assert proj is not None
    steps = [dict(st) for st in proj.steps]
    for st in steps:
        if st.get("key") == "assemble_final":
            st["status"] = "running"
            st["started_at"] = old_ts
    await db_session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == pid)
        .values(steps=steps, status="running")
    )
    await db_session.flush()

    before = METRICS_REGISTRY.render()
    recovered = await reconcile_stalled_auto_assemblies(factory, timeout_seconds=600)
    assert recovered >= 1
    after = METRICS_REGISTRY.render()
    assert "sv_agent_stalled_assembly_recovered_total" in after
    assert after != before

    refreshed = await db_session.get(VideoProjectRecord, pid, populate_existing=True)
    assert refreshed is not None and refreshed.status == "failed"
