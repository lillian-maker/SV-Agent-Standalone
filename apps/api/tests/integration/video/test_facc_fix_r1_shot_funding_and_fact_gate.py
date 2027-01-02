"""FACC-FIX-R1 TDD tests for F-ACC-R1-002 (bound shot fact gate) & F-ACC-R1-003 (funding safety).

Covers:
1. Bound promoted project (product -> confirm 3 facts, leave 1 proposed -> generate script &
   storyboard -> approve -> promote) with 3+ voiceover shots succeeds and assembles cleanly.
2. Bound shot with unconfirmed, excluded, or mutated voiceover is blocked BEFORE any credit
   reservation (0 reserve, 0 settle, 0 release, no CheckViolationError, retryable=False).
3. Bound storyboard with invalid voiceover cannot pass preflight/approval/promotion.
4. Translated-locale bound shot validates against human-confirmed translations (passes when
   confirmed translation matches; blocks with 0 charge when missing or mismatched).
5. TTS provider failure after video settled closes all submit attempts without CheckViolationError,
   preserves paid clip on the failed version, and retrying with unchanged inputs reuses the clip
   (video provider called once, video credits charged once, ledger conserved).
6. Unsettled accepted attempt on failure transitions shot to reconciling without blind release.
7. Cancelling a shot after video settled but before TTS closes attempts cleanly.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.avatar_dubbing_models import ProductFactTranslationRecord
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.repositories import ProductRepository, ScriptRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.generations import GenerationCommand, GenerationService, GenerationWorker
from app.application.multilingual_dubbing import compute_source_claim_sha256
from app.application.storyboard_reviews import StoryboardReviewService
from app.application.video_project_facts import verify_bound_facts_for_update
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import (
    ShotUpdateInput,
    StoryboardProjectCreateCommand,
    VideoShotService,
)
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.scripts.models import ScriptDraft, ScriptPhase, ScriptShot
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, StoryboardNotApprovedError
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeError, MediaProbeResult
from app.ports.script_provider import ScriptGenerationRequest, ScriptProvider
from app.ports.tts_provider import TtsProviderError, TtsRequest, TtsResult
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus


def _db_url() -> str:
    url = (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("REM_DATABASE_URL")
    )
    assert url, "SV_CONCURRENCY_TEST_DATABASE_URL or TEST_DATABASE_URL is required"
    return url


class _BoundFactsScriptProvider(ScriptProvider):
    """Fake script provider emitting 3+ verbatim bound voiceover shots."""

    def __init__(self, *, voiceover_override: dict[int, str] | None = None) -> None:
        self.voiceover_override = voiceover_override or {}
        self.last_attempt_count = 1
        self.last_usage: dict[str, int] = {"prompt_tokens": 120, "completion_tokens": 180}

    async def generate(self, request: ScriptGenerationRequest) -> ScriptDraft:
        pattern = request.pattern_definition
        facts = request.facts
        assert facts, "expected confirmed facts"
        total_weight = sum(s.budget_weight for s in pattern.shots)
        dur = request.target_duration_seconds
        elapsed = 0.0
        shots: list[ScriptShot] = []
        windows: list[tuple[float, float]] = []
        for idx, sdef in enumerate(pattern.shots):
            start = elapsed
            end = round(elapsed + dur * sdef.budget_weight / total_weight, 3)
            elapsed = end
            windows.append((start, end))
            fact = facts[idx % len(facts)]
            vo = self.voiceover_override.get(idx, fact.claim)
            shots.append(
                ScriptShot(
                    start_seconds=start,
                    end_seconds=end,
                    phase_key=sdef.phase_key,
                    role=sdef.role,
                    voiceover=vo,
                    visual="Clean product studio close-up",
                    action="Slow camera push-in",
                    caption=fact.claim,
                    acceptance_shot="Product centered in frame",
                    supported_fact_ids=[fact.id],
                    product_claims=[fact.claim],
                )
            )
        phases: list[ScriptPhase] = []
        for pdef in pattern.phases:
            pw = [w for sdef, w in zip(pattern.shots, windows) if sdef.phase_key == pdef.key]
            phases.append(
                ScriptPhase(
                    key=pdef.key,
                    purpose=pdef.purpose,
                    start_seconds=pw[0][0],
                    end_seconds=pw[-1][1],
                )
            )
        from app.domain.scripts.creative_contract import (
            SAFE_SHOOTING_LIST,
            SAFE_TAG,
            SAFE_TITLE,
        )

        return ScriptDraft(
            target_duration_seconds=dur,
            language=request.language,
            audience=request.audience,
            snapshot_id=request.snapshot_id,
            phases=phases,
            shots=shots,
            titles=[SAFE_TITLE],
            tags=[pattern.key, SAFE_TAG],
            shooting_list=list(SAFE_SHOOTING_LIST),
        )


class _CountingVideoProvider:
    provider_label = "fake_video"

    def __init__(self) -> None:
        self.submits: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submits.append(request)
        return VideoSubmission(
            provider="tokenhub",
            model=request.model,
            task_id=f"vid-{len(self.submits)}-{uuid4().hex[:6]}",
            state=VideoTaskState.RUNNING,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://example.invalid/{submission.task_id}.mp4",
        )


class _FakeTtsProvider:
    provider_label = "tencent_mps"

    def __init__(self, *, fail_times: int = 0, fail_outcome: str = "not_accepted") -> None:
        self.calls: list[TtsRequest] = []
        self.fail_times = fail_times
        self.fail_outcome = fail_outcome

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(request)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise TtsProviderError(
                "Simulated TTS provider failure",
                submit_outcome=self.fail_outcome,  # type: ignore[arg-type]
            )
        return TtsResult(
            provider="tencent_mps",
            model=request.model,
            audio=b"ID3" + request.text.encode("utf-8") + b"\x00" * 32,
            mime_type="audio/mpeg",
            duration_seconds=2.0,
        )


class _FakeDubbingTtsProvider(_FakeTtsProvider):
    provider_label = "fake_dubbing_tts"


class _FakeIntake:
    async def download(self, url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "dl.mp4"
        data = f"fake-mp4:{url}".encode()
        path.write_bytes(data)
        return DownloadedMedia(
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            mime_type="video/mp4",
        )


class _StrictProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        if media.mime_type.startswith("audio/") or media.path.suffix in {".mp3", ".wav", ".opus"}:
            raise MediaProbeError("No video stream")
        return MediaProbeResult(
            duration_seconds=4.0, width=720, height=1280, video_codec="h264", has_audio=False
        )

    async def probe_audio(self, media: DownloadedMedia) -> MediaProbeResult:
        if not (media.mime_type.startswith("audio/") or media.path.suffix in {".mp3", ".wav", ".opus"}):
            raise MediaProbeError("No audio stream")
        return MediaProbeResult(
            duration_seconds=2.0, width=None, height=None, video_codec=None, has_audio=True
        )


class _FakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        data = b"fake-final-mp4-content"
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(data)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            duration_seconds=15.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=True,
        )


async def _seed_tenant(factory: async_sessionmaker[AsyncSession], credits: int = 5000) -> UUID:
    tid = uuid4()
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :name, 'active')"
            ),
            {"id": tid, "name": f"FFIXR1-{tid.hex[:6]}"},
        )
        bind_session_tenant(session, tid)
        await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
            credits
        )
    return tid


async def _seed_bound_promoted_project(
    factory: async_sessionmaker[AsyncSession],
    tid: UUID,
    *,
    claims: tuple[str, str, str] = ("双层不锈钢保温", "食品级硅胶密封圈", "一键单手开盖"),
    excluded_claim: str = "未确认绝密卖点",
    approve_storyboard: bool = True,
    sell_price_card_version: str | None = None,
) -> tuple[UUID, UUID, UUID, list[UUID], list[UUID], UUID]:
    """Create product -> confirm 3 facts, leave 1 proposed -> script -> storyboard -> approve -> promote."""
    product_id = uuid4()
    snapshot_id = uuid4()
    confirmed_ids: list[UUID] = []
    now = datetime.now(UTC)

    async with factory() as session, session.begin():
        bind_session_tenant(session, tid)
        products = ProductRepository(session, tenant_id=tid)
        source = ProductSource.create(
            id=product_id,
            source_type=SourceType.MANUAL,
            raw_payload={"title": "保温杯测试商品"},
        )
        await products.add_source(source)
        snap = ProductSnapshot.create(
            id=snapshot_id,
            source_id=product_id,
            title="保温杯测试商品",
            description="保温杯",
            created_at=now,
        )
        await products.add_snapshot(snap)
        facts: list[ProductFact] = []
        for c in claims:
            fid = uuid4()
            confirmed_ids.append(fid)
            facts.append(
                ProductFact.create(
                    id=fid,
                    snapshot_id=snapshot_id,
                    claim_type="feature",
                    claim=c,
                    value={"text": c},
                    evidence_kind="user_assertion",
                    evidence_locator="manual",
                    evidence_excerpt=c,
                    confidence="1.0",
                    status=FactStatus.CONFIRMED,
                    updated_at=now,
                )
            )
        excluded_id = uuid4()
        facts.append(
            ProductFact.create(
                id=excluded_id,
                snapshot_id=snapshot_id,
                claim_type="feature",
                claim=excluded_claim,
                value={"text": excluded_claim},
                evidence_kind="user_assertion",
                evidence_locator="manual",
                evidence_excerpt=excluded_claim,
                confidence="1.0",
                status=FactStatus.PROPOSED,
                updated_at=now,
            )
        )
        for f in facts:
            await products.add_fact(f)

        queued = await GenerationService(session, tenant_id=tid).queue(
            product_id=product_id,
            idempotency_key=f"ffixr1-gen-{uuid4().hex[:12]}",
            command=GenerationCommand(
                target_duration_seconds=15,
                language="zh-CN",
                audience="general",
                creative_pattern_key="problem_solution",
                selected_fact_ids=tuple(confirmed_ids),
                excluded_fact_ids=(excluded_id,),
            ),
        )
        job_id = queued.job.id
        script_id = queued.job.result_id
        assert script_id is not None

    with tenant_scope(tid):
        worker = GenerationWorker(factory, _BoundFactsScriptProvider())
        version_id = await worker.run(job_id)
        assert version_id is not None

    async with factory() as session, session.begin():
        bind_session_tenant(session, tid)
        sb_svc = StoryboardReviewService(session)
        stored_sb = await sb_svc.create(
            script_id=script_id,
            version_id=version_id,
            operation_key=f"ffixr1-sb-{uuid4().hex[:10]}",
        )
        sb_id = stored_sb.record.id
        if approve_storyboard:
            await sb_svc.approve(
                storyboard_id=sb_id,
                decision="approved",
                reason="ok",
                operation_key=f"ffixr1-app-{uuid4().hex[:10]}",
            )
        shot_svc = VideoShotService(session, tenant_id=tid)
        project, shots = await shot_svc.create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=sb_id,
                scene=SceneKey.S1_PRODUCT_DIRECT,
                title="Bound Promoted Project",
                brief={
                    "voice_id": "voice-zh-1",
                    "aspect_ratio": "9:16",
                    "duration_seconds": 15,
                    "selling_points": list(claims),
                    "usage_scene": "commute",
                    "tone": "warm",
                },
                target_duration_seconds=15,
                approve_script_gate_from_storyboard=True,
                sell_price_card_version=sell_price_card_version,
            )
        )
        return project.id, sb_id, snapshot_id, [s.id for s in shots], confirmed_ids, excluded_id


async def _ledger_conservation(
    factory: async_sessionmaker[AsyncSession],
    tid: UUID,
    project_id: UUID,
) -> tuple[int, int, int, int]:
    async with factory() as session:
        bind_session_tenant(session, tid)
        rows = list(
            (
                await session.scalars(
                    select(PointsLedgerEntryRecord).where(
                        PointsLedgerEntryRecord.tenant_id == tid,
                        PointsLedgerEntryRecord.project_id == project_id,
                    )
                )
            ).all()
        )
    reserved = sum(int(r.credits) for r in rows if r.entry_type == "reserve")
    settled = sum(int(r.credits) for r in rows if r.entry_type == "settle")
    released = sum(int(r.credits) for r in rows if r.entry_type == "release")
    return reserved, settled, released, len(rows)


async def test_bound_promoted_project_three_voiceover_shots_succeed_and_assemble(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, _snap_id, shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid
        )
        assert len(shot_ids) >= 3

        video_fake = _CountingVideoProvider()
        tts_fake = _FakeTtsProvider()

        async def _fact_loader(project: VideoProject) -> Any:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, project)

        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                tts_provider=tts_fake,
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
            )
            for sid in shot_ids:
                async with factory() as session, session.begin():
                    bind_session_tenant(session, tid)
                    disp = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                        project_id, sid
                    )
                done = await executor.execute_shot_version(project_id, disp.version.id, tenant_id=tid)
                assert done.status is ShotStatus.SUCCEEDED, (
                    f"shot {sid} failed: {done.error_code} {done.error_detail}"
                )
                assert done.clip_storage_path is not None
                assert done.tts_storage_path is not None

            assembled = await executor.assemble_multishot(project_id, tenant_id=tid)
            assert assembled["data"]["storage_path"]
            reserved, settled, released, _ = await _ledger_conservation(factory, tid, project_id)
            assert reserved == settled + released
            assert settled > 0
    finally:
        await engine.dispose()


async def test_fact_gate_block_reserves_zero_credits_and_fails_cleanly_without_check_violation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, _snap_id, shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid
        )
        # Tamper shot 1 voiceover to reference the excluded unconfirmed claim.
        async with factory() as session, session.begin():
            bind_session_tenant(session, tid)
            await VideoShotService(session, tenant_id=tid).update_shot(
                project_id,
                shot_ids[0],
                ShotUpdateInput(voiceover_text="未确认绝密卖点"),
            )
            disp = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                project_id, shot_ids[0]
            )

        video_fake = _CountingVideoProvider()
        tts_fake = _FakeTtsProvider()

        async def _fact_loader(project: VideoProject) -> Any:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, project)

        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                tts_provider=tts_fake,
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
            )
            res = await executor.execute_shot_version(project_id, disp.version.id, tenant_id=tid)
            assert res.status is ShotStatus.FAILED
            assert res.error_code == "FACT_GATE_BLOCKED"
            assert res.credits_reserved == 0
            assert res.credits_settled == 0
            assert res.credits_released == 0
            assert len(video_fake.submits) == 0, "video provider must NOT be called when fact gate blocks"
            assert len(tts_fake.calls) == 0

            reserved, settled, released, entry_count = await _ledger_conservation(
                factory, tid, project_id
            )
            assert entry_count == 0
            assert (reserved, settled, released) == (0, 0, 0)
    finally:
        await engine.dispose()


async def test_tts_provider_failure_after_video_settled_closes_attempts_preserves_clip_and_reuses_on_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, _snap_id, shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid
        )
        video_fake = _CountingVideoProvider()
        tts_fake = _FakeTtsProvider(fail_times=1)

        async def _fact_loader(project: VideoProject) -> Any:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, project)

        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                tts_provider=tts_fake,
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
            )
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                d1 = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                    project_id, shot_ids[0]
                )
            v1 = await executor.execute_shot_version(project_id, d1.version.id, tenant_id=tid)
            assert v1.status is ShotStatus.FAILED
            assert v1.error_code == "TTS_PROVIDER_ERROR"
            assert v1.clip_storage_path is not None, "paid video clip must be preserved on failed version"
            assert v1.clip_sha256 is not None
            assert len(video_fake.submits) == 1

            async with factory() as session:
                bind_session_tenant(session, tid)
                attempts = list(
                    (
                        await session.scalars(
                            select(VideoProjectSubmitAttemptRecord).where(
                                VideoProjectSubmitAttemptRecord.shot_version_id == v1.id
                            )
                        )
                    ).all()
                )
                assert attempts
                assert all(
                    a.status not in ("attempting", "accepted", "unreconciled") for a in attempts
                ), f"open attempts leaked: {[(a.operation, a.status) for a in attempts]}"

            reserved_1, settled_1, released_1, _ = await _ledger_conservation(
                factory, tid, project_id
            )
            assert reserved_1 == settled_1 + released_1
            assert settled_1 > 0

            # Retry with unchanged inputs: MUST reuse paid clip & NOT call/charge video again.
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                d2 = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                    project_id, shot_ids[0]
                )
            assert d2.version.clip_storage_path == v1.clip_storage_path
            v2 = await executor.execute_shot_version(project_id, d2.version.id, tenant_id=tid)
            assert v2.status is ShotStatus.SUCCEEDED
            assert len(video_fake.submits) == 1, "retry must reuse paid video clip without re-submitting"
            assert v2.tts_storage_path is not None

            reserved_2, settled_2, released_2, _ = await _ledger_conservation(
                factory, tid, project_id
            )
            assert reserved_2 == settled_2 + released_2
    finally:
        await engine.dispose()


async def test_unsettled_accepted_attempt_on_failure_transitions_to_reconciling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, _snap_id, shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid
        )
        # Tamper shot 0 voiceover via update_shot + dispatch (snapshot fields are immutable).
        async with factory() as session, session.begin():
            bind_session_tenant(session, tid)
            await VideoShotService(session, tenant_id=tid).update_shot(
                project_id,
                shot_ids[0],
                ShotUpdateInput(voiceover_text="未确认绝密卖点"),
            )
            disp = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                project_id, shot_ids[0]
            )
            ver_id = disp.version.id
        # Seed an accepted & unsettled submit attempt on this shot version.
        with tenant_scope(tid):
            journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
            resv = await journal.reserve_video_submit(
                project_id,
                "seedance_clips",
                input_digest="a" * 64,
                idempotency_key=f"ffixr1-unrec-{uuid4().hex[:10]}",
                provider="tokenhub",
                model="pixverse-video-c1",
                duration_seconds=5.0,
                resolution="720p",
                limits=BudgetLimits(max_video_seconds=100, max_paid_submits=20),
                shot_id=shot_ids[0],
                shot_version_id=ver_id,
            )
            assert resv.attempt_id is not None
            await journal.mark_submit_accepted(resv.attempt_id, external_task_id="ext-unsettled-1")

            async def _fact_loader(project: VideoProject) -> Any:
                async with factory() as s, s.begin():
                    bind_session_tenant(s, tid)
                    return await verify_bound_facts_for_update(s, project)

            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_CountingVideoProvider(),
                tts_provider=_FakeTtsProvider(),
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=journal,
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
            )
            after = await executor.execute_shot_version(project_id, ver_id, tenant_id=tid)
            assert after.status is ShotStatus.RECONCILING
            reserved, settled, released, _ = await _ledger_conservation(factory, tid, project_id)
            assert reserved > 0 and settled == 0 and released == 0
    finally:
        await engine.dispose()


async def test_bound_translated_locale_shot_voiceover_fact_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, snap_id, shot_ids, cids, _eid = await _seed_bound_promoted_project(
            factory, tid, sell_price_card_version="sell-provisional-v3"
        )
        en_claim = "Double-wall stainless insulation"
        now = datetime.now(UTC)
        from app.application.talent_rights import upsert_platform_talent_asset

        # Store human-confirmed en-US translation for confirmed fact #0 only.
        async with factory() as session, session.begin():
            bind_session_tenant(session, tid)
            en_voice = await upsert_platform_talent_asset(
                session,
                asset_code=f"r1-en-vc-{uuid4().hex[:6]}",
                subject_type="voice",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="en-voice-1",
                display_label="R1 EN Voice",
                supported_locales=["en-US"],
                allowed_shot_kinds=["standard_gen"],
                allowed_regions=["US"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
            session.add(
                ProductFactTranslationRecord(
                    id=uuid4(),
                    snapshot_id=snap_id,
                    fact_id=cids[0],
                    locale="en-US",
                    version=1,
                    source_claim_sha256=compute_source_claim_sha256("双层不锈钢保温"),
                    translated_claim=en_claim,
                    status="confirmed",
                    origin="human_edited",
                    translated_by="qa-translator",
                    confirmed_by="qa-reviewer",
                    confirmed_at=now,
                    created_at=now,
                )
            )
            s_repo = VideoShotRepository(session, tenant_id=tid)
            await s_repo.update_shot(
                project_id,
                shot_ids[0],
                values={
                    "voiceover_text": en_claim,
                    "caption_text": en_claim,
                    "bound_fact_ids": [str(cids[0])],
                    "locale": "en-US",
                    "target_region": "US",
                    "voice_asset_id": en_voice.id,
                    "voice_owner_scope": "platform",
                },
            )
            disp = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                project_id, shot_ids[0]
            )
            ver_id = disp.version.id

        from types import SimpleNamespace

        async def _fake_assert_auth(self: Any, **_kw: Any) -> Any:
            return SimpleNamespace(provider_catalog_ref="en-voice-1")

        monkeypatch.setattr(
            "app.application.talent_rights.TalentRightsService.assert_authorized",
            _fake_assert_auth,
        )

        async def _fact_loader(project: VideoProject) -> Any:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, project)

        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=_CountingVideoProvider(),
                tts_provider=_FakeTtsProvider(),
                dubbing_tts_provider=_FakeDubbingTtsProvider(),
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
            )
            ok = await executor.execute_shot_version(project_id, ver_id, tenant_id=tid)
            assert ok.status is ShotStatus.SUCCEEDED, f"{ok.error_code}: {ok.error_detail}"

            # Now test missing translation on fact #1 -> blocked with 0 credits reserved.
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                s_repo = VideoShotRepository(session, tenant_id=tid)
                await s_repo.update_shot(
                    project_id,
                    shot_ids[1],
                    values={
                        "voiceover_text": "Food-grade silicone seal",
                        "caption_text": "Food-grade silicone seal",
                        "bound_fact_ids": [str(cids[1])],
                        "locale": "en-US",
                        "target_region": "US",
                        "voice_asset_id": en_voice.id,
                        "voice_owner_scope": "platform",
                    },
                )
                d_bad = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                    project_id, shot_ids[1]
                )
                bad_ver_id = d_bad.version.id
                await s_repo.update_shot_version(
                    bad_ver_id, values={"voice_asset_id": uuid4(), "voice_owner_scope": "platform"}
                )
            bad = await executor.execute_shot_version(project_id, bad_ver_id, tenant_id=tid)
            assert bad.status is ShotStatus.FAILED
            assert bad.error_code == "FACT_GATE_BLOCKED"
            assert bad.credits_reserved == 0
    finally:
        await engine.dispose()


async def test_bound_storyboard_with_bad_voiceover_rejected_before_approval_and_promote() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, sb_id, _snap_id, _shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid, approve_storyboard=True
        )
        assert project_id is not None
        # Mutate stored storyboard shot 0 voiceover directly so it diverges from declared claim.
        async with factory() as session, session.begin():
            bind_session_tenant(session, tid)
            scripts = ScriptRepository(session, tenant_id=tid)
            from app.adapters.db.models import (
                StoryboardApprovalEventRecord,
                StoryboardVersionRecord,
            )

            sb = await scripts.get_storyboard(sb_id, for_update=True)
            assert sb is not None
            bad_draft = dict(sb.draft)
            bad_shots = [dict(s) for s in bad_draft["shots"]]
            bad_shots[0]["voiceover"] = "完全编造的口播文案"
            bad_draft["shots"] = bad_shots
            bad_sb_id = uuid4()
            bad_digest = hashlib.sha256(bad_sb_id.bytes).hexdigest()
            session.add(
                StoryboardVersionRecord(
                    id=bad_sb_id,
                    script_version_id=sb.script_version_id,
                    snapshot_id=sb.snapshot_id,
                    selected_fact_ids=list(sb.selected_fact_ids),
                    excluded_fact_ids=list(sb.excluded_fact_ids),
                    pattern_key=sb.pattern_key,
                    pattern_version=sb.pattern_version,
                    phase_sequence=list(sb.phase_sequence),
                    draft=bad_draft,
                    validation_report=sb.validation_report,
                    preflight_digest=bad_digest,
                    storyboard_digest=bad_digest,
                    preview_contract_version=sb.preview_contract_version,
                    operation_key=f"bad-vo-{uuid4().hex[:8]}",
                )
            )
            await session.flush()
            session.add(
                StoryboardApprovalEventRecord(
                    id=uuid4(),
                    storyboard_id=bad_sb_id,
                    decision="approved",
                    reason="forced-for-test",
                    storyboard_digest=bad_digest,
                    preflight_digest=bad_digest,
                    approval_digest=bad_digest,
                    validation_report=sb.validation_report,
                    operation_key=f"bad-app-{uuid4().hex[:8]}",
                    event_sequence=1,
                )
            )
            await session.flush()

            with pytest.raises((StoryboardNotApprovedError, Exception)) as exc_info:
                await VideoShotService(session, tenant_id=tid).create_project_from_storyboard(
                    StoryboardProjectCreateCommand(
                        storyboard_id=bad_sb_id,
                        scene=SceneKey.S1_PRODUCT_DIRECT,
                        title="Should fail promotion",
                        brief={
                            "voice_id": "voice-zh-1",
                            "aspect_ratio": "9:16",
                            "selling_points": ["双层不锈钢保温"],
                            "usage_scene": "commute",
                            "tone": "warm",
                        },
                        target_duration_seconds=15,
                        approve_script_gate_from_storyboard=True,
                    )
                )
            assert getattr(exc_info.value, "code", "") in {
                "FACT_GATE_BLOCKED",
                "STORYBOARD_NOT_APPROVED",
                "STORYBOARD_STALE",
            }
    finally:
        await engine.dispose()


async def test_cancel_after_video_settled_before_tts_closes_attempt_no_check_violation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, credits=5000)
        project_id, _sb_id, _snap_id, shot_ids, _cids, _eid = await _seed_bound_promoted_project(
            factory, tid
        )
        video_fake = _CountingVideoProvider()
        tts_fake = _FakeTtsProvider()

        async def _fact_loader(project: VideoProject) -> Any:
            async with factory() as s, s.begin():
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, project)

        class _CancelAfterFirstCheck:
            def __init__(self) -> None:
                self.calls = 0

            async def is_cancelled(self, _pid: UUID, *, shot_id: UUID | None = None) -> bool:
                del shot_id
                self.calls += 1
                # Calls 1-2 (before video submit) return False; call 3 (before TTS) returns True.
                return self.calls >= 3

        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=video_fake,
                tts_provider=tts_fake,
                default_voice_id="voice-zh-1",
                intake=_FakeIntake(),
                probe=_StrictProbe(),
                assembler=_FakeAssembler(),
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                poll_interval_seconds=0.01,
                requeue_on_poll_pending=False,
                tenant_id=tid,
                fact_loader=_fact_loader,
                cancellation_check=_CancelAfterFirstCheck(),
            )
            async with factory() as session, session.begin():
                bind_session_tenant(session, tid)
                disp = await VideoShotService(session, tenant_id=tid).dispatch_shot_generation(
                    project_id, shot_ids[0]
                )
            ver = await executor.execute_shot_version(project_id, disp.version.id, tenant_id=tid)
            assert ver.status is ShotStatus.CANCELLED
            assert ver.clip_storage_path is not None
            assert len(tts_fake.calls) == 0
            reserved, settled, released, _ = await _ledger_conservation(factory, tid, project_id)
            assert reserved == settled + released
    finally:
        await engine.dispose()
