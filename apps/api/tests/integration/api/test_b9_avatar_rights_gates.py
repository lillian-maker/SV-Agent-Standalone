"""Integration tests for B9 dual-path (Web + MCP) rights gates, audit persistence, cross-tenant isolation, worker revocation re-check, and reconciler expiry scan."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.avatar_dubbing_models import (
    TalentLicenseAuditEventRecord,
    TenantLicensedTalentAssetRecord,
)
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.mcp.auth import McpPrincipal
from app.adapters.mcp.service import McpService
from app.application.talent_rights import (
    TalentRightsService,
    reconcile_expiring_talent_assets,
    upsert_platform_talent_asset,
    upsert_tenant_talent_asset,
)
from app.domain.video.avatar_rights import TalentLicenseError
from app.settings import Settings


def _db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert url, "TEST_DATABASE_URL is required"
    return url


async def _ensure_tenant(factory: async_sessionmaker, tenant_id: UUID, name: str) -> None:
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :name, 'active') ON CONFLICT (id) DO NOTHING"
            ),
            {"id": tenant_id, "name": name},
        )


async def test_web_and_mcp_reject_invalid_talent_with_one_audit_and_zero_side_effects(
    tmp_path: Path,
) -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    await _ensure_tenant(factory, tid, "B9 Rights A")
    try:
        now = datetime.now(UTC)
        async with factory() as s, s.begin():
            pending_av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-pend-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="ref-pend",
                display_label="Pending Host",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN", "US"],
                rights_status="authorized",
                review_status="pending",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
            expired_av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-exp-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="ref-exp",
                display_label="Expired Host",
                supported_locales=["zh-CN"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN"],
                rights_status="authorized",
                rights_expires_at=now - timedelta(hours=1),
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
            cn_only_av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-cn-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="ref-cn",
                display_label="CN Only Host",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
            voice_only = await upsert_platform_talent_asset(
                s,
                asset_code=f"vo-only-{uuid4().hex[:6]}",
                subject_type="voice",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="ref-vo",
                display_label="Voice Only",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN", "US"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )

        cases = [
            (uuid4(), "CN", "zh-CN", "TALENT_LICENSE_NOT_FOUND"),
            (pending_av.id, "CN", "zh-CN", "TALENT_LICENSE_NOT_AUTHORIZED"),
            (expired_av.id, "CN", "zh-CN", "TALENT_LICENSE_EXPIRED"),
            (cn_only_av.id, "US", "en-US", "TALENT_LICENSE_REGION_RESTRICTED"),
            (voice_only.id, "CN", "zh-CN", "TALENT_LICENSE_SUBJECT_MISMATCH"),
        ]

        # 1. Direct/Web TalentRightsService checks
        for asset_id, region, locale, expected_code in cases:
            with tenant_scope(tid):
                async with factory() as s:
                    before_audits = await s.scalar(
                        select(func.count(TalentLicenseAuditEventRecord.id)).where(
                            TalentLicenseAuditEventRecord.tenant_id == tid,
                            TalentLicenseAuditEventRecord.outcome == "blocked",
                        )
                    )
                with pytest.raises(TalentLicenseError) as exc_info:
                    async with factory() as s, s.begin():
                        await TalentRightsService(
                            s, tenant_id=tid, audit_session_factory=factory
                        ).assert_authorized(
                            asset_id=asset_id,
                            owner_scope="platform",
                            expected_subject_type="avatar_likeness",
                            target_region=region,
                            locale=locale,
                            shot_kind="avatar_talking_head",
                            actor_id="seller-a",
                            actor_channel="studio",
                        )
                assert exc_info.value.code == expected_code
                async with factory() as s:
                    after_audits = await s.scalar(
                        select(func.count(TalentLicenseAuditEventRecord.id)).where(
                            TalentLicenseAuditEventRecord.tenant_id == tid,
                            TalentLicenseAuditEventRecord.outcome == "blocked",
                        )
                    )
                    assert int(after_audits or 0) == int(before_audits or 0) + 1

        # 2. MCP sage_quote path checks (zero quotes, zero holds, zero outbox, 1 audit per block)
        cfg = Settings(
            _env_file=None,  # type: ignore[call-arg]
            studio_feature_avatar_dubbing=True,
            video_project_output_dir=str(tmp_path),
        )
        mcp_svc = McpService(cfg)
        principal = McpPrincipal(
            actor_id="agent-b9",
            tenant_id=tid,
            scopes=frozenset({"store.mcp"}),
            read_only_cap=False,
            single_run_cap=10000,
            key_id="k-b9",
        )
        with tenant_scope(tid):
            for asset_id, region, locale, expected_code in cases:
                async with factory() as s:
                    before_mcp = await s.scalar(
                        select(func.count(TalentLicenseAuditEventRecord.id)).where(
                            TalentLicenseAuditEventRecord.tenant_id == tid,
                            TalentLicenseAuditEventRecord.actor_channel == "mcp",
                        )
                    )
                    before_outbox = await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id)))
                    before_attempts = await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id)))
                async with factory() as s, s.begin():
                    outcome = await mcp_svc._check_b9_mcp_gates(
                        1,
                        workflow="avatar-product-direct",
                        inputs={
                            "product_id": str(uuid4()),
                            "product_name": "Cream",
                            "selling_points": ["Gentle"],
                            "avatar_asset_id": str(asset_id),
                            "target_region": region,
                            "locale": locale,
                        },
                        principal=principal,
                        session=s,
                        action="quote",
                    )
                    assert outcome is not None
                    assert outcome.error_code == expected_code
                async with factory() as s:
                    after_mcp = await s.scalar(
                        select(func.count(TalentLicenseAuditEventRecord.id)).where(
                            TalentLicenseAuditEventRecord.tenant_id == tid,
                            TalentLicenseAuditEventRecord.actor_channel == "mcp",
                        )
                    )
                    assert int(after_mcp or 0) == int(before_mcp or 0) + 1
                    assert int(await s.scalar(select(func.count(PointsLedgerEntryRecord.id)).where(PointsLedgerEntryRecord.tenant_id == tid)) or 0) == 0
                    assert int(await s.scalar(select(func.count(VideoProjectOutboxEventRecord.id))) or 0) == int(before_outbox or 0)
                    assert int(await s.scalar(select(func.count(VideoProjectSubmitAttemptRecord.id))) or 0) == int(before_attempts or 0)
    finally:
        await engine.dispose()


async def test_cross_tenant_isolation_and_reconciler_expiry_scan_without_tenant_context() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid_a = uuid4()
    tid_b = uuid4()
    await _ensure_tenant(factory, tid_a, "B9 Tenant A")
    await _ensure_tenant(factory, tid_b, "B9 Tenant B")
    try:
        past = datetime.now(UTC) - timedelta(minutes=5)
        with tenant_scope(tid_a):
            async with factory() as s, s.begin():
                t_asset = await upsert_tenant_talent_asset(
                    s,
                    tenant_id=tid_a,
                    asset_code=f"ten-av-{uuid4().hex[:6]}",
                    subject_type="avatar_likeness",
                    provider_catalog_ref="ten-ref",
                    display_label="Tenant A Host",
                    supported_locales=["zh-CN"],
                    allowed_shot_kinds=["avatar_talking_head"],
                    allowed_regions=["CN"],
                    rights_status="authorized",
                    rights_expires_at=past,
                    review_status="approved",
                    actor_age_verified_adult=True,
                    actor_id="ops",
                )

        # Tenant B cannot read Tenant A's asset.
        with tenant_scope(tid_b):
            async with factory() as s:
                cross = await TalentRightsService(s, tenant_id=tid_b).get_asset(
                    t_asset.id, owner_scope="tenant"
                )
                assert cross is None

        # Append-only trigger rejects UPDATE/DELETE on talent_license_audit_events.
        with pytest.raises(DBAPIError):
            async with factory() as s, s.begin():
                await s.execute(
                    text("DELETE FROM talent_license_audit_events WHERE asset_id = :aid"),
                    {"aid": t_asset.id},
                )

        # Reconciler scans WITHOUT active tenant_scope and marks expired asset.
        expired_count = await reconcile_expiring_talent_assets(factory)
        assert expired_count >= 1
        with tenant_scope(tid_a):
            async with factory() as s:
                rec = await s.get(TenantLicensedTalentAssetRecord, t_asset.id)
                assert rec is not None and rec.rights_status == "expired"
                auto_exp = await s.scalar(
                    select(func.count(TalentLicenseAuditEventRecord.id)).where(
                        TalentLicenseAuditEventRecord.asset_id == t_asset.id,
                        TalentLicenseAuditEventRecord.action == "talent_auto_expired",
                    )
                )
                assert int(auto_exp or 0) == 1
    finally:
        await engine.dispose()


async def test_dubbing_tts_never_falls_back_to_default_mps_voice_id(tmp_path: Path) -> None:
    from app.application.video_project_executor import StepBlocked
    from app.application.video_project_journal import DbVideoProjectStepJournal
    from app.application.video_shot_executor import VideoShotExecutor
    from app.domain.video.budget import BudgetLimits
    from app.domain.video.projects import VideoProject
    from app.domain.video.scenes import SceneKey
    from app.domain.video.shots import ShotKind, ShotStatus, VideoShotVersion

    tid = uuid4()
    now = datetime.now(UTC)
    proj = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="No Fallback",
        brief={
            "product_name": "Cream",
            "selling_points": ["Gentle"],
            "usage_scene": "Daily",
            "tone": "Warm",
            "language": "en-US",
            "source_locale": "zh-CN",
            "derivation_kind": "multilingual_dub",
            "target_region": "US",
        },
        now=now,
    )
    ver = VideoShotVersion(
        id=uuid4(),
        shot_id=uuid4(),
        project_id=proj.id,
        version_number=1,
        status=ShotStatus.PENDING,
        prompt_snapshot="Bottle",
        voiceover_snapshot="Gentle comfort",
        caption_snapshot="Gentle comfort",
        duration_seconds=5,
        requested_provider_duration_seconds=None,
        bound_fact_ids_snapshot=(),
        model=None,
        resolution="720p",
        aspect_ratio="9:16",
        seed=None,
        consistency_mode="text_only",
        degraded_fields=(),
        input_digest="a" * 64,
        idempotency_key="no-fb-1",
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
        shot_kind=ShotKind.STANDARD_GEN,
        voice_asset_id=None,
        locale="en-US",
        target_region="US",
    )
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        executor = VideoShotExecutor(
            session_factory=factory,
            video_provider=object(),  # type: ignore[arg-type]
            default_voice_id="voice-warm-zh-1",
            intake=object(),  # type: ignore[arg-type]
            probe=object(),  # type: ignore[arg-type]
            assembler=object(),  # type: ignore[arg-type]
            journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
            output_root=tmp_path,
            tenant_id=tid,
            dubbing_tts_provider=object(),  # type: ignore[arg-type]
        )
        with pytest.raises(StepBlocked) as exc_info:
            await executor._execute_shot_tts(
                project=proj,
                version=ver,
                limits=BudgetLimits(max_credits=1000),
                shot_dir=tmp_path / "shot",
                tenant_id=tid,
            )
        assert exc_info.value.code == "TALENT_LICENSE_NOT_FOUND"
    finally:
        await engine.dispose()
