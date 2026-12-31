"""F-ACC-012 TDD tests: browser OAuth callback failures redirect 302 to /login?auth_error=<code>."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.web_session import WEB_OIDC_TX_COOKIE_NAME
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
    _complete_login,
)


async def test_browser_callback_upstream_unavailable_redirects_to_login_with_lower_code(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)

    class _DownTokenClient:
        async def exchange_code_for_id_token(self, **_kw: object) -> str:
            raise IdentityAuthError(
                status=503,
                code="OIDC_UPSTREAM_UNAVAILABLE",
                title="Sign-in unavailable",
                detail="secret-internal-upstream-host:9999 failed",
            )

    app.state.web_oidc_token_client = _DownTokenClient()  # type: ignore[attr-defined]
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
        code, state, _nonce = await _complete_login(client, provider)
        resp = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Sec-Fetch-Mode": "navigate",
            },
            follow_redirects=False,
        )
    assert resp.status_code == 302, f"expected 302, got {resp.status_code}: {resp.text}"
    assert resp.headers["location"] == "/login?auth_error=oidc_upstream_unavailable"
    assert "no-store" in resp.headers.get("cache-control", "").lower()
    assert "secret-internal-upstream-host" not in resp.text
    assert "secret-internal-upstream-host" not in resp.headers["location"]
    assert WEB_OIDC_TX_COOKIE_NAME in resp.headers.get("set-cookie", "")


async def test_browser_callback_state_mismatch_and_missing_code_redirect(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    nav_headers = {"Accept": "text/html", "Sec-Fetch-Mode": "navigate"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
        r_missing = await client.get(
            "/api/v1/auth/callback", headers=nav_headers, follow_redirects=False
        )
        assert r_missing.status_code == 302
        assert r_missing.headers["location"].startswith("/login?auth_error=")

        code, _state, _nonce = await _complete_login(client, provider)
        r_state = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": "wrong-state"},
            headers=nav_headers,
            follow_redirects=False,
        )
        assert r_state.status_code == 302
        assert r_state.headers["location"] == "/login?auth_error=oidc_state_mismatch"


async def test_non_browser_api_callback_failure_keeps_rfc9457_json(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)

    class _DownTokenClient:
        async def exchange_code_for_id_token(self, **_kw: object) -> str:
            raise IdentityAuthError(
                status=503,
                code="OIDC_UPSTREAM_UNAVAILABLE",
                title="Sign-in unavailable",
                detail="Upstream identity service unavailable.",
            )

    app.state.web_oidc_token_client = _DownTokenClient()  # type: ignore[attr-defined]
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:  # type: ignore[arg-type]
        code, state, _nonce = await _complete_login(client, provider)
        resp = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
    assert resp.status_code == 503
    assert resp.json()["code"] == "OIDC_UPSTREAM_UNAVAILABLE"
