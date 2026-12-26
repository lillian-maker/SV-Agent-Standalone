from __future__ import annotations

import io
import json
import os
import platform
import tempfile
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.models import (
    JobEventRecord,
    JobRecord,
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
)
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    WorkerDeadLetterRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.application.diagnostics import (
    DIAGNOSTIC_BUNDLE_TOP_LEVEL_KEYS,
    DiagnosticBundleService,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_BILLING_ACCOUNT_ID,
    TEST_EMAIL,
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    TEST_SUB,
    TEST_USER_ID,
    seed_bearer_identity,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

MEMBER_USER_ID = "diag-member-user"
MEMBER_SUB = "sub-diag-member-user"
MEMBER_EMAIL = "diag-member@example.test"

TENANT_B_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B_BILLING_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
TENANT_B_USER_ID = "diag-tenant-b-owner"
TENANT_B_SUB = "sub-diag-tenant-b-owner"
TENANT_B_EMAIL = "diag-b@example.test"


async def _configure_diag_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    issuer: LocalTestOidcIssuer,
) -> tuple[Any, dict[str, str], dict[str, str]]:
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )

    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with request_session_factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=TEST_USER_ID,
            issuer=issuer.issuer,
            subject=TEST_SUB,
            email=TEST_EMAIL,
            role="owner",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=MEMBER_USER_ID,
            issuer=issuer.issuer,
            subject=MEMBER_SUB,
            email=MEMBER_EMAIL,
            role="member",
            hash_key=hash_key,
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=TENANT_B_ID,
            billing_account_id=TENANT_B_BILLING_ID,
            user_id=TENANT_B_USER_ID,
            issuer=issuer.issuer,
            subject=TENANT_B_SUB,
            email=TENANT_B_EMAIL,
            role="owner",
            hash_key=hash_key,
        )
        await seed_session.commit()

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    owner_token = issuer.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)
    member_token = issuer.sign(sub=MEMBER_SUB, email=MEMBER_EMAIL, email_verified=True)
    owner_headers = {
        "Authorization": f"Bearer {owner_token}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    member_headers = {
        "Authorization": f"Bearer {member_token}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    return app, owner_headers, member_headers


async def _seed_tenant_data(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
    error_code: str,
    event_type: str,
    secret_claim: str,
    secret_brief: str,
    secret_presigned: str,
) -> None:
    now = datetime.now(UTC)
    source_id = uuid4()
    snapshot_id = uuid4()
    job_id = uuid4()
    project_id = uuid4()
    with tenant_scope(tenant_id):
        db_session.add(
            ProductSourceRecord(
                id=source_id,
                tenant_id=tenant_id,
                source_type="manual",
                source_url=None,
                retrieved_at=now,
                content_digest="a" * 64,
                raw_payload={"title": secret_claim},
                parse_status="parsed",
                error_code=None,
            )
        )
        await db_session.flush()
        db_session.add(
            ProductSnapshotRecord(
                id=snapshot_id,
                source_id=source_id,
                title=secret_claim,
                description=secret_brief,
                category_path=[],
                images=[],
                price_amount=Decimal("9.99"),
                price_currency="USD",
                canonical_digest="b" * 64,
                created_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            ProductFactRecord(
                id=uuid4(),
                snapshot_id=snapshot_id,
                claim_type="feature",
                claim=secret_claim,
                value={},
                evidence_kind="user_assertion",
                evidence_locator="manual-form",
                evidence_excerpt=secret_brief,
                confidence=Decimal("1.0000"),
                status="confirmed",
                updated_at=now,
            )
        )
        db_session.add(
            JobRecord(
                id=job_id,
                tenant_id=tenant_id,
                job_type="script_generation",
                idempotency_key=f"diag-{job_id}",
                state="failed",
                input_digest="c" * 64,
                attempt_count=1,
                error_code=error_code,
                error_detail=f"failed fetching {secret_presigned} prompt={secret_brief}",
                created_at=now,
                finished_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            JobEventRecord(
                id=uuid4(),
                job_id=job_id,
                event_type=event_type,
                from_state="queued",
                to_state="failed",
                attempt_count=1,
                error_code=error_code,
                error_detail=secret_presigned,
                created_at=now,
            )
        )
        db_session.add(
            WorkerDeadLetterRecord(
                id=uuid4(),
                tenant_id=tenant_id,
                task_name="app.worker.tasks.generate_script",
                entity_type="job",
                entity_id=job_id,
                celery_task_id="ct-1",
                retries=3,
                error_code=error_code,
                error_detail=secret_presigned,
                payload={"prompt": secret_brief, "url": secret_presigned},
                dead_lettered_at=now,
            )
        )
        from dataclasses import replace

        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=secret_brief,
            brief={
                "product_name": secret_claim,
                "selling_points": [secret_brief],
                "usage_scene": secret_brief,
                "tone": "calm",
                "duration_seconds": 5,
            },
            fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
        )
        await VideoProjectRepository(db_session, tenant_id=tenant_id).add(
            replace(project, id=project_id, created_at=now, updated_at=now)
        )
        db_session.add(
            VideoProjectEventRecord(
                project_id=project_id,
                event_type=event_type,
                payload={"prompt": secret_brief, "url": secret_presigned},
                created_at=now,
            )
        )
        await db_session.flush()


async def test_diagnostic_bundle_auth_redaction_isolation_and_zero_outbound(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    app, owner_headers, member_headers = await _configure_diag_app(
        db_session, monkeypatch, issuer
    )

    fake_fernet = Fernet.generate_key().decode("ascii")
    fake_cos_id = "AKID_FAKE_DIAG_SECRET_999"
    fake_cos_key = "COS_SECRET_KEY_FAKE_DIAG_999"
    fake_cos_host = "secret-cos-host.internal.invalid"
    fake_redis_pw = "SUPER_SECRET_REDIS_PW_999"
    fake_redis_host = "secret-redis.internal.invalid"
    fake_write_tok = "FAKE_SETTINGS_WRITE_TOKEN_999"
    fake_metrics_tok = "FAKE_METRICS_SCRAPE_TOKEN_999"
    fake_hostname = "secret-worker-node-hostname.internal"
    fake_presigned = f"https://{fake_cos_host}/f.mp4?q-ak={fake_cos_id}&q-signature=SIG_DIAG_LEAK_999"

    monkeypatch.setattr(settings, "credential_encryption_key", SecretStr(fake_fernet))
    monkeypatch.setattr(settings, "cos_bucket", "fake-private-bucket-999")
    monkeypatch.setattr(settings, "cos_secret_id", SecretStr(fake_cos_id))
    monkeypatch.setattr(settings, "cos_secret_key", SecretStr(fake_cos_key))
    monkeypatch.setattr(settings, "cos_endpoint_url", f"https://{fake_cos_host}")
    monkeypatch.setattr(settings, "redis_url", f"redis://:{fake_redis_pw}@{fake_redis_host}:6379/0")
    monkeypatch.setattr(settings, "settings_write_token", SecretStr(fake_write_tok))
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(fake_metrics_tok))
    monkeypatch.setenv("REM_IMAGE_TAG", "sha-deadbeef")
    monkeypatch.setattr(platform, "node", lambda: fake_hostname)

    await _seed_tenant_data(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        error_code="TENANT_A_ONLY_ERROR",
        event_type="tenant.a.only.event",
        secret_claim="SECRET_PRODUCT_CLAIM_XYZ",
        secret_brief="SECRET_BRIEF_PROMPT_XYZ",
        secret_presigned=fake_presigned,
    )
    await _seed_tenant_data(
        db_session,
        tenant_id=TENANT_B_ID,
        error_code="TENANT_B_ONLY_ERROR",
        event_type="tenant.b.only.event",
        secret_claim="TENANT_B_CLAIM_SECRET",
        secret_brief="TENANT_B_BRIEF_SECRET",
        secret_presigned=fake_presigned,
    )

    outbound_calls = 0

    async def _block_async_outbound(
        _self: httpx.AsyncHTTPTransport,
        request: httpx.Request,
    ) -> httpx.Response:
        nonlocal outbound_calls
        # Allow only the test JWKS fetch if uncached (never external during bundle export).
        outbound_calls += 1
        raise AssertionError(f"Unexpected outbound HTTP request: {request.url}")

    def _block_sync_outbound(
        _self: httpx.HTTPTransport,
        request: httpx.Request,
    ) -> httpx.Response:
        nonlocal outbound_calls
        outbound_calls += 1
        raise AssertionError(f"Unexpected outbound sync HTTP request: {request.url}")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated -> 401
        assert (await client.post("/api/desktop/v1/diagnostics/bundle")).status_code == 401

        # 2. Non-governance role (member) -> 403 ROLE_FORBIDDEN
        member_resp = await client.post(
            "/api/desktop/v1/diagnostics/bundle",
            headers=member_headers,
        )
        assert member_resp.status_code == 403
        member_body = member_resp.json()
        assert member_body.get("reason_code") == "ROLE_FORBIDDEN" or member_body.get("code") == "ROLE_FORBIDDEN" or member_body.get("error", {}).get("reason_code") == "ROLE_FORBIDDEN"

        # Prime JWKS cache via one lightweight auth call so outbound counter isolates export.
        await client.get("/api/desktop/v1/auth/me", headers=owner_headers)
        outbound_calls = 0

        # 3. Governance role (owner) -> 200 application/zip with zero outbound HTTP calls
        with (
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", _block_async_outbound),
            patch.object(httpx.HTTPTransport, "handle_request", _block_sync_outbound),
        ):
            resp = await client.post(
                "/api/desktop/v1/diagnostics/bundle",
                headers=owner_headers,
            )

        assert outbound_calls == 0
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("application/zip")

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as archive:
        names = sorted(archive.namelist())
        assert names == ["README.txt", "diagnostic-bundle.json"]
        json_text = archive.read("diagnostic-bundle.json").decode("utf-8")
        readme_text = archive.read("README.txt").decode("utf-8")

    payload = json.loads(json_text)
    assert set(payload.keys()) == DIAGNOSTIC_BUNDLE_TOP_LEVEL_KEYS
    assert payload["schema_version"] == "sv-agent-diagnostic-bundle-v1"
    assert payload["build_id"] == "sha-deadbeef"
    assert all(type(v) is bool for v in payload["config_presence"].values())
    assert payload["config_presence"]["credential_encryption_key_set"] is True
    assert payload["config_presence"]["cos_configured"] is True
    assert payload["attestation"]["proves"]
    assert payload["attestation"]["does_not_prove"]
    assert payload["attestation"]["zero_telemetry_notice"]

    # Tenant isolation: A sees A only, never B.
    codes = {item["code"]: item["count"] for item in payload["error_codes"]}
    assert codes.get("TENANT_A_ONLY_ERROR") == 2
    assert "TENANT_B_ONLY_ERROR" not in codes
    event_types = {item["event_type"] for item in payload["recent_events"]}
    assert "tenant.a.only.event" in event_types
    assert "tenant.b.only.event" not in event_types

    # Whole-ZIP raw string scan for secrets, hostnames, business content, tenant/user IDs.
    combined = json_text + "\n" + readme_text
    forbidden_substrings = (
        fake_fernet,
        fake_cos_id,
        fake_cos_key,
        fake_cos_host,
        fake_redis_pw,
        fake_redis_host,
        fake_write_tok,
        fake_metrics_tok,
        fake_hostname,
        "fake-private-bucket-999",
        "q-ak",
        "q-signature",
        "SIG_DIAG_LEAK_999",
        "SECRET_PRODUCT_CLAIM_XYZ",
        "SECRET_BRIEF_PROMPT_XYZ",
        "TENANT_B_CLAIM_SECRET",
        "TENANT_B_BRIEF_SECRET",
        "TENANT_B_ONLY_ERROR",
        "tenant.b.only.event",
        str(SYNTHETIC_TEST_TENANT_ID),
        str(TENANT_B_ID),
        str(TEST_BILLING_ACCOUNT_ID),
        TEST_USER_ID,
        TEST_IDENTITY_HASH_KEY,
        TEST_RESOURCE_TICKET_SECRET,
    )
    for token in forbidden_substrings:
        assert token not in combined, f"Forbidden value leaked into diagnostic bundle: {token!r}"


async def test_diagnostic_bundle_cleans_temp_zip_on_write_error(
    db_session: AsyncSession,
    tmp_path: Any,
) -> None:
    scratch_tmp = tmp_path / "diag-tmp"
    scratch_tmp.mkdir(parents=True, exist_ok=True)
    old_tempdir = tempfile.tempdir
    tempfile.tempdir = str(scratch_tmp)

    def _boom_writestr(self_zf: zipfile.ZipFile, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("injected diagnostic zip failure")

    try:
        with (
            patch.object(zipfile.ZipFile, "writestr", _boom_writestr),
            pytest.raises(RuntimeError, match="injected diagnostic zip failure"),
        ):
            await DiagnosticBundleService(db_session, settings).export_zip(
                tenant_id=SYNTHETIC_TEST_TENANT_ID
            )
    finally:
        tempfile.tempdir = old_tempdir

    assert list(scratch_tmp.glob("diagnostic-bundle-*.zip")) == []
    assert os.getpid() > 0
