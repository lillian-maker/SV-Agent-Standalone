"""W1-FIX test for DEF-W1-005: bare exceptions in video_provider.submit() enter unreconciled."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.domain.video.budget import BudgetLimits
from app.domain.video.shots import ShotStatus
from app.domain.video.stream_events import EVENT_SHOT_RECONCILE_REQUIRED
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission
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


class _CrashingSubmitProvider(_FakeVideoProvider):
    def __init__(self, exc: Exception) -> None:
        super().__init__()
        self._exc = exc

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submits.append(request)
        raise self._exc


@pytest.mark.parametrize(
    "injected_exc",
    [
        TimeoutError("provider socket timeout"),
        RuntimeError("unexpected SDK crash"),
    ],
)
async def test_bare_submit_exception_transitions_to_unreconciled_and_keeps_reserve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    injected_exc: Exception,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=5000)
            sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
                s, tid, shot_count=5, shot_duration=3
            )
            svc = VideoShotService(s, tenant_id=tid)
            proj, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="Bare submit exc test",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.0,
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            dispatch = await svc.dispatch_shot_generation(proj.id, shots[0].id)

        provider = _CrashingSubmitProvider(injected_exc)
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=provider,
                tts_provider=_FakeTtsProvider(),
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=15),
                tenant_id=tid,
                requeue_on_poll_pending=False,
            )
            ver = await executor.execute_shot_version(
                proj.id, dispatch.version.id, tenant_id=tid
            )

        assert ver.status is ShotStatus.RECONCILING
        assert ver.error_code == "VIDEO_SUBMIT_UNRECONCILED"
        assert len(provider.submits) == 1

        async with factory() as s:
            bind_session_tenant(s, tid)
            shot_status = await s.scalar(
                text("SELECT status FROM video_project_shots WHERE id = :id"),
                {"id": shots[0].id},
            )
            assert shot_status == "reconciling"

            attempt = (
                await s.execute(
                    text(
                        "SELECT id, status, error_code, error_detail "
                        "FROM video_project_submit_attempts "
                        "WHERE shot_version_id = :vid"
                    ),
                    {"vid": UUID(str(dispatch.version.id))},
                )
            ).one()
            assert attempt.status == "unreconciled"
            assert attempt.error_code == "VIDEO_SUBMIT_UNRECONCILED"
            assert type(injected_exc).__name__ in (attempt.error_detail or "")

            ledger_kinds = [
                row[0]
                for row in (
                    await s.execute(
                        text(
                            "SELECT entry_type FROM points_ledger_entries "
                            "WHERE attempt_id = :aid ORDER BY created_at"
                        ),
                        {"aid": attempt.id},
                    )
                ).all()
            ]
            assert ledger_kinds == ["reserve"]

            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                proj.id, after_sequence=0, limit=100
            )
            reconcile_events = [
                ev for ev in events if ev.event_type == EVENT_SHOT_RECONCILE_REQUIRED
            ]
            assert len(reconcile_events) == 1
            assert (reconcile_events[0].payload.get("credits_frozen") or 0) > 0

        # Calling execute_shot_version a second time MUST NOT re-submit to provider.
        with tenant_scope(tid):
            ver_retry = await executor.execute_shot_version(
                proj.id, dispatch.version.id, tenant_id=tid
            )
        assert ver_retry.status is ShotStatus.RECONCILING
        assert len(provider.submits) == 1
    finally:
        await engine.dispose()
