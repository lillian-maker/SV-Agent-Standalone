from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
    _complete_login,
)


async def test_csrf_protection_blocks_cross_site_and_allows_same_origin(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        code, state, _nonce = await _complete_login(client, provider, sub="sub-csrf-1")
        r_cb = await client.get(
            "/api/v1/auth/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        assert r_cb.status_code == 302
        sid = r_cb.cookies.get(WEB_SESSION_COOKIE_NAME)
        assert sid
        csrf = (
            await client.get("/api/v1/auth/csrf", cookies={WEB_SESSION_COOKIE_NAME: sid})
        ).json()["csrf_token"]

        # 1. Missing CSRF token -> 403 CSRF_TOKEN_INVALID
        r_no_tok = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN},
        )
        assert r_no_tok.status_code == 403
        assert r_no_tok.json()["code"] == "CSRF_TOKEN_INVALID"

        # 2. Wrong CSRF token -> 403 CSRF_TOKEN_INVALID
        r_bad_tok = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": "wrong-token"},
        )
        assert r_bad_tok.status_code == 403
        assert r_bad_tok.json()["code"] == "CSRF_TOKEN_INVALID"

        # 3. External Origin -> 403 CSRF_ORIGIN_INVALID
        r_ext = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf},
        )
        assert r_ext.status_code == 403
        assert r_ext.json()["code"] == "CSRF_ORIGIN_INVALID"

        # 4. Missing Origin with Sec-Fetch-Site: cross-site -> 403 CSRF_ORIGIN_INVALID
        r_sfs = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Sec-Fetch-Site": "cross-site", "X-CSRF-Token": csrf},
        )
        assert r_sfs.status_code == 403
        assert r_sfs.json()["code"] == "CSRF_ORIGIN_INVALID"

        # 5. Missing both Origin and Sec-Fetch-Site -> 403 CSRF_ORIGIN_MISSING
        r_missing = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_missing.status_code == 403
        assert r_missing.json()["code"] == "CSRF_ORIGIN_MISSING"

        # 6. Same-origin with valid Origin + CSRF token succeeds (logout).
        r_ok = await client.post(
            "/api/v1/auth/logout",
            cookies={WEB_SESSION_COOKIE_NAME: sid},
            headers={"Origin": HTTPS_ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["logged_out"] is True
