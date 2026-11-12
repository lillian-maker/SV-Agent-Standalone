"""Worker credential-resolution failures must land a terminal state.

Without an explicit catch, CredentialEncryptionUnavailable and
ProviderCredentialInvalid escape the task bodies, Celery crash-loops on
redelivery (acks are disabled on failure), and the Job/step stays QUEUED or
RUNNING forever. These tests drive the real task functions against the
disposable database: REM_DATABASE_URL equals TEST_DATABASE_URL in CI, so
pointing settings at the test database reproduces the worker environment.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.models import JobRecord
from app.adapters.db.video_generation_models import (
    VideoGenerationEventRecord,
    VideoGenerationRecord,
)
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)
from app.worker import tasks as worker_tasks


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
async def test_video_generation_fails_closed_on_credential_resolution_error(
    worker_database_url: str,
    broken_credential_resolution_factory: Exception,
) -> None:
    engine = create_async_engine(worker_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        generation_id = uuid4()
        now = datetime.now(UTC)
        async with factory() as session, session.begin():
            await session.execute(
                insert(VideoGenerationRecord).values(
                    id=generation_id,
                    idempotency_key=f"cred-fail-{uuid4()}",
                    input_digest="b" * 64,
                    scene_key="fast_mode",
                    prompt="a white baby bottle on a clean kitchen counter",
                    model="pixverse-video-c1",
                    fallback_model="pixverse-video-c1",
                    duration_seconds=5,
                    resolution="720p",
                    aspect_ratio="9:16",
                    audio=False,
                    status="queued",
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
            )

        await worker_tasks._run_video_generation(generation_id)

        async with factory() as session:
            stored = await session.get(VideoGenerationRecord, generation_id)
            events = (
                (
                    await session.execute(
                        select(VideoGenerationEventRecord.event_type).where(
                            VideoGenerationEventRecord.generation_id == generation_id
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert stored is not None
        assert stored.status == "failed"
        assert stored.error_code == "PROVIDER_MISCONFIGURED"
        assert "video.generation.failed" in events
    finally:
        await engine.dispose()
