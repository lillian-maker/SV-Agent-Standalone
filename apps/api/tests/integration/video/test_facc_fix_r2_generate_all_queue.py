"""F-ACC-R2-002 regression tests: generate-all queuing, idempotent auto-continuation, cancel & pause/resume."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.domain.video.budget import BudgetLimits
from app.domain.video.shots import MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT, ShotStatus
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _FakeAssembler,
    _FakeIntake,
    _FakeProbe,
    _FakeTtsProvider,
    _FakeVideoProvider,
    _seed_storyboard,
    _seed_tenant_with_credits,
)


def _conc_url() -> str:
    return os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or _db_url()


async def _create_multishot_project(
    factory: async_sessionmaker,
    *,
    shot_count: int,
    shot_duration: int,
    target_duration_seconds: int,
    credits: int = 50_000,
    title: str = "F-ACC-R2-002 queue test",
):
    async with factory() as s, s.begin():
        tid = await _seed_tenant_with_credits(s, credits=credits)
        sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
            s, tid, shot_count=shot_count, shot_duration=shot_duration
        )
        svc = VideoShotService(s, tenant_id=tid)
        proj, shots = await svc.create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=sb_id,
                title=title,
                brief={
                    "voice_id": "voice-uniform-1",
                    "tts_speed": 1.0,
                    "aspect_ratio": "9:16",
                    "selling_points": ["12 hours insulation"],
                    "usage_scene": "commute",
                    "tone": "warm",
                },
                target_duration_seconds=target_duration_seconds,
                skip_script_gate=True,
            )
        )
        return tid, proj, shots


def _build_executor(
    factory: async_sessionmaker,
    tmp_path: Path,
    tid: UUID,
    *,
    video_provider: _FakeVideoProvider | None = None,
    tts_provider: _FakeTtsProvider | None = None,
    target_duration_seconds: int = 30,
) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=video_provider or _FakeVideoProvider(),
        tts_provider=tts_provider or _FakeTtsProvider(),
        intake=_FakeIntake(),
        probe=_FakeProbe(),
        assembler=_FakeAssembler(),
        journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
        output_root=tmp_path,
        budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=target_duration_seconds),
        tenant_id=tid,
        poll_interval_seconds=0.01,
        requeue_on_poll_pending=False,
    )


async def _run_all_active_until_idle(
    factory: async_sessionmaker,
    executor: VideoShotExecutor,
    tid: UUID,
    project_id: UUID,
    *,
    max_rounds: int = 10,
) -> tuple[int, int]:
    """Execute active shot versions round by round, returning (total_executed, max_concurrent_active)."""
    total_executed = 0
    max_active_seen = 0
    for _ in range(max_rounds):
        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            active_count = await repo.count_active_versions(project_id)
            max_active_seen = max(max_active_seen, active_count)
            vers = await repo.list_project_versions(project_id)
            runnable = [
                v.id
                for v in vers
                if v.status in (ShotStatus.PENDING, ShotStatus.GENERATING)
                and not (
                    v.error_code
                    and (v.error_code == "INSUFFICIENT_CREDITS" or v.error_code.startswith("QUOTA_"))
                )
            ]
        if not runnable:
            break
        for vid in runnable:
            with tenant_scope(tid):
                await executor.execute_shot_version(project_id, vid, tenant_id=tid)
            total_executed += 1
    return total_executed, max_active_seen


async def test_facc_r2_002_four_shot_project_completes_from_single_generate_all(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single generate-all on a 4-shot project dispatches 3, queues 1 (unreserved), and completes 4/4."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # Build a 4-shot 15s project (3s + 4s + 4s + 4s = 15s) by starting from 5x3s and archiving shot 5.
        tid, proj, shots = await _create_multishot_project(
            factory, shot_count=5, shot_duration=3, target_duration_seconds=15, title="4-shot test"
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            svc = VideoShotService(s, tenant_id=tid)
            shots = await svc.archive_shot(proj.id, shots[4].id)
            assert len(shots) == 4
            for idx, sh in enumerate(shots):
                if idx > 0:
                    await VideoShotRepository(s, tenant_id=tid).update_shot(
                        proj.id, sh.id, values={"duration_seconds": 4}
                    )
            plan = await svc.dispatch_generate_all_shots_with_queue(proj.id)
            assert len(plan.dispatched) == MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT == 3
            assert len(plan.queued_shot_ids) == 1
            assert plan.queued_shot_ids == (shots[3].id,)

            # Queued shot 4 MUST have 0 versions and 0 reserved credits.
            repo = VideoShotRepository(s, tenant_id=tid)
            assert await repo.list_shot_versions(proj.id, shots[3].id) == []
            events = await VideoStreamEventService(s, tenant_id=tid).list_after(proj.id)
            queued_events = [e for e in events if e.event_type == "shot.queued"]
            assert len(queued_events) == 1
            assert queued_events[0].payload["shot_id"] == str(shots[3].id)

        executor = _build_executor(factory, tmp_path, tid, target_duration_seconds=15)
        executed, max_active = await _run_all_active_until_idle(factory, executor, tid, proj.id)
        assert executed == 4
        assert max_active <= 3

        async with factory() as s:
            bind_session_tenant(s, tid)
            final_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(proj.id)
            assert all(sh.status is ShotStatus.SUCCEEDED for sh in final_shots)
            summary = await PointsLedgerRepository(s, tenant_id=tid).get_project_summary(proj.id)
            assert summary.credits_reserved_active == 0
            assert summary.credits_settled > 0
            ledger_totals = (
                await s.execute(
                    text(
                        "SELECT "
                        "COALESCE(SUM(CASE WHEN entry_type = 'reserve' THEN credits ELSE 0 END), 0), "
                        "COALESCE(SUM(CASE WHEN entry_type = 'settle' THEN credits ELSE 0 END), 0), "
                        "COALESCE(SUM(CASE WHEN entry_type = 'release' THEN credits ELSE 0 END), 0) "
                        "FROM points_ledger_entries WHERE project_id = :pid"
                    ),
                    {"pid": proj.id},
                )
            ).one()
            assert ledger_totals[0] == ledger_totals[1] + ledger_totals[2]
    finally:
        await engine.dispose()


async def test_facc_r2_002_six_shot_project_completes_respecting_cap_3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single generate-all on a 6-shot (6x5s=30s) project completes all 6/6, never >3 active."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj, shots = await _create_multishot_project(
            factory, shot_count=6, shot_duration=5, target_duration_seconds=30, title="6-shot test"
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            plan = await VideoShotService(s, tenant_id=tid).dispatch_generate_all_shots_with_queue(
                proj.id
            )
            assert len(plan.dispatched) == 3
            assert list(plan.queued_shot_ids) == [sh.id for sh in shots[3:]]

        executor = _build_executor(factory, tmp_path, tid, target_duration_seconds=30)
        executed, max_active = await _run_all_active_until_idle(factory, executor, tid, proj.id)
        assert executed == 6
        assert max_active <= 3

        async with factory() as s:
            bind_session_tenant(s, tid)
            final_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(proj.id)
            assert len(final_shots) == 6
            assert all(sh.status is ShotStatus.SUCCEEDED for sh in final_shots)
            ob_count = len(
                list(
                    await s.scalars(
                        select(VideoProjectOutboxEventRecord.id).where(
                            VideoProjectOutboxEventRecord.project_id == proj.id
                        )
                    )
                )
            )
            assert ob_count == 6
    finally:
        await engine.dispose()


async def test_facc_r2_002_concurrent_completions_advance_exact_count_without_race(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two shots finishing simultaneously on separate DB connections advance EXACTLY 2 queued shots."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj, shots = await _create_multishot_project(
            factory, shot_count=6, shot_duration=5, target_duration_seconds=30, title="race test"
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            plan = await VideoShotService(s, tenant_id=tid).dispatch_generate_all_shots_with_queue(
                proj.id
            )
            assert len(plan.dispatched) == 3
            assert len(plan.queued_shot_ids) == 3

        executor = _build_executor(factory, tmp_path, tid, target_duration_seconds=30)
        v1, v2 = plan.dispatched[0].version.id, plan.dispatched[1].version.id

        with tenant_scope(tid):
            await asyncio.gather(
                executor.execute_shot_version(proj.id, v1, tenant_id=tid),
                executor.execute_shot_version(proj.id, v2, tenant_id=tid),
            )

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            assert await repo.count_active_versions(proj.id) == 3
            shot4_vers = await repo.list_shot_versions(proj.id, shots[3].id)
            shot5_vers = await repo.list_shot_versions(proj.id, shots[4].id)
            shot6_vers = await repo.list_shot_versions(proj.id, shots[5].id)
            assert len(shot4_vers) == 1
            assert len(shot5_vers) == 1
            assert len(shot6_vers) == 0

        # Finish remaining 4 shots (3, 4, 5, then auto-dispatched 6).
        executed, max_active = await _run_all_active_until_idle(factory, executor, tid, proj.id)
        assert executed == 4
        assert max_active <= 3

        async with factory() as s:
            bind_session_tenant(s, tid)
            final_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(proj.id)
            assert all(sh.status is ShotStatus.SUCCEEDED for sh in final_shots)
    finally:
        await engine.dispose()


async def test_facc_r2_002_cancel_project_and_single_shot_stop_queued_continuation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling either the project or a single shot clears the queue so remaining shots never auto-dispatch."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # Case A: Project cancel clears queue.
        tid_a, proj_a, _shots_a = await _create_multishot_project(
            factory, shot_count=5, shot_duration=6, target_duration_seconds=30, title="cancel proj"
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid_a)
            svc = VideoShotService(s, tenant_id=tid_a)
            plan_a = await svc.dispatch_generate_all_shots_with_queue(proj_a.id)
            assert len(plan_a.dispatched) == 3
            assert len(plan_a.queued_shot_ids) == 2
            await svc.cancel_project(proj_a.id)

        exec_a = _build_executor(factory, tmp_path, tid_a, target_duration_seconds=30)
        for d in plan_a.dispatched:
            with tenant_scope(tid_a):
                await exec_a.execute_shot_version(proj_a.id, d.version.id, tenant_id=tid_a)

        async with factory() as s:
            bind_session_tenant(s, tid_a)
            repo = VideoShotRepository(s, tenant_id=tid_a)
            for qid in plan_a.queued_shot_ids:
                assert await repo.list_shot_versions(proj_a.id, qid) == []
                sh = await repo.get_shot(proj_a.id, qid)
                assert sh is not None and sh.status is ShotStatus.CANCELLED

        # Case B: Single-shot cancel clears queue so finishing other active shots does NOT advance queued shots.
        tid_b, proj_b, shots_b = await _create_multishot_project(
            factory, shot_count=5, shot_duration=6, target_duration_seconds=30, title="cancel shot"
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid_b)
            svc = VideoShotService(s, tenant_id=tid_b)
            plan_b = await svc.dispatch_generate_all_shots_with_queue(proj_b.id)
            assert len(plan_b.dispatched) == 3
            assert len(plan_b.queued_shot_ids) == 2
            await svc.cancel_shot(proj_b.id, shots_b[0].id)

        exec_b = _build_executor(factory, tmp_path, tid_b, target_duration_seconds=30)
        for d in plan_b.dispatched[1:]:
            with tenant_scope(tid_b):
                await exec_b.execute_shot_version(proj_b.id, d.version.id, tenant_id=tid_b)

        async with factory() as s:
            bind_session_tenant(s, tid_b)
            repo = VideoShotRepository(s, tenant_id=tid_b)
            for qid in plan_b.queued_shot_ids:
                assert await repo.list_shot_versions(proj_b.id, qid) == []
                sh = await repo.get_shot(proj_b.id, qid)
                assert sh is not None and sh.status is ShotStatus.PENDING
    finally:
        await engine.dispose()


async def test_facc_r2_002_insufficient_credits_pauses_queue_and_resumes_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When an active shot hits INSUFFICIENT_CREDITS, it reverts to PENDING, queued shots pause without failing, and topping up + re-dispatching finishes all shots."""

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # 5 shots x 6s = 30s. Each 6s shot needs ~154-200 cr; give only 220 cr so shot 1 succeeds
        # and shot 2 hits INSUFFICIENT_CREDITS cleanly.
        tid, proj, _shots = await _create_multishot_project(
            factory,
            shot_count=5,
            shot_duration=6,
            target_duration_seconds=30,
            credits=220,
            title="pause resume test",
        )
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            plan = await VideoShotService(s, tenant_id=tid).dispatch_generate_all_shots_with_queue(
                proj.id
            )
            assert len(plan.dispatched) == 3
            assert len(plan.queued_shot_ids) == 2

        executor = _build_executor(factory, tmp_path, tid, target_duration_seconds=30)
        # First exhaust balance so shot 2 hits INSUFFICIENT_CREDITS and pauses the queue.
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(10)
        with tenant_scope(tid):
            r2 = await executor.execute_shot_version(proj.id, plan.dispatched[1].version.id, tenant_id=tid)
        assert r2.status is ShotStatus.PENDING
        assert r2.error_code == "INSUFFICIENT_CREDITS"

        # Now fund just enough for shot 1 to succeed and verify finishing shot 1 does NOT
        # auto-dispatch queued shots 4 & 5 while queue is paused!
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(220)
        with tenant_scope(tid):
            r1 = await executor.execute_shot_version(proj.id, plan.dispatched[0].version.id, tenant_id=tid)
        assert r1.status is ShotStatus.SUCCEEDED

        async with factory() as s:
            bind_session_tenant(s, tid)
            repo = VideoShotRepository(s, tenant_id=tid)
            for qid in plan.queued_shot_ids:
                assert await repo.list_shot_versions(proj.id, qid) == []
                sh = await repo.get_shot(proj.id, qid)
                assert sh is not None and sh.status is ShotStatus.PENDING
            brief = await s.scalar(
                text("SELECT brief FROM video_projects WHERE id = :id"), {"id": proj.id}
            )
            assert isinstance(brief, dict)
            q_meta = brief.get("generate_all_queue")
            assert isinstance(q_meta, dict)
            assert q_meta.get("paused_reason") == "INSUFFICIENT_CREDITS"

        # Top up credits and resume via generate-all.
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(50_000)
            await VideoShotService(s, tenant_id=tid).dispatch_generate_all_shots_with_queue(proj.id)

        await _run_all_active_until_idle(factory, executor, tid, proj.id)
        async with factory() as s:
            bind_session_tenant(s, tid)
            final_shots = await VideoShotRepository(s, tenant_id=tid).list_shots(proj.id)
            assert all(sh.status is ShotStatus.SUCCEEDED for sh in final_shots)
            summary = await PointsLedgerRepository(s, tenant_id=tid).get_project_summary(proj.id)
            assert summary.credits_reserved_active == 0
    finally:
        await engine.dispose()


async def test_advance_queued_shots_requeues_on_concurrency_limit_and_drops_on_submit_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """W4-FIX2 Item 5: ShotConcurrencyLimitError keeps shot queued & stops dispatching; ShotSubmitActiveError drops it."""
    from app.application.video_shots import ShotConcurrencyLimitError, ShotSubmitActiveError

    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj, shots = await _create_multishot_project(
            factory, shot_count=5, shot_duration=6, target_duration_seconds=30, title="requeue test"
        )
        q_ids = [str(shots[2].id), str(shots[3].id), str(shots[4].id)]
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            await s.execute(
                text(
                    "UPDATE video_projects "
                    "SET brief = jsonb_set(brief, '{generate_all_queue}', "
                    "jsonb_build_object('shot_ids', CAST(:ids AS jsonb), 'paused_reason', CAST(NULL AS text))) "
                    "WHERE id = :pid"
                ),
                {"ids": __import__("json").dumps(q_ids), "pid": proj.id},
            )

        calls: list[UUID] = []

        async def _fake_dispatch(self, project_id: UUID, shot_id: UUID, **_kw):
            calls.append(shot_id)
            if shot_id == shots[2].id:
                raise ShotSubmitActiveError("already active")
            if shot_id == shots[3].id:
                raise ShotConcurrencyLimitError("cap hit")
            raise AssertionError(f"Should not try to dispatch shot {shot_id} after concurrency cap")

        monkeypatch.setattr(VideoShotService, "dispatch_shot_generation", _fake_dispatch)

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            res = await VideoShotService(s, tenant_id=tid).advance_queued_shots(proj.id)
            assert res == []

        assert calls == [shots[2].id, shots[3].id]
        async with factory() as s:
            bind_session_tenant(s, tid)
            brief = await s.scalar(
                text("SELECT brief FROM video_projects WHERE id = :id"), {"id": proj.id}
            )
            assert isinstance(brief, dict)
            q_meta = brief.get("generate_all_queue")
            assert isinstance(q_meta, dict), f"Queue was wrongly cleared: {brief}"
            # shot[2] dropped (ShotSubmitActiveError); shot[3] & shot[4] kept queued!
            assert q_meta.get("shot_ids") == [str(shots[3].id), str(shots[4].id)]
    finally:
        await engine.dispose()

