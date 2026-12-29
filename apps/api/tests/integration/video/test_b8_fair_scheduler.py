"""B8 integration tests: fair scheduler (real publish path), anti-starvation & dead-letter exemption."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import _ACTIVE_TENANT_ID, tenant_scope
from app.adapters.db.tenant_models import TenantRecord
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.application.fair_scheduler import QUEUE_VIDEO_BATCH, QUEUE_VIDEO_INTERACTIVE
from app.application.outbox import publish_pending_video_project_outbox
from app.application.products import FactCommand, ProductService
from app.application.video_batches import create_batch
from app.domain.products.entities import FactStatus
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def _ensure_tenant(db_session: AsyncSession, name: str) -> UUID:
    tid = uuid4()
    now = datetime.now(UTC)
    db_session.add(
        TenantRecord(
            id=tid,
            kind="organization",
            name=name,
            status="active",
            created_at=now,
            updated_at=now,
        )
    )
    await db_session.flush()
    return tid


async def _create_running_project(db_session: AsyncSession, tenant_id: UUID, title: str) -> VideoProject:
    db_session.info.pop("tenant_id", None)
    with tenant_scope(tenant_id):
        repo = VideoProjectRepository(db_session, tenant_id=tenant_id)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title=title,
            brief={"prompt": title, "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        running = project.start_current_step()
        await repo.add(running)
        return running


async def _seed_batch_for_tenant(
    db_session: AsyncSession, tenant_id: UUID, *, title: str, variant_count: int
) -> tuple[UUID, list[UUID]]:
    db_session.info.pop("tenant_id", None)
    with tenant_scope(tenant_id):
        svc = ProductService(db_session)
        view = await svc.create_manual_product(
            title=f"{title} Mug",
            description="Insulated mug",
            category_path=("home",),
            images=(),
            price_amount=None,
            price_currency=None,
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim=f"Claim {title}",
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="test",
                    evidence_excerpt=f"Claim {title}",
                    confidence=Decimal(1),
                )
            ],
        )
        await svc.transition_fact(view.product_id, view.facts[0].id, FactStatus.CONFIRMED)
        await PointsLedgerRepository(
            db_session, tenant_id=tenant_id
        ).set_tenant_synthetic_credit_limit(50_000)
        variants = [
            {
                "label": f"v{i}",
                "hook": f"Hook {i}",
                "selected_fact_ids": [view.facts[0].id],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
            for i in range(1, variant_count + 1)
        ]
        detail = await create_batch(
            db_session,
            tenant_id=tenant_id,
            product_id=view.product_id,
            title=title,
            target_duration_seconds=15,
            variants=variants,
            auto_start=True,
        )
        return UUID(detail["id"]), [UUID(v["project_id"]) for v in detail["variants"]]


async def test_bidirectional_anti_starvation_interactive_and_batch(
    db_session: AsyncSession,
) -> None:
    """Q4 condition ④ + Item #14: REAL publish path respects per-tenant in-flight cap."""
    tenant_a = await _ensure_tenant(db_session, "Tenant A Heavy Batch")
    tenant_b = await _ensure_tenant(db_session, "Tenant B Small Tasks")

    # Tenant A has 1 running batch variant with 3 queued batch shot outbox rows (video_batch).
    _batch_a, _projs_a = await _seed_batch_for_tenant(
        db_session, tenant_a, title="A-Heavy", variant_count=1
    )
    # Tenant B has 1 interactive task + 1 batch variant (video_batch).
    proj_b_inter = await _create_running_project(db_session, tenant_b, "B-interactive")
    with tenant_scope(tenant_b):
        await VideoProjectOutboxRepository(db_session, tenant_id=tenant_b).enqueue(
            proj_b_inter.id,
            step_key="fast_draft",
            project_revision=proj_b_inter.revision,
            task_name="app.worker.tasks.run_video_project_step",
            queue_name=QUEUE_VIDEO_INTERACTIVE,
        )
    _batch_b, _projs_b = await _seed_batch_for_tenant(
        db_session, tenant_b, title="B-Small", variant_count=1
    )

    dispatched: list[tuple[UUID, UUID | None, str | None]] = []

    def _recording_dispatch(
        _task_name: str,
        project_id: UUID,
        tenant_id: UUID,
        *,
        shot_version_id: UUID | None = None,
        queue_name: str | None = None,
    ) -> None:
        dispatched.append((tenant_id, shot_version_id, queue_name))

    db_session.info.pop("tenant_id", None)
    token = _ACTIVE_TENANT_ID.set(None)
    try:
        # 1. REAL publish #1: Tenant B interactive task MUST go first!
        r1 = await publish_pending_video_project_outbox(
            db_session, _recording_dispatch, limit=1, lease_seconds=60, system_mode=True
        )
        assert r1.published == 1
        assert dispatched[0][0] == tenant_b
        assert dispatched[0][2] == QUEUE_VIDEO_INTERACTIVE

        # 2. REAL publish #2: first batch task (now marked `published`, NOT manually held `leased`!).
        r2 = await publish_pending_video_project_outbox(
            db_session, _recording_dispatch, limit=1, lease_seconds=60, system_mode=True
        )
        assert r2.published == 1
        assert dispatched[1][2] == QUEUE_VIDEO_BATCH

        # 3. REAL publish #3: because published-but-unfinished batch shot counts as in-flight=1,
        # the scheduler MUST pick the OTHER batch tenant (NOT let one tenant monopolize)!
        r3 = await publish_pending_video_project_outbox(
            db_session, _recording_dispatch, limit=1, lease_seconds=60, system_mode=True
        )
        assert r3.published == 1
        assert dispatched[2][2] == QUEUE_VIDEO_BATCH
        assert {dispatched[1][0], dispatched[2][0]} == {tenant_a, tenant_b}

        # 4. REAL publish #4: both A and B now have 1 published-but-pending shot in-flight,
        # so NO more batch rows may be published until one finishes!
        r4 = await publish_pending_video_project_outbox(
            db_session, _recording_dispatch, limit=1, lease_seconds=60, system_mode=True
        )
        assert r4.claimed == 0 and r4.published == 0
        with tenant_scope(tenant_a):
            deferred_a = await db_session.scalar(
                select(VideoProjectOutboxEventRecord.id).where(
                    VideoProjectOutboxEventRecord.tenant_id == tenant_a,
                    VideoProjectOutboxEventRecord.fairness_defer_count > 0,
                )
            )
            assert deferred_a is not None

        # 5. Once A's published shot finishes (transitions to 'succeeded'), A advances cleanly!
        a_sv_id = next(sv for tid, sv, q in dispatched if tid == tenant_a and q == QUEUE_VIDEO_BATCH)
        assert a_sv_id is not None
        with tenant_scope(tenant_a):
            await db_session.execute(
                update(VideoProjectShotVersionRecord)
                .where(VideoProjectShotVersionRecord.id == a_sv_id)
                .values(status=ShotStatus.SUCCEEDED.value)
            )
            await db_session.execute(
                update(VideoProjectOutboxEventRecord)
                .where(
                    VideoProjectOutboxEventRecord.tenant_id == tenant_a,
                    VideoProjectOutboxEventRecord.delivery_state == "pending",
                )
                .values(available_at=text("statement_timestamp() - interval '1 second'"))
            )
        r5 = await publish_pending_video_project_outbox(
            db_session, _recording_dispatch, limit=1, lease_seconds=60, system_mode=True
        )
        assert r5.published == 1
        assert dispatched[3][0] == tenant_a
        assert dispatched[3][2] == QUEUE_VIDEO_BATCH
    finally:
        _ACTIVE_TENANT_ID.reset(token)


async def test_poll_deferral_preserves_video_batch_queue_name(
    db_session: AsyncSession,
) -> None:
    """Item #14: VideoProjectWorker._defer_poll preserves queue_name='video_batch'."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.application.video_projects import StepPollPending, VideoProjectWorker

    _batch_id, proj_ids = await _seed_batch_for_tenant(
        db_session, SYNTHETIC_TEST_TENANT_ID, title="PollQueue", variant_count=1
    )
    proj_id = proj_ids[0]
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    class _DeferringExecutor:
        async def execute(self, _project: object, _step: object) -> dict[str, object]:
            raise StepPollPending(
                step_key="assemble_final",
                operation="video",
                task_id="t-1",
                poll_count=1,
                next_delay_seconds=1.0,
            )

    async with factory() as s, s.begin():
        p_repo = VideoProjectRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        proj = await p_repo.get_for_update(proj_id)
        assert proj is not None
        await p_repo.save(proj.start_current_step())

    await VideoProjectWorker(factory, _DeferringExecutor()).execute_current(proj_id)

    ob = await db_session.scalar(
        select(VideoProjectOutboxEventRecord)
        .where(
            VideoProjectOutboxEventRecord.project_id == proj_id,
            VideoProjectOutboxEventRecord.event_type == VideoProjectOutboxRepository.EVENT_TYPE,
        )
        .order_by(VideoProjectOutboxEventRecord.created_at.desc())
        .limit(1)
    )
    assert ob is not None
    assert ob.queue_name == QUEUE_VIDEO_BATCH


async def test_fairness_deferred_entries_exempt_from_max_delivery_age_dead_letter(
    db_session: AsyncSession,
) -> None:
    """Q4 condition ③: fairness-deferred rows with 0 delivery attempts never dead-letter on age."""
    proj = await _create_running_project(db_session, SYNTHETIC_TEST_TENANT_ID, "Fair-age-exempt")
    ob = VideoProjectOutboxRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    ev = await ob.enqueue(
        proj.id,
        step_key="fast_draft",
        project_revision=proj.revision,
        task_name="app.worker.tasks.run_video_project_step",
        queue_name=QUEUE_VIDEO_BATCH,
    )
    await db_session.execute(
        update(VideoProjectOutboxEventRecord)
        .where(VideoProjectOutboxEventRecord.id == ev.id)
        .values(
            deferred_by_fairness_at=datetime.now(UTC),
            fairness_defer_count=5,
        )
    )
    await db_session.flush()
    await asyncio.sleep(0.05)

    dead = await ob.dead_letter_due(max_delivery_attempts=5, max_delivery_age_seconds=0)
    assert dead is None

    await db_session.execute(
        update(VideoProjectOutboxEventRecord)
        .where(VideoProjectOutboxEventRecord.id == ev.id)
        .values(fairness_defer_count=0, deferred_by_fairness_at=None)
    )
    await db_session.flush()
    dead_after = await ob.dead_letter_due(max_delivery_attempts=5, max_delivery_age_seconds=0)
    assert dead_after is not None
    assert dead_after.id == ev.id
    assert dead_after.dead_letter_code == "OUTBOX_MAX_DELIVERY_AGE"
