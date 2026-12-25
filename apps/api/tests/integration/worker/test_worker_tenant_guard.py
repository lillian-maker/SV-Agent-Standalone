from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.models import JobRecord
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION, tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectRecord,
    WorkerDeadLetterRecord,
)
from app.domain.jobs.entities import JobState, JobType
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.worker import tasks as worker_tasks

pytestmark = pytest.mark.no_test_tenant_scope

TENANT_A = UUID("aaaa1111-1111-4111-8111-111111111111")
TENANT_B = UUID("bbbb2222-2222-4222-8222-222222222222")


def _fake_task(*, task_id: str = "celery-tenant-test") -> SimpleNamespace:
    return SimpleNamespace(
        request=SimpleNamespace(retries=0, id=task_id, delivery_info={}),
        max_retries=3,
    )


async def _seed_tenants(database_url: str) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            for tid, name in ((TENANT_A, "Worker Tenant A"), (TENANT_B, "Worker Tenant B")):
                await conn.execute(
                    text(
                        """
                        INSERT INTO tenants (id, kind, name, status)
                        VALUES (:tid, 'organization', :name, 'active')
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {"tid": tid, "name": name},
                )
    finally:
        await engine.dispose()


async def _seed_job(database_url: str, *, tenant_id: UUID, job_type: JobType) -> UUID:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        job_id = uuid4()
        async with factory() as session, session.begin():
            with tenant_scope(tenant_id):
                session.add(
                    JobRecord(
                        id=job_id,
                        tenant_id=tenant_id,
                        job_type=job_type.value,
                        idempotency_key=f"wtg-{uuid4()}",
                        state=JobState.QUEUED.value,
                        input_digest="a" * 64,
                        attempt_count=0,
                    )
                )
        return job_id
    finally:
        await engine.dispose()


async def _seed_project(database_url: str, *, tenant_id: UUID) -> UUID:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Worker guard test",
            brief={"prompt": "A bottle"},
            now=datetime.now(UTC),
        ).start_current_step()
        async with factory() as session, session.begin():
            with tenant_scope(tenant_id):
                session.add(
                    VideoProjectRecord(
                        id=project.id,
                        tenant_id=tenant_id,
                        scene_key=project.scene.value,
                        title=project.title,
                        brief=project.brief,
                        status=project.status.value,
                        steps=[step.to_dict() for step in project.steps],
                        current_step_index=project.current_step_index,
                        revision=project.revision,
                        created_at=project.created_at,
                        updated_at=project.updated_at,
                    )
                )
        return project.id
    finally:
        await engine.dispose()


async def _fetch_dead_letters(
    database_url: str, entity_id: UUID
) -> list[WorkerDeadLetterRecord]:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            stmt = (
                select(WorkerDeadLetterRecord)
                .where(WorkerDeadLetterRecord.entity_id == entity_id)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
            return list((await session.scalars(stmt)).all())
    finally:
        await engine.dispose()


async def _fetch_job_state(database_url: str, job_id: UUID) -> str:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            row = await session.scalar(
                select(JobRecord.state)
                .where(JobRecord.id == job_id)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
            assert row is not None
            return str(row)
    finally:
        await engine.dispose()


async def _fetch_project_status(database_url: str, project_id: UUID) -> str:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            row = await session.scalar(
                select(VideoProjectRecord.status)
                .where(VideoProjectRecord.id == project_id)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
            assert row is not None
            return str(row)
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("task_kind", "bad_tenant_id", "expect_dead_letter"),
    [
        ("import_product", None, False),
        ("import_product", "not-a-uuid", False),
        ("import_product", str(TENANT_B), True),
        ("generate_script", None, False),
        ("generate_script", "not-a-uuid", False),
        ("generate_script", str(TENANT_B), True),
        ("run_video_project_step", None, False),
        ("run_video_project_step", "not-a-uuid", False),
        ("run_video_project_step", str(TENANT_B), True),
    ],
)
def test_all_worker_tasks_reject_missing_invalid_or_wrong_tenant(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    task_kind: str,
    bad_tenant_id: str | None,
    expect_dead_letter: bool,
) -> None:
    monkeypatch.setattr(worker_tasks.settings, "database_url", test_database_url)
    asyncio.run(_seed_tenants(test_database_url))

    runner_calls = 0

    async def _boom_if_called(*_args: object, **_kwargs: object) -> str:
        nonlocal runner_calls
        runner_calls += 1
        raise AssertionError("Worker runner/provider must not be invoked on bad tenant_id")

    if task_kind == "import_product":
        entity_id = asyncio.run(
            _seed_job(test_database_url, tenant_id=TENANT_A, job_type=JobType.PRODUCT_IMPORT)
        )
        monkeypatch.setattr(worker_tasks, "_run_import", _boom_if_called)
        result = worker_tasks._execute_bounded_task(
            _fake_task(task_id=f"imp-{uuid4().hex[:6]}"),
            task_name="app.worker.tasks.import_product",
            entity_type="job",
            entity_id=entity_id,
            tenant_id=bad_tenant_id,
            runner=lambda: worker_tasks._run_import(entity_id),
        )
        assert asyncio.run(_fetch_job_state(test_database_url, entity_id)) == JobState.QUEUED.value
    elif task_kind == "generate_script":
        entity_id = asyncio.run(
            _seed_job(test_database_url, tenant_id=TENANT_A, job_type=JobType.SCRIPT_GENERATION)
        )
        monkeypatch.setattr(worker_tasks, "_run_generation", _boom_if_called)
        result = worker_tasks._execute_bounded_task(
            _fake_task(task_id=f"gen-{uuid4().hex[:6]}"),
            task_name="app.worker.tasks.generate_script",
            entity_type="job",
            entity_id=entity_id,
            tenant_id=bad_tenant_id,
            runner=lambda: worker_tasks._run_generation(entity_id),
        )
        assert asyncio.run(_fetch_job_state(test_database_url, entity_id)) == JobState.QUEUED.value
    else:
        entity_id = asyncio.run(_seed_project(test_database_url, tenant_id=TENANT_A))
        monkeypatch.setattr(worker_tasks, "_run_video_project_step", _boom_if_called)
        result = worker_tasks._execute_bounded_task(
            _fake_task(task_id=f"vp-{uuid4().hex[:6]}"),
            task_name="app.worker.tasks.run_video_project_step",
            entity_type="video_project",
            entity_id=entity_id,
            tenant_id=bad_tenant_id,
            runner=lambda: worker_tasks._run_video_project_step(entity_id),
        )
        assert asyncio.run(_fetch_project_status(test_database_url, entity_id)) == "running"

    assert result is None
    assert runner_calls == 0

    dead_letters = asyncio.run(_fetch_dead_letters(test_database_url, entity_id))
    if expect_dead_letter:
        assert len(dead_letters) == 1
        assert dead_letters[0].tenant_id == TENANT_A
        assert dead_letters[0].error_code == "TENANT_CONTEXT_MISMATCH"
    else:
        assert dead_letters == []
