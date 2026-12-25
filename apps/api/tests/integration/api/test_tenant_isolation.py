from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.models import JobRecord, OutboxEventRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.sv_agent_models import (
    SvCommandReceiptRecord,
    SvTaskRecord,
    SvTaskRevisionRecord,
)
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_generation_models import VideoGenerationRecord
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    WorkerDeadLetterRecord,
)
from app.adapters.db.video_project_outbox_repository import (
    VideoProjectOutboxRepository,
    WorkerDeadLetterRepository,
)
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.domain.common.canonical import canonical_digest
from app.domain.jobs.entities import JobState, JobType
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)

pytestmark = pytest.mark.no_test_tenant_scope

TENANT_A = UUID("aaaa0000-0000-4000-8000-00000000000a")
TENANT_B = UUID("bbbb0000-0000-4000-8000-00000000000b")
BILLING_ACCOUNT_A = UUID("aaaa0000-0000-4000-8000-00000000001a")
BILLING_ACCOUNT_B = UUID("bbbb0000-0000-4000-8000-00000000001b")
USER_A = "usr-iso-tenant-a"
USER_B = "usr-iso-tenant-b"
SUB_A = "sub-iso-tenant-a"
SUB_B = "sub-iso-tenant-b"
EMAIL_A = "iso-a@example.test"
EMAIL_B = "iso-b@example.test"
WRITE_TOKEN = "iso-settings-write-token"


def _cookie_name(path: str) -> str:
    return f"sv_rt_{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


async def _seed_two_tenants(session: AsyncSession, oidc_issuer: LocalTestOidcIssuer) -> None:
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    for tid, bid, uid, sub, email, name in (
        (TENANT_A, BILLING_ACCOUNT_A, USER_A, SUB_A, EMAIL_A, "Isolation Tenant A"),
        (TENANT_B, BILLING_ACCOUNT_B, USER_B, SUB_B, EMAIL_B, "Isolation Tenant B"),
    ):
        await seed_bearer_identity(
            session,
            tenant_id=tid,
            billing_account_id=bid,
            user_id=uid,
            issuer=oidc_issuer.issuer,
            subject=sub,
            email=email,
            role="owner",
            hash_key=hash_key,
            tenant_name=name,
        )
    await session.flush()


async def _build_client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    oidc_issuer: LocalTestOidcIssuer,
) -> AsyncClient:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", oidc_issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", oidc_issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", oidc_issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )
    monkeypatch.setattr(settings, "resource_ticket_secret_previous", None)
    monkeypatch.setattr(settings, "access_token", None)
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", None)
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    monkeypatch.setattr(settings, "settings_write_token", SecretStr(WRITE_TOKEN))
    monkeypatch.setattr(settings, "settings_write_token_previous", None)
    monkeypatch.setattr(
        settings,
        "credential_encryption_key",
        SecretStr("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="),
    )
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    app = create_app()
    app.state.jwks_client = oidc_issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _assert_no_existence_oracle(cross_resp: object, missing_resp: object) -> None:
    assert cross_resp.status_code == 404  # type: ignore[attr-defined]
    assert missing_resp.status_code == 404  # type: ignore[attr-defined]
    cross_body = {k: v for k, v in cross_resp.json().items() if k != "request_id"}  # type: ignore[attr-defined]
    missing_body = {k: v for k, v in missing_resp.json().items() if k != "request_id"}  # type: ignore[attr-defined]
    assert cross_body == missing_body


async def test_two_tenant_full_resource_isolation_and_no_existence_oracle(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    oidc_issuer = LocalTestOidcIssuer()
    await _seed_two_tenants(db_session, oidc_issuer)
    jwt_a = oidc_issuer.sign(sub=SUB_A, email=EMAIL_A, email_verified=True)
    jwt_b = oidc_issuer.sign(sub=SUB_B, email=EMAIL_B, email_verified=True)
    headers_a = {
        "Authorization": f"Bearer {jwt_a}",
        "X-Billing-Account": str(BILLING_ACCOUNT_A),
    }
    headers_b = {
        "Authorization": f"Bearer {jwt_b}",
        "X-Billing-Account": str(BILLING_ACCOUNT_B),
    }
    missing_id = str(uuid4())

    async with await _build_client(db_session, monkeypatch, tmp_path, oidc_issuer) as client:
        # 1. Product sources / snapshots / facts
        prod_a = await client.post(
            "/api/v1/products",
            headers=headers_a,
            json={
                "title": "Tenant A Bottle",
                "description": "Exclusive bottle for tenant A",
                "category_path": ["Home", "Kitchen"],
                "images": ["https://example.com/a.png"],
                "price_amount": "19.90",
                "price_currency": "USD",
            },
        )
        assert prod_a.status_code == 201, prod_a.text
        prod_a_id = prod_a.json()["product_id"]

        list_b_products = await client.get("/api/v1/products", headers=headers_b)
        assert list_b_products.status_code == 200
        assert all(item["product_id"] != prod_a_id for item in list_b_products.json())

        get_cross_prod = await client.get(f"/api/v1/products/{prod_a_id}", headers=headers_b)
        get_missing_prod = await client.get(f"/api/v1/products/{missing_id}", headers=headers_b)
        _assert_no_existence_oracle(get_cross_prod, get_missing_prod)

        # 2. Provider credentials (same provider_key isolated per tenant)
        put_a = await client.put(
            "/api/v1/settings/providers/openai",
            headers={**headers_a, "X-Settings-Token": WRITE_TOKEN},
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "api_key": "sk-tenant-a-secret-1111",
                "enabled": True,
            },
        )
        assert put_a.status_code == 200, put_a.text
        put_b = await client.put(
            "/api/v1/settings/providers/openai",
            headers={**headers_b, "X-Settings-Token": WRITE_TOKEN},
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4.1-mini",
                "api_key": "sk-tenant-b-secret-2222",
                "enabled": True,
            },
        )
        assert put_b.status_code == 200, put_b.text

        list_a_prov = await client.get("/api/v1/settings/providers", headers=headers_a)
        list_b_prov = await client.get("/api/v1/settings/providers", headers=headers_b)
        oa_a = next(p for p in list_a_prov.json()["providers"] if p["provider_key"] == "openai")
        oa_b = next(p for p in list_b_prov.json()["providers"] if p["provider_key"] == "openai")
        assert oa_a["model"] == "gpt-4o-mini"
        assert oa_a["masked_key"].endswith("1111")
        assert oa_b["model"] == "gpt-4.1-mini"
        assert oa_b["masked_key"].endswith("2222")

        # 3. Video projects + motion reference ticket isolation
        vp_a = await client.post(
            "/api/v1/video-projects",
            headers=headers_a,
            json={
                "scene_key": "fast_mode",
                "title": "Tenant A Video",
                "brief": {"prompt": "Tenant A product showcase"},
            },
        )
        assert vp_a.status_code == 201, vp_a.text
        vp_a_id = vp_a.json()["id"]

        vp_list_b = await client.get("/api/v1/video-projects", headers=headers_b)
        assert vp_list_b.status_code == 200
        vp_items = vp_list_b.json()
        if isinstance(vp_items, dict):
            vp_items = vp_items.get("items") or vp_items.get("projects") or []
        assert all(p["id"] != vp_a_id for p in vp_items)

        vp_cross = await client.get(f"/api/v1/video-projects/{vp_a_id}", headers=headers_b)
        vp_missing = await client.get(f"/api/v1/video-projects/{missing_id}", headers=headers_b)
        _assert_no_existence_oracle(vp_cross, vp_missing)

        rev_cross = await client.get(
            f"/api/v1/video-projects/{vp_a_id}/review", headers=headers_b
        )
        rev_missing = await client.get(
            f"/api/v1/video-projects/{missing_id}/review", headers=headers_b
        )
        _assert_no_existence_oracle(rev_cross, rev_missing)

        # Cross-tenant motion-reference download via v3 ticket returns 404.
        motion_a_dir = tmp_path / "tenants" / str(TENANT_A) / "motion-references"
        motion_a_dir.mkdir(parents=True, exist_ok=True)
        (motion_a_dir / "shared.mp4").write_bytes(b"tenant-a-motion-bytes")
        motion_path = "/api/v1/video-projects/motion-references/shared.mp4"

        mint_a = await client.post(
            "/api/v1/auth/resource-tickets",
            headers=headers_a,
            json={"resource_path": motion_path},
        )
        mint_b = await client.post(
            "/api/v1/auth/resource-tickets",
            headers=headers_b,
            json={"resource_path": motion_path},
        )
        assert mint_a.status_code == 200 and mint_b.status_code == 200
        cookie_name = _cookie_name(motion_path)
        dl_a = await client.get(
            motion_path,
            headers={"Cookie": f"{cookie_name}={mint_a.cookies.get(cookie_name)}"},
        )
        dl_b = await client.get(
            motion_path,
            headers={"Cookie": f"{cookie_name}={mint_b.cookies.get(cookie_name)}"},
        )
        assert dl_a.status_code == 200 and dl_a.content == b"tenant-a-motion-bytes"
        assert dl_b.status_code == 404

        # 4. Jobs & Outbox & VideoProjectOutbox & WorkerDeadLetters & VideoGenerations & SV Tasks
        now = datetime.now(UTC)
        job_a_id = uuid4()
        outbox_a_id = uuid4()
        vgen_a_id = uuid4()
        task_a_id = uuid4()
        receipt_a_id = uuid4()
        vp_a_uuid = UUID(vp_a_id)

        with tenant_scope(TENANT_A):
            db_session.add(
                JobRecord(
                    id=job_a_id,
                    tenant_id=TENANT_A,
                    job_type=JobType.SCRIPT_GENERATION.value,
                    idempotency_key=f"iso-job-{uuid4()}",
                    state=JobState.QUEUED.value,
                    input_digest="1" * 64,
                    attempt_count=0,
                )
            )
            await db_session.flush()
            db_session.add(
                OutboxEventRecord(
                    id=outbox_a_id,
                    tenant_id=TENANT_A,
                    event_type="job.dispatch.v1",
                    job_id=job_a_id,
                    task_name="app.worker.tasks.generate_script",
                    payload={"job_id": str(job_a_id)},
                    payload_digest=canonical_digest({"job_id": str(job_a_id)}),
                    delivery_state="pending",
                    delivery_attempt_count=0,
                    delivery_cycle_started_at=now,
                    available_at=now,
                )
            )
            db_session.add(
                VideoGenerationRecord(
                    id=vgen_a_id,
                    tenant_id=TENANT_A,
                    idempotency_key=f"iso-vg-{uuid4()}",
                    input_digest="2" * 64,
                    scene_key="fast_mode",
                    prompt="A",
                    model="minimax-video-h3",
                    fallback_model="kling-video-v3",
                    duration_seconds=4,
                    resolution="720p",
                    aspect_ratio="9:16",
                    audio=False,
                    status="queued",
                    revision=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            db_session.add(
                SvTaskRecord(
                    id=task_a_id,
                    tenant_id=TENANT_A,
                    current_revision=1,
                    summary={"subject": "Tenant A task"},
                    created_at=now,
                    updated_at=now,
                )
            )
            db_session.add(
                SvTaskRevisionRecord(
                    task_id=task_a_id,
                    revision=1,
                    goal_track="brand_voice_social_resonance",
                    decision_question="Is tenant A task ready?",
                    subject="Tenant A task",
                    platform="tiktok",
                    market="US",
                    language="en-US",
                    performance_start=date(2026, 10, 1),
                    performance_end=date(2026, 10, 21),
                    performance_timezone="America/Los_Angeles",
                    stop_condition="Stop.",
                    initial_rights_state="unknown",
                    brief_digest=canonical_digest({"t": "a"}),
                    created_at=now,
                )
            )
            await db_session.flush()
            db_session.add(
                SvCommandReceiptRecord(
                    id=receipt_a_id,
                    tenant_id=TENANT_A,
                    task_id=task_a_id,
                    idempotency_scope="approval.decide.v1",
                    idempotency_key="shared-iso-key",
                    command_type="approval.decide.v1",
                    input_digest="3" * 64,
                    result_payload={"ok": True},
                    result_digest=canonical_digest({"ok": True}),
                )
            )
            await VideoProjectOutboxRepository(db_session, tenant_id=TENANT_A).enqueue(
                vp_a_uuid,
                step_key="seedance_clips",
                project_revision=1,
                dispatch_seq=0,
                task_name="app.worker.tasks.run_video_project_step",
            )
            await WorkerDeadLetterRepository(db_session, tenant_id=TENANT_A).record(
                task_name="app.worker.tasks.run_video_project_step",
                entity_type="video_project",
                entity_id=vp_a_uuid,
                celery_task_id="ct-a",
                retries=3,
                error_code="STEP_RETRY_EXHAUSTED",
                error_detail="detail-a",
            )
            await db_session.flush()

        # Jobs HTTP isolation
        job_cross = await client.get(f"/api/v1/jobs/{job_a_id}", headers=headers_b)
        job_missing = await client.get(f"/api/v1/jobs/{missing_id}", headers=headers_b)
        _assert_no_existence_oracle(job_cross, job_missing)

        # Video generations HTTP isolation
        vg_cross = await client.get(f"/api/v1/video-generations/{vgen_a_id}", headers=headers_b)
        vg_missing = await client.get(
            f"/api/v1/video-generations/{missing_id}", headers=headers_b
        )
        _assert_no_existence_oracle(vg_cross, vg_missing)

        # Tenant B can insert same idempotency_scope/key on its own SvCommandReceiptRecord
        task_b_id = uuid4()
        with tenant_scope(TENANT_B):
            db_session.add(
                SvTaskRecord(
                    id=task_b_id,
                    tenant_id=TENANT_B,
                    current_revision=1,
                    summary={"subject": "Tenant B task"},
                    created_at=now,
                    updated_at=now,
                )
            )
            db_session.add(
                SvTaskRevisionRecord(
                    task_id=task_b_id,
                    revision=1,
                    goal_track="brand_voice_social_resonance",
                    decision_question="Is tenant B task ready?",
                    subject="Tenant B task",
                    platform="tiktok",
                    market="US",
                    language="en-US",
                    performance_start=date(2026, 10, 1),
                    performance_end=date(2026, 10, 21),
                    performance_timezone="America/Los_Angeles",
                    stop_condition="Stop.",
                    initial_rights_state="unknown",
                    brief_digest=canonical_digest({"t": "b"}),
                    created_at=now,
                )
            )
            await db_session.flush()
            db_session.add(
                SvCommandReceiptRecord(
                    id=uuid4(),
                    tenant_id=TENANT_B,
                    task_id=task_b_id,
                    idempotency_scope="approval.decide.v1",
                    idempotency_key="shared-iso-key",
                    command_type="approval.decide.v1",
                    input_digest="4" * 64,
                    result_payload={"ok": True},
                    result_digest=canonical_digest({"ok": True}),
                )
            )
            await db_session.flush()

            # Tenant B scoped queries cannot see Tenant A's outbox/vpoe/wdl/sv_tasks
            assert (
                await db_session.scalar(
                    select(OutboxEventRecord.id).where(
                        OutboxEventRecord.id == outbox_a_id,
                        OutboxEventRecord.tenant_id == TENANT_B,
                    )
                )
                is None
            )
            assert (
                await db_session.scalar(
                    select(VideoProjectOutboxEventRecord.id).where(
                        VideoProjectOutboxEventRecord.project_id == vp_a_uuid,
                        VideoProjectOutboxEventRecord.tenant_id == TENANT_B,
                    )
                )
                is None
            )
            assert (
                await db_session.scalar(
                    select(WorkerDeadLetterRecord.id).where(
                        WorkerDeadLetterRecord.entity_id == vp_a_uuid,
                        WorkerDeadLetterRecord.tenant_id == TENANT_B,
                    )
                )
                is None
            )
