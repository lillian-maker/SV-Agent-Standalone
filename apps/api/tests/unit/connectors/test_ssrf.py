import asyncio

import httpx
import pytest

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SourceUrlInvalid,
    SsrfGuard,
    open_public_stream,
    strip_tracking_query_params,
)


class StaticResolver:
    def __init__(self, addresses: dict[str, list[str]]) -> None:
        self.addresses = addresses
        self.calls: list[str] = []

    async def resolve(self, host: str) -> tuple[str, ...]:
        self.calls.append(host)
        return tuple(self.addresses.get(host, ()))


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/product",
        "http://user:pass@example.com/product",
        "https://example.com:80/product",
        "http://example.com:443/product",
        "https://example.com/product#private",
        "https://example.com/product\r\nInjected: 1",
        "https://example.com/product\\evil",
        "",
    ],
)
async def test_ssrf_guard_blocks_invalid_urls(url: str) -> None:
    guard = SsrfGuard(resolver=StaticResolver({"example.com": ["93.184.216.34"]}))
    with pytest.raises(SourceUrlInvalid):
        await guard.validate(url)


@pytest.mark.parametrize(
    ("label", "ip"),
    [
        ("ipv4_loopback", "127.0.0.1"),
        ("ipv4_private_10", "10.0.0.1"),
        ("ipv4_private_172", "172.16.0.1"),
        ("ipv4_private_192", "192.168.1.1"),
        ("ipv4_unspecified", "0.0.0.0"),
        ("ipv4_cgnat", "100.64.0.1"),
        ("ipv4_link_local", "169.254.1.1"),
        ("cloud_metadata_aws", "169.254.169.254"),
        ("cloud_metadata_aliyun", "100.100.100.200"),
        ("ipv4_multicast", "224.0.0.1"),
        ("ipv4_reserved", "240.0.0.1"),
        ("ipv4_6to4_relay", "192.88.99.1"),
        ("ipv4_benchmark", "198.18.0.1"),
        ("ipv6_unspecified", "::"),
        ("ipv6_loopback", "::1"),
        ("ipv6_ula_fc", "fc00::1"),
        ("ipv6_ula_fd", "fd12:3456::1"),
        ("ipv6_metadata_ec2", "fd00:ec2::254"),
        ("ipv6_link_local", "fe80::1"),
        ("ipv6_multicast", "ff02::1"),
        ("ipv6_mapped_loopback", "::ffff:127.0.0.1"),
        ("ipv6_mapped_metadata", "::ffff:169.254.169.254"),
        ("ipv6_6to4_loopback", "2002:7f00:0001::"),
        ("ipv6_6to4_metadata", "2002:a9fe:a9fe::"),
        ("ipv6_teredo", "2001:0000:4136:e378:8000:63bf:3fff:fdd2"),
        ("ipv6_nat64_loopback", "64:ff9b::127.0.0.1"),
        ("ipv6_nat64_metadata", "64:ff9b::169.254.169.254"),
        ("ipv6_nat64_local_use", "64:ff9b:1::127.0.0.1"),
    ],
)
async def test_ssrf_guard_blocks_non_public_ip_vectors(label: str, ip: str) -> None:
    guard = SsrfGuard(resolver=StaticResolver({"target.test": [ip]}))
    with pytest.raises(SourceFetchBlocked, match="non-public|disallowed"):
        await guard.validate(f"https://target.test/{label}")


async def test_ssrf_guard_accepts_public_https_target_and_business_query() -> None:
    validated = await SsrfGuard(
        resolver=StaticResolver({"example.com": ["93.184.216.34"]})
    ).validate(
        "https://example.com/product?variant=123&width=800&utm_source=ads&fbclid=abc&gclid=xyz",
        strip_tracking=True,
    )

    assert validated.hostname == "example.com"
    assert validated.resolved_ips == ("93.184.216.34",)
    assert validated.url == "https://example.com/product?variant=123&width=800"


def test_strip_tracking_query_params_preserves_business_params() -> None:
    url = "https://cdn.example.com/item?v=2&variant=blue&utm_campaign=spring&utm_medium=cpc&fbclid=1&gclid=2&ttclid=3&width=1200"
    assert strip_tracking_query_params(url) == "https://cdn.example.com/item?v=2&variant=blue&width=1200"


async def test_ssrf_guard_resolves_once_and_pins_ip_against_rebinding() -> None:
    class RebindingResolver:
        def __init__(self) -> None:
            self.calls = 0

        async def resolve(self, _host: str) -> tuple[str, ...]:
            self.calls += 1
            if self.calls == 1:
                return ("93.184.216.34",)
            return ("127.0.0.1",)

    resolver = RebindingResolver()
    seen_hosts: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        assert request.headers["host"] == "shop.example.com"
        assert request.extensions["sni_hostname"] == "shop.example.com"
        return httpx.Response(200, text="ok")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
        open_public_stream(
            client,
            SsrfGuard(resolver),
            "https://shop.example.com/product",
            timeout=httpx.Timeout(5),
        ) as (response, validated),
    ):
        assert response.status_code == 200
        assert validated.resolved_ips == ("93.184.216.34",)

    assert resolver.calls == 1
    assert seen_hosts == ["93.184.216.34"]


async def test_open_public_stream_blocks_302_to_metadata_without_second_connection() -> None:
    resolver = StaticResolver(
        {
            "shop.example.com": ["93.184.216.34"],
            "169.254.169.254": ["169.254.169.254"],
        }
    )
    connections: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        connections.append(f"{request.url.host}{request.url.path}")
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            )
        raise AssertionError("Second hop to metadata IP must never connect")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SourceFetchBlocked):
            async with open_public_stream(
                client,
                SsrfGuard(resolver),
                "http://shop.example.com/start",
                max_redirects=3,
                timeout=httpx.Timeout(5),
            ):
                pass

    assert connections == ["93.184.216.34/start"]


async def test_open_public_stream_blocks_https_to_http_downgrade_before_connection() -> None:
    resolver = StaticResolver({"shop.example.com": ["93.184.216.34"]})
    connections: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        connections.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={"Location": "http://shop.example.com/downgraded"},
            )
        raise AssertionError("Downgraded HTTP hop must never connect")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SourceFetchBlocked, match="downgrade"):
            async with open_public_stream(
                client,
                SsrfGuard(resolver),
                "https://shop.example.com/start",
                max_redirects=3,
                timeout=httpx.Timeout(5),
            ):
                pass

    assert len(connections) == 1
    assert resolver.calls == ["shop.example.com"]


async def test_open_public_stream_detects_redirect_loop_after_tracking_strip() -> None:
    resolver = StaticResolver({"shop.example.com": ["93.184.216.34"]})

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://shop.example.com/loop?utm_source=hop2"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SourceTooManyRedirects, match="loop"):
            async with open_public_stream(
                client,
                SsrfGuard(resolver),
                "https://shop.example.com/loop?utm_source=hop1",
                max_redirects=3,
                strip_tracking=True,
                timeout=httpx.Timeout(5),
            ):
                pass


async def test_open_public_stream_strips_auth_headers_on_cross_origin_redirect() -> None:
    resolver = StaticResolver(
        {
            "a.example.com": ["93.184.216.34"],
            "b.example.com": ["93.184.216.35"],
        }
    )
    seen_headers: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.host == "93.184.216.34":
            return httpx.Response(302, headers={"Location": "https://b.example.com/final"})
        return httpx.Response(200, text="ok")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
        open_public_stream(
            client,
            SsrfGuard(resolver),
            "https://a.example.com/start",
            max_redirects=3,
            headers={"Authorization": "Bearer secret", "Cookie": "sid=1"},
            timeout=httpx.Timeout(5),
        ) as (response, _validated),
    ):
        assert response.status_code == 200

    assert seen_headers[0]["authorization"] == "Bearer secret"
    assert "authorization" not in seen_headers[1]
    assert "cookie" not in seen_headers[1]


class SlowResolver:
    async def resolve(self, _host: str) -> tuple[str, ...]:
        await asyncio.sleep(0.1)
        return ("93.184.216.34",)


async def test_ssrf_guard_bounds_dns_resolution_time() -> None:
    with pytest.raises(SourceFetchBlocked, match="resolution timed out"):
        await SsrfGuard(SlowResolver(), resolve_timeout_seconds=0.01).validate(
            "https://example.com/product"
        )
