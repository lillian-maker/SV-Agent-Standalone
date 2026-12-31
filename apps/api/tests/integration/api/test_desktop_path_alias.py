from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import Message, Receive, Scope, Send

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
    _iter_app_routes,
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


async def _raw_asgi_request(
    app: Any,
    *,
    path: str,
    raw_path: bytes | None = None,
    method: str = "GET",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[str, Any]]:
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "query_string": b"",
        "root_path": "",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
        "state": {},
    }
    if raw_path is not None:
        scope["raw_path"] = raw_path

    status_code = 0
    body_chunks: list[bytes] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    payload = json.loads(b"".join(body_chunks).decode("utf-8")) if body_chunks else {}
    return status_code, payload


async def _configure_app(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    issuer: LocalTestOidcIssuer,
) -> tuple[Any, dict[str, str]]:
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
        await seed_session.commit()

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    token = issuer.sign(sub=TEST_SUB, email=TEST_EMAIL, email_verified=True)
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    return app, headers


async def test_desktop_alias_returns_200_matches_direct_v1_and_records_prefix(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = LocalTestOidcIssuer()
    app, headers = await _configure_app(db_session, monkeypatch, issuer)

    # Confirm OpenAPI & route registry remain strictly single-mounted (77 routes, no /api/desktop).
    openapi_paths = app.openapi()["paths"]
    assert not any(path.startswith("/api/desktop") for path in openapi_paths)
    docs_paths = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
    route_keys: set[tuple[str, str]] = set()
    for route, full_path in _iter_app_routes(app.routes):
        if full_path in docs_paths:
            continue
        for method in getattr(route, "methods", ()):
            if method != "OPTIONS":
                route_keys.add((method, full_path))
    expected_non_policy = {
        ("GET", "/health/live"),
        ("GET", "/health/ready"),
        ("GET", "/metrics"),
        *PUBLIC_OAUTH_METADATA_ROUTES,
        ("POST", "/mcp/v1"),
        ("POST", "/mcp/v1/"),
        ("GET", "/mcp/v1/deliverables/{download_token}"),
        ("GET", "/api/v1/auth/login"),
        ("GET", "/api/v1/auth/callback"),
        ("POST", "/api/v1/auth/exchange"),
        *UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES,
    }
    assert len(ROUTE_AUTH_POLICIES) == 154
    assert route_keys - set(ROUTE_AUTH_POLICIES) == expected_non_policy
    assert len(route_keys) == len(ROUTE_AUTH_POLICIES) + len(expected_non_policy) == 168
    assert {("GET", "/api/v1/auth/login"), ("GET", "/api/v1/auth/callback"), ("POST", "/api/v1/auth/exchange")} <= WEB_PUBLIC_AUTH_ROUTES
    assert {("GET", "/health/live"), ("GET", "/health/ready")} <= EXEMPT_ROUTES
    assert {
        ("POST", "/mcp/v1"),
        ("POST", "/mcp/v1/"),
        ("GET", "/mcp/v1/deliverables/{download_token}"),
    } <= MCP_SELF_GUARDED_ROUTES
    assert {("GET", "/metrics")} <= METRICS_SELF_GUARDED_ROUTES

    # Record scope["state"] observed inside the route layer for both alias and direct paths.
    observed_states: list[tuple[str, str | None, str | None]] = []

    class StateSpyMiddleware:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                st = scope.get("state", {})
                observed_states.append(
                    (
                        scope["path"],
                        st.get("original_path_prefix"),
                        st.get("original_path"),
                    )
                )
            await self._inner(scope, receive, send)

    # Wrap right inside DesktopPathAliasMiddleware by checking middleware via raw probe.
    app.add_middleware(StateSpyMiddleware)
    # Re-ensure DesktopPathAliasMiddleware stays outermost on a fresh stack is covered by app.py;
    # here we test the actual app directly without reordering its middleware.
    app.user_middleware.pop(0)  # undo spy add before building transport

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for method, alias_path, direct_path, body in [
            ("GET", "/api/desktop/v1/auth/me", "/api/v1/auth/me", None),
            ("GET", "/api/desktop/v1/video-scenes", "/api/v1/video-scenes", None),
            ("GET", "/api/desktop/v1/products", "/api/v1/products", None),
            (
                "POST",
                "/api/desktop/v1/auth/resource-tickets",
                "/api/v1/auth/resource-tickets",
                {"resource_path": f"/api/v1/video-projects/{uuid4()}/artifact"},
            ),
        ]:
            alias_res = await client.request(method, alias_path, headers=headers, json=body)
            direct_res = await client.request(method, direct_path, headers=headers, json=body)
            assert alias_res.status_code == 200, alias_res.text
            assert direct_res.status_code == 200, direct_res.text
            assert alias_res.json() == direct_res.json()

        # Verify scope["state"]["original_path_prefix"] is set via middleware directly.
        captured: dict[str, Any] = {}

        async def capture_app(scope: Scope, receive: Receive, send: Send) -> None:
            captured["path"] = scope["path"]
            captured["raw_path"] = scope.get("raw_path")
            captured["state"] = dict(scope.get("state", {}))

        from app.api.auth import DesktopPathAliasMiddleware

        mw = DesktopPathAliasMiddleware(capture_app)
        await mw(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/desktop/v1/auth/me",
                "raw_path": b"/api/desktop/v1/auth/me",
                "headers": [],
                "state": {},
            },
            receive=lambda: None,  # type: ignore[arg-type, return-value]
            send=lambda _msg: None,  # type: ignore[arg-type, return-value]
        )
        assert captured["path"] == "/api/v1/auth/me"
        assert captured["raw_path"] == b"/api/v1/auth/me"
        assert captured["state"]["original_path_prefix"] == "/api/desktop"
        assert captured["state"]["original_path"] == "/api/desktop/v1/auth/me"

        # Direct /api/v1 must NOT set original_path_prefix.
        captured.clear()
        await mw(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/auth/me",
                "raw_path": b"/api/v1/auth/me",
                "headers": [],
                "state": {},
            },
            receive=lambda: None,  # type: ignore[arg-type, return-value]
            send=lambda _msg: None,  # type: ignore[arg-type, return-value]
        )
        assert captured["path"] == "/api/v1/auth/me"
        assert "original_path_prefix" not in captured["state"]


@pytest.mark.parametrize(
    ("path", "raw_path"),
    [
        ("/api/desktop/v1/../health/live", b"/api/desktop/v1/../health/live"),
        ("/api/desktop/v1/../../health/live", b"/api/desktop/v1/../../health/live"),
        ("/api/desktop/v1/./products", b"/api/desktop/v1/./products"),
        ("/api/desktop/v1//products", b"/api/desktop/v1//products"),
        ("/api/desktop//v1/products", b"/api/desktop//v1/products"),
        ("/api/desktop/v1/health/live", b"/api/desktop/v1/%2e%2e/health/live"),
        ("/api/desktop/v1/products/settings", b"/api/desktop/v1/products%2F..%2Fsettings"),
        ("/api/desktop/v1/products/extra", b"/api/desktop/v1/products%2fextra"),
        ("/api/desktop/v1/products/settings", b"/api/desktop/v1/products%5Csettings"),
        ("/api/desktop/v1", b"/api/desktop/v1"),
        ("/api/desktop/v1/", b"/api/desktop/v1/"),
        ("/api/desktop/other", b"/api/desktop/other"),
        ("/api/desktop/v1/products\\evil", None),
    ],
)
async def test_desktop_alias_rejects_traversal_and_malformed_paths_with_404(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    raw_path: bytes | None,
) -> None:
    issuer = LocalTestOidcIssuer()
    app, headers = await _configure_app(db_session, monkeypatch, issuer)
    raw_headers = [(k.lower().encode("ascii"), v.encode("ascii")) for k, v in headers.items()]

    status, body = await _raw_asgi_request(
        app,
        path=path,
        raw_path=raw_path,
        headers=raw_headers,
    )
    assert status == 404, f"Expected 404 for path={path!r} raw_path={raw_path!r}, got {status}"
    assert body.get("code") == "NOT_FOUND"
