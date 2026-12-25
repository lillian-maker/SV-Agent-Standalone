import asyncio
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.models import JobRecord
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
    WorkerDeadLetterRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_project_executor import StepBlocked
from app.application.video_projects import VideoProjectWorker
from app.domain.jobs.entities import JobState, JobType
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.worker import tasks as worker_tasks
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


def _fake_task(
    *,
    retries: int = 0,
    max_retries: int = 3,
    task_id: str = "celery-test-1",
) -> SimpleNamespace:
    return SimpleNamespace(
        request=SimpleNamespace(retries=retries, id=task_id, delivery_info={}),
        max_retries=max_retries,
    )


async def _seed_running_project(database_url: str) -> VideoProject:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Reliability test",
            brief={
                "product_name": "Bottle",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "warm",
            },
        ).start_current_step()
        async with factory() as session, session.begin():
            await VideoProjectRepository(session).add(project)
        return project
    finally:
        await engine.dispose()


async def _seed_queued_job(database_url: str) -> UUID:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        job_id = uuid4()
        async with factory() as session, session.begin():
            session.add(
                JobRecord(
                    id=job_id,
                    tenant_id=SYNTHETIC_TEST_TENANT_ID,
                    job_type=JobType.SCRIPT_GENERATION.value,
                    idempotency_key=f"timeout-{uuid4()}",
                    state=JobState.QUEUED.value,
                    input_digest="a" * 64,
                    attempt_count=0,
                )
            )
        return job_id
    finally:
        await engine.dispose()


async def _fetch_project_and_dead_letters(
    database_url: str, project_id: UUID
) -> tuple[VideoProjectRecord | None, list[WorkerDeadLetterRecord], list[str]]:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            vp = await session.get(VideoProjectRecord, project_id)
            dl = list(
                (
                    await session.scalars(
                        select(WorkerDeadLetterRecord).where(
                            WorkerDeadLetterRecord.entity_id == project_id
                        )
                    )
                ).all()
            )
            events = list(
                (
                    await session.scalars(
                        select(VideoProjectEventRecord.event_type).where(
                            VideoProjectEventRecord.project_id == project_id
                        )
                    )
                ).all()
            )
            return vp, dl, events
    finally:
        await engine.dispose()


async def _fetch_job(database_url: str, job_id: UUID) -> JobRecord | None:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            return await session.get(JobRecord, job_id)
    finally:
        await engine.dispose()


def test_poison_pill_dead_letters_after_max_retries_and_worker_continues(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_tasks.settings, "database_url", test_database_url)

    # 1. Transient failure at retries == max_retries -> dead-letter, NO retry raised.
    project_exhausted = asyncio.run(_seed_running_project(test_database_url))

    async def boom_transient() -> str | None:
        raise SQLAlchemyError("persistent db outage")

    res = worker_tasks._execute_bounded_task(
        _fake_task(retries=3, max_retries=3, task_id="tx-exhausted"),
        task_name="app.worker.tasks.run_video_project_step",
        entity_type="video_project",
        entity_id=project_exhausted.id,
        tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
        runner=boom_transient,
    )
    assert res is None

    # 2. Permanent poison-pill exception -> dead-letter immediately, worker keeps serving.
    project_poison = asyncio.run(_seed_running_project(test_database_url))

    async def boom_poison() -> str | None:
        raise RuntimeError("corrupt payload poison pill")

    res_poison = worker_tasks._execute_bounded_task(
        _fake_task(retries=0, max_retries=3, task_id="poison-1"),
        task_name="app.worker.tasks.run_video_project_step",
        entity_type="video_project",
        entity_id=project_poison.id,
        tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
        runner=boom_poison,
    )
    assert res_poison is None

    # 3. Healthy task on same worker succeeds afterward.
    project_ok = asyncio.run(_seed_running_project(test_database_url))

    async def healthy() -> str | None:
        return str(project_ok.id)

    assert (
        worker_tasks._execute_bounded_task(
            _fake_task(retries=0, max_retries=3, task_id="healthy-1"),
            task_name="app.worker.tasks.run_video_project_step",
            entity_type="video_project",
            entity_id=project_ok.id,
            tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
            runner=healthy,
        )
        == str(project_ok.id)
    )

    ex_row, dl_ex, _ = asyncio.run(
        _fetch_project_and_dead_letters(test_database_url, project_exhausted.id)
    )
    po_row, dl_po, _ = asyncio.run(
        _fetch_project_and_dead_letters(test_database_url, project_poison.id)
    )
    assert ex_row is not None and ex_row.status == "failed"
    assert ex_row.steps[0]["error_code"] == "STEP_RETRY_EXHAUSTED"
    assert len(dl_ex) == 1 and dl_ex[0].error_code == "STEP_RETRY_EXHAUSTED"
    assert po_row is not None and po_row.status == "failed"
    assert po_row.steps[0]["error_code"] == "STEP_EXECUTION_FAILED"
    assert len(dl_po) == 1 and dl_po[0].error_code == "STEP_EXECUTION_FAILED"


def test_soft_time_limit_dead_letters_video_project_and_job_without_retry(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_tasks.settings, "database_url", test_database_url)
    project = asyncio.run(_seed_running_project(test_database_url))
    job_id = asyncio.run(_seed_queued_job(test_database_url))

    async def hang() -> str | None:
        raise SoftTimeLimitExceeded()

    assert (
        worker_tasks._execute_bounded_task(
            _fake_task(retries=0, max_retries=3, task_id="timeout-vp"),
            task_name="app.worker.tasks.run_video_project_step",
            entity_type="video_project",
            entity_id=project.id,
            tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
            runner=hang,
        )
        is None
    )
    assert (
        worker_tasks._execute_bounded_task(
            _fake_task(retries=0, max_retries=3, task_id="timeout-job"),
            task_name="app.worker.tasks.generate_script",
            entity_type="job",
            entity_id=job_id,
            tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
            runner=hang,
        )
        is None
    )

    vp_row, _, vp_events = asyncio.run(
        _fetch_project_and_dead_letters(test_database_url, project.id)
    )
    job_row = asyncio.run(_fetch_job(test_database_url, job_id))
    assert vp_row is not None and vp_row.status == "failed"
    assert vp_row.execution_lease_token is None
    assert vp_row.steps[0]["error_code"] == "STEP_EXECUTION_TIMEOUT"
    assert "video.project.step_dead_lettered" in vp_events
    assert job_row is not None and job_row.state == JobState.FAILED.value
    assert job_row.error_code == "TASK_EXECUTION_TIMEOUT"


def test_unreconciled_paid_submit_stays_failed_without_celery_retry(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_tasks.settings, "database_url", test_database_url)
    project = asyncio.run(_seed_running_project(test_database_url))

    class _UnreconciledExecutor:
        async def execute(self, _project: object, _step: object) -> dict[str, object]:
            raise StepBlocked("VIDEO_SUBMIT_UNRECONCILED", "submit outcome unknown")

    async def run_step() -> str | None:
        engine = create_async_engine(test_database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            await VideoProjectWorker(factory, _UnreconciledExecutor()).execute_current(
                project.id
            )
            return str(project.id)
        finally:
            await engine.dispose()

    result = worker_tasks._execute_bounded_task(
        _fake_task(retries=0, max_retries=3, task_id="unrec-1"),
        task_name="app.worker.tasks.run_video_project_step",
        entity_type="video_project",
        entity_id=project.id,
        tenant_id=str(SYNTHETIC_TEST_TENANT_ID),
        runner=run_step,
    )
    assert result == str(project.id)
    vp_row, dl_rows, _ = asyncio.run(
        _fetch_project_and_dead_letters(test_database_url, project.id)
    )
    assert vp_row is not None and vp_row.status == "failed"
    assert vp_row.steps[0]["error_code"] == "VIDEO_SUBMIT_UNRECONCILED"
    assert dl_rows == []
