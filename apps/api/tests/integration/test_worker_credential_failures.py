"""Worker credential-resolution failures must land a terminal state.

Without an explicit catch, CredentialEncryptionUnavailable and
ProviderCredentialInvalid escape the task bodies, Celery crash-loops on
redelivery (acks are disabled on failure), and the Job/step stays QUEUED or
RUNNING forever. These tests drive the real task functions against the
disposable database: REM_DATABASE_URL equals TEST_DATABASE_URL in CI, so
pointing settings at the test database reproduces the worker environment.
"""

from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.models import JobRecord
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.worker import tasks as worker_tasks
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


@pytest.fixture
def broken_credential_resolution_factory(monkeypatch, request):
    exception = request.param

    class BrokenCredentialService:
        async def resolve_route(self, _route: object) -> list[object]:
            raise exception

        async def resolve(self, _key: object) -> object:
            raise exception

    monkeypatch.setattr(
        worker_tasks,
        "build_provider_credential_service",
        lambda _session: BrokenCredentialService(),
    )
    return exception


@pytest.fixture
def worker_database_url(test_database_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(worker_tasks.settings, "database_url", test_database_url)
    return test_database_url


@pytest.mark.parametrize(
    "broken_credential_resolution_factory",
    [CredentialEncryptionUnavailable("no fernet key"), ProviderCredentialInvalid("corrupt")],
    indirect=True,
)
async def test_script_job_fails_closed_on_credential_resolution_error(
    worker_database_url: str,
    broken_credential_resolution_factory: Exception,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_tasks.settings, "script_provider", "openai_compatible")
    engine = create_async_engine(worker_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        job_id = uuid4()
        async with factory() as session, session.begin():
            await session.execute(
                insert(JobRecord).values(
                    id=job_id,
                    tenant_id=SYNTHETIC_TEST_TENANT_ID,
                    job_type="script_generation",
                    idempotency_key=f"cred-fail-{uuid4()}",
                    state="queued",
                    input_digest="a" * 64,
                    attempt_count=0,
                    result_id=uuid4(),
                )
            )

        await worker_tasks._run_generation(job_id)

        async with factory() as session:
            stored = await session.get(JobRecord, job_id)
        assert stored is not None
        assert stored.state == "failed"
        assert stored.error_code == "PROVIDER_MISCONFIGURED"
        assert broken_credential_resolution_factory.__class__.__name__
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "broken_credential_resolution_factory",
    [CredentialEncryptionUnavailable("no fernet key"), ProviderCredentialInvalid("corrupt")],
    indirect=True,
)
async def test_video_project_step_fails_closed_on_credential_resolution_error(
    worker_database_url: str,
    broken_credential_resolution_factory: Exception,
) -> None:
    engine = create_async_engine(worker_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="Cred failure test",
            brief={
                "product_name": "Bottle",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "warm",
            },
        ).start_current_step()
        async with factory() as session, session.begin():
            await session.execute(
                insert(VideoProjectRecord).values(
                    id=project.id,
                    tenant_id=SYNTHETIC_TEST_TENANT_ID,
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

        await worker_tasks._run_video_project_step(project.id)

        async with factory() as session:
            stored = await session.get(VideoProjectRecord, project.id)
            events = (
                (
                    await session.execute(
                        select(VideoProjectEventRecord.event_type).where(
                            VideoProjectEventRecord.project_id == project.id
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert stored is not None
        assert stored.status == "failed"
        assert stored.steps[0]["error_code"] == "PROVIDER_MISCONFIGURED"
        assert "video.project.step_failed" in events
        assert broken_credential_resolution_factory.__class__.__name__
    finally:
        await engine.dispose()
