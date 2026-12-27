"""Integration tests for B4 first-round rework (PR #9 review items 1-5).

Covers:
- Item 2: Per-round daily waiver cap (same-project repeat bypass closed + UTC day reset).
- Item 3: Artifact sha256 & shot_version_id scoped delivery gate + rework reinstatement
          (unchanged re-assemble stays blocked; full regen allowed; partial reuse reinstates
          and deducts balance; insufficient balance blocks reuse).
- Item 4: Unified gate across /artifact, /review/bundle, /review/sagepack,
          /delivery-envelope, /delivery-bundle, desktop aliases, and /media-assets/{id}/file.
- Item 5: Manual operator resolution for frozen_daily_cap (service + reconciler CLI).
- Item 1: B5 context_pointers immutability trigger coexists with sell_price_card_version.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.media_asset_models import AssetRenditionRecord, MediaAssetRecord
from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectAssetRecord,
    VideoProjectRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import (
    VideoProjectShotRecord,
    VideoProjectShotVersionRecord,
)
from app.api.auth import WEB_SESSION_COOKIE_NAME
from app.api.problems import ApiProblem
from app.api.routes.delivery import download_delivery_bundle, get_delivery_envelope
from app.api.routes.media_assets import download_media_asset_file
from app.api.routes.sagepack import download_project_review_sagepack
from app.api.routes.video_projects import (
    download_project_artifact,
    download_project_review_bundle,
)
from app.application.media_assets import MediaAssetService
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    FrozenWaiverConflictError,
    PointsLedgerService,
)
from app.application.points_reconciliation import PointsLedgerReconciliationService
from app.domain.tenancy import AccountContext
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import GateKey, SceneKey, StepKey
from app.ports.points_ledger import InsufficientCreditsError
from app.settings import settings
from app.worker.reconciler import resolve_frozen_waiver_cli


def _brief() -> dict[str, object]:
    return {
        "product_name": "Demo",
        "selling_points": ["fast"],
        "duration_seconds": 15,
        "usage_scene": "daily",
        "tone": "warm",
        "aspect_ratio": "9:16",
    }


async def _seed_tenant(session: AsyncSession, tid: UUID, credit_limit: int) -> None:
    await session.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status) "
            "VALUES (:id, 'personal', :name, 'active') ON CONFLICT DO NOTHING"
        ),
        {"id": tid, "name": f"rework-{str(tid)[:8]}"},
    )
    await session.flush()
    await PointsLedgerRepository(session, tenant_id=tid).set_tenant_synthetic_credit_limit(
        credit_limit
    )


async def _seed_project(
    session: AsyncSession,
    tid: UUID,
    *,
    assembled_sha256: str | None = None,
    shot_version_ids: list[UUID] | None = None,
    finished_at: datetime | None = None,
    context_pointers: dict[str, object] | None = None,
) -> VideoProject:
    base = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title=f"Rework {uuid4().hex[:6]}",
        brief=_brief(),
        fact_binding_mode=FactBindingMode.EXEMPT,
        context_pointers=context_pointers or {"tenant_id": str(tid), "case_id": "case-b5-b4"},
        sell_price_card_version="sell-provisional-v1",
    )
    if assembled_sha256 is not None:
        output_data: dict[str, object] = {
            "sha256": assembled_sha256,
            "storage_path": f"tenants/{tid}/{base.id}/final.mp4",
        }
        if shot_version_ids is not None:
            output_data["shot_version_ids"] = [str(x) for x in shot_version_ids]
        now = finished_at or datetime.now(UTC)
        base = VideoProject(
            id=base.id,
            scene=base.scene,
            title=base.title,
            brief=base.brief,
            status=VideoProjectStatus.AWAITING_APPROVAL,
            steps=(
                VideoProjectStep(
                    key=StepKey.ASSEMBLE_FINAL,
                    label="合成成片",
                    gate_after=GateKey.FINAL,
                    status=VideoStepStatus.COMPLETED,
                    output={"step": StepKey.ASSEMBLE_FINAL.value, "data": output_data},
                    finished_at=now,
                ),
            ),
            current_step_index=0,
            revision=2,
            created_at=base.created_at,
            updated_at=now,
            context_pointers=base.context_pointers,
            sell_price_card_version="sell-provisional-v1",
        )
    await VideoProjectRepository(session, tenant_id=tid).add(base)
    return base


async def _seed_shot_and_version(
    session: AsyncSession,
    project_id: UUID,
    position: int,
    *,
    clip_sha256: str | None = None,
    version_number: int = 1,
    shot_id: UUID | None = None,
) -> tuple[UUID, UUID]:
    sid = shot_id or uuid4()
    vid = uuid4()
    now = datetime.now(UTC)
    if shot_id is None:
        session.add(
            VideoProjectShotRecord(
                id=sid,
                project_id=project_id,
                position=position,
                visual_prompt=f"shot {position}",
                voiceover_text="demo",
                caption_text="",
                duration_seconds=4,
                status="succeeded",
                current_version_number=version_number,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
    session.add(
        VideoProjectShotVersionRecord(
            id=vid,
            shot_id=sid,
            project_id=project_id,
            version_number=version_number,
            prompt_snapshot=f"shot {position}",
            voiceover_snapshot="demo",
            caption_snapshot="",
            duration_seconds=4,
            input_digest=uuid4().hex + uuid4().hex,
            idempotency_key=f"rw-sv-{vid.hex[:12]}",
            clip_sha256=clip_sha256,
            status="succeeded",
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()
    await session.execute(
        text(
            "UPDATE video_project_shots SET current_version_id = :vid, "
            "current_version_number = :vn WHERE id = :sid"
        ),
        {"vid": vid, "vn": version_number, "sid": sid},
    )
    return sid, vid


async def _settle_shot_reservation(
    session: AsyncSession,
    tid: UUID,
    project_id: UUID,
    *,
    shot_id: UUID | None = None,
    shot_version_id: UUID | None = None,
) -> UUID:
    attempt_id = uuid4()
    if shot_version_id is not None:
        now = datetime.now(UTC)
        session.add(
            VideoProjectSubmitAttemptRecord(
                id=attempt_id,
                project_id=project_id,
                step_key="seedance_clips",
                operation="video",
                input_digest=uuid4().hex + uuid4().hex,
                idempotency_key=f"rw-att-{attempt_id.hex[:12]}",
                provider="fake",
                model="minimax-video-h3",
                status="accepted",
                shot_id=shot_id,
                shot_version_id=shot_version_id,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
    svc = PointsLedgerService(
        session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
    )
    await svc.reserve_sell(
        reservation_id=attempt_id,
        idempotency_key=f"rw-res-{attempt_id.hex[:12]}",
        scope_type="video_project",
        operation="video",
        provider="fake",
        model="minimax-video-h3",
        units={"seconds": 4.0},
        resolution="768P",
        project_id=project_id,
        step_key="seedance_clips",
        attempt_id=attempt_id if shot_version_id is not None else None,
    )
    await svc.settle(reservation_id=attempt_id, actual_units={"seconds": 4.0})
    return attempt_id


# ---------------------------------------------------------------------------
# Item 2: Per-round daily waiver cap (same-project repeat bypass closed)
# ---------------------------------------------------------------------------


async def test_daily_waiver_cap_counts_rounds_on_same_project_and_resets_utc_day(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tid = uuid4()
    day1 = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
    day2 = day1 + timedelta(days=1)

    with tenant_scope(tid):
        await _seed_tenant(db_session, tid, 5000)
        repo = PointsLedgerRepository(db_session, tenant_id=tid)
        svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )

        # Part A: limit = 1 -> same project round 1 waived, round 2 frozen_daily_cap!
        monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 1)
        proj_a = await _seed_project(db_session, tid, assembled_sha256="a" * 64)
        await _settle_shot_reservation(db_session, tid, proj_a.id)
        r1 = await svc.waive_unqualified_project_charges(proj_a.id, now=day1)
        assert r1.waived_count == 1 and r1.frozen_daily_cap_count == 0

        await _settle_shot_reservation(db_session, tid, proj_a.id)
        r2 = await svc.waive_unqualified_project_charges(
            proj_a.id, now=day1 + timedelta(minutes=10)
        )
        assert r2.waived_count == 0 and r2.frozen_daily_cap_count == 1

        # Part B: limit = 3 -> A gets 1 more (total 2 waived rounds), B gets 1 (total 3), 4th freezes!
        monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 3)
        await _settle_shot_reservation(db_session, tid, proj_a.id)
        r3 = await svc.waive_unqualified_project_charges(
            proj_a.id, now=day1 + timedelta(minutes=20)
        )
        assert r3.waived_count == 1 and r3.frozen_daily_cap_count == 0

        proj_b = await _seed_project(db_session, tid, assembled_sha256="b" * 64)
        await _settle_shot_reservation(db_session, tid, proj_b.id)
        r4 = await svc.waive_unqualified_project_charges(
            proj_b.id, now=day1 + timedelta(minutes=30)
        )
        assert r4.waived_count == 1 and r4.frozen_daily_cap_count == 0
        assert await repo.count_waiver_rounds_on_utc_day(day1) == 3

        # 4th round on same UTC day (on project B) MUST freeze.
        await _settle_shot_reservation(db_session, tid, proj_b.id)
        r5 = await svc.waive_unqualified_project_charges(
            proj_b.id, now=day1 + timedelta(minutes=40)
        )
        assert r5.waived_count == 0 and r5.frozen_daily_cap_count == 1

        # Next UTC day resets the quota!
        await _settle_shot_reservation(db_session, tid, proj_b.id)
        r6 = await svc.waive_unqualified_project_charges(proj_b.id, now=day2)
        assert r6.waived_count == 1 and r6.frozen_daily_cap_count == 0
        assert await repo.count_waiver_rounds_on_utc_day(day2) == 1


# ---------------------------------------------------------------------------
# Item 3: Artifact/shot-scoped gate & rework reinstatement
# ---------------------------------------------------------------------------


async def test_rework_delivery_gate_unchanged_blocked_full_regen_allowed_partial_reinstates(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 10)
    tid = uuid4()
    sha_fail = "1" * 64
    sha_rework_full = "2" * 64
    sha_rework_partial = "3" * 64
    sha_rework_same_shots = "4" * 64

    with tenant_scope(tid):
        await _seed_tenant(db_session, tid, 500)
        repo = PointsLedgerRepository(db_session, tenant_id=tid)
        svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )

        # Build project with 2 shots (100 credits each = 200 settled, balance 300)
        proj = await _seed_project(db_session, tid)
        s1_id, sv1_id = await _seed_shot_and_version(db_session, proj.id, 1, clip_sha256="c" * 64)
        s2_id, sv2_id = await _seed_shot_and_version(db_session, proj.id, 2, clip_sha256="d" * 64)
        await _settle_shot_reservation(
            db_session, tid, proj.id, shot_id=s1_id, shot_version_id=sv1_id
        )
        await _settle_shot_reservation(
            db_session, tid, proj.id, shot_id=s2_id, shot_version_id=sv2_id
        )
        # Record assembled output with failed sha & shot versions
        await db_session.execute(
            text(
                "UPDATE video_projects SET steps = CAST(:steps AS jsonb), "
                "status = 'awaiting_approval', updated_at = now() WHERE id = :pid"
            ),
            {
                "pid": proj.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_fail}","shot_version_ids":["{sv1_id}","{sv2_id}"]}}}}}}]'
                ),
            },
        )
        # Fail tech review -> waive both shots (200 refunded -> balance back to 500)
        wres = await svc.waive_unqualified_project_charges(proj.id, assembled_sha256=sha_fail)
        assert wres.waived_count == 2 and wres.waived_credits == 200
        assert (await repo.get_tenant_balance_breakdown(default_limit=0)).available_credits == 500
        with pytest.raises(ArtifactWaivedNotDeliverableError):
            await svc.assert_project_artifact_deliverable(proj.id)

        # Case 1: Re-assemble WITHOUT changing any shot (even with a new sha) -> does NOT reinstate, STILL blocked!
        reinstated_none = await svc.reinstate_waived_shots_for_assembly(
            proj.id, [sv1_id, sv2_id], require_non_waived_change=True
        )
        assert reinstated_none == []
        await db_session.execute(
            text("UPDATE video_projects SET steps = CAST(:steps AS jsonb) WHERE id = :pid"),
            {
                "pid": proj.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_rework_same_shots}","shot_version_ids":["{sv1_id}","{sv2_id}"]}}}}}}]'
                ),
            },
        )
        with pytest.raises(ArtifactWaivedNotDeliverableError):
            await svc.assert_project_artifact_deliverable(proj.id)

        # Case 2: Regenerate BOTH shots (paid) -> ALLOWED, old waivers preserved!
        _, sv1_new = await _seed_shot_and_version(
            db_session, proj.id, 1, version_number=2, shot_id=s1_id, clip_sha256="e" * 64
        )
        _, sv2_new = await _seed_shot_and_version(
            db_session, proj.id, 2, version_number=2, shot_id=s2_id, clip_sha256="f" * 64
        )
        await _settle_shot_reservation(
            db_session, tid, proj.id, shot_id=s1_id, shot_version_id=sv1_new
        )
        await _settle_shot_reservation(
            db_session, tid, proj.id, shot_id=s2_id, shot_version_id=sv2_new
        )
        await db_session.execute(
            text("UPDATE video_projects SET steps = CAST(:steps AS jsonb) WHERE id = :pid"),
            {
                "pid": proj.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_rework_full}","shot_version_ids":["{sv1_new}","{sv2_new}"]}}}}}}]'
                ),
            },
        )
        await svc.assert_project_artifact_deliverable(proj.id)  # MUST PASS!
        assert (await repo.get_tenant_balance_breakdown(default_limit=0)).available_credits == 300

        # Case 3a: Partial reuse [sv1_new, sv2_id] with INSUFFICIENT balance -> 409 INSUFFICIENT_CREDITS!
        await repo.set_tenant_synthetic_credit_limit(250)  # settled=200, avail=50 < 100 needed
        with pytest.raises(InsufficientCreditsError):
            await svc.reinstate_waived_shots_for_assembly(
                proj.id, [sv1_new, sv2_id], require_non_waived_change=True
            )

        # Case 3b: Sufficient balance -> reinstates sv2_id (deducts 100), allows delivery!
        await repo.set_tenant_synthetic_credit_limit(500)  # avail=300
        reinstated = await svc.reinstate_waived_shots_for_assembly(
            proj.id, [sv1_new, sv2_id], require_non_waived_change=True
        )
        assert len(reinstated) == 1
        assert reinstated[0].waiver_status == "reinstated"
        assert reinstated[0].waiver_reason_code == "WAIVER_REINSTATED_ON_REUSE"
        assert (await repo.get_tenant_balance_breakdown(default_limit=0)).available_credits == 200
        await db_session.execute(
            text("UPDATE video_projects SET steps = CAST(:steps AS jsonb) WHERE id = :pid"),
            {
                "pid": proj.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_rework_partial}","shot_version_ids":["{sv1_new}","{sv2_id}"]}}}}}}]'
                ),
            },
        )
        await svc.assert_project_artifact_deliverable(proj.id)  # MUST PASS!


# ---------------------------------------------------------------------------
# Item 4: Unified delivery gate across B5 envelope/bundle + media-assets
# ---------------------------------------------------------------------------


async def test_all_delivery_routes_and_media_asset_file_block_waived_artifacts(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 5)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    tid = uuid4()
    waived_sha = "7" * 64
    ctx = AccountContext(
        tenant_id=tid,
        tenant_kind="personal",
        tenant_name="rw-dl",
        role="owner",
        account_id=None,
        user_id="owner-1",
        auth_source="web_session",
    )

    with tenant_scope(tid):
        await _seed_tenant(db_session, tid, 1000)
        proj = await _seed_project(db_session, tid, assembled_sha256=waived_sha)
        s_id, sv_id = await _seed_shot_and_version(db_session, proj.id, 1, clip_sha256="8" * 64)
        await _settle_shot_reservation(
            db_session, tid, proj.id, shot_id=s_id, shot_version_id=sv_id
        )
        svc = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        await svc.waive_unqualified_project_charges(proj.id, assembled_sha256=waived_sha)

        # Seed a real media_asset file matching the waived final artifact sha256
        rel_key = f"tenants/{tid}/{proj.id}/final.mp4"
        file_path = tmp_path / rel_key
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b"waived-video-bytes")
        asset_id = uuid4()
        now = datetime.now(UTC)
        db_session.add(
            MediaAssetRecord(
                id=asset_id,
                tenant_id=tid,
                source_project_id=proj.id,
                asset_kind="final_video",
                scene_key="product_direct",
                step_key="assemble_final",
                step_revision=1,
                title="Waived Final",
                object_key=rel_key,
                sha256=waived_sha,
                size_bytes=len(b"waived-video-bytes"),
                mime_type="video/mp4",
                storage_status="available",
                review_verdict="passed",
                rights_status="authorized",
                created_at=now,
                updated_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            AssetRenditionRecord(
                id=uuid4(),
                asset_id=asset_id,
                rendition_role="original",
                object_key=rel_key,
                sha256=waived_sha,
                size_bytes=len(b"waived-video-bytes"),
                mime_type="video/mp4",
                storage_status="available",
                created_at=now,
            )
        )
        await db_session.flush()

        for fn_name, coro in [
            ("artifact", download_project_artifact(proj.id, db_session, ctx)),
            ("review_bundle", download_project_review_bundle(proj.id, db_session)),
            ("review_sagepack", download_project_review_sagepack(proj.id, db_session)),
            ("delivery_envelope", get_delivery_envelope(proj.id, db_session, ctx)),
            ("delivery_bundle", download_delivery_bundle(proj.id, db_session, ctx)),
            ("media_asset_file", download_media_asset_file(asset_id, db_session)),
        ]:
            with pytest.raises(ApiProblem) as exc_info:
                await coro
            assert exc_info.value.status == 409, f"{fn_name}: {exc_info.value}"
            assert exc_info.value.code == "ARTIFACT_WAIVED_NOT_DELIVERABLE", fn_name


# ---------------------------------------------------------------------------
# Item 5: Manual resolution of frozen_daily_cap (service + reconciler CLI)
# ---------------------------------------------------------------------------


async def test_resolve_frozen_waiver_waive_and_charge_plus_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    monkeypatch.setattr(settings, "database_url", db_url)
    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 0)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        async with factory() as session, session.begin():
            with tenant_scope(tid):
                await _seed_tenant(session, tid, 1000)
                proj_w = await _seed_project(session, tid, assembled_sha256="9" * 64)
                await _settle_shot_reservation(session, tid, proj_w.id)
                proj_c = await _seed_project(session, tid, assembled_sha256="f" * 64)
                await _settle_shot_reservation(session, tid, proj_c.id)

                svc = PointsLedgerService(
                    session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
                )
                rw = await svc.waive_unqualified_project_charges(proj_w.id, assembled_sha256="9" * 64)
                rc = await svc.waive_unqualified_project_charges(proj_c.id, assembled_sha256="f" * 64)
                assert rw.frozen_daily_cap_count == 1 and rc.frozen_daily_cap_count == 1

                repo = PointsLedgerRepository(session, tenant_id=tid)
                bal0 = await repo.get_tenant_balance_breakdown(default_limit=0)
                assert bal0.reconciling_credits == 200
                assert bal0.available_credits == 800

                w_row = (await repo.list_waivers_for_project(proj_w.id))[0]
                c_row = (await repo.list_waivers_for_project(proj_c.id))[0]

        # Resolve proj_w as 'waive' via reconciler CLI
        rc_cli = await resolve_frozen_waiver_cli(
            tenant_id=tid,
            waiver_id=w_row.id,
            decision="waive",
            operator="ops-alice",
            note="verified black frames",
        )
        assert rc_cli == 0

        async with factory() as session, session.begin():
            with tenant_scope(tid):
                repo = PointsLedgerRepository(session, tenant_id=tid)
                svc = PointsLedgerService(
                    session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
                )
                bal1 = await repo.get_tenant_balance_breakdown(default_limit=0)
                assert bal1.reconciling_credits == 100
                assert bal1.available_credits == 900
                with pytest.raises(ArtifactWaivedNotDeliverableError):
                    await svc.assert_project_artifact_deliverable(proj_w.id)

                # Idempotent replay succeeds; opposite decision conflicts!
                replay = await svc.resolve_frozen_waiver(
                    w_row.id, decision="waive", operator="ops-alice", note="retry"
                )
                assert replay.replayed is True
                with pytest.raises(FrozenWaiverConflictError):
                    await svc.resolve_frozen_waiver(
                        w_row.id, decision="charge", operator="ops-bob", note="flip"
                    )

                # Resolve proj_c as 'charge' -> unfreezes reconciling, charges balance, UNBLOCKS delivery!
                res_c = await svc.resolve_frozen_waiver(
                    c_row.id, decision="charge", operator="ops-bob", note="false alarm"
                )
                assert res_c.replayed is False
                assert res_c.waiver.waiver_status == "reinstated"
                bal2 = await repo.get_tenant_balance_breakdown(default_limit=0)
                assert bal2.reconciling_credits == 0
                assert bal2.available_credits == 900
                await svc.assert_project_artifact_deliverable(proj_c.id)  # MUST PASS!

                # Reconciliation no longer reports resolved frozen waivers
                report = await PointsLedgerReconciliationService(session).run()
                assert not any(
                    d.kind == "waiver_daily_limit_exceeded" for d in report.discrepancies
                )
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 1: B5 context_pointers immutability trigger coexists with B4 sell_price_card_version
# ---------------------------------------------------------------------------


async def test_b5_context_pointers_immutability_coexists_with_sell_price_card_version(
    db_session: AsyncSession,
) -> None:
    tid = uuid4()
    with tenant_scope(tid):
        await _seed_tenant(db_session, tid, 1000)
        proj = await _seed_project(
            db_session, tid, context_pointers={"tenant_id": str(tid), "case_id": "ctx-lock-1"}
        )
        assert proj.sell_price_card_version == "sell-provisional-v1"
        with pytest.raises(DBAPIError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "UPDATE video_projects "
                        "SET context_pointers = CAST(:ctx AS jsonb) WHERE id = :pid"
                    ),
                    {"pid": proj.id, "ctx": '{"case_id":"tampered"}'},
                )


# ---------------------------------------------------------------------------
# Second-round rework item 1: Block reuse of waived/frozen media assets
# ---------------------------------------------------------------------------


async def test_reuse_waived_final_synced_passed_is_blocked_and_paid_final_allowed(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from pydantic import SecretStr

    from tests.helpers.local_oidc import LocalTestOidcIssuer
    from tests.integration.api.conftest import seed_bearer_identity
    from tests.integration.billing import test_b4_credits_and_waivers as b4_helpers

    monkeypatch.setattr(settings, "credits_daily_waiver_project_limit", 5)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    monkeypatch.setattr(settings, "cos_bucket", "")

    app, tid, sid, csrf = await b4_helpers._login_web_user(
        db_session, monkeypatch, label="b4r2-reuse", credit_limit=2000
    )
    origin = b4_helpers.HTTPS_ORIGIN
    web_headers = b4_helpers._csrf_headers(csrf)

    # Also configure desktop Bearer auth on the SAME tenant for POST /api/v1/video-projects.
    issuer = LocalTestOidcIssuer()
    billing_id = uuid4()
    hash_key = b"b4-test-identity-hash-key-0123456789abcdef"
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(hash_key.decode("utf-8")))
    app.state.jwks_client = issuer.build_jwks_client()
    sub = f"b4r2-desk-{uuid4().hex[:8]}"
    await seed_bearer_identity(
        db_session,
        tenant_id=tid,
        billing_account_id=billing_id,
        user_id=f"usr-{sub}",
        issuer=issuer.issuer,
        subject=sub,
        email=f"{sub}@example.com",
        role="owner",
        hash_key=hash_key,
    )
    desktop_headers = {
        "Authorization": (
            f"Bearer {issuer.sign(sub=sub, email=f'{sub}@example.com', email_verified=True, scope='desktop.commerce.read desktop.store')}"
        ),
        "X-Billing-Account": str(billing_id),
    }

    old_bytes = b"waived-old-final-bytes"
    new_bytes = b"paid-new-final-bytes"
    sha_old = hashlib.sha256(old_bytes).hexdigest()
    sha_new = hashlib.sha256(new_bytes).hexdigest()
    old_asset_id = uuid4()
    new_asset_id = uuid4()

    with tenant_scope(tid):
        proj_a = await _seed_project(db_session, tid)
        s1_id, sv1_old = await _seed_shot_and_version(db_session, proj_a.id, 1, clip_sha256="a" * 64)
        await _settle_shot_reservation(
            db_session, tid, proj_a.id, shot_id=s1_id, shot_version_id=sv1_old
        )
        await db_session.execute(
            text(
                "UPDATE video_projects SET steps = CAST(:steps AS jsonb), "
                "status = 'awaiting_approval', updated_at = now() WHERE id = :pid"
            ),
            {
                "pid": proj_a.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_old}","shot_version_ids":["{sv1_old}"]}}}}}}]'
                ),
            },
        )
        ledger = PointsLedgerService(
            db_session, tenant_id=tid, sell_price_card_version="sell-provisional-v1"
        )
        wres = await ledger.waive_unqualified_project_charges(proj_a.id, assembled_sha256=sha_old)
        assert wres.waived_count == 1

        # Rework: regenerate shot 1 (paid) and assemble new final video.
        _, sv1_new = await _seed_shot_and_version(
            db_session, proj_a.id, 1, version_number=2, shot_id=s1_id, clip_sha256="b" * 64
        )
        await _settle_shot_reservation(
            db_session, tid, proj_a.id, shot_id=s1_id, shot_version_id=sv1_new
        )
        await db_session.execute(
            text(
                "UPDATE video_projects SET steps = CAST(:steps AS jsonb), "
                "status = 'awaiting_approval', updated_at = now() WHERE id = :pid"
            ),
            {
                "pid": proj_a.id,
                "steps": (
                    f'[{{"key":"assemble_final","label":"合成","gate_after":"final",'
                    f'"status":"completed","output":{{"step":"assemble_final",'
                    f'"data":{{"sha256":"{sha_new}","shot_version_ids":["{sv1_new}"]}}}}}}]'
                ),
            },
        )

        # Write both final video files and register media_assets rows for project A.
        now = datetime.now(UTC)
        for aid, rel_name, payload_bytes, sha_hex, rev_num, title in [
            (old_asset_id, "final-old.mp4", old_bytes, sha_old, 1, "Old Waived Final"),
            (new_asset_id, "final-new.mp4", new_bytes, sha_new, 2, "New Paid Final"),
        ]:
            rel_key = f"tenants/{tid}/{proj_a.id}/{rel_name}"
            fp = tmp_path / rel_key
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(payload_bytes)
            db_session.add(
                MediaAssetRecord(
                    id=aid,
                    tenant_id=tid,
                    source_project_id=proj_a.id,
                    asset_kind="final_video",
                    scene_key="product_direct",
                    step_key="assemble_final",
                    step_revision=rev_num,
                    title=title,
                    object_key=rel_key,
                    sha256=sha_hex,
                    size_bytes=len(payload_bytes),
                    mime_type="video/mp4",
                    storage_status="available",
                    review_verdict="pending",
                    rights_status="authorized",
                    created_at=now,
                    updated_at=now,
                )
            )
            await db_session.flush()
            db_session.add(
                AssetRenditionRecord(
                    id=uuid4(),
                    asset_id=aid,
                    rendition_role="original",
                    object_key=rel_key,
                    sha256=sha_hex,
                    size_bytes=len(payload_bytes),
                    mime_type="video/mp4",
                    storage_status="available",
                    created_at=now,
                )
            )
            await db_session.flush()

        # Reproduce coordinator probe: sync_project_human_review marks ALL assets (incl. S_old) passed.
        updated = await MediaAssetService(db_session).sync_project_human_review(
            proj_a.id,
            technical_verdict="pass",
            human_review_decision="pass",
            reviewer="reviewer-2",
        )
        assert updated == 2
        old_verdict = await db_session.scalar(
            select(MediaAssetRecord.review_verdict).where(MediaAssetRecord.id == old_asset_id)
        )
        assert old_verdict == "passed"
        await db_session.flush()

        async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as desktop_client:
            # 1) POST /api/v1/video-projects reusing S_old MUST return 409 ARTIFACT_WAIVED_NOT_DELIVERABLE.
            r_vp_old = await desktop_client.post(
                "/api/v1/video-projects",
                headers=desktop_headers,
                json={
                    "scene_key": "fast_mode",
                    "title": "Project B Waived Reuse",
                    "brief": {"prompt": "reuse waived final"},
                    "reused_assets": [
                        {"asset_id": str(old_asset_id), "role": "source_video"}
                    ],
                },
            )
            assert r_vp_old.status_code == 409, r_vp_old.text
            assert r_vp_old.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

            # Verify no video_project_assets row or copied file was created for S_old.
            copied_old_rows = (
                await db_session.execute(
                    select(VideoProjectAssetRecord.id)
                    .join(
                        VideoProjectRecord,
                        VideoProjectAssetRecord.project_id == VideoProjectRecord.id,
                    )
                    .where(
                        VideoProjectRecord.tenant_id == tid,
                        VideoProjectAssetRecord.sha256 == sha_old,
                    )
                )
            ).all()
            assert copied_old_rows == []
            copied_old_files = [
                p
                for p in tmp_path.rglob("*")
                if p.is_file() and str(proj_a.id) not in p.parts and p.read_bytes() == old_bytes
            ]
            assert copied_old_files == []

        async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as web_client:
            web_client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # 2) POST /api/v1/studio/media-assets/{S_old}/reuse MUST also return 409.
            r_studio_old = await web_client.post(
                f"/api/v1/studio/media-assets/{old_asset_id}/reuse",
                headers={**web_headers, "Idempotency-Key": f"reuse-old-{uuid4().hex[:8]}"},
                json={
                    "title": "Studio Reuse Waived",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r_studio_old.status_code == 409, r_studio_old.text
            assert r_studio_old.json()["code"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"

        proj_count_after_blocks = await db_session.scalar(
            select(text("count(*)")).select_from(VideoProjectRecord).where(
                VideoProjectRecord.tenant_id == tid
            )
        )
        assert proj_count_after_blocks == 1

        async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as desktop_client:
            # 3) Control: reusing paid non-waived S_new MUST succeed (201) with row & copied file.
            r_vp_new = await desktop_client.post(
                "/api/v1/video-projects",
                headers=desktop_headers,
                json={
                    "scene_key": "fast_mode",
                    "title": "Project C Paid Reuse",
                    "brief": {"prompt": "reuse paid final"},
                    "reused_assets": [
                        {"asset_id": str(new_asset_id), "role": "source_video"}
                    ],
                },
            )
            assert r_vp_new.status_code == 201, r_vp_new.text
            proj_c_id = UUID(r_vp_new.json()["id"])
            copied_new_rows = (
                await db_session.execute(
                    select(VideoProjectAssetRecord).where(
                        VideoProjectAssetRecord.project_id == proj_c_id,
                        VideoProjectAssetRecord.sha256 == sha_new,
                    )
                )
            ).scalars().all()
            assert len(copied_new_rows) == 1
            copied_new_path = tmp_path / copied_new_rows[0].storage_path
            assert copied_new_path.is_file()
            assert copied_new_path.read_bytes() == new_bytes

        async with AsyncClient(transport=ASGITransport(app=app), base_url=origin) as web_client:
            web_client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            # 4) Control: Studio reuse of paid non-waived S_new MUST also succeed (201).
            r_studio_new = await web_client.post(
                f"/api/v1/studio/media-assets/{new_asset_id}/reuse",
                headers={**web_headers, "Idempotency-Key": f"reuse-new-{uuid4().hex[:8]}"},
                json={
                    "title": "Studio Reuse Paid",
                    "target_duration_seconds": 15,
                    "aspect_ratio": "9:16",
                },
            )
            assert r_studio_new.status_code == 201, r_studio_new.text


# ---------------------------------------------------------------------------
# Second-round rework item 2: Concurrent waive_single_reservation must emit 1 row
# ---------------------------------------------------------------------------


async def test_waive_single_reservation_8way_concurrency_3_rounds_creates_single_row() -> None:
    db_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        for round_idx in range(3):
            tid = uuid4()
            async with factory() as seed_session, seed_session.begin():
                with tenant_scope(tid):
                    await _seed_tenant(seed_session, tid, 1000)
                    proj = await _seed_project(seed_session, tid)
                    res_id = await _settle_shot_reservation(seed_session, tid, proj.id)

            barrier = asyncio.Barrier(8)

            async def _worker(
                tenant_id: UUID = tid,
                reservation_id: UUID = res_id,
                bar: asyncio.Barrier = barrier,
            ) -> None:
                async with factory() as session, session.begin():
                    with tenant_scope(tenant_id):
                        svc = PointsLedgerService(
                            session,
                            tenant_id=tenant_id,
                            sell_price_card_version="sell-provisional-v1",
                        )
                        await bar.wait()
                        await svc.waive_single_reservation(
                            reservation_id,
                            reason_code="WAIVER_TTS_TOO_LONG",
                        )

            await asyncio.gather(*[_worker() for _ in range(8)])

            async with factory() as verify_session:
                with tenant_scope(tid):
                    rows = (
                        await verify_session.execute(
                            select(CreditWaiverEntryRecord).where(
                                CreditWaiverEntryRecord.tenant_id == tid,
                                CreditWaiverEntryRecord.original_reservation_id == res_id,
                            )
                        )
                    ).scalars().all()
                    assert len(rows) == 1, (
                        f"round {round_idx}: expected 1 waiver row, got {len(rows)}"
                    )
    finally:
        await engine.dispose()
