"""W6-I2 integration test: expand_shots_from_step_output(supported_fact_ids + camera + action) -> VideoGenerationRequest.prompt."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.products import FactCommand, ProductService
from app.application.video_project_facts import verify_bound_facts_for_update
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import VideoShotService
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.products.entities import FactStatus
from app.domain.video.consistency import ShotExecutionClass
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus
from app.settings import settings

_MINIMAL_MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 128


class _SpyVideoProvider:
    provider_label = "tokenhub"

    def __init__(self) -> None:
        self.requests: list[VideoGenerationRequest] = []

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.requests.append(request)
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"w6i2-spy-{len(self.requests)}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url=f"https://cdn.example.test/out/{submission.task_id}.mp4",
        )


class _FakeIntake:
    async def download(self, url: str, target_dir: Path, **_: object) -> DownloadedMedia:
        del url
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / "dl.mp4"
        out.write_bytes(_MINIMAL_MP4)
        return DownloadedMedia(
            path=out,
            sha256=hashlib.sha256(_MINIMAL_MP4).hexdigest(),
            size_bytes=len(_MINIMAL_MP4),
            mime_type="video/mp4",
        )


class _FakeProbe:
    async def probe(self, media: DownloadedMedia) -> MediaProbeResult:
        del media
        return MediaProbeResult(
            duration_seconds=4.0,
            width=720,
            height=1280,
            has_audio=False,
            video_codec="h264",
        )


async def _seed_tenant(session: AsyncSession) -> UUID:
    tid = uuid4()
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'organization', :name, 'active')"
        ),
        {"id": tid, "name": f"W6-I2 {tid.hex[:8]}"},
    )
    bind_session_tenant(session, tid)
    await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(50_000)
    return tid


@pytest.mark.asyncio
async def test_expand_shots_preserves_supported_fact_ids_camera_and_action_into_video_request(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """W6-I2 red-light E2E: camera + action + supported_fact_ids flow into VideoGenerationRequest.prompt."""
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)

    tid = await _seed_tenant(db_session)
    with tenant_scope(tid):
        prod_svc = ProductService(db_session)
        view = await prod_svc.create_manual_product(
            title="Momcozy KleanPal Pro",
            description=(
                "glossy white rounded-rectangular countertop bottle washer, "
                "sage-green handle knob, 22,000Pa, 28.2%, No.1"
            ),
            category_path=("Baby Care", "Bottle Washer"),
            images=(),
            price_amount=Decimal("299.99"),
            price_currency="USD",
            facts=[
                FactCommand(
                    claim_type="feature",
                    claim="Rapid Wash in as little as 19 minutes",
                    value={},
                    evidence_kind="user_assertion",
                    evidence_locator="manual-form",
                    evidence_excerpt="Rapid Wash in as little as 19 minutes",
                    confidence=Decimal(1),
                )
            ],
        )
        confirmed = await prod_svc.transition_fact(
            view.product_id, view.facts[0].id, FactStatus.CONFIRMED
        )

        now = datetime.now(UTC)
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="KleanPal Pro Camera Flow",
            brief={
                "product_name": "Momcozy KleanPal Pro",
                "selling_points": [confirmed.claim],
                "usage_scene": "kitchen countertop",
                "tone": "warm",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
            },
            now=now,
            product_id=view.product_id,
            fact_snapshot_id=view.snapshot.id,
            fact_binding_mode=FactBindingMode.BOUND,
            selected_fact_ids=(confirmed.id,),
            target_duration_seconds=15,
            sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        )
        p_repo = VideoProjectRepository(db_session, tenant_id=tid)
        await p_repo.add(project)

        shot_svc = VideoShotService(db_session, tenant_id=tid)
        shots = await shot_svc.expand_shots_from_step_output(
            project.id,
            raw_shots=[
                {
                    "index": 1,
                    "duration_seconds": 4,
                    "visual": "Glossy white bottle washer on warm oak kitchen counter",
                    "action": "hands gently place two clean baby bottles beside the washer",
                    "camera": "slow push-in stopping at medium shot",
                    "shot_execution_class": ShotExecutionClass.T2_HAND_INTERACTION_MID.value,
                    "supported_fact_ids": [str(confirmed.id)],
                }
            ],
            target_duration_seconds=15,
        )
        assert len(shots) == 1
        assert shots[0].bound_fact_ids == (confirmed.id,)
        assert "slow push-in stopping at medium shot" in shots[0].visual_prompt
        assert "hands gently place two clean baby bottles beside the washer" in shots[0].visual_prompt

        reloaded = await p_repo.get(project.id)
        assert reloaded is not None
        meta = reloaded.brief["shot_routing_metadata"]["1"]
        assert meta["camera"] == "slow push-in stopping at medium shot"
        assert meta["execution_class"] == ShotExecutionClass.T2_HAND_INTERACTION_MID.value

        dispatch = await shot_svc.dispatch_shot_generation(
            project.id,
            shots[0].id,
            model="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
        )
        await db_session.commit()

        factory = async_sessionmaker(
            db_session.bind,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )

        async def _fact_loader(proj: VideoProject):
            async with factory() as s:
                bind_session_tenant(s, tid)
                return await verify_bound_facts_for_update(s, proj)

        spy = _SpyVideoProvider()
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=spy,
            intake=_FakeIntake(),  # type: ignore[arg-type]
            probe=_FakeProbe(),  # type: ignore[arg-type]
            assembler=object(),  # type: ignore[arg-type]
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            poll_interval_seconds=0.01,
            max_polls=5,
            requeue_on_poll_pending=False,
            tenant_id=tid,
            fact_loader=_fact_loader,
        )
        await executor.execute_shot_version(project.id, dispatch.version.id, tenant_id=tid)

    assert len(spy.requests) == 1
    prompt = spy.requests[0].prompt
    assert "Momcozy KleanPal Pro" in prompt
    assert "slow push-in stopping at medium shot" in prompt
    assert "hands gently place two clean baby bottles beside the washer" in prompt
    for forbidden in ("22,000Pa", "28.2%", "No.1"):
        assert forbidden not in prompt
