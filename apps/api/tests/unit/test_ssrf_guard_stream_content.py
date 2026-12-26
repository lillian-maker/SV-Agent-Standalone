"""Regression tests for open_public_stream optional content parameter (M3-3 / Constraint 6)."""

from __future__ import annotations

import httpx
import pytest

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SsrfGuard,
    open_public_stream,
)


class _FakeResolver:
    def __init__(self, mapping: dict[str, list[str]]) -> None:
        self._mapping = mapping

    async def resolve(self, hostname: str) -> list[str]:
        return list(self._mapping.get(hostname, []))


async def test_open_public_stream_default_get_behavior_unchanged() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    guard = SsrfGuard(resolver=_FakeResolver({"api.example.com": ["93.184.216.34"]}))
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client,
        open_public_stream(
            client,
            guard,
            "https://api.example.com/v1/models",
            max_redirects=0,
            timeout=httpx.Timeout(5.0),
            headers={"Authorization": "Bearer test-token"},
            allow_query=False,
        ) as (response, validated),
    ):
        assert response.status_code == 200
        assert validated.hostname == "api.example.com"

    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert seen[0].content == b""
    assert seen[0].headers["host"] == "api.example.com"
    assert seen[0].headers["authorization"] == "Bearer test-token"


async def test_open_public_stream_post_sends_body_and_enforces_ssrf() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Response": {}})

    guard = SsrfGuard(resolver=_FakeResolver({"vod.tencentcloudapi.com": ["93.184.216.34"]}))
    payload = b'{"SubAppId":123,"Limit":1}'
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client,
        open_public_stream(
            client,
            guard,
            "https://vod.tencentcloudapi.com/",
            method="POST",
            content=payload,
            max_redirects=0,
            timeout=httpx.Timeout(5.0),
            headers={"Content-Type": "application/json; charset=utf-8"},
            allow_query=False,
        ) as (response, _validated),
    ):
        assert response.status_code == 200

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].content == payload

    private_guard = SsrfGuard(resolver=_FakeResolver({"internal.local": ["127.0.0.1"]}))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
        with pytest.raises(SourceFetchBlocked):
            async with open_public_stream(
                client,
                private_guard,
                "https://internal.local/",
                method="POST",
                content=payload,
                max_redirects=0,
                timeout=httpx.Timeout(5.0),
                allow_query=False,
            ):
                pass
