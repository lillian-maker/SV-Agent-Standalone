"""W5-FIX3 deterministic barrier regression tests for FOR UPDATE lock scope on joined queries.

Covers:
1. Two concurrent shot settlements on the same project synchronizing after
   PointsLedgerService.settle (which holds FOR KEY SHARE on video_projects via FK)
   and before VideoProjectSubmitRepository.update_attempt -> get_attempt(for_update=True).
2. Two concurrent shot releases on the same project synchronizing after
   PointsLedgerService.release and before VideoShotRepository.update_shot_version ->
   get_shot_version(for_update=True).
3. Direct lock_timeout proof that get_shot, get_shot_by_id, get_shot_version, and
   get_attempt with for_update=True do NOT lock video_projects while another transaction
   holds FOR KEY SHARE on video_projects.
4. Tenant isolation preservation with with_for_update(of=...).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_submit_repository import VideoProjectSubmitRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.points_ledger import PointsLedgerService
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.domain.video.budget import BudgetLimits
from app.domain.video.shots import ShotStatus
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _seed_storyboard,
    _seed_tenant_with_credits,
)


def _conc_url() -> str:
    return os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or _db_url()


async def _seed_two_shot_accepted_attempts(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, UUID, UUID, UUID, UUID, UUID, UUID, UUID]:
    """Create a 2-shot project with 2 accepted submit attempts and active ledger reserves."""
    async with factory() as s, s.begin():
        tid = await _seed_tenant_with_credits(s, credits=50_000)
        sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
            s, tid, shot_count=5, shot_duration=3
        )
        svc = VideoShotService(s, tenant_id=tid)
        proj, _shots = await svc.create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=sb_id,
                title="W5-FIX3 lock scope regression",
                brief={
                    "voice_id": "voice-uniform-1",
                    "tts_speed": 1.0,
                    "aspect_ratio": "9:16",
                    "selling_points": ["12 hours insulation"],
                    "usage_scene": "commute",
                    "tone": "warm",
                },
                target_duration_seconds=15,
                skip_script_gate=True,
            )
        )
        dispatched = await svc.dispatch_generate_all_shots_with_queue(proj.id)
        assert len(dispatched.dispatched) >= 2
        shot_1 = dispatched.dispatched[0].shot
        ver_1 = dispatched.dispatched[0].version
        shot_2 = dispatched.dispatched[1].shot
        ver_2 = dispatched.dispatched[1].version

    journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
    limits = BudgetLimits.for_multi_shot(target_duration_seconds=15)

    digest_1 = hashlib.sha256(f"digest-shot-1-{ver_1.id}".encode()).hexdigest()
    digest_2 = hashlib.sha256(f"digest-shot-2-{ver_2.id}".encode()).hexdigest()

    with tenant_scope(tid):
        res_1 = await journal.reserve_video_submit(
            proj.id,
            "seedance_clips",
            input_digest=digest_1,
            idempotency_key=f"idem-shot-1-{ver_1.id.hex[:12]}",
            provider="tokenhub",
            model="minimax-video-h3",
            duration_seconds=3.0,
            limits=limits,
            resolution="768P",
            shot_id=shot_1.id,
            shot_version_id=ver_1.id,
        )
        res_2 = await journal.reserve_video_submit(
            proj.id,
            "seedance_clips",
            input_digest=digest_2,
            idempotency_key=f"idem-shot-2-{ver_2.id.hex[:12]}",
            provider="tokenhub",
            model="minimax-video-h3",
            duration_seconds=3.0,
            limits=limits,
            resolution="768P",
            shot_id=shot_2.id,
            shot_version_id=ver_2.id,
        )
        assert res_1.kind == "proceed" and res_1.attempt_id is not None
        assert res_2.kind == "proceed" and res_2.attempt_id is not None

        await journal.mark_submit_accepted(res_1.attempt_id, external_task_id=f"ext-1-{ver_1.id.hex[:8]}")
        await journal.mark_submit_accepted(res_2.attempt_id, external_task_id=f"ext-2-{ver_2.id.hex[:8]}")

    return tid, proj.id, shot_1.id, ver_1.id, res_1.attempt_id, shot_2.id, ver_2.id, res_2.attempt_id


async def test_w5_fix3_concurrent_settle_then_update_attempt_does_not_deadlock() -> None:
    """Two concurrent transactions holding FK FOR KEY SHARE on video_projects can both call update_attempt."""
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, _pid, _s1, _v1, attempt_1, _s2, _v2, attempt_2 = await _seed_two_shot_accepted_attempts(
            factory
        )

        settled_count = 0
        both_settled = asyncio.Event()

        async def _settle_and_close(attempt_id: UUID) -> None:
            nonlocal settled_count
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                settled = await PointsLedgerService(session, tenant_id=tid).settle(
                    reservation_id=attempt_id,
                    outcome="succeeded",
                )
                assert settled is not None
                settled_count += 1
                if settled_count == 2:
                    both_settled.set()
                await asyncio.wait_for(both_settled.wait(), timeout=10.0)
                updated = await VideoProjectSubmitRepository(session, tenant_id=tid).update_attempt(
                    attempt_id,
                    status="reconciled_charged",
                )
                assert updated is not None
                assert updated.status == "reconciled_charged"

        await asyncio.gather(_settle_and_close(attempt_1), _settle_and_close(attempt_2))

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoProjectSubmitRepository(s, tenant_id=tid)
            a1 = await repo.get_attempt(attempt_1)
            a2 = await repo.get_attempt(attempt_2)
            assert a1 is not None and a1.status == "reconciled_charged"
            assert a2 is not None and a2.status == "reconciled_charged"
            settle_rows = list(
                await s.scalars(
                    select(PointsLedgerEntryRecord).where(
                        PointsLedgerEntryRecord.reservation_id.in_([attempt_1, attempt_2]),
                        PointsLedgerEntryRecord.entry_type == "settle",
                    )
                )
            )
            assert len(settle_rows) == 2
    finally:
        await engine.dispose()


async def test_w5_fix3_concurrent_release_then_update_shot_version_does_not_deadlock() -> None:
    """Two concurrent transactions holding FK FOR KEY SHARE on video_projects can both call update_shot_version."""
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, _pid, _s1, ver_1, attempt_1, _s2, ver_2, attempt_2 = await _seed_two_shot_accepted_attempts(
            factory
        )

        released_count = 0
        both_released = asyncio.Event()

        async def _release_and_fail_version(attempt_id: UUID, version_id: UUID) -> None:
            nonlocal released_count
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                released = await PointsLedgerService(session, tenant_id=tid).release(
                    reservation_id=attempt_id,
                    outcome="failed_after_accept",
                    reason_code="TEST_FAIL",
                )
                assert released is not None
                released_count += 1
                if released_count == 2:
                    both_released.set()
                await asyncio.wait_for(both_released.wait(), timeout=10.0)
                await VideoProjectSubmitRepository(session, tenant_id=tid).update_attempt(
                    attempt_id,
                    status="rejected_not_charged",
                    error_code="TEST_FAIL",
                )
                updated = await VideoShotRepository(session, tenant_id=tid).update_shot_version(
                    version_id,
                    values={"status": ShotStatus.FAILED.value},
                )
                assert updated is not None
                assert updated.status is ShotStatus.FAILED

        await asyncio.gather(
            _release_and_fail_version(attempt_1, ver_1),
            _release_and_fail_version(attempt_2, ver_2),
        )

        async with factory() as s:
            bind_session_tenant(s, tid)
            shot_repo = VideoShotRepository(s, tenant_id=tid)
            v1 = await shot_repo.get_shot_version(ver_1)
            v2 = await shot_repo.get_shot_version(ver_2)
            assert v1 is not None and v1.status is ShotStatus.FAILED
            assert v2 is not None and v2.status is ShotStatus.FAILED
    finally:
        await engine.dispose()


async def test_w5_fix3_get_for_update_helpers_do_not_lock_project_row() -> None:
    """While Tx A holds FK FOR KEY SHARE on video_projects, Tx B's child for_update reads must not block."""
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, _s1, _v1, attempt_1, shot_2, ver_2, attempt_2 = (
            await _seed_two_shot_accepted_attempts(factory)
        )

        tx_a_holding = asyncio.Event()
        tx_b_done = asyncio.Event()

        async def _tx_a() -> None:
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                released = await PointsLedgerService(session, tenant_id=tid).release(
                    reservation_id=attempt_1,
                    outcome="failed_after_accept",
                    reason_code="HOLD_KEY_SHARE",
                )
                assert released is not None
                tx_a_holding.set()
                await asyncio.wait_for(tx_b_done.wait(), timeout=10.0)

        async def _tx_b() -> None:
            await asyncio.wait_for(tx_a_holding.wait(), timeout=10.0)
            try:
                async with factory() as session, session.begin():
                    bind_session_tenant(session, tid)
                    await session.execute(text("SET LOCAL lock_timeout = '1000ms'"))
                    shot_repo = VideoShotRepository(session, tenant_id=tid)
                    submit_repo = VideoProjectSubmitRepository(session, tenant_id=tid)
                    assert await shot_repo.get_shot(proj_id, shot_2, for_update=True) is not None
                    assert await shot_repo.get_shot_by_id(shot_2, for_update=True) is not None
                    assert await shot_repo.get_shot_version(ver_2, for_update=True) is not None
                    assert await submit_repo.get_attempt(attempt_2, for_update=True) is not None
            finally:
                tx_b_done.set()

        await asyncio.gather(_tx_a(), _tx_b())
    finally:
        await engine.dispose()


async def test_w5_fix3_for_update_of_preserves_tenant_isolation() -> None:
    """Joined for_update=True queries with explicit of= still reject cross-tenant reads."""
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _tid, proj_id, shot_1, ver_1, attempt_1, _s2, _v2, _a2 = (
            await _seed_two_shot_accepted_attempts(factory)
        )
        async with factory() as s, s.begin():
            other_tid = await _seed_tenant_with_credits(s, credits=100)
            shot_repo = VideoShotRepository(s, tenant_id=other_tid)
            submit_repo = VideoProjectSubmitRepository(s, tenant_id=other_tid)
            assert await submit_repo.get_attempt(attempt_1, for_update=True) is None
            assert await shot_repo.get_shot(proj_id, shot_1, for_update=True) is None
            assert await shot_repo.get_shot_by_id(shot_1, for_update=True) is None
            assert await shot_repo.get_shot_version(ver_1, for_update=True) is None
    finally:
        await engine.dispose()
