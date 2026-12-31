"""Integration tests for B2 unified storyboard→shots, regen, cancel, recovery, and tenancy."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.models import (
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
    ScriptGenerationRecord,
    ScriptVersionRecord,
    StoryboardApprovalEventRecord,
    StoryboardVersionRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_project_reconciliation import (
    ReconciliationCommand,
    VideoProjectReconciliationService,
)
from app.application.video_projects import VideoProjectNotFound
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import (
    ShotCreateInput,
    ShotUpdateInput,
    StoryboardNotFoundError,
    StoryboardProjectCreateCommand,
    VideoShotService,
)
from app.application.video_stream_events import VideoStreamEventService
from app.domain.common.canonical import canonical_digest
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import (
    FactBindingMode,
    ProjectCancelledError,
    VideoProject,
    VideoProjectStatus,
)
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import (
    FactBindingInvalidError,
    FactNotConfirmedError,
    ShotDurationSumMismatchError,
    ShotLimitExceededError,
    ShotsIncompleteError,
    ShotStatus,
    StudioProjectStatus,
    VoiceoverTooLongError,
    derive_studio_project_status,
)
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


def _db_url() -> str:
    url = (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("REM_DATABASE_URL")
    )
    assert url, "SV_CONCURRENCY_TEST_DATABASE_URL or TEST_DATABASE_URL is required"
    return url


async def _seed_tenant_with_credits(session: AsyncSession, credits: int = 5000) -> UUID:
    tid = uuid4()
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'organization', :name, 'active')"
        ),
        {"id": tid, "name": f"B2 Tenant {tid.hex[:6]}"},
    )
    bind_session_tenant(session, tid)
    await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
        credits
    )
    return tid


async def _seed_storyboard(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    shot_count: int = 5,
    shot_duration: int = 3,
    include_proposed_fact: bool = False,
) -> tuple[UUID, UUID, UUID, UUID, UUID | None]:
    now = datetime.now(UTC)
    source_id = uuid4()
    snapshot_id = uuid4()
    confirmed_fact_id = uuid4()
    proposed_fact_id = uuid4() if include_proposed_fact else None
    gen_id = uuid4()
    script_ver_id = uuid4()
    sb_id = uuid4()

    session.add(
        ProductSourceRecord(
            id=source_id,
            tenant_id=tenant_id,
            source_type="manual_form",
            source_url=f"https://example.com/p/{source_id.hex[:8]}",
            raw_payload={"title": "Test Cup"},
            content_digest=canonical_digest({"id": str(source_id)}),
            parse_status="succeeded",
            retrieved_at=now,
        )
    )
    await session.flush()
    session.add(
        ProductSnapshotRecord(
            id=snapshot_id,
            source_id=source_id,
            title="Test Insulated Cup",
            description="Keeps drinks warm.",
            category_path=["Home"],
            images=[],
            canonical_digest=canonical_digest({"snap": str(snapshot_id)}),
            created_at=now,
        )
    )
    await session.flush()
    session.add(
        ProductFactRecord(
            id=confirmed_fact_id,
            snapshot_id=snapshot_id,
            claim_type="feature",
            claim="12 hours insulation",
            value={"hours": 12},
            evidence_kind="user_assertion",
            evidence_locator="manual-form",
            evidence_excerpt="12 hours insulation",
            confidence=Decimal("1.000"),
            status="confirmed",
            updated_at=now,
        )
    )
    if proposed_fact_id is not None:
        session.add(
            ProductFactRecord(
                id=proposed_fact_id,
                snapshot_id=snapshot_id,
                claim_type="feature",
                claim="Unconfirmed claim",
                value={},
                evidence_kind="user_assertion",
                evidence_locator="manual-form",
                evidence_excerpt="Unconfirmed claim",
                confidence=Decimal("0.500"),
                status="proposed",
                updated_at=now,
            )
        )
    await session.flush()
    session.add(
        ScriptGenerationRecord(
            id=gen_id,
            snapshot_id=snapshot_id,
            selected_fact_ids=[str(confirmed_fact_id)],
            excluded_fact_ids=[],
            configuration={},
            pattern_key="p",
            pattern_version="1",
            provider="deterministic",
            model="test",
            prompt_contract_version="1.0",
            input_digest=canonical_digest({"gen": str(gen_id)}),
            created_at=now,
        )
    )
    await session.flush()
    session.add(
        ScriptVersionRecord(
            id=script_ver_id,
            generation_id=gen_id,
            draft={"shots": []},
            validation_report={"ok": True},
            created_at=now,
        )
    )
    await session.flush()
    shots_payload = [
        {
            "index": i,
            "duration_seconds": shot_duration,
            "visual": f"Shot {i} showing cup",
            "voiceover": "12 hours insulation",
            "on_screen_text": "12 hours insulation",
            "transition_type": "dissolve" if i < shot_count else "none",
            "transition_duration_seconds": 0.5 if i < shot_count else 0.0,
            "bound_fact_ids": [str(confirmed_fact_id)],
        }
        for i in range(1, shot_count + 1)
    ]
    session.add(
        StoryboardVersionRecord(
            id=sb_id,
            script_version_id=script_ver_id,
            snapshot_id=snapshot_id,
            selected_fact_ids=[str(confirmed_fact_id)],
            excluded_fact_ids=[],
            pattern_key="p",
            pattern_version="1",
            phase_sequence=["hook"],
            draft={"shots": shots_payload, "aspect_ratio": "9:16"},
            validation_report={"ok": True, "passed": True},
            preflight_digest=canonical_digest({"pre": str(sb_id)}),
            storyboard_digest=canonical_digest({"sb": str(sb_id)}),
            preview_contract_version="1.0",
            operation_key=f"sb-{sb_id.hex[:12]}",
            created_at=now,
        )
    )
    await session.flush()
    session.add(
        StoryboardApprovalEventRecord(
            id=uuid4(),
            storyboard_id=sb_id,
            decision="approved",
            reason="approved in test seed fixture",
            storyboard_digest=canonical_digest({"sb": str(sb_id)}),
            preflight_digest=canonical_digest({"pre": str(sb_id)}),
            approval_digest=canonical_digest({"appr": str(sb_id)}),
            validation_report={"ok": True, "passed": True, "acceptable": True, "findings": []},
            operation_key=f"sb-appr-{sb_id.hex[:12]}",
            event_sequence=1,
            created_at=now,
        )
    )
    await session.flush()
    return sb_id, source_id, snapshot_id, confirmed_fact_id, proposed_fact_id


class _FakeVideoProvider:
    provider_label = "fake_tokenhub"

    def __init__(self, *, fail_first_submit_unknown: bool = False, stay_running_polls: int = 0) -> None:
        self.submits: list[VideoGenerationRequest] = []
        self.polls: list[str] = []
        self._fail_first_unknown = fail_first_submit_unknown
        self._stay_running_polls = stay_running_polls
        self._poll_counts: dict[str, int] = {}

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submits.append(request)
        if self._fail_first_unknown:
            self._fail_first_unknown = False
            raise VideoProviderUnavailable("network timeout after send")
        task_id = f"task-{len(self.submits)}"
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        self.polls.append(submission.task_id)
        cnt = self._poll_counts.get(submission.task_id, 0) + 1
        self._poll_counts[submission.task_id] = cnt
        if cnt <= self._stay_running_polls:
            return VideoTaskStatus(task_id=submission.task_id, state=VideoTaskState.RUNNING)
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://fake.local/{submission.task_id}.mp4",
        )


class _FakeIntake:
    async def download(self, url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "downloaded.mp4"
        content = f"mp4:{url}".encode()
        path.write_bytes(content)
        return DownloadedMedia(
            path=path,
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        dur = 1.8 if media.mime_type.startswith("audio/") else 4.0
        return MediaProbeResult(
            duration_seconds=dur,
            width=720 if not media.mime_type.startswith("audio/") else None,
            height=1280 if not media.mime_type.startswith("audio/") else None,
            video_codec="h264" if not media.mime_type.startswith("audio/") else None,
            has_audio=True,
        )


class _FakeTtsProvider:
    provider_label = "fake_mps"

    def __init__(self) -> None:
        self.requests: list[TtsRequest] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.requests.append(request)
        return TtsResult(
            model=request.model,
            audio=b"ID3fakeaudio" + request.text.encode("utf-8"),
            mime_type="audio/mpeg",
            duration_seconds=1.8,
        )


class _FakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        raw = b"FINALMP4" + str(len(request.clips)).encode()
        request.output_path.write_bytes(raw)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(raw).hexdigest(),
            size_bytes=len(raw),
            duration_seconds=15.0 if len(request.clips) == 5 else 30.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=bool(request.shot_audio_tracks or request.music_path),
        )


async def test_storyboard_15s_full_pipeline_regen_isolation_and_cross_tenant_404(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        async with factory() as session, session.begin():
            tenant_a = await _seed_tenant_with_credits(session, 10000)
            sb_id, _src, _snap, _fact_id, proposed_fact_id = await _seed_storyboard(
                session, tenant_a, shot_count=5, shot_duration=3, include_proposed_fact=True
            )
            svc = VideoShotService(session, tenant_id=tenant_a)
            project, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="15s Cup",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.1,
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=False,
                )
            )
            assert project.status is VideoProjectStatus.AWAITING_APPROVAL
            assert project.source_storyboard_version_id == sb_id
            assert len(shots) == 5

            # Unselected / unconfirmed fact rejected 422.
            assert proposed_fact_id is not None
            with pytest.raises(FactBindingInvalidError):
                await svc.update_shot(
                    project.id, shots[0].id, ShotUpdateInput(bound_fact_ids=(proposed_fact_id,))
                )
            with pytest.raises(FactNotConfirmedError):
                # Temporarily mark the selected fact as proposed (outside normal trigger path? No,
                # verify domain guard directly via a fresh mock row isn't needed — fact status guard
                # triggers on downgraded selected facts).
                await session.execute(
                    text("UPDATE product_facts SET status = 'proposed' WHERE id = :fid"),
                    {"fid": _fact_id},
                )
                try:
                    await svc.update_shot(
                        project.id, shots[0].id, ShotUpdateInput(bound_fact_ids=(_fact_id,))
                    )
                finally:
                    await session.execute(
                        text("UPDATE product_facts SET status = 'confirmed' WHERE id = :fid"),
                        {"fid": _fact_id},
                    )

            # Free voiceover preflight rejects obviously too-long line.
            with pytest.raises(VoiceoverTooLongError):
                await svc.update_shot(
                    project.id,
                    shots[0].id,
                    ShotUpdateInput(
                        voiceover_text="这是一段特别特别长的中文口播文案内容远超三秒钟能够正常朗读出来的字数限制请立即拦截"
                    ),
                )

            # Enforce max shots ceiling (6 for 15s).
            await svc.create_shot(
                project.id, ShotCreateInput(visual_prompt="Extra 6th", duration_seconds=2)
            )
            with pytest.raises(ShotLimitExceededError):
                await svc.create_shot(
                    project.id, ShotCreateInput(visual_prompt="Illegal 7th", duration_seconds=1)
                )
            # Archive extra 6th shot so durations sum back to 15s.
            sixth = (await svc.list_shots(project.id))[-1]
            await svc.archive_shot(project.id, sixth.id)

        # Verify cross-tenant isolation in a dedicated session bound to tenant B.
        async with factory() as session_b, session_b.begin():
            tenant_b = await _seed_tenant_with_credits(session_b, 1000)
            svc_b = VideoShotService(session_b, tenant_id=tenant_b)
            with pytest.raises(StoryboardNotFoundError):
                await svc_b.create_project_from_storyboard(
                    StoryboardProjectCreateCommand(storyboard_id=sb_id)
                )
            with pytest.raises(VideoProjectNotFound):
                await svc_b.list_shots(project.id)
            assert await VideoShotRepository(session_b, tenant_id=tenant_b).list_shots(project.id) == []
            assert await VideoShotRepository(session_b, tenant_id=tenant_b).list_project_versions(project.id) == []
            with pytest.raises(LookupError):
                await VideoStreamEventService(session_b, tenant_id=tenant_b).latest_sequence(project.id)

        # Dispatch & execute all 5 shots (respecting concurrency cap of 3 per wave).
        video_fake = _FakeVideoProvider()
        tts_fake = _FakeTtsProvider()
        with tenant_scope(tenant_a):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                tts_provider=tts_fake,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_a),
                output_root=tmp_path,
                budget_limits=BudgetLimits(),
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tenant_a,
            )
            async with factory() as session, session.begin():
                svc = VideoShotService(session, tenant_id=tenant_a)
                wave1 = (
                    await svc.dispatch_generate_all_shots_with_queue(
                        project.id, enqueue_overflow=False
                    )
                ).dispatched
                assert len(wave1) == 3
            for disp in wave1:
                ver = await executor.execute_shot_version(project.id, disp.version.id, tenant_id=tenant_a)
                assert ver.status is ShotStatus.SUCCEEDED

            async with factory() as session, session.begin():
                svc = VideoShotService(session, tenant_id=tenant_a)
                wave2 = (
                    await svc.dispatch_generate_all_shots_with_queue(
                        project.id, enqueue_overflow=False
                    )
                ).dispatched
                assert len(wave2) == 2
            for disp in wave2:
                ver = await executor.execute_shot_version(project.id, disp.version.id, tenant_id=tenant_a)
                assert ver.status is ShotStatus.SUCCEEDED

            # All video requests MUST have audio=False and all TTS requests share uniform voice/speed.
            assert all(req.audio is False for req in video_fake.submits)
            assert {req.voice for req in tts_fake.requests} == {"voice-uniform-1"}
            assert {req.speed for req in tts_fake.requests} == {1.1}

            assembled = await executor.assemble_multishot(project.id, tenant_id=tenant_a)
            assert assembled["data"]["duration_seconds"] == 15.0

            # Regenerate shot 3 ONLY -> marks assembly_stale=True, leaves other 4 shots untouched.
            async with factory() as session, session.begin():
                svc = VideoShotService(session, tenant_id=tenant_a)
                regen = await svc.dispatch_shot_generation(
                    project.id, shots[2].id, regenerate_reason="better lighting"
                )
                assert regen.is_regeneration is True
                assert regen.version.version_number == 2
                refreshed_p = await VideoProjectRepository(session, tenant_id=tenant_a).get(project.id)
                assert refreshed_p is not None and refreshed_p.assembly_stale is True

            regen_ver = await executor.execute_shot_version(project.id, regen.version.id, tenant_id=tenant_a)
            assert regen_ver.status is ShotStatus.SUCCEEDED
            reassembled = await executor.assemble_multishot(project.id, tenant_id=tenant_a)
            assert reassembled["data"]["duration_seconds"] == 15.0

            async with factory() as session:
                refreshed_p = await VideoProjectRepository(session, tenant_id=tenant_a).get(project.id)
                assert refreshed_p is not None and refreshed_p.assembly_stale is False
                events = await VideoStreamEventService(session, tenant_id=tenant_a).list_after(project.id)
                assert [e.sequence for e in events] == list(range(1, len(events) + 1))

            # Duration sum mismatch check.
            async with factory() as session, session.begin():
                svc = VideoShotService(session, tenant_id=tenant_a)
                await svc.update_shot(project.id, shots[0].id, ShotUpdateInput(duration_seconds=5))
            with pytest.raises(ShotDurationSumMismatchError):
                await executor.assemble_multishot(project.id, tenant_id=tenant_a)
    finally:
        await engine.dispose()


async def test_cancel_semantics_reconcile_and_unbound_fast_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            # Fast mode unbound project never fabricates storyboard_versions.
            fast = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="Unbound Fast",
                brief={"prompt": "minimal"},
                fact_binding_mode=FactBindingMode.EXEMPT,
            )
            await VideoProjectRepository(session, tenant_id=tenant_id).add(fast)
            assert fast.source_storyboard_version_id is None

            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            assert project.status is VideoProjectStatus.DRAFT
            d1 = await svc.dispatch_shot_generation(project.id, shots[0].id)
            await svc.dispatch_shot_generation(project.id, shots[1].id)

        video_fake = _FakeVideoProvider(fail_first_submit_unknown=True)
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tenant_id,
            )
            # Shot 1 submit hits unknown error -> RECONCILING.
            v1 = await executor.execute_shot_version(project.id, d1.version.id, tenant_id=tenant_id)
            assert v1.status is ShotStatus.RECONCILING

            # Cancel project while d1 is reconciling and d2 is still pending.
            async with factory() as session, session.begin():
                svc = VideoShotService(session, tenant_id=tenant_id)
                cancel_res = await svc.cancel_project(project.id)
                assert cancel_res.cancelled_shot_count == 1
                assert cancel_res.reconciling_shot_count == 1
                assert cancel_res.project.cancelled_at is None

            # d2 was pending -> cancelled cleanly without calling provider.
            assert len(video_fake.submits) == 1

            # Reconcile d1 via confirm_not_charged -> transitions shot to cancelled.
            async with factory() as session, session.begin():
                attempts = (
                    await session.execute(
                        text(
                            "SELECT id FROM video_project_submit_attempts "
                            "WHERE project_id = :pid AND shot_version_id = :svid"
                        ),
                        {"pid": project.id, "svid": d1.version.id},
                    )
                ).scalars().all()
                assert len(attempts) == 1
                rec_svc = VideoProjectReconciliationService(session)
                await rec_svc.reconcile(
                    project.id,
                    ReconciliationCommand(
                        resolution="confirm_not_charged",
                        operator="ops-tester",
                        evidence="Provider confirmed not accepted",
                        attempt_id=attempts[0],
                    ),
                )
            with pytest.raises(ShotsIncompleteError):
                await executor.assemble_multishot(project.id, tenant_id=tenant_id)

            # reconcile(confirm_not_charged) automatically finalized the pending project cancel
            # with status=cancelled + PROJECT_CANCELLED (OBS-02).
            async with factory() as session, session.begin():
                p_repo = VideoProjectRepository(session, tenant_id=tenant_id)
                cur = await p_repo.get_for_update(project.id)
                assert cur is not None
                assert cur.cancelled_at is not None
                assert cur.status is VideoProjectStatus.CANCELLED
                assert derive_studio_project_status(cur) is StudioProjectStatus.CANCELLED
                with pytest.raises(ProjectCancelledError):
                    await VideoShotService(session, tenant_id=tenant_id).dispatch_shot_generation(
                        project.id, shots[2].id
                    )
    finally:
        await engine.dispose()


async def test_crash_recovery_resumes_same_task_and_cancel_drains_inflight_shot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            d1 = await svc.dispatch_shot_generation(project.id, shots[0].id)

        # First invocation submits task-1 and defers poll (simulating worker restart after submit).
        video_fake = _FakeVideoProvider(stay_running_polls=1)
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=True,
                tenant_id=tenant_id,
            )
            mid = await executor.execute_shot_version(project.id, d1.version.id, tenant_id=tenant_id)
            assert mid.status is ShotStatus.GENERATING
            assert len(video_fake.submits) == 1

            # Request project cancel WHILE task-1 is already submitted and running.
            async with factory() as session, session.begin():
                cancel_res = await VideoShotService(session, tenant_id=tenant_id).cancel_project(
                    project.id
                )
                assert cancel_res.reconciling_shot_count == 1
                assert cancel_res.project.cancelled_at is None

            # Restarted worker MUST resume polling task-1 (NO duplicate submit!) and settle it,
            # then finalize project cancel (status=cancelled, error_code=PROJECT_CANCELLED, cancelled_at!=None).
            done = await executor.execute_shot_version(project.id, d1.version.id, tenant_id=tenant_id)
            assert done.status is ShotStatus.SUCCEEDED
            assert len(video_fake.submits) == 1
            assert video_fake.polls == ["task-1", "task-1"]

            async with factory() as session:
                final_proj = await VideoProjectRepository(session, tenant_id=tenant_id).get(
                    project.id
                )
                assert final_proj is not None
                assert final_proj.status is VideoProjectStatus.CANCELLED
                assert final_proj.cancelled_at is not None
                assert any(s.error_code == "PROJECT_CANCELLED" for s in final_proj.steps)
                assert derive_studio_project_status(final_proj) is StudioProjectStatus.CANCELLED
    finally:
        await engine.dispose()


async def test_accepted_poll_transient_error_reuses_same_task_without_dangling_reserve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    class _FlakyPollVideoProvider(_FakeVideoProvider):
        def __init__(self) -> None:
            super().__init__()
            self._failed_once = False

        async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
            self.polls.append(submission.task_id)
            if not self._failed_once:
                self._failed_once = True
                raise VideoProviderUnavailable("transient poll network blip")
            return VideoTaskStatus(
                task_id=submission.task_id,
                state=VideoTaskState.SUCCEEDED,
                output_url=f"https://fake.local/{submission.task_id}.mp4",
            )

    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            disp = await svc.dispatch_shot_generation(project.id, shots[0].id)

        flaky = _FlakyPollVideoProvider()
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=flaky,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                max_polls=3,
                requeue_on_poll_pending=True,
                tenant_id=tenant_id,
            )
            first = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert first.status is ShotStatus.GENERATING
            assert len(flaky.submits) == 1

            async with factory() as session:
                requeued = await session.scalar(
                    text(
                        "SELECT count(*) FROM video_project_outbox_events "
                        "WHERE project_id = :pid AND shot_version_id = :svid "
                        "AND delivery_state = 'pending' "
                        "AND event_type = 'video_project.shot.dispatch.v1'"
                    ),
                    {"pid": project.id, "svid": disp.version.id},
                )
                assert int(requeued or 0) >= 1

            second = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert second.status is ShotStatus.SUCCEEDED
            assert len(flaky.submits) == 1
            assert flaky.polls == ["task-1", "task-1"]

            async with factory() as session:
                bind_session_tenant(session, tenant_id)
                active, settled, _released = await PointsLedgerRepository(
                    session, tenant_id=tenant_id
                ).get_shot_version_credit_totals(project.id, disp.version.id)
                assert active == 0
                assert settled > 0
    finally:
        await engine.dispose()


async def test_db_invariant_blocks_terminal_failed_or_cancelled_with_open_attempt() -> None:
    from sqlalchemy.exc import DBAPIError

    engine = create_async_engine(_db_url(), poolclass=NullPool)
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
            await session.execute(
                text(
                    "INSERT INTO video_project_submit_attempts "
                    "(id, project_id, shot_id, shot_version_id, step_key, operation, "
                    "input_digest, idempotency_key, provider, model, status, created_at, updated_at) "
                    "VALUES (:aid, :pid, :sid, :svid, 'seedance_clips', 'video', :dig, :ikey, "
                    "'fake', 'minimax-video-h3', 'accepted', now(), now())"
                ),
                {
                    "aid": uuid4(),
                    "pid": project.id,
                    "sid": shots[0].id,
                    "svid": disp.version.id,
                    "dig": "a" * 64,
                    "ikey": f"inv-{uuid4().hex}",
                },
            )
            for terminal in ("failed", "cancelled"):
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "UPDATE video_project_shot_versions "
                                "SET status = :st WHERE id = :svid"
                            ),
                            {"st": terminal, "svid": disp.version.id},
                        )
    finally:
        await engine.dispose()


async def test_shot_poll_bound_enters_reconciling_at_max_polls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            disp = await svc.dispatch_shot_generation(project.id, shots[0].id)

        always_running = _FakeVideoProvider(stay_running_polls=10)
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=always_running,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                max_polls=2,
                requeue_on_poll_pending=True,
                tenant_id=tenant_id,
            )
            r1 = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert r1.status is ShotStatus.GENERATING
            r2 = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert r2.status is ShotStatus.RECONCILING
            assert r2.error_code == "VIDEO_POLL_TIMEOUT"
            assert len(always_running.submits) == 1

            async with factory() as session:
                events = await VideoStreamEventService(session, tenant_id=tenant_id).list_after(
                    project.id
                )
                rec_events = [e for e in events if e.event_type == "shot.reconcile_required"]
                assert len(rec_events) == 1
                assert rec_events[0].payload["credits_frozen"] > 0
    finally:
        await engine.dispose()


async def test_outbox_dead_letter_with_accepted_attempt_enters_reconciling_and_emits_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.application.outbox import publish_pending_video_project_outbox

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            disp = await svc.dispatch_shot_generation(project.id, shots[0].id)

        # Submit task-1 and leave it generating with an open accepted attempt.
        video_fake = _FakeVideoProvider(stay_running_polls=10)
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                max_polls=5,
                requeue_on_poll_pending=True,
                tenant_id=tenant_id,
            )
            await executor.execute_shot_version(project.id, disp.version.id, tenant_id=tenant_id)

            async with factory() as session, session.begin():
                bind_session_tenant(session, tenant_id)
                await session.execute(
                    text(
                        "UPDATE video_project_outbox_events SET delivery_attempt_count = 99, "
                        "delivery_state = 'pending' WHERE project_id = :pid AND shot_version_id = :svid"
                    ),
                    {"pid": project.id, "svid": disp.version.id},
                )
                res = await publish_pending_video_project_outbox(
                    session,
                    lambda *_a, **_kw: None,
                    limit=1,
                    max_delivery_attempts=1,
                )
                assert res.dead_lettered == 1

            async with factory() as session:
                ver = await VideoShotRepository(session, tenant_id=tenant_id).get_shot_version(
                    disp.version.id
                )
                assert ver is not None and ver.status is ShotStatus.RECONCILING
                events = await VideoStreamEventService(session, tenant_id=tenant_id).list_after(
                    project.id
                )
                rec_events = [e for e in events if e.event_type == "shot.reconcile_required"]
                assert rec_events
                assert rec_events[-1].payload["credits_frozen"] > 0
    finally:
        await engine.dispose()


async def test_reconcile_attach_task_id_enqueues_outbox_and_settles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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
        async with factory() as session, session.begin():
            tenant_id = await _seed_tenant_with_credits(session, 5000)
            sb_id, _s, _sn, _f, _pf = await _seed_storyboard(
                session, tenant_id, shot_count=3, shot_duration=5
            )
            svc = VideoShotService(session, tenant_id=tenant_id)
            project, shots = await svc.create_project_from_storyboard(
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
            disp = await svc.dispatch_shot_generation(project.id, shots[0].id)

        video_fake = _FakeVideoProvider(fail_first_submit_unknown=True)
        with tenant_scope(tenant_id):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                intake=_FakeIntake(),
                probe=_FakeProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tenant_id),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tenant_id,
            )
            v1 = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert v1.status is ShotStatus.RECONCILING

            async with factory() as session, session.begin():
                bind_session_tenant(session, tenant_id)
                queued_before = int(
                    (
                        await session.scalar(
                            text(
                                "SELECT count(*) FROM video_project_outbox_events "
                                "WHERE project_id = :pid AND shot_version_id = :svid "
                                "AND delivery_state = 'pending' "
                                "AND event_type = 'video_project.shot.dispatch.v1'"
                            ),
                            {"pid": project.id, "svid": disp.version.id},
                        )
                    )
                    or 0
                )
                attempt_id = await session.scalar(
                    text(
                        "SELECT id FROM video_project_submit_attempts "
                        "WHERE project_id = :pid AND shot_version_id = :svid"
                    ),
                    {"pid": project.id, "svid": disp.version.id},
                )
                assert attempt_id is not None
                await VideoProjectReconciliationService(session).reconcile(
                    project.id,
                    ReconciliationCommand(
                        resolution="attach_task_id",
                        operator="ops-tester",
                        evidence="provider console shows task-attached-1",
                        attempt_id=attempt_id,
                        external_task_id="task-attached-1",
                    ),
                )
                queued_after = await session.scalar(
                    text(
                        "SELECT count(*) FROM video_project_outbox_events "
                        "WHERE project_id = :pid AND shot_version_id = :svid "
                        "AND delivery_state = 'pending' "
                        "AND event_type = 'video_project.shot.dispatch.v1'"
                    ),
                    {"pid": project.id, "svid": disp.version.id},
                )
                assert int(queued_after or 0) == queued_before + 1

            # Resumed worker MUST poll task-attached-1 without submitting again and settle ledger.
            done = await executor.execute_shot_version(
                project.id, disp.version.id, tenant_id=tenant_id
            )
            assert done.status is ShotStatus.SUCCEEDED
            assert len(video_fake.submits) == 1
            assert "task-attached-1" in video_fake.polls

            async with factory() as session:
                bind_session_tenant(session, tenant_id)
                active, settled, _released = await PointsLedgerRepository(
                    session, tenant_id=tenant_id
                ).get_shot_version_credit_totals(project.id, disp.version.id)
                assert active == 0
                assert settled > 0
    finally:
        await engine.dispose()
