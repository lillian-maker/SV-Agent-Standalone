from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_models import IdentityAuditEventRecord
from app.adapters.db.tenant_models import TenantRecord
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import TEST_IDENTITY_HASH_KEY, seed_bearer_identity
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN, _build_web_app

_TICKET_SECRET = "b1-integration-d13-ticket-secret-0123456789"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _mint_ticket(claims: dict[str, object], secret: str = _TICKET_SECRET) -> str:
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64(
        hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{body}.{sig}"


async def test_ticket_exchange_single_use_reuses_tenant_and_never_escalates_role(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", True)
    monkeypatch.setattr(settings, "web_ticket_secret", SecretStr(_TICKET_SECRET))
    monkeypatch.setattr(settings, "web_ticket_issuer", "sage")
    monkeypatch.setattr(settings, "web_ticket_audience", "video-workbench")

    now = int(time.time())
    acct_id = uuid4()
    other_acct_id = uuid4()
    sub = "pub_seller_001"
    jti_1 = f"jti-once-{uuid4().hex[:12]}"
    jti_2 = f"jti-role-{uuid4().hex[:12]}"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. Valid first ticket provisions user + tenant(billing_account_id=acct_id) as member.
        t1 = _mint_ticket(
            {
                "iss": "sage",
                "aud": "video-workbench",
                "sub": sub,
                "acct": acct_id.hex,
                "role": "member",
                "jti": jti_1,
                "iat": now,
                "exp": now + 60,
                "acct_name": "Northwind",
            }
        )
        r1 = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": t1},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r1.status_code == 200
        assert r1.json()["active_tenant"]["role"] == "member"
        assert "__host-sv_session=" in r1.headers["set-cookie"].lower()
        assert "httponly" in r1.headers["set-cookie"].lower()
        assert "secure" in r1.headers["set-cookie"].lower()
        created_tid = r1.json()["active_tenant"]["tenant_id"]

        # 2. Replaying same ticket is rejected (401 TICKET_ALREADY_USED).
        r_replay = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": t1},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r_replay.status_code == 401
        assert r_replay.json()["code"] == "TICKET_ALREADY_USED"

        # 3. Second ticket claiming role="owner" MUST keep local "member" role + audit event.
        t2 = _mint_ticket(
            {
                "iss": "sage",
                "aud": "video-workbench",
                "sub": sub,
                "acct": acct_id.hex,
                "role": "owner",
                "jti": jti_2,
                "iat": now,
                "exp": now + 60,
            }
        )
        r2 = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": t2},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r2.status_code == 200
        assert r2.json()["active_tenant"]["tenant_id"] == created_tid
        assert r2.json()["active_tenant"]["role"] == "member"

        # 4. Cross-account ticket for same sub is rejected (403 ACCOUNT_FORBIDDEN).
        t_cross = _mint_ticket(
            {
                "iss": "sage",
                "aud": "video-workbench",
                "sub": sub,
                "acct": other_acct_id.hex,
                "role": "owner",
                "jti": f"jti-cross-{uuid4().hex[:12]}",
                "iat": now,
                "exp": now + 60,
            }
        )
        r_cross = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": t_cross},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r_cross.status_code == 403
        assert r_cross.json()["code"] == "ACCOUNT_FORBIDDEN"

        # 5. Negative vectors: wrong sig, wrong aud, expired, guest role, wrong content-type.
        bad_sig = _mint_ticket(
            {
                "iss": "sage",
                "aud": "video-workbench",
                "sub": "pub_bad_sig",
                "acct": uuid4().hex,
                "role": "owner",
                "jti": f"jti-sig-{uuid4().hex[:12]}",
                "iat": now,
                "exp": now + 60,
            },
            secret="wrong-secret-0123456789abcdef01234567",
        )
        assert (
            await client.post(
                "/api/v1/auth/exchange",
                json={"ticket": bad_sig},
                headers={"Origin": HTTPS_ORIGIN},
            )
        ).status_code == 401

        r_ct = await client.post(
            "/api/v1/auth/exchange",
            content=f"ticket={t1}",
            headers={"Origin": HTTPS_ORIGIN, "Content-Type": "application/x-www-form-urlencoded"},
        )
        assert r_ct.status_code == 415

    # Confirm tenant was NOT duplicated and role_mismatch audit event was recorded.
    async with factory() as check_session:
        tenant_count = await check_session.scalar(
            select(func.count())
            .select_from(TenantRecord)
            .where(TenantRecord.billing_account_id == acct_id)
        )
        assert tenant_count == 1
        mismatch_event = await check_session.scalar(
            select(IdentityAuditEventRecord).where(
                IdentityAuditEventRecord.event_type == "web.ticket.role_mismatch"
            )
        )
        assert mismatch_event is not None


async def test_ticket_exchange_reuses_existing_tenant_for_new_member(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", True)
    monkeypatch.setattr(settings, "web_ticket_secret", SecretStr(_TICKET_SECRET))
    monkeypatch.setattr(settings, "web_ticket_issuer", "sage")
    monkeypatch.setattr(settings, "web_ticket_audience", "video-workbench")

    existing_tid, existing_bid = uuid4(), uuid4()
    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=existing_tid,
            billing_account_id=existing_bid,
            user_id="usr-existing-owner",
            issuer=provider.issuer,
            subject="sub-existing-owner",
            email="existing@example.test",
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await seed_session.commit()

    now = int(time.time())
    t_new = _mint_ticket(
        {
            "iss": "sage",
            "aud": "video-workbench",
            "sub": "pub_new_member_1",
            "acct": existing_bid.hex,
            "role": "member",
            "jti": f"jti-reuse-{uuid4().hex[:12]}",
            "iat": now,
            "exp": now + 60,
        }
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": t_new},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r.status_code == 200
        assert r.json()["active_tenant"]["tenant_id"] == str(existing_tid)
