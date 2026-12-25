from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)


async def _setup_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    issuer: LocalTestOidcIssuer,
    *,
    transition_enabled: bool = False,
) -> AsyncClient:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", transition_enabled)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_billing_account_cross_validation_and_discovery(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tenant_a, bill_a = uuid4(), uuid4()
    tenant_b, bill_b = uuid4(), uuid4()
    tenant_susp, bill_susp = uuid4(), uuid4()
    tenant_dis, bill_dis = uuid4(), uuid4()

    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_a,
        billing_account_id=bill_a,
        user_id="usr-acct-a",
        issuer=issuer.issuer,
        subject="sub-acct-a",
        email="acct-a@example.test",
        role="owner",
        hash_key=hash_key,
    )
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_b,
        billing_account_id=bill_b,
        user_id="usr-acct-b",
        issuer=issuer.issuer,
        subject="sub-acct-b",
        email="acct-b@example.test",
        role="owner",
        hash_key=hash_key,
    )
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_susp,
        billing_account_id=bill_susp,
        user_id="usr-acct-a",
        issuer=issuer.issuer,
        subject="sub-acct-a",
        email="acct-a@example.test",
        role="owner",
        tenant_status="suspended",
        hash_key=hash_key,
    )
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_dis,
        billing_account_id=bill_dis,
        user_id="usr-acct-a",
        issuer=issuer.issuer,
        subject="sub-acct-a",
        email="acct-a@example.test",
        role="owner",
        membership_status="disabled",
        hash_key=hash_key,
    )

    tok_a = issuer.sign(sub="sub-acct-a", email="acct-a@example.test")
    async with await _setup_app(db_session, monkeypatch, issuer) as client:
        # identity_only works without X-Billing-Account
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_a}"})
        assert me.status_code == 200
        assert me.json()["user_id"] == "usr-acct-a"

        # bootstrap_discovery lists only active memberships on active tenants
        accounts = await client.get(
            "/api/v1/auth/accounts",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert accounts.status_code == 200
        assert [row["id"] for row in accounts.json()["accounts"]] == [str(bill_a)]

        # Missing & malformed X-Billing-Account -> 400 ACCOUNT_CONTEXT_REQUIRED
        for hdrs in (
            {"Authorization": f"Bearer {tok_a}"},
            {"Authorization": f"Bearer {tok_a}", "X-Billing-Account": "not-a-uuid"},
        ):
            r = await client.get("/api/v1/products", headers=hdrs)
            assert r.status_code == 400
            assert r.json()["code"] == "ACCOUNT_CONTEXT_REQUIRED"

        # Tenant A token with Tenant B billing account -> 403 ACCOUNT_MISMATCH
        cross = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(bill_b)},
        )
        assert cross.status_code == 403
        assert cross.json()["code"] == "ACCOUNT_MISMATCH"

        # Nonexistent billing account -> same 403 ACCOUNT_MISMATCH (no oracle)
        missing = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(uuid4())},
        )
        assert missing.status_code == 403
        assert missing.json()["code"] == "ACCOUNT_MISMATCH"

        # Token claim conflict with header -> 403 ACCOUNT_MISMATCH
        claim_tok = issuer.sign(
            sub="sub-acct-a",
            email="acct-a@example.test",
            extra_claims={"billing_account_id": str(bill_a)},
        )
        conflict = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {claim_tok}", "X-Billing-Account": str(bill_b)},
        )
        assert conflict.status_code == 403
        assert conflict.json()["code"] == "ACCOUNT_MISMATCH"

        # Disabled membership -> 403 ACCOUNT_FORBIDDEN
        dis = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(bill_dis)},
        )
        assert dis.status_code == 403
        assert dis.json()["code"] == "ACCOUNT_FORBIDDEN"

        # Suspended tenant -> 403 ACCOUNT_UNAVAILABLE
        susp = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(bill_susp)},
        )
        assert susp.status_code == 403
        assert susp.json()["code"] == "ACCOUNT_UNAVAILABLE"

        # Matching Tenant A works.
        ok = await client.get(
            "/api/v1/products",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(bill_a)},
        )
        assert ok.status_code == 200


async def test_governance_role_and_d71_transition_flag(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tenant_id, bill_id = uuid4(), uuid4()
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_id,
        billing_account_id=bill_id,
        user_id="usr-member",
        issuer=issuer.issuer,
        subject="sub-member",
        email="member@example.test",
        role="member",
        hash_key=hash_key,
    )
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_id,
        billing_account_id=bill_id,
        user_id="usr-owner",
        issuer=issuer.issuer,
        subject="sub-owner",
        email="owner@example.test",
        role="owner",
        hash_key=hash_key,
    )

    member_tok = issuer.sign(sub="sub-member", email="member@example.test")
    owner_read_tok = issuer.sign(
        sub="sub-owner",
        email="owner@example.test",
        scope="desktop.commerce.read",
    )

    # Default transition OFF: member gets ROLE_FORBIDDEN; owner with read-only scope gets 403.
    async with await _setup_app(
        db_session, monkeypatch, issuer, transition_enabled=False
    ) as client:
        r_role = await client.delete(
            "/api/v1/settings/providers/openai",
            headers={"Authorization": f"Bearer {member_tok}", "X-Billing-Account": str(bill_id)},
        )
        assert r_role.status_code == 403
        assert r_role.json()["code"] == "ROLE_FORBIDDEN"

        r_scope = await client.delete(
            "/api/v1/settings/providers/openai",
            headers={
                "Authorization": f"Bearer {owner_read_tok}",
                "X-Billing-Account": str(bill_id),
            },
        )
        assert r_scope.status_code == 403
        assert r_scope.json()["code"] == "desktop-token-scope-denied"

    # Transition ON: owner with desktop.commerce.read succeeds and writes audit event.
    async with await _setup_app(
        db_session, monkeypatch, issuer, transition_enabled=True
    ) as client:
        r_ok = await client.delete(
            "/api/v1/settings/providers/openai",
            headers={
                "Authorization": f"Bearer {owner_read_tok}",
                "X-Billing-Account": str(bill_id),
            },
        )
        assert r_ok.status_code in {200, 404}
        audit_count = await db_session.scalar(
            text(
                "SELECT COUNT(*) FROM identity_audit_events "
                "WHERE event_type = 'desktop.governance.transition_scope_used'"
            )
        )
        assert audit_count == 1
