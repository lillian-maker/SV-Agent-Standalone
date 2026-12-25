from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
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


def _cookie_name(path: str) -> str:
    return f"sv_rt_{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


def _forge_v2_ticket(path: str, tenant_id: str, secret: str) -> str:
    exp = int(time.time()) + 120
    key = hmac.new(secret.encode(), b"sv-agent:resource-ticket:v2", hashlib.sha256).digest()
    digest = hashlib.sha256(path.encode()).hexdigest()
    payload = f"v2.{exp}.abc.{tenant_id}.{digest}"
    sig = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


async def test_v3_resource_tickets_block_v2_cross_tenant_cross_resource_and_revoked(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tenant_a, bill_a = uuid4(), uuid4()
    tenant_b, bill_b = uuid4(), uuid4()

    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_a,
        billing_account_id=bill_a,
        user_id="usr-rt-a",
        issuer=issuer.issuer,
        subject="sub-rt-a",
        email="rt-a@example.test",
        hash_key=hash_key,
    )
    await seed_bearer_identity(
        db_session,
        tenant_id=tenant_b,
        billing_account_id=bill_b,
        user_id="usr-rt-b",
        issuer=issuer.issuer,
        subject="sub-rt-b",
        email="rt-b@example.test",
        hash_key=hash_key,
    )

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    dir_a = tmp_path / "tenants" / str(tenant_a) / "motion-references"
    dir_b = tmp_path / "tenants" / str(tenant_b) / "motion-references"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    (dir_a / "a1.mp4").write_bytes(b"video-a1")
    (dir_a / "a2.mp4").write_bytes(b"video-a2")
    (dir_b / "b1.mp4").write_bytes(b"video-b1")

    path_a1 = "/api/v1/video-projects/motion-references/a1.mp4"
    path_a2 = "/api/v1/video-projects/motion-references/a2.mp4"
    path_b1 = "/api/v1/video-projects/motion-references/b1.mp4"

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
    tok_a = issuer.sign(sub="sub-rt-a", email="rt-a@example.test", jti="jti-rt-a")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        mint = await client.post(
            "/api/v1/auth/resource-tickets",
            headers={"Authorization": f"Bearer {tok_a}", "X-Billing-Account": str(bill_a)},
            json={"resource_path": path_a1},
        )
        assert mint.status_code == 200
        cookie_val = mint.cookies.get(_cookie_name(path_a1))
        assert cookie_val is not None and cookie_val.startswith("v3.")

        # Headerless browser load succeeds for authorized resource.
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={_cookie_name(path_a1): cookie_val},
        ) as browser:
            ok = await browser.get(path_a1)
            assert ok.status_code == 200
            assert ok.content == b"video-a1"

            # Cross-resource reuse rejected (403 RESOURCE_TICKET_SCOPE_MISMATCH).
            cross_res = await browser.get(path_a2)
            assert cross_res.status_code == 403
            assert cross_res.json()["code"] == "RESOURCE_TICKET_SCOPE_MISMATCH"

            # Cross-tenant resource reuse rejected (403 scope mismatch, never leaks b1).
            cross_tenant = await browser.get(path_b1)
            assert cross_tenant.status_code == 403
            assert cross_tenant.content != b"video-b1"

        # Legacy v2 ticket rejected (401 RESOURCE_TICKET_INVALID).
        v2_cookie = _forge_v2_ticket(path_a1, str(tenant_a), TEST_RESOURCE_TICKET_SECRET)
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={_cookie_name(path_a1): v2_cookie},
        ) as legacy_browser:
            res_v2 = await legacy_browser.get(path_a1)
            assert res_v2.status_code == 401
            assert res_v2.json()["code"] == "RESOURCE_TICKET_INVALID"

        # Revoke Bearer session -> existing v3 cookie ticket immediately fails!
        rev = await client.post(
            "/api/v1/auth/sessions/revoke",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"revoke_all": False, "reason": "logout"},
        )
        assert rev.status_code == 200

        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={_cookie_name(path_a1): cookie_val},
        ) as revoked_browser:
            res_rev = await revoked_browser.get(path_a1)
            assert res_rev.status_code == 401
            assert res_rev.json()["code"] == "desktop-token-revoked"
