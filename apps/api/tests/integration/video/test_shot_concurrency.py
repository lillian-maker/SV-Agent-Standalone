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
