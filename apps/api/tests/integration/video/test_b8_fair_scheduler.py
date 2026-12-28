"""B8 integration tests: fair scheduler, anti-starvation & fairness dead-letter exemption."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.tenant_models import TenantRecord
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.fair_scheduler import QUEUE_VIDEO_BATCH, QUEUE_VIDEO_INTERACTIVE
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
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


async def test_bidirectional_anti_starvation_interactive_and_batch(
    db_session: AsyncSession,
) -> None:
    """Q4 condition ④: Tenant B is never starved by A's big batch AND A keeps advancing."""
    tenant_a = await _ensure_tenant(db_session, "Tenant A Heavy Batch")
    tenant_b = await _ensure_tenant(db_session, "Tenant B Small Tasks")

    # Tenant A submits 4 batch events.
    for idx in range(4):
        proj_a = await _create_running_project(db_session, tenant_a, f"A-batch-{idx}")
        with tenant_scope(tenant_a):
            await VideoProjectOutboxRepository(db_session, tenant_id=tenant_a).enqueue(
                proj_a.id,
                step_key="fast_draft",
                project_revision=proj_a.revision,
                task_name="app.worker.tasks.run_video_project_step",
                queue_name=QUEUE_VIDEO_BATCH,
            )

    # Tenant B submits 1 interactive event + 1 batch event.
    proj_b_inter = await _create_running_project(db_session, tenant_b, "B-interactive")
    proj_b_batch = await _create_running_project(db_session, tenant_b, "B-batch")
    with tenant_scope(tenant_b):
        ob_b = VideoProjectOutboxRepository(db_session, tenant_id=tenant_b)
        await ob_b.enqueue(
            proj_b_inter.id,
            step_key="fast_draft",
            project_revision=proj_b_inter.revision,
            task_name="app.worker.tasks.run_video_project_step",
            queue_name=QUEUE_VIDEO_INTERACTIVE,
        )
        await ob_b.enqueue(
            proj_b_batch.id,
            step_key="fast_draft",
            project_revision=proj_b_batch.revision,
            task_name="app.worker.tasks.run_video_project_step",
            queue_name=QUEUE_VIDEO_BATCH,
        )

    # Simulate reconciler worker: clear both session.info and contextvar tenant binding.
    from app.adapters.db.tenant_guard import _ACTIVE_TENANT_ID

    db_session.info.pop("tenant_id", None)
    token = _ACTIVE_TENANT_ID.set(None)
    try:
        sys_outbox = VideoProjectOutboxRepository(db_session, system_mode=True)

        # 1. Interactive event from B MUST be claimed first.
        first = await sys_outbox.claim_due_fair(lease_seconds=60, max_batch_in_flight_per_tenant=1)
        assert first is not None
        assert first.tenant_id == tenant_b
        assert first.queue_name == QUEUE_VIDEO_INTERACTIVE

        # 2. Next claim is a batch task (one tenant gets slot 1).
        second = await sys_outbox.claim_due_fair(lease_seconds=60, max_batch_in_flight_per_tenant=1)
        assert second is not None
        assert second.queue_name == QUEUE_VIDEO_BATCH

        # 3. Because cap=1 per tenant, the third claim MUST pick the OTHER batch tenant!
        third = await sys_outbox.claim_due_fair(lease_seconds=60, max_batch_in_flight_per_tenant=1)
        assert third is not None
        assert third.queue_name == QUEUE_VIDEO_BATCH
        assert {second.tenant_id, third.tenant_id} == {tenant_a, tenant_b}

        # 4. With both tenants at cap=1, A's remaining batch rows are deferred (NOT claimed & NOT lost).
        fourth = await sys_outbox.claim_due_fair(
            lease_seconds=60, max_batch_in_flight_per_tenant=1, fairness_backoff_seconds=0.1
        )
        assert fourth is None
        with tenant_scope(tenant_a):
            deferred_count = await db_session.scalar(
                select(VideoProjectOutboxEventRecord.id).where(
                    VideoProjectOutboxEventRecord.tenant_id == tenant_a,
                    VideoProjectOutboxEventRecord.fairness_defer_count > 0,
                )
            )
            assert deferred_count is not None

        # 5. Once A's active lease completes, A continues making forward progress (no starvation of A).
        a_leased = second if second.tenant_id == tenant_a else third
        assert a_leased.lease_token is not None
        with tenant_scope(tenant_a):
            assert await VideoProjectOutboxRepository(
                db_session, tenant_id=tenant_a
            ).mark_published(event_id=a_leased.id, lease_token=a_leased.lease_token)
            # Fast-forward backoff availability on A's next deferred row.
            await db_session.execute(
                update(VideoProjectOutboxEventRecord)
                .where(
                    VideoProjectOutboxEventRecord.tenant_id == tenant_a,
                    VideoProjectOutboxEventRecord.delivery_state == "pending",
                )
                .values(available_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        fifth = await sys_outbox.claim_due_fair(lease_seconds=60, max_batch_in_flight_per_tenant=1)
        assert fifth is not None
        assert fifth.tenant_id == tenant_a
    finally:
        _ACTIVE_TENANT_ID.reset(token)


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

    # max_delivery_age_seconds=0 makes delivery_cycle_started_at <= now immediately
    # without mutating the trigger-protected delivery_cycle_started_at column.
    dead = await ob.dead_letter_due(max_delivery_attempts=5, max_delivery_age_seconds=0)
    assert dead is None

    # Contrast: a non-fairness-deferred aged event STILL dead-letters on OUTBOX_MAX_DELIVERY_AGE.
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
