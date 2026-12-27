"""Multi-connection concurrency tests for DB-level shot limits and deadlock-free locking."""

from __future__ import annotations

import asyncio
import os

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.domain.video.shots import ShotConcurrencyLimitError, ShotSubmitActiveError
from tests.integration.video.test_multishot_pipeline_integration import (
    _seed_storyboard,
    _seed_tenant_with_credits,
)


def _conc_url() -> str:
    url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    assert url, "SV_CONCURRENCY_TEST_DATABASE_URL or TEST_DATABASE_URL is required"
    return url


async def test_same_shot_double_dispatch_allows_only_one() -> None:
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            project, shots = await VideoShotService(
                session, tenant_id=tenant_id
            ).create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    brief={
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
        target_shot = shots[0].id

        async def _try_dispatch() -> str:
            with tenant_scope(tenant_id):
                async with factory() as s, s.begin():
                    try:
                        await VideoShotService(
                            s, tenant_id=tenant_id
                        ).dispatch_shot_generation(project.id, target_shot)
                        return "ok"
                    except ShotSubmitActiveError:
                        return "active"

        outcomes = await asyncio.gather(_try_dispatch(), _try_dispatch())
        assert sorted(outcomes) == ["active", "ok"]
    finally:
        await engine.dispose()


async def test_five_concurrent_shots_enforces_db_cap_3_without_deadlock() -> None:
    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=5, shot_duration=3
            )
            project, shots = await VideoShotService(
                session, tenant_id=tenant_id
            ).create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    brief={
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )

        async def _dispatch_shot(shot_id) -> str:
            with tenant_scope(tenant_id):
                async with factory() as s, s.begin():
                    try:
                        await VideoShotService(
                            s, tenant_id=tenant_id
                        ).dispatch_shot_generation(project.id, shot_id)
                        return "ok"
                    except ShotConcurrencyLimitError:
                        return "capped"

        async def _concurrent_ledger_lock(i: int) -> str:
            with tenant_scope(tenant_id):
                async with factory() as s, s.begin():
                    await PointsLedgerRepository(s, tenant_id=tenant_id).lock_tenant_account()
                    return f"locked-{i}"

        tasks = [_dispatch_shot(shot.id) for shot in shots] + [
            _concurrent_ledger_lock(i) for i in range(3)
        ]
        results = await asyncio.gather(*tasks)
        assert results.count("ok") == 3
        assert results.count("capped") == 2
        assert sum(1 for r in results if r.startswith("locked-")) == 3
    finally:
        await engine.dispose()


async def test_duplicate_concurrent_execution_of_same_shot_version_uses_lease(
    tmp_path,
    monkeypatch,
) -> None:
    from app.application.video_project_journal import DbVideoProjectStepJournal
    from app.application.video_shot_executor import VideoShotExecutor
    from app.application.video_stream_events import VideoStreamEventService
    from app.domain.video.contracts import VideoTaskState
    from app.domain.video.shots import ShotStatus
    from app.ports.video_provider import VideoSubmission, VideoTaskStatus
    from tests.integration.video.test_multishot_pipeline_integration import (
        _FakeAssembler,
        _FakeIntake,
        _FakeProbe,
    )

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    class _SlowSubmitFakeVideo:
        provider_label = "fake_tokenhub"

        def __init__(self) -> None:
            self.submits: list[str] = []

        async def submit(self, request) -> VideoSubmission:
            await asyncio.sleep(0.15)
            self.submits.append(request.idempotency_key)
            return VideoSubmission(
                provider=self.provider_label,
                model=request.model,
                task_id=f"task-{len(self.submits)}",
                state=VideoTaskState.QUEUED,
            )

        async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
            return VideoTaskStatus(
                task_id=submission.task_id,
                state=VideoTaskState.SUCCEEDED,
                output_url=f"https://fake.local/{submission.task_id}.mp4",
            )

    engine = create_async_engine(_conc_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            project, shots = await VideoShotService(
                session, tenant_id=tenant_id
            ).create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    brief={
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            disp = await VideoShotService(session, tenant_id=tenant_id).dispatch_shot_generation(
                project.id, shots[0].id
            )

        fake_video = _SlowSubmitFakeVideo()
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=fake_video,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tenant_id,
            )
            r1, r2 = await asyncio.gather(
                executor.execute_shot_version(project.id, disp.version.id, tenant_id=tenant_id),
                executor.execute_shot_version(project.id, disp.version.id, tenant_id=tenant_id),
            )
            assert len(fake_video.submits) == 1
            assert ShotStatus.SUCCEEDED in (r1.status, r2.status)
            assert ShotStatus.RECONCILING not in (r1.status, r2.status)

            async with factory() as session:
                events = await VideoStreamEventService(session, tenant_id=tenant_id).list_after(
                    project.id
                )
                assert all(e.event_type != "shot.reconcile_required" for e in events)
    finally:
        await engine.dispose()
