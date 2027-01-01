"""W5-FIX6 integration regression tests: raw provider errors must never enter user-visible events/responses."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.models import JobEventRecord, JobRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.db.viral_replication_models import ViralReplicationJobRecord
from app.application.generations import GenerationWorker
from app.application.outbox import dead_letter_shot_version
from app.application.products import FactCommand, ProductService
from app.application.video_batches import create_batch, estimate_batch
from app.application.video_project_executor import StepExecutionFailed, VideoProjectStepExecutor
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectRunner,
    VideoProjectService,
    VideoProjectWorker,
)
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.application.viral_replication import ViralReplicationService
from app.application.viral_replication_executor import ViralReplicationExecutor
from app.domain.products.entities import FactStatus
from app.domain.sage_contracts.error_codes import (
    GENERIC_ASSEMBLY_USER_MESSAGE,
    GENERIC_SHOT_USER_MESSAGE,
    seller_user_message,
)
from app.domain.video.budget import BudgetLimits
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from app.domain.viral_replication.rights import CURRENT_RIGHTS_POLICY_VERSION
from app.ports.media_assembly import MediaAssemblyError
from app.ports.script_provider import ProviderError as ScriptProviderError
from app.ports.text_provider import TextProviderAccountNotReady
from app.ports.translation_provider import TranslationProviderError
from app.ports.tts_provider import TtsProviderError
from app.ports.video_provider import VideoProviderAccountNotReady, VideoProviderUnavailable
from app.ports.viral_replication import SceneAnalysisResult, SceneCut
from app.settings import settings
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

RAW_ERR = (
    "No free trial quota is available (sk-secret-leak-9999) at /Users/alice/private/key.pem. "
    "See: https://console.cloud.tencent.com/tokenhub/inference"
)
_LEAK_MARKERS = ("https://", "http://", "/Users/", "sk-secret-leak-9999")


def _assert_no_leak(text: str | None) -> None:
    if text is None:
        return
    for marker in _LEAK_MARKERS:
        assert marker not in text, f"Raw leak marker {marker!r} found in {text!r}"


class _RaisingVideoProvider(_FakeVideoProvider):
    def __init__(self, exc: Exception) -> None:
        super().__init__()
        self._exc = exc

    async def submit(self, request: Any) -> Any:
        raise self._exc


class _RaisingTextProvider:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def generate(self, request: Any) -> Any:
        raise self._exc


class _RaisingAssembler(_FakeAssembler):
    async def compose(self, request: Any) -> Any:
        raise MediaAssemblyError(
            "MEDIA_ASSEMBLY_ERROR",
            "ffmpeg failed on /Users/alice/clip.mp4 see https://internal.example/docs",
        )


class _RaisingAsrProvider:
    async def transcribe(self, request: Any) -> Any:
        raise RuntimeError(RAW_ERR)


class _NoopVisualProvider:
    async def analyze(self, request: Any) -> Any:
        raise AssertionError("Should not reach visual provider after ASR failure")


class _FakeSceneDetector:
    async def analyze_media(
        self, source: Path, *, duration_seconds: float | None = None
    ) -> SceneAnalysisResult:
        return SceneAnalysisResult(
            duration_seconds=9.0,
            cuts=(
                SceneCut(start_seconds=0.0, end_seconds=3.0),
                SceneCut(start_seconds=3.0, end_seconds=6.0),
                SceneCut(start_seconds=6.0, end_seconds=9.0),
            ),
            degraded=False,
            frame_dhashes=("0f0f0f0f0f0f0f0f", "f0f0f0f0f0f0f0f0"),
            audio_fingerprint=(0.5, 0.5, 0.5, 0.5),
            has_audio=True,
        )


def _make_shot_executor(
    factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    tid: UUID,
    *,
    video_provider: _FakeVideoProvider | None = None,
    assembler: _FakeAssembler | None = None,
) -> VideoShotExecutor:
    return VideoShotExecutor(
        session_factory=factory,
        video_provider=video_provider or _FakeVideoProvider(),
        tts_provider=_FakeTtsProvider(),
        intake=_FakeIntake(),
        probe=_FakeProbe(),
        assembler=assembler or _FakeAssembler(),
        journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
        output_root=tmp_path,
        budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=15),
        tenant_id=tid,
        poll_interval_seconds=0.01,
        requeue_on_poll_pending=False,
    )


async def _seed_single_pending_shot(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, UUID, UUID, UUID]:
    async with factory() as s, s.begin():
        tid = await _seed_tenant_with_credits(s, credits=50_000)
        sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
            s, tid, shot_count=5, shot_duration=3
        )
        svc = VideoShotService(s, tenant_id=tid)
        proj, shots = await svc.create_project_from_storyboard(
            StoryboardProjectCreateCommand(
                storyboard_id=sb_id,
                title="W5-FIX6 shot sanitize",
                brief={
                    "voice_id": "voice-uniform-1",
                    "tts_speed": 1.0,
                    "aspect_ratio": "9:16",
                    "selling_points": ["12 hours insulation"],
                    "usage_scene": "commute",
                    "tone": "warm",
                },
                target_duration_seconds=15,
                skip_script_gate=True,
            )
        )
        dispatched = await svc.dispatch_shot_generation(proj.id, shots[0].id)
        return tid, proj.id, dispatched.shot.id, dispatched.version.id


async def _allow_paid(_op: str) -> None:
    return None


async def test_shot_executor_402_sanitizes_stream_event_and_releases_credits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, _shot_id, ver_id = await _seed_single_pending_shot(factory)
        executor = _make_shot_executor(
            factory,
            tmp_path,
            tid,
            video_provider=_RaisingVideoProvider(
                VideoProviderAccountNotReady(RAW_ERR, submit_outcome="not_accepted")
            ),
        )
        with tenant_scope(tid):
            result_ver = await executor.execute_shot_version(proj_id, ver_id)

        assert result_ver.status is ShotStatus.FAILED
        assert result_ver.error_code == "PROVIDER_ACCOUNT_NOT_READY"
        assert "sk-secret-leak-9999" not in (result_ver.error_detail or "")
        assert "[REDACTED]" in (result_ver.error_detail or "")

        async with factory() as s:
            bind_session_tenant(s, tid)
            active, _settled, released = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_shot_version_credit_totals(proj_id, ver_id)
            assert active == 0
            assert released > 0

            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                proj_id, after_sequence=0, limit=50
            )
            failed_events = [ev for ev in events if ev.event_type == "shot.failed"]
            assert len(failed_events) == 1
            payload = failed_events[0].payload
            assert payload["error_code"] == "PROVIDER_ACCOUNT_NOT_READY"
            assert payload["user_message"] == seller_user_message(
                "PROVIDER_ACCOUNT_NOT_READY", default=GENERIC_SHOT_USER_MESSAGE
            )
            _assert_no_leak(payload["user_message"])
    finally:
        await engine.dispose()


async def test_shot_executor_unknown_outcome_marks_reconciling_without_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid, proj_id, _shot_id, ver_id = await _seed_single_pending_shot(factory)
        executor = _make_shot_executor(
            factory,
            tmp_path,
            tid,
            video_provider=_RaisingVideoProvider(
                VideoProviderUnavailable(RAW_ERR, submit_outcome="unknown")
            ),
        )
        with tenant_scope(tid):
            result_ver = await executor.execute_shot_version(proj_id, ver_id)

        assert result_ver.status is ShotStatus.RECONCILING
        assert "sk-secret-leak-9999" not in (result_ver.error_detail or "")

        async with factory() as s:
            bind_session_tenant(s, tid)
            active, _settled, released = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_shot_version_credit_totals(proj_id, ver_id)
            assert active > 0
            assert released == 0

            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                proj_id, after_sequence=0, limit=50
            )
            rec_events = [ev for ev in events if ev.event_type == "shot.reconcile_required"]
            assert len(rec_events) == 1
            _assert_no_leak(str(rec_events[0].payload))
    finally:
        await engine.dispose()


async def test_shot_executor_assembly_failure_sanitizes_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            sb_id, _src, _snap, _fact, _pf = await _seed_storyboard(
                s, tid, shot_count=5, shot_duration=3
            )
            svc = VideoShotService(s, tenant_id=tid)
            proj, shots = await svc.create_project_from_storyboard(
                StoryboardProjectCreateCommand(
                    storyboard_id=sb_id,
                    title="W5-FIX6 assembly sanitize",
                    brief={
                        "voice_id": "voice-uniform-1",
                        "tts_speed": 1.0,
                        "aspect_ratio": "9:16",
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                    },
                    target_duration_seconds=15,
                    skip_script_gate=True,
                )
            )
            clip_dir = tmp_path / "tenants" / str(tid) / str(proj.id) / "clips"
            clip_dir.mkdir(parents=True, exist_ok=True)
            s_repo = VideoShotRepository(s, tenant_id=tid)
            for idx, shot in enumerate(shots):
                dispatched = await svc.dispatch_shot_generation(proj.id, shot.id)
                clip_path = clip_dir / f"shot-{idx}.mp4"
                clip_path.write_bytes(b"fake-mp4")
                rel = str(clip_path.relative_to(tmp_path))
                await s_repo.update_shot_version(
                    dispatched.version.id,
                    values={
                        "status": ShotStatus.SUCCEEDED.value,
                        "clip_storage_path": rel,
                        "clip_sha256": hashlib.sha256(b"fake-mp4").hexdigest(),
                        "clip_duration_seconds": 3.0,
                        "finished_at": datetime.now(UTC),
                    },
                )
                await s_repo.update_shot(
                    proj.id,
                    shot.id,
                    values={
                        "status": ShotStatus.SUCCEEDED.value,
                    },
                )

        executor = _make_shot_executor(
            factory, tmp_path, tid, assembler=_RaisingAssembler()
        )
        with tenant_scope(tid), pytest.raises(StepExecutionFailed):
            await executor.assemble_multishot(proj.id)

        async with factory() as s:
            bind_session_tenant(s, tid)
            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                proj.id, after_sequence=0, limit=50
            )
            asm_failed = [ev for ev in events if ev.event_type == "assembly.failed"]
            assert len(asm_failed) == 1
            assert asm_failed[0].payload["user_message"] == seller_user_message(
                "MEDIA_ASSEMBLY_ERROR", default=GENERIC_ASSEMBLY_USER_MESSAGE
            )
            _assert_no_leak(asm_failed[0].payload["user_message"])
    finally:
        await engine.dispose()


async def test_traditional_step_executor_sanitizes_step_error_message_and_releases_credits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled", _allow_paid
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            proj = await VideoProjectService(s).create(
                VideoProjectCommand(
                    scene=SceneKey.FAST_MODE,
                    title="W5-FIX6 legacy executor sanitize",
                    brief={
                        "prompt": "A compact thermal bottle on a wooden desk.",
                        "target_duration_seconds": 3,
                        "aspect_ratio": "9:16",
                        "language": "zh-CN",
                    },
                )
            )
            started = await VideoProjectRunner(s).start_next(proj.id)

        step_executor = VideoProjectStepExecutor(
            text_provider=_RaisingTextProvider(
                TextProviderAccountNotReady(RAW_ERR, submit_outcome="not_accepted")
            ),
            video_provider=_FakeVideoProvider(),
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(max_credits=10_000, max_paid_submits=10, max_text_calls=10),
        )
        worker = VideoProjectWorker(factory, step_executor, output_root=tmp_path)
        with tenant_scope(tid):
            failed_proj = await worker.execute_current(started.id)

        failed_step = failed_proj.steps[0]
        assert failed_step.status.value == "failed"
        assert failed_step.error_code == "PROVIDER_ACCOUNT_NOT_READY"
        assert failed_step.error_message == seller_user_message("PROVIDER_ACCOUNT_NOT_READY")
        _assert_no_leak(failed_step.error_message)

        async with factory() as s:
            bind_session_tenant(s, tid)
            summary = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_tenant_credit_totals()
            assert summary[0] == 0  # active held credits released
    finally:
        await engine.dispose()


async def test_batch_variant_shot_failure_sanitizes_event_and_step_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            p_svc = ProductService(s)
            product = await p_svc.create_manual_product(
                title="W5-FIX6 Batch Bottle",
                description="Insulated bottle",
                category_path=("home", "drinkware"),
                images=(),
                price_amount=Decimal("99.00"),
                price_currency="CNY",
                facts=[
                    FactCommand(
                        claim_type="feature",
                        claim="Keeps water warm for 12 hours.",
                        value={},
                        evidence_kind="user_assertion",
                        evidence_locator="test",
                        evidence_excerpt="Keeps water warm for 12 hours.",
                        confidence=Decimal(1),
                    )
                ],
            )
            fact_id = product.facts[0].id
            await p_svc.transition_fact(product.product_id, fact_id, FactStatus.CONFIRMED)
            await estimate_batch(
                s,
                tenant_id=tid,
                product_id=product.product_id,
                target_duration_seconds=15,
                quality_tier="standard",
                variants=[
                    {
                        "label": "v1",
                        "hook": "Hook A",
                        "selected_fact_ids": [fact_id],
                        "style": "direct",
                        "aspect_ratio": "9:16",
                    }
                ],
            )
            batch_res = await create_batch(
                s,
                tenant_id=tid,
                product_id=product.product_id,
                title="W5-FIX6 Batch",
                target_duration_seconds=15,
                quality_tier="standard",
                voice_id="voice-uniform-1",
                variants=[
                    {
                        "label": "v1",
                        "hook": "Hook A",
                        "selected_fact_ids": [fact_id],
                        "style": "direct",
                        "aspect_ratio": "9:16",
                    }
                ],
                auto_start=True,
                idempotency_key=f"w5fix6-batch-{uuid4().hex[:8]}",
            )
            variant_proj_id = UUID(str(batch_res["variants"][0]["project_id"]))
            s_repo = VideoShotRepository(s, tenant_id=tid)
            shots = await s_repo.list_shots(variant_proj_id)
            target_shot = shots[0]
            assert target_shot.current_version_id is not None
            ver_id = target_shot.current_version_id

        executor = _make_shot_executor(
            factory,
            tmp_path,
            tid,
            video_provider=_RaisingVideoProvider(
                VideoProviderAccountNotReady(RAW_ERR, submit_outcome="not_accepted")
            ),
        )
        with tenant_scope(tid):
            ver_after = await executor.execute_shot_version(variant_proj_id, ver_id)

        assert ver_after.status is ShotStatus.FAILED
        assert ver_after.error_code == "PROVIDER_ACCOUNT_NOT_READY"
        async with factory() as s:
            bind_session_tenant(s, tid)
            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                variant_proj_id, after_sequence=0, limit=50
            )
            failed_events = [ev for ev in events if ev.event_type == "shot.failed"]
            assert len(failed_events) == 1
            assert failed_events[0].payload["user_message"] == seller_user_message(
                "PROVIDER_ACCOUNT_NOT_READY", default=GENERIC_SHOT_USER_MESSAGE
            )
            _assert_no_leak(failed_events[0].payload["user_message"])
            proj = await VideoProjectRepository(s, tenant_id=tid).get(variant_proj_id)
            assert proj is not None
            for step in proj.steps:
                _assert_no_leak(step.error_message)
    finally:
        await engine.dispose()


async def test_viral_replication_decompose_and_project_shot_sanitize_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    monkeypatch.setattr("app.application.viral_replication.ensure_paid_calls_enabled", _allow_paid, raising=False)
    monkeypatch.setattr("app.application.viral_replication_executor.ensure_paid_calls_enabled", _allow_paid)
    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            upload_id = uuid4()
            obj_key = f"tenants/{tid}/uploads/{upload_id}/ref.mp4"
            ref_path = tmp_path / obj_key
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            data = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
            ref_path.write_bytes(data)
            now = datetime.now(UTC)
            s.add(
                DirectUploadRecord(
                    id=upload_id,
                    tenant_id=tid,
                    object_key=obj_key,
                    filename="ref.mp4",
                    declared_content_type="video/mp4",
                    declared_size_bytes=len(data),
                    max_size_bytes=max(len(data), 1024 * 1024),
                    purpose="reference_video",
                    storage_backend="local",
                    signature_nonce=uuid4().hex,
                    status="verified",
                    actual_size_bytes=len(data),
                    verified_mime_type="video/mp4",
                    sha256=hashlib.sha256(data).hexdigest(),
                    duration_seconds=9.0,
                    expires_at=now + timedelta(minutes=15),
                    verified_at=now,
                    purge_after=now + timedelta(days=7),
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.flush()

            vr_svc = ViralReplicationService(s, tenant_id=tid)
            job = await vr_svc.create_job(
                reference_upload_id=upload_id,
                product_id=None,
                target_duration_seconds=15,
                aspect_ratio="9:16",
                language="zh-CN",
                rights_declaration_input={
                    "accepted": True,
                    "policy_version": CURRENT_RIGHTS_POLICY_VERSION,
                    "scope": "analysis_only",
                },
                created_by_user_id="w5fix6-user",
                idempotency_key=f"w5fix6-vr-{uuid4().hex[:8]}",
            )
            await vr_svc.request_decompose(
                job_id=job.id,
                actor_user_id="w5fix6-user",
            )
            job_id = job.id

        async with factory() as s, s.begin():
            bind_session_tenant(s, tid)
            vr_exec = ViralReplicationExecutor(
                s,
                tenant_id=tid,
                output_root=tmp_path,
                scene_detector=_FakeSceneDetector(),
                asr_provider=_RaisingAsrProvider(),
                visual_provider=_NoopVisualProvider(),
            )
            status_after = await vr_exec.execute_decompose(job_id)
            assert status_after == "reconciling"
            job_row = await s.get(ViralReplicationJobRecord, job_id)
            assert job_row is not None
            assert job_row.error_code == "VIRAL_REPLICATION_UNRECONCILED"
            _assert_no_leak(job_row.error_detail)

        # Also cover dead_letter_shot_version rejecting unsafe custom user_message
        tid2, proj_id, _shot_id, ver_id = await _seed_single_pending_shot(factory)
        async with factory() as s, s.begin():
            bind_session_tenant(s, tid2)
            await dead_letter_shot_version(
                s,
                tenant_id=tid2,
                project_id=proj_id,
                shot_version_id=ver_id,
                error_code="PROVIDER_ACCOUNT_NOT_READY",
                error_detail=RAW_ERR,
                user_message=RAW_ERR,
            )
        async with factory() as s:
            bind_session_tenant(s, tid2)
            events = await VideoStreamEventService(s, tenant_id=tid2).list_after(
                proj_id, after_sequence=0, limit=50
            )
            failed_events = [ev for ev in events if ev.event_type == "shot.failed"]
            assert len(failed_events) == 1
            _assert_no_leak(failed_events[0].payload["user_message"])
            assert failed_events[0].payload["user_message"] == seller_user_message(
                "PROVIDER_ACCOUNT_NOT_READY", default=GENERIC_SHOT_USER_MESSAGE
            )
    finally:
        await engine.dispose()


async def test_generation_worker_and_api_error_handlers_sanitize_raw_provider_errors() -> None:
    from app.api.routes.provider_settings import list_tencent_mps_voices
    from app.api.routes.studio_avatar_dubbing import _map_b9_error

    prob = _map_b9_error(TranslationProviderError(RAW_ERR))
    assert prob.status == 502
    _assert_no_leak(prob.detail)
    assert prob.detail == seller_user_message("TRANSLATION_PROVIDER_ERROR")

    # Also verify provider_settings.list_tencent_mps_voices sanitizes TtsProviderError.
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.api.problems import ApiProblem
    from app.domain.providers.credentials import ProviderKey, ResolvedCredential

    fake_svc = MagicMock()
    fake_svc.resolve = AsyncMock(
        return_value=ResolvedCredential(
            provider_key=ProviderKey.TENCENT_MPS,
            base_url="https://mps.tencentcloudapi.com",
            model="tts-l1-v3",
            api_key="AKIDtest:secret",
            source="environment",
        )
    )
    fake_svc.validate_base_url = AsyncMock(return_value="https://mps.tencentcloudapi.com")
    fake_tts = MagicMock()
    fake_tts.describe_voices = AsyncMock(side_effect=TtsProviderError(RAW_ERR))
    with (
        patch(
            "app.api.routes.provider_settings.build_provider_credential_service",
            return_value=fake_svc,
        ),
        patch(
            "app.api.routes.provider_settings.TencentMpsTtsProvider",
            return_value=fake_tts,
        ),
        pytest.raises(ApiProblem) as tts_exc,
    ):
        await list_tencent_mps_voices(session=SimpleNamespace(), guard=MagicMock())  # type: ignore[arg-type]
    assert tts_exc.value.status == 502
    assert tts_exc.value.code == "TTS_VOICES_UNAVAILABLE"
    _assert_no_leak(tts_exc.value.detail)
    assert tts_exc.value.detail == seller_user_message("TTS_VOICES_UNAVAILABLE")

    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=1000)
            p_svc = ProductService(s)
            product = await p_svc.create_manual_product(
                title="W5-FIX6 Gen Bottle",
                description="Insulated bottle",
                category_path=("home", "drinkware"),
                images=(),
                price_amount=Decimal("99.00"),
                price_currency="CNY",
                facts=[
                    FactCommand(
                        claim_type="feature",
                        claim="Keeps water warm for 12 hours.",
                        value={},
                        evidence_kind="user_assertion",
                        evidence_locator="test",
                        evidence_excerpt="Keeps water warm for 12 hours.",
                        confidence=Decimal(1),
                    )
                ],
            )
            fact_id = product.facts[0].id
            await p_svc.transition_fact(product.product_id, fact_id, FactStatus.CONFIRMED)
            from app.application.generations import GenerationCommand, GenerationService

            queued = await GenerationService(s).queue(
                product_id=product.product_id,
                idempotency_key=f"w5fix6-gen-{uuid4().hex[:8]}",
                command=GenerationCommand(
                    target_duration_seconds=15,
                    language="zh-CN",
                    audience="general",
                    creative_pattern_key="problem_solution",
                    selected_fact_ids=(fact_id,),
                    excluded_fact_ids=(),
                    promotion_fact_id=None,
                ),
                provider="openai_compatible",
                model="deepseek-v4.1-flash",
            )
            job_id = queued.job.id

        class _RaisingScriptProvider:
            async def generate(self, request: Any) -> Any:
                raise ScriptProviderError(RAW_ERR)

        with tenant_scope(tid):
            await GenerationWorker(factory, _RaisingScriptProvider()).run(job_id)

        async with factory() as s:
            bind_session_tenant(s, tid)
            job_row = await s.get(JobRecord, job_id)
            assert job_row is not None
            assert job_row.state == "failed"
            _assert_no_leak(job_row.error_detail)
            events = list(
                (
                    await s.scalars(
                        select(JobEventRecord).where(JobEventRecord.job_id == job_id)
                    )
                ).all()
            )
            assert events
            for ev in events:
                _assert_no_leak(ev.error_detail)
    finally:
        await engine.dispose()
