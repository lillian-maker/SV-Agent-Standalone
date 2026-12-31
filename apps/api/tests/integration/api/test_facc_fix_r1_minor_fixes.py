"""FACC-FIX-R1 tests for OBS-02, OBS-06, OBS-07, and FIX-P cross-tenant storyboard 404."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import MediaAssetRecord
from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.generations import GenerationCommand, GenerationService, GenerationWorker
from app.application.storyboard_reviews import StoryboardReviewService
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.products.entities import (
    FactStatus,
    ProductFact,
    ProductSnapshot,
    ProductSource,
    SourceType,
)
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStatus
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus
from tests.integration.api.test_facc_fix_p_intent_loop import _ConfirmedFactsScriptProvider
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def test_obs02_cancel_draft_sets_project_status_cancelled(
    db_session: AsyncSession,
) -> None:
    tenant_id = SYNTHETIC_TEST_TENANT_ID
    async with db_session.begin():
        bind_session_tenant(db_session, tenant_id)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Cancel status test",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        await VideoProjectRepository(db_session, tenant_id=tenant_id).add(project)
        res = await VideoShotService(db_session, tenant_id=tenant_id).cancel_project(project.id)
        assert res.project.cancelled_at is not None
        assert res.project.status is VideoProjectStatus.CANCELLED

    async with db_session.begin():
        bind_session_tenant(db_session, tenant_id)
        row = await db_session.get(VideoProjectRecord, project.id)
        assert row is not None
        assert row.status == "cancelled"
        assert row.cancelled_at is not None


async def test_obs07_studio_media_asset_detail_populates_block_reasons_for_waived_asset(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = SYNTHETIC_TEST_TENANT_ID
    project_id = uuid4()
    asset_id = uuid4()
    sha = hashlib.sha256(b"waived-obs07-bytes").hexdigest()
    now = datetime.now(UTC)
    async with db_session.begin():
        bind_session_tenant(db_session, tenant_id)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="OBS-07 Waived project",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        project_id = project.id
        await VideoProjectRepository(db_session, tenant_id=tenant_id).add(project)
        db_session.add(
            MediaAssetRecord(
                id=asset_id,
                tenant_id=tenant_id,
                asset_kind="final_video",
                source_project_id=project_id,
                scene_key=SceneKey.FAST_MODE.value,
                step_key="assemble_final",
                step_revision=1,
                artifact_index=0,
                sha256=sha,
                size_bytes=18,
                mime_type="video/mp4",
                object_key=f"tenants/{tenant_id}/projects/{project_id}/final.mp4",
                storage_status="available",
                title="Waived final video",
                tags=[],
                review_verdict="passed",
                rights_status="authorized",
                created_at=now,
                updated_at=now,
            )
        )
        # Insert a waiver entry tied to this project so the asset is waiver-blocked.
        db_session.add(
            CreditWaiverEntryRecord(
                id=uuid4(),
                tenant_id=tenant_id,
                billing_account_id=uuid4(),
                original_reservation_id=uuid4(),
                project_id=project_id,
                credits=125,
                price_card_version="sell-provisional-v1",
                waiver_status="waived",
                waiver_reason_code="WAIVER_TECH_REVIEW_FAILED",
                entry_metadata={"assembled_sha256": sha},
                created_at=now,
            )
        )

    from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME

    app, _provider, raw_cookie, _csrf = await _login_web_client(
        db_session, monkeypatch, tenant_id=tenant_id
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=HTTPS_ORIGIN,
        cookies={WEB_SESSION_COOKIE_NAME: raw_cookie},
    ) as client:
        detail = await client.get(f"/api/v1/studio/media-assets/{asset_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["downloadable"] is False
        assert body["reusable"] is False
        assert body["download_block_reason"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"
        assert body["reuse_block_reason"] == "ARTIFACT_WAIVED_NOT_DELIVERABLE"


async def test_obs06_gates_reflect_assembled_awaiting_approval_multishot_project(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = SYNTHETIC_TEST_TENANT_ID
    async with db_session.begin():
        bind_session_tenant(db_session, tenant_id)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="OBS-06 Assembled Fast Project",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        shots_svc = VideoShotService(db_session, tenant_id=tenant_id)
        await VideoProjectRepository(db_session, tenant_id=tenant_id).add(project)
        s1 = await shots_svc.create_shot(
            project.id,
            ShotCreateInput(visual_prompt="v1", voiceover_text="hi", duration_seconds=5),
        )
        await VideoShotRepository(db_session, tenant_id=tenant_id).update_shot(
            project.id, s1.id, values={"status": ShotStatus.SUCCEEDED.value}
        )
        # Transition project into awaiting_approval at ASSEMBLE_FINAL.
        repo = VideoProjectRepository(db_session, tenant_id=tenant_id)
        p_running = project.start_multishot_assembly(brief_updates={"multishot_assemble": True})
        await repo.save(p_running)
        p_awaiting = p_running.complete_current_step(
            {"step": "assemble_final", "data": {"storage_path": f"tenants/{tenant_id}/projects/{project.id}/final.mp4"}}
        )
        await repo.save(p_awaiting)

    from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME

    app, _provider, raw_cookie, _csrf = await _login_web_client(
        db_session, monkeypatch, tenant_id=tenant_id
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=HTTPS_ORIGIN,
        cookies={WEB_SESSION_COOKIE_NAME: raw_cookie},
    ) as client:
        res = await client.get(f"/api/v1/studio/video-projects/{project.id}")
        assert res.status_code == 200, res.text
        gates = {g["gate_key"]: g["status"] for g in res.json()["gates"]}
        assert gates["clips"] == "approved", f"unexpected gates: {gates}"
        assert gates["final"] == "awaiting_decision", f"unexpected gates: {gates}"


async def test_fixp_promote_with_cross_tenant_storyboard_returns_404_not_409(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_a = SYNTHETIC_TEST_TENANT_ID
    tenant_b = uuid4()
    product_b = uuid4()
    snap_b = uuid4()
    fact_b = uuid4()
    now = datetime.now(UTC)

    # Seed Tenant B with an approved storyboard in an isolated session (never rebind tenant_a session).
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    async with factory() as session_b, session_b.begin():
        await session_b.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :name, 'active')"
            ),
            {"id": tenant_b, "name": f"TenantB-{tenant_b.hex[:6]}"},
        )
        bind_session_tenant(session_b, tenant_b)
        products_b = ProductRepository(session_b, tenant_id=tenant_b)
        await products_b.add_source(
            ProductSource.create(
                id=product_b,
                source_type=SourceType.MANUAL,
                raw_payload={"title": "Tenant B Secret Product"},
            )
        )
        await products_b.add_snapshot(
            ProductSnapshot.create(
                id=snap_b,
                source_id=product_b,
                title="Tenant B Secret Product",
                description="secret",
                created_at=now,
            )
        )
        await products_b.add_fact(
            ProductFact.create(
                id=fact_b,
                snapshot_id=snap_b,
                claim_type="feature",
                claim="Secret B claim",
                value={"text": "Secret B claim"},
                evidence_kind="user_assertion",
                evidence_locator="manual",
                evidence_excerpt="Secret B claim",
                confidence="1.0",
                status=FactStatus.CONFIRMED,
                updated_at=now,
            )
        )
        q_b = await GenerationService(session_b, tenant_id=tenant_b).queue(
            product_id=product_b,
            idempotency_key=f"tb-gen-{uuid4().hex[:10]}",
            command=GenerationCommand(
                target_duration_seconds=15,
                language="en",
                audience="general",
                creative_pattern_key="problem_solution",
                selected_fact_ids=(fact_b,),
            ),
        )
        job_b_id = q_b.job.id
        script_b_id = q_b.job.result_id
        assert script_b_id is not None

    from app.adapters.db.tenant_guard import tenant_scope

    with tenant_scope(tenant_b):
        ver_b_id = await GenerationWorker(factory, _ConfirmedFactsScriptProvider()).run(job_b_id)
        assert ver_b_id is not None

    async with factory() as session_b, session_b.begin():
        bind_session_tenant(session_b, tenant_b)
        sb_b_svc = StoryboardReviewService(session_b)
        sb_b = await sb_b_svc.create(
            script_id=script_b_id,
            version_id=ver_b_id,
            operation_key=f"tb-sb-{uuid4().hex[:10]}",
        )
        await sb_b_svc.approve(
            storyboard_id=sb_b.record.id,
            decision="approved",
            reason="ok",
            operation_key=f"tb-app-{uuid4().hex[:10]}",
        )
        cross_tenant_sb_id = sb_b.record.id

    # Seed Tenant A with an empty draft project.
    async with db_session.begin():
        bind_session_tenant(db_session, tenant_a)
        draft_a = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Tenant A Draft",
            brief={"prompt": "draft", "aspect_ratio": "9:16", "duration_seconds": 15},
            fact_binding_mode=FactBindingMode.EXEMPT,
            target_duration_seconds=15,
        )
        await VideoProjectRepository(db_session, tenant_id=tenant_a).add(draft_a)

    from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME

    # Tenant A attempts to promote using Tenant B's storyboard_id -> MUST return 404 (not 409).
    app, _provider, raw_cookie, csrf = await _login_web_client(
        db_session, monkeypatch, tenant_id=tenant_a
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=HTTPS_ORIGIN,
        cookies={WEB_SESSION_COOKIE_NAME: raw_cookie},
    ) as client:
        headers = _csrf_headers(csrf)
        resp = await client.post(
            "/api/v1/studio/video-projects",
            headers={**headers, "Idempotency-Key": f"cross-sb-{uuid4().hex[:8]}"},
            json={
                "storyboard_id": str(cross_tenant_sb_id),
                "source_draft_project_id": str(draft_a.id),
                "title": "Cross tenant probe",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
            },
        )
        assert resp.status_code == 404, f"Expected 404, got {resp.status_code}: {resp.text}"
        assert resp.json().get("code") == "STORYBOARD_NOT_FOUND"
        async with db_session.begin():
            bind_session_tenant(db_session, tenant_a)
            still = await db_session.get(VideoProjectRecord, draft_a.id)
            assert still is not None and still.archived_at is None
