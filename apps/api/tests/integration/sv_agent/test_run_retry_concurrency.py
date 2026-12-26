from __future__ import annotations

import asyncio
import os
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.sv_agent_models import SvRunRecord
from app.adapters.db.sv_agent_repository import RunWriteResult, SvAgentRepository
from app.domain.sv_agent.entities import (
    GoalTrack,
    PerformanceWindow,
    RightsState,
    RunState,
    TargetPlatform,
    Task,
    TaskBrief,
)
from app.domain.sv_agent.errors import RunAlreadySuperseded
from app.domain.sv_agent.runtime_records import ActorKind, ActorStamp

HUMAN = ActorStamp(kind=ActorKind.HUMAN, ref="usr-retry-tester")
AGENT = ActorStamp(kind=ActorKind.AGENT, ref="sv-agent")


def _database_url() -> str:
    value = os.getenv("SV_CONCURRENCY_TEST_DATABASE_URL")
    if not value:
        pytest.skip("SV_CONCURRENCY_TEST_DATABASE_URL is required for concurrency tests")
    return value


async def _seed_failed_run(sessions: async_sessionmaker) -> tuple[UUID, UUID]:
    task = Task.new(
        TaskBrief.create(
            goal_track=GoalTrack.BRAND_VOICE_SOCIAL_RESONANCE,
            decision_question="Which concept should be retried after failure?",
            subject="Synthetic retry concurrency subject",
            platform=TargetPlatform.TIKTOK_SHOP,
            market="US",
            language="en-US",
            performance_window=PerformanceWindow(
                start=date(2026, 9, 1),
                end=date(2026, 9, 14),
                timezone="America/Los_Angeles",
            ),
            stop_condition="Stop before external dispatch.",
            initial_rights_state=RightsState.ANALYSIS_ONLY,
        ),
        id=uuid4(),
        created_at=datetime.now(UTC),
    )
    failed_run_id = uuid4()
    now = datetime.now(UTC)
    async with sessions() as session:
        await SvAgentRepository(session).create_task(
            task,
            idempotency_key=f"create-{task.id}",
            initiated_by=HUMAN,
            executed_by=AGENT,
        )
        session.add(
            SvRunRecord(
                id=failed_run_id,
                task_id=task.id,
                task_revision=task.revision,
                revision=4,
                state=RunState.FAILED.value,
                primary_mechanism="experience-pov",
                creative_dimension="experience_pov",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return task.id, failed_run_id


async def test_concurrent_retry_runs_distinct_keys_allow_exactly_one_replacement() -> None:
    engine = create_async_engine(_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        task_id, failed_run_id = await _seed_failed_run(sessions)

        async def retry_once(key: str) -> RunWriteResult:
            async with sessions() as session:
                result = await SvAgentRepository(session).create_retry_run(
                    task_id=task_id,
                    failed_run_id=failed_run_id,
                    idempotency_key=key,
                    initiated_by=HUMAN,
                    executed_by=AGENT,
                )
                await session.commit()
                return result

        outcomes = await asyncio.gather(
            retry_once(f"retry-a-{uuid4().hex[:8]}"),
            retry_once(f"retry-b-{uuid4().hex[:8]}"),
            return_exceptions=True,
        )
        successes = [o for o in outcomes if isinstance(o, RunWriteResult)]
        conflicts = [o for o in outcomes if isinstance(o, RunAlreadySuperseded)]
        assert len(successes) == 1, f"expected 1 success, got {outcomes}"
        assert len(conflicts) == 1, f"expected 1 RunAlreadySuperseded, got {outcomes}"

        async with sessions() as check:
            replacement_count = await check.scalar(
                select(func.count(SvRunRecord.id)).where(
                    SvRunRecord.supersedes_run_id == failed_run_id
                )
            )
            assert replacement_count == 1
            assert successes[0].run.supersedes_run_id == failed_run_id
    finally:
        await engine.dispose()


async def test_concurrent_retry_runs_same_key_converge_idempotently() -> None:
    engine = create_async_engine(_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        task_id, failed_run_id = await _seed_failed_run(sessions)
        shared_key = f"retry-same-{uuid4().hex[:8]}"

        async def retry_once() -> RunWriteResult:
            async with sessions() as session:
                result = await SvAgentRepository(session).create_retry_run(
                    task_id=task_id,
                    failed_run_id=failed_run_id,
                    idempotency_key=shared_key,
                    initiated_by=HUMAN,
                    executed_by=AGENT,
                )
                await session.commit()
                return result

        first, second = await asyncio.gather(retry_once(), retry_once())
        assert sorted((first.replayed, second.replayed)) == [False, True]
        assert first.run.id == second.run.id
        assert first.run.supersedes_run_id == failed_run_id
        assert first.event_sequence == second.event_sequence
    finally:
        await engine.dispose()
