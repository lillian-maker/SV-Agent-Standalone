from __future__ import annotations

import time
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
from app.api.auth import (
    EXEMPT_ROUTES,
    MCP_SELF_GUARDED_ROUTES,
    METRICS_SELF_GUARDED_ROUTES,
    PUBLIC_OAUTH_METADATA_ROUTES,
    ROUTE_AUTH_POLICIES,
    UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES,
    WEB_PUBLIC_AUTH_ROUTES,
)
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
        .replace("{upload_id}", str(uuid4()))
        .replace("{gate_key}", "script_review")
        .replace("{provider_key}", "openai")
        .replace("{download_token}", "sample-token")
        .replace("{filename}", "sample.mp4")
    )


def _iter_routes(app: object) -> list[tuple[str, str]]:
    from app.api.auth import _iter_app_routes

    found: list[tuple[str, str]] = []
    framework = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
    for route, full_path in _iter_app_routes(app.routes):  # type: ignore[attr-defined]
        methods = getattr(route, "methods", None)
        if not full_path or not methods or full_path in framework:
            continue
        for method in sorted(methods):
            if method in {"HEAD", "OPTIONS"}:
                continue
            found.append((method, full_path))
    return sorted(found)


async def test_all_70_routes_declare_scope_and_enforce_contract_rejection_codes(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    hash_key = TEST_IDENTITY_HASH_KEY.encode("utf-8")
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )

    await seed_bearer_identity(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        billing_account_id=TEST_BILLING_ACCOUNT_ID,
        user_id=TEST_USER_ID,
        issuer=issuer.issuer,
        subject=TEST_SUB,
        email=TEST_EMAIL,
        role="owner",
        hash_key=hash_key,
    )

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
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

    routes = _iter_routes(app)
    non_desktop_oidc = (
        EXEMPT_ROUTES
        | PUBLIC_OAUTH_METADATA_ROUTES
        | MCP_SELF_GUARDED_ROUTES
        | METRICS_SELF_GUARDED_ROUTES
        | WEB_PUBLIC_AUTH_ROUTES
        | UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES
    )
    # 154 ROUTE_AUTH_POLICIES + 2 health GET + 2 /.well-known/oauth-protected-resource GET
    # + 3 MCP self-guarded (/mcp/v1 POST, /mcp/v1/ POST, /mcp/v1/deliverables/{download_token} GET)
    # + 1 /metrics GET + 3 web public/ticket auth routes
    # + 1 HMAC self-guarded PUT /api/v1/uploads/{upload_id}/content = 166
    assert len(routes) == 166
    exempt_seen = 0
    public_oauth_seen = 0
    mcp_self_guarded_seen = 0
    metrics_self_guarded_seen = 0
    web_public_seen = 0
    upload_self_guarded_seen = 0
    for method, path in routes:
        if (method, path) in EXEMPT_ROUTES:
            exempt_seen += 1
            continue
        if (method, path) in PUBLIC_OAUTH_METADATA_ROUTES:
            public_oauth_seen += 1
            continue
        if (method, path) in MCP_SELF_GUARDED_ROUTES:
            mcp_self_guarded_seen += 1
            continue
        if (method, path) in METRICS_SELF_GUARDED_ROUTES:
            metrics_self_guarded_seen += 1
            continue
        if (method, path) in WEB_PUBLIC_AUTH_ROUTES:
            web_public_seen += 1
            continue
        if (method, path) in UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES:
            upload_self_guarded_seen += 1
            continue
        assert (method, path) in ROUTE_AUTH_POLICIES, (
            f"Route missing Desktop scope declaration: {method} {path}"
        )
    assert exempt_seen == 2
    assert public_oauth_seen == 2
    assert mcp_self_guarded_seen == 3
    assert metrics_self_guarded_seen == 1
    assert web_public_seen == 3
    assert upload_self_guarded_seen == 1
    assert len(ROUTE_AUTH_POLICIES) == 154
    assert ("POST", "/api/v1/studio/storyboard-generations") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/studio/storyboard-generations/{job_id}") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/diagnostics/bundle") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/video-projects/{project_id}/ledger") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/billing/projects-usage") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/billing/ledger/reconciliation") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/media-assets") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/media-assets/products") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/media-assets/{asset_id}") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/media-assets/{asset_id}/file") in ROUTE_AUTH_POLICIES
    assert ("PATCH", "/api/v1/media-assets/{asset_id}") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/media-assets/{asset_id}/archive") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/media-assets/{asset_id}/unarchive") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/embed/claims") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/embed/claims/{matter_ref}/resolve") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/video-projects/{project_id}/review/sagepack") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/video-projects/{project_id}/delivery-envelope") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/video-projects/{project_id}/delivery-bundle") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/products/{product_id}/snapshots") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/video-projects/motion-references/presets") in ROUTE_AUTH_POLICIES
    assert (
        "DELETE",
        "/api/v1/video-projects/motion-references/presets/{preset_key}",
    ) in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/tasks/{task_id}/matter-replay") in ROUTE_AUTH_POLICIES
    assert ("POST", "/api/v1/governance/signoffs") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/governance/signoffs") in ROUTE_AUTH_POLICIES
    assert ("GET", "/api/v1/governance/signoffs/{signoff_id}") in ROUTE_AUTH_POLICIES

    # Mount a dynamic undeclared probe route to verify default-deny on missing scope metadata.
    probe_router = APIRouter()

    @probe_router.get("/api/v1/_test_undeclared_scope_probe")
    async def _probe() -> dict[str, bool]:
        return {"exposed": True}

    app.include_router(probe_router)

    now = int(time.time())
    expired_tok = issuer.sign(sub=TEST_SUB, exp=now - 120)
    bad_sig_tok = issuer.sign(sub=TEST_SUB, key=issuer.wrong_rsa_key, kid=issuer.rsa_kid)
    bad_alg_tok = issuer.sign_hs256()
    bad_aud_tok = issuer.sign(sub=TEST_SUB, aud="wrong-audience")
    valid_all_tok = issuer.sign(sub=TEST_SUB)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Undeclared route must fail closed with 403 desktop-token-scope-denied.
        probe_res = await client.get(
            "/api/v1/_test_undeclared_scope_probe",
            headers={
                "Authorization": f"Bearer {valid_all_tok}",
                "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
            },
        )
        assert probe_res.status_code == 403
        assert probe_res.json()["code"] == "desktop-token-scope-denied"

        # HMAC self-guarded direct upload PUT must be rejected under /api/desktop/v1/ (Req #6).
        res_desktop_upload = await client.put(
            f"/api/desktop/v1/uploads/{uuid4()}/content",
            headers={"Authorization": f"Bearer {valid_all_tok}"},
        )
        assert res_desktop_upload.status_code == 403
        assert res_desktop_upload.json()["error"]["code"] == "FORBIDDEN"

        for method, path in routes:
            if (method, path) in non_desktop_oidc:
                continue
            target = _sample_path(path)
            policy = ROUTE_AUTH_POLICIES[(method, path)]

            if "desktop_bearer" not in policy.allowed_channels:
                # Web-only routes reject unauthenticated with WEB_SESSION_REQUIRED
                # and reject desktop Bearer with 403 CHANNEL_NOT_ALLOWED.
                res_missing = await client.request(method, target)
                assert res_missing.status_code == 401, f"{method} {path}"
                assert res_missing.json()["code"] == "WEB_SESSION_REQUIRED"
                res_desktop = await client.request(
                    method, target, headers={"Authorization": f"Bearer {valid_all_tok}"}
                )
                assert res_desktop.status_code == 403, f"{method} {path}"
                assert res_desktop.json()["code"] == "CHANNEL_NOT_ALLOWED"
                continue

            # 1. Missing token -> 401 desktop-bearer-required
            res_missing = await client.request(method, target)
            assert res_missing.status_code == 401, f"{method} {path}"
            assert res_missing.json()["code"] == "desktop-bearer-required"

            # 2. Expired token -> 401 desktop-token-expired
            res_exp = await client.request(
                method, target, headers={"Authorization": f"Bearer {expired_tok}"}
            )
            assert res_exp.status_code == 401
            assert res_exp.json()["code"] == "desktop-token-expired"

            # 3. Bad signature -> 401 desktop-token-signature-invalid
            res_sig = await client.request(
                method, target, headers={"Authorization": f"Bearer {bad_sig_tok}"}
            )
            assert res_sig.status_code == 401
            assert res_sig.json()["code"] == "desktop-token-signature-invalid"

            # 4. Disallowed alg -> 401 desktop-token-unsupported-algorithm
            res_alg = await client.request(
                method, target, headers={"Authorization": f"Bearer {bad_alg_tok}"}
            )
            assert res_alg.status_code == 401
            assert res_alg.json()["code"] == "desktop-token-unsupported-algorithm"

            # 5. Wrong audience -> 401 desktop-token-audience-mismatch
            res_aud = await client.request(
                method, target, headers={"Authorization": f"Bearer {bad_aud_tok}"}
            )
            assert res_aud.status_code == 401
            assert res_aud.json()["code"] == "desktop-token-audience-mismatch"

            # 6. Insufficient scope -> 403 desktop-token-scope-denied
            wrong_scope = (
                "desktop.store"
                if policy.scope != "desktop.store"
                else "desktop.commerce.read"
            )
            wrong_scope_tok = issuer.sign(sub=TEST_SUB, scope=wrong_scope)
            res_scope = await client.request(
                method,
                target,
                headers={
                    "Authorization": f"Bearer {wrong_scope_tok}",
                    "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
                },
            )
            assert res_scope.status_code == 403, f"{method} {path}"
            assert res_scope.json()["code"] == "desktop-token-scope-denied"

            # 7. Missing X-Billing-Account on required_fail_closed -> 400 ACCOUNT_CONTEXT_REQUIRED
            if policy.account_policy == "required_fail_closed":
                res_no_acct = await client.request(
                    method,
                    target,
                    headers={"Authorization": f"Bearer {valid_all_tok}"},
                )
                assert res_no_acct.status_code == 400, f"{method} {path}"
                assert res_no_acct.json()["code"] == "ACCOUNT_CONTEXT_REQUIRED"

        # 8. Version headers -> 426 HOST_VERSION_UNSUPPORTED & UPGRADE_REQUIRED
        res_ver = await client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {valid_all_tok}",
                "X-Sage-Desktop-Version": "0.2.10",
            },
        )
        assert res_ver.status_code == 426
        assert res_ver.json()["code"] == "HOST_VERSION_UNSUPPORTED"

        res_epoch = await client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {valid_all_tok}",
                "X-Sage-Contract-Epoch": "1.0",
            },
        )
        assert res_epoch.status_code == 426
        assert res_epoch.json()["code"] == "UPGRADE_REQUIRED"

        assert UUID(str(TEST_BILLING_ACCOUNT_ID))
