"""Integration tests for B9 avatar_talking_head & product_holding_live shot billing & execution."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.providers.fake_avatar import FakeAvatarProvider
from app.application.talent_rights import (
    review_or_revoke_talent_asset,
    upsert_platform_talent_asset,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.application.video_shots import compute_shot_version_input_digest
from app.domain.video.budget import BudgetLimits
from app.domain.video.delivery_envelope import UNKNOWN_PRODUCT_HOLDING_STUB, build_known_unknowns
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot, VideoShotVersion


def _db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert url, "TEST_DATABASE_URL is required"
    return url


async def _seed_tenant_and_project(
    factory: async_sessionmaker, *, shot_kind: ShotKind, avatar_id: UUID
) -> tuple[UUID, UUID, UUID, UUID]:
    tid = uuid4()
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        await s.execute(
            text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', 'B9 Av E2E', 'active')"),
            {"id": tid},
        )
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts "
                "(tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:id, 10000, :now) ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 10000"
            ),
            {"id": tid, "now": now},
        )
    with tenant_scope(tid):
        async with factory() as s, s.begin():
            proj = VideoProject.create(
                scene=SceneKey.S1_PRODUCT_DIRECT,
                title="Avatar Test",
                brief={
                    "product_name": "Hydra Cream",
                    "selling_points": ["Gentle comfort"],
                    "usage_scene": "Daily skincare",
                    "tone": "Warm",
                    "language": "zh-CN",
                    "target_region": "CN",
                    "aspect_ratio": "9:16",
                },
                now=now,
                target_duration_seconds=15,
                sell_price_card_version="sell-provisional-v3",
            )
            await VideoProjectRepository(s, tenant_id=tid).add(proj)
            shot = VideoShot(
                id=uuid4(),
                project_id=proj.id,
                position=1,
                visual_prompt="Avatar host presents bottle",
                voiceover_text="温和舒适",
                caption_text="温和舒适",
                duration_seconds=5,
                transition_type=TransitionType.NONE,
                transition_duration_seconds=0.0,
                bound_fact_ids=(),
                status=ShotStatus.PENDING,
                current_version_id=None,
                current_version_number=0,
                invalidated_downstream=False,
                created_at=now,
                updated_at=now,
                shot_kind=shot_kind,
                avatar_asset_id=avatar_id,
                avatar_owner_scope="platform",
                locale="zh-CN",
                target_region="CN",
            )
            await VideoShotRepository(s, tenant_id=tid).add_shot(shot)
            digest = compute_shot_version_input_digest(
                shot_id=shot.id,
                version=1,
                visual_prompt=shot.visual_prompt,
                voiceover_text=shot.voiceover_text,
                caption_text=shot.caption_text,
                duration_seconds=5,
                bound_fact_ids=(),
                model="fake-avatar-v1",
                resolution="720p",
                aspect_ratio="9:16",
                seed=None,
                shot_kind=shot_kind,
                avatar_asset_id=avatar_id,
                avatar_owner_scope="platform",
                locale="zh-CN",
                target_region="CN",
            )
            ver = VideoShotVersion(
                id=uuid4(),
                shot_id=shot.id,
                project_id=proj.id,
                version_number=1,
                status=ShotStatus.PENDING,
                prompt_snapshot=shot.visual_prompt,
                voiceover_snapshot=shot.voiceover_text,
                caption_snapshot=shot.caption_text,
                duration_seconds=5,
                requested_provider_duration_seconds=None,
                bound_fact_ids_snapshot=(),
                model="fake-avatar-v1",
                resolution="720p",
                aspect_ratio="9:16",
                seed=None,
                consistency_mode="text_only",
                degraded_fields=(),
                input_digest=digest,
                idempotency_key=f"b9-av-{uuid4().hex}",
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
                shot_kind=shot_kind,
                avatar_asset_id=avatar_id,
                avatar_owner_scope="platform",
                locale="zh-CN",
                target_region="CN",
            )
            await VideoShotRepository(s, tenant_id=tid).create_shot_version(ver)
            await VideoShotRepository(s, tenant_id=tid).update_shot(
                proj.id, shot.id, values={"current_version_id": ver.id, "current_version_number": 1}
            )
    return tid, proj.id, shot.id, ver.id


async def test_avatar_shot_charges_v3_never_included_and_revoked_worker_blocks(tmp_path: Path) -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-e2e-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="fake-host-01",
                display_label="Host 01",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head", "product_holding_live"],
                allowed_regions=["CN", "US"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
        tid, pid, _sid, vid = await _seed_tenant_and_project(
            factory, shot_kind=ShotKind.AVATAR_TALKING_HEAD, avatar_id=av.id
        )
        fake_avatar = FakeAvatarProvider()
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=object(),  # type: ignore[arg-type]
                intake=object(),  # type: ignore[arg-type]
                probe=object(),  # type: ignore[arg-type]
                assembler=object(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                tenant_id=tid,
                avatar_provider=fake_avatar,
            )
            async with factory() as s:
                proj = await VideoProjectRepository(s, tenant_id=tid).get(pid)
                ver = await VideoShotRepository(s, tenant_id=tid).get_shot_version(vid)
                shot = await VideoShotRepository(s, tenant_id=tid).get_shot(pid, ver.shot_id)  # type: ignore[union-attr]
            assert proj and ver and shot
            res = await executor._execute_avatar_shot(
                project=proj,
                shot=shot,
                version=ver,
                resolution="720p",
                aspect_ratio="9:16",
                limits=BudgetLimits(max_credits=10000),
                shot_dir=tmp_path / "shot-1",
                tenant_id=tid,
            )
            assert res["credits_settled"] == 200  # 5s * 40 cr/s (standard v3)
            assert len(fake_avatar.submit_calls) == 1
            async with factory() as s:
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.project_id == pid,
                                PointsLedgerEntryRecord.operation == "avatar_video",
                            )
                        )
                    ).all()
                )
                assert len(entries) == 2  # reserve + settle
                for e in entries:
                    assert e.credits == 200
                    spec = (e.entry_metadata or {}).get("spec_key", "")
                    assert ":included" not in spec

            # Single-shot regenerate creates 1 new version & 1 new reserve+settle group (+2 rows).
            now_v2 = datetime.now(UTC)
            digest_v2 = compute_shot_version_input_digest(
                shot_id=shot.id,
                version=2,
                visual_prompt=shot.visual_prompt,
                voiceover_text=shot.voiceover_text,
                caption_text=shot.caption_text,
                duration_seconds=5,
                bound_fact_ids=(),
                model="fake-avatar-v1",
                resolution="720p",
                aspect_ratio="9:16",
                seed=None,
                shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                avatar_asset_id=av.id,
                avatar_owner_scope="platform",
                locale="zh-CN",
                target_region="CN",
            )
            ver_v2 = VideoShotVersion(
                id=uuid4(),
                shot_id=shot.id,
                project_id=pid,
                version_number=2,
                status=ShotStatus.PENDING,
                prompt_snapshot=shot.visual_prompt,
                voiceover_snapshot=shot.voiceover_text,
                caption_snapshot=shot.caption_text,
                duration_seconds=5,
                requested_provider_duration_seconds=None,
                bound_fact_ids_snapshot=(),
                model="fake-avatar-v1",
                resolution="720p",
                aspect_ratio="9:16",
                seed=None,
                consistency_mode="text_only",
                degraded_fields=(),
                input_digest=digest_v2,
                idempotency_key=f"b9-av-v2-{uuid4().hex}",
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
                regenerate_reason="Re-shoot",
                created_at=now_v2,
                updated_at=now_v2,
                shot_kind=ShotKind.AVATAR_TALKING_HEAD,
                avatar_asset_id=av.id,
                avatar_owner_scope="platform",
                locale="zh-CN",
                target_region="CN",
            )
            async with factory() as s, s.begin():
                s_repo = VideoShotRepository(s, tenant_id=tid)
                await s_repo.update_shot_version(
                    vid,
                    values={"status": ShotStatus.SUCCEEDED.value, "finished_at": now_v2},
                )
                await s_repo.create_shot_version(ver_v2)
            res_v2 = await executor._execute_avatar_shot(
                project=proj,
                shot=shot,
                version=ver_v2,
                resolution="720p",
                aspect_ratio="9:16",
                limits=BudgetLimits(max_credits=10000),
                shot_dir=tmp_path / "shot-1-v2",
                tenant_id=tid,
            )
            assert res_v2["credits_settled"] == 200
            async with factory() as s:
                entries_after = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.project_id == pid,
                                PointsLedgerEntryRecord.operation == "avatar_video",
                            )
                        )
                    ).all()
                )
                assert len(entries_after) == 4  # 2 versions x (reserve + settle)

            # Revoke license -> worker re-check blocks before reserve/submit with 0 extra charges.
            async with factory() as s, s.begin():
                await review_or_revoke_talent_asset(
                    s, owner_scope="platform", asset_id=av.id, rights_status="revoked", actor_id="ops"
                )
            import pytest

            from app.application.video_project_executor import StepBlocked

            with pytest.raises(StepBlocked) as exc_info:
                await executor._execute_avatar_shot(
                    project=proj,
                    shot=shot,
                    version=ver,
                    resolution="720p",
                    aspect_ratio="9:16",
                    limits=BudgetLimits(max_credits=10000),
                    shot_dir=tmp_path / "shot-2",
                    tenant_id=tid,
                )
            assert exc_info.value.code == "TALENT_LICENSE_NOT_AUTHORIZED"
            assert len(fake_avatar.submit_calls) == 2  # NO new provider call after revoke

        # product_holding_live sets UNKNOWN_PRODUCT_HOLDING_STUB only when present.
        unknowns = build_known_unknowns(
            provider_names=["fake-avatar"],
            has_human_review=False,
            has_user_asserted_or_unverified_claims=False,
            has_product_holding_stub=True,
        )
        assert UNKNOWN_PRODUCT_HOLDING_STUB in unknowns
    finally:
        await engine.dispose()


class _AlwaysCancelledCheck:
    async def is_cancelled(self, project_id: object, *, shot_id: object | None = None) -> bool:
        return True


async def test_avatar_shot_cancelled_after_reserve_rejects_and_releases_without_provider_call(
    tmp_path: Path,
) -> None:
    """R1-2(1): cancelling avatar shot after reserve MUST reject attempt, release credits, 0 provider calls."""
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-cncl-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="fake-host-01",
                display_label="Host Cancel",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN", "US"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
        tid, pid, _sid, vid = await _seed_tenant_and_project(
            factory, shot_kind=ShotKind.AVATAR_TALKING_HEAD, avatar_id=av.id
        )
        fake_avatar = FakeAvatarProvider()
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=object(),  # type: ignore[arg-type]
                intake=object(),  # type: ignore[arg-type]
                probe=object(),  # type: ignore[arg-type]
                assembler=object(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                tenant_id=tid,
                avatar_provider=fake_avatar,
                cancellation_check=_AlwaysCancelledCheck(),  # type: ignore[arg-type]
            )
            async with factory() as s:
                proj = await VideoProjectRepository(s, tenant_id=tid).get(pid)
                ver = await VideoShotRepository(s, tenant_id=tid).get_shot_version(vid)
                shot = await VideoShotRepository(s, tenant_id=tid).get_shot(pid, ver.shot_id)  # type: ignore[union-attr]
            assert proj and ver and shot
            res = await executor._execute_avatar_shot(
                project=proj,
                shot=shot,
                version=ver,
                resolution="720p",
                aspect_ratio="9:16",
                limits=BudgetLimits(max_credits=10000),
                shot_dir=tmp_path / "shot-cancel",
                tenant_id=tid,
            )
            assert res == {"cancelled": True}
            assert len(fake_avatar.submit_calls) == 0
            async with factory() as s:
                attempts = list(
                    (
                        await s.scalars(
                            select(VideoProjectSubmitAttemptRecord).where(
                                VideoProjectSubmitAttemptRecord.project_id == pid,
                                VideoProjectSubmitAttemptRecord.operation == "avatar_video",
                            )
                        )
                    ).all()
                )
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.project_id == pid,
                                PointsLedgerEntryRecord.operation == "avatar_video",
                            )
                        )
                    ).all()
                )
            assert len(attempts) == 1
            assert attempts[0].status == "rejected_not_charged"
            assert attempts[0].error_code == "PROJECT_CANCELLED"
            by_type = {e.entry_type: e for e in entries}
            assert set(by_type) == {"reserve", "release"}
            assert by_type["release"].outcome == "rejected_not_accepted"
            assert by_type["release"].reason_code == "PROJECT_CANCELLED"
    finally:
        await engine.dispose()


async def test_lip_sync_cancelled_after_reserve_rejects_and_releases_without_provider_call(
    tmp_path: Path,
) -> None:
    """R1-2(2): cancelling lip-sync after reserve MUST reject attempt, release credits, 0 provider calls."""
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s, s.begin():
            av = await upsert_platform_talent_asset(
                s,
                asset_code=f"av-ls-cncl-{uuid4().hex[:6]}",
                subject_type="avatar_likeness",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="fake-host-02",
                display_label="Host LS Cancel",
                supported_locales=["zh-CN", "en-US"],
                allowed_shot_kinds=["avatar_talking_head"],
                allowed_regions=["CN", "US"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )
        tid, pid, _sid, vid = await _seed_tenant_and_project(
            factory, shot_kind=ShotKind.AVATAR_TALKING_HEAD, avatar_id=av.id
        )
        fake_avatar = FakeAvatarProvider()
        with tenant_scope(tid):
            executor = VideoShotExecutor(
                session_factory=factory,
                video_provider=object(),  # type: ignore[arg-type]
                intake=object(),  # type: ignore[arg-type]
                probe=object(),  # type: ignore[arg-type]
                assembler=object(),  # type: ignore[arg-type]
                journal=DbVideoProjectStepJournal(factory, tenant_id=tid),
                output_root=tmp_path,
                tenant_id=tid,
                avatar_provider=fake_avatar,
                cancellation_check=_AlwaysCancelledCheck(),  # type: ignore[arg-type]
            )
            async with factory() as s:
                proj = await VideoProjectRepository(s, tenant_id=tid).get(pid)
                ver = await VideoShotRepository(s, tenant_id=tid).get_shot_version(vid)
            assert proj and ver
            res = await executor._execute_shot_lip_sync(
                project=proj,
                version=ver,
                clip_storage_path="clip.mp4",
                clip_sha256="a" * 64,
                audio_storage_path="tts.mp3",
                audio_sha256="b" * 64,
                limits=BudgetLimits(max_credits=10000),
                shot_dir=tmp_path / "shot-ls-cancel",
                tenant_id=tid,
            )
            assert res == {"cancelled": True}
            assert len(fake_avatar.lipsync_calls) == 0
            async with factory() as s:
                attempts = list(
                    (
                        await s.scalars(
                            select(VideoProjectSubmitAttemptRecord).where(
                                VideoProjectSubmitAttemptRecord.project_id == pid,
                                VideoProjectSubmitAttemptRecord.operation == "lip_sync",
                            )
                        )
                    ).all()
                )
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.project_id == pid,
                                PointsLedgerEntryRecord.operation == "lip_sync",
                            )
                        )
                    ).all()
                )
            assert len(attempts) == 1
            assert attempts[0].status == "rejected_not_charged"
            assert attempts[0].error_code == "PROJECT_CANCELLED"
            by_type = {e.entry_type: e for e in entries}
            assert set(by_type) == {"reserve", "release"}
            assert by_type["release"].outcome == "rejected_not_accepted"
            assert by_type["release"].reason_code == "PROJECT_CANCELLED"
    finally:
        await engine.dispose()
