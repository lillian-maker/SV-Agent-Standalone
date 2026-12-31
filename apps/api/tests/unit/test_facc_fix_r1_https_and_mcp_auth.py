"""FACC-FIX-R1 unit tests for F-ACC-R1-001 (is_https_request hardening) and OBS-03 (MCP auth before DB)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError
from starlette.requests import Request

from app.adapters.db.session import get_db_session
from app.api.auth import is_https_request
from app.main import create_app
from app.settings import settings


def _make_request(
    *,
    scheme: str = "http",
    client_host: str | None = "127.0.0.1",
    forwarded_proto: str | None = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if forwarded_proto is not None:
        headers.append((b"x-forwarded-proto", forwarded_proto.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "scheme": scheme,
        "path": "/api/v1/auth/login",
        "raw_path": b"/api/v1/auth/login",
        "query_string": b"",
        "headers": headers,
        "client": (client_host, 12345) if client_host is not None else None,
        "server": ("example.com", 443 if scheme == "https" else 80),
    }
    return Request(scope)


def test_is_https_request_enforces_trusted_proxy_hops_and_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Direct HTTPS is always trusted regardless of proxy hops.
    monkeypatch.setattr(settings, "trusted_proxy_hops", 0)
    assert is_https_request(_make_request(scheme="https", client_host="203.0.113.10")) is True

    # Zero trusted proxy hops: never trust X-Forwarded-Proto over plain HTTP.
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="127.0.0.1", forwarded_proto="https")
        )
        is False
    )

    # Trusted proxy hops >= 1: trust private/loopback peer, reject public direct peer.
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="127.0.0.1", forwarded_proto="https")
        )
        is True
    )
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="172.18.0.2", forwarded_proto="https")
        )
        is True
    )
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="203.0.113.10", forwarded_proto="https")
        )
        is False
    )
    # Rightmost hop wins (client spoofed "https" prepended before proxy's "http").
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="127.0.0.1", forwarded_proto="https, http")
        )
        is False
    )
    assert (
        is_https_request(
            _make_request(scheme="http", client_host="127.0.0.1", forwarded_proto="http, https")
        )
        is True
    )


async def test_mcp_unauthenticated_post_returns_401_even_when_db_unavailable() -> None:
    app = create_app()

    async def _broken_db() -> AsyncIterator[Any]:
        raise OperationalError("SELECT 1", {}, RuntimeError("db down"))
        yield  # pragma: no cover

    app.dependency_overrides[get_db_session] = _broken_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for path in ("/mcp/v1", "/mcp/v1/"):
                res = await client.post(path, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                assert res.status_code == 401, f"{path} returned {res.status_code}: {res.text}"
                assert res.headers.get("content-type") == "application/json"
                assert res.json() == {"state": "refused", "code": "desktop-bearer-required"}
    finally:
        app.dependency_overrides.clear()
