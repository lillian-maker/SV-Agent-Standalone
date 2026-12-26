import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

TRACKING_QUERY_PARAM_PREFIXES: tuple[str, ...] = ("utm_",)
TRACKING_QUERY_PARAM_NAMES: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "gbraid",
        "wbraid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "twclid",
        "ttclid",
        "_ga",
        "_gl",
        "spm",
        "ref",
        "ref_src",
        "si",
        "yclid",
    }
)

_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})

_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    # IPv4 non-public, relay, documentation, multicast, reserved & metadata
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("169.254.169.254/32"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.88.99.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    # IPv6 unspecified, loopback, discard, doc, NAT64, ULA, link-local, multicast & metadata
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fd00:ec2::254/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)


class SourceFetchBlocked(Exception):
    code = "SOURCE_FETCH_BLOCKED"

    def __init__(
        self,
        message: str,
        *,
        reason: str = "blocked",
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        if code is not None:
            self.code = code


class SourceUrlInvalid(SourceFetchBlocked):
    code = "SOURCE_URL_INVALID"

    def __init__(self, message: str, *, reason: str = "invalid_url") -> None:
        super().__init__(message, reason=reason)


class SourceTooManyRedirects(Exception):
    code = "SOURCE_TOO_MANY_REDIRECTS"


class Resolver(Protocol):
    async def resolve(self, host: str) -> tuple[str, ...]: ...


class SystemResolver:
    async def resolve(self, host: str) -> tuple[str, ...]:
        loop = asyncio.get_running_loop()
        records = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        return tuple(sorted({str(record[4][0]) for record in records}))


@dataclass(frozen=True, slots=True)
class ValidatedPublicUrl:
    url: str
    hostname: str
    port: int
    resolved_ips: tuple[str, ...]


def is_tracking_query_param(name: str) -> bool:
    normalized = name.strip().lower()
    if normalized in TRACKING_QUERY_PARAM_NAMES:
        return True
    return any(normalized.startswith(prefix) for prefix in TRACKING_QUERY_PARAM_PREFIXES)


def strip_tracking_query_params(url: str) -> str:
    parsed = urlsplit(url)
    if not parsed.query:
        return url
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    kept = [(key, value) for key, value in pairs if not is_tracking_query_param(key)]
    new_query = urlencode(kept, doseq=True)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, ""))


def _has_forbidden_chars(url: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in url)


def _assert_public_ip(ip: IPAddress) -> None:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            _assert_public_ip(ip.ipv4_mapped)
            raise SourceFetchBlocked(
                "Target resolves to a non-public IPv4-mapped address",
                reason="private_address",
            )
        if ip.sixtofour is not None:
            _assert_public_ip(ip.sixtofour)
            raise SourceFetchBlocked(
                "Target resolves to a disallowed 6to4 address",
                reason="private_address",
            )
        if ip.teredo is not None:
            server_ip, client_ip = ip.teredo
            _assert_public_ip(server_ip)
            _assert_public_ip(client_ip)
            raise SourceFetchBlocked(
                "Target resolves to a disallowed Teredo address",
                reason="private_address",
            )
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise SourceFetchBlocked(
            "Target resolves to a non-public address",
            reason="private_address",
        )
    for network in _BLOCKED_NETWORKS:
        if ip.version == network.version and ip in network:
            raise SourceFetchBlocked(
                "Target resolves to a non-public address",
                reason="private_address",
            )


class SsrfGuard:
    def __init__(
        self,
        resolver: Resolver | None = None,
        *,
        resolve_timeout_seconds: float = 3,
    ) -> None:
        self.resolver = resolver or SystemResolver()
        self.resolve_timeout_seconds = resolve_timeout_seconds

    async def validate(
        self,
        url: str,
        *,
        require_https: bool = False,
        allow_query: bool = True,
        strip_tracking: bool = False,
        allow_private: bool = False,
        allow_custom_port: bool = False,
        max_length: int = 2048,
    ) -> ValidatedPublicUrl:
        if not isinstance(url, str) or not url:
            raise SourceUrlInvalid("URL is required")
        if len(url) > max_length:
            raise SourceUrlInvalid("URL exceeds maximum allowed length")
        if _has_forbidden_chars(url):
            raise SourceUrlInvalid("URL contains forbidden control characters or backslashes")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as exc:
            raise SourceUrlInvalid("URL cannot be parsed") from exc

        allowed_schemes = {"https"} if require_https else {"http", "https"}
        if parsed.scheme.lower() not in allowed_schemes:
            if require_https:
                raise SourceUrlInvalid("Only public HTTPS URLs are allowed")
            raise SourceUrlInvalid("Only public HTTP and HTTPS URLs are allowed")
        if parsed.username is not None or parsed.password is not None:
            raise SourceUrlInvalid("URL user information is not allowed")
        if not parsed.hostname:
            raise SourceUrlInvalid("URL hostname is required")
        if parsed.fragment:
            raise SourceUrlInvalid("URL fragment is not allowed")
        if not allow_query and parsed.query:
            raise SourceUrlInvalid("URL query is not allowed")

        scheme = parsed.scheme.lower()
        expected_port = 443 if scheme == "https" else 80
        effective_port = port if port is not None else expected_port
        if not allow_custom_port and effective_port != expected_port:
            raise SourceUrlInvalid("URL port must match its HTTP scheme")

        hostname = parsed.hostname.lower()
        normalized_url = strip_tracking_query_params(url) if (strip_tracking and parsed.query) else url

        try:
            addresses = await asyncio.wait_for(
                self.resolver.resolve(hostname),
                timeout=self.resolve_timeout_seconds,
            )
        except TimeoutError as exc:
            raise SourceFetchBlocked("Hostname resolution timed out", reason="dns_timeout") from exc
        except (OSError, UnicodeError) as exc:
            raise SourceFetchBlocked("Hostname could not be resolved", reason="dns_failed") from exc
        if not addresses:
            raise SourceFetchBlocked(
                "Hostname did not resolve to a public address",
                reason="dns_failed",
            )

        normalized_ips: list[str] = []
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError as exc:
                raise SourceFetchBlocked(
                    "Resolver returned an invalid address",
                    reason="private_address",
                ) from exc
            if not allow_private:
                _assert_public_ip(ip)
            normalized_ips.append(str(ip))

        return ValidatedPublicUrl(
            url=normalized_url,
            hostname=hostname,
            port=effective_port,
            resolved_ips=tuple(sorted(set(normalized_ips))),
        )


async def validate_motion_video_url(url: str, guard: SsrfGuard) -> str:
    validated = await guard.validate(
        url,
        require_https=True,
        allow_query=True,
        strip_tracking=False,
    )
    return validated.url


def _strip_sensitive_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    if not headers:
        return {}
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in {"authorization", "cookie"}
    }


def _origin_tuple(parsed_url: ValidatedPublicUrl) -> tuple[str, str, int]:
    scheme = urlsplit(parsed_url.url).scheme.lower()
    return (scheme, parsed_url.hostname, parsed_url.port)


@asynccontextmanager
async def open_public_stream(
    client: httpx.AsyncClient,
    guard: SsrfGuard,
    url: str,
    *,
    method: str = "GET",
    max_redirects: int = 0,
    timeout: httpx.Timeout,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    require_https: bool = False,
    allow_query: bool = True,
    strip_tracking: bool = False,
    allow_private: bool = False,
    allow_custom_port: bool = False,
) -> AsyncIterator[tuple[httpx.Response, ValidatedPublicUrl]]:
    current_url = url
    current_headers = dict(headers) if headers else {}
    visited: set[str] = set()
    hops = 0

    while True:
        validated = await guard.validate(
            current_url,
            require_https=require_https,
            allow_query=allow_query,
            strip_tracking=strip_tracking,
            allow_private=allow_private,
            allow_custom_port=allow_custom_port,
        )
        if validated.url in visited:
            raise SourceTooManyRedirects("Redirect loop detected")
        visited.add(validated.url)
        parsed = urlsplit(validated.url)
        scheme = parsed.scheme.lower()
        original_host = f"[{validated.hostname}]" if ":" in validated.hostname else validated.hostname
        default_port = 443 if scheme == "https" else 80
        host_header = (
            original_host if validated.port == default_port else f"{original_host}:{validated.port}"
        )

        last_network_error: httpx.RequestError | None = None
        connected = False
        redirect_target: str | None = None

        for address in validated.resolved_ips:
            pinned_host = f"[{address}]" if ":" in address else address
            pinned_url = urlunsplit(
                (
                    scheme,
                    f"{pinned_host}:{validated.port}",
                    parsed.path,
                    parsed.query,
                    "",
                )
            )
            request_headers = {"Host": host_header, **current_headers}
            stream_kwargs: dict[str, object] = {
                "headers": request_headers,
                "extensions": {"sni_hostname": validated.hostname},
                "follow_redirects": False,
                "timeout": timeout,
            }
            if content is not None:
                stream_kwargs["content"] = content
            stream_ctx = client.stream(
                method,
                pinned_url,
                **stream_kwargs,  # type: ignore[arg-type]
            )
            try:
                response = await stream_ctx.__aenter__()
            except httpx.RequestError as exc:
                last_network_error = exc
                continue

            connected = True
            location = response.headers.get("location")
            if response.status_code in _REDIRECT_STATUSES and location:
                await stream_ctx.__aexit__(None, None, None)
                if max_redirects <= 0:
                    raise SourceFetchBlocked(
                        "Redirects are not allowed for this request",
                        reason="redirect_blocked",
                    )
                if hops >= max_redirects:
                    raise SourceTooManyRedirects(
                        f"Exceeded maximum redirects ({max_redirects})"
                    )
                next_url = urljoin(validated.url, location.strip())
                next_scheme = urlsplit(next_url).scheme.lower()
                if scheme == "https" and next_scheme == "http":
                    raise SourceFetchBlocked(
                        "HTTPS to HTTP redirect downgrade is not allowed",
                        reason="https_downgrade",
                    )
                if next_url in visited:
                    raise SourceTooManyRedirects("Redirect loop detected")
                next_parsed = urlsplit(next_url)
                next_host = (next_parsed.hostname or "").lower()
                next_port = next_parsed.port or (443 if next_scheme == "https" else 80)
                if (next_scheme, next_host, next_port) != _origin_tuple(validated):
                    current_headers = _strip_sensitive_headers(current_headers)
                redirect_target = next_url
                break

            try:
                yield response, validated
            finally:
                await stream_ctx.__aexit__(None, None, None)
            return

        if redirect_target is not None:
            hops += 1
            current_url = redirect_target
            continue

        if not connected and last_network_error is not None:
            raise last_network_error
