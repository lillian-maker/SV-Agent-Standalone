"""W5-FIX9 integration tests: truncated/empty TokenHub output settles without freezing."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.providers.fallback_text import FallbackTextProvider
from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    VideoProjectStepExecutor,
)
from app.application.video_project_journal import (
    DbVideoProjectStepJournal,
    find_unreconciled_items,
)
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectRunner,
    VideoProjectService,
)
from app.domain.video.budget import BudgetLimits
from app.domain.video.scenes import SceneKey
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _FakeAssembler,
    _FakeIntake,
    _FakeProbe,
    _FakeVideoProvider,
    _seed_tenant_with_credits,
)


async def _allow_paid(_op: str) -> None:
    return None


async def _mark_outbox_published(
    factory: async_sessionmaker,
    tid: UUID,
    proj_id: UUID,
) -> None:
    async with factory() as s, s.begin():
        bind_session_tenant(s, tid)
        await s.execute(
            update(VideoProjectOutboxEventRecord)
            .where(
                VideoProjectOutboxEventRecord.project_id == proj_id,
                VideoProjectOutboxEventRecord.published_at.is_(None),
            )
            .values(
                delivery_state="published",
                lease_token=None,
                lease_expires_at=None,
                dead_letter_code=None,
                dead_lettered_at=None,
                published_at=datetime.now(UTC),
            )
        )


async def test_truncated_empty_content_settles_by_usage_without_freezing_and_allows_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled", _allow_paid
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid: UUID | None = None
    proj_id: UUID | None = None
    call_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": ""},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1422,
                        "completion_tokens": 2500,
                        "total_tokens": 3922,
                        "completion_tokens_details": {"reasoning_tokens": 2500},
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"prompt": "A clean desk shot."}'},
                    }
                ],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 20,
                    "total_tokens": 520,
                },
            },
        )

    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            proj = await VideoProjectService(s).create(
                VideoProjectCommand(
                    scene=SceneKey.FAST_MODE,
                    title="W5-FIX9 truncated text settle",
                    brief={"prompt": "A thermal bottle on a wooden desk."},
                )
            )
            started = await VideoProjectRunner(s).start_next(proj.id)
            proj_id = started.id

        text_provider = FallbackTextProvider(
            [
                (
                    TokenHubTextProvider(
                        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                        base_url="https://tokenhub.example/v1",
                        api_key="test-secret",
                        thinking="disabled",
                    ),
                    "deepseek-v4.1-flash",
                )
            ]
        )
        executor = VideoProjectStepExecutor(
            text_provider=text_provider,
            video_provider=_FakeVideoProvider(),
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(
                max_credits=10_000, max_paid_submits=10, max_text_calls=10
            ),
        )
        step = started.current_step
        assert step is not None

        with tenant_scope(tid), pytest.raises(StepExecutionFailed) as exc_info:
            await executor.execute(started, step)
        assert exc_info.value.code == "STEP_OUTPUT_INVALID"

        async with factory() as s:
            bind_session_tenant(s, tid)
            summary = await PointsLedgerRepository(s, tenant_id=tid).get_project_summary(proj_id)
            assert summary.credits_reserved_active == 0
            assert summary.credits_settled > 0

            attempts = (
                await s.scalars(
                    select(VideoProjectSubmitAttemptRecord).where(
                        VideoProjectSubmitAttemptRecord.project_id == proj_id,
                        VideoProjectSubmitAttemptRecord.operation == "text",
                    )
                )
            ).all()
            assert len(attempts) == 1
            assert attempts[0].status == "reconciled_charged"
            assert attempts[0].error_code == "STEP_OUTPUT_INVALID"
            assert await find_unreconciled_items(s, proj_id) == []

        # Retrying the same step with valid JSON succeeds without hitting unreconciled/unique constraint.
        with tenant_scope(tid):
            output = await executor.execute(started, step)
        assert output["data"] == {"prompt": "A clean desk shot."}
        assert call_count == 2
    finally:
        if tid is not None and proj_id is not None:
            await _mark_outbox_published(factory, tid, proj_id)
        await engine.dispose()


async def test_unparseable_200_body_freezes_as_text_submit_unreconciled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled", _allow_paid
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid: UUID | None = None
    proj_id: UUID | None = None
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            proj = await VideoProjectService(s).create(
                VideoProjectCommand(
                    scene=SceneKey.FAST_MODE,
                    title="W5-FIX9 unparseable 200 unknown",
                    brief={"prompt": "A thermal bottle on a wooden desk."},
                )
            )
            started = await VideoProjectRunner(s).start_next(proj.id)
            proj_id = started.id

        text_provider = FallbackTextProvider(
            [
                (
                    TokenHubTextProvider(
                        client=httpx.AsyncClient(
                            transport=httpx.MockTransport(
                                lambda _req: httpx.Response(200, text="<html>bad gateway</html>")
                            )
                        ),
                        base_url="https://tokenhub.example/v1",
                        api_key="test-secret",
                    ),
                    "deepseek-v4.1-flash",
                )
            ]
        )
        executor = VideoProjectStepExecutor(
            text_provider=text_provider,
            video_provider=_FakeVideoProvider(),
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(
                max_credits=10_000, max_paid_submits=10, max_text_calls=10
            ),
        )
        step = started.current_step
        assert step is not None

        with tenant_scope(tid), pytest.raises(StepBlocked) as exc_info:
            await executor.execute(started, step)
        assert exc_info.value.code == "TEXT_SUBMIT_UNRECONCILED"

        async with factory() as s:
            bind_session_tenant(s, tid)
            summary = await PointsLedgerRepository(s, tenant_id=tid).get_project_summary(proj_id)
            assert summary.credits_reserved_active > 0
            assert summary.credits_settled == 0
            unreconciled = await find_unreconciled_items(s, proj_id)
            assert len(unreconciled) == 1
            assert unreconciled[0].operation == "text"
            assert unreconciled[0].status == "unreconciled"
    finally:
        if tid is not None and proj_id is not None:
            await _mark_outbox_published(factory, tid, proj_id)
        await engine.dispose()
