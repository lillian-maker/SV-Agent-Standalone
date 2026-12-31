"""F-ACC-007 backend TDD tests: prompt SSE lease release on disconnect/cancel (< 1s, not TTL)."""

from __future__ import annotations

import asyncio
import os
import time
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.studio_models import TenantSseConnectionRecord
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.studio_limits import acquire_sse_connection_lease
from app.application.studio_sse import iter_project_sse_events
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey


def _db_url() -> str:
    return (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ["REM_DATABASE_URL"]
    )


async def _seed_project(factory: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID, UUID]:
    tid = uuid4()
    sess_id = uuid4()
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :n, 'active')"
            ),
            {"id": tid, "n": f"FFIXB-007-{tid.hex[:6]}"},
        )
        bind_session_tenant(s, tid)
        proj = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="SSE lease release test",
            brief={"prompt": "sse", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        await VideoProjectRepository(s, tenant_id=tid).add(proj)
    return tid, proj.id, sess_id


async def _lease_count(factory: async_sessionmaker[AsyncSession], tid: UUID) -> int:
    async with factory() as s:
        bind_session_tenant(s, tid)
        return int(
            await s.scalar(
                select(func.count(TenantSseConnectionRecord.id)).where(
                    TenantSseConnectionRecord.tenant_id == tid
                )
            )
            or 0
        )


async def test_sse_lease_released_immediately_on_is_disconnected() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, pid, sess_id = await _seed_project(factory)
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            lease_id = await acquire_sse_connection_lease(
                s,
                tenant_id=tid,
                project_id=pid,
                session_id=sess_id,
                client_ip_hash="a" * 64,
                max_concurrent=5,
                ttl_seconds=45.0,
            )
        assert await _lease_count(factory, tid) == 1

        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        async def _consume() -> None:
            async for _chunk in iter_project_sse_events(
                session_opener=lambda: factory(),
                project_id=pid,
                tenant_id=tid,
                session_id=sess_id,
                lease_id=lease_id,
                after_sequence=0,
                heartbeat_seconds=15.0,
                max_lifetime_seconds=300.0,
                poll_interval_seconds=0.05,
                is_disconnected=_is_disc,  # type: ignore[call-arg]
            ):
                pass

        task = asyncio.create_task(_consume())
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        disconnected = True
        await asyncio.wait_for(task, timeout=1.0)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.0
        assert await _lease_count(factory, tid) == 0
    finally:
        await engine.dispose()


async def test_sse_lease_released_on_cancel_and_eight_sequential_aborts_no_429() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, pid, sess_id = await _seed_project(factory)
        # Rapidly open and abort 8 sequential streams (max_concurrent=5).
        for _ in range(8):
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                lease_id = await acquire_sse_connection_lease(
                    s,
                    tenant_id=tid,
                    project_id=pid,
                    session_id=sess_id,
                    client_ip_hash="b" * 64,
                    max_concurrent=5,
                    ttl_seconds=45.0,
                )
            gen = iter_project_sse_events(
                session_opener=lambda: factory(),
                project_id=pid,
                tenant_id=tid,
                session_id=sess_id,
                lease_id=lease_id,
                after_sequence=0,
                heartbeat_seconds=15.0,
                max_lifetime_seconds=300.0,
                poll_interval_seconds=0.2,
            )
            task = asyncio.create_task(gen.__anext__())
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, StopAsyncIteration):
                pass
            await gen.aclose()
            assert await _lease_count(factory, tid) == 0
    finally:
        await engine.dispose()
