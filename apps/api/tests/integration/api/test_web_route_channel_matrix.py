from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    ROUTE_AUTH_POLICIES,
    UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES,
    WEB_PUBLIC_AUTH_ROUTES,
)
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.conftest import (
    TEST_BILLING_ACCOUNT_ID,
    TEST_EMAIL,
    TEST_IDENTITY_HASH_KEY,
    TEST_SUB,
    TEST_USER_ID,
    seed_bearer_identity,
)
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
    _complete_login,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

REPO_ROOT = Path(__file__).resolve().parents[5]
STUDIO_CONTRACT = REPO_ROOT / "docs" / "product" / "studio" / "api-contract.openapi.yaml"


def _sample_path(template: str) -> str:
    return (
        template.replace("{product_id}", str(uuid4()))
        .replace("{fact_id}", str(uuid4()))
        .replace("{job_id}", str(uuid4()))
        .replace("{script_id}", str(uuid4()))
        .replace("{version_id}", str(uuid4()))
        .replace("{storyboard_id}", str(uuid4()))
        .replace("{task_id}", str(uuid4()))
        .replace("{signoff_id}", str(uuid4()))
        .replace("{generation_id}", str(uuid4()))
        .replace("{project_id}", str(uuid4()))
        .replace("{asset_id}", str(uuid4()))
        .replace("{shot_id}", str(uuid4()))
        .replace("{version_number}", "1")
        .replace("{media_kind}", "clip")
        .replace("{upload_id}", str(uuid4()))
        .replace("{gate_key}", "script_review")
        .replace("{provider_key}", "openai")
        .replace("{filename}", "sample.mp4")
    )


def _contract_operations_for_sessions(sessions: set[str]) -> set[tuple[str, str]]:
    spec = yaml.safe_load(STUDIO_CONTRACT.read_text(encoding="utf-8"))
    ops: set[tuple[str, str]] = set()
    for path_key, path_item in (spec.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        for method in ("get", "post", "put", "patch", "delete"):
            op = path_item.get(method)
            if isinstance(op, dict) and op.get("x-sv-owner-session") in sessions:
                ops.add((method.upper(), path_key))
    return ops


def test_web_reachable_routes_equal_exact_b1_b3_and_b5_contract_set() -> None:
    contract_b1 = _contract_operations_for_sessions({"B1"})
    contract_b3 = _contract_operations_for_sessions({"B3"})
    contract_b4 = _contract_operations_for_sessions({"B4"})
    contract_b5 = _contract_operations_for_sessions({"B5"})
    contract_b7 = _contract_operations_for_sessions({"B7"})
    contract_b8 = _contract_operations_for_sessions({"B8"})
    contract_b9 = _contract_operations_for_sessions({"B9"})
    assert len(contract_b1) == 18
    assert len(contract_b3) == 36
    assert len(contract_b4) == 3
    assert len(contract_b5) == 2
    assert len(contract_b7) == 7
    assert len(contract_b8) == 9
    assert len(contract_b9) == 5

    policy_web_ops = {
        key
        for key, policy in ROUTE_AUTH_POLICIES.items()
        if "web_session" in policy.allowed_channels
    }
    public_web_ops = {
        (method, path) for method, path in WEB_PUBLIC_AUTH_ROUTES if method != "HEAD"
    }
    actual_web_ops = policy_web_ops | public_web_ops | set(UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES)
    assert actual_web_ops == (
        contract_b1 | contract_b3 | contract_b4 | contract_b5 | contract_b7 | contract_b8 | contract_b9
    )


async def test_channel_isolation_desktop_alias_cookie_ignore_and_dual_cred_guard(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, factory = await _build_web_app(db_session, monkeypatch, provider)
    # Configure desktop OIDC to same issuer/jwks for clean dual-channel test.
    monkeypatch.setattr(settings_obj := __import__("app.settings", fromlist=["settings"]).settings, "sage_desktop_oidc_issuer", provider.issuer)
    monkeypatch.setattr(settings_obj, "sage_desktop_oidc_jwks_uri", provider.jwks_uri)
    monkeypatch.setattr(settings_obj, "sage_desktop_oidc_audience", provider.audience)
    monkeypatch.setattr(settings_obj, "sage_desktop_oidc_client_id", None)
    app.state.jwks_client = provider.build_jwks_client()

    async with factory() as seed_session:
        await seed_bearer_identity(
            seed_session,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            billing_account_id=TEST_BILLING_ACCOUNT_ID,
            user_id=TEST_USER_ID,
            issuer=provider.issuer,
            subject=TEST_SUB,
            email=TEST_EMAIL,
            role="owner",
            hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
        )
        await seed_session.commit()

    # Dynamic undeclared route must fail closed with 403 for web session too.
    probe = APIRouter()

    @probe.get("/api/v1/_test_undeclared_web_probe")
    async def _probe() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(probe)
    bearer_tok = provider.oidc.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(
            client, provider, sub=TEST_SUB, email=TEST_EMAIL
        )
        r_cb = await client.get(
            "/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False
        )
        assert r_cb.status_code == 302
        sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid

        # 1. Undeclared route returns 403 under web session.
        r_probe = await client.get(
            "/api/v1/_test_undeclared_web_probe", cookies={WEB_SESSION_COOKIE_NAME: sid}
        )
        assert r_probe.status_code == 403
        assert r_probe.json()["code"] == "desktop-token-scope-denied"

        # 2. Desktop-only route rejects web session with 403 CHANNEL_NOT_ALLOWED.
        for method, path in sorted(ROUTE_AUTH_POLICIES):
            policy = ROUTE_AUTH_POLICIES[(method, path)]
            if "web_session" not in policy.allowed_channels:
                r = await client.request(
                    method,
                    _sample_path(path),
                    cookies={WEB_SESSION_COOKIE_NAME: sid},
                    headers={"Origin": HTTPS_ORIGIN},
                )
                assert r.status_code == 403, f"Expected 403 for web on {method} {path}, got {r.status_code}"
                assert r.json()["code"] == "CHANNEL_NOT_ALLOWED"

        # 3. Direct /api/v1/* with BOTH __Host-sv_session and Authorization -> 400 AMBIGUOUS_AUTH_CREDENTIALS.
        r_dual = await client.get(
            "/api/v1/media-assets/products",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
        )
        assert r_dual.status_code == 400
        assert r_dual.json()["code"] == "AMBIGUOUS_AUTH_CREDENTIALS"

        # 4. /api/desktop/v1/* IGNORES __Host-sv_session cookie:
        #    - with valid Bearer + cookie -> 200 (authenticated via Bearer)
        #    - with cookie only (no Bearer) -> 401 desktop-bearer-required
        r_alias_both = await client.get(
            "/api/desktop/v1/auth/me",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
        )
        assert r_alias_both.status_code == 200
        assert r_alias_both.json()["auth_source"] == "oidc_bearer"

        r_alias_cookie_only = await client.get(
            "/api/desktop/v1/auth/me",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
        )
        assert r_alias_cookie_only.status_code == 401
        assert r_alias_cookie_only.json()["code"] == "desktop-bearer-required"

        # 5. Desktop version header still returns 426 on desktop path, skipped on web session.
        r_desktop_ver = await client.get(
            "/api/desktop/v1/auth/me",
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Sage-Desktop-Version": "0.2.10",
            },
        )
        assert r_desktop_ver.status_code == 426
        assert r_desktop_ver.json()["error"]["code"] == "HOST_VERSION_UNSUPPORTED"

        r_web_ver = await client.get(
            "/api/v1/auth/session",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"X-Sage-Desktop-Version": "0.1.0"},
        )
        assert r_web_ver.status_code == 200

        # 6. Tightening #2: media ticket cookie (sv_rt_*) + Authorization on direct /api/v1/*
        #    MUST NOT trigger 400 AMBIGUOUS_AUTH_CREDENTIALS.
        #    Clear session cookie jar populated by /api/v1/auth/callback first.
        client.cookies.clear()
        r_ticket_and_bearer = await client.get(
            "/api/v1/media-assets/products",
            cookies={"sv_rt_sample": "v3.placeholder.ticket"},
            headers={
                "Authorization": f"Bearer {bearer_tok}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
        )
        assert r_ticket_and_bearer.status_code == 200

        # 7. Desktop alias MUST reject web-only public auth routes and self-guarded upload PUT with 403
        #    (mapped to Soul ErrorEnvelope FORBIDDEN on /api/desktop/v1/*).
        r_desktop_login = await client.get("/api/desktop/v1/auth/login")
        assert r_desktop_login.status_code == 403
        assert r_desktop_login.json()["error"]["code"] == "FORBIDDEN"

        r_desktop_upload = await client.put(f"/api/desktop/v1/uploads/{uuid4()}/content")
        assert r_desktop_upload.status_code == 403
        assert r_desktop_upload.json()["error"]["code"] == "FORBIDDEN"


async def test_forged_web_session_cookie_rejected_on_all_web_policy_routes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)

    web_policy_routes = sorted(
        key
        for key, policy in ROUTE_AUTH_POLICIES.items()
        if "web_session" in policy.allowed_channels
    )
    assert len(web_policy_routes) == 76

    forged_cookies = (
        "forged-random-session-value-0123456789abcdef",
        "expired.fake.session.value",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        for forged in forged_cookies:
            for method, path in web_policy_routes:
                headers: dict[str, str] = {}
                json_body: dict[str, object] | None = None
                if method in {"POST", "PUT", "PATCH", "DELETE"}:
                    headers["Origin"] = HTTPS_ORIGIN
                    headers["X-CSRF-Token"] = "forged-csrf-token"
                    json_body = {}
                resp = await client.request(
                    method,
                    _sample_path(path),
                    cookies={WEB_SESSION_COOKIE_NAME: forged},
                    headers=headers,
                    json=json_body,
                )
                assert resp.status_code == 401, (
                    f"Expected 401 for forged cookie on {method} {path}, got {resp.status_code}"
                )
                assert resp.headers["content-type"] == "application/problem+json"
                assert resp.json()["code"] == "WEB_SESSION_REQUIRED"
