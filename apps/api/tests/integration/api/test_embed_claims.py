from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.models import (
    ProductSnapshotRecord,
    ProductSourceRecord,
    ScriptGenerationRecord,
    ScriptVersionRecord,
)
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.api.routes.embed import get_embed_claim_store
from app.application.embed_claims import (
    _CONSUMED_PREFIX,
    _KEY_PREFIX,
    InMemoryEmbedClaimStore,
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

OTHER_TENANT_ID = UUID("99999999-9999-4999-8999-999999999999")
OTHER_BILLING_ACCOUNT_ID = UUID("88888888-8888-4888-8888-888888888888")
OTHER_USER_ID = "embed-other-user"
OTHER_SUB = "sub-embed-other-user"
OTHER_EMAIL = "other-embed@example.com"


async def _configure_embed_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    issuer: LocalTestOidcIssuer,
) -> tuple[Any, InMemoryEmbedClaimStore, dict[str, str], dict[str, str]]:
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
            tenant_id=OTHER_TENANT_ID,
            billing_account_id=OTHER_BILLING_ACCOUNT_ID,
            user_id=OTHER_USER_ID,
            issuer=issuer.issuer,
            subject=OTHER_SUB,
            email=OTHER_EMAIL,
            role="owner",
            hash_key=hash_key,
        )
        await seed_session.commit()

    store = InMemoryEmbedClaimStore()
    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_embed_claim_store] = lambda: store

    owner_token = issuer.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)
    other_token = issuer.sign(sub=OTHER_SUB, email=OTHER_EMAIL, email_verified=True)
    owner_headers = {
        "Authorization": f"Bearer {owner_token}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    other_headers = {
        "Authorization": f"Bearer {other_token}",
        "X-Billing-Account": str(OTHER_BILLING_ACCOUNT_ID),
    }
    return app, store, owner_headers, other_headers


async def _seed_embed_resources(
    db_session: AsyncSession,
    *,
    tenant_id: UUID,
) -> tuple[UUID, UUID, UUID, UUID]:
    now = datetime.now(UTC)
    project_id = uuid4()
    source_id = uuid4()
    snapshot_id = uuid4()
    script_id = uuid4()
    control_id = uuid4()
    variant_id = uuid4()
    with tenant_scope(tenant_id):
        repo = VideoProjectRepository(db_session, tenant_id=tenant_id)
        project = VideoProject.create(
            scene=SceneKey.S1_PRODUCT_DIRECT,
            title=f"Embed Project {tenant_id}",
            brief={
                "product_name": "Bottle Warmer",
                "selling_points": ["fast heating"],
                "usage_scene": "night feed",
                "tone": "calm",
                "duration_seconds": 5,
            },
            fact_binding_mode=FactBindingMode.LEGACY_UNBOUND,
        )
        from dataclasses import replace

        await repo.add(replace(project, id=project_id, created_at=now, updated_at=now))
        db_session.add(
            ProductSourceRecord(
                id=source_id,
                tenant_id=tenant_id,
                source_type="manual",
                source_url=None,
                retrieved_at=now,
                content_digest="a" * 64,
                raw_payload={"title": "Embed Product"},
                parse_status="parsed",
                error_code=None,
            )
        )
        await db_session.flush()
        db_session.add(
            ProductSnapshotRecord(
                id=snapshot_id,
                source_id=source_id,
                title="Embed Product",
                description="Spec",
                category_path=[],
                images=[],
                price_amount=Decimal("10.00"),
                price_currency="USD",
                canonical_digest="b" * 64,
                created_at=now,
            )
        )
        await db_session.flush()
        db_session.add(
            ScriptGenerationRecord(
                id=script_id,
                snapshot_id=snapshot_id,
                selected_fact_ids=[],
                excluded_fact_ids=[],
                configuration={},
                pattern_key="problem_solution",
                pattern_version="v1",
                provider="deterministic",
                model="deterministic-v1",
                prompt_contract_version="v1",
                input_digest="c" * 64,
                created_at=now,
            )
        )
        await db_session.flush()
        for vid in (control_id, variant_id):
            db_session.add(
                ScriptVersionRecord(
                    id=vid,
                    generation_id=script_id,
                    parent_version_id=None,
                    draft={},
                    validation_report={},
                    created_at=now,
                )
            )
        await db_session.flush()
    return project_id, script_id, control_id, variant_id


async def test_embed_claim_mint_and_one_time_resolve_via_desktop_alias(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    app, _store, owner_headers, other_headers = await _configure_embed_app(
        db_session, monkeypatch, issuer
    )
    project_id, _, _, _ = await _seed_embed_resources(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated request rejected.
        unauth = await client.post(
            "/api/desktop/v1/embed/claims",
            json={"subworkbench": "review", "project_id": str(project_id)},
        )
        assert unauth.status_code == 401

        # Mint claim.
        mint_resp = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "review", "project_id": str(project_id), "ttl_seconds": 120},
        )
        assert mint_resp.status_code == 201, mint_resp.text
        minted = mint_resp.json()
        matter_ref = minted["matter_ref"]
        assert matter_ref.startswith("mr_")
        assert minted["subworkbench"] == "review"
        assert minted["embed_path"] == f"/embed/review?matter_ref={matter_ref}"
        assert "token" not in minted["embed_path"]
        assert "ticket" not in minted["embed_path"]

        # Cross-tenant resolve returns 404 and does NOT consume the owner's claim.
        cross = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=other_headers,
            json={"subworkbench": "review"},
        )
        assert cross.status_code == 404
        assert cross.json()["error"]["code"] == "NOT_FOUND"
        assert cross.json()["error"]["reason_code"] == "EMBED_CLAIM_NOT_FOUND"

        # Mismatched subworkbench returns 403 and does NOT consume the claim.
        mismatch = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=owner_headers,
            json={"subworkbench": "media-upload"},
        )
        assert mismatch.status_code == 403
        assert mismatch.json()["error"]["code"] == "FORBIDDEN"
        assert mismatch.json()["error"]["reason_code"] == "EMBED_SUBWORKBENCH_MISMATCH"

        # First valid resolve succeeds.
        resolved = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=owner_headers,
            json={"subworkbench": "review"},
        )
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["matter_ref"] == matter_ref
        assert body["subworkbench"] == "review"
        assert body["project_id"] == str(project_id)

        # Second resolve returns 410 Gone (already consumed).
        repeat = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=owner_headers,
            json={"subworkbench": "review"},
        )
        assert repeat.status_code == 410
        assert repeat.json()["error"]["code"] == "CLAIM_TICKET_EXPIRED"
        assert repeat.json()["error"]["reason_code"] == "EMBED_CLAIM_EXPIRED"


async def test_embed_claim_rejects_invalid_subworkbench_and_missing_refs(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    app, _store, owner_headers, _other_headers = await _configure_embed_app(
        db_session, monkeypatch, issuer
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        bad_sub = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "billing", "project_id": str(uuid4())},
        )
        assert bad_sub.status_code == 422

        missing_diff = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "timeline-diff", "script_id": str(uuid4())},
        )
        assert missing_diff.status_code == 422

        # timeline-diff succeeds when all 3 refs exist in the caller's tenant.
        _proj_id, script_id, control_id, variant_id = await _seed_embed_resources(
            db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
        )
        ok_diff = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={
                "subworkbench": "timeline-diff",
                "script_id": str(script_id),
                "control_version_id": str(control_id),
                "variant_version_id": str(variant_id),
            },
        )
        assert ok_diff.status_code == 201, ok_diff.text
        matter_ref = ok_diff.json()["matter_ref"]

        bad_resolve_sub = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=owner_headers,
            json={"subworkbench": "billing"},
        )
        assert bad_resolve_sub.status_code == 422

        resolved = await client.post(
            f"/api/desktop/v1/embed/claims/{matter_ref}/resolve",
            headers=owner_headers,
            json={"subworkbench": "timeline-diff"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["script_id"] == str(script_id)
        assert resolved.json()["control_version_id"] == str(control_id)
        assert resolved.json()["variant_version_id"] == str(variant_id)


async def test_embed_claim_mint_rejects_missing_and_cross_tenant_resources_and_uses_rem_prefix(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # CF-06: Redis key prefixes standardized to rem:
    assert _KEY_PREFIX == "rem:embed-claim:"
    assert _CONSUMED_PREFIX == "rem:embed-claim-consumed:"

    issuer = LocalTestOidcIssuer()
    app, _store, owner_headers, _other_headers = await _configure_embed_app(
        db_session, monkeypatch, issuer
    )
    other_proj, other_script, other_ctrl, other_var = await _seed_embed_resources(
        db_session, tenant_id=OTHER_TENANT_ID
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        missing_proj_resp = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "review", "project_id": str(uuid4())},
        )
        cross_proj_resp = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "review", "project_id": str(other_proj)},
        )
        assert missing_proj_resp.status_code == 404
        assert cross_proj_resp.status_code == 404
        missing_body = dict(missing_proj_resp.json())
        cross_body = dict(cross_proj_resp.json())
        missing_body.pop("request_id", None)
        cross_body.pop("request_id", None)
        assert missing_body == cross_body

        cross_upload = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={"subworkbench": "media-upload", "project_id": str(other_proj)},
        )
        assert cross_upload.status_code == 404

        missing_diff = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={
                "subworkbench": "timeline-diff",
                "script_id": str(uuid4()),
                "control_version_id": str(uuid4()),
                "variant_version_id": str(uuid4()),
            },
        )
        cross_diff = await client.post(
            "/api/desktop/v1/embed/claims",
            headers=owner_headers,
            json={
                "subworkbench": "timeline-diff",
                "script_id": str(other_script),
                "control_version_id": str(other_ctrl),
                "variant_version_id": str(other_var),
            },
        )
        assert missing_diff.status_code == 404
        assert cross_diff.status_code == 404
