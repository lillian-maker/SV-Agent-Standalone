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
        meta = reloaded.brief["shot_routing_metadata"][str(shots[0].id)]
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


@pytest.mark.asyncio
async def test_b4_reorder_4_shots_with_t6_moved_to_pos2_preserves_routing_by_shot_id(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """B4 red-light: reordering T6 from pos 4 to pos 2 must keep routing tied to shot.id, not position."""
    import base64

    from app.adapters.media.ffmpeg_endcard import EndcardRenderRequest, EndcardRenderResult
    from app.domain.video.asset_hygiene import AssetHygieneGrade, make_synthetic_png

    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)

    clean_png = make_synthetic_png(64, 80, bg_rgb=(250, 248, 245))
    clean_sha = hashlib.sha256(clean_png).hexdigest()
    clean_uri = "data:image/png;base64," + base64.b64encode(clean_png).decode("ascii")

    tid = await _seed_tenant(db_session)
    with tenant_scope(tid):
        prod_svc = ProductService(db_session)
        view = await prod_svc.create_manual_product(
            title="Momcozy KleanPal Pro",
            description="glossy white rounded-rectangular countertop bottle washer",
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
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="B4 Reorder Routing",
            brief={
                "product_name": "Momcozy KleanPal Pro",
                "selling_points": [confirmed.claim],
                "usage_scene": "kitchen",
                "tone": "warm",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                "product_image_hygiene": [
                    {
                        "original_sha256": "1" * 64,
                        "cleaned_sha256": clean_sha,
                        "grade": AssetHygieneGrade.CLEANABLE_HERO.value,
                        "cleaned_image_url": clean_uri,
                        "claim_free_attested_by": "qa-reviewer",
                        "claim_free_attested_at": "2027-01-02T12:00:00+00:00",
                    }
                ],
            },
            now=datetime.now(UTC),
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
                    "duration_seconds": 3,
                    "visual": "Kitchen sink with bottles",
                    "shot_execution_class": ShotExecutionClass.T4_PAIN_POINT_BROLL.value,
                },
                {
                    "index": 2,
                    "duration_seconds": 4,
                    "visual": "Countertop bottle washer",
                    "action": "hands place baby bottle",
                    "camera": "slow push-in stopping at medium shot",
                    "shot_execution_class": ShotExecutionClass.T2_HAND_INTERACTION_MID.value,
                },
                {
                    "index": 3,
                    "duration_seconds": 4,
                    "visual": "Hero washer shot",
                    "shot_execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
                },
                {
                    "index": 4,
                    "duration_seconds": 4,
                    "visual": "Static endcard packshot",
                    "shot_execution_class": ShotExecutionClass.T6_STATIC_ENDCARD_PACKSHOT.value,
                    "endcard_headline": "Momcozy KleanPal Pro",
                },
            ],
            target_duration_seconds=15,
        )
        ai_shot = shots[1]
        t6_shot = shots[3]

        # Move T6 from position 4 -> position 2; AI shot shifts from position 2 -> position 3.
        reordered = await shot_svc.reorder_shots(
            project.id, [shots[0].id, t6_shot.id, ai_shot.id, shots[2].id]
        )
        assert [s.id for s in reordered] == [shots[0].id, t6_shot.id, ai_shot.id, shots[2].id]

        d_ai = await shot_svc.dispatch_shot_generation(
            project.id,
            ai_shot.id,
            model="kling-video-v4",
            resolution="720p",
            aspect_ratio="9:16",
        )
        d_t6 = await shot_svc.dispatch_shot_generation(
            project.id,
            t6_shot.id,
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

        endcard_calls: list[EndcardRenderRequest] = []

        class _FakeEndcardRenderer:
            async def render(self, request: EndcardRenderRequest) -> EndcardRenderResult:
                endcard_calls.append(request)
                payload = b"endcard-mp4-bytes"
                request.output_path.parent.mkdir(parents=True, exist_ok=True)
                request.output_path.write_bytes(payload)
                return EndcardRenderResult(
                    path=request.output_path,
                    sha256=hashlib.sha256(payload).hexdigest(),
                    size_bytes=len(payload),
                    duration_seconds=request.duration_seconds,
                    width=request.width,
                    height=request.height,
                    video_codec="h264",
                )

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
            endcard_renderer=_FakeEndcardRenderer(),
        )
        await executor.execute_shot_version(project.id, d_ai.version.id, tenant_id=tid)
        assert len(spy.requests) == 1
        assert "slow push-in stopping at medium shot" in spy.requests[0].prompt
        assert len(endcard_calls) == 0

        await executor.execute_shot_version(project.id, d_t6.version.id, tenant_id=tid)
        assert len(spy.requests) == 1  # zero outbound call for T6 shot
        assert len(endcard_calls) == 1
        assert endcard_calls[0].headline_text == "Momcozy KleanPal Pro"


@pytest.mark.asyncio
async def test_b4_create_update_archive_and_expand_routing_metadata_by_shot_id(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """B4: create_shot/update_shot wire camera/action/execution_class; archive cleans key; expand replaces stale map."""
    from app.application.video_shots import (
        SHOT_ROUTING_METADATA_KEY,
        ShotCreateInput,
        ShotUpdateInput,
    )

    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = await _seed_tenant(db_session)
    with tenant_scope(tid):
        p_repo = VideoProjectRepository(db_session, tenant_id=tid)
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title="B4 Metadata Lifecycle",
            brief={
                "product_name": "Momcozy KleanPal Pro",
                "selling_points": ["wash and dry"],
                "usage_scene": "kitchen",
                "tone": "warm",
                "aspect_ratio": "9:16",
                "duration_seconds": 15,
                SHOT_ROUTING_METADATA_KEY: {
                    "1": {"camera": "stale-pos-key"},
                    "stale-shot-id": {"camera": "stale-uuid-key"},
                },
            },
            now=datetime.now(UTC),
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
            sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
        )
        await p_repo.add(project)
        shot_svc = VideoShotService(db_session, tenant_id=tid)

        # expand_shots_from_step_output MUST replace stale keys, not merge them.
        expanded = await shot_svc.expand_shots_from_step_output(
            project.id,
            raw_shots=[
                {
                    "index": 1,
                    "duration_seconds": 4,
                    "visual": "Kitchen sink",
                    "camera": "gentle handheld drift",
                    "execution_class": ShotExecutionClass.T4_PAIN_POINT_BROLL.value,
                }
            ],
            target_duration_seconds=15,
        )
        reloaded = await p_repo.get(project.id)
        assert reloaded is not None
        meta_after_expand = reloaded.brief[SHOT_ROUTING_METADATA_KEY]
        assert list(meta_after_expand.keys()) == [str(expanded[0].id)]
        assert meta_after_expand[str(expanded[0].id)]["camera"] == "gentle handheld drift"

        # create_shot persists camera/action/execution_class keyed by str(shot.id).
        created = await shot_svc.create_shot(
            project.id,
            ShotCreateInput(
                visual_prompt="Countertop washer",
                duration_seconds=4,
                camera="slow push-in",
                action="hands place bottles",
                execution_class=ShotExecutionClass.T2_HAND_INTERACTION_MID.value,
            ),
        )
        reloaded = await p_repo.get(project.id)
        assert reloaded is not None
        c_meta = reloaded.brief[SHOT_ROUTING_METADATA_KEY][str(created.id)]
        assert c_meta == {
            "camera": "slow push-in",
            "action": "hands place bottles",
            "execution_class": ShotExecutionClass.T2_HAND_INTERACTION_MID.value,
        }

        # update_shot updates camera/action/execution_class and clears blank string fields.
        await shot_svc.update_shot(
            project.id,
            created.id,
            ShotUpdateInput(
                camera="locked-off static tripod shot",
                action="",
                execution_class=ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
            ),
        )
        reloaded = await p_repo.get(project.id)
        assert reloaded is not None
        u_meta = reloaded.brief[SHOT_ROUTING_METADATA_KEY][str(created.id)]
        assert u_meta == {
            "camera": "locked-off static tripod shot",
            "execution_class": ShotExecutionClass.T1_PRODUCT_HERO_I2V.value,
        }

        # archive_shot removes str(shot.id) from shot_routing_metadata.
        await shot_svc.archive_shot(project.id, created.id)
        reloaded = await p_repo.get(project.id)
        assert reloaded is not None
        assert str(created.id) not in reloaded.brief.get(SHOT_ROUTING_METADATA_KEY, {})
        assert str(expanded[0].id) in reloaded.brief.get(SHOT_ROUTING_METADATA_KEY, {})
