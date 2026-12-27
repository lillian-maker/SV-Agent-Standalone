"""Integration tests for web auth rate limiting, XFF spoofing defense & 503 degradation (B1)."""

from __future__ import annotations

import logging

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.identity.web_rate_limiter import WebAuthRateLimitDecision
from app.settings import settings
from tests.helpers.local_oidc import LocalTestWebOidcProvider
from tests.integration.api.test_web_session_auth import (
    HTTPS_ORIGIN,
    _build_web_app,
)


class _BrokenRateLimiter:
    async def check_and_consume(
        self,
        endpoint: str,
        ip_hash: str,
    ) -> WebAuthRateLimitDecision:
        del endpoint, ip_hash
        raise ConnectionError("redis://:super-secret-pass@10.0.0.9:6379/0 refused")


async def _enable_ticket_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "web_ticket_auth_enabled", True)
    monkeypatch.setattr(
        settings,
        "web_ticket_secret",
        SecretStr("test-ticket-secret-0123456789abcdef"),
    )
    monkeypatch.setattr(settings, "web_ticket_issuer", "sage")
    monkeypatch.setattr(settings, "web_ticket_audience", "video-workbench")


async def test_web_auth_rate_limits_return_429_on_all_three_entrypoints(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    await _enable_ticket_auth(monkeypatch)
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # 1. /api/v1/auth/login -> 30/min limit
        for i in range(30):
            r = await client.get(
                "/api/v1/auth/login",
                params={"return_to": "/projects"},
                headers={"X-Forwarded-For": "198.51.100.1"},
                follow_redirects=False,
            )
            assert r.status_code == 302, f"login call {i + 1} expected 302, got {r.status_code}"
        r_login_429 = await client.get(
            "/api/v1/auth/login",
            params={"return_to": "/projects"},
            headers={"X-Forwarded-For": "198.51.100.1"},
            follow_redirects=False,
        )
        assert r_login_429.status_code == 429
        assert r_login_429.headers["content-type"] == "application/problem+json"
        assert r_login_429.json()["code"] == "AUTH_RATE_LIMITED"
        assert int(r_login_429.headers["retry-after"]) >= 1

        # 2. /api/v1/auth/callback -> 20/min limit
        for i in range(20):
            r = await client.get(
                "/api/v1/auth/callback",
                params={"code": "bad-code", "state": "bad-state"},
                headers={"X-Forwarded-For": "198.51.100.2"},
                follow_redirects=False,
            )
            assert r.status_code == 401, f"callback call {i + 1} expected 401, got {r.status_code}"
        r_cb_429 = await client.get(
            "/api/v1/auth/callback",
            params={"code": "bad-code", "state": "bad-state"},
            headers={"X-Forwarded-For": "198.51.100.2"},
            follow_redirects=False,
        )
        assert r_cb_429.status_code == 429
        assert r_cb_429.headers["content-type"] == "application/problem+json"
        assert r_cb_429.json()["code"] == "AUTH_RATE_LIMITED"
        assert int(r_cb_429.headers["retry-after"]) >= 1

        # 3. /api/v1/auth/exchange -> 20/min limit
        for i in range(20):
            r = await client.post(
                "/api/v1/auth/exchange",
                json={"ticket": "invalid-ticket-payload.invalid-signature"},
                headers={
                    "Origin": HTTPS_ORIGIN,
                    "X-Forwarded-For": "198.51.100.3",
                },
            )
            assert r.status_code == 401, f"exchange call {i + 1} expected 401, got {r.status_code}"
        r_ex_429 = await client.post(
            "/api/v1/auth/exchange",
            json={"ticket": "invalid-ticket-payload.invalid-signature"},
            headers={
                "Origin": HTTPS_ORIGIN,
                "X-Forwarded-For": "198.51.100.3",
            },
        )
        assert r_ex_429.status_code == 429
        assert r_ex_429.headers["content-type"] == "application/problem+json"
        assert r_ex_429.json()["code"] == "AUTH_RATE_LIMITED"
        assert int(r_ex_429.headers["retry-after"]) >= 1


async def test_spoofed_xff_cannot_bypass_web_auth_rate_limit(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        # Behind 1 trusted Nginx: Nginx appends real client IP 198.51.100.10 to the right.
        for _ in range(30):
            r = await client.get(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "198.51.100.10"},
                follow_redirects=False,
            )
            assert r.status_code == 302

        r_blocked = await client.get(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "198.51.100.10"},
            follow_redirects=False,
        )
        assert r_blocked.status_code == 429

        # Attacker prepends forged leftmost IP 203.0.113.77; rightmost trusted hop is still .10.
        r_spoof = await client.get(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.77, 198.51.100.10"},
            follow_redirects=False,
        )
        assert r_spoof.status_code == 429
        assert r_spoof.json()["code"] == "AUTH_RATE_LIMITED"

        # Honest different client is unaffected.
        r_other = await client.get(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "198.51.100.11"},
            follow_redirects=False,
        )
        assert r_other.status_code == 302

    # Direct mode (trusted_proxy_hops=0) ignores XFF completely.
    monkeypatch.setattr(settings, "trusted_proxy_hops", 0)
    app_direct, _factory2 = await _build_web_app(db_session, monkeypatch, provider)
    async with AsyncClient(
        transport=ASGITransport(app=app_direct), base_url=HTTPS_ORIGIN
    ) as client:
        for _ in range(30):
            r = await client.get("/api/v1/auth/login", follow_redirects=False)
            assert r.status_code == 302
        r_direct_429 = await client.get("/api/v1/auth/login", follow_redirects=False)
        assert r_direct_429.status_code == 429
        r_direct_spoof = await client.get(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.77"},
            follow_redirects=False,
        )
        assert r_direct_spoof.status_code == 429
        assert r_direct_spoof.json()["code"] == "AUTH_RATE_LIMITED"


async def test_rate_limiter_outage_returns_503_without_leaking_details(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = LocalTestWebOidcProvider()
    app, _factory = await _build_web_app(db_session, monkeypatch, provider)
    await _enable_ticket_auth(monkeypatch)
    app.state.web_auth_rate_limiter = _BrokenRateLimiter()

    caplog.set_level(logging.WARNING, logger="app.api.web_auth")
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        responses = [
            (
                "login",
                await client.get("/api/v1/auth/login", follow_redirects=False),
            ),
            (
                "callback",
                await client.get(
                    "/api/v1/auth/callback",
                    params={"code": "c", "state": "s"},
                    follow_redirects=False,
                ),
            ),
            (
                "exchange",
                await client.post(
                    "/api/v1/auth/exchange",
                    json={"ticket": "invalid-ticket-payload.invalid-signature"},
                    headers={"Origin": HTTPS_ORIGIN},
                ),
            ),
        ]

    for endpoint, resp in responses:
        assert resp.status_code == 503, f"{endpoint} expected 503, got {resp.status_code}"
        assert resp.headers["content-type"] == "application/problem+json"
        assert resp.json()["code"] == "AUTH_RATE_LIMITER_UNAVAILABLE"
        assert int(resp.headers["retry-after"]) >= 1
        body_text = resp.text
        for secret in ("super-secret-pass", "10.0.0.9", "ConnectionError", "redis://"):
            assert secret not in body_text, f"Leaked {secret!r} in {endpoint} response body"

    warning_logs = [
        rec.getMessage()
        for rec in caplog.records
        if rec.name == "app.api.web_auth" and "web auth rate limiter unavailable" in rec.getMessage()
    ]
    assert len(warning_logs) == 3
    for endpoint in ("login", "callback", "exchange"):
        assert any(
            f"endpoint={endpoint}" in msg and "error_type=ConnectionError" in msg
            for msg in warning_logs
        )
    for msg in warning_logs:
        for secret in ("super-secret-pass", "10.0.0.9", "redis://"):
            assert secret not in msg, f"Leaked {secret!r} in warning log"
