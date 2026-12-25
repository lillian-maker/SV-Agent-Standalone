from __future__ import annotations

import time
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.domain.identity.hashing import (
    hash_email,
    hash_subject_lookup,
    sha256_subject_audit_hash,
)
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)


async def _setup(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    issuer: LocalTestOidcIssuer,
) -> tuple[AsyncClient, InMemoryProvisioningRateLimiter]:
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
    limiter = InMemoryProvisioningRateLimiter()
    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = limiter
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test"), limiter


async def test_instant_session_revocation_rejects_very_next_request(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tid, bid = uuid4(), uuid4()
    await seed_bearer_identity(
        db_session,
        tenant_id=tid,
        billing_account_id=bid,
        user_id="usr-revoke",
        issuer=issuer.issuer,
        subject="sub-revoke",
        email="revoke@example.test",
        hash_key=hash_key,
    )
    tok1 = issuer.sign(sub="sub-revoke", email="revoke@example.test", jti="jti-1")
    tok2 = issuer.sign(sub="sub-revoke", email="revoke@example.test", jti="jti-2")

    client, _ = await _setup(db_session, monkeypatch, issuer)
    async with client:
        # Before revocation: both tokens work.
        assert (
            await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok1}"})
        ).status_code == 200
        # Revoke only tok1.
        rev = await client.post(
            "/api/v1/auth/sessions/revoke",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"revoke_all": False, "reason": "logout"},
        )
        assert rev.status_code == 200
        # Very next request with tok1 is rejected immediately (0ms cache window).
        next_tok1 = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert next_tok1.status_code == 401
        assert next_tok1.json()["code"] == "desktop-token-revoked"
        # tok2 still works until revoke_all.
        assert (
            await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok2}"})
        ).status_code == 200
        rev_all = await client.post(
            "/api/v1/auth/sessions/revoke",
            headers={"Authorization": f"Bearer {tok2}"},
            json={"revoke_all": True, "reason": "security_kick"},
        )
        assert rev_all.status_code == 200
        next_tok2 = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tok2}"},
        )
        assert next_tok2.status_code == 401
        assert next_tok2.json()["code"] == "desktop-token-revoked"


async def test_account_deletion_tombstone_ignores_iat_and_forbids_resurrection(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tid, bid = uuid4(), uuid4()
    raw_sub = "sub-erase-target"
    raw_email = "erase@example.test"
    await seed_bearer_identity(
        db_session,
        tenant_id=tid,
        billing_account_id=bid,
        user_id="usr-erase",
        issuer=issuer.issuer,
        subject=raw_sub,
        email=raw_email,
        hash_key=hash_key,
    )
    old_tok = issuer.sign(sub=raw_sub, email=raw_email, iat=int(time.time()) - 10)
    client, _ = await _setup(db_session, monkeypatch, issuer)
    async with client:
        deleted = await client.post(
            "/api/v1/auth/account/delete",
            headers={"Authorization": f"Bearer {old_tok}"},
        )
        assert deleted.status_code == 200
        assert deleted.json()["reason"] == "account_deleted"

        # Old JWT rejected with reason="account_deleted".
        after_old = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {old_tok}"},
        )
        assert after_old.status_code == 401
        assert after_old.json()["code"] == "desktop-token-revoked"
        assert after_old.json()["reason"] == "account_deleted"

        # Newly minted JWT with FUTURE iat for same (iss, sub) still rejected (ignores_iat).
        fresh_tok = issuer.sign(sub=raw_sub, email=raw_email, iat=int(time.time()) + 30)
        after_fresh = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {fresh_tok}"},
        )
        assert after_fresh.status_code == 401
        assert after_fresh.json()["code"] == "desktop-token-revoked"
        assert after_fresh.json()["reason"] == "account_deleted"

        # Ghost resurrection via new sub + same verified email also blocked.
        ghost_tok = issuer.sign(sub="sub-new-ghost", email=raw_email, email_verified=True)
        after_ghost = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {ghost_tok}"},
        )
        assert after_ghost.status_code == 401
        assert after_ghost.json()["code"] == "desktop-token-revoked"
        assert after_ghost.json()["reason"] == "account_deleted"

    # Verify tombstone uses keyed HMAC-SHA256 for subject_hash/email_hash (NOT bare SHA-256).
    tomb = (
        await db_session.execute(
            text(
                "SELECT subject_hash, email_hash FROM account_deletion_tombstones "
                "WHERE user_id = 'usr-erase'"
            )
        )
    ).one()
    assert tomb.subject_hash == hash_subject_lookup(hash_key, issuer.issuer, raw_sub)
    assert tomb.email_hash == hash_email(hash_key, raw_email)


async def test_d69_silent_provisioning_phone_only_rate_limit_and_audit_hashes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    client, _ = await _setup(db_session, monkeypatch, issuer)

    async with client:
        # 1. Phone-only verified (email_verified=false) -> 403 desktop-account-not-linked
        phone_only = issuer.sign(
            sub="sub-phone-only",
            email=None,
            email_verified=False,
            phone_number="+8613800138001",
            phone_number_verified=True,
        )
        r_phone = await client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {phone_only}",
                "X-Device-Fingerprint": "dev-1",
            },
        )
        assert r_phone.status_code == 403
        assert r_phone.json()["code"] == "desktop-account-not-linked"

        # 2. Verified email silently provisions personal Tenant + Membership + IdentityUser
        raw_sub = "sub-brand-new-seller"
        verified_tok = issuer.sign(
            sub=raw_sub,
            email="new.seller@example.test",
            email_verified=True,
            phone_number="+8613800138002",
            phone_number_verified=True,
        )
        r_prov = await client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {verified_tok}",
                "X-Device-Fingerprint": "dev-1",
            },
        )
        assert r_prov.status_code == 200
        # Subsequent linked read does NOT consume rate-limit quota (device limit is 2/day).
        for _ in range(5):
            r_read = await client.get(
                "/api/v1/auth/me",
                headers={
                    "Authorization": f"Bearer {verified_tok}",
                    "X-Device-Fingerprint": "dev-1",
                },
            )
            assert r_read.status_code == 200

        # 3. Third unlinked attempt from same device hits 429 PROVISIONING_RATE_LIMITED + Retry-After
        third_unlinked = issuer.sign(
            sub="sub-third-unlinked",
            email="third@example.test",
            email_verified=True,
        )
        r_429 = await client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {third_unlinked}",
                "X-Device-Fingerprint": "dev-1",
            },
        )
        assert r_429.status_code == 429
        assert r_429.json()["code"] == "PROVISIONING_RATE_LIMITED"
        assert int(r_429.headers["retry-after"]) >= 1

    # Verify audit event privacy & hash algorithm:
    # - sub_hash is bare SHA-256 per desktop-identity-provisioning-v1.md:L82
    # - no raw subject or email stored in audit row
    audit = (
        await db_session.execute(
            text(
                "SELECT event_type, sub_hash, ip_hash, device_hash, ua_hash "
                "FROM identity_audit_events WHERE event_type = 'desktop.identity.auto_provisioned'"
            )
        )
    ).one()
    assert audit.sub_hash == sha256_subject_audit_hash(raw_sub)
    assert raw_sub not in audit.sub_hash
    assert audit.device_hash != "dev-1"
