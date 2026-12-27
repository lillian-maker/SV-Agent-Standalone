"""TDD integration tests for _execute_shot_tts bare exception fallback (B4 / W1-FIX parity)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import StepBlocked
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, VideoShotVersion


class _RaisingTtsProvider:
    provider_label = "fake_tts"

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc
        self.call_count = 0

    async def synthesize(self, request: Any) -> Any:
        self.call_count += 1
        raise self._exc


class _NoopVideoProvider:
    async def submit(self, request: Any) -> Any:
        raise AssertionError("video provider should not be called")

    async def poll(self, task_id: str) -> Any:
        raise AssertionError("video provider should not be called")


class _NoopIntake:
    async def download(self, url: str, target_dir: Path) -> Any:
        raise AssertionError("intake should not be called")


class _NoopProbe:
    async def probe(self, media: Any) -> Any:
        raise AssertionError("probe should not be called")


class _NoopAssembler:
    async def assemble(self, request: Any) -> Any:
        raise AssertionError("assembler should not be called")


@pytest.mark.parametrize(
    "boom",
    [
        TimeoutError("tts socket timed out"),
        RuntimeError("unexpected tts crash"),
    ],
    ids=["timeout_error", "runtime_error"],
)
async def test_execute_shot_tts_bare_exception_keeps_reserve_and_blocks_retry(
    tmp_path: Path,
    boom: BaseException,
) -> None:
    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    shot_id = uuid4()
    version_id = uuid4()
    now = datetime.now(UTC)
    try:
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:id, 'personal', 'b4-tts-fallback', 'active')"
                ),
                {"id": tid},
            )
            with tenant_scope(tid):
                await PointsLedgerRepository(
                    session, tenant_id=tid
                ).set_tenant_synthetic_credit_limit(1000)

        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=f"TTS Fallback {uuid4().hex[:6]}",
            brief={
                "product_name": "Demo",
                "selling_points": ["fast"],
                "duration_seconds": 15,
                "usage_scene": "daily",
                "tone": "warm",
                "voice_id": "voice-test-1",
            },
            fact_binding_mode=FactBindingMode.EXEMPT,
            sell_price_card_version="sell-provisional-v1",
        )
        input_digest = uuid4().hex + uuid4().hex
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                await VideoProjectRepository(session, tenant_id=tid).add(project)
                session.add(
                    VideoProjectShotRecord(
                        id=shot_id,
                        project_id=project.id,
                        position=1,
                        visual_prompt="product hero shot",
                        voiceover_text="这是一段需要配音的测试口播。",
                        caption_text="",
                        duration_seconds=4,
                        status="generating",
                        current_version_number=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
                session.add(
                    VideoProjectShotVersionRecord(
                        id=version_id,
                        shot_id=shot_id,
                        project_id=project.id,
                        version_number=1,
                        prompt_snapshot="product hero shot",
                        voiceover_snapshot="这是一段需要配音的测试口播。",
                        caption_snapshot="",
                        duration_seconds=4,
                        input_digest=input_digest,
                        idempotency_key=f"b4-tts-fb-{version_id.hex[:12]}",
                        status="generating",
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()

        version = VideoShotVersion(
            id=version_id,
            shot_id=shot_id,
            project_id=project.id,
            version_number=1,
            status=ShotStatus.GENERATING,
            prompt_snapshot="product hero shot",
            voiceover_snapshot="这是一段需要配音的测试口播。",
            caption_snapshot="",
            duration_seconds=4,
            requested_provider_duration_seconds=4,
            bound_fact_ids_snapshot=(),
            model="minimax-video-h3",
            resolution="768P",
            aspect_ratio="9:16",
            seed=None,
            consistency_mode="text_only",
            degraded_fields=(),
            input_digest=input_digest,
            idempotency_key=f"b4-tts-fb-{version_id.hex[:12]}",
            keyframe_storage_path=None,
            keyframe_sha256=None,
            clip_storage_path=None,
            clip_sha256=None,
            clip_duration_seconds=None,
            tts_storage_path=None,
            tts_sha256=None,
            tts_duration_seconds=None,
            credits_reserved=0,
            credits_settled=0,
            credits_released=0,
            error_code=None,
            error_detail=None,
            regenerate_reason=None,
            created_at=now,
            updated_at=now,
        )
        tts_provider = _RaisingTtsProvider(boom)
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=_NoopVideoProvider(),  # type: ignore[arg-type]
            tts_provider=tts_provider,  # type: ignore[arg-type]
            tts_model="tts-l1-v3",
            default_voice_id="voice-test-1",
            intake=_NoopIntake(),  # type: ignore[arg-type]
            probe=_NoopProbe(),  # type: ignore[arg-type]
            assembler=_NoopAssembler(),  # type: ignore[arg-type]
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            tenant_id=tid,
        )
        limits = BudgetLimits(
            max_video_seconds=60.0,
            max_credits=1000,
            max_paid_submits=10,
            max_tts_characters=5000,
        )
        shot_dir = tmp_path / "shot-1"
        shot_dir.mkdir(parents=True, exist_ok=True)

        with tenant_scope(tid):
            # First call must catch bare exception, mark unreconciled, and raise StepBlocked.
            with pytest.raises(StepBlocked) as first_exc:
                await executor._execute_shot_tts(
                    project=project,
                    version=version,
                    limits=limits,
                    shot_dir=shot_dir,
                    tenant_id=tid,
                )
            assert first_exc.value.code == "TTS_SUBMIT_UNRECONCILED"
            assert tts_provider.call_count == 1

            # Verify submit attempt moved to unreconciled with exception class recorded.
            async with factory() as session:
                attempts = list(
                    await session.scalars(
                        select(VideoProjectSubmitAttemptRecord).where(
                            VideoProjectSubmitAttemptRecord.project_id == project.id,
                            VideoProjectSubmitAttemptRecord.operation == "tts",
                        )
                    )
                )
                assert len(attempts) == 1
                assert attempts[0].status == "unreconciled"
                assert attempts[0].error_code == "TTS_SUBMIT_UNRECONCILED"
                assert type(boom).__name__ in (attempts[0].error_detail or "")

                # Verify ledger contains ONLY reserve (never release or settle).
                entries = list(
                    await session.scalars(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.project_id == project.id,
                            PointsLedgerEntryRecord.operation == "tts",
                        )
                    )
                )
                assert [e.entry_type for e in entries] == ["reserve"]

            # Second call MUST NOT re-invoke tts_provider.synthesize.
            with pytest.raises(StepBlocked) as second_exc:
                await executor._execute_shot_tts(
                    project=project,
                    version=version,
                    limits=limits,
                    shot_dir=shot_dir,
                    tenant_id=tid,
                )
            assert second_exc.value.code == "TTS_SUBMIT_UNRECONCILED"
            assert tts_provider.call_count == 1
    finally:
        await engine.dispose()
