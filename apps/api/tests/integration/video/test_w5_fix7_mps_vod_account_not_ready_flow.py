"""W5-FIX7 integration tests: MPS code 105 and VOD 402 release credits with fixed seller copy."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.adapters.providers.tencent_vod_aigc_image import TencentVodAigcImageProvider
from app.application.video_project_executor import StepExecutionFailed, VideoProjectStepExecutor
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import (
    VideoProjectCommand,
    VideoProjectRunner,
    VideoProjectService,
)
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import StoryboardProjectCreateCommand, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.domain.sage_contracts.error_codes import (
    GENERIC_SHOT_USER_MESSAGE,
    seller_user_message,
)
from app.domain.video.budget import BudgetLimits
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import ShotStatus
from app.ports.image_provider import ImageGenerationRequest
from tests.integration.video.test_multishot_pipeline_integration import (
    _db_url,
    _FakeAssembler,
    _FakeIntake,
    _FakeProbe,
    _FakeVideoProvider,
    _seed_storyboard,
    _seed_tenant_with_credits,
)

FAKE_APP_ID = "1301234567"
FAKE_SUB_APP_ID = "1500012345"
MPS_CODE_105_MSG = f"get mps id failed: {FAKE_APP_ID} get mps id failed, code: 105"


class _StaticResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        return ("93.184.216.34",)


async def _allow_paid(_op: str) -> None:
    return None


def _mps_code_105_provider(calls: list[str]) -> TencentMpsTtsProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers.get("x-tc-action", ""))
        return httpx.Response(
            200,
            json={"Response": {"ErrorCode": 105, "Msg": MPS_CODE_105_MSG}},
        )

    return TencentMpsTtsProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://mps.tencentcloudapi.com",
        secret="AKIDtest-secret-id:test-secret-key",
        guard=SsrfGuard(_StaticResolver()),
    )


def _vod_402_provider(calls: list[str]) -> TencentVodAigcImageProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers.get("x-tc-action", ""))
        return httpx.Response(
            402,
            json={
                "Response": {
                    "Error": {
                        "Code": "PaymentRequired",
                        "Message": f"SubAppId={FAKE_SUB_APP_ID} balance insufficient",
                    }
                }
            },
        )

    return TencentVodAigcImageProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://vod.tencentcloudapi.com",
        secret=f"{FAKE_SUB_APP_ID}:AKIDtest-secret-id:test-secret-key",
        poll_interval_seconds=0.01,
        max_polls=2,
    )


async def _seed_pending_shot(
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
                title="W5-FIX7 MPS code 105 shot",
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


async def test_shot_executor_mps_code_105_releases_credits_and_emits_fixed_seller_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid)
    mps_calls: list[str] = []
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid: UUID | None = None
    proj_id: UUID | None = None
    try:
        tid, proj_id, _shot_id, ver_id = await _seed_pending_shot(factory)
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=_FakeVideoProvider(),
            tts_provider=_mps_code_105_provider(mps_calls),
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits.for_multi_shot(target_duration_seconds=15),
            tenant_id=tid,
            poll_interval_seconds=0.01,
            requeue_on_poll_pending=False,
        )
        with tenant_scope(tid):
            result_ver = await executor.execute_shot_version(proj_id, ver_id)

        assert mps_calls == ["TextToSpeech"]
        assert result_ver.status is ShotStatus.FAILED
        assert result_ver.error_code == "PROVIDER_ACCOUNT_NOT_READY"
        assert FAKE_APP_ID not in (result_ver.error_detail or "")

        async with factory() as s:
            bind_session_tenant(s, tid)
            active, _settled, released = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_shot_version_credit_totals(proj_id, ver_id)
            assert active == 0
            assert released > 0

            tts_attempts = (
                await s.scalars(
                    select(VideoProjectSubmitAttemptRecord).where(
                        VideoProjectSubmitAttemptRecord.project_id == proj_id,
                        VideoProjectSubmitAttemptRecord.shot_version_id == ver_id,
                        VideoProjectSubmitAttemptRecord.operation == "tts",
                    )
                )
            ).all()
            assert len(tts_attempts) == 1
            assert tts_attempts[0].status == "rejected_not_charged"
            assert tts_attempts[0].error_code == "PROVIDER_ACCOUNT_NOT_READY"

            events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                proj_id, after_sequence=0, limit=50
            )
            assert not any(ev.event_type == "shot.reconcile_required" for ev in events)
            failed_events = [ev for ev in events if ev.event_type == "shot.failed"]
            assert len(failed_events) == 1
            payload = failed_events[0].payload
            assert payload["error_code"] == "PROVIDER_ACCOUNT_NOT_READY"
            assert payload["user_message"] == seller_user_message(
                "PROVIDER_ACCOUNT_NOT_READY", default=GENERIC_SHOT_USER_MESSAGE
            )
            assert FAKE_APP_ID not in payload["user_message"]
    finally:
        if tid is not None and proj_id is not None:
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
        await engine.dispose()


async def test_project_executor_vod_402_and_mps_code_105_release_credits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled", _allow_paid
    )
    vod_calls: list[str] = []
    mps_calls: list[str] = []
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            tid = await _seed_tenant_with_credits(s, credits=50_000)
            _sb_id, src_id, snap_id, fact_id, _pf = await _seed_storyboard(
                s, tid, shot_count=5, shot_duration=3
            )
            proj = await VideoProjectService(s).create(
                VideoProjectCommand(
                    scene=SceneKey.S1_PRODUCT_DIRECT,
                    title="W5-FIX7 VOD 402 and MPS 105",
                    product_id=src_id,
                    fact_snapshot_id=snap_id,
                    selected_fact_ids=(fact_id,),
                    brief={
                        "prompt": "A compact thermal bottle.",
                        "product_name": "Thermal Bottle",
                        "selling_points": ["12 hours insulation"],
                        "usage_scene": "commute",
                        "tone": "warm",
                        "target_duration_seconds": 15,
                        "aspect_ratio": "9:16",
                        "language": "zh-CN",
                        "voice_id": "voice-uniform-1",
                        "voiceover": "12 hours insulation",
                        "tts_speed": 1.0,
                    },
                )
            )
            started = await VideoProjectRunner(s).start_next(proj.id)

        step_executor = VideoProjectStepExecutor(
            text_provider=None,
            video_provider=_FakeVideoProvider(),
            image_task_provider=_vod_402_provider(vod_calls),
            tts_provider=_mps_code_105_provider(mps_calls),
            intake=_FakeIntake(),
            probe=_FakeProbe(),
            assembler=_FakeAssembler(),
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            budget_limits=BudgetLimits(
                max_credits=10_000, max_paid_submits=10, max_text_calls=10
            ),
        )
        image_step = next(
            st for st in started.steps if st.key is StepKey.KEYFRAME_IMAGES
        )
        image_request = ImageGenerationRequest(
            model="OG:image2_high",
            prompt="A compact thermal bottle on a desk.",
            size="1024x1024",
            n=1,
            response_format="url",
            idempotency_key="w5fix7-proj-img-402",
        )
        with tenant_scope(tid), pytest.raises(StepExecutionFailed) as img_exc:
            await step_executor._image_task(
                started,
                image_step,
                image_request,
                input_digest="a" * 64,
            )
        assert vod_calls == ["CreateAigcImageTask"]
        assert img_exc.value.code == "PROVIDER_ACCOUNT_NOT_READY"
        assert FAKE_SUB_APP_ID not in str(img_exc.value)

        with tenant_scope(tid), pytest.raises(StepExecutionFailed) as tts_exc:
            await step_executor._tts(started)
        assert mps_calls == ["TextToSpeech"]
        assert tts_exc.value.code == "PROVIDER_ACCOUNT_NOT_READY"
        assert FAKE_APP_ID not in str(tts_exc.value)

        async with factory() as s:
            bind_session_tenant(s, tid)
            active, _settled, released = await PointsLedgerRepository(
                s, tenant_id=tid
            ).get_tenant_credit_totals()
            assert active == 0
            assert released > 0

            attempts = (
                await s.scalars(
                    select(VideoProjectSubmitAttemptRecord).where(
                        VideoProjectSubmitAttemptRecord.project_id == started.id,
                    )
                )
            ).all()
            by_op = {row.operation: row for row in attempts}
            assert by_op["image"].status == "rejected_not_charged"
            assert by_op["image"].error_code == "PROVIDER_ACCOUNT_NOT_READY"
            assert by_op["tts"].status == "rejected_not_charged"
            assert by_op["tts"].error_code == "PROVIDER_ACCOUNT_NOT_READY"
    finally:
        await engine.dispose()
