"""B8 integration tests: batch expansion, input_digest sensitivity, shared artifacts & pause/resume."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.batch_quota_models import BatchSharedArtifactRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.video_project_models import VideoProjectRecord
from app.application.points_ledger import PointsLedgerService
from app.application.products import FactCommand, ProductService
from app.application.video_batches import (
    VideoBatchError,
    acquire_or_reuse_shared_artifact,
    cancel_batch,
    complete_shared_artifact,
    compute_shared_artifact_digest,
    create_batch,
    estimate_batch,
    expand_variant_specs,
    handoff_or_cancel_owned_shared_artifacts,
    pause_batch_insufficient_credits,
    resume_batch,
)
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.products.entities import FactStatus
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def _seed_confirmed_product(db_session: AsyncSession) -> tuple[UUID, list[UUID]]:
    svc = ProductService(db_session)
    view = await svc.create_manual_product(
        title="B8 Travel Mug",
        description="Vacuum insulated travel mug",
        category_path=("home", "drinkware"),
        images=(),
        price_amount=None,
        price_currency=None,
        facts=[
            FactCommand(
                claim_type="feature",
                claim="304 stainless steel liner",
                value={},
                evidence_kind="user_assertion",
                evidence_locator="test",
                evidence_excerpt="304 stainless steel liner",
                confidence=Decimal(1),
            ),
            FactCommand(
                claim_type="feature",
                claim="Keeps hot for 6 hours",
                value={},
                evidence_kind="user_assertion",
                evidence_locator="test",
                evidence_excerpt="Keeps hot for 6 hours",
                confidence=Decimal(1),
            ),
        ],
    )
    fids: list[UUID] = []
    for fact in view.facts:
        await svc.transition_fact(view.product_id, fact.id, FactStatus.CONFIRMED)
        fids.append(fact.id)
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    return view.product_id, fids


def test_input_digest_sensitive_to_every_generation_field() -> None:
    """Coordinator Q2: changing ANY single generation field changes input_digest (no sharing)."""
    base_video = {
        "prompt": "mug on wooden desk",
        "model": "seedance-default",
        "provider": "seedance",
        "resolution": "720x1280",
        "aspect_ratio": "9:16",
        "duration_seconds": 15,
        "seed": 42,
        "style": "clean",
        "keyframe_digest": "abc",
        "camera_motion": "pan_right",
    }
    base_digest = compute_shared_artifact_digest("video_clip", base_video)
    for key, alt in (
        ("prompt", "mug on marble desk"),
        ("model", "seedance-pro"),
        ("provider", "other"),
        ("resolution", "1080x1920"),
        ("aspect_ratio", "16:9"),
        ("duration_seconds", 10),
        ("seed", 43),
        ("style", "warm"),
        ("keyframe_digest", "xyz"),
        ("camera_motion", "zoom_in"),
    ):
        mutated = dict(base_video)
        mutated[key] = alt
        assert compute_shared_artifact_digest("video_clip", mutated) != base_digest, key

    base_tts = {
        "voiceover_text": "hello world",
        "voice_id": "v1",
        "tts_speed": "1.0",
        "language": "zh-CN",
        "tts_model": "tts-1",
        "provider": "mps",
    }
    base_tts_digest = compute_shared_artifact_digest("tts", base_tts)
    for key, alt in (
        ("voiceover_text", "hello world!"),
        ("voice_id", "v2"),
        ("tts_speed", "1.2"),
        ("language", "en-US"),
        ("tts_model", "tts-2"),
        ("provider", "other"),
    ):
        mutated = dict(base_tts)
        mutated[key] = alt
        assert compute_shared_artifact_digest("tts", mutated) != base_tts_digest, key


async def test_batch_dedup_pricing_single_owner_handoff_and_waiver_propagation(
    db_session: AsyncSession,
) -> None:
    """M2=A & Q2=A: dedup original price, reuse 0 cr, handoff before success, waiver blocks consumer."""
    product_id, fids = await _seed_confirmed_product(db_session)

    # Two identical specs share both video_clip & tts; one distinct aspect_ratio does not share.
    variants = [
        {"label": "v1", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v2", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "9:16"},
        {"label": "v3", "hook": "H1", "selected_fact_ids": fids[:1], "style": "clean", "aspect_ratio": "16:9"},
    ]
    est = await estimate_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        target_duration_seconds=15,
        variants=variants,
    )
    assert est["variant_count"] == 3
    assert est["price_card_version"] == DEFAULT_B8_SELL_PRICE_CARD_VERSION
    assert est["shared_savings_credits"] > 0
    assert est["estimated_credits"] < est["gross_credits_without_sharing"]

    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="Travel Mug Launch",
        target_duration_seconds=15,
        variants=variants,
        auto_start=False,
    )
    batch_id = UUID(detail["id"])
    assert detail["variant_count"] == 3
    shared_video = await db_session.scalar(
        select(BatchSharedArtifactRecord).where(
            BatchSharedArtifactRecord.batch_id == batch_id,
            BatchSharedArtifactRecord.artifact_kind == "video_clip",
            BatchSharedArtifactRecord.shared_across_count == 2,
        )
    )
    assert shared_video is not None
    v1_pid = shared_video.owner_project_id
    assert len(shared_video.consumer_project_ids) == 1
    v2_pid = UUID(shared_video.consumer_project_ids[0])
    assert v1_pid != v2_pid

    # Before success: cancelling Owner v1 hands off ownership to Consumer v2!
    handoffs = await handoff_or_cancel_owned_shared_artifacts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=v1_pid
    )
    assert any(aid == shared_video.id and new_owner == v2_pid for aid, new_owner in handoffs)
    await db_session.refresh(shared_video)
    assert shared_video.owner_project_id == v2_pid
    assert shared_video.status == "pending"

    # Now v2 completes the shared artifact -> settled!
    await complete_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=shared_video.id,
        storage_path="tenants/shared/clip.mp4",
        sha256="b" * 64,
        duration_seconds=15.0,
        credits_charged=375,
    )
    # After success: cancelling Owner v2 MUST NOT revoke/handoff the succeeded video_clip artifact!
    post_handoffs = await handoff_or_cancel_owned_shared_artifacts(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, cancelled_project_id=v2_pid
    )
    assert shared_video.id not in {aid for aid, _ in post_handoffs}
    await db_session.refresh(shared_video)
    assert shared_video.status == "succeeded"

    # Consumer reuse succeeds at 0 credits.
    reuse_dec = await acquire_or_reuse_shared_artifact(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        shared_artifact_id=shared_video.id,
        project_id=v1_pid,
        shot_id=uuid4(),
        shot_version_id=uuid4(),
    )
    assert reuse_dec.reused is True
    assert reuse_dec.should_generate is False

    # Owner waiver blocks Consumer delivery!
    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    res_id = uuid4()
    await ledger.reserve_sell(
        reservation_id=res_id,
        idempotency_key=f"owner-waive:{v2_pid}",
        scope_type="video_project",
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        project_id=v2_pid,
        aspect_ratio="9:16",
    )
    await ledger.settle(
        reservation_id=res_id, actual_units={"exports": 1}, outcome="succeeded"
    )
    # Record Owner v2's assembled artifact sha256 so the waiver targets its current output.
    from sqlalchemy import update as sa_update

    v2_rec = await db_session.scalar(
        select(VideoProjectRecord).where(VideoProjectRecord.id == v2_pid)
    )
    assert v2_rec is not None
    v2_steps = [dict(st) for st in v2_rec.steps]
    for st in v2_steps:
        if st.get("key") == "assemble_final":
            st["status"] = "completed"
            st["output"] = {"step": "assemble_final", "data": {"sha256": "c" * 64}}
    await db_session.execute(
        sa_update(VideoProjectRecord)
        .where(VideoProjectRecord.id == v2_pid)
        .values(steps=v2_steps)
    )
    await db_session.flush()

    await ledger.waive_single_reservation(
        res_id,
        reason_code="WAIVER_TECH_REVIEW_FAILED",
        metadata={"assembled_sha256": "c" * 64},
    )
    # Restore v1 as consumer in shared_artifact to test owner->consumer waiver propagation.
    shared_video.consumer_project_ids = [str(v1_pid)]
    await db_session.flush()
    assert await ledger.is_project_artifact_blocked(v2_pid) is True
    assert await ledger.is_project_artifact_blocked(v1_pid) is True


async def test_batch_pause_resume_and_cancel(db_session: AsyncSession) -> None:
    """Mid-run pause due to insufficient credits -> resume -> cancel lifecycle."""
    product_id, fids = await _seed_confirmed_product(db_session)
    specs = expand_variant_specs(
        hooks=["H1", "H2"],
        fact_subsets=[fids[:1]],
        styles=["minimal"],
        aspect_ratios=["9:16"],
    )
    assert len(specs) == 2

    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="Matrix Batch",
        target_duration_seconds=15,
        hooks=["H1", "H2"],
        fact_subsets=[fids[:1]],
        styles=["minimal"],
        aspect_ratios=["9:16"],
        auto_start=True,
    )
    batch_id = UUID(detail["id"])
    assert detail["status"] == "running"

    with pytest.raises(VideoBatchError) as exc:
        await resume_batch(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id)
    assert exc.value.code == "BATCH_NOT_PAUSED"

    await pause_batch_insufficient_credits(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    resumed = await resume_batch(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    assert resumed["status"] == "running"
    assert resumed["pause_reason"] is None

    cancelled = await cancel_batch(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, batch_id=batch_id
    )
    assert cancelled["status"] == "cancelled"


async def test_batch_sse_single_lease_and_format_frame(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch SSE enforces max 1 concurrent lease per batch and formats monotonic frames."""
    from datetime import UTC, datetime

    from app.adapters.db.web_session_models import WebSessionRecord
    from app.application.studio_limits import (
        RateLimitExceededError,
        acquire_sse_connection_lease,
        release_sse_connection_lease,
    )
    from app.application.studio_sse import format_batch_sse_frame
    from tests.integration.api.test_studio_b3_contracts import _login_web_client

    _app, _provider, _raw_sid, _csrf = await _login_web_client(db_session, monkeypatch)
    ws = await db_session.scalar(
        select(WebSessionRecord)
        .where(WebSessionRecord.current_tenant_id == SYNTHETIC_TEST_TENANT_ID)
        .order_by(WebSessionRecord.created_at.desc())
        .limit(1)
    )
    assert ws is not None
    sid = ws.id
    now = datetime.now(UTC)

    product_id, fids = await _seed_confirmed_product(db_session)
    detail = await create_batch(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        product_id=product_id,
        title="SSE Lease Batch",
        target_duration_seconds=15,
        variants=[
            {
                "label": "v1",
                "hook": "H1",
                "selected_fact_ids": fids[:1],
                "style": "clean",
                "aspect_ratio": "9:16",
            }
        ],
        auto_start=False,
    )
    batch_id = UUID(detail["id"])

    lease1 = await acquire_sse_connection_lease(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        batch_id=batch_id,
        session_id=sid,
        client_ip_hash="a" * 64,
        max_concurrent=5,
        ttl_seconds=30.0,
    )
    with pytest.raises(RateLimitExceededError):
        await acquire_sse_connection_lease(
            db_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            batch_id=batch_id,
            session_id=sid,
            client_ip_hash="a" * 64,
            max_concurrent=5,
            ttl_seconds=30.0,
        )
    await release_sse_connection_lease(
        db_session, lease_id=lease1, tenant_id=SYNTHETIC_TEST_TENANT_ID
    )
    frame = format_batch_sse_frame(
        sequence=1,
        event_type="batch.created",
        batch_id=batch_id,
        occurred_at=now,
        payload={"batch_id": str(batch_id), "status": "pending"},
    )
    assert "id: 1\n" in frame
    assert "event: batch.created\n" in frame
    assert str(batch_id) in frame

