"""B8 Round 3 TDD tests (R3-1 reconciler tenant guard/isolation, R3-2 assembly filter, R3-3 timeout & late owner)."""

from __future__ import annotations

import hashlib
import math
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.batch_quota_models import BatchSharedArtifactRecord, VideoBatchRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import (
    SYSTEM_QUERY_EXECUTION_OPTION,
    get_active_tenant_id,
    tenant_scope,
)
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.products import FactCommand, ProductService
from app.application.tenant_quotas import TenantQuotaService
from app.application.video_batches import (
    complete_shared_artifact,
    create_batch,
    reconcile_timed_out_shared_artifacts,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.products.entities import FactStatus
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus
from app.observability.metrics import METRICS_REGISTRY
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.media_quality import MediaQualityResult
from app.ports.tenant_quota import TenantQuotaOverrideCommand
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskState,
    VideoTaskStatus,
)
from app.settings import settings
from app.worker import reconciler

pytestmark = pytest.mark.no_test_tenant_scope

REPO_ROOT = Path(__file__).resolve().parents[5]


class _ControllableVideoProvider:
    provider_label = "tokenhub"

    def __init__(self) -> None:
        self.submit_calls = 0
        self.poll_calls = 0
        self.complete_next = False

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submit_calls += 1
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"r3-vid-{self.submit_calls}-{uuid4().hex[:8]}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        self.poll_calls += 1
        if not self.complete_next:
            return VideoTaskStatus(
                task_id=submission.task_id,
                state=VideoTaskState.RUNNING,
            )
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.invalid/r3-clip.mp4",
        )


class _FakeTtsProvider:
    provider_label = "tencent_mps"

    def __init__(self) -> None:
        self.synth_calls = 0

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.synth_calls += 1
        return TtsResult(
            model=request.model,
            audio=b"fake-r3-tts-bytes",
            mime_type="audio/mpeg",
            duration_seconds=4.0,
        )


class _FakeIntake:
    async def download(self, _url: str, dest: Path) -> DownloadedMedia:
        data = b"fake-r3-video-bytes"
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
        data = b"fake-r3-final-mp4"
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


def _db_url() -> str:
    return os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]


async def _seed_tenant(session: AsyncSession, tid: UUID, *, credit_limit: int = 50_000) -> None:
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:tid, 'organization', :name, 'active') ON CONFLICT (id) DO NOTHING"
        ),
        {"tid": tid, "name": f"b8-r3-{str(tid)[:8]}"},
    )
    await session.flush()
    await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
        credit_limit
    )


async def _seed_confirmed_product(
    session: AsyncSession,
    tid: UUID,
    *,
    credit_limit: int = 50_000,
) -> tuple[UUID, list[UUID]]:
    await _seed_tenant(session, tid, credit_limit=credit_limit)
    svc = ProductService(session)
    view = await svc.create_manual_product(
        title="R3 Travel Mug",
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
        ],
    )
    fids: list[UUID] = []
    for fact in view.facts:
        await svc.transition_fact(view.product_id, fact.id, FactStatus.CONFIRMED)
        fids.append(fact.id)
    return view.product_id, fids


def _patch_reconciler_dispatchers(monkeypatch: pytest.MonkeyPatch, db_url: str) -> list[dict]:
    monkeypatch.setattr(settings, "database_url", db_url)
    dispatched_video: list[dict] = []

    def _fake_job(*_args: object, **_kwargs: object) -> None:
        return None

    def _fake_video(
        task_name: str,
        entity_id: object,
        tenant_id: object | None = None,
        **kwargs: object,
    ) -> None:
        dispatched_video.append(
            {
                "task_name": task_name,
                "project_id": str(entity_id),
                "tenant_id": str(tenant_id) if tenant_id is not None else None,
                "kwargs": kwargs,
            }
        )

    def _fake_vr(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(reconciler, "dispatch_job", _fake_job)
    monkeypatch.setattr(reconciler, "dispatch_video_project_step", _fake_video)
    monkeypatch.setattr(reconciler, "dispatch_viral_replication_task", _fake_vr)
    return dispatched_video


async def _mark_outbox_published(factory: async_sessionmaker[AsyncSession], project_ids: list[UUID]) -> None:
    if not project_ids:
        return
    now = datetime.now(UTC)
    async with factory() as session, session.begin():
        await session.execute(
            update(VideoProjectOutboxEventRecord)
            .where(
                VideoProjectOutboxEventRecord.project_id.in_(project_ids),
                VideoProjectOutboxEventRecord.delivery_state.in_(("pending", "leased")),
            )
            .values(
                delivery_state="published",
                lease_token=None,
                lease_expires_at=None,
                published_at=now,
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )


def _set_assemble_running_at(steps: list[dict], started_iso: str) -> list[dict]:
    out = [dict(st) for st in steps]
    for st in out:
        if st.get("key") == StepKey.ASSEMBLE_FINAL.value:
            st["status"] = VideoStepStatus.RUNNING.value
            st["started_at"] = started_iso
            st["finished_at"] = None
    return out


async def _make_running_assemble_project(
    session: AsyncSession,
    tid: UUID,
    *,
    title: str,
    started_at: datetime,
    batch_id: UUID | None = None,
    derivation_mode: str | None = None,
    lease_token: UUID | None = None,
    lease_expires_at: datetime | None = None,
) -> UUID:
    p = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=title,
        brief={"prompt": title, "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
        batch_id=batch_id,
        derivation_mode=derivation_mode,
    )
    repo = VideoProjectRepository(session, tenant_id=tid)
    await repo.add(p)
    row = await session.get(VideoProjectRecord, p.id)
    assert row is not None
    steps = _set_assemble_running_at(list(row.steps), started_at.isoformat())
    asm_idx = next(i for i, st in enumerate(steps) if st.get("key") == StepKey.ASSEMBLE_FINAL.value)
    await session.execute(
        update(VideoProjectRecord)
        .where(VideoProjectRecord.id == p.id)
        .values(
            status=VideoProjectStatus.RUNNING.value,
            current_step_index=asm_idx,
            steps=steps,
            execution_lease_token=lease_token,
            execution_lease_expires_at=lease_expires_at,
        )
    )
    await session.flush()
    return p.id


async def test_r3_1_reconciler_run_once_multi_tenant_without_tenant_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R3-1: real reconciler.run_once() with NO tenant context promotes DRAFT variant,
    times out stale shared artifact, and dispatches tenant B's normal video outbox in one pass.
    """
    db_url = _db_url()
    dispatched = _patch_reconciler_dispatchers(monkeypatch, db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_a = uuid4()
    tenant_b = uuid4()
    cleanup_project_ids: list[UUID] = []
    batch_b_id: UUID | None = None
    try:
        # Tenant A: running batch with 1 DRAFT variant (slot freed) + 1 timed-out shared artifact.
        async with factory() as session, session.begin():
            with tenant_scope(tenant_a):
                prod_a, fids_a = await _seed_confirmed_product(session, tenant_a)
                await TenantQuotaService(session, tenant_id=tenant_a).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(max_concurrent_projects=2, reason="r3-1"),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )
                # Batch 1 (promo): 2 variants, cap=2 -> both start running; we finish v1 and set v2 DRAFT.
                detail = await create_batch(
                    session,
                    tenant_id=tenant_a,
                    product_id=prod_a,
                    title="R3-1 Tenant A Batch",
                    target_duration_seconds=15,
                    variants=[
                        {
                            "label": "v1",
                            "hook": "Shared R3 Hook",
                            "selected_fact_ids": fids_a[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                        {
                            "label": "v2",
                            "hook": "Shared R3 Hook",
                            "selected_fact_ids": fids_a[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                    ],
                    auto_start=True,
                )
                batch_a_id = UUID(detail["id"])
                sa = await session.scalar(
                    select(BatchSharedArtifactRecord)
                    .where(
                        BatchSharedArtifactRecord.batch_id == batch_a_id,
                        BatchSharedArtifactRecord.artifact_kind == "video_clip",
                        BatchSharedArtifactRecord.shared_across_count == 2,
                    )
                    .limit(1)
                )
                assert sa is not None
                o_pid = sa.owner_project_id
                c_pid = UUID(sa.consumer_project_ids[0])
                cleanup_project_ids.extend([o_pid, c_pid])

                # Also create a separate running batch with 1 DRAFT variant whose slot is free.
                promo_detail = await create_batch(
                    session,
                    tenant_id=tenant_a,
                    product_id=prod_a,
                    title="R3-1 Promo Batch",
                    target_duration_seconds=15,
                    variants=[
                        {
                            "label": "promo-v1",
                            "hook": "Promo Hook",
                            "selected_fact_ids": fids_a[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        }
                    ],
                    auto_start=True,
                )
                promo_batch_id = UUID(promo_detail["id"])
                promo_pid = UUID(promo_detail["variants"][0]["project_id"])
                cleanup_project_ids.append(promo_pid)
                # Put promo variant in DRAFT and free a slot by raising cap to 3.
                await session.execute(
                    update(VideoProjectRecord)
                    .where(VideoProjectRecord.id == promo_pid)
                    .values(status=VideoProjectStatus.DRAFT.value)
                )
                await TenantQuotaService(session, tenant_id=tenant_a).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(max_concurrent_projects=3, reason="r3-1 free slot"),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )
                # Mark shared artifact owner unreconciled and stale past timeout.
                old_ts = datetime.now(UTC) - timedelta(seconds=3600)
                session.add(
                    VideoProjectSubmitAttemptRecord(
                        id=uuid4(),
                        project_id=o_pid,
                        shot_id=sa.owner_shot_id,
                        shot_version_id=sa.owner_shot_version_id,
                        step_key=StepKey.SEEDANCE_CLIPS.value,
                        operation="video",
                        input_digest="d" * 64,
                        idempotency_key=f"r3-1-unrec:{sa.owner_shot_version_id}",
                        provider="tokenhub",
                        model="minimax-video-h3",
                        status="unreconciled",
                        created_at=old_ts,
                        updated_at=old_ts,
                    )
                )
                sa.status = "generating"
                sa.updated_at = old_ts
                await session.flush()

                # Mark any initial outbox rows for tenant_a published so run_once focuses on the test assertions.
                await session.execute(
                    update(VideoProjectOutboxEventRecord)
                    .where(
                        VideoProjectOutboxEventRecord.tenant_id == tenant_a,
                        VideoProjectOutboxEventRecord.delivery_state.in_(("pending", "leased")),
                    )
                    .values(
                        delivery_state="published",
                        lease_token=None,
                        lease_expires_at=None,
                        published_at=datetime.now(UTC),
                    )
                )
                batch_b_id = promo_batch_id

        # Tenant B: normal project with a pending video outbox event.
        async with factory() as session, session.begin():
            with tenant_scope(tenant_b):
                await _seed_tenant(session, tenant_b)
                norm_b = VideoProject.create(
                    scene=SceneKey.FAST_MODE,
                    title="R3-1 Tenant B Normal",
                    brief={"prompt": "normal", "aspect_ratio": "9:16", "duration_seconds": 15},
                    fact_binding_mode=FactBindingMode.EXEMPT,
                ).start_current_step()
                await VideoProjectRepository(session, tenant_id=tenant_b).add(norm_b)
                outbox_b_id = (
                    await VideoProjectOutboxRepository(
                        session, tenant_id=tenant_b
                    ).enqueue(
                        norm_b.id,
                        step_key=norm_b.current_step.key.value,  # type: ignore[union-attr]
                        project_revision=norm_b.revision,
                        task_name="app.worker.tasks.run_video_project_step",
                    )
                ).id
                cleanup_project_ids.append(norm_b.id)

        assert get_active_tenant_id() is None
        await reconciler.run_once()

        async with factory() as session:
            with tenant_scope(tenant_a):
                promo_row = await session.get(VideoProjectRecord, promo_pid)
                assert promo_row is not None
                assert promo_row.status == VideoProjectStatus.RUNNING.value
                promo_batch = await session.get(VideoBatchRecord, batch_b_id)
                assert promo_batch is not None and promo_batch.status == "running"

                sa_row = await session.get(BatchSharedArtifactRecord, sa.id)
                assert sa_row is not None and sa_row.status == "reconciling"
                c_shots = await VideoShotRepository(session, tenant_id=tenant_a).list_shots(c_pid)
                timed_out_c = [
                    s for s in c_shots if s.status is ShotStatus.FAILED
                ]
                assert timed_out_c
                c_vers = await VideoShotRepository(session, tenant_id=tenant_a).list_project_versions(c_pid)
                assert any(v.error_code == "SHARED_ARTIFACT_OWNER_TIMEOUT" for v in c_vers)

            with tenant_scope(tenant_b):
                ob_row = await session.get(VideoProjectOutboxEventRecord, outbox_b_id)
                assert ob_row is not None
                assert ob_row.delivery_state == "published"

        assert any(
            item["project_id"] == str(norm_b.id) and item["tenant_id"] == str(tenant_b)
            for item in dispatched
        )
    finally:
        await _mark_outbox_published(factory, cleanup_project_ids)
        await engine.dispose()


async def test_r3_1_reconciler_run_once_phase_exception_isolates_and_still_dispatches_outbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R3-1: if one B8 reconciler phase raises, run_once logs + increments failure metric and continues."""
    db_url = _db_url()
    dispatched = _patch_reconciler_dispatchers(monkeypatch, db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    cleanup_pids: list[UUID] = []
    try:
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                await _seed_tenant(session, tid)
                proj = VideoProject.create(
                    scene=SceneKey.FAST_MODE,
                    title="R3-1 Isolation Normal",
                    brief={"prompt": "normal", "aspect_ratio": "9:16", "duration_seconds": 15},
                    fact_binding_mode=FactBindingMode.EXEMPT,
                ).start_current_step()
                await VideoProjectRepository(session, tenant_id=tid).add(proj)
                outbox_id = (
                    await VideoProjectOutboxRepository(
                        session, tenant_id=tid
                    ).enqueue(
                        proj.id,
                        step_key=proj.current_step.key.value,  # type: ignore[union-attr]
                        project_revision=proj.revision,
                        task_name="app.worker.tasks.run_video_project_step",
                    )
                ).id
                cleanup_pids.append(proj.id)

        async def _boom(*_args: object, **_kwargs: object) -> int:
            raise RuntimeError("injected-r3-failure")

        monkeypatch.setattr(
            "app.application.video_batches.reconcile_timed_out_shared_artifacts", _boom
        )
        before_failures = METRICS_REGISTRY.reconciler_phase_failures_total.get(
            phase="timed_out_shared_artifacts"
        )
        assert get_active_tenant_id() is None
        await reconciler.run_once()

        after_failures = METRICS_REGISTRY.reconciler_phase_failures_total.get(
            phase="timed_out_shared_artifacts"
        )
        assert after_failures == before_failures + 1
        assert any(
            item["project_id"] == str(proj.id) and item["tenant_id"] == str(tid)
            for item in dispatched
        )
        async with factory() as session:
            with tenant_scope(tid):
                ob_row = await session.get(VideoProjectOutboxEventRecord, outbox_id)
                assert ob_row is not None
                assert ob_row.delivery_state == "published"
    finally:
        await _mark_outbox_published(factory, cleanup_pids)
        await engine.dispose()


async def test_r3_2_stalled_assembly_skips_normal_project_and_active_lease_recovers_batch_and_regenerate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R3-2: 2h RUNNING assemble_final on normal project or leased batch variant MUST be skipped;
    unleased batch variant and unleased regenerate child MUST be recovered with ASSEMBLY_LEASE_EXPIRED.
    """
    db_url = _db_url()
    _patch_reconciler_dispatchers(monkeypatch, db_url)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    cleanup_pids: list[UUID] = []
    try:
        now = datetime.now(UTC)
        two_hours_ago = now - timedelta(hours=2)
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                prod_id, fids = await _seed_confirmed_product(session, tid)
                await TenantQuotaService(session, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(max_concurrent_projects=5, reason="r3-2"),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )
                detail = await create_batch(
                    session,
                    tenant_id=tid,
                    product_id=prod_id,
                    title="R3-2 Batch",
                    target_duration_seconds=15,
                    variants=[
                        {
                            "label": "v-unleased",
                            "hook": "Hook A",
                            "selected_fact_ids": fids[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                        {
                            "label": "v-leased",
                            "hook": "Hook B",
                            "selected_fact_ids": fids[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                    ],
                    auto_start=True,
                )
                batch_unleased_pid = UUID(detail["variants"][0]["project_id"])
                batch_leased_pid = UUID(detail["variants"][1]["project_id"])
                cleanup_pids.extend([batch_unleased_pid, batch_leased_pid])

                for pid, lease_tok, lease_exp in (
                    (batch_unleased_pid, None, None),
                    (batch_leased_pid, uuid4(), now + timedelta(seconds=600)),
                ):
                    row = await session.get(VideoProjectRecord, pid)
                    assert row is not None
                    steps = _set_assemble_running_at(list(row.steps), two_hours_ago.isoformat())
                    asm_idx = next(
                        i for i, st in enumerate(steps) if st.get("key") == StepKey.ASSEMBLE_FINAL.value
                    )
                    await session.execute(
                        update(VideoProjectRecord)
                        .where(VideoProjectRecord.id == pid)
                        .values(
                            status=VideoProjectStatus.RUNNING.value,
                            current_step_index=asm_idx,
                            steps=steps,
                            execution_lease_token=lease_tok,
                            execution_lease_expires_at=lease_exp,
                        )
                    )

                normal_pid = await _make_running_assemble_project(
                    session,
                    tid,
                    title="R3-2 Normal Queued",
                    started_at=two_hours_ago,
                )
                regen_pid = await _make_running_assemble_project(
                    session,
                    tid,
                    title="R3-2 Regenerate Child",
                    started_at=two_hours_ago,
                    derivation_mode="regenerate",
                )
                cleanup_pids.extend([normal_pid, regen_pid])

                await session.execute(
                    update(VideoProjectOutboxEventRecord)
                    .where(
                        VideoProjectOutboxEventRecord.tenant_id == tid,
                        VideoProjectOutboxEventRecord.delivery_state.in_(("pending", "leased")),
                    )
                    .values(
                        delivery_state="published",
                        lease_token=None,
                        lease_expires_at=None,
                        published_at=now,
                    )
                )

        assert get_active_tenant_id() is None
        await reconciler.run_once()

        async with factory() as session:
            with tenant_scope(tid):
                normal_row = await session.get(VideoProjectRecord, normal_pid)
                leased_row = await session.get(VideoProjectRecord, batch_leased_pid)
                unleased_row = await session.get(VideoProjectRecord, batch_unleased_pid)
                regen_row = await session.get(VideoProjectRecord, regen_pid)

                assert normal_row is not None and normal_row.status == VideoProjectStatus.RUNNING.value
                n_asm = next(st for st in normal_row.steps if st["key"] == StepKey.ASSEMBLE_FINAL.value)
                assert n_asm["status"] == VideoStepStatus.RUNNING.value

                assert leased_row is not None and leased_row.status == VideoProjectStatus.RUNNING.value
                l_asm = next(st for st in leased_row.steps if st["key"] == StepKey.ASSEMBLE_FINAL.value)
                assert l_asm["status"] == VideoStepStatus.RUNNING.value

                assert unleased_row is not None and unleased_row.status == VideoProjectStatus.FAILED.value
                u_asm = next(st for st in unleased_row.steps if st["key"] == StepKey.ASSEMBLE_FINAL.value)
                assert u_asm["error_code"] == "ASSEMBLY_LEASE_EXPIRED"

                assert regen_row is not None and regen_row.status == VideoProjectStatus.FAILED.value
                r_asm = next(st for st in regen_row.steps if st["key"] == StepKey.ASSEMBLE_FINAL.value)
                assert r_asm["error_code"] == "ASSEMBLY_LEASE_EXPIRED"
    finally:
        await _mark_outbox_published(factory, cleanup_pids)
        await engine.dispose()


def test_r3_3_shared_artifact_wait_timeout_setting_default_covers_max_normal_in_flight() -> None:
    """R3-3: timeout must be configurable via REM_SHARED_ARTIFACT_WAIT_TIMEOUT_SECONDS, synced
    across settings/.env.example/prod compose, and >= max normal in-flight video duration.
    """
    assert settings.shared_artifact_wait_timeout_seconds == 1800
    min_required = (
        math.ceil(settings.video_max_polls / settings.video_polls_per_invocation)
        * (settings.video_poll_interval_seconds + reconciler.RECONCILE_INTERVAL_SECONDS)
        + settings.video_project_execution_lease_seconds
    )
    assert settings.shared_artifact_wait_timeout_seconds >= min_required
    assert (
        settings.shared_artifact_wait_timeout_seconds
        >= settings.video_max_polls * settings.video_poll_interval_seconds
        + settings.video_project_execution_lease_seconds
    )

    env_lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "REM_SHARED_ARTIFACT_WAIT_TIMEOUT_SECONDS=1800" in env_lines

    compose_data = yaml.safe_load(
        (REPO_ROOT / "infra" / "docker-compose.prod.yml").read_text(encoding="utf-8")
    )
    api_env = compose_data["x-api-environment"]
    assert (
        api_env.get("REM_SHARED_ARTIFACT_WAIT_TIMEOUT_SECONDS")
        == "${REM_SHARED_ARTIFACT_WAIT_TIMEOUT_SECONDS:-1800}"
    )


async def test_r3_3_owner_completes_after_reconciling_records_artifact_once_no_duplicate_or_consumer_billing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """R3-3: when a shared artifact times out to `reconciling` and the owner subsequently finishes,
    the artifact records succeeded once, no duplicate charge occurs, and timed-out consumers remain
    FAILED with zero billing.
    """

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )

    db_url = _db_url()
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    cleanup_pids: list[UUID] = []
    try:
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                prod_id, fids = await _seed_confirmed_product(session, tid)
                await TenantQuotaService(session, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(max_concurrent_projects=4, reason="r3-3"),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )
                detail = await create_batch(
                    session,
                    tenant_id=tid,
                    product_id=prod_id,
                    title="R3-3 Late Owner Recovery",
                    target_duration_seconds=15,
                    variants=[
                        {
                            "label": "v1",
                            "hook": "Late Owner Hook",
                            "selected_fact_ids": fids[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                        {
                            "label": "v2",
                            "hook": "Late Owner Hook",
                            "selected_fact_ids": fids[:1],
                            "style": "clean",
                            "aspect_ratio": "9:16",
                        },
                    ],
                    auto_start=True,
                )
                b_id = UUID(detail["id"])
                sa = await session.scalar(
                    select(BatchSharedArtifactRecord)
                    .where(
                        BatchSharedArtifactRecord.batch_id == b_id,
                        BatchSharedArtifactRecord.artifact_kind == "video_clip",
                        BatchSharedArtifactRecord.shared_across_count == 2,
                    )
                    .limit(1)
                )
                assert sa is not None
                sa_id = sa.id
                o_pid = sa.owner_project_id
                c_pid = UUID(sa.consumer_project_ids[0])
                o_ver_id = sa.owner_shot_version_id
                assert o_ver_id is not None
                cleanup_pids.extend([o_pid, c_pid])

                c_vers = await VideoShotRepository(session, tenant_id=tid).list_project_versions(c_pid)
                c_ver = next(v for v in c_vers if v.shared_artifact_id == sa_id)
                c_ver_id = c_ver.id

        vp = _ControllableVideoProvider()
        tp = _FakeTtsProvider()
        ex = VideoShotExecutor(
            session_factory=factory,
            video_provider=vp,
            tts_provider=tp,
            tts_model="tts-l1-v3",
            default_voice_id="voice-warm-zh-1",
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            quality_probe=_PassingQualityProbe(),
            requeue_on_poll_pending=True,
            tenant_id=tid,
        )

        # Step A: owner submits (accepted) and first poll returns RUNNING -> stays GENERATING.
        with tenant_scope(tid):
            r_o1 = await ex.execute_shot_version(o_pid, o_ver_id)
            assert r_o1.status is ShotStatus.GENERATING
            assert vp.submit_calls == 1

            # Step B: consumer waits PENDING with 0 reserve.
            r_c1 = await ex.execute_shot_version(c_pid, c_ver_id)
            assert r_c1.status is ShotStatus.PENDING

        # Step C: age shared artifact past configured timeout and run reconciler timeout sweep.
        stale_ts = datetime.now(UTC) - timedelta(
            seconds=settings.shared_artifact_wait_timeout_seconds + 60
        )
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                await session.execute(
                    update(BatchSharedArtifactRecord)
                    .where(BatchSharedArtifactRecord.id == sa_id)
                    .values(updated_at=stale_ts)
                )
        recovered = await reconcile_timed_out_shared_artifacts(factory)
        assert recovered >= 1

        async with factory() as session:
            with tenant_scope(tid):
                sa_mid = await session.get(BatchSharedArtifactRecord, sa_id)
                assert sa_mid is not None and sa_mid.status == "reconciling"
                c_mid = await session.get(VideoProjectShotVersionRecord, c_ver_id)
                assert c_mid is not None and c_mid.status == ShotStatus.FAILED.value
                assert c_mid.error_code == "SHARED_ARTIFACT_OWNER_TIMEOUT"
                outbox_before_owner_complete = len(
                    list(
                        (
                            await session.scalars(
                                select(VideoProjectOutboxEventRecord).where(
                                    VideoProjectOutboxEventRecord.project_id == c_pid
                                )
                            )
                        ).all()
                    )
                )

        # Step D: provider completes; owner finishes cleanly despite artifact being in `reconciling`.
        vp.complete_next = True
        with tenant_scope(tid):
            r_o2 = await ex.execute_shot_version(o_pid, o_ver_id)
            assert r_o2.status is ShotStatus.SUCCEEDED
            assert vp.submit_calls == 1

            # Replays are idempotent and must not double-bill or re-submit.
            r_o3 = await ex.execute_shot_version(o_pid, o_ver_id)
            assert r_o3.status is ShotStatus.SUCCEEDED
            assert vp.submit_calls == 1

            # Re-running consumer stays FAILED with no billing.
            r_c2 = await ex.execute_shot_version(c_pid, c_ver_id)
            assert r_c2.status is ShotStatus.FAILED
            assert vp.submit_calls == 1

        async with factory() as session, session.begin():
            with tenant_scope(tid):
                sa_after = await session.get(BatchSharedArtifactRecord, sa_id)
                assert sa_after is not None
                assert sa_after.status == "succeeded"
                assert sa_after.storage_path == r_o2.clip_storage_path
                assert sa_after.sha256 == r_o2.clip_sha256
                assert sa_after.credits_charged == 125
                assert sa_after.reservation_id is not None

                # Calling complete_shared_artifact again is strictly idempotent.
                replay = await complete_shared_artifact(
                    session,
                    tenant_id=tid,
                    shared_artifact_id=sa_id,
                    storage_path="ignored/overwrite.mp4",
                    sha256="0" * 64,
                    duration_seconds=99.0,
                    credits_charged=999,
                )
                assert replay.storage_path == r_o2.clip_storage_path
                assert replay.credits_charged == 125

                # Consumer must NOT receive a new outbox event or remain billed.
                outbox_after_owner_complete = len(
                    list(
                        (
                            await session.scalars(
                                select(VideoProjectOutboxEventRecord).where(
                                    VideoProjectOutboxEventRecord.project_id == c_pid
                                )
                            )
                        ).all()
                    )
                )
                assert outbox_after_owner_complete == outbox_before_owner_complete

                ledger_repo = PointsLedgerRepository(session, tenant_id=tid)
                o_video_entries = [
                    e
                    for e in await ledger_repo.list_project_entries(o_pid)
                    if e.operation == "video"
                ]
                o_reserves = [e for e in o_video_entries if e.entry_type == "reserve"]
                o_settles = [e for e in o_video_entries if e.entry_type == "settle"]
                assert len(o_reserves) == 1 and int(o_reserves[0].credits) == 125
                assert len(o_settles) == 1 and int(o_settles[0].credits) == 125

                c_video_entries = [
                    e
                    for e in await ledger_repo.list_project_entries(c_pid)
                    if e.operation == "video"
                ]
                assert [e for e in c_video_entries if e.entry_type == "reserve"] == []
                assert [e for e in c_video_entries if e.entry_type == "settle"] == []
    finally:
        await _mark_outbox_published(factory, cleanup_pids)
        await engine.dispose()
