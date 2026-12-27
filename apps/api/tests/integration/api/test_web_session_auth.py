from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.identity_models import IdentityAuditEventRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.web_session_models import WebSessionRecord
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.adapters.identity.web_rate_limiter import InMemoryWebAuthRateLimiter
from app.domain.identity.web_session import (
    WEB_OIDC_TX_COOKIE_NAME,
    WEB_SESSION_COOKIE_NAME,
    hash_web_session_id,
)
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
    seed_bearer_identity,
)

HTTPS_ORIGIN = "https://video.sagegogo.com"
WEB_SESSION_SECRET = "b1-test-web-session-secret-0123456789abcdef"


async def _build_web_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    provider: LocalTestWebOidcProvider,
    *,
    enabled: bool = True,
    idle_ttl: int = 28800,
    abs_ttl: int = 86400,
    max_concurrent: int = 5,
    end_session_endpoint: str | None = None,
) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET)
    )
    monkeypatch.setattr(settings, "sage_web_auth_enabled", enabled)
    monkeypatch.setattr(settings, "sage_web_oidc_public_client", False)
    monkeypatch.setattr(settings, "sage_web_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings, "sage_web_oidc_auth_endpoint", provider.auth_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_token_endpoint", provider.token_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings, "sage_web_oidc_end_session_endpoint", end_session_endpoint)
    monkeypatch.setattr(settings, "sage_web_oidc_client_id", provider.client_id)
    monkeypatch.setattr(
        settings, "sage_web_oidc_client_secret", SecretStr(provider.client_secret)
    )
    monkeypatch.setattr(settings, "sage_web_oidc_audience", provider.audience)
    monkeypatch.setattr(settings, "sage_web_oidc_redirect_uri", provider.redirect_uri)
    monkeypatch.setattr(settings, "web_session_secret", SecretStr(WEB_SESSION_SECRET))
    monkeypatch.setattr(settings, "web_session_secret_previous", None)
    monkeypatch.setattr(settings, "web_session_idle_ttl_seconds", idle_ttl)
    monkeypatch.setattr(settings, "web_session_absolute_ttl_seconds", abs_ttl)
    monkeypatch.setattr(settings, "web_session_max_concurrent", max_concurrent)
    monkeypatch.setattr(settings, "web_allowed_origins", HTTPS_ORIGIN)
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", False)

    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    app = create_app()
    app.state.web_jwks_client = provider.build_jwks_client()
    app.state.web_oidc_token_client = provider.build_token_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()
    app.state.web_auth_rate_limiter = InMemoryWebAuthRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    return app, factory


async def _complete_login(
    client: AsyncClient,
    provider: LocalTestWebOidcProvider,
    *,
    sub: str = "sub-web-e2e-1",
    email: str = "seller@example.test",
    return_to: str = "/projects",
    override_nonce: str | None = None,
) -> tuple[str, str, str]:
    # Ensure stale tx cookie from previous negative vector never collides.
    client.cookies.delete(WEB_OIDC_TX_COOKIE_NAME)
    login_resp = await client.get(
        "/api/v1/auth/login",
        params={"return_to": return_to},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    assert "secure" in login_resp.headers["set-cookie"].lower()
    assert "httponly" in login_resp.headers["set-cookie"].lower()
    assert "samesite=lax" in login_resp.headers["set-cookie"].lower()
    assert "domain=" not in login_resp.headers["set-cookie"].lower()

    params = parse_qs(urlsplit(login_resp.headers["location"]).query)
    state = params["state"][0]
    nonce = override_nonce if override_nonce is not None else params["nonce"][0]
    challenge = params["code_challenge"][0]
    code = provider.authorize(
        sub=sub,
        nonce=nonce,
        code_challenge=challenge,
        email=email,
        name="Lin Xiao",
    )
    return code, state, nonce


async def test_web_login_callback_session_protected_api_and_logout_e2e(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(
        db_session,
        monkeypatch,
        provider,
        end_session_endpoint=provider.end_session_endpoint,
    )
    caplog.set_level(logging.INFO)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # Pre-seed an attacker fixation cookie value to prove login rotates SID.
        client.cookies.set(WEB_SESSION_COOKIE_NAME, "attacker-fixed-sid-value")
        code, state, _nonce = await _complete_login(client, provider)

        cb_resp = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        assert cb_resp.status_code == 302
        assert cb_resp.headers["location"] == "/projects"
        set_cookie_hdr = cb_resp.headers["set-cookie"].lower()
        assert "__host-sv_session=" in set_cookie_hdr
        assert "httponly" in set_cookie_hdr
        assert "secure" in set_cookie_hdr
        assert "samesite=lax" in set_cookie_hdr
        assert "path=/" in set_cookie_hdr
        assert "domain=" not in set_cookie_hdr

        new_sid = cb_resp.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert new_sid and new_sid != "attacker-fixed-sid-value"
        # Ensure raw SID never appears in response headers outside Set-Cookie or logs.
        for hdr_name, hdr_val in cb_resp.headers.items():
            if hdr_name.lower() != "set-cookie":
                assert new_sid not in hdr_val
        assert "should-never-be-stored-or-logged" not in cb_resp.text

        # Session read works without desktop version headers.
        sess_resp = await client.get("/api/v1/auth/session")
        assert sess_resp.status_code == 200
        sess_data = sess_resp.json()
        assert sess_data["email_masked"] == "s***@example.test"
        assert sess_data["expires_at"].endswith("Z")
        assert sess_data["active_tenant"]["role"] == "owner"

        # Protected B1 reusable route works via web session (skips old desktop version header).
        prod_opts = await client.get(
            "/api/v1/media-assets/products",
            headers={"X-Sage-Desktop-Version": "0.1.0"},
        )
        assert prod_opts.status_code == 200

        # Fetch CSRF token and logout cleanly.
        csrf_resp = await client.get("/api/v1/auth/csrf")
        assert csrf_resp.status_code == 200
        csrf_token = csrf_resp.json()["csrf_token"]

        logout_resp = await client.post(
            "/api/v1/auth/logout",
            json={"all_devices": False},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert logout_resp.status_code == 200
        assert logout_resp.json() == {
            "logged_out": True,
            "redirect_url": provider.end_session_endpoint,
        }

        # Reusing revoked cookie immediately returns 401 WEB_SESSION_REVOKED.
        after = await client.get(
            "/api/v1/auth/session",
            cookies={WEB_SESSION_COOKIE_NAME: new_sid},
        )
        assert after.status_code == 401
        assert after.json()["code"] == "WEB_SESSION_REVOKED"

        # Automated leak scan on captured SERVER logs (excluding httpx test client URL logs)
        # and DB hash-only storage.
        combined_logs = "\n".join(
            rec.getMessage() for rec in caplog.records if rec.name != "httpx"
        )
        assert new_sid not in combined_logs
        assert csrf_token not in combined_logs
        assert code not in combined_logs
        assert "should-never-be-stored-or-logged" not in combined_logs

    async with factory() as check_session:
        expected_hash = hash_web_session_id(WEB_SESSION_SECRET.encode("utf-8"), new_sid)
        row = await check_session.scalar(
            select(WebSessionRecord).where(WebSessionRecord.session_id_hash == expected_hash)
        )
        assert row is not None
        assert row.revoked_at is not None
        events = list(
            await check_session.scalars(
                select(IdentityAuditEventRecord).where(
                    IdentityAuditEventRecord.event_type.in_(
                        ["web.session.login_succeeded", "web.session.logged_out"]
                    )
                )
            )
        )
        assert {e.event_type for e in events} == {
            "web.session.login_succeeded",
            "web.session.logged_out",
        }


@pytest.mark.parametrize(
    "bad_return_to",
    [
        "https://evil.example/phish",
        "//evil.example/phish",
        "/%2f/evil.example/phish",
    ],
)
async def test_login_rejects_external_return_to_and_plain_http(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    bad_return_to: str,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        resp = await client.get(
            "/api/v1/auth/login",
            params={"return_to": bad_return_to},
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_RETURN_TO"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        resp_http = await client.get("/api/v1/auth/login", follow_redirects=False)
        assert resp_http.status_code == 400
        assert resp_http.json()["code"] == "HTTPS_REQUIRED"


async def test_oidc_negative_vectors_state_nonce_replay_sig_iss_aud_exp(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    now = int(time.time())

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. State mismatch
        code, _state, _nonce = await _complete_login(client, provider)
        r_state = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": "wrong-state"}
        )
        assert r_state.status_code == 401
        assert r_state.json()["code"] == "OIDC_STATE_MISMATCH"

        # 2. Nonce mismatch
        code, state, _nonce = await _complete_login(client, provider, override_nonce="wrong-nonce")
        r_nonce = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}
        )
        assert r_nonce.status_code == 401
        assert r_nonce.json()["code"] == "OIDC_NONCE_MISMATCH"

        # 3. Authorization code replay
        code, state, _nonce = await _complete_login(client, provider)
        tx_cookie = client.cookies.get(WEB_OIDC_TX_COOKIE_NAME)
        assert tx_cookie
        r_first = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert r_first.status_code == 302
        client.cookies.set(WEB_OIDC_TX_COOKIE_NAME, tx_cookie)
        r_replay = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert r_replay.status_code == 401
        assert r_replay.json()["code"] == "OIDC_CODE_EXCHANGE_FAILED"

        # 4. Bad signature, wrong issuer, wrong audience, expired ID token
        for override in (
            {"key": provider.oidc.wrong_rsa_key, "kid": provider.oidc.rsa_kid},
            {"iss": "https://evil.example/oidc"},
            {"aud": "wrong-audience"},
            {"exp": now - 120},
        ):
            provider.next_id_token_override = override
            code, state, _nonce = await _complete_login(client, provider)
            r_bad = await client.get(
                "/api/v1/auth/callback",
                params={"code": code, "state": state},
                follow_redirects=False,
            )
            assert r_bad.status_code == 401
            assert r_bad.json()["code"] == "OIDC_TOKEN_INVALID"
        provider.next_id_token_override = {}


async def test_session_timeouts_concurrency_cap_and_tenant_switch_rotation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider, max_concurrent=2)
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    tenant_a, bill_a = uuid4(), uuid4()
    tenant_b, bill_b = uuid4(), uuid4()
    tenant_other, bill_other = uuid4(), uuid4()

    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_a,
            billing_account_id=bill_a,
            user_id="usr-multi-web",
            issuer=provider.issuer,
            subject="sub-multi-web",
            email="multi@example.test",
            role="owner",
            hash_key=hash_key,
            tenant_name="Workspace A",
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_b,
            billing_account_id=bill_b,
            user_id="usr-multi-web",
            issuer=provider.issuer,
            subject="sub-multi-web",
            email="multi@example.test",
            role="admin",
            hash_key=hash_key,
            tenant_name="Workspace B",
        )
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_other,
            billing_account_id=bill_other,
            user_id="usr-stranger",
            issuer=provider.issuer,
            subject="sub-stranger",
            email="stranger@example.test",
            role="owner",
            hash_key=hash_key,
            tenant_name="Stranger Workspace",
        )
        await seed_session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        sids: list[str] = []
        for _ in range(3):
            code, state, _nonce = await _complete_login(
                client, provider, sub="sub-multi-web", email="multi@example.test"
            )
            r = await client.get(
                "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
            )
            assert r.status_code == 302
            sid = r.cookies.get(WEB_SESSION_COOKIE_NAME)
            assert sid
            sids.append(sid)

        # Concurrency cap=2 evicted the oldest session (sids[0]).
        r_evicted = await client.get(
            "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: sids[0]}
        )
        assert r_evicted.status_code == 401
        assert r_evicted.json()["code"] == "WEB_SESSION_REVOKED"

        # Active session ignores forged X-Billing-Account header pointing to stranger tenant.
        active_sid = sids[-1]
        r_sess = await client.get(
            "/api/v1/auth/session",
            cookies={WEB_SESSION_COOKIE_NAME: active_sid},
            headers={"X-Billing-Account": str(bill_other)},
        )
        assert r_sess.status_code == 200
        initial_tid = r_sess.json()["active_tenant"]["tenant_id"]
        assert initial_tid in {str(tenant_a), str(tenant_b)}
        target_tid = tenant_b if initial_tid == str(tenant_a) else tenant_a

        csrf = (
            await client.get(
                "/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: active_sid}
            )
        ).json()["csrf_token"]

        # Switching to unauthorized tenant is rejected.
        r_forbid = await client.post(
            "/api/v1/auth/tenants/switch",
            json={"tenant_id": str(tenant_other)},
            cookies={WEB_SESSION_COOKIE_NAME: active_sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_forbid.status_code == 403
        assert r_forbid.json()["code"] == "ACCOUNT_FORBIDDEN"

        # Switching to authorized tenant rotates session ID and revokes old SID.
        r_sw = await client.post(
            "/api/v1/auth/tenants/switch",
            json={"tenant_id": str(target_tid)},
            cookies={WEB_SESSION_COOKIE_NAME: active_sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_sw.status_code == 200
        assert r_sw.json()["active_tenant"]["tenant_id"] == str(target_tid)
        rotated_sid = r_sw.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert rotated_sid and rotated_sid != active_sid

        r_old = await client.get(
            "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: active_sid}
        )
        assert r_old.status_code == 401
        assert r_old.json()["code"] == "WEB_SESSION_REVOKED"

        # Idle timeout enforced.
        past = datetime.now(UTC) - timedelta(hours=10)
        async with factory() as mut_session:
            sid_hash = hash_web_session_id(WEB_SESSION_SECRET.encode("utf-8"), rotated_sid)
            await mut_session.execute(
                text(
                    "UPDATE web_sessions SET idle_expires_at = :past "
                    "WHERE session_id_hash = :h"
                ),
                {"past": past, "h": sid_hash},
            )
            await mut_session.commit()

        r_idle = await client.get(
            "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: rotated_sid}
        )
        assert r_idle.status_code == 401
        assert r_idle.json()["code"] == "WEB_SESSION_EXPIRED"

        # Absolute timeout enforced (must satisfy ck_web_sessions_idle_le_abs).
        code_abs, state_abs, _nonce_abs = await _complete_login(
            client, provider, sub="sub-multi-web", email="multi@example.test"
        )
        r_login_abs = await client.get(
            "/api/v1/auth/callback",
            params={"code": code_abs, "state": state_abs},
            follow_redirects=False,
        )
        assert r_login_abs.status_code == 302
        abs_sid = r_login_abs.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert abs_sid
        async with factory() as mut_session:
            abs_hash = hash_web_session_id(WEB_SESSION_SECRET.encode("utf-8"), abs_sid)
            await mut_session.execute(
                text(
                    "UPDATE web_sessions "
                    "SET idle_expires_at = :past, absolute_expires_at = :past "
                    "WHERE session_id_hash = :h"
                ),
                {"past": past, "h": abs_hash},
            )
            await mut_session.commit()

        r_abs = await client.get(
            "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: abs_sid}
        )
        assert r_abs.status_code == 401
        assert r_abs.json()["code"] == "WEB_SESSION_EXPIRED"

        # Logout with all_devices=True revokes all active sessions for the user.
        all_sids: list[str] = []
        for _ in range(2):
            code, state, _nonce = await _complete_login(
                client, provider, sub="sub-multi-web", email="multi@example.test"
            )
            r_login = await client.get(
                "/api/v1/auth/callback",
                params={"code": code, "state": state},
                follow_redirects=False,
            )
            assert r_login.status_code == 302
            new_sid = r_login.cookies.get(WEB_SESSION_COOKIE_NAME)
            assert new_sid
            all_sids.append(new_sid)

        all_csrf = (
            await client.get(
                "/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: all_sids[0]}
            )
        ).json()["csrf_token"]
        r_logout_all = await client.post(
            "/api/v1/auth/logout",
            json={"all_devices": True},
            cookies={WEB_SESSION_COOKIE_NAME: all_sids[0]},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": all_csrf},
        )
        assert r_logout_all.status_code == 200
        for revoked_sid in all_sids:
            r_check = await client.get(
                "/api/v1/auth/session", cookies={WEB_SESSION_COOKIE_NAME: revoked_sid}
            )
            assert r_check.status_code == 401
            assert r_check.json()["code"] == "WEB_SESSION_REVOKED"


async def test_web_media_cookie_precedence_and_logout_revokes_derived_ticket(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    # Seed user with tenant_a, minimal video project, and media asset.
    tenant_a, bill_a = uuid4(), uuid4()
    proj_id = uuid4()
    asset_id = uuid4()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    rel_file = f"tenants/{tenant_a}/{proj_id}/demo.mp4"
    full_file = tmp_path / rel_file
    full_file.parent.mkdir(parents=True, exist_ok=True)
    full_file.write_bytes(b"mp4-web-bytes")
    now = datetime.now(UTC)

    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=tenant_a,
            billing_account_id=bill_a,
            user_id="usr-media-web",
            issuer=provider.issuer,
            subject="sub-media-web",
            email="media@example.test",
            role="owner",
            hash_key=hash_key,
        )
        await seed_session.execute(
            text(
                """
                INSERT INTO video_projects (
                    id, tenant_id, scene_key, title, brief, status, steps,
                    current_step_index, revision, fact_binding_mode,
                    selected_fact_ids, excluded_fact_ids, created_at, updated_at
                ) VALUES (
                    :pid, :tid, 'product_direct', 'Web Media Test', '{}'::jsonb,
                    'completed', '[]'::jsonb, 0, 1, 'legacy_unbound',
                    '[]'::jsonb, '[]'::jsonb, :now, :now
                )
                """
            ),
            {"pid": proj_id, "tid": tenant_a, "now": now},
        )
        await seed_session.execute(
            text(
                """
                INSERT INTO media_assets (
                    id, tenant_id, asset_kind, source_project_id, scene_key,
                    step_key, step_revision, artifact_index, object_key, sha256,
                    size_bytes, mime_type, storage_status, title, tags,
                    review_verdict, rights_status, created_at, updated_at
                ) VALUES (
                    :aid, :tid, 'final_video', :pid, 'product_direct',
                    'assemble_final', 1, 0, :okey, :sha,
                    :sz, 'video/mp4', 'available', 'Demo', '[]'::jsonb,
                    'passed', 'authorized', :now, :now
                )
                """
            ),
            {
                "aid": asset_id,
                "tid": tenant_a,
                "pid": proj_id,
                "okey": rel_file,
                "sha": "0" * 64,
                "sz": len(b"mp4-web-bytes"),
                "now": now,
            },
        )
        await seed_session.execute(
            text(
                """
                INSERT INTO asset_renditions (
                    id, asset_id, rendition_role, object_key, sha256,
                    size_bytes, mime_type, storage_status, is_primary, created_at
                ) VALUES (
                    :rid, :aid, 'original', :okey, :sha,
                    :sz, 'video/mp4', 'available', true, :now
                )
                """
            ),
            {
                "rid": uuid4(),
                "aid": asset_id,
                "okey": rel_file,
                "sha": "0" * 64,
                "sz": len(b"mp4-web-bytes"),
                "now": now,
            },
        )
        await seed_session.commit()

    media_path = f"/api/v1/media-assets/{asset_id}/file"
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(
            client, provider, sub="sub-media-web", email="media@example.test"
        )
        r_cb = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert r_cb.status_code == 302
        sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid

        # 1. Direct media GET with __Host-sv_session alone works.
        r_direct = await client.get(media_path, cookies={WEB_SESSION_COOKIE_NAME: sid})
        assert r_direct.status_code == 200
        assert r_direct.content == b"mp4-web-bytes"

        # 2. Mint v3 ticket via web session + CSRF.
        csrf = (
            await client.get("/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid})
        ).json()["csrf_token"]
        r_mint = await client.post(
            "/api/v1/auth/resource-tickets",
            json={"resource_path": media_path},
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_mint.status_code == 200
        ticket_name, ticket_val = next(iter(r_mint.cookies.items()))
        assert ticket_val.startswith("v3.")

        # 3. Both matching sv_rt_* and __Host-sv_session present -> matching sv_rt_* checked FIRST.
        r_both_bad_ticket = await client.get(
            media_path,
            cookies={WEB_SESSION_COOKIE_NAME: sid, ticket_name: "v3.invalid.ticket"},
        )
        assert r_both_bad_ticket.status_code == 401
        assert r_both_bad_ticket.json()["code"] == "RESOURCE_TICKET_INVALID"

        # 4. Both valid -> succeeds.
        r_both_ok = await client.get(
            media_path,
            cookies={WEB_SESSION_COOKIE_NAME: sid, ticket_name: ticket_val},
        )
        assert r_both_ok.status_code == 200
        assert r_both_ok.content == b"mp4-web-bytes"

        # 5. Logout revokes derived ws: ticket immediately.
        r_out = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_out.status_code == 200
        r_revoked_ticket = await client.get(media_path, cookies={ticket_name: ticket_val})
        assert r_revoked_ticket.status_code == 401
        assert r_revoked_ticket.json()["code"] == "WEB_SESSION_REVOKED"


async def test_desktop_bearer_cannot_access_web_only_session_endpoint(
    client: AsyncClient,
) -> None:
    resp = await client.get("/api/v1/auth/session")
    assert resp.status_code == 403
    assert resp.json()["code"] == "CHANNEL_NOT_ALLOWED"


async def test_exchange_returns_503_ticket_auth_disabled_by_default(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        resp = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": "synthetic-ticket-payload.synthetic-signature"},
            headers={"Origin": HTTPS_ORIGIN},
        )
    assert resp.status_code == 503
    assert resp.json()["code"] == "TICKET_AUTH_DISABLED"
